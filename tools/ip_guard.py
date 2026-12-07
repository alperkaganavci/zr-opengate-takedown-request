#!/usr/bin/env python3
"""Three-layer Git pre-commit IP leak and refs/ non-execution guard.

Pure Python 3.12 stdlib module safe under `python -I`. Inspects staged index
blobs, tracked files, or explicit paths without reading firmware/ or refs/.
"""
from __future__ import annotations

import argparse
import ast
from dataclasses import asdict, dataclass
import hashlib
import json
import math
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys

BLOCKED_PREFIXES: tuple[str, ...] = (
    "firmware/",
    "keys/",
    "captures/",
    "payloads/",
    "private/",
    "refs/",
    "build/",
    "runs/",
    ".zcode/",
    ".venv/",
)

BLOCKED_EXTENSIONS: tuple[str, ...] = (
    ".bin",
    ".fxpatch",
    ".gpr",
    ".rep",
    ".elf",
    ".o",
    ".so",
    ".dylib",
)

KNOWN_NIKON_SHA256: frozenset[str] = frozenset(
    {
        "de1eb5af56568e4921a0eb5e50942f06a6c00205f76dd9d2a4e42364d7476e93",
        "3a0fc6a5d1de5db10075e12e9754a83717fb63457897d5c6d1f9a74db4612c50",
        "43bf4f5f1278fa6b0a551ceb6fa4ee749dc74bbc8a5ef4fba19b30062184e546",
        "5fa08a63b55508b578850b6e08b829c3dbaf3a9006e9c704dd771ef53f61548a",
    }
)

HEADER_END = 0x260
CLEAR_END = 0x280
SPACE_LABEL = b" " * 32
ENTROPY_WINDOW_BYTES = 4096
MAX_SLICE_ENTROPY = 7.40

_WINDOW_TERMS: tuple[float, ...] = (0.0,) + tuple(
    -(count / ENTROPY_WINDOW_BYTES) * math.log2(count / ENTROPY_WINDOW_BYTES)
    for count in range(1, ENTROPY_WINDOW_BYTES + 1)
)

CONTIGUOUS_HEX_RE = re.compile(r"(?<![0-9a-fA-F])[0-9a-fA-F]{96,}(?![0-9a-fA-F])")
DENSE_BYTE_LITERALS_RE = re.compile(r"(?:0x[0-9a-fA-F]{2}\s*,\s*){31,}0x[0-9a-fA-F]{2}")
REFS_PATH_RE = re.compile(r"(?:^|[/\\]|[\s\"'])refs(?:/|$)")
SHELL_SHEBANG_RE = re.compile(r"^#!.*\b(?:sh|bash|zsh)\b")
SHELL_REFS_EXEC_RE = re.compile(
    r"(?:^|[;&|]\s*|\$\(\s*)(?:(?:\S*/)?(?:python[0-9.]*|sh|bash|zsh|cargo|make|node|npx|env)\b[^\n#]*?(?:^|[\s\"'/])refs/|\.?/?refs/\S+)"
)

EXEC_CALLEES: frozenset[str] = frozenset(
    {
        "run",
        "Popen",
        "call",
        "check_call",
        "check_output",
        "os.system",
        "os.popen",
        "os.execl",
        "os.execle",
        "os.execlp",
        "os.execlpe",
        "os.execv",
        "os.execve",
        "os.execvp",
        "os.execvpe",
        "os.spawnl",
        "os.spawnle",
        "os.spawnlp",
        "os.spawnlpe",
        "os.spawnv",
        "os.spawnve",
        "os.spawnvp",
        "os.spawnvpe",
        "importlib.import_module",
        "importlib.util.spec_from_file_location",
        "spec_from_file_location",
        "runpy.run_path",
        "run_path",
        "exec",
        "eval",
        "compile",
    }
)

PRE_COMMIT_HOOK_SCRIPT = """#!/bin/sh
set -eu
REPO_ROOT="$(git rev-parse --show-toplevel)"
GUARD="$REPO_ROOT/tools/ip_guard.py"
if [ ! -f "$GUARD" ]; then
  echo "error: missing IP guard script at $GUARD" >&2
  exit 1
fi
if [ -x "$REPO_ROOT/.venv/bin/python" ]; then
  exec "$REPO_ROOT/.venv/bin/python" -I "$GUARD" --staged
elif command -v python3 >/dev/null 2>&1; then
  exec python3 -I "$GUARD" --staged
else
  echo "error: python3 not available to run IP guard" >&2
  exit 1
fi
"""


@dataclass(frozen=True)
class Violation:
    path: str
    rule: str
    detail: str


def entropy(data: bytes) -> float:
    """Shannon entropy in bits per byte."""
    if not data:
        return 0.0
    total = len(data)
    result = 0.0
    for value in set(data):
        share = data.count(value) / total
        result -= share * math.log2(share)
    return result


def tail_from_digest(digest: bytes) -> bytes:
    """Deterministic 12-byte ZR outer header tail derived from digest[0]."""
    state = digest[0]
    result = bytearray()
    for index in range(32):
        state = (214013 * state + 2531011) & 0xFFFFFFFF
        if index >= 20:
            result.append((state >> 16) & 0xFF)
    return bytes(result)


def is_zr_outer_header(data: bytes) -> bool:
    """Detect authentic or synthetic 640-byte Nikon ZR outer package headers."""
    if len(data) < CLEAR_END:
        return False
    h0 = data[0x000:0x020]
    h0_rev = data[0x220:0x240]
    digest = data[0x240:0x254]
    tail = data[0x254:0x260]
    clear_spaces = data[HEADER_END:CLEAR_END]
    return (
        h0_rev == h0[::-1]
        and tail == tail_from_digest(digest)
        and clear_spaces == SPACE_LABEL
    )


def _find_high_entropy_window(data: bytes) -> tuple[int, float] | None:
    if len(data) < ENTROPY_WINDOW_BYTES:
        return None
    counts = [0] * 256
    for byte_val in data[:ENTROPY_WINDOW_BYTES]:
        counts[byte_val] += 1
    approx = sum(_WINDOW_TERMS[c] for c in counts if c)
    if approx > MAX_SLICE_ENTROPY - 1e-6:
        exact = entropy(data[:ENTROPY_WINDOW_BYTES])
        if exact > MAX_SLICE_ENTROPY:
            return (0, exact)

    for idx in range(ENTROPY_WINDOW_BYTES, len(data)):
        out_b = data[idx - ENTROPY_WINDOW_BYTES]
        in_b = data[idx]
        if out_b != in_b:
            co = counts[out_b]
            ci = counts[in_b]
            approx += (
                _WINDOW_TERMS[co - 1]
                - _WINDOW_TERMS[co]
                + _WINDOW_TERMS[ci + 1]
                - _WINDOW_TERMS[ci]
            )
            counts[out_b] = co - 1
            counts[in_b] = ci + 1
            if approx > MAX_SLICE_ENTROPY - 1e-6:
                start = idx - ENTROPY_WINDOW_BYTES + 1
                exact = entropy(data[start : idx + 1])
                if exact > MAX_SLICE_ENTROPY:
                    return (start, exact)
    return None


def _dotted_name(expr: ast.AST) -> str:
    parts: list[str] = []
    cur = expr
    while isinstance(cur, ast.Attribute):
        parts.append(cur.attr)
        cur = cur.value
    if isinstance(cur, ast.Name):
        parts.append(cur.id)
        return ".".join(reversed(parts))
    return ""


def _collect_string_literals(node: ast.AST) -> list[str]:
    return [
        sub.value
        for sub in ast.walk(node)
        if isinstance(sub, ast.Constant) and isinstance(sub.value, str)
    ]


def _mentions_refs(value: str) -> bool:
    return bool(REFS_PATH_RE.search(value))


def inspect_python_refs_usage(rel_path: str, text: str) -> list[Violation]:
    """Parse Python AST to block imports, sys.path edits, or execution into refs/."""
    try:
        tree = ast.parse(text, filename=rel_path)
    except SyntaxError as exc:
        return [
            Violation(
                path=rel_path,
                rule="python-syntax-error",
                detail=f"invalid Python syntax at line {exc.lineno}: {exc.msg}",
            )
        ]

    violations: list[Violation] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "refs" or alias.name.startswith("refs."):
                    violations.append(
                        Violation(
                            path=rel_path,
                            rule="refs-python-import",
                            detail=f"forbidden import {alias.name!r} at line {node.lineno}",
                        )
                    )
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            if mod == "refs" or mod.startswith("refs."):
                violations.append(
                    Violation(
                        path=rel_path,
                        rule="refs-python-import",
                        detail=f"forbidden import from {mod!r} at line {node.lineno}",
                    )
                )
        elif isinstance(node, ast.Call):
            callee = _dotted_name(node.func)
            call_nodes = [*node.args, *(kw.value for kw in node.keywords)]
            strings = [s for arg in call_nodes for s in _collect_string_literals(arg)]

            is_sys_path_call = callee in (
                "sys.path.append",
                "sys.path.insert",
                "sys.path.extend",
            ) or (
                isinstance(node.func, ast.Attribute)
                and node.func.attr in ("append", "insert", "extend")
                and _dotted_name(node.func.value).endswith("sys.path")
            )
            if is_sys_path_call and any(_mentions_refs(s) for s in strings):
                violations.append(
                    Violation(
                        path=rel_path,
                        rule="refs-sys-path",
                        detail=f"sys.path mutation targeting refs/ at line {node.lineno}",
                    )
                )
                continue

            is_exec_call = callee.startswith("subprocess.") or callee in EXEC_CALLEES
            if is_exec_call and any(
                _mentions_refs(s) or s == "refs" or s.startswith("refs.")
                for s in strings
            ):
                violations.append(
                    Violation(
                        path=rel_path,
                        rule="refs-exec",
                        detail=f"execution/import call {callee!r} targeting refs/ at line {node.lineno}",
                    )
                )
        elif isinstance(node, ast.AugAssign):
            if _dotted_name(node.target) == "sys.path" and any(
                _mentions_refs(s) for s in _collect_string_literals(node.value)
            ):
                violations.append(
                    Violation(
                        path=rel_path,
                        rule="refs-sys-path",
                        detail=f"sys.path augmented assignment targeting refs/ at line {node.lineno}",
                    )
                )
        elif isinstance(node, ast.Assign):
            if any(_dotted_name(t) == "sys.path" for t in node.targets) and any(
                _mentions_refs(s) for s in _collect_string_literals(node.value)
            ):
                violations.append(
                    Violation(
                        path=rel_path,
                        rule="refs-sys-path",
                        detail=f"sys.path assignment targeting refs/ at line {node.lineno}",
                    )
                )
    return violations


def inspect_shell_refs_usage(rel_path: str, text: str) -> list[Violation]:
    """Reject shell commands executing scripts or tools inside refs/."""
    violations: list[Violation] = []
    for lineno, raw_line in enumerate(text.splitlines(), start=1):
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if SHELL_REFS_EXEC_RE.search(stripped):
            violations.append(
                Violation(
                    path=rel_path,
                    rule="refs-shell-exec",
                    detail=f"shell command invokes refs/ at line {lineno}",
                )
            )
    return violations


def inspect_entry(rel_path: str, data: bytes) -> list[Violation]:
    """Run all 3 guardrail layers against a repository-relative path and byte payload."""
    violations: list[Violation] = []
    normalized = rel_path.replace("\\", "/")
    while normalized.startswith("./"):
        normalized = normalized[2:]

    posix_parts = normalized.split("/") if normalized else []
    if not normalized or normalized.startswith("/") or ".." in posix_parts:
        violations.append(
            Violation(
                path=rel_path,
                rule="invalid-path",
                detail=f"non-normalized or parent-traversal path {rel_path!r}",
            )
        )
        return violations

    # Layer 1: Forbidden directory prefixes and binary/project extensions
    for prefix in BLOCKED_PREFIXES:
        bare = prefix.rstrip("/")
        if normalized == bare or normalized.startswith(prefix):
            violations.append(
                Violation(
                    path=rel_path,
                    rule="blocked-path-prefix",
                    detail=f"path resides inside blocked directory {prefix!r}",
                )
            )

    ext = PurePosixPath(normalized).suffix.lower()
    if ext in BLOCKED_EXTENSIONS:
        violations.append(
            Violation(
                path=rel_path,
                rule="blocked-extension",
                detail=f"file extension {ext!r} is forbidden in Git",
            )
        )

    # Layer 2: Known Nikon SHA-256 digests, ZR outer header, NUL binary, entropy, hex dumps
    digest_hex = hashlib.sha256(data).hexdigest()
    if digest_hex in KNOWN_NIKON_SHA256:
        violations.append(
            Violation(
                path=rel_path,
                rule="known-nikon-sha256",
                detail=f"blob SHA-256 {digest_hex[:16]}... matches known Nikon ZR firmware",
            )
        )

    if is_zr_outer_header(data):
        violations.append(
            Violation(
                path=rel_path,
                rule="zr-outer-header",
                detail="blob begins with 640-byte Nikon ZR outer container header",
            )
        )

    if b"\x00" in data:
        violations.append(
            Violation(
                path=rel_path,
                rule="binary-nul-byte",
                detail="blob contains binary NUL byte(s)",
            )
        )

    high_ent = _find_high_entropy_window(data)
    if high_ent is not None:
        win_offset, win_ent = high_ent
        violations.append(
            Violation(
                path=rel_path,
                rule="high-entropy-slice",
                detail=(
                    f"{ENTROPY_WINDOW_BYTES}-byte slice at offset 0x{win_offset:x} "
                    f"has entropy {win_ent:.3f} > {MAX_SLICE_ENTROPY:.2f} bits/byte"
                ),
            )
        )

    text = data.decode("utf-8", errors="replace")
    hex_match = CONTIGUOUS_HEX_RE.search(text)
    if hex_match is not None:
        violations.append(
            Violation(
                path=rel_path,
                rule="contiguous-hex-dump",
                detail=f"contiguous hex run of {len(hex_match.group(0))} chars (>= 96)",
            )
        )

    if DENSE_BYTE_LITERALS_RE.search(text) is not None:
        violations.append(
            Violation(
                path=rel_path,
                rule="dense-byte-literals",
                detail="contains >= 32 comma-separated 0x.. byte literals",
            )
        )

    # Layer 3: Non-execution and non-import of refs/
    if ext == ".py":
        violations.extend(inspect_python_refs_usage(rel_path, text))
    else:
        first_line = text.splitlines()[0] if text else ""
        if ext in (".sh", ".bash", ".zsh") or SHELL_SHEBANG_RE.match(first_line):
            violations.extend(inspect_shell_refs_usage(rel_path, text))

    return violations


def _run_git_bytes(repo_root: Path, git_args: list[str]) -> bytes:
    proc = subprocess.run(
        ["git", "-C", str(repo_root), *git_args],
        capture_output=True,
        check=False,
    )
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"git {' '.join(git_args)} failed: {err}")
    return proc.stdout


def inspect_staged(repo_root: Path) -> list[Violation]:
    """Inspect all staged index entries (ACMR) in repo_root."""
    raw_names = _run_git_bytes(
        repo_root, ["diff", "--cached", "--name-only", "--diff-filter=ACMR", "-z"]
    )
    rel_paths = [entry.decode("utf-8") for entry in raw_names.split(b"\x00") if entry]
    violations: list[Violation] = []
    for rel_path in rel_paths:
        blob = _run_git_bytes(repo_root, ["show", f":{rel_path}"])
        violations.extend(inspect_entry(rel_path, blob))
    return violations


def inspect_all_tracked(repo_root: Path) -> list[Violation]:
    """Inspect all tracked working-tree files reported by git ls-files."""
    raw_names = _run_git_bytes(repo_root, ["ls-files", "-z"])
    rel_paths = [entry.decode("utf-8") for entry in raw_names.split(b"\x00") if entry]
    violations: list[Violation] = []
    for rel_path in rel_paths:
        full_path = repo_root / rel_path
        if not full_path.is_file():
            continue
        violations.extend(inspect_entry(rel_path, full_path.read_bytes()))
    return violations


def inspect_paths(paths: list[Path], repo_root: Path) -> list[Violation]:
    """Inspect explicit files relative to repo_root."""
    abs_root = os.path.abspath(repo_root)
    violations: list[Violation] = []
    for target in paths:
        abs_target = os.path.abspath(target)
        if not os.path.isfile(abs_target):
            raise FileNotFoundError(f"path not found: {target}")
        rel = os.path.relpath(abs_target, abs_root).replace(os.sep, "/")
        violations.extend(inspect_entry(rel, Path(abs_target).read_bytes()))
    return violations


def install_pre_commit_hook(repo_root: Path) -> Path:
    """Install fail-closed POSIX pre-commit hook at <git_dir>/hooks/pre-commit."""
    raw_git_dir = _run_git_bytes(repo_root, ["rev-parse", "--git-dir"]).decode("utf-8").strip()
    git_dir = Path(raw_git_dir)
    if not git_dir.is_absolute():
        git_dir = repo_root / git_dir
    hooks_dir = git_dir / "hooks"
    hooks_dir.mkdir(parents=True, exist_ok=True)
    hook_path = hooks_dir / "pre-commit"
    hook_path.write_text(PRE_COMMIT_HOOK_SCRIPT, encoding="utf-8")
    hook_path.chmod(0o755)
    return hook_path


def _dedupe_violations(items: list[Violation]) -> list[Violation]:
    seen: set[Violation] = set()
    ordered: list[Violation] = []
    for item in items:
        if item not in seen:
            seen.add(item)
            ordered.append(item)
    return ordered


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--staged", action="store_true", help="inspect staged Git index blobs")
    parser.add_argument("--all-tracked", action="store_true", help="inspect all git ls-files entries")
    parser.add_argument(
        "--paths",
        nargs="+",
        action="extend",
        type=Path,
        default=[],
        help="inspect explicit working-tree file paths",
    )
    parser.add_argument(
        "--install-hook",
        action="store_true",
        help="install .git/hooks/pre-commit in current repository",
    )
    parser.add_argument("--json", action="store_true", help="emit JSON report")
    args = parser.parse_args(argv)

    if not (args.staged or args.all_tracked or args.paths or args.install_hook):
        print(
            "error: specify at least one of --staged, --all-tracked, --paths, or --install-hook",
            file=sys.stderr,
        )
        return 2

    try:
        top = subprocess.run(
            ["git", "rev-parse", "--show-toplevel"],
            capture_output=True,
            text=True,
            check=False,
        )
        if top.returncode != 0:
            raise RuntimeError(top.stderr.strip() or "not inside a Git repository")
        repo_root = Path(top.stdout.strip())

        installed_hook: str | None = None
        if args.install_hook:
            hook_path = install_pre_commit_hook(repo_root)
            installed_hook = str(hook_path)

        collected: list[Violation] = []
        if args.staged:
            collected.extend(inspect_staged(repo_root))
        if args.all_tracked:
            collected.extend(inspect_all_tracked(repo_root))
        if args.paths:
            collected.extend(inspect_paths(args.paths, repo_root))
        violations = _dedupe_violations(collected)
    except (OSError, RuntimeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    if args.json:
        payload: dict[str, object] = {
            "ok": len(violations) == 0,
            "violation_count": len(violations),
            "violations": [asdict(v) for v in violations],
        }
        if installed_hook is not None:
            payload["installed_hook"] = installed_hook
        print(json.dumps(payload, indent=2))
    else:
        if installed_hook is not None:
            print(f"installed pre-commit hook: {installed_hook}")
        for v in violations:
            print(f"error: {v.path}: [{v.rule}] {v.detail}", file=sys.stderr)
        if not violations and (args.staged or args.all_tracked or args.paths):
            print("ip_guard: clean (0 violations)")

    return 1 if violations else 0


if __name__ == "__main__":
    sys.exit(main())
