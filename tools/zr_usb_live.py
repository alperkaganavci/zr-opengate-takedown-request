#!/usr/bin/env python3
"""Live USB cable link for the Nikon ZR service-mode read procedure.

This is the only file in this repository that talks to a real camera. It puts a
pyusb transport under the offline, default-deny protocol model in
`tools/usb_service_protocol.py`. Each command passes `encode_command` before it
reaches the cable, and `UsbPtpTransport.exchange` checks the bytes one more
time. Thus this program cannot send `0x94FE`, `0xF033`, `0xF100..0xFFFF`,
`0x95E0..0x95E3` or `0x92F0`.

`AGENTS.md` Rule 3: each command to the camera needs the approval of the owner
for that command. The CLI has one mode for each approval step:

  list      Show Nikon USB devices. No interface claim. No PTP command.
  identify  GetDeviceInfo only. This is the standard first command of each
            photo program. No session. No vendor command. No camera change.
  probe     Enter service mode (0x94FD/0xF001), then leave it (0xF002). Needs
            --approve-probe. Sends no memory read.
  read      Bounded 0x94FF/0xF032 memory read inside one explicit window. Needs
            --approve-read, --window START END, --address and --length. Output
            goes to the gitignored captures/ folder only.
  tasks     Read the task tables of the firmware in one service session: the
            region of the task tables, and the start of the stack of each saved
            context. Reads only. Needs --approve-tasks. Output goes to the
            gitignored captures/ folder only.
            The report on stdout holds addresses only, no memory bytes.
  decode-tasks
            Parse a task capture file. No USB. No camera. Needs --capture FILE.
  threads   Read the kernel thread table of the firmware in one service session: the
            pointer table of the kernel, the registry of the object layer, one control
            block and one task block for each thread, the name, the object that a
            thread waits on (its id, its name, the owner of a mutex), and the start of
            the stack. Reads only. Needs --approve-threads. Output goes to the gitignored
            captures/ folder only. The report on stdout holds addresses and decoded
            fields only, no memory bytes.
  decode-threads
            Parse a thread capture file. No USB. No camera. Needs --capture FILE.

pyusb loads only when a mode runs. An import of this module does not load USB.

Exit codes: 0 success, 2 refused or failed.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import struct
import subprocess
import sys
import time
from typing import Any

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools import usb_service_protocol as proto
from tools import zr_task_table as tasks
from tools import zr_thread_table as threads

CAPTURES_DIR = Path(__file__).resolve().parent.parent / "captures"
DEFAULT_TIMEOUT_MS = 5000
MIN_TIMEOUT_MS = 250
MAX_TIMEOUT_MS = 60000
DEFAULT_READ_SIZE = 1024
STILL_IMAGE_BULK = 0x02
USB_SPEED_NAMES = {1: "low", 2: "full", 3: "high", 4: "super", 5: "superplus"}
ADDRESS_LABEL_RE = re.compile(r"[A-Za-z0-9_.-]{1,32}")
TASKS_WINDOW_LABEL = "task tables and the stacks they name"
THREADS_WINDOW_LABEL = "kernel thread table and the stacks of the threads"
CLAIM_RETRY_S = 0.2  # the same value as in tools/zr_usb_send_plan.py
TASKS_ERRORS = (
    proto.TransportError,
    proto.ProtocolStateError,
    proto.ProtocolFramingError,
    proto.ProtocolConsistencyError,
    PermissionError,
    OSError,
)
SERVICE_OPCODES: dict[str, int] = {
    "0x94fd": proto.VENDOR_CONTROL,
    "0x94fe": proto.VENDOR_WRITE_FORBIDDEN,
    "0x94ff": proto.VENDOR_READ,
}
PROBE_WINDOW = proto.AddressRange(0, 1, "probe sends no memory read")
PTP_AGENT_MARKER = "ptpcamera"
BUSY_INTERFACE_TEXT = "another program holds it"
PTP_AGENT_HINT = (
    "hint: on macOS the photo-import agent holds the camera. Run this mode with"
    " --stop-ptp-agent, or stop it yourself with: sudo killall PTPCamera"
)


def parse_device_info_operations(raw: bytes) -> tuple[int, ...]:
    """Return the PTP OperationsSupported array of a DeviceInfo dataset."""
    buf = bytes(raw)
    pos = 0

    def take(count: int) -> bytes:
        nonlocal pos
        if pos + count > len(buf):
            raise proto.ProtocolFramingError(f"truncated DeviceInfo dataset at byte {pos}")
        chunk = buf[pos : pos + count]
        pos += count
        return chunk

    take(2)  # StandardVersion
    take(4)  # VendorExtensionID
    take(2)  # VendorExtensionVersion
    take(2 * take(1)[0])  # VendorExtensionDescription: code units after the count byte
    take(2)  # FunctionalMode
    count = struct.unpack("<I", take(4))[0]
    if count > proto.MAX_CONTAINER_BYTES // 2:
        raise proto.ProtocolFramingError(f"DeviceInfo array count overflow: {count}")
    items = take(count * 2)
    return struct.unpack(f"<{count}H", items) if count else ()


class UsbPtpTransport:
    """pyusb Still Image bulk transport with taint-on-error semantics.

    `device` is a claimed pyusb device. `releaser` releases the interface. Both
    can be test doubles: nothing here needs the real `usb` package.
    """

    def __init__(
        self,
        *,
        device: Any,
        bulk_out: int,
        bulk_in: int,
        read_size: int = DEFAULT_READ_SIZE,
        timeout_ms: int = DEFAULT_TIMEOUT_MS,
        releaser: Any = None,
        description: dict[str, object] | None = None,
    ) -> None:
        self._device = device
        self._bulk_out = bulk_out
        self._bulk_in = bulk_in
        self._read_size = read_size
        self._timeout_ms = timeout_ms
        self._releaser = releaser
        self.description = dict(description or {})
        self._rx = bytearray()
        self.usable = True

    @staticmethod
    def _guard(command_bytes: bytes) -> None:
        """Last gate before the cable: the bytes must be an allowlisted read command."""
        try:
            parsed = proto.decode_container(command_bytes)
            rebuilt = proto.encode_command(parsed.transaction_id, parsed.code, parsed.params)
        except Exception as exc:
            raise proto.TransportError(
                "refused: the command is not an allowlisted read command"
            ) from exc
        if rebuilt != bytes(command_bytes):
            raise proto.TransportError(
                "refused: the command bytes differ from the allowlisted form"
            )

    def _transmit(self, payload: bytes) -> None:
        try:
            written = int(self._device.write(self._bulk_out, payload, self._timeout_ms))
        except Exception as exc:
            raise proto.TransportError(f"USB bulk-out failed: {exc}") from exc
        if written != len(payload):
            raise proto.TransportError(f"short USB write: {written} of {len(payload)} bytes")

    def _receive(self) -> None:
        try:
            chunk = bytes(self._device.read(self._bulk_in, self._read_size, self._timeout_ms))
        except Exception as exc:
            raise proto.TransportError(f"USB bulk-in failed: {exc}") from exc
        if not chunk:
            raise proto.TransportError("USB bulk-in returned no data")
        self._rx.extend(chunk)

    def _read_container(self) -> bytes:
        while len(self._rx) < proto.PTP_HEADER.size:
            self._receive()
        length = struct.unpack_from("<I", self._rx, 0)[0]
        if not proto.PTP_HEADER.size <= length <= proto.MAX_CONTAINER_BYTES:
            raise proto.ProtocolFramingError(f"invalid PTP container length {length}")
        while len(self._rx) < length:
            self._receive()
        container = bytes(self._rx[:length])
        del self._rx[:length]
        return container

    def exchange(self, command_bytes: bytes) -> tuple[bytes | None, bytes]:
        """Transmit one Command container and return optional Data + Response bytes."""
        try:
            self._guard(command_bytes)
        except Exception:
            self.usable = False
            raise
        if not self.usable:
            raise proto.TransportError("the link is tainted: refusing to transmit")
        try:
            self._transmit(bytes(command_bytes))
            first = self._read_container()
            first_kind = struct.unpack_from("<H", first, 4)[0]
            if first_kind == proto.CONTAINER_DATA:
                second = self._read_container()
                second_kind = struct.unpack_from("<H", second, 4)[0]
                if second_kind != proto.CONTAINER_RESPONSE:
                    raise proto.ProtocolFramingError(
                        f"expected Response container (3), got kind={second_kind}"
                    )
                return first, second
            if first_kind == proto.CONTAINER_RESPONSE:
                return None, first
            raise proto.ProtocolFramingError(f"unexpected PTP container kind {first_kind}")
        except Exception:
            self.usable = False
            raise

    def release_interface(self) -> None:
        """Release the host handle. This sends no PTP command."""
        device, self._device = self._device, None
        releaser, self._releaser = self._releaser, None
        if device is None or releaser is None:
            return
        try:
            releaser(device)
        except Exception:
            pass  # a failed release must not hide the first error


def _ptp_interface(device: Any) -> Any | None:
    try:
        configuration = device.get_active_configuration()
    except Exception as exc:
        raise proto.TransportError(
            "cannot read the USB configuration of a Nikon device"
        ) from exc
    for interface in configuration:
        klass = (
            getattr(interface, "bInterfaceClass", None),
            getattr(interface, "bInterfaceSubClass", None),
            getattr(interface, "bInterfaceProtocol", None),
        )
        if klass == proto.PTP_INTERFACE_CLASS:
            return interface
    return None


def resolve_ptp_endpoints(interface: Any) -> tuple[int, int, int]:
    """Return (bulk_out, bulk_in, read_size) of a USB Still Image interface."""
    bulk_out = bulk_in = None
    in_packet = 0
    for item in interface:
        if isinstance(item, tuple):  # older pyusb yields (address, attributes)
            address, attributes = item
        else:
            address = getattr(item, "bEndpointAddress", 0)
            attributes = getattr(item, "bmAttributes", 0)
        if int(attributes) & 0x03 != STILL_IMAGE_BULK:
            continue
        if int(address) & 0x80:
            if bulk_in is None:
                bulk_in = int(address)
                in_packet = int(getattr(item, "wMaxPacketSize", 0) or 0)
        elif bulk_out is None:
            bulk_out = int(address)
    if bulk_out is None or bulk_in is None:
        raise proto.TransportError("the Still Image interface has no bulk endpoint pair")
    read_size = in_packet if in_packet >= 512 else DEFAULT_READ_SIZE
    return bulk_out, bulk_in, read_size


def _describe_device(usb: Any, device: Any, interface: Any) -> dict[str, Any]:
    release = int(getattr(device, "bcdDevice", 0) or 0)
    try:
        product = str(usb.util.get_string(device, device.iProduct))
    except Exception:
        product = ""
    try:
        speed = USB_SPEED_NAMES.get(int(device.speed), "unknown")
    except Exception:
        speed = "unknown"
    return {
        "device": device,
        "interface": interface,
        "vendor_id": int(device.idVendor),
        "product_id": int(device.idProduct),
        "device_release": f"0x{release:04x}",
        "product": product.strip(),
        "usb_speed": speed,
    }


def find_nikon_devices(usb: Any) -> list[dict[str, Any]]:
    """List Nikon devices with a USB Still Image (PTP) interface. Nothing is claimed."""
    try:
        found = usb.core.find(find_all=True, idVendor=proto.NIKON_USB_VID)
    except Exception as exc:
        raise proto.TransportError(f"USB enumeration failed: {exc}") from exc
    described: list[dict[str, Any]] = []
    for device in found:
        interface = _ptp_interface(device)
        if interface is not None:
            described.append(_describe_device(usb, device, interface))
    return described


def open_nikon_transport(
    usb: Any,
    *,
    product_id: int | None = None,
    timeout_ms: int = DEFAULT_TIMEOUT_MS,
    transport_cls: type[UsbPtpTransport] = UsbPtpTransport,
    transport_kwargs: dict[str, Any] | None = None,
) -> UsbPtpTransport:
    """Find one Nikon PTP camera, claim its Still Image interface, return a transport.

    The read CLI never passes ``transport_cls``: it gets the read-only transport.
    Only the plan sender passes its approved-write subclass.
    """
    candidates = find_nikon_devices(usb)
    if product_id is not None:
        candidates = [item for item in candidates if item["product_id"] == product_id]
    if not candidates:
        raise proto.TransportError(
            "no Nikon PTP camera found on USB. Check that the camera is on and that"
            " it uses its file-transfer USB mode"
        )
    if len(candidates) > 1:
        raise proto.TransportError(
            "more than one Nikon device found. Pass --product-id"
            f" {[f'0x{item['product_id']:04x}' for item in candidates]}"
        )
    chosen = candidates[0]
    device = chosen["device"]
    interface = chosen["interface"]
    number = int(getattr(interface, "bInterfaceNumber", 0))
    bulk_out, bulk_in, read_size = resolve_ptp_endpoints(interface)
    try:
        usb.util.claim_interface(device, number)
    except Exception as exc:
        try:
            usb.util.dispose_resources(device)
        except Exception:
            pass
        raise proto.TransportError(
            f"cannot claim the camera interface: {BUSY_INTERFACE_TEXT} ({exc})"
        ) from exc

    def release(handle: Any) -> None:
        try:
            usb.util.release_interface(handle, number)
        finally:
            usb.util.dispose_resources(handle)

    description = {
        key: value for key, value in chosen.items() if key not in ("device", "interface")
    }
    return transport_cls(
        device=device,
        bulk_out=bulk_out,
        bulk_in=bulk_in,
        read_size=read_size,
        timeout_ms=timeout_ms,
        releaser=release,
        description=description,
        **(transport_kwargs or {}),
    )


def open_transport_with_wait(open_transport: Any, usb: Any, *, wait_s: float, **kwargs: Any) -> Any:
    """Claim the camera, and retry for `wait_s` seconds. Nothing is sent here.

    macOS starts its photo-import agent when a camera appears on USB. The agent
    needs one to two seconds. A caller that waits here claims the camera first
    after a cable replug. Each attempt enumerates and claims the interface only.
    """
    deadline = time.monotonic() + max(0.0, wait_s)
    while True:
        try:
            return open_transport(usb, **kwargs)
        except proto.TransportError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(CLAIM_RETRY_S)


def wait_for_replug(find_devices: Any, usb: Any, *, wait_s: float, product_id: int | None = None) -> bool:
    """Wait until the camera is absent from USB. Nothing is sent and nothing is claimed.

    Only a cable replug clears a PTP session that the macOS photo-import agent
    left open on the camera. A caller that waits here sees the camera leave
    first. `open_transport_with_wait` then claims it when it appears again.
    Return False when the camera stays for `wait_s` seconds.
    """
    deadline = time.monotonic() + max(0.0, wait_s)
    while True:
        present = any(
            product_id is None or int(item["product_id"]) == product_id
            for item in find_devices(usb)
        )
        if not present:
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(CLAIM_RETRY_S)


def ptp_agent_pids() -> list[int]:
    """Host check only: PIDs of photo-import processes that can hold a camera."""
    try:
        listing = subprocess.run(
            ["ps", "-axo", "pid=,comm="],
            capture_output=True,
            text=True,
            check=False,
            timeout=10,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    pids: list[int] = []
    for line in listing.splitlines():
        pid, _, name = line.strip().partition(" ")
        if pid.isdigit() and PTP_AGENT_MARKER in name.lower():
            pids.append(int(pid))
    return pids


def stop_ptp_agents() -> list[dict[str, object]]:
    """Send SIGTERM to the photo-import processes. The owner approves this with a flag."""
    results: list[dict[str, object]] = []
    for pid in ptp_agent_pids():
        try:
            os.kill(pid, signal.SIGTERM)
            results.append({"pid": pid, "result": "SIGTERM sent"})
        except OSError as exc:
            results.append({"pid": pid, "result": f"not stopped: {exc.strerror or exc}"})
    return results


def run_list(usb: Any) -> dict[str, object]:
    """Show Nikon USB devices. No interface claim and no PTP command."""
    devices = [
        {key: value for key, value in item.items() if key not in ("device", "interface")}
        for item in find_nikon_devices(usb)
    ]
    pids = ptp_agent_pids()
    return {
        "ptp_commands_sent": 0,
        "devices": devices,
        "ptp_agent_pids": pids,
        "ptp_agent_hint": PTP_AGENT_HINT if pids else "",
    }


def run_identify(
    usb: Any,
    *,
    product_id: int | None = None,
    timeout_ms: int = DEFAULT_TIMEOUT_MS,
) -> dict[str, object]:
    """Send GetDeviceInfo only, then release the interface. No session, no vendor command."""
    transport = open_nikon_transport(usb, product_id=product_id, timeout_ms=timeout_ms)
    try:
        raw_data, raw_resp = transport.exchange(
            proto.encode_command(0, proto.GET_DEVICE_INFO, ())
        )
        data = proto.decode_container(raw_data, expected_tid=0)
        resp = proto.decode_container(raw_resp, expected_tid=0)
        if (
            data.kind != proto.CONTAINER_DATA
            or data.code != proto.GET_DEVICE_INFO
            or resp.kind != proto.CONTAINER_RESPONSE
            or resp.code != proto.PTP_OK
            or resp.params != ()
        ):
            raise proto.ProtocolStateError(f"GetDeviceInfo (0x1001) failed: 0x{resp.code:04x}")
        payload = data.payload
        strings = proto.parse_device_info_strings(payload)
        operations = parse_device_info_operations(payload)
    finally:
        transport.release_interface()
    return {
        "transport": transport.description,
        "ptp_commands_sent": 1,
        "vendor_commands_sent": 0,
        "manufacturer": strings["manufacturer"],
        "model": strings["model"],
        "device_version": strings["device_version"],
        "vendor_extension_description": strings["vendor_extension_description"],
        "serial_number_withheld": bool(strings["serial"]),
        "operations_count": len(operations),
        "service_opcodes": {
            name: code in operations for name, code in SERVICE_OPCODES.items()
        },
        "vendor_operations": [f"0x{code:04x}" for code in operations if code >= 0x9000],
        "device_info_sha256": hashlib.sha256(payload).hexdigest(),
    }


def run_probe(
    usb: Any,
    *,
    product_id: int | None = None,
    timeout_ms: int = DEFAULT_TIMEOUT_MS,
) -> dict[str, object]:
    """Enter service mode and leave it. Sends no memory read."""
    transport = open_nikon_transport(usb, product_id=product_id, timeout_ms=timeout_ms)
    collector = proto.ServiceModeCollector(transport, windows=(PROBE_WINDOW,))
    device_info: dict[str, str] = {}
    error = ""
    try:
        device_info = collector.probe_service_mode()
    except (
        proto.TransportError,
        proto.ProtocolStateError,
        proto.ProtocolFramingError,
    ) as exc:
        error = f"{type(exc).__name__}: {exc}"
    entered_and_left = (
        error == ""
        and collector.maintenance_session is proto.SessionOwnership.CLOSE_ACKNOWLEDGED
    )
    return {
        "transport": transport.description,
        "entered_and_left": entered_and_left,
        "memory_reads_sent": 0,
        "maintenance_session": collector.maintenance_session.value,
        "standard_session": collector.standard_session.value,
        "link_usable_after_run": collector.transport_usable,
        "model": device_info.get("model", ""),
        "device_version": device_info.get("device_version", ""),
        "error": error,
    }


def assert_capture_path(path: Path) -> Path:
    """Accept only a new file inside the gitignored captures/ folder."""
    resolved = path.expanduser().resolve()
    root = CAPTURES_DIR.resolve()
    if root not in resolved.parents:
        raise PermissionError(f"capture output must be a file inside {root}")
    if resolved.exists():
        raise FileExistsError(f"capture output exists: {resolved}")
    return resolved


def default_capture_path(address: int, length: int, label: str) -> Path:
    return CAPTURES_DIR / f"read-0x{address:x}-{length}-{label}.bin"


def run_read(
    usb: Any,
    *,
    product_id: int | None = None,
    timeout_ms: int = DEFAULT_TIMEOUT_MS,
    window: tuple[int, int],
    address: int,
    length: int,
    label: str,
    out: Path | None = None,
    passes: int = proto.DEFAULT_READ_PASSES,
) -> dict[str, object]:
    """Read [address, address + length) inside one approved window. Fail closed.

    `passes` 2 (default): each chunk is read twice and must agree. `passes` 1: each
    chunk is read once, for a capture against time.
    """
    if not ADDRESS_LABEL_RE.fullmatch(label):
        raise PermissionError(f"invalid label: {label!r}")
    if passes not in (1, proto.DEFAULT_READ_PASSES):
        raise ValueError("passes must be 1 or 2")
    approved = proto.AddressRange(window[0], window[1], label)
    proto.assert_span_allowed(address, length, (approved,))
    target = assert_capture_path(
        out if out is not None else default_capture_path(address, length, label)
    )
    transport = open_nikon_transport(usb, product_id=product_id, timeout_ms=timeout_ms)
    collector = proto.ServiceModeCollector(transport, windows=(approved,))
    receipt = collector.read_window(address, length, passes=passes)
    target.parent.mkdir(parents=True, exist_ok=True)
    with open(target, "xb") as handle:
        handle.write(receipt.data)
    summary: dict[str, object] = {
        "transport": transport.description,
        "address": f"0x{receipt.address:x}",
        "length": receipt.length,
        "chunk_count": receipt.chunk_count,
        "passes": passes,
        "sha256": receipt.sha256,
        "atomic_snapshot": receipt.atomic_snapshot,
        "model": receipt.device_info.get("model", ""),
        "device_version": receipt.device_info.get("device_version", ""),
        "output": str(target),
    }
    with open(target.with_name(target.name + ".receipt.json"), "x", encoding="utf-8") as handle:
        json.dump(summary, handle, indent=2)
        handle.write("\n")
    return summary


def default_tasks_capture_path(label: str) -> Path:
    return CAPTURES_DIR / f"tasks-{label}.bin"


def default_threads_capture_path(label: str) -> Path:
    return CAPTURES_DIR / f"threads-{label}.bin"


def _run_table_read(
    usb: Any,
    module: Any,
    *,
    window_label: str,
    default_path: Any,
    product_id: int | None = None,
    timeout_ms: int = DEFAULT_TIMEOUT_MS,
    stack_bytes: int,
    passes: int = 1,
    label: str,
    out: Path | None = None,
    wait_s: float = 0.0,
    replug: bool = False,
    transport: Any = None,
) -> dict[str, object]:
    """Read one table of the firmware in one service session. Reads only. Fail closed.

    `module` is `tools.zr_task_table` or `tools.zr_thread_table`. Its `collect` makes
    the plan. The raw spans go to a new file in captures/. The report holds addresses
    only. An error stops the plan. The capture and the report keep what came before
    the error.

    `passes` 1 is the default here. The tables of a camera change while the read
    runs. With 2 passes, the first change stops the plan.

    `wait_s` above 0: retry the claim of the camera for that many seconds, and
    send nothing while it waits. `replug`: first wait until the camera leaves
    USB. Use both before a stage on macOS (see `.claude/memory/macos-ptp-agent.md`).

    `transport`: a cable transport that a caller already holds (the session tool
    `tools/zr_usb_session.py`). Then this function claims nothing and waits for
    nothing. The session opens and closes on that transport.
    """
    if not ADDRESS_LABEL_RE.fullmatch(label):
        raise PermissionError(f"invalid label: {label!r}")
    module.check_stack_bytes(stack_bytes)
    if passes not in (1, proto.DEFAULT_READ_PASSES):
        raise ValueError("passes must be 1 or 2")
    target = assert_capture_path(out if out is not None else default_path(label))
    approved = proto.AddressRange(module.WORK_LOW, module.WORK_HIGH, window_label)
    table: dict[str, Any] = {}
    reader: proto.SpanReader | None = None
    error = ""
    if transport is None:
        if replug and not wait_for_replug(
            find_nikon_devices, usb, wait_s=wait_s, product_id=product_id
        ):
            raise proto.TransportError(
                f"no cable replug: the camera stayed on USB for {wait_s:g} seconds."
                " Pull the cable out and put it in again"
            )
        transport = open_transport_with_wait(
            open_nikon_transport, usb, wait_s=wait_s, product_id=product_id, timeout_ms=timeout_ms
        )
    collector = proto.ServiceModeCollector(transport, windows=(approved,))
    target.parent.mkdir(parents=True, exist_ok=True)
    with tasks.CaptureWriter(
        target,
        {
            "label": label,
            "passes": passes,
            "stack_bytes": stack_bytes,
            "work_window": [hex(module.WORK_LOW), hex(module.WORK_HIGH)],
        },
    ) as sink:
        try:
            with collector.open_reads(passes=passes) as open_reader:
                reader = open_reader

                def recorded_read(address: int, length: int) -> bytes:
                    data = open_reader.read(address, length)
                    sink.record(address, data)
                    return data

                module.collect(recorded_read, stack_bytes=stack_bytes, report=table)
        except TASKS_ERRORS as exc:
            error = f"{type(exc).__name__}: {exc}"
    summary: dict[str, object] = {
        "transport": transport.description,
        "label": label,
        "stack_bytes": stack_bytes,
        "passes": passes,
        "wait_for_camera_s": wait_s,
        "wait_for_replug": replug,
        "window": {"start": hex(approved.start), "end": hex(approved.end), "label": approved.label},
        "memory_reads_sent": reader.chunk_count if reader is not None else 0,
        "memory_bytes_read": reader.bytes_read if reader is not None else 0,
        "atomic_snapshot": False,
        "maintenance_session": collector.maintenance_session.value,
        "standard_session": collector.standard_session.value,
        "model": reader.device_info.get("model", "") if reader is not None else "",
        "device_version": reader.device_info.get("device_version", "") if reader is not None else "",
        "capture": str(target),
        "capture_bytes": target.stat().st_size,
        "capture_sha256": hashlib.sha256(target.read_bytes()).hexdigest(),
        "error": error,
    }
    summary.update(table)
    with open(target.with_name(target.name + ".receipt.json"), "x", encoding="utf-8") as handle:
        json.dump(summary, handle, indent=2)
        handle.write("\n")
    return summary


def run_tasks(
    usb: Any,
    *,
    product_id: int | None = None,
    timeout_ms: int = DEFAULT_TIMEOUT_MS,
    stack_bytes: int = tasks.STACK_BYTES_DEFAULT,
    passes: int = 1,
    label: str,
    out: Path | None = None,
    wait_s: float = 0.0,
    replug: bool = False,
) -> dict[str, object]:
    """Read the task table in one service session. Reads only. Fail closed.

    The plan is in `tools/zr_task_table.py`. The raw spans go to a new file in
    captures/. The report holds addresses only.
    """
    return _run_table_read(
        usb,
        tasks,
        window_label=TASKS_WINDOW_LABEL,
        default_path=default_tasks_capture_path,
        product_id=product_id,
        timeout_ms=timeout_ms,
        stack_bytes=stack_bytes,
        passes=passes,
        label=label,
        out=out,
        wait_s=wait_s,
        replug=replug,
    )


def run_threads(
    usb: Any,
    *,
    product_id: int | None = None,
    timeout_ms: int = DEFAULT_TIMEOUT_MS,
    stack_bytes: int = threads.STACK_BYTES_DEFAULT,
    passes: int = 1,
    label: str,
    out: Path | None = None,
    wait_s: float = 0.0,
    replug: bool = False,
) -> dict[str, object]:
    """Read the kernel thread table in one service session. Reads only. Fail closed.

    The plan is in `tools/zr_thread_table.py`: the pointer table of the kernel, the
    registry of the object layer, one control block and one task block for each
    thread, the name, and the start of the stack. The raw spans go to a new file in
    captures/. The report holds addresses and decoded fields only.
    """
    return _run_table_read(
        usb,
        threads,
        window_label=THREADS_WINDOW_LABEL,
        default_path=default_threads_capture_path,
        product_id=product_id,
        timeout_ms=timeout_ms,
        stack_bytes=stack_bytes,
        passes=passes,
        label=label,
        out=out,
        wait_s=wait_s,
        replug=replug,
    )


def run_decode_tasks(path: Path) -> dict[str, object]:
    """Parse a task capture file. No USB and no camera."""
    return tasks.decode_capture(path)


def run_decode_threads(path: Path) -> dict[str, object]:
    """Parse a thread capture file. No USB and no camera."""
    return threads.decode_capture(path)


def _load_usb() -> Any:
    try:
        import usb  # pyusb: loaded here only, never at module import
    except Exception as exc:
        raise proto.TransportError(
            "pyusb is not installed in this Python environment"
        ) from exc
    return usb


def _auto_int(text: str) -> int:
    return int(text, 0)


def _timeout_ms(text: str) -> int:
    value = int(text)
    if not MIN_TIMEOUT_MS <= value <= MAX_TIMEOUT_MS:
        raise argparse.ArgumentTypeError(
            f"timeout must be {MIN_TIMEOUT_MS}..{MAX_TIMEOUT_MS} ms"
        )
    return value


def _add_link_options(mode: argparse.ArgumentParser) -> None:
    mode.add_argument(
        "--product-id",
        type=_auto_int,
        default=None,
        help="USB product ID of one camera, for example 0x0458",
    )
    mode.add_argument(
        "--timeout-ms",
        type=_timeout_ms,
        default=DEFAULT_TIMEOUT_MS,
        help=f"USB timeout for each transfer (default {DEFAULT_TIMEOUT_MS})",
    )
    mode.add_argument(
        "--stop-ptp-agent",
        action="store_true",
        help="stop the macOS photo-import processes before the link opens",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="zr_usb_live.py",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    modes = parser.add_subparsers(dest="mode", required=True, metavar="MODE")

    list_mode = modes.add_parser("list", help="show Nikon USB devices (no PTP command)")
    list_mode.add_argument("--json", action="store_true", help="emit JSON output")

    identify = modes.add_parser(
        "identify", help="GetDeviceInfo only (no session, no vendor command)"
    )
    _add_link_options(identify)
    identify.add_argument("--json", action="store_true", help="emit JSON output")

    probe = modes.add_parser(
        "probe", help="enter service mode and leave it (no memory read)"
    )
    _add_link_options(probe)
    probe.add_argument("--json", action="store_true", help="emit JSON output")
    probe.add_argument(
        "--approve-probe",
        action="store_true",
        required=True,
        help="the owner approved 0x94FD/0xF001 and 0x94FD/0xF002",
    )

    read = modes.add_parser("read", help="bounded 0x94FF/0xF032 memory read")
    _add_link_options(read)
    read.add_argument("--json", action="store_true", help="emit JSON output")
    read.add_argument(
        "--approve-read",
        action="store_true",
        required=True,
        help="the owner approved this 0x94FF/0xF032 read",
    )
    read.add_argument(
        "--window",
        nargs=2,
        type=_auto_int,
        required=True,
        metavar=("START", "END"),
        help="the one approved address window, half-open [START, END)",
    )
    read.add_argument("--address", type=_auto_int, required=True, help="first byte to read")
    read.add_argument("--length", type=_auto_int, required=True, help="number of bytes")
    read.add_argument(
        "--label", default="owner-approved", help="short label for the approved window"
    )
    read.add_argument(
        "--passes",
        type=int,
        choices=(1, proto.DEFAULT_READ_PASSES),
        default=proto.DEFAULT_READ_PASSES,
        help="2 (default): each chunk is read twice and must agree. 1: each chunk is read once, "
             "for a capture against time",
    )
    read.add_argument(
        "--out",
        type=Path,
        default=None,
        help=f"output file inside {CAPTURES_DIR} (default: a new file there)",
    )

    task_mode = modes.add_parser(
        "tasks",
        help="read the task table of the firmware in one service session (reads only)",
    )
    _add_link_options(task_mode)
    task_mode.add_argument("--json", action="store_true", help="emit JSON output")
    task_mode.add_argument(
        "--approve-tasks",
        action="store_true",
        required=True,
        help="the owner approved this read of the task table (0x94FF/0xF032 reads only)",
    )
    task_mode.add_argument(
        "--stack-bytes",
        type=_auto_int,
        default=tasks.STACK_BYTES_DEFAULT,
        help=f"stack bytes for each task, {tasks.STACK_BYTES_MIN}..{tasks.STACK_BYTES_MAX}"
        " in steps of 8 (default: 1024)",
    )
    task_mode.add_argument(
        "--passes",
        type=int,
        choices=(1, proto.DEFAULT_READ_PASSES),
        default=1,
        help="1 (default): each chunk is read once. 2: each chunk is read twice and must agree. "
        "The tasks of a camera change while the read runs, so 2 can stop the plan.",
    )
    task_mode.add_argument(
        "--label", default="task-table", help="short label for the capture file"
    )
    task_mode.add_argument(
        "--wait-for-camera",
        type=float,
        default=0.0,
        metavar="SECONDS",
        help="retry the interface claim for this many seconds while the camera is absent"
        " or held (use after a cable replug). Nothing is sent while it waits",
    )
    task_mode.add_argument(
        "--wait-for-replug",
        action="store_true",
        help="with --wait-for-camera SECONDS, first wait until the camera is absent from"
        " USB, then claim it when it appears again. Use before the stage on macOS."
        " Nothing is sent and nothing is claimed while it waits",
    )
    task_mode.add_argument(
        "--out",
        type=Path,
        default=None,
        help=f"output file inside {CAPTURES_DIR} (default: a new file there)",
    )

    thread_mode = modes.add_parser(
        "threads",
        help="read the kernel thread table of the firmware in one service session (reads only)",
    )
    _add_link_options(thread_mode)
    thread_mode.add_argument("--json", action="store_true", help="emit JSON output")
    thread_mode.add_argument(
        "--approve-threads",
        action="store_true",
        required=True,
        help="the owner approved this read of the thread table (0x94FF/0xF032 reads only)",
    )
    thread_mode.add_argument(
        "--stack-bytes",
        type=_auto_int,
        default=threads.STACK_BYTES_DEFAULT,
        help=f"stack bytes for each thread, {threads.STACK_BYTES_MIN}..{threads.STACK_BYTES_MAX}"
        " in steps of 8 (default: 1024)",
    )
    thread_mode.add_argument(
        "--passes",
        type=int,
        choices=(1, proto.DEFAULT_READ_PASSES),
        default=1,
        help="1 (default): each chunk is read once. 2: each chunk is read twice and must agree. "
        "The tables of a camera change while the read runs, so 2 can stop the plan.",
    )
    thread_mode.add_argument(
        "--label", default="thread-table", help="short label for the capture file"
    )
    thread_mode.add_argument(
        "--wait-for-camera",
        type=float,
        default=0.0,
        metavar="SECONDS",
        help="retry the interface claim for this many seconds while the camera is absent"
        " or held (use after a cable replug). Nothing is sent while it waits",
    )
    thread_mode.add_argument(
        "--wait-for-replug",
        action="store_true",
        help="with --wait-for-camera SECONDS, first wait until the camera is absent from"
        " USB, then claim it when it appears again. Use before the stage on macOS."
        " Nothing is sent and nothing is claimed while it waits",
    )
    thread_mode.add_argument(
        "--out",
        type=Path,
        default=None,
        help=f"output file inside {CAPTURES_DIR} (default: a new file there)",
    )

    decode = modes.add_parser(
        "decode-tasks", help="parse a task capture file (no USB, no camera)"
    )
    decode.add_argument(
        "--capture", type=Path, required=True, help="a capture file of the mode `tasks`"
    )
    decode.add_argument("--json", action="store_true", help="emit JSON output")

    decode_threads = modes.add_parser(
        "decode-threads", help="parse a thread capture file (no USB, no camera)"
    )
    decode_threads.add_argument(
        "--capture", type=Path, required=True, help="a capture file of the mode `threads`"
    )
    decode_threads.add_argument("--json", action="store_true", help="emit JSON output")
    return parser


def _emit(report: dict[str, object], as_json: bool) -> None:
    if as_json:
        print(json.dumps(report, indent=2))
        return
    for key, value in report.items():
        if isinstance(value, (dict, list)):
            print(f"{key}: {json.dumps(value)}")
        else:
            print(f"{key}: {value}")


def main(argv: list[str] | None = None, *, usb: Any = None) -> int:
    """Run one mode. `usb` is the `usb` package or a test double."""
    parser = build_parser()
    args = parser.parse_args(argv)
    if usb is None and args.mode not in ("decode-tasks", "decode-threads"):
        usb = _load_usb()
    link = {
        "product_id": getattr(args, "product_id", None),
        "timeout_ms": getattr(args, "timeout_ms", DEFAULT_TIMEOUT_MS),
    }
    try:
        if getattr(args, "stop_ptp_agent", False):
            for item in stop_ptp_agents():
                print(f"photo-import process: {item}", file=sys.stderr)
        if args.mode == "list":
            report, ok = run_list(usb), True
        elif args.mode == "identify":
            report, ok = run_identify(usb, **link), True
        elif args.mode == "probe":
            report = run_probe(usb, **link)
            ok = bool(report["entered_and_left"])
        elif args.mode == "tasks":
            report = run_tasks(
                usb,
                stack_bytes=args.stack_bytes,
                passes=args.passes,
                label=args.label,
                out=args.out,
                wait_s=args.wait_for_camera,
                replug=args.wait_for_replug,
                **link,
            )
            ok = report["error"] == ""
        elif args.mode == "threads":
            report = run_threads(
                usb,
                stack_bytes=args.stack_bytes,
                passes=args.passes,
                label=args.label,
                out=args.out,
                wait_s=args.wait_for_camera,
                replug=args.wait_for_replug,
                **link,
            )
            ok = report["error"] == ""
        elif args.mode in ("decode-tasks", "decode-threads"):
            try:
                report = (
                    run_decode_tasks(args.capture)
                    if args.mode == "decode-tasks"
                    else run_decode_threads(args.capture)
                )
            except (OSError, ValueError, KeyError) as exc:
                print(f"error: {exc}", file=sys.stderr)
                return 2
            ok = "error" not in report
        else:
            report = run_read(
                usb,
                window=(args.window[0], args.window[1]),
                address=args.address,
                length=args.length,
                label=args.label,
                out=args.out,
                passes=args.passes,
                **link,
            )
            ok = True
    except (
        proto.TransportError,
        proto.ProtocolStateError,
        proto.ProtocolFramingError,
        proto.ProtocolConsistencyError,
        PermissionError,
        FileExistsError,
        ValueError,
    ) as exc:
        print(f"error: {exc}", file=sys.stderr)
        if BUSY_INTERFACE_TEXT in str(exc):
            print(PTP_AGENT_HINT, file=sys.stderr)
        return 2
    _emit(report, args.json)
    return 0 if ok else 2


if __name__ == "__main__":
    sys.exit(main())
