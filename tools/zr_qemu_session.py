#!/usr/bin/env python3
"""Clean-room QEMU QMP, QTest, and GDB RSP session manager for Nikon ZR C 2.00.

Pure Python stdlib module. Manages the `nikon-zr-lab` QEMU process, loads all 12
framed Flash ROMs from a manifest, provides chunked QTest RAM reads, GDB hardware
breakpoints with channel filtering, and QOM device queries. Never touches USB or
modifies firmware images.
"""
from __future__ import annotations

import json
from pathlib import Path
import re
import socket
import struct
import subprocess
import time
from typing import Any

ZR_LIMITS_NOTE = (
    "The emulator has no model of the sensor, the image processor, or the encoder. "
    "A pass proves the software path only."
)

ZR_BASE_FIXTURES = (
    "bootstrap-fixtures=on,bus-window-fixture=on,nand-fixture=on,"
    "serial-fixture=on,i2c-fixture=on,pcie-empty-fixture=on,"
    "graphics-image-model=on,graphics-path-model=on,graphics-clear-model=on,"
    "multi-io-counter-model=on,adc-fixture=on,adc-input=256:512:768:1023,"
    "zr-sd-empty-fixture=on,"
    "engine1548-config-model=on,engine1548-control-model=on,"
    "engine1548-scanout-model=on,zr-dsi-command-model=on,"
    "engine150c-control-model=on,engine150c-stop-model=on,event1508-front-model=on,"
    "control1380-model=on,control1380-busy-input=0,"
    "zr-lcd-control-fixture=on,zr-orientation-fixture=on,"
    "nor-model=on,service-core-event-model=on,capture-gpio-model=on"
)

ZR_UI_EXTRA_FIXTURES = (
    "zr-secondary-resample-model=on,"
    "config150d-model=on,engine150d-control-model=on,engine150d-readback-input=0:0:0:0:0,"
    "event1508-group-model=on,event1508-command-model=on,stream154c-stop-model=on,"
    "event1508-aux-status-input=0:0:0:0:0:0:0:0,event1508-aux-config-model=on,"
    "engine150c-bit2-model=on,engine150c-bit6-model=on,zr-primary-bank1-model=on,"
    "event1508-aux-model=on,event1508-aux1-model=on,event1508-global0-model=on,"
    "event1508-global0-bit10-model=on,event1508-global0-bit26-model=on,event1508-channel-model=on"
)

_REG_RE = re.compile(r"\b(X\d\d|PC|SP)=([0-9a-fA-F]+)")


def parse_registers(hmp_text: str) -> dict[str, int]:
    """Parse AArch64 general registers and PC/SP from HMP `info registers` output."""
    return {k: int(v, 16) for k, v in _REG_RE.findall(hmp_text)}


class QMPClient:
    """Unix-socket QMP client draining async events."""

    def __init__(self, path: Path, timeout: float = 15.0) -> None:
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.settimeout(timeout)
        self.sock.connect(str(path))
        self.fp = self.sock.makefile("rwb", buffering=65536)
        self.greeting = json.loads(self.fp.readline())
        self.events: list[dict[str, Any]] = []
        self.command("qmp_capabilities")
        self.sock.settimeout(5.0)

    def command(self, name: str, **args: Any) -> Any:
        prev = self.sock.gettimeout()
        timeout = 30.0 if name == "stop" else max(prev or 5.0, 10.0)
        deadline = time.monotonic() + timeout
        self.sock.settimeout(timeout)
        try:
            payload = {"execute": name}
            if args:
                payload["arguments"] = args
            self.fp.write(json.dumps(payload).encode() + b"\n")
            self.fp.flush()
            while True:
                rem = deadline - time.monotonic()
                if rem <= 0:
                    raise TimeoutError(f"QMP {name} timed out")
                self.sock.settimeout(rem)
                line = self.fp.readline()
                if not line:
                    raise EOFError(f"QMP EOF on {name}")
                msg = json.loads(line)
                if "event" in msg:
                    self.events.append(msg)
                    continue
                if "error" in msg:
                    raise RuntimeError(f"QMP {name} error: {msg['error']}")
                if "return" in msg:
                    return msg["return"]
        finally:
            self.sock.settimeout(prev)

    def hmp(self, cmd: str, cpu: int = 0) -> str:
        return str(self.command("human-monitor-command", **{"command-line": cmd, "cpu-index": cpu}))

    def qom_get(self, path: str, prop: str) -> Any:
        return self.command("qom-get", path=path, property=prop)

    def qom_get_json(self, path: str, prop: str) -> Any:
        return json.loads(str(self.qom_get(path, prop)))

    def qom_set(self, path: str, prop: str, value: Any) -> Any:
        return self.command("qom-set", path=path, property=prop, value=value)

    def qom_list(self, path: str) -> list[dict[str, Any]]:
        return list(self.command("qom-list", path=path))

    def query_status(self) -> dict[str, Any]:
        return dict(self.command("query-status"))

    def cont(self) -> None:
        self.command("cont")

    def stop(self) -> None:
        self.command("stop")

    def screendump(self, filename: Path) -> None:
        self.command("screendump", filename=str(filename))

    def close(self) -> None:
        try:
            self.fp.close()
        finally:
            self.sock.close()


class QTestClient:
    """Unix-socket QTest client skipping async IRQ lines and reading memory in chunks."""

    def __init__(self, path: Path, timeout: float = 10.0) -> None:
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.settimeout(timeout)
        self.sock.connect(str(path))
        self.fp = self.sock.makefile("rwb", buffering=65536)

    def cmd(self, line: str) -> list[str]:
        self.fp.write(line.encode() + b"\n")
        self.fp.flush()
        while True:
            reply = self.fp.readline().decode("utf-8", errors="replace").strip()
            if not reply:
                raise EOFError(f"QTest EOF on {line!r}")
            if reply.startswith("IRQ "):
                continue
            if not reply.startswith("OK"):
                raise RuntimeError(f"qtest {line!r} failed: {reply!r}")
            return reply.split()[1:]

    def read_bytes(self, addr: int, size: int) -> bytes:
        return bytes.fromhex(self.cmd(f"read {addr:#x} {size:#x}")[0][2:])

    def read_bytes_chunked(self, addr: int, size: int, *, chunk: int = 0x10000) -> bytes:
        out = bytearray()
        off = 0
        while off < size:
            n = min(chunk, size - off)
            out.extend(self.read_bytes(addr + off, n))
            off += n
        return bytes(out)

    def write_bytes(self, addr: int, data: bytes) -> None:
        self.cmd(f"write {addr:#x} {len(data):#x} 0x{data.hex()}")

    def read_u32(self, addr: int) -> int:
        return struct.unpack("<I", self.read_bytes(addr, 4))[0]

    def write_u32(self, addr: int, val: int) -> None:
        self.write_bytes(addr, struct.pack("<I", val))

    def read_u64(self, addr: int) -> int:
        return struct.unpack("<Q", self.read_bytes(addr, 8))[0]

    def write_u64(self, addr: int, val: int) -> None:
        self.write_bytes(addr, struct.pack("<Q", val))

    def set_irq_in(self, qom_path: str, name: str, index: int, level: int) -> None:
        self.cmd(f"set_irq_in {qom_path} {name} {index} {level}")

    def close(self) -> None:
        try:
            self.fp.close()
        finally:
            self.sock.close()


class GDBClient:
    """Minimal GDB RSP client over AF_UNIX handling unsolicited stop packets and single-steps."""

    def __init__(self, path: Path, timeout: float = 10.0) -> None:
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.settimeout(timeout)
        self.sock.connect(str(path))
        self.unsolicited_stops: list[str] = []

    def _recv_exact(self, n: int) -> bytes:
        buf = bytearray()
        while len(buf) < n:
            chunk = self.sock.recv(n - len(buf))
            if not chunk:
                raise EOFError("GDB EOF")
            buf.extend(chunk)
        return bytes(buf)

    def rsp(self, command: str, *, expect_ok: bool = True, accept_stop: bool = False) -> str:
        body = command.encode()
        try:
            self.sock.sendall(b"$" + body + b"#" + f"{sum(body) & 255:02x}".encode())
            while True:
                b = self._recv_exact(1)
                while b != b"$":
                    b = self._recv_exact(1)
                reply = bytearray()
                while True:
                    b = self._recv_exact(1)
                    if b == b"#":
                        break
                    reply.extend(b)
                chk = self._recv_exact(2)
                expected_chk = f"{sum(reply) & 255:02x}".encode()
                if chk != expected_chk:
                    raise RuntimeError(
                        f"Bad GDB checksum on {command!r}: got {chk!r}, expected {expected_chk!r}"
                    )
                self.sock.sendall(b"+")
                text = reply.decode("ascii", errors="replace")
                if text.startswith(("T", "S")) and not accept_stop:
                    # Unsolicited stop notification (e.g. the VM pausing): drain
                    # it and keep waiting for the actual command reply.
                    self.unsolicited_stops.append(text)
                    continue
                if expect_ok and text != "OK":
                    raise RuntimeError(f"GDB command {command!r} failed: {text!r}")
                return text
        except TimeoutError as exc:
            raise RuntimeError(f"gdb rsp timeout on {command!r}") from exc

    def add_bp(self, addr: int) -> None:
        self.rsp(f"Z1,{addr:x},4")

    def del_bp(self, addr: int) -> None:
        self.rsp(f"z1,{addr:x},4")

    def step_cpu(self, cpu: int) -> str:
        self.rsp(f"Hg{cpu + 1:x}")
        pkt = self.rsp(f"vCont;s:{cpu + 1:x}", expect_ok=False, accept_stop=True)
        if not pkt.startswith(("T", "S")):
            raise RuntimeError(f"Single-step on CPU {cpu} did not stop cleanly: {pkt!r}")
        return pkt

    def close(self) -> None:
        self.sock.close()


class QemuSession:
    """Context manager launching `nikon-zr-lab` with explicit ROM loaders and Unix sockets."""

    def __init__(
        self,
        *,
        qemu_bin: Path,
        firmware: Path,
        roms_dir: Path,
        manifest_path: Path,
        work_dir: Path,
        base_fixtures: str = ZR_BASE_FIXTURES,
        extra_machine_props: str = "",
        extra_qemu_args: list[str] | None = None,
        pre_boot_qom: list[tuple[str, Any]] | None = None,
        smp: int = 4,
        ram_mib: int = 1024,
        include_ids: set[int] | None = None,
    ) -> None:
        self.qemu_bin = Path(qemu_bin)
        self.firmware = Path(firmware)
        self.roms_dir = Path(roms_dir)
        self.manifest_path = Path(manifest_path)
        self.work_dir = Path(work_dir)
        self.base_fixtures = base_fixtures
        self.extra_machine_props = extra_machine_props
        self.extra_qemu_args = list(extra_qemu_args or ())
        self.pre_boot_qom = list(pre_boot_qom or ())
        self.smp = smp
        self.ram_mib = ram_mib
        self.include_ids = include_ids
        self.stderr_path = self.work_dir / "stderr.log"
        self.qmp_path = self.work_dir / "qmp.sock"
        self.gdb_path = self.work_dir / "gdb.sock"
        self.qt_path = self.work_dir / "qtest.sock"
        self.proc: subprocess.Popen[bytes] | None = None
        self.qmp: QMPClient | None = None
        self.qt: QTestClient | None = None
        self.gdb: GDBClient | None = None
        self._err_fp: Any = None
        self.armed_bps: set[int] = set()

    def __enter__(self) -> "QemuSession":
        self.work_dir.mkdir(parents=True, exist_ok=True)
        for sock in (self.qmp_path, self.gdb_path, self.qt_path):
            if sock.exists():
                sock.unlink()

        manifest = json.loads(self.manifest_path.read_text(encoding="utf-8"))
        manifest_items: dict[str, dict[str, Any]] = manifest["items"]
        loader_flags: list[str] = []
        for key in sorted(manifest_items.keys(), key=lambda s: int(s, 16)):
            if self.include_ids is not None and int(key, 16) not in self.include_ids:
                continue
            entry = manifest_items[key]
            rom_file = self.roms_dir / str(entry["file"])
            if not rom_file.is_file():
                raise FileNotFoundError(f"Missing ROM file: {rom_file}")
            loader_flags.extend(
                ["-device", f"loader,file={rom_file},addr={entry['flash_addr']},force-raw=on"]
            )

        props = self.base_fixtures
        if self.extra_machine_props:
            props = props + "," + self.extra_machine_props.lstrip(",")

        cmd = [
            str(self.qemu_bin),
            "-M",
            f"nikon-zr-lab,{props}",
            "-kernel",
            str(self.firmware),
            *loader_flags,
            *self.extra_qemu_args,
            "-smp",
            str(self.smp),
            "-m",
            f"{self.ram_mib}M",
            "-accel",
            "tcg,thread=single",
            "-icount",
            "shift=0,sleep=on",
            "-display",
            "none",
            "-serial",
            "none",
            "-monitor",
            "none",
            "-S",
            "-no-reboot",
            "-qmp",
            f"unix:{self.qmp_path},server=on,wait=off",
            "-gdb",
            f"unix:{self.gdb_path},server=on,wait=off",
            "-qtest",
            f"unix:{self.qt_path},server=on,wait=off",
        ]
        self._err_fp = self.stderr_path.open("wb")
        self.proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=self._err_fp)
        deadline = time.monotonic() + 15.0
        while not (self.qmp_path.exists() and self.gdb_path.exists() and self.qt_path.exists()):
            if self.proc.poll() is not None or time.monotonic() > deadline:
                raise RuntimeError("QEMU failed to open control sockets")
            time.sleep(0.05)

        self.qmp = QMPClient(self.qmp_path)
        for prop, val in self.pre_boot_qom:
            self.qmp.qom_set("/machine", prop, val)
        self.qt = QTestClient(self.qt_path)
        self.gdb = GDBClient(self.gdb_path)
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        for bp in list(self.armed_bps):
            try:
                if self.gdb is not None:
                    self.gdb.del_bp(bp)
            except Exception:
                pass
        self.armed_bps.clear()
        for client in (self.gdb, self.qt, self.qmp):
            if client is not None:
                try:
                    client.close()
                except Exception:
                    pass
        if self.proc is not None and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()
        if self._err_fp is not None:
            try:
                self._err_fp.close()
            except Exception:
                pass

    def arm_bp(self, pc: int) -> None:
        assert self.gdb is not None
        if pc not in self.armed_bps:
            self.gdb.add_bp(pc)
            self.armed_bps.add(pc)

    def reconnect_gdb(self) -> None:
        """Drop the gdb connection and attach a fresh one.

        The gdb chardev is `server=on,wait=off`, so a new connection starts with
        a clean gdbstub state (no breakpoints). Use after a chain run that left
        the stub's stop-state in the old connection.
        """
        assert self.gdb is not None
        try:
            self.gdb.close()
        except Exception:  # noqa: BLE001 - the old socket state does not matter
            pass
        self.gdb = GDBClient(self.gdb_path, timeout=10.0)
        self.armed_bps = set()

    def disarm_bp(self, pc: int) -> None:
        assert self.gdb is not None
        if pc in self.armed_bps:
            self.gdb.del_bp(pc)
            self.armed_bps.remove(pc)

    def virtual_ns(self) -> int:
        assert self.qmp is not None
        clk = self.qmp.qom_get_json("/machine", "runtime-clock-state")
        return int(clk.get("virtual_ns", 0))

    def stderr_unknown_lines(self) -> list[str]:
        if not self.stderr_path.is_file():
            return []
        return [
            ln
            for ln in self.stderr_path.read_text(encoding="utf-8", errors="replace").splitlines()
            if "Z9_UNKNOWN" in ln
        ]

    def wait_for_bp(
        self,
        pc_map: dict[int, str],
        *,
        timeout_sec: float = 30.0,
        disarm_on_hit: bool = True,
    ) -> tuple[int, int, str, dict[str, int]]:
        assert self.qmp is not None and self.gdb is not None
        for pc in pc_map:
            self.arm_bp(pc)
        deadline = time.monotonic() + timeout_sec
        self.qmp.cont()
        while True:
            st = self.qmp.query_status()
            if not st["running"]:
                for cpu in range(self.smp):
                    regs = parse_registers(self.qmp.hmp("info registers", cpu))
                    pc = regs.get("PC")
                    if pc in pc_map:
                        label = pc_map[pc]
                        if disarm_on_hit:
                            self.disarm_bp(pc)
                        return cpu, pc, label, regs
                raise RuntimeError(f"QEMU stopped without matching BP in {[hex(x) for x in pc_map]}")
            if time.monotonic() >= deadline:
                self.qmp.stop()
                raise TimeoutError(f"Timed out after {timeout_sec}s waiting for BPs {[hex(x) for x in pc_map]}")
            time.sleep(0.01)

    def wait_for_channel_bp(
        self,
        pc: int,
        label: str,
        *,
        channel: int,
        serial_objects_base: int,
        timeout_sec: float = 30.0,
        max_other_steps: int = 32,
        fault_pc: int | None = None,
    ) -> tuple[int, dict[str, int], int]:
        assert self.qmp is not None and self.gdb is not None
        target_x19 = serial_objects_base + channel * 0x68
        pc_map = {pc: label}
        if fault_pc is not None:
            pc_map[fault_pc] = "fault"
        other_steps = 0
        deadline = time.monotonic() + timeout_sec
        while other_steps <= max_other_steps:
            rem = max(0.1, deadline - time.monotonic())
            cpu, hit_pc, hit_label, regs = self.wait_for_bp(pc_map, timeout_sec=rem, disarm_on_hit=True)
            if hit_label == "fault":
                raise RuntimeError(f"Hit fault BP {hit_pc:#x} on CPU {cpu} waiting for {label}")
            if regs.get("X19") == target_x19:
                return cpu, regs, other_steps
            other_steps += 1
            self.gdb.step_cpu(cpu)
        raise RuntimeError(f"{label} exceeded {max_other_steps} non-matching channel stops")
