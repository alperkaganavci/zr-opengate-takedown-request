#!/usr/bin/env python3
"""Memory-gated Lima VM lifecycle controller for the zr-noble build host (EMU-01).

Pure Python 3.12 stdlib module safe under `.venv/bin/python -I`. Enforces the
24 GB Mac single-heavy-job discipline in the Lima direction: no `start`/`exec`
while a Ghidra headless job (`MAXMEM=8G`) is resident, no VM start below the
host free-RAM/swap floors, `--tty=false` on every lifecycle call,
`WSL_DISTRO_NAME` stripped from every guest shell command, and VM-to-host
copies restricted to `.json`/`.txt` receipts inside gitignored `build/zr-qemu/`.

Never mount any macOS host directory (especially `firmware/`, `keys/`,
`captures/`, `payloads/`, or personal home directories) into `zr-noble`:
`lima/zr-noble.yaml` declares `mounts: []` and this controller refuses to
alter that contract.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from typing import Sequence

REPO_ROOT = Path(__file__).resolve().parent.parent

DEFAULT_VM_NAME = "zr-noble"
DEFAULT_LIMA_YAML = REPO_ROOT / "lima" / "zr-noble.yaml"
RECEIPT_DIR = REPO_ROOT / "build" / "zr-qemu"
DEFAULT_RECEIPT_PATH = RECEIPT_DIR / "vm_lifecycle_receipt.json"
ALLOWED_RECEIPT_SUFFIXES = (".json", ".txt")
DEFAULT_MIN_FREE_PERCENT = 20
DEFAULT_MIN_SWAP_FREE_MIB = 1024.0
GHIDRA_HEAVY_TOKENS: tuple[str, ...] = (
    "analyzeHeadless",
    "ghidraRun",
    "Ghidra-Headless",
    "mac_arm_64/decompile",
)
LIMACTL_HOMEBREW_PATH = Path("/opt/homebrew/bin/limactl")
POST_STOP_RSS_TIMEOUT_SEC = 5.0
POST_STOP_RSS_POLL_SEC = 0.5

MEMORY_FREE_PERCENT_RE = re.compile(r"System-wide memory free percentage:\s*([0-9]+)%")
SWAP_FREE_RE = re.compile(r"free\s*=\s*([0-9]+(?:\.[0-9]+)?)\s*([KMG])")
SWAP_USED_RE = re.compile(r"used\s*=\s*([0-9]+(?:\.[0-9]+)?)\s*([KMG])")
SWAP_BARE_RE = re.compile(r"^\s*([0-9]+(?:\.[0-9]+)?)\s*([KMG])\s*$")
BENIGN_LIMACTL_LIST_RE = re.compile(r"limactl\s+list\b")

GUEST_PROBE_CODE = r"""
import json, os, platform, subprocess
os_release = {}
with open("/etc/os-release", "r", encoding="utf-8") as handle:
    for line in handle:
        key, _, value = line.strip().partition("=")
        os_release[key] = value.strip('"')
df_out = subprocess.run(
    ["df", "-PT", os.path.expanduser("~")],
    capture_output=True, text=True, check=False,
).stdout
df_rows = [row for row in df_out.splitlines() if row.strip()]
root_fstype = df_rows[-1].split()[1] if len(df_rows) >= 2 else ""
virtiofs = []
with open("/proc/mounts", "r", encoding="utf-8") as handle:
    for line in handle:
        fields = line.split()
        if len(fields) >= 3 and fields[2] in ("virtiofs", "9p", "sshfs"):
            virtiofs.append({"fstype": fields[2], "target": fields[1]})
print(json.dumps({
    "arch": platform.machine(),
    "os_version": os_release.get("VERSION_ID", ""),
    "os_pretty_name": os_release.get("PRETTY_NAME", ""),
    "root_fstype": root_fstype,
    "nproc": os.cpu_count(),
    "virtiofs_mounts": virtiofs,
    "wsl_distro_name": os.environ.get("WSL_DISTRO_NAME"),
}))
""".strip()


def resolve_limactl() -> Path:
    """Resolve the limactl binary: LIMACTL_BIN override, Homebrew path, then PATH."""
    env_override = os.environ.get("LIMACTL_BIN", "")
    if env_override:
        candidate = Path(env_override)
        if candidate.is_file():
            return candidate
        raise RuntimeError(f"LIMACTL_BIN is set but not a file: {env_override}")
    if LIMACTL_HOMEBREW_PATH.is_file():
        return LIMACTL_HOMEBREW_PATH
    found = shutil.which("limactl")
    if found:
        return Path(found)
    raise RuntimeError("limactl not found; install with: brew install lima")


def parse_limactl_list_json(raw_stdout: str) -> list[dict[str, object]]:
    """Parse `limactl list --json` output (NDJSON lines, one object, or an array)."""
    stripped = raw_stdout.strip()
    if not stripped:
        return []
    if stripped.startswith("["):
        loaded = json.loads(stripped)
        if not isinstance(loaded, list):
            raise ValueError("limactl list --json array payload is not a list")
        return [row for row in loaded if isinstance(row, dict)]
    rows: list[dict[str, object]] = []
    for line in stripped.splitlines():
        line = line.strip()
        if not line:
            continue
        obj = json.loads(line)
        if isinstance(obj, dict):
            rows.append(obj)
    return rows


def parse_memory_free_percent(mp_stdout: str) -> int:
    """Parse `System-wide memory free percentage: <N>%` from memory_pressure output."""
    match = MEMORY_FREE_PERCENT_RE.search(mp_stdout)
    if match is None:
        raise ValueError(
            "could not parse memory free percentage from memory_pressure output: "
            + repr(mp_stdout[:200])
        )
    return int(match.group(1))


def _convert_mib(value: float, unit: str) -> float:
    unit = unit.upper()
    if unit == "G":
        return value * 1024.0
    if unit == "M":
        return value * 1.0
    return value / 1024.0


def parse_swap_free_mib(swap_stdout: str) -> float:
    """Parse free swap from `sysctl vm.swapusage` with exact G/M/K binary64 conversion.

    `G * 1024.0`, `M * 1.0`, `K / 1024.0` - no integer truncation, so
    `1.00G -> 1024.0`, `1024.00M -> 1024.0`, and `1048576K -> 1024.0` exactly.
    """
    match = SWAP_FREE_RE.search(swap_stdout)
    if match is None:
        match = SWAP_BARE_RE.match(swap_stdout.strip())
    if match is None:
        raise ValueError(
            "could not parse free swap from sysctl vm.swapusage output: "
            + repr(swap_stdout[:200])
        )
    return _convert_mib(float(match.group(1)), match.group(2))


def parse_swap_used_mib(swap_stdout: str) -> float:
    """Parse used swap from `sysctl vm.swapusage` with exact G/M/K binary64 conversion."""
    match = SWAP_USED_RE.search(swap_stdout)
    if match is None:
        match = SWAP_BARE_RE.match(swap_stdout.strip())
    if match is None:
        raise ValueError(
            "could not parse used swap from sysctl vm.swapusage output: "
            + repr(swap_stdout[:200])
        )
    return _convert_mib(float(match.group(1)), match.group(2))


def run_vm_host_precheck(
    *,
    vm_already_running: bool = False,
    min_free_percent: int = DEFAULT_MIN_FREE_PERCENT,
    min_swap_free_mib: float = DEFAULT_MIN_SWAP_FREE_MIB,
    max_swap_used_mib: float | None = None,
) -> dict[str, object]:
    """Run the mandatory 24 GB Mac RAM/swap/process probes and fail closed.

    Blocks VM start/exec when any Ghidra heavy token is resident. When the VM
    is not yet running, enforces `memory_free_percent >= min_free_percent` and
    either `swap_used_mib <= max_swap_used_mib` (when `max_swap_used_mib` is
    explicitly supplied) or `swap_free_mib >= min_swap_free_mib` (default);
    when it is already running, the reservation exists and only the Ghidra mutex applies.
    """
    if max_swap_used_mib is not None and max_swap_used_mib <= 0:
        raise ValueError(f"max_swap_used_mib must be positive, got {max_swap_used_mib}")

    mp_proc = subprocess.run(
        ["memory_pressure"], capture_output=True, text=True, check=False
    )
    if mp_proc.returncode != 0:
        raise RuntimeError(f"memory_pressure precheck failed: {mp_proc.stderr.strip()}")
    mp_lines = [ln.strip() for ln in mp_proc.stdout.splitlines() if ln.strip()]
    mp_tail = mp_lines[-1] if mp_lines else ""
    free_percent = parse_memory_free_percent(mp_proc.stdout)

    sw_proc = subprocess.run(
        ["sysctl", "vm.swapusage"], capture_output=True, text=True, check=False
    )
    if sw_proc.returncode != 0:
        raise RuntimeError(f"sysctl vm.swapusage precheck failed: {sw_proc.stderr.strip()}")
    swapusage = sw_proc.stdout.strip()
    swap_free_mib = parse_swap_free_mib(sw_proc.stdout)
    swap_used_mib = parse_swap_used_mib(sw_proc.stdout) if SWAP_USED_RE.search(sw_proc.stdout) else None

    ps_proc = subprocess.run(
        ["ps", "-Ao", "rss,pcpu,comm", "-m"], capture_output=True, text=True, check=False
    )
    if ps_proc.returncode != 0:
        raise RuntimeError(f"ps precheck failed: {ps_proc.stderr.strip()}")
    ps_lines = [ln.rstrip() for ln in ps_proc.stdout.splitlines() if ln.strip()]

    ps_args_proc = subprocess.run(
        ["ps", "-Ao", "pid=,rss=,args="], capture_output=True, text=True, check=False
    )
    if ps_args_proc.returncode != 0:
        raise RuntimeError(f"ps args precheck failed: {ps_args_proc.stderr.strip()}")
    ps_args_lines = [ln.strip() for ln in ps_args_proc.stdout.splitlines() if ln.strip()]

    concurrent: list[str] = []
    seen: set[str] = set()
    for line in ps_lines + ps_args_lines:
        normalized = line.strip()
        if not normalized or normalized in seen:
            continue
        if BENIGN_LIMACTL_LIST_RE.search(normalized):
            continue
        for token in GHIDRA_HEAVY_TOKENS:
            if token in normalized:
                seen.add(normalized)
                concurrent.append(normalized)
                break

    result: dict[str, object] = {
        "ok": False,
        "vm_already_running": vm_already_running,
        "memory_free_percent": free_percent,
        "swap_free_mib": swap_free_mib,
        "swap_used_mib": swap_used_mib,
        "memory_pressure_tail": mp_tail,
        "swapusage": swapusage,
        "top_processes": ps_lines[:10],
        "concurrent_heavy_jobs": concurrent,
        "thresholds": {
            "min_free_percent": min_free_percent,
            "min_swap_free_mib": min_swap_free_mib,
            "max_swap_used_mib": max_swap_used_mib,
        },
    }

    if concurrent:
        raise RuntimeError(
            "concurrent Ghidra heavy job already running on 24 GB Mac: "
            + "; ".join(concurrent[:3])
        )

    if not vm_already_running:
        if free_percent < min_free_percent:
            raise RuntimeError(
                f"host free memory {free_percent}% is below required {min_free_percent}% "
                "(24 GB Mac VM start gate)"
            )
        if max_swap_used_mib is not None:
            if swap_used_mib is None:
                raise RuntimeError("could not determine host used swap for max_swap_used_mib gate")
            if swap_used_mib > max_swap_used_mib:
                raise RuntimeError(
                    f"host used swap {swap_used_mib} MiB exceeds limit "
                    f"{max_swap_used_mib} MiB (24 GB Mac VM start gate)"
                )
        elif swap_free_mib < min_swap_free_mib:
            raise RuntimeError(
                f"host free swap {swap_free_mib} MiB is below required "
                f"{min_swap_free_mib} MiB (24 GB Mac VM start gate)"
            )

    result["ok"] = True
    return result


def get_vm_status(vm_name: str = DEFAULT_VM_NAME) -> str:
    """Return the Lima instance status (`Running`, `Stopped`, ...) or `Missing`."""
    limactl = resolve_limactl()
    proc = subprocess.run(
        [str(limactl), "list", "--json"],
        capture_output=True,
        text=True,
        check=False,
        stdin=subprocess.DEVNULL,
    )
    if proc.returncode != 0:
        raise RuntimeError(
            f"limactl list --json failed (rc={proc.returncode}): {proc.stderr.strip()}"
        )
    for row in parse_limactl_list_json(proc.stdout):
        if str(row.get("name", "")) == vm_name:
            return str(row.get("status", "Unknown"))
    return "Missing"


def build_limactl_shell_cmd(
    limactl_bin: Path,
    vm_name: str,
    guest_argv: Sequence[str],
    *,
    workdir: str | None = None,
) -> list[str]:
    """Build `limactl shell` argv with `env -u WSL_DISTRO_NAME` after `--`."""
    if not guest_argv:
        raise ValueError("guest_argv must contain at least one command token")
    argv = [str(limactl_bin), "shell"]
    if workdir is not None:
        argv += ["--workdir", str(workdir)]
    argv += [vm_name, "--", "env", "-u", "WSL_DISTRO_NAME", *guest_argv]
    return argv


def build_validate_cmd(limactl_bin: Path, yaml_path: Path) -> list[str]:
    """Build `limactl validate` argv for the declarative VM config."""
    return [str(limactl_bin), "validate", str(yaml_path)]


def build_create_cmd(limactl_bin: Path, vm_name: str, yaml_path: Path) -> list[str]:
    """Build non-interactive `limactl create` argv (provisions disk, does not boot).

    `--mount-none` is mandatory: Lima 2.x base-template merging APPENDS the
    inherited `template:_default/mounts` (host home, read-only) to the config's
    `mounts` list, so the declarative `mounts: []` alone cannot clear it. The
    flag applies yq `.mounts = null` after the merge, guaranteeing the zero-mount
    EMU-01 isolation contract (T-02-03).
    """
    return [
        str(limactl_bin),
        "create",
        "--tty=false",
        "--mount-none",
        "--name",
        vm_name,
        str(yaml_path),
    ]


def build_start_cmd(limactl_bin: Path, vm_name: str) -> list[str]:
    """Build non-interactive `limactl start` argv."""
    return [str(limactl_bin), "start", "--tty=false", vm_name]


def build_stop_cmd(limactl_bin: Path, vm_name: str) -> list[str]:
    """Build non-interactive `limactl stop` argv."""
    return [str(limactl_bin), "stop", "--tty=false", vm_name]


def build_copy_cmd(limactl_bin: Path, vm_name: str, vm_path: str, host_dest: Path) -> list[str]:
    """Build `limactl copy` argv from a guest path to a host receipt destination."""
    return [str(limactl_bin), "copy", f"{vm_name}:{vm_path}", str(host_dest)]


def ensure_vm_created(
    vm_name: str = DEFAULT_VM_NAME, yaml_path: Path = DEFAULT_LIMA_YAML
) -> dict[str, object]:
    """Create the VM instance from lima/zr-noble.yaml when absent (never boots)."""
    limactl = resolve_limactl()
    status = get_vm_status(vm_name)
    if status != "Missing":
        return {"created": False, "status": status}
    cmd = build_create_cmd(limactl, vm_name, yaml_path)
    proc = subprocess.run(
        cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, check=False
    )
    if proc.returncode != 0:
        raise RuntimeError(
            f"limactl create failed (rc={proc.returncode}): "
            f"{proc.stderr.strip() or proc.stdout.strip()}"
        )
    return {"created": True, "status": get_vm_status(vm_name), "cmd": cmd}


def start_vm(
    vm_name: str = DEFAULT_VM_NAME,
    *,
    max_swap_used_mib: float | None = None,
) -> dict[str, object]:
    """Start zr-noble after the host precheck passes (no-op when already Running)."""
    limactl = resolve_limactl()
    status = get_vm_status(vm_name)
    if status == "Running":
        return {"returncode": 0, "already_running": True, "cmd": []}
    run_vm_host_precheck(max_swap_used_mib=max_swap_used_mib)
    cmd = build_start_cmd(limactl, vm_name)
    proc = subprocess.run(
        cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, check=False
    )
    if proc.returncode != 0:
        raise RuntimeError(
            f"limactl start failed (rc={proc.returncode}): "
            f"{proc.stderr.strip() or proc.stdout.strip()}"
        )
    return {"returncode": 0, "already_running": False, "stdout": proc.stdout, "cmd": cmd}


def stop_vm(vm_name: str = DEFAULT_VM_NAME) -> dict[str, object]:
    """Stop zr-noble best-effort (never raises so teardown always runs)."""
    limactl = resolve_limactl()
    status = get_vm_status(vm_name)
    if status in ("Missing", "Stopped"):
        return {"returncode": 0, "already_stopped": True, "status": status, "cmd": []}
    cmd = build_stop_cmd(limactl, vm_name)
    proc = subprocess.run(
        cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, check=False
    )
    return {
        "returncode": proc.returncode,
        "already_stopped": False,
        "status": get_vm_status(vm_name),
        "stdout": proc.stdout,
        "stderr": proc.stderr,
        "cmd": cmd,
    }


def exec_in_vm(
    vm_name: str,
    guest_argv: Sequence[str],
    *,
    workdir: str | None = None,
) -> dict[str, object]:
    """Run a guest command with the Ghidra mutex precheck and WSL_DISTRO_NAME stripped."""
    limactl = resolve_limactl()
    status = get_vm_status(vm_name)
    run_vm_host_precheck(vm_already_running=(status == "Running"))
    if status != "Running":
        raise RuntimeError(
            f"{vm_name} is not Running (status={status!r}); "
            f"start it with: .venv/bin/python -I tools/zr_vm.py start --vm {vm_name}"
        )
    cmd = build_limactl_shell_cmd(limactl, vm_name, guest_argv, workdir=workdir)
    proc = subprocess.run(
        cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, check=False
    )
    return {
        "returncode": proc.returncode,
        "stdout": proc.stdout,
        "stderr": proc.stderr,
        "cmd": cmd,
    }


def copy_receipt_from_vm(vm_name: str, vm_path: str, host_dest: Path) -> dict[str, object]:
    """Copy one small receipt file from the guest into gitignored build/zr-qemu/.

    Only `.json` and `.txt` destinations resolved inside `build/zr-qemu/` are
    allowed; binaries (`.bin`, `.raw`, `.sqlite`, `.elf`, ...) and destinations
    outside the receipt directory raise `ValueError` before any subprocess runs.
    """
    dest = Path(host_dest)
    suffix = dest.suffix.lower()
    if suffix not in ALLOWED_RECEIPT_SUFFIXES:
        raise ValueError(
            f"receipt destination suffix {suffix!r} not allowed; "
            f"permitted: {', '.join(ALLOWED_RECEIPT_SUFFIXES)}"
        )
    resolved_dest = dest.resolve()
    resolved_root = RECEIPT_DIR.resolve()
    if resolved_dest != resolved_root and resolved_root not in resolved_dest.parents:
        raise ValueError(
            f"receipt destination must stay inside {RECEIPT_DIR}; got {dest}"
        )
    limactl = resolve_limactl()
    dest.parent.mkdir(parents=True, exist_ok=True)
    cmd = build_copy_cmd(limactl, vm_name, str(vm_path), dest)
    proc = subprocess.run(
        cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, check=False
    )
    if proc.returncode != 0:
        raise RuntimeError(
            f"limactl copy failed (rc={proc.returncode}): "
            f"{proc.stderr.strip() or proc.stdout.strip()}"
        )
    return {"returncode": 0, "dest": str(dest), "cmd": cmd}


def run_guest_probe(vm_name: str = DEFAULT_VM_NAME) -> dict[str, object]:
    """Run the JSON-emitting guest Python probe and return its parsed dict."""
    proc = exec_in_vm(vm_name, ["python3", "-c", GUEST_PROBE_CODE])
    if proc["returncode"] != 0:
        raise RuntimeError(
            f"guest probe failed (rc={proc['returncode']}): "
            f"{str(proc.get('stderr', '')).strip()}"
        )
    stdout = str(proc.get("stdout", ""))
    for line in reversed(stdout.splitlines()):
        line = line.strip()
        if not line:
            continue
        try:
            probe = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(probe, dict):
            return probe
    raise ValueError(f"guest probe emitted no JSON object: {stdout[:200]!r}")


def get_vm_instance_dir(vm_name: str = DEFAULT_VM_NAME) -> Path:
    """Resolve the Lima instance directory (`dir` from limactl list, else ~/.lima/<name>)."""
    limactl = resolve_limactl()
    proc = subprocess.run(
        [str(limactl), "list", "--json"],
        capture_output=True,
        text=True,
        check=False,
        stdin=subprocess.DEVNULL,
    )
    if proc.returncode == 0:
        for row in parse_limactl_list_json(proc.stdout):
            if str(row.get("name", "")) == vm_name and row.get("dir"):
                return Path(str(row["dir"]))
    lima_home = Path(os.environ.get("LIMA_HOME", str(Path.home() / ".lima")))
    return lima_home / vm_name


def _pids_holding_paths(paths: Sequence[Path]) -> set[int]:
    """Return PIDs holding any of the given files open (via `lsof -t`)."""
    existing = [str(path) for path in paths if Path(path).exists()]
    if not existing:
        return set()
    proc = subprocess.run(
        ["lsof", "-t", *existing], capture_output=True, text=True, check=False
    )
    pids: set[int] = set()
    for line in proc.stdout.splitlines():
        stripped = line.strip()
        if stripped.isdigit():
            pids.add(int(stripped))
    return pids


def snapshot_vm_rss_bytes(
    vm_name: str = DEFAULT_VM_NAME, *, instance_dir: Path | None = None
) -> dict[str, int]:
    """Measure host RSS attributable to this VM versus all vz VMs on the host.

    Returns `{"attributed_vm_rss_bytes", "vz_total_rss_bytes"}`:

    - `attributed_vm_rss_bytes`: RSS of processes that hold this instance's
      sparse disk open (`lsof -t <instance_dir>/disk`) plus `limactl`/hostagent
      processes naming this VM. `0` means this VM freed all of its host RAM.
    - `vz_total_rss_bytes`: RSS of every `com.apple.Virtualization.VirtualMachine`
      XPC process on the host (other VMs such as Docker Desktop share this
      generic process name, so this figure is transparency data only).
    """
    if instance_dir is None:
        instance_dir = get_vm_instance_dir(vm_name)
    disk_candidates = [
        instance_dir / "disk",
        instance_dir / "diffdisk",
    ]
    disk_pids = _pids_holding_paths(disk_candidates)

    rss_by_pid: dict[int, int] = {}
    attributed = 0
    vz_total = 0
    ps_proc = subprocess.run(
        ["ps", "-Ao", "rss=,pid=,args="], capture_output=True, text=True, check=False
    )
    if ps_proc.returncode == 0:
        for line in ps_proc.stdout.splitlines():
            stripped = line.strip()
            if not stripped:
                continue
            rss_part, _, rest = stripped.partition(" ")
            pid_part, _, args_part = rest.partition(" ")
            try:
                rss_kb = int(rss_part.strip())
            except ValueError:
                continue
            try:
                pid = int(pid_part.strip())
            except ValueError:
                pid = -1
            rss_by_pid[pid] = rss_kb
            if "Virtualization.VirtualMachine" in args_part:
                vz_total += rss_kb * 1024
            if (
                ("limactl" in args_part or "hostagent" in args_part)
                and vm_name in args_part
                and not BENIGN_LIMACTL_LIST_RE.search(args_part)
            ):
                attributed += rss_kb * 1024
    for pid in disk_pids:
        attributed += rss_by_pid.get(pid, 0) * 1024
    return {
        "attributed_vm_rss_bytes": attributed,
        "vz_total_rss_bytes": vz_total,
    }


def poll_post_stop_vm_rss(
    vm_name: str = DEFAULT_VM_NAME,
    *,
    instance_dir: Path | None = None,
    timeout_sec: float = POST_STOP_RSS_TIMEOUT_SEC,
    poll_interval_sec: float = POST_STOP_RSS_POLL_SEC,
) -> dict[str, int]:
    """Poll until no process for this VM remains resident (or the timeout elapses).

    Returns the last `snapshot_vm_rss_bytes` measurement. The EMU-01 contract
    (`post_stop_vz_rss_bytes == 0`) uses `attributed_vm_rss_bytes`, which
    excludes foreign vz VMs (for example a running Docker Desktop VM).
    """
    deadline = time.monotonic() + timeout_sec
    snapshot = snapshot_vm_rss_bytes(vm_name, instance_dir=instance_dir)
    while snapshot["attributed_vm_rss_bytes"] != 0 and time.monotonic() < deadline:
        time.sleep(poll_interval_sec)
        snapshot = snapshot_vm_rss_bytes(vm_name, instance_dir=instance_dir)
    return snapshot


def qualify_vm_lifecycle(
    receipt_path: Path,
    *,
    vm_name: str = DEFAULT_VM_NAME,
    yaml_path: Path = DEFAULT_LIMA_YAML,
) -> dict[str, object]:
    """Run the full EMU-01 lifecycle: precheck -> validate -> create -> start -> probe -> stop.

    Writes `build/zr-qemu/vm_lifecycle_receipt.json` and always stops the VM in
    the `finally` block so idle host VM RSS returns to 0 bytes.
    """
    limactl = resolve_limactl()
    started_at = datetime.now(timezone.utc).isoformat()
    precheck = run_vm_host_precheck()
    validate_proc = subprocess.run(
        build_validate_cmd(limactl, yaml_path),
        capture_output=True,
        text=True,
        check=False,
        stdin=subprocess.DEVNULL,
    )
    yaml_validated = validate_proc.returncode == 0
    if not yaml_validated:
        raise RuntimeError(
            f"limactl validate failed (rc={validate_proc.returncode}): "
            f"{validate_proc.stderr.strip() or validate_proc.stdout.strip()}"
        )
    version_proc = subprocess.run(
        [str(limactl), "--version"], capture_output=True, text=True, check=False
    )
    limactl_version = version_proc.stdout.strip() or version_proc.stderr.strip()
    status_before = get_vm_status(vm_name)
    creation = ensure_vm_created(vm_name, yaml_path)
    instance_dir = get_vm_instance_dir(vm_name)
    pre_start_rss = snapshot_vm_rss_bytes(vm_name, instance_dir=instance_dir)

    checks: dict[str, bool] = {
        "host_precheck_ok": precheck.get("ok") is True,
        "yaml_validated": yaml_validated,
        "vm_started": False,
        "guest_arch_aarch64": False,
        "guest_ubuntu_2404": False,
        "guest_ext4_root": False,
        "zero_virtiofs_mounts": False,
        "wsl_distro_unset": False,
        "vm_stopped_cleanly": False,
        "zero_vm_rss_after_stop": False,
    }
    probe: dict[str, object] = {}
    start_error: str | None = None
    try:
        start_info = start_vm(vm_name)
        checks["vm_started"] = start_info.get("returncode", 1) == 0
        if checks["vm_started"]:
            probe = run_guest_probe(vm_name)
            checks["guest_arch_aarch64"] = probe.get("arch") == "aarch64"
            checks["guest_ubuntu_2404"] = str(probe.get("os_version", "")).startswith("24.04")
            checks["guest_ext4_root"] = probe.get("root_fstype") == "ext4"
            checks["zero_virtiofs_mounts"] = probe.get("virtiofs_mounts") == []
            checks["wsl_distro_unset"] = probe.get("wsl_distro_name") is None
    except (RuntimeError, OSError, ValueError) as exc:
        start_error = str(exc)
    finally:
        stop_info = stop_vm(vm_name)
        checks["vm_stopped_cleanly"] = stop_info.get("returncode", 1) == 0

    final_status = get_vm_status(vm_name)
    post_stop_rss = poll_post_stop_vm_rss(vm_name, instance_dir=instance_dir)
    post_stop_rss_bytes = post_stop_rss["attributed_vm_rss_bytes"]
    checks["vm_stopped_cleanly"] = bool(checks["vm_stopped_cleanly"]) and final_status == "Stopped"
    checks["zero_vm_rss_after_stop"] = post_stop_rss_bytes == 0
    finished_at = datetime.now(timezone.utc).isoformat()

    receipt: dict[str, object] = {
        "vm_name": vm_name,
        "yaml_path": str(yaml_path),
        "limactl": str(limactl),
        "limactl_version": limactl_version,
        "instance_dir": str(instance_dir),
        "status_before": status_before,
        "created": creation.get("created") is True,
        "host_precheck": precheck,
        "guest_probe": probe,
        "start_error": start_error,
        "final_vm_status": final_status,
        "pre_start_vz_total_rss_bytes": pre_start_rss["vz_total_rss_bytes"],
        "pre_start_attributed_vm_rss_bytes": pre_start_rss["attributed_vm_rss_bytes"],
        "post_stop_vz_rss_bytes": post_stop_rss_bytes,
        "post_stop_vz_total_rss_bytes": post_stop_rss["vz_total_rss_bytes"],
        "guest_arch": probe.get("arch") if probe else None,
        "guest_os_version": probe.get("os_version") if probe else None,
        "guest_root_fstype": probe.get("root_fstype") if probe else None,
        "guest_nproc": probe.get("nproc") if probe else None,
        "virtiofs_mounts": probe.get("virtiofs_mounts") if probe else None,
        "wsl_distro_name": probe.get("wsl_distro_name") if probe else None,
        "checks": checks,
        "started_at": started_at,
        "finished_at": finished_at,
    }
    receipt_path = Path(receipt_path)
    receipt_path.parent.mkdir(parents=True, exist_ok=True)
    receipt_path.write_text(json.dumps(receipt, indent=2), encoding="utf-8")
    return receipt


def main(argv: list[str] | None = None) -> int:
    """CLI entry point: status, validate, start, stop, exec, copy-from-vm, qualify-lifecycle."""
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--vm", default=argparse.SUPPRESS, help="Lima VM instance name")
    common.add_argument("--yaml", type=Path, default=argparse.SUPPRESS, help="Lima YAML config path")
    common.add_argument(
        "--receipt",
        type=Path,
        default=argparse.SUPPRESS,
        help="qualify-lifecycle receipt path (default build/zr-qemu/vm_lifecycle_receipt.json)",
    )
    common.add_argument("--workdir", default=argparse.SUPPRESS, help="guest working directory for exec")
    common.add_argument(
        "--max-swap-used-mib",
        type=float,
        default=argparse.SUPPRESS,
        help="optional used-swap ceiling in MiB overriding the default 1024 MiB free-swap floor",
    )
    common.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help="print machine-readable output")
    parser = argparse.ArgumentParser(
        description=__doc__.splitlines()[0],
        parents=[common],
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    subparsers.add_parser("status", parents=[common])
    subparsers.add_parser("validate", parents=[common])
    subparsers.add_parser("start", parents=[common])
    subparsers.add_parser("stop", parents=[common])
    p_exec = subparsers.add_parser("exec", parents=[common])
    p_exec.add_argument("guest_argv", nargs="*", help="guest command tokens (after '--')")
    p_copy = subparsers.add_parser("copy-from-vm", parents=[common])
    p_copy.add_argument("--from", dest="vm_path", required=True, help="guest file path")
    p_copy.add_argument("--to", dest="host_dest", type=Path, required=True, help="host receipt destination")
    subparsers.add_parser("qualify-lifecycle", parents=[common])
    args = parser.parse_args(argv)
    for key, val in (
        ("vm", DEFAULT_VM_NAME),
        ("yaml", DEFAULT_LIMA_YAML),
        ("receipt", DEFAULT_RECEIPT_PATH),
        ("workdir", None),
        ("max_swap_used_mib", None),
        ("json", False),
    ):
        if not hasattr(args, key):
            setattr(args, key, val)

    try:
        if args.command == "status":
            status = get_vm_status(args.vm)
            if args.json:
                print(json.dumps({"vm": args.vm, "status": status}))
            else:
                print(f"{args.vm}: {status}")
            return 0

        if args.command == "validate":
            limactl = resolve_limactl()
            proc = subprocess.run(
                build_validate_cmd(limactl, args.yaml),
                capture_output=True,
                text=True,
                check=False,
                stdin=subprocess.DEVNULL,
            )
            if not args.json:
                if proc.stdout.strip():
                    print(proc.stdout.rstrip())
                if proc.stderr.strip():
                    print(proc.stderr.rstrip(), file=sys.stderr)
            else:
                print(json.dumps({"returncode": proc.returncode, "yaml": str(args.yaml)}))
            return 0 if proc.returncode == 0 else 2

        if args.command == "start":
            info = start_vm(args.vm, max_swap_used_mib=args.max_swap_used_mib)
            if args.json:
                print(json.dumps({"vm": args.vm, **{k: v for k, v in info.items() if k != "stdout"}}))
            else:
                state = "already running" if info.get("already_running") else "started"
                print(f"{args.vm}: {state}")
            return 0

        if args.command == "stop":
            info = stop_vm(args.vm)
            if args.json:
                print(json.dumps({"vm": args.vm, **info}))
            else:
                state = "already stopped" if info.get("already_stopped") else "stopped"
                print(f"{args.vm}: {state}")
            return 0 if info["returncode"] == 0 else 2

        if args.command == "exec":
            if not args.guest_argv:
                print("error: exec requires guest command tokens: exec -- <cmd...>", file=sys.stderr)
                return 2
            info = exec_in_vm(args.vm, args.guest_argv, workdir=args.workdir)
            sys.stdout.write(str(info.get("stdout", "")))
            sys.stderr.write(str(info.get("stderr", "")))
            return 0 if info["returncode"] == 0 else 2

        if args.command == "copy-from-vm":
            info = copy_receipt_from_vm(args.vm, args.vm_path, args.host_dest)
            if args.json:
                print(json.dumps(info))
            else:
                print(f"copied {args.vm}:{args.vm_path} -> {info['dest']}")
            return 0

        if args.command == "qualify-lifecycle":
            receipt = qualify_vm_lifecycle(args.receipt, vm_name=args.vm, yaml_path=args.yaml)
            if args.json:
                print(json.dumps(receipt, indent=2))
            else:
                print(f"lifecycle receipt: {args.receipt}")
                for name, passed in receipt["checks"].items():
                    print(f"  check {name}: {'PASS' if passed else 'FAIL'}")
            failed = [k for k, v in receipt["checks"].items() if v is not True]
            if failed:
                print(f"error: checks failed: {', '.join(failed)}", file=sys.stderr)
                return 1
            return 0

        print(f"error: unknown command {args.command!r}", file=sys.stderr)
        return 2
    except (RuntimeError, ValueError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
