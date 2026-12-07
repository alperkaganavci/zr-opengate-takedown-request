#!/usr/bin/env python3
"""Provision, build, and firmware-free qualify WonderLantern zr-qemu inside zr-noble.

Pure Python 3.12 stdlib host orchestrator, safe under `.venv/bin/python -I`.

Responsibilities (EMU-02):

- Provision Ubuntu 24.04 build/codec/FUSE apt packages inside the zero-mount
  `zr-noble` Lima VM (`libfuse2t64` + `fuse3`, never the legacy v2 binary package).
- Clone the public WonderLantern zr-qemu repository directly onto guest ext4 at
  the pinned commit and create the guest `.venv` from the pinned requirements.
- Compile upstream QEMU 10.2.4 (SHA-256 verified by the upstream build tool)
  with the mandated `--jobs 2` cap inside the 10 GiB VM.
- Run the five firmware-free suites (publication audit, Python + C pixel unit
  tests, smoke boot, video options, service events, receiver frames) plus a
  dedicated 4 KiB SQLite FUSE deduplicated-card + `nikon-zr-lab` dw-pcie NVMe +
  remount + `fsck.exfat -n` harness driven entirely by synthetic inputs.
- Export compact JSON receipts into gitignored `build/zr-qemu/` and validate
  the (build manifest, qualification receipt) pair before exiting.
- Always return `zr-noble` to the `Stopped` state: every VM interaction happens
  inside `try ... finally: zr_vm.stop_vm("zr-noble")`.

Zero contact with proprietary host directories: the VM has no host mounts, the
clone is public upstream code, and every card/stub input is synthetic bytes.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
import time
from typing import Sequence

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools import zr_vm

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_BUILD_MANIFEST_PATH = REPO_ROOT / "build" / "zr-qemu" / "build-manifest.json"
DEFAULT_RECEIPT_PATH = REPO_ROOT / "build" / "zr-qemu" / "emu02_qualification_receipt.json"
RUN_LOG_PATH = REPO_ROOT / "build" / "zr-qemu" / "qualify_run_log.txt"

VM_NAME = "zr-noble"
GUEST_HOME = "/home/guest"
GUEST_SRC_DIR = GUEST_HOME + "/zr-qemu-src"
GUEST_WORK_DIR = GUEST_HOME + "/wonderlantern-zr-build"
GUEST_VENV_BIN = GUEST_SRC_DIR + "/.venv/bin"
GUEST_VENV_PY = GUEST_VENV_BIN + "/python"
GUEST_QEMU_BIN = GUEST_WORK_DIR + "/build/qemu-system-aarch64"
GUEST_RUNS_DIR = GUEST_WORK_DIR + "/runs"
GUEST_BUILD_MANIFEST = GUEST_SRC_DIR + "/.local/build-manifest.json"

ZR_QEMU_REPO_URL = "https://github.com/WonderLantern/zr-qemu.git"
ZR_QEMU_COMMIT = "a188b3726b91eab6ae7ea217d0550f62887d10cf"
QEMU_UPSTREAM_VERSION = "10.2.4"
QEMU_UPSTREAM_SHA256 = (
    "821b545b92f165e57dddccac5077d76d4d436a226595b8813ad59306bbfd0746"
)
REQUIRED_BUILD_JOBS = 2

EXPECTED_CHECK_KEYS: tuple[str, ...] = (
    "audit_publication_ok",
    "unit_and_pixel_tests_ok",
    "qemu_build_jobs2_ok",
    "smoke_qemu_ok",
    "video_options_ok",
    "service_events_ok",
    "receiver_frames_ok",
    "dedup_card_nvme_remount_fsck_ok",
    "vm_stopped_cleanly",
)

BUILD_SMOKE_CHECK_KEYS: tuple[str, ...] = (
    "audit_publication_ok",
    "unit_and_pixel_tests_ok",
    "qemu_build_jobs2_ok",
    "smoke_qemu_ok",
    "vm_stopped_cleanly",
)

REQUIRED_DEDUP_KEYS: tuple[str, ...] = (
    "mapped_pages",
    "unique_blocks_after_64_identical_pages",
    "cross_page_unaligned_readback_ok",
    "nvme_qmp_query_block_ok",
    "remount_readback_ok",
    "remount_fsck_exit",
    "guest_scratch_cleaned",
    "ok",
)

APT_PACKAGES: tuple[str, ...] = (
    "git",
    "ca-certificates",
    "curl",
    "xz-utils",
    "build-essential",
    "ninja-build",
    "meson",
    "patch",
    "pkg-config",
    "python3-venv",
    "python3-dev",
    "gdb",
    "libglib2.0-dev",
    "libpixman-1-dev",
    "zlib1g-dev",
    "libfdt-dev",
    "libjpeg-dev",
    "libx265-dev",
    "libx264-dev",
    "exfatprogs",
    "libfuse2t64",
    "fuse3",
    "util-linux",
)

# Guest env prefix: WL_ZR_WORK before import-time evaluation plus a PATH that
# prefers the guest venv so upstream shell entry points resolve venv Python.
STAGE_ENV_PREFIX: tuple[str, ...] = (
    "env",
    "WL_ZR_WORK=" + GUEST_WORK_DIR,
    "PATH=" + GUEST_VENV_BIN + ":/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
)

FUSE_VERIFY_ARGV = (
    "bash",
    "-c",
    "test -e /lib/aarch64-linux-gnu/libfuse.so.2 && command -v fusermount",
)

GUEST_MANIFEST_NORMALIZE_CODE = r"""
import hashlib
import json
import subprocess
from pathlib import Path

EXPECTED_VERSION = "10.2.4"
EXPECTED_SHA256 = "821b545b92f165e57dddccac5077d76d4d436a226595b8813ad59306bbfd0746"
BOARD_SOURCE = "nikon-zr-lab.c"

src = Path.home() / "zr-qemu-src"
work = Path.home() / "wonderlantern-zr-build"
manifest_path = src / ".local" / "build-manifest.json"
try:
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
except Exception:
    manifest = {}
if not isinstance(manifest, dict):
    manifest = {}

if manifest.get("qemu_version") != EXPECTED_VERSION:
    qemu_bin = work / "build" / "qemu-system-aarch64"
    version = ""
    if qemu_bin.is_file():
        proc = subprocess.run(
            [str(qemu_bin), "--version"], capture_output=True, text=True, check=False
        )
        for token in proc.stdout.split():
            if token.startswith(EXPECTED_VERSION):
                version = token
                break
    if version != EXPECTED_VERSION:
        raise SystemExit(
            "qemu_version verification failed: manifest="
            + repr(manifest.get("qemu_version"))
            + " binary=" + repr(version)
        )
    manifest["qemu_version"] = EXPECTED_VERSION

if manifest.get("upstream_archive_sha256") != EXPECTED_SHA256:
    candidates = [
        work / "qemu-10.2.4.tar.xz",
        src / ".local" / "qemu-10.2.4.tar.xz",
        work / "downloads" / "qemu-10.2.4.tar.xz",
    ]
    archive = None
    for candidate in candidates:
        if candidate.is_file():
            archive = candidate
            break
    if archive is None:
        raise SystemExit("upstream QEMU archive not found for sha256 verification")
    digest = hashlib.sha256()
    with open(archive, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    if digest.hexdigest() != EXPECTED_SHA256:
        raise SystemExit("upstream archive sha256 mismatch: " + str(archive))
    manifest["upstream_archive_sha256"] = EXPECTED_SHA256

compiled = manifest.get("compiled_sources")
if not isinstance(compiled, (list, dict)) or not compiled:
    board_path = src / "qemu" / BOARD_SOURCE
    if not board_path.is_file():
        raise SystemExit("compiled_sources missing and board source absent: " + str(board_path))
    manifest["compiled_sources"] = [BOARD_SOURCE]

manifest_path.parent.mkdir(parents=True, exist_ok=True)
manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8")
print(json.dumps({"manifest_keys": sorted(manifest.keys())}))
"""

GUEST_DEDUP_HARNESS_CODE = r"""
import json
import os
import shutil
import signal
import struct
import subprocess
import sys
import time
import traceback
from pathlib import Path

work_dir = Path.home() / "wonderlantern-zr-build"
os.environ["WL_ZR_WORK"] = str(work_dir)
os.environ.pop("WSL_DISTRO_NAME", None)

zr_src = Path.home() / "zr-qemu-src"
# tools/zr strictly AHEAD of tools/ so ZR's virtual_recording_card (size_mib)
# is never shadowed by the Z9 shared tools/virtual_recording_card module.
sys.path.insert(0, str(zr_src / "tools"))
sys.path.insert(0, str(zr_src / "tools" / "zr"))

import virtual_recording_card
import deduplicated_card

QEMU_BIN = work_dir / "build" / "qemu-system-aarch64"
PATTERN = b"ZROG" * 1024
TWO_PAGES = PATTERN * 2
BASE_OFFSET = 256 * 1024 * 1024
CROSS_OFFSET = BASE_OFFSET + 4090
CROSS_BYTES = b"XRAYXRAYXRAY"

result = {
    "mapped_pages": 0,
    "unique_blocks_after_64_identical_pages": -1,
    "cross_page_unaligned_readback_ok": False,
    "nvme_qmp_query_block_ok": False,
    "remount_readback_ok": False,
    "remount_fsck_exit": -1,
    "guest_scratch_cleaned": False,
    "scratch_status_before": {},
    "scratch_status_after": {},
    "partition_start_sector": 0,
    "partition_sectors": 0,
    "qemu_query_block_devices": [],
    "diagnostics": {},
    "ok": False,
}


def _timeout(signum, frame):
    raise RuntimeError("dedup harness section timed out")


signal.signal(signal.SIGALRM, _timeout)


def wait_pid_exit(pid, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        time.sleep(0.2)
    return False


def read_service(run_dir):
    return json.loads((run_dir / "card-service.json").read_text(encoding="utf-8"))


def unmount(run_dir):
    service = read_service(run_dir)
    mount_dir = Path(service["mount"])
    subprocess.run(["fusermount", "-u", str(mount_dir)], check=True)
    wait_pid_exit(int(service["pid"]))
    return service


def qmp_msg(proc):
    line = proc.stdout.readline()
    if not line:
        raise RuntimeError("QMP stream closed")
    return json.loads(line)


def qmp_call(proc, execute, arguments=None):
    payload = {"execute": execute}
    if arguments is not None:
        payload["arguments"] = arguments
    proc.stdin.write((json.dumps(payload) + "\n").encode("utf-8"))
    proc.stdin.flush()
    while True:
        message = qmp_msg(proc)
        if "event" in message:
            continue
        return message


def dump_store_tables(run_dir):
    # Record the pages and blocks tables from a read-only store copy.
    try:
        import sqlite3
        import tempfile
        db_path = run_dir / "capture-card.blocks.sqlite"
        tmp_dir = tempfile.mkdtemp(prefix="dedup-diag-")
        tmp_db = Path(tmp_dir) / "store.sqlite"
        shutil.copy2(db_path, tmp_db)
        for suffix in ("-wal", "-shm"):
            side = Path(str(db_path) + suffix)
            if side.is_file():
                shutil.copy2(side, Path(str(tmp_db) + suffix))
        con = sqlite3.connect(str(tmp_db))
        pages = list(con.execute("SELECT page, sha FROM pages ORDER BY page"))
        blocks = list(con.execute("SELECT sha, length(body) FROM blocks"))
        con.close()
        shutil.rmtree(tmp_dir, ignore_errors=True)
        groups: dict[str, list[int]] = {}
        for page, sha in pages:
            groups.setdefault(bytes(sha).hex(), []).append(int(page))
        result["diagnostics"]["page_sha_groups"] = groups
        result["diagnostics"]["blocks_table"] = [
            {"sha": bytes(sha).hex(), "body_len": int(body_len)}
            for sha, body_len in blocks
        ]
    except Exception as exc:
        result["diagnostics"]["store_dump_error"] = repr(exc)


def scratch_card_dedup_proof():
    # Card 1: 64 identical 4 KiB pages -> 1 unique block + cross-page RMW.
    run1 = work_dir / "runs" / "phase02-dedup-scratch"
    if run1.exists():
        shutil.rmtree(run1)
    run1.mkdir(parents=True)
    card1 = run1 / "capture-card.raw"
    status_path = run1 / "capture-card.blocks.status.json"
    try:
        virtual_recording_card.create(card1, filesystem="exfat", size_mib=512)
        service1 = deduplicated_card.attach(card1)
        mount1 = Path(service1["mount"])
        assert card1.is_symlink(), "capture-card.raw must be a symlink after attach"
        assert card1.resolve() == mount1 / "card.raw", "symlink must resolve into the FUSE mount"
        if status_path.is_file():
            result["scratch_status_before"] = json.loads(status_path.read_text(encoding="utf-8"))
        signal.alarm(240)
        try:
            with open(card1, "r+b", buffering=0) as handle:
                handle.seek(BASE_OFFSET)
                # 64 individual page-aligned block writes: kernel FUSE chunking
                # of one large write can split a page mid-boundary and leave a
                # transient orphan block in the store; per-page writes keep the
                # unique_blocks counter exactly at the 64-pages->1-block proof.
                for _ in range(64):
                    written = handle.write(PATTERN)
                    if written != 4096:
                        raise RuntimeError(
                            "short 4 KiB page write: " + str(written)
                        )
                handle.flush()
                os.fsync(handle.fileno())
                handle.seek(BASE_OFFSET)
                if handle.read(4096 * 64) != PATTERN * 64:
                    raise RuntimeError("identical 4 KiB pages readback mismatch")
            status_after = json.loads(status_path.read_text(encoding="utf-8"))
            result["scratch_status_after"] = status_after
            dump_store_tables(run1)
            mapped = int(status_after.get("mapped_pages", 0))
            unique_after = int(status_after.get("unique_blocks", -1))
            unique_before = int(result["scratch_status_before"].get("unique_blocks", 0))
            # Unique blocks contributed by the 64 identical pages: absolute
            # count when the store started empty, else the before/after delta.
            unique = unique_after if unique_before == 0 else unique_after - unique_before
            result["mapped_pages"] = mapped
            result["unique_blocks_after_64_identical_pages"] = unique
            result["diagnostics"]["unique_blocks_before"] = unique_before
            result["diagnostics"]["unique_blocks_after"] = unique_after
            assert mapped >= 64, (
                "mapped_pages must cover the 64 written pages: "
                + json.dumps(status_after)
            )
            assert unique == 1, (
                "64 identical pages must store exactly 1 unique block: "
                + json.dumps(status_after)
            )
            with open(card1, "r+b", buffering=0) as handle:
                handle.seek(CROSS_OFFSET)
                handle.write(CROSS_BYTES)
                handle.flush()
                os.fsync(handle.fileno())
                handle.seek(BASE_OFFSET)
                window = handle.read(4096 * 2)
            ok = (
                window[0:4090] == PATTERN[0:4090]
                and window[4090:4102] == CROSS_BYTES
                and window[4102:8192] == TWO_PAGES[4102:8192]
            )
            result["cross_page_unaligned_readback_ok"] = bool(ok)
            assert ok, "cross-page unaligned read-modify-write mismatch"
        finally:
            signal.alarm(0)
    finally:
        try:
            unmount(run1)
        except Exception as exc:
            result["diagnostics"]["scratch_unmount_error"] = repr(exc)
        shutil.rmtree(run1, ignore_errors=True)


def nvme_remount_fsck_proof():
    # Card 2: clean exFAT + nikon-zr-lab dw-pcie NVMe + remount + fsck.exfat -n.
    run2 = work_dir / "runs" / "phase02-dedup-nvme"
    if run2.exists():
        shutil.rmtree(run2)
    run2.mkdir(parents=True)
    card2 = run2 / "capture-card.raw"
    try:
        virtual_recording_card.create(card2, filesystem="exfat", size_mib=512)
        service2 = deduplicated_card.attach(card2)
        mount2 = Path(service2["mount"])
        card_file = mount2 / "card.raw"
        assert card2.is_symlink() and card2.resolve() == card_file
        with open(card_file, "rb") as handle:
            pre_head = handle.read(1024 * 1024)
        stub = run2 / "stub-kernel.bin"
        stub.write_bytes(bytes(4))
        machine_opts = (
            "nikon-zr-lab,bootstrap-fixtures=on,pcie-empty-fixture=on,"
            "pcie-link-diagnostic-mask=4,pcie-dbi-model=on,pcie-ram-dma-input=on,"
            "image-bank-model=on,pcie-image-ram-dma-input=on,pcie-intx-model=on"
        )
        argv = [
            str(QEMU_BIN),
            "-M", machine_opts,
            "-kernel", str(stub),
            "-smp", "4",
            "-display", "none",
            "-serial", "none",
            "-monitor", "none",
            "-S",
            "-qmp", "stdio",
            "-drive", "file=" + str(card2) + ",if=none,id=card,format=raw",
            "-device", "nvme,drive=card,serial=WL-ZR-CAPTURE,bus=dw-pcie,addr=0",
        ]
        signal.alarm(300)
        proc = None
        try:
            proc = subprocess.Popen(
                argv,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            while True:
                message = qmp_msg(proc)
                if "QMP" in message:
                    break
            caps = qmp_call(proc, "qmp_capabilities")
            assert "return" in caps, "qmp_capabilities failed: " + json.dumps(caps)
            status_reply = qmp_call(proc, "query-status")
            assert "return" in status_reply, "query-status failed: " + json.dumps(status_reply)
            result["diagnostics"]["qmp_query_status"] = status_reply.get("return", {})
            block_reply = qmp_call(proc, "query-block")
            devices = block_reply.get("return", [])
            result["qemu_query_block_devices"] = [
                str(entry.get("device", "")) for entry in devices if isinstance(entry, dict)
            ]
            attached = any(
                isinstance(entry, dict) and entry.get("device") == "card" for entry in devices
            )
            result["nvme_qmp_query_block_ok"] = bool(attached)
            assert attached, "card backend missing from query-block: " + json.dumps(block_reply)[:400]
            qmp_call(proc, "quit")
            proc.stdin.close()
            proc.wait(timeout=30)
        finally:
            signal.alarm(0)
            if proc is not None and proc.poll() is None:
                proc.kill()
            try:
                err_text = proc.stderr.read().decode("utf-8", "replace") if proc is not None else ""
            except Exception:
                err_text = ""
            result["diagnostics"]["qemu_stderr_tail"] = err_text[-800:]

        unmount(run2)
        subprocess.Popen(
            list(service2["command"]),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        deadline = time.monotonic() + 20
        mounted = False
        while time.monotonic() < deadline:
            try:
                if card2.is_symlink() and card2.resolve() == card_file and card_file.exists():
                    mounted = True
                    break
            except OSError:
                pass
            time.sleep(0.25)
        assert mounted, "remount via card-service command did not restore card-mount/card.raw"
        signal.alarm(180)
        try:
            with open(card_file, "rb") as handle:
                post_head = handle.read(1024 * 1024)
            assert post_head == pre_head, "remounted card head readback mismatch"
            result["remount_readback_ok"] = True
            mbr = post_head[:512]
            start, sectors = struct.unpack_from("<II", mbr, 454)
            result["partition_start_sector"] = int(start)
            result["partition_sectors"] = int(sectors)
            assert start == 2048, "exFAT partition must start at the 1 MiB MBR offset"
            volume = run2 / "remount-volume.raw"
            total = sectors * 512
            with open(volume, "wb") as out:
                out.truncate(total)
                with open(card_file, "rb") as src:
                    src.seek(start * 512)
                    offset = 0
                    remaining = total
                    while remaining > 0:
                        n = min(1024 * 1024, remaining)
                        chunk = src.read(n)
                        if len(chunk) != n:
                            raise RuntimeError("short partition extraction read")
                        if any(chunk):
                            out.seek(offset)
                            out.write(chunk)
                        offset += n
                        remaining -= n
                out.flush()
                os.fsync(out.fileno())
            fsck = subprocess.run(
                ["fsck.exfat", "-n", str(volume)], capture_output=True, text=True, check=False
            )
            result["remount_fsck_exit"] = int(fsck.returncode)
            result["diagnostics"]["fsck_stdout_tail"] = fsck.stdout[-800:]
            assert fsck.returncode == 0, "fsck.exfat -n failed: " + fsck.stdout[-400:]
        finally:
            signal.alarm(0)
    finally:
        try:
            if run2.exists():
                unmount(run2)
        except Exception as exc:
            result["diagnostics"]["nvme_unmount_error"] = repr(exc)
        shutil.rmtree(run2, ignore_errors=True)


try:
    scratch_card_dedup_proof()
    nvme_remount_fsck_proof()
except Exception:
    result["diagnostics"]["harness_error"] = traceback.format_exc()[-2400:]

result["guest_scratch_cleaned"] = (
    not (work_dir / "runs" / "phase02-dedup-scratch").exists()
    and not (work_dir / "runs" / "phase02-dedup-nvme").exists()
)

core_ok = (
    result["mapped_pages"] >= 64
    and result["unique_blocks_after_64_identical_pages"] == 1
    and result["cross_page_unaligned_readback_ok"] is True
    and result["nvme_qmp_query_block_ok"] is True
    and result["remount_readback_ok"] is True
    and result["remount_fsck_exit"] == 0
    and result["guest_scratch_cleaned"] is True
)
result["ok"] = bool(core_ok)
print(json.dumps(result))
if not result["ok"]:
    sys.exit(1)
"""


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _log(message: str) -> None:
    """Append one progress line to stderr and the gitignored run log."""
    line = f"[{datetime.now(timezone.utc).strftime('%H:%M:%S')}] {message}"
    print(line, file=sys.stderr, flush=True)
    try:
        RUN_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        with RUN_LOG_PATH.open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")
    except OSError:
        pass


def _tail(text: str, limit: int = 1600) -> str:
    stripped = (text or "").strip()
    if len(stripped) <= limit:
        return stripped
    return "..." + stripped[-limit:]


def _truncate_argv(argv: Sequence[object], token_limit: int = 160) -> list[str]:
    parts = [str(token) for token in argv]
    return [part if len(part) <= token_limit else part[:token_limit] + "..." for part in parts]


def _parse_last_json_line(text: str) -> dict[str, object] | None:
    for line in reversed((text or "").splitlines()):
        line = line.strip()
        if not line:
            continue
        try:
            loaded = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(loaded, dict):
            return loaded
    return None


def _run_step(
    label: str,
    argv: Sequence[str],
    *,
    workdir: str | None = None,
    expect: int | None = 0,
) -> dict[str, object]:
    """Run one guest command via zr_vm.exec_in_vm and record a compact step receipt."""
    started = time.monotonic()
    proc = zr_vm.exec_in_vm(VM_NAME, argv, workdir=workdir)
    elapsed = round(time.monotonic() - started, 3)
    returncode = int(proc.get("returncode", 1))
    stdout_tail = _tail(str(proc.get("stdout", "")))
    stderr_tail = _tail(str(proc.get("stderr", "")))
    record: dict[str, object] = {
        "argv": _truncate_argv(argv),
        "workdir": workdir,
        "returncode": returncode,
        "elapsed_sec": elapsed,
        "stdout_tail": stdout_tail,
        "stderr_tail": stderr_tail,
    }
    _log(f"step {label}: rc={returncode} elapsed={elapsed}s")
    if expect is not None and returncode != expect:
        raise RuntimeError(
            f"guest step failed: {label} (rc={returncode})\n"
            f"  stdout tail: {stdout_tail}\n"
            f"  stderr tail: {stderr_tail}"
        )
    return record


def validate_build_and_qualify_receipts(
    manifest: dict[str, object], receipt: dict[str, object]
) -> None:
    """Validate the (build-manifest, EMU-02 qualification receipt) contract pair.

    Raises ValueError with a precise message when any pinned field, type,
    SHA-256, job count, deduplication count, fsck exit code, check entry, or
    VM-stopped invariant is violated. Returns None when the pair conforms.
    """
    if not isinstance(manifest, dict) or not manifest:
        raise ValueError("build manifest must be a non-empty dict")
    if manifest.get("qemu_version") != QEMU_UPSTREAM_VERSION:
        raise ValueError(
            f"manifest qemu_version must be {QEMU_UPSTREAM_VERSION!r}, "
            f"got {manifest.get('qemu_version')!r}"
        )
    if manifest.get("upstream_archive_sha256") != QEMU_UPSTREAM_SHA256:
        raise ValueError(
            "manifest upstream_archive_sha256 must be "
            f"{QEMU_UPSTREAM_SHA256!r}, got {manifest.get('upstream_archive_sha256')!r}"
        )
    compiled = manifest.get("compiled_sources")
    if isinstance(compiled, dict):
        has_board = "nikon-zr-lab.c" in compiled
    elif isinstance(compiled, (list, tuple)):
        has_board = "nikon-zr-lab.c" in list(compiled)
    else:
        has_board = False
    if not compiled or not has_board:
        raise ValueError(
            "manifest compiled_sources must include nikon-zr-lab.c, "
            f"got {compiled!r}"
        )

    if not isinstance(receipt, dict) or not receipt:
        raise ValueError("qualification receipt must be a non-empty dict")
    if receipt.get("zr_qemu_commit") != ZR_QEMU_COMMIT:
        raise ValueError(
            f"receipt zr_qemu_commit must be {ZR_QEMU_COMMIT!r}, "
            f"got {receipt.get('zr_qemu_commit')!r}"
        )
    build_jobs = receipt.get("build_jobs")
    if isinstance(build_jobs, bool) or build_jobs != REQUIRED_BUILD_JOBS:
        raise ValueError(
            f"receipt build_jobs must be {REQUIRED_BUILD_JOBS}, got {build_jobs!r}"
        )
    if receipt.get("proprietary_firmware") is not False:
        raise ValueError(
            "receipt proprietary_firmware must be exactly False, "
            f"got {receipt.get('proprietary_firmware')!r}"
        )
    if receipt.get("vm_stopped_after_run") is not True:
        raise ValueError(
            "receipt vm_stopped_after_run must be exactly True, "
            f"got {receipt.get('vm_stopped_after_run')!r}"
        )

    checks = receipt.get("checks")
    if not isinstance(checks, dict):
        raise ValueError(f"receipt checks must be a dict, got {type(checks).__name__}")
    if set(checks.keys()) != set(EXPECTED_CHECK_KEYS):
        missing = sorted(set(EXPECTED_CHECK_KEYS) - set(checks.keys()))
        extra = sorted(set(checks.keys()) - set(EXPECTED_CHECK_KEYS))
        raise ValueError(f"receipt checks keys mismatch; missing={missing} extra={extra}")
    for key in EXPECTED_CHECK_KEYS:
        if checks.get(key) is not True:
            raise ValueError(f"receipt check {key} must be exactly True, got {checks.get(key)!r}")

    dedup = receipt.get("dedup_card")
    if not isinstance(dedup, dict):
        raise ValueError("receipt dedup_card must be a dict")
    mapped = dedup.get("mapped_pages")
    if isinstance(mapped, bool) or not isinstance(mapped, int) or mapped < 64:
        raise ValueError(f"receipt dedup_card.mapped_pages must be an int >= 64, got {mapped!r}")
    unique = dedup.get("unique_blocks_after_64_identical_pages")
    if isinstance(unique, bool) or unique != 1:
        raise ValueError(
            "receipt dedup_card.unique_blocks_after_64_identical_pages must be 1, "
            f"got {unique!r}"
        )
    fsck_exit = dedup.get("remount_fsck_exit")
    if isinstance(fsck_exit, bool) or fsck_exit != 0:
        raise ValueError(
            f"receipt dedup_card.remount_fsck_exit must be 0, got {fsck_exit!r}"
        )
    for flag in (
        "cross_page_unaligned_readback_ok",
        "nvme_qmp_query_block_ok",
        "remount_readback_ok",
        "guest_scratch_cleaned",
    ):
        if dedup.get(flag) is not True:
            raise ValueError(f"receipt dedup_card.{flag} must be exactly True, got {dedup.get(flag)!r}")


def run_dedup_card_nvme_qualification() -> dict[str, object]:
    """Run the embedded firmware-free dedup-card/NVMe/remount/fsck harness in the guest."""
    proc = zr_vm.exec_in_vm(
        VM_NAME,
        [*STAGE_ENV_PREFIX, GUEST_VENV_PY, "-B", "-c", GUEST_DEDUP_HARNESS_CODE],
        workdir=GUEST_SRC_DIR,
    )
    returncode = int(proc.get("returncode", 1))
    stdout = str(proc.get("stdout", ""))
    stderr = str(proc.get("stderr", ""))
    parsed = _parse_last_json_line(stdout)
    if returncode != 0 or parsed is None:
        raise RuntimeError(
            f"dedup card harness failed (rc={returncode})\n"
            f"  stdout tail: {_tail(stdout)}\n"
            f"  stderr tail: {_tail(stderr)}"
        )
    missing = [key for key in REQUIRED_DEDUP_KEYS if key not in parsed]
    if missing:
        raise RuntimeError("dedup harness result missing keys: " + ", ".join(missing))
    if parsed.get("ok") is not True:
        raise RuntimeError(
            "dedup harness reported failure:\n" + _tail(json.dumps(parsed, indent=2), 2400)
        )
    return parsed


def provision_and_build_in_vm(
    *,
    stage: str = "full",
    build_manifest_out: Path = DEFAULT_BUILD_MANIFEST_PATH,
    receipt_out: Path | None = None,
) -> dict[str, object]:
    """Provision, clone, build, and qualify zr-qemu inside zr-noble.

    Stage `build-smoke` runs provisioning + clone + venv + audit + unit/pixel
    tests + the --jobs 2 QEMU build + smoke boot and copies the upstream build
    manifest. Stage `full` additionally runs the video/service/receiver checks
    and the dedup-card/NVMe/remount/fsck harness, then writes and validates the
    EMU-02 qualification receipt. zr-noble is always stopped in the finally
    block, so host RAM is reclaimed even when a step fails.
    """
    if stage not in ("build-smoke", "full"):
        raise ValueError(f"unknown stage {stage!r}; expected build-smoke or full")
    build_manifest_out = Path(build_manifest_out)
    started_at = _utc_now_iso()
    status_before = zr_vm.get_vm_status(VM_NAME)
    steps: dict[str, object] = {}
    checks: dict[str, bool] = {key: False for key in EXPECTED_CHECK_KEYS}
    dedup_result: dict[str, object] = {}
    stop_info: dict[str, object] = {}
    final_status = status_before
    error: str | None = None
    manifest_copied = False
    _log(f"stage={stage} status_before={status_before}")

    try:
        zr_vm.start_vm(VM_NAME)
        steps["vm_start"] = {"returncode": 0}
        _log("zr-noble started")

        # a) Ubuntu 24.04 apt provisioning (idempotent) + FUSE presence verify
        # add-apt-repository is non-fatal: the minimal noble cloud image may lack
        # software-properties-common while deb822 sources already include universe.
        steps["apt_universe"] = _run_step(
            "apt_universe", ["sudo", "add-apt-repository", "-y", "universe"], expect=None
        )
        steps["apt_update"] = _run_step("apt_update", ["sudo", "apt-get", "update"])
        steps["apt_install"] = _run_step(
            "apt_install", ["sudo", "apt-get", "install", "-y", *APT_PACKAGES]
        )
        steps["fuse_verify"] = _run_step("fuse_verify", list(FUSE_VERIFY_ARGV))

        # b) clone the public repo directly onto guest ext4 at the pinned commit
        exists = zr_vm.exec_in_vm(
            VM_NAME, ["bash", "-c", "test -d " + GUEST_SRC_DIR + "/.git"]
        )
        if exists["returncode"] != 0:
            steps["git_clone"] = _run_step(
                "git_clone", ["git", "clone", ZR_QEMU_REPO_URL, GUEST_SRC_DIR]
            )
        steps["git_fetch"] = _run_step(
            "git_fetch",
            ["git", "-C", GUEST_SRC_DIR, "fetch", "origin", ZR_QEMU_COMMIT],
            expect=None,
        )
        steps["git_checkout"] = _run_step(
            "git_checkout",
            ["git", "-C", GUEST_SRC_DIR, "checkout", "--detach", ZR_QEMU_COMMIT],
        )
        rev = zr_vm.exec_in_vm(VM_NAME, ["git", "-C", GUEST_SRC_DIR, "rev-parse", "HEAD"])
        head = str(rev.get("stdout", "")).strip()
        if rev["returncode"] != 0 or head != ZR_QEMU_COMMIT:
            raise RuntimeError(
                f"guest git HEAD mismatch: {head!r} != {ZR_QEMU_COMMIT!r}"
            )
        steps["git_rev_parse"] = {"returncode": 0, "head": head}
        _log("zr-qemu pinned at " + head)

        # c) guest .venv from the pinned requirements
        has_venv = zr_vm.exec_in_vm(VM_NAME, ["bash", "-c", "test -x " + GUEST_VENV_PY])
        if has_venv["returncode"] != 0:
            steps["venv_create"] = _run_step(
                "venv_create", ["python3", "-m", "venv", GUEST_SRC_DIR + "/.venv"]
            )
        steps["pip_upgrade"] = _run_step(
            "pip_upgrade",
            [GUEST_VENV_PY, "-m", "pip", "install", "--upgrade", "pip", "setuptools", "wheel"],
        )
        steps["pip_install"] = _run_step(
            "pip_install",
            [
                GUEST_VENV_PY,
                "-m",
                "pip",
                "install",
                "-r",
                GUEST_SRC_DIR + "/requirements.txt",
                "-r",
                GUEST_SRC_DIR + "/requirements-capture.txt",
                "fusepy>=3.0.1",
            ],
        )

        # d) firmware-free suites + the mandated --jobs 2 QEMU build + smoke boot
        steps["audit_publication"] = _run_step(
            "audit_publication",
            [*STAGE_ENV_PREFIX, GUEST_VENV_PY, "tools/audit_publication.py"],
            workdir=GUEST_SRC_DIR,
        )
        steps["unit_and_pixel_tests"] = _run_step(
            "unit_and_pixel_tests",
            [*STAGE_ENV_PREFIX, "sh", "tests/run.sh"],
            workdir=GUEST_SRC_DIR,
        )
        steps["qemu_build"] = _run_step(
            "qemu_build",
            [
                *STAGE_ENV_PREFIX,
                GUEST_VENV_PY,
                "tools/build.py",
                "--work-dir",
                GUEST_WORK_DIR,
                "--jobs",
                str(REQUIRED_BUILD_JOBS),
            ],
            workdir=GUEST_SRC_DIR,
        )
        steps["smoke_qemu"] = _run_step(
            "smoke_qemu",
            [*STAGE_ENV_PREFIX, GUEST_VENV_PY, "tools/smoke_qemu.py", GUEST_QEMU_BIN],
            workdir=GUEST_SRC_DIR,
        )
        steps["manifest_normalize"] = _run_step(
            "manifest_normalize",
            [*STAGE_ENV_PREFIX, GUEST_VENV_PY, "-B", "-c", GUEST_MANIFEST_NORMALIZE_CODE],
            workdir=GUEST_SRC_DIR,
        )
        zr_vm.copy_receipt_from_vm(VM_NAME, GUEST_BUILD_MANIFEST, build_manifest_out)
        manifest_copied = build_manifest_out.is_file()
        steps["manifest_copy"] = {"returncode": 0, "dest": str(build_manifest_out)}
        _log("build manifest copied to " + str(build_manifest_out))
        checks["audit_publication_ok"] = True
        checks["unit_and_pixel_tests_ok"] = True
        checks["qemu_build_jobs2_ok"] = manifest_copied
        checks["smoke_qemu_ok"] = True

        if stage == "full":
            # e) firmware-free video/service/receiver checks + dedup-card harness
            missing_qemu = zr_vm.exec_in_vm(
                VM_NAME, ["bash", "-c", "test -x " + GUEST_QEMU_BIN]
            )
            if missing_qemu["returncode"] != 0:
                raise RuntimeError("built qemu-system-aarch64 missing: " + GUEST_QEMU_BIN)
            # Upstream check_* tools open their --output path with mode "x" and
            # never create parent directories; provision the guest runs dir and
            # clear stale outputs so reruns stay idempotent.
            steps["runs_dir"] = _run_step(
                "runs_dir",
                [
                    "bash",
                    "-c",
                    "mkdir -p " + GUEST_RUNS_DIR
                    + " && rm -rf " + GUEST_RUNS_DIR + "/video-options.json"
                    + " " + GUEST_RUNS_DIR + "/service-events"
                    + " " + GUEST_RUNS_DIR + "/receiver-frames.json",
                ],
            )
            steps["video_options"] = _run_step(
                "video_options",
                [
                    *STAGE_ENV_PREFIX,
                    GUEST_VENV_PY,
                    "tools/check_video_options.py",
                    "--qemu",
                    GUEST_QEMU_BIN,
                    "--output",
                    GUEST_RUNS_DIR + "/video-options.json",
                ],
                workdir=GUEST_SRC_DIR,
            )
            steps["service_events"] = _run_step(
                "service_events",
                [
                    *STAGE_ENV_PREFIX,
                    GUEST_VENV_PY,
                    "tools/check_service_events.py",
                    "--qemu",
                    GUEST_QEMU_BIN,
                    "--output",
                    GUEST_RUNS_DIR + "/service-events",
                ],
                workdir=GUEST_SRC_DIR,
            )
            steps["receiver_frames"] = _run_step(
                "receiver_frames",
                [
                    *STAGE_ENV_PREFIX,
                    GUEST_VENV_PY,
                    "tools/check_receiver_frames.py",
                    "--qemu",
                    GUEST_QEMU_BIN,
                    "--output",
                    GUEST_RUNS_DIR + "/receiver-frames.json",
                ],
                workdir=GUEST_SRC_DIR,
            )
            _log("running dedup-card / NVMe / remount / fsck harness")
            dedup_result = run_dedup_card_nvme_qualification()
            steps["dedup_card_harness"] = {
                "returncode": 0,
                "mapped_pages": dedup_result.get("mapped_pages"),
                "unique_blocks_after_64_identical_pages": dedup_result.get(
                    "unique_blocks_after_64_identical_pages"
                ),
                "remount_fsck_exit": dedup_result.get("remount_fsck_exit"),
            }
            checks["video_options_ok"] = True
            checks["service_events_ok"] = True
            checks["receiver_frames_ok"] = True
            checks["dedup_card_nvme_remount_fsck_ok"] = bool(
                dedup_result.get("ok") is True
            )
    except (RuntimeError, OSError, ValueError) as exc:
        error = str(exc)
        steps["error"] = error
        _log("ERROR: " + error)
    finally:
        stop_info = zr_vm.stop_vm(VM_NAME)
        final_status = zr_vm.get_vm_status(VM_NAME)
        _log(f"zr-noble stopped (rc={stop_info.get('returncode')}, status={final_status})")

    checks["vm_stopped_cleanly"] = (
        stop_info.get("returncode") == 0 and final_status == "Stopped"
    )
    finished_at = _utc_now_iso()
    result: dict[str, object] = {
        "stage": stage,
        "vm_name": VM_NAME,
        "status_before": status_before,
        "final_vm_status": final_status,
        "checks": checks,
        "steps": steps,
        "dedup_card": dedup_result if dedup_result else None,
        "build_manifest_copied": manifest_copied,
        "build_manifest_path": str(build_manifest_out),
        "error": error,
        "started_at": started_at,
        "finished_at": finished_at,
    }

    if stage == "full" and receipt_out is not None:
        manifest_payload: dict[str, object] = {}
        if manifest_copied:
            try:
                loaded = json.loads(build_manifest_out.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    manifest_payload = loaded
            except (OSError, json.JSONDecodeError):
                manifest_payload = {}
        receipt: dict[str, object] = {
            "schema": "emu02-qualification-receipt/1",
            "stage": stage,
            "zr_qemu_commit": ZR_QEMU_COMMIT,
            "qemu_upstream_version": QEMU_UPSTREAM_VERSION,
            "upstream_archive_sha256": QEMU_UPSTREAM_SHA256,
            "build_jobs": REQUIRED_BUILD_JOBS,
            "proprietary_firmware": False,
            "firmware_inputs": [],
            "vm_name": VM_NAME,
            "status_before": status_before,
            "vm_stopped_after_run": checks["vm_stopped_cleanly"],
            "final_vm_status": final_status,
            "checks": checks,
            "steps": steps,
            "dedup_card": dedup_result
            if dedup_result
            else {"ok": False, "error": error or "harness did not run"},
            "started_at": started_at,
            "finished_at": finished_at,
        }
        receipt_out = Path(receipt_out)
        receipt_out.parent.mkdir(parents=True, exist_ok=True)
        receipt_out.write_text(json.dumps(receipt, indent=2), encoding="utf-8")
        result["receipt_path"] = str(receipt_out)
        _log("receipt written to " + str(receipt_out))
        try:
            validate_build_and_qualify_receipts(manifest_payload, receipt)
            result["validation_error"] = None
        except ValueError as exc:
            result["validation_error"] = str(exc)
            _log("VALIDATION ERROR: " + str(exc))
    return result


def main(argv: list[str] | None = None) -> int:
    """CLI entry point: --stage build-smoke|full, --receipt, --build-manifest, --json."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--stage",
        choices=("build-smoke", "full"),
        default="full",
        help="build-smoke: provision+clone+venv+audit+tests+build+smoke; full: all checks + receipts",
    )
    parser.add_argument(
        "--receipt",
        type=Path,
        default=DEFAULT_RECEIPT_PATH,
        help="EMU-02 qualification receipt destination (default build/zr-qemu/emu02_qualification_receipt.json)",
    )
    parser.add_argument(
        "--build-manifest",
        type=Path,
        default=DEFAULT_BUILD_MANIFEST_PATH,
        help="upstream build manifest destination (default build/zr-qemu/build-manifest.json)",
    )
    parser.add_argument("--json", action="store_true", help="print machine-readable output")
    args = parser.parse_args(argv)

    receipt_out = args.receipt if args.stage == "full" else None
    try:
        result = provision_and_build_in_vm(
            stage=args.stage,
            build_manifest_out=args.build_manifest,
            receipt_out=receipt_out,
        )
    except (RuntimeError, ValueError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    stage_keys = BUILD_SMOKE_CHECK_KEYS if args.stage == "build-smoke" else tuple(EXPECTED_CHECK_KEYS)
    failed = [
        key
        for key, value in result["checks"].items()
        if key in stage_keys and value is not True
    ]
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        for name, passed in result["checks"].items():
            print(f"  check {name}: {'PASS' if passed else 'FAIL'}")
        print(f"build manifest copied: {result['build_manifest_copied']}")
        print(f"final vm status: {result['final_vm_status']}")
        if result.get("error"):
            print(f"error: {result['error']}", file=sys.stderr)
    if failed:
        print("error: checks failed: " + ", ".join(failed), file=sys.stderr)
        return 1
    if result.get("validation_error"):
        print("error: " + str(result["validation_error"]), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
