#!/usr/bin/env python3
"""Benchmark Ghidra 12.2 headless RSS (<11 GiB) and warm REA queries on synthetic ARM64.

Enforces 24 GB Mac host memory/swap prechecks and single-heavy-job discipline before
launching `analyzeHeadless` (`MAXMEM=8G`, base `0x40160000`), polls the simultaneous
descendant process tree (`java` + `decompile` + `sleigh`) at 250 ms intervals, runs a
warm `rea function` query via `REA_GHIDRA_PROJECT_PATH`, verifies Antigravity MCP
registration via `rea doctor`, and writes a structured JSON receipt.
"""
from __future__ import annotations

import argparse
from collections import deque
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
import threading
import time

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools import gen_synthetic_arm64
from tools.zr_vm import parse_limactl_list_json

PEAK_RSS_CEILING_BYTES = 11 * 1024**3  # 11,811,160,064 bytes (11 GiB)
MIN_VALID_RSS_BYTES = 100 * 1024**2    # 104,857,600 bytes (100 MiB sanity floor)
POLL_INTERVAL_SEC = 0.25
DEFAULT_BASE_ADDR = "0x40160000"
REQUIRED_MAXMEM = "8G"
WARM_QUERY_MAX_SEC = 60.0

BOUNDED_JAVA_OPTIONS = (
    "-XX:MaxMetaspaceSize=512m -XX:ReservedCodeCacheSize=256m "
    "-XX:+UseG1GC -Dcpu.core.limit=4"
)

HEAVY_JOB_TOKENS: tuple[str, ...] = (
    "analyzeHeadless",
    "qemu-system-aarch64",
    "Virtualization.VirtualMachine",
)

LIMACTL_HOMEBREW_PATH = Path("/opt/homebrew/bin/limactl")
BENIGN_LIMACTL_LIST_RE = re.compile(r"limactl\s+list\b")

KNOWN_NIKON_SHA256: frozenset[str] = frozenset(
    {
        "de1eb5af56568e4921a0eb5e50942f06a6c00205f76dd9d2a4e42364d7476e93",
        "3a0fc6a5d1de5db10075e12e9754a83717fb63457897d5c6d1f9a74db4612c50",
        "43bf4f5f1278fa6b0a551ceb6fa4ee749dc74bbc8a5ef4fba19b30062184e546",
        "5fa08a63b55508b578850b6e08b829c3dbaf3a9006e9c704dd771ef53f61548a",
    }
)


DEFAULT_JDK25_HOME = Path(
    "/opt/homebrew/opt/openjdk@25/libexec/openjdk.jdk/Contents/Home"
)


def resolve_host_paths() -> dict[str, Path]:
    """Resolve Node 22, REA CLI, Ghidra 12.2, JDK 25, and Antigravity config paths."""
    home = Path.home()
    node_bin = Path(
        os.environ.get("REA_NODE_BIN", str(home / ".nvm/versions/node/v22.23.4/bin"))
    )
    rea_bin = Path(os.environ.get("REA_BIN", str(node_bin / "rea")))
    ghidra_dir = Path(
        os.environ.get(
            "GHIDRA_INSTALL_DIR",
            str(home / "Applications/ghidra-12.2/ghidra_12.2_PUBLIC"),
        )
    )
    raw_java_home = os.environ.get("REA_JAVA_HOME") or os.environ.get("JAVA_HOME") or ""
    if (
        not raw_java_home
        or "openjdk@21" in raw_java_home
        or "openjdk@17" in raw_java_home
    ) and DEFAULT_JDK25_HOME.is_dir():
        java_home = DEFAULT_JDK25_HOME
    else:
        java_home = Path(raw_java_home) if raw_java_home else DEFAULT_JDK25_HOME
    mcp_config = Path(
        os.environ.get(
            "ANTIGRAVITY_MCP_CONFIG",
            str(home / ".gemini/config/mcp_config.json"),
        )
    )
    return {
        "node_bin": node_bin,
        "rea_bin": rea_bin,
        "ghidra_dir": ghidra_dir,
        "analyze_headless": ghidra_dir / "support" / "analyzeHeadless",
        "java_home": java_home,
        "mcp_config": mcp_config,
    }


def _resolve_limactl_bin() -> Path | None:
    """Resolve limactl for the reverse Lima vz mutex check, or None when absent."""
    if LIMACTL_HOMEBREW_PATH.is_file():
        return LIMACTL_HOMEBREW_PATH
    found = shutil.which("limactl")
    if found:
        return Path(found)
    return None


def _query_lima_running_vms(limactl_bin: Path | None) -> list[str]:
    """Query `limactl list --json` and return `lima:<name>:Running` identifiers.

    Best-effort: a missing or failing limactl yields an empty list so the
    mandatory ps-based `Virtualization.VirtualMachine` token check remains the
    authoritative fallback.
    """
    if limactl_bin is None:
        return []
    proc = subprocess.run(
        [str(limactl_bin), "list", "--json"],
        capture_output=True,
        text=True,
        check=False,
        stdin=subprocess.DEVNULL,
    )
    if proc.returncode != 0:
        return []
    running: list[str] = []
    for row in parse_limactl_list_json(proc.stdout):
        if str(row.get("status", "")) == "Running":
            running.append(f"lima:{row.get('name', 'unknown')}:Running")
    return running


def run_host_memory_precheck() -> dict[str, object]:
    """Run mandatory 24 GB Mac RAM/swap checks and reject concurrent heavy jobs.

    Bidirectional EMU-01 mutex: besides Ghidra/JVM tokens, any Lima VM with
    `"status": "Running"` in `limactl list --json` (or a resident
    `com.apple.Virtualization.VirtualMachine` process) blocks headless Ghidra.
    """
    mp_proc = subprocess.run(
        ["memory_pressure"],
        capture_output=True,
        text=True,
        check=False,
    )
    if mp_proc.returncode != 0:
        raise RuntimeError(
            f"memory_pressure precheck failed: {mp_proc.stderr.strip()}"
        )
    mp_lines = [ln.strip() for ln in mp_proc.stdout.splitlines() if ln.strip()]
    mp_tail = mp_lines[-1] if mp_lines else ""

    sw_proc = subprocess.run(
        ["sysctl", "vm.swapusage"],
        capture_output=True,
        text=True,
        check=False,
    )
    if sw_proc.returncode != 0:
        raise RuntimeError(
            f"sysctl vm.swapusage precheck failed: {sw_proc.stderr.strip()}"
        )
    swapusage = sw_proc.stdout.strip()

    ps_proc = subprocess.run(
        ["ps", "-Ao", "rss,pcpu,comm", "-m"],
        capture_output=True,
        text=True,
        check=False,
    )
    if ps_proc.returncode != 0:
        raise RuntimeError(f"ps precheck failed: {ps_proc.stderr.strip()}")

    ps_args_proc = subprocess.run(
        ["ps", "-Ao", "pid=,rss=,args="],
        capture_output=True,
        text=True,
        check=False,
    )
    if ps_args_proc.returncode != 0:
        raise RuntimeError(f"ps args precheck failed: {ps_args_proc.stderr.strip()}")

    ps_lines = [ln.rstrip() for ln in ps_proc.stdout.splitlines() if ln.strip()]
    ps_args_lines = [
        ln.strip() for ln in ps_args_proc.stdout.splitlines() if ln.strip()
    ]

    concurrent: list[str] = []
    seen: set[str] = set()
    for line in ps_lines + ps_args_lines:
        normalized = line.strip()
        if not normalized or normalized in seen:
            continue
        if BENIGN_LIMACTL_LIST_RE.search(normalized):
            continue
        for token in HEAVY_JOB_TOKENS:
            if token in normalized:
                seen.add(normalized)
                concurrent.append(normalized)
                break

    lima_running_vms = _query_lima_running_vms(_resolve_limactl_bin())
    for identifier in lima_running_vms:
        if identifier not in concurrent:
            concurrent.append(identifier)

    if concurrent:
        raise RuntimeError(
            "concurrent heavy job already running on 24 GB Mac: "
            + "; ".join(concurrent[:3])
        )

    return {
        "ok": True,
        "memory_pressure_tail": mp_tail,
        "swapusage": swapusage,
        "top_processes": ps_lines[:10],
        "concurrent_heavy_jobs": concurrent,
        "lima_running_vms": lima_running_vms,
    }


def parse_ps_table(ps_text: str) -> list[tuple[int, int, int, str]]:
    """Parse `ps -Ao pid=,ppid=,rss=,comm=` text into (pid, ppid, rss_kb, comm)."""
    rows: list[tuple[int, int, int, str]] = []
    for raw_line in ps_text.splitlines():
        stripped = raw_line.strip()
        if not stripped:
            continue
        parts = stripped.split(None, 3)
        if len(parts) < 4:
            continue
        try:
            pid = int(parts[0])
            ppid = int(parts[1])
            rss_kb = int(parts[2])
        except ValueError:
            continue
        rows.append((pid, ppid, rss_kb, parts[3]))
    return rows


def sum_descendant_rss_kb(ps_text: str, root_pid: int) -> tuple[int, list[str]]:
    """Sum simultaneous RSS (in KiB) across root_pid and all recursive descendants."""
    rows = parse_ps_table(ps_text)
    info_by_pid: dict[int, tuple[int, str]] = {}
    children_by_ppid: dict[int, list[int]] = {}

    for pid, ppid, rss_kb, comm in rows:
        info_by_pid[pid] = (rss_kb, comm)
        children_by_ppid.setdefault(ppid, []).append(pid)

    if root_pid not in info_by_pid:
        return (0, [])

    total_kb = 0
    commands: list[str] = []
    visited: set[int] = set()
    queue: deque[int] = deque([root_pid])

    while queue:
        current = queue.popleft()
        if current in visited or current not in info_by_pid:
            continue
        visited.add(current)
        rss_kb, comm = info_by_pid[current]
        total_kb += max(0, rss_kb)
        commands.append(comm)
        for child_pid in children_by_ppid.get(current, ()):
            if child_pid not in visited:
                queue.append(child_pid)

    return (total_kb, commands)


def _run_with_tree_rss_sampling(
    cmd: list[str],
    *,
    env: dict[str, str],
    timeout_sec: float = 1500.0,
) -> dict[str, object]:
    """Run subprocess while polling descendant process-tree RSS every 250 ms."""
    started = time.monotonic()
    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=env,
    )

    stop_event = threading.Event()
    state: dict[str, object] = {
        "sample_count": 0,
        "peak_rss_kb": 0,
        "peak_commands": [],
    }

    def _sample_once() -> None:
        ps_proc = subprocess.run(
            ["ps", "-Ao", "pid=,ppid=,rss=,comm="],
            capture_output=True,
            text=True,
            check=False,
        )
        if ps_proc.returncode != 0:
            return
        rss_kb, commands = sum_descendant_rss_kb(ps_proc.stdout, proc.pid)
        state["sample_count"] = int(state["sample_count"]) + 1
        if rss_kb > int(state["peak_rss_kb"]):
            state["peak_rss_kb"] = rss_kb
            state["peak_commands"] = commands

    def _sampler_loop() -> None:
        while not stop_event.is_set():
            _sample_once()
            if proc.poll() is not None:
                break
            stop_event.wait(POLL_INTERVAL_SEC)

    sampler = threading.Thread(target=_sampler_loop, daemon=True)
    sampler.start()
    try:
        stdout, stderr = proc.communicate(timeout=timeout_sec)
    except subprocess.TimeoutExpired:
        proc.kill()
        stdout, stderr = proc.communicate()
        stop_event.set()
        sampler.join(timeout=2.0)
        raise RuntimeError(f"command timed out after {timeout_sec}s: {cmd[0]}")
    finally:
        stop_event.set()
        sampler.join(timeout=2.0)

    elapsed_sec = round(time.monotonic() - started, 3)
    peak_kb = int(state["peak_rss_kb"])
    return {
        "returncode": proc.returncode,
        "stdout": stdout,
        "stderr": stderr,
        "elapsed_sec": elapsed_sec,
        "sample_count": int(state["sample_count"]),
        "peak_tree_rss_kb": peak_kb,
        "peak_tree_rss_bytes": peak_kb * 1024,
        "peak_tree_commands": list(state["peak_commands"]),
    }


def _assert_safe_synthetic_image(image_path: Path) -> tuple[int, str]:
    """Ensure image_path is not inside firmware/ and does not match Nikon digests."""
    resolved_parts = [part.lower() for part in image_path.parts]
    if "firmware" in resolved_parts:
        raise ValueError(f"refusing to import firmware path: {image_path}")
    if not image_path.is_file():
        raise FileNotFoundError(f"benchmark image not found: {image_path}")
    size = image_path.stat().st_size
    if size != gen_synthetic_arm64.SYNTH_IMAGE_SIZE:
        raise ValueError(
            f"expected {gen_synthetic_arm64.SYNTH_IMAGE_SIZE}-byte synthetic image, got {size}"
        )
    digest = gen_synthetic_arm64.file_sha256(image_path)
    if digest in KNOWN_NIKON_SHA256:
        raise ValueError("refusing to import known Nikon firmware SHA-256")
    return (size, digest)


def _ensure_ghidra_java_home_saved(
    project_dir: Path,
    ghidra_dir: Path,
    java_home: Path,
) -> tuple[Path, Path]:
    """Ensure non-interactive Ghidra LaunchSupport finds java_home.save on Linux/macOS."""
    resolved_jdk = str(java_home.resolve()) + "\n"
    xdg_cfg = project_dir.resolve() / ".xdg_config"
    xdg_cache = project_dir.resolve() / ".xdg_cache"
    java_save_dir = xdg_cfg / "ghidra" / ghidra_dir.name
    java_save_dir.mkdir(parents=True, exist_ok=True)
    xdg_cache.mkdir(parents=True, exist_ok=True)
    (java_save_dir / "java_home.save").write_text(resolved_jdk, encoding="utf-8")

    if sys.platform == "darwin":
        mac_save_dir = Path.home() / "Library" / "ghidra" / ghidra_dir.name
        try:
            mac_save_dir.mkdir(parents=True, exist_ok=True)
            mac_save_file = mac_save_dir / "java_home.save"
            if not mac_save_file.is_file():
                mac_save_file.write_text(resolved_jdk, encoding="utf-8")
        except OSError:
            pass

    return (xdg_cfg, xdg_cache)


def wrap_raw_arm64_as_elf64(
    raw_image_path: Path,
    elf_output_path: Path,
    *,
    base_addr: int = gen_synthetic_arm64.SYNTH_BASE_ADDR,
) -> Path:
    """Wrap a raw AArch64 image in a 4 KiB ET_EXEC EM_AARCH64 ELF64 header at base_addr.

    `rea-agents@6.10.1` admits `REA_GHIDRA_PROJECT_PATH` (`existing-project-private-copy`)
    only for native ELF/PE/Mach-O targets without fresh-import raw-binary flags. Prepending
    a deterministic 4096-byte single-PT_LOAD ELF64 header maps byte 0 of `raw_image_path`
    to `base_addr` (`0x40160000`) identically while satisfying REA's existing-project contract.
    """
    raw_size = raw_image_path.stat().st_size
    shstr = b"\x00.text\x00.shstrtab\x00"
    header = bytearray(0x1000)

    ehdr = (
        b"\x7fELF\x02\x01\x01\x00"
        + b"\x00" * 8
        + struct.pack(
            "<HHIQQQIHHHHHH",
            2,    # ET_EXEC
            183,  # EM_AARCH64
            1,    # EV_CURRENT
            base_addr,
            64,     # e_phoff
            0x100,  # e_shoff
            0,      # e_flags
            64,     # e_ehsize
            56,     # e_phentsize
            1,      # e_phnum
            64,     # e_shentsize
            3,      # e_shnum
            2,      # e_shstrndx
        )
    )
    phdr = struct.pack(
        "<IIQQQQQQ",
        1,       # PT_LOAD
        5,       # PF_R | PF_X
        0x1000,  # p_offset
        base_addr,
        base_addr,
        raw_size,
        raw_size,
        0x1000,
    )
    header[0:64] = ehdr
    header[64:120] = phdr
    header[0x80 : 0x80 + len(shstr)] = shstr

    sec_null = struct.pack("<IIQQQQIIQQ", 0, 0, 0, 0, 0, 0, 0, 0, 0, 0)
    sec_text = struct.pack(
        "<IIQQQQIIQQ", 1, 1, 6, base_addr, 0x1000, raw_size, 0, 0, 4, 0
    )
    sec_shstr = struct.pack(
        "<IIQQQQIIQQ", 7, 3, 0, 0, 0x80, len(shstr), 0, 0, 1, 0
    )
    header[0x100 : 0x100 + 192] = sec_null + sec_text + sec_shstr

    elf_output_path.parent.mkdir(parents=True, exist_ok=True)
    with elf_output_path.open("wb") as dst, raw_image_path.open("rb") as src:
        dst.write(header)
        while True:
            chunk = src.read(gen_synthetic_arm64.STREAM_CHUNK_BYTES)
            if not chunk:
                break
            dst.write(chunk)
    return elf_output_path


def run_headless_import(
    image_path: Path,
    project_dir: Path,
    project_name: str,
    *,
    maxmem: str = REQUIRED_MAXMEM,
) -> dict[str, object]:
    """Import and analyze synthetic ARM64 image into a persistent Ghidra 12.2 .gpr."""
    if maxmem != REQUIRED_MAXMEM:
        raise ValueError(f"LAB-01 requires MAXMEM={REQUIRED_MAXMEM}, got {maxmem!r}")
    size, digest = _assert_safe_synthetic_image(image_path)

    paths = resolve_host_paths()
    analyze_headless = paths["analyze_headless"]
    if not analyze_headless.is_file():
        raise FileNotFoundError(f"Ghidra analyzeHeadless not found: {analyze_headless}")

    project_dir.mkdir(parents=True, exist_ok=True)
    elf_path = wrap_raw_arm64_as_elf64(
        image_path,
        project_dir / f"{project_name}.elf",
        base_addr=int(DEFAULT_BASE_ADDR, 16),
    )
    xdg_cfg, xdg_cache = _ensure_ghidra_java_home_saved(
        project_dir,
        paths["ghidra_dir"],
        paths["java_home"],
    )

    env = dict(os.environ)
    env["PATH"] = f"{paths['java_home'] / 'bin'}:{paths['node_bin']}:{env.get('PATH', '')}"
    env["GHIDRA_INSTALL_DIR"] = str(paths["ghidra_dir"])
    env["JAVA_HOME"] = str(paths["java_home"])
    env["XDG_CONFIG_HOME"] = str(xdg_cfg)
    env["XDG_CACHE_HOME"] = str(xdg_cache)
    env["MAXMEM"] = REQUIRED_MAXMEM
    env["GHIDRA_MAXMEM"] = REQUIRED_MAXMEM
    env["GHIDRA_HEADLESS_MAXMEM"] = REQUIRED_MAXMEM
    env["GHIDRA_HEADLESS_JAVA_OPTIONS"] = BOUNDED_JAVA_OPTIONS
    env.pop("_JAVA_OPTIONS", None)
    env.pop("JAVA_TOOL_OPTIONS", None)
    env.pop("REA_GHIDRA_CHECKPOINT_DIR", None)

    cmd = [
        str(analyze_headless),
        str(project_dir.resolve()),
        project_name,
        "-import",
        str(elf_path.resolve()),
        "-processor",
        "AARCH64:LE:64:v8A",
        "-overwrite",
    ]
    run_info = _run_with_tree_rss_sampling(cmd, env=env, timeout_sec=1500.0)
    gpr_path = project_dir / f"{project_name}.gpr"
    ok = run_info["returncode"] == 0 and gpr_path.is_file()

    return {
        "ok": ok,
        "returncode": run_info["returncode"],
        "elapsed_sec": run_info["elapsed_sec"],
        "maxmem": maxmem,
        "java_options": BOUNDED_JAVA_OPTIONS,
        "image_bytes": size,
        "image_sha256": digest,
        "wrapped_elf_path": str(elf_path),
        "gpr_path": str(gpr_path),
        "sample_count": run_info["sample_count"],
        "peak_tree_rss_kb": run_info["peak_tree_rss_kb"],
        "peak_tree_rss_bytes": run_info["peak_tree_rss_bytes"],
        "peak_tree_commands": run_info["peak_tree_commands"],
        "stderr_tail": "\n".join(str(run_info["stderr"]).splitlines()[-15:]),
    }


def run_warm_rea_query(
    image_path: Path,
    gpr_path: Path,
    *,
    address: str = DEFAULT_BASE_ADDR,
) -> dict[str, object]:
    """Execute warm REA function query bound to pre-analyzed REA_GHIDRA_PROJECT_PATH."""
    if not gpr_path.is_file():
        raise FileNotFoundError(f"Ghidra project file not found: {gpr_path}")

    paths = resolve_host_paths()
    rea_bin = paths["rea_bin"]
    if not rea_bin.is_file():
        raise FileNotFoundError(f"global rea binary not found: {rea_bin}")

    elf_candidate = gpr_path.with_suffix(".elf")
    target_path = elf_candidate if elf_candidate.is_file() else image_path
    xdg_cfg, xdg_cache = _ensure_ghidra_java_home_saved(
        gpr_path.resolve().parent,
        paths["ghidra_dir"],
        paths["java_home"],
    )

    env = dict(os.environ)
    env["PATH"] = f"{paths['java_home'] / 'bin'}:{paths['node_bin']}:{env.get('PATH', '')}"
    env["GHIDRA_INSTALL_DIR"] = str(paths["ghidra_dir"])
    env["JAVA_HOME"] = str(paths["java_home"])
    env["XDG_CONFIG_HOME"] = str(xdg_cfg)
    env["XDG_CACHE_HOME"] = str(xdg_cache)
    env["GHIDRA_HEADLESS_MAXMEM"] = REQUIRED_MAXMEM
    env["GHIDRA_HEADLESS_JAVA_OPTIONS"] = BOUNDED_JAVA_OPTIONS
    env["REA_GHIDRA_PROJECT_PATH"] = str(gpr_path.resolve())
    env["REA_GHIDRA_PROGRAM_NAME"] = target_path.name
    env["REA_GHIDRA_STARTUP_TIMEOUT_MS"] = "1800000"
    env.pop("_JAVA_OPTIONS", None)
    env.pop("JAVA_TOOL_OPTIONS", None)
    env.pop("REA_GHIDRA_CHECKPOINT_DIR", None)
    checkpoint_dir_unset = "REA_GHIDRA_CHECKPOINT_DIR" not in env

    cmd = [
        str(rea_bin),
        "function",
        str(target_path.resolve()),
        address,
        "--provider",
        "ghidra",
        "--json",
    ]
    run_info = _run_with_tree_rss_sampling(cmd, env=env, timeout_sec=300.0)
    raw_stdout = str(run_info["stdout"]).strip()
    pseudocode = ""
    parse_error = None

    if run_info["returncode"] == 0 and raw_stdout:
        try:
            payload = json.loads(raw_stdout)
            norm = payload.get("normalized_result") or {}
            if isinstance(norm, dict):
                pseudocode = str(norm.get("pseudocode") or "")
        except json.JSONDecodeError as exc:
            parse_error = str(exc)
    else:
        parse_error = str(run_info["stderr"]).strip() or f"exit {run_info['returncode']}"

    ok = (
        run_info["returncode"] == 0
        and parse_error is None
        and len(pseudocode.strip()) > 0
        and float(run_info["elapsed_sec"]) < WARM_QUERY_MAX_SEC
    )
    return {
        "ok": ok,
        "returncode": run_info["returncode"],
        "address": address,
        "elapsed_sec": run_info["elapsed_sec"],
        "checkpoint_dir_unset": checkpoint_dir_unset,
        "pseudocode": pseudocode,
        "peak_tree_rss_kb": run_info["peak_tree_rss_kb"],
        "peak_tree_rss_bytes": run_info["peak_tree_rss_bytes"],
        "error": parse_error,
    }


def run_antigravity_doctor() -> dict[str, object]:
    """Verify Antigravity REA MCP registration and rea doctor health."""
    paths = resolve_host_paths()
    rea_bin = paths["rea_bin"]
    mcp_config_path = paths["mcp_config"]

    env = dict(os.environ)
    env["PATH"] = f"{paths['java_home'] / 'bin'}:{paths['node_bin']}:{env.get('PATH', '')}"
    env["GHIDRA_INSTALL_DIR"] = str(paths["ghidra_dir"])
    env["JAVA_HOME"] = str(paths["java_home"])
    env.pop("_JAVA_OPTIONS", None)
    env.pop("JAVA_TOOL_OPTIONS", None)
    env.pop("REA_GHIDRA_CHECKPOINT_DIR", None)

    proc = subprocess.run(
        [
            str(rea_bin),
            "doctor",
            "--client",
            "antigravity",
            "--provider",
            "ghidra",
            "--format",
            "json",
        ],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    healthy = False
    doctor_raw: dict[str, object] = {}
    if proc.stdout.strip():
        try:
            doctor_raw = json.loads(proc.stdout)
            healthy = bool(doctor_raw.get("healthy") is True)
        except json.JSONDecodeError:
            healthy = False

    hot_cold_catalog = False
    startup_timeout_ms = ""
    ghidra_install_dir_set = False
    java_home_set = False
    checkpoint_dir_absent = False

    if mcp_config_path.is_file():
        cfg = json.loads(mcp_config_path.read_text(encoding="utf-8"))
        servers = cfg.get("mcpServers") or {}
        rea_entry = servers.get("rea") or {}
        args_list = [str(x) for x in (rea_entry.get("args") or [])]
        server_env = rea_entry.get("env") or {}
        hot_cold_catalog = (
            server_env.get("REA_MCP_TOOL_CATALOG_PROFILE") == "hot-cold"
            or "hot-cold" in args_list
        )
        startup_timeout_ms = str(server_env.get("REA_GHIDRA_STARTUP_TIMEOUT_MS", ""))
        ghidra_install_dir_set = bool(server_env.get("GHIDRA_INSTALL_DIR"))
        java_home_set = bool(server_env.get("JAVA_HOME"))
        checkpoint_dir_absent = "REA_GHIDRA_CHECKPOINT_DIR" not in server_env

    return {
        "healthy": healthy,
        "doctor_returncode": proc.returncode,
        "mcp_config_path": str(mcp_config_path),
        "hot_cold_catalog": hot_cold_catalog,
        "startup_timeout_ms": startup_timeout_ms,
        "ghidra_install_dir_set": ghidra_install_dir_set,
        "java_home_set": java_home_set,
        "checkpoint_dir_absent": checkpoint_dir_absent,
    }


def run_benchmark(
    image_path: Path,
    project_dir: Path,
    project_name: str,
    receipt_path: Path,
) -> dict[str, object]:
    """Execute full host RAM precheck, headless Ghidra import, warm REA query, and doctor check."""
    if not image_path.is_file():
        gen_synthetic_arm64.generate_synthetic_image(image_path)

    print("[bench] 1/4 host RAM precheck...", file=sys.stderr, flush=True)
    precheck = run_host_memory_precheck()
    print("[bench] 2/4 analyzeHeadless import (GHIDRA_HEADLESS_MAXMEM=8G)...", file=sys.stderr, flush=True)
    headless = run_headless_import(
        image_path,
        project_dir,
        project_name,
        maxmem=REQUIRED_MAXMEM,
    )
    print(
        f"[bench] 2/4 done: rc={headless['returncode']} elapsed={headless['elapsed_sec']}s "
        f"peak_rss={headless['peak_tree_rss_bytes']}B",
        file=sys.stderr,
        flush=True,
    )
    gpr_path = project_dir / f"{project_name}.gpr"
    print("[bench] 3/4 warm REA function query...", file=sys.stderr, flush=True)
    warm = run_warm_rea_query(image_path, gpr_path, address=DEFAULT_BASE_ADDR)
    print(
        f"[bench] 3/4 done: rc={warm['returncode']} elapsed={warm['elapsed_sec']}s",
        file=sys.stderr,
        flush=True,
    )
    print("[bench] 4/4 rea doctor check...", file=sys.stderr, flush=True)
    doctor = run_antigravity_doctor()

    peak_bytes = max(
        int(headless["peak_tree_rss_bytes"]),
        int(warm["peak_tree_rss_bytes"]),
    )
    peak_kb = peak_bytes // 1024

    checks = {
        "host_ram_precheck_ran": bool(precheck.get("ok") is True),
        "maxmem_is_8g": headless.get("maxmem") == REQUIRED_MAXMEM,
        "headless_import_ok": bool(headless.get("ok") is True),
        "peak_rss_under_11gib": MIN_VALID_RSS_BYTES < peak_bytes < PEAK_RSS_CEILING_BYTES,
        "warm_rea_pseudocode_ok": bool(warm.get("ok") is True),
        "antigravity_doctor_healthy": (
            bool(doctor.get("healthy") is True)
            and bool(doctor.get("hot_cold_catalog") is True)
            and doctor.get("startup_timeout_ms") == "1800000"
            and bool(doctor.get("ghidra_install_dir_set") is True)
            and bool(doctor.get("java_home_set") is True)
            and bool(doctor.get("checkpoint_dir_absent") is True)
        ),
    }

    receipt: dict[str, object] = {
        "image": str(image_path),
        "image_bytes": headless["image_bytes"],
        "image_sha256": headless["image_sha256"],
        "base_addr": DEFAULT_BASE_ADDR,
        "maxmem": REQUIRED_MAXMEM,
        "peak_rss_ceiling_bytes": PEAK_RSS_CEILING_BYTES,
        "peak_tree_rss_kb": peak_kb,
        "peak_tree_rss_bytes": peak_bytes,
        "peak_tree_rss_gib": round(peak_bytes / (1024**3), 4),
        "poll_interval_sec": POLL_INTERVAL_SEC,
        "host_precheck": precheck,
        "headless_import": headless,
        "warm_rea_query": warm,
        "antigravity_doctor": doctor,
        "checks": checks,
    }
    receipt_path.parent.mkdir(parents=True, exist_ok=True)
    receipt_path.write_text(json.dumps(receipt, indent=2), encoding="utf-8")
    return receipt


def _repo_root() -> Path:
    return Path(__file__).resolve().parent.parent


def main(argv: list[str] | None = None) -> int:
    root = _repo_root()
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--image",
        type=Path,
        default=root / "build" / "synth" / "synth_88m.bin",
        help="path to synthetic ARM64 image",
    )
    parser.add_argument(
        "--project-dir",
        type=Path,
        default=root / "build" / "ghidra",
        help="destination Ghidra project directory",
    )
    parser.add_argument(
        "--project-name",
        default="synth_88m",
        help="Ghidra project name",
    )
    parser.add_argument(
        "--receipt",
        type=Path,
        default=root / "build" / "ghidra" / "bench_receipt.json",
        help="output JSON receipt path",
    )
    parser.add_argument("--json", action="store_true", help="print JSON receipt")
    args = parser.parse_args(argv)

    try:
        receipt = run_benchmark(
            args.image,
            args.project_dir,
            args.project_name,
            args.receipt,
        )
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(receipt, indent=2))
    else:
        print(f"benchmark receipt: {args.receipt}")
        print(
            f"  peak_tree_rss: {receipt['peak_tree_rss_bytes']} bytes "
            f"({receipt['peak_tree_rss_gib']} GiB)"
        )
        for name, passed in receipt["checks"].items():
            print(f"  check {name}: {'PASS' if passed else 'FAIL'}")

    failed = [k for k, v in receipt["checks"].items() if v is not True]
    if failed:
        print(f"error: benchmark checks failed: {', '.join(failed)}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
