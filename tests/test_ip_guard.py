"""Positive and negative tests for tools/ip_guard.py and .git/hooks/pre-commit."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import random
import shutil
import stat
import subprocess
import tempfile
import unittest
from unittest import mock

from tools.ip_guard import (
    BLOCKED_EXTENSIONS,
    BLOCKED_PREFIXES,
    CLEAR_END,
    ENTROPY_WINDOW_BYTES,
    HEADER_END,
    KNOWN_NIKON_SHA256,
    SPACE_LABEL,
    inspect_all_tracked,
    inspect_entry,
    inspect_paths,
    inspect_staged,
    install_pre_commit_hook,
    is_zr_outer_header,
    tail_from_digest,
)

REPO_ROOT = Path(__file__).resolve().parents[1]


def _make_synthetic_zr_header() -> bytes:
    """Construct a synthetic 640-byte ZR outer header dynamically at runtime."""
    h0 = bytes((idx * 7 + 3) & 0xFF for idx in range(0x20))
    envelope = bytes((idx * 13 + 5) & 0xFF for idx in range(0x100))
    unknown = bytes((idx * 17 + 9) & 0xFF for idx in range(0x100))
    h0_rev = h0[::-1]
    digest = hashlib.sha1(b"synthetic-test-payload").digest()
    tail = tail_from_digest(digest)
    header = h0 + envelope + unknown + h0_rev + digest + tail + SPACE_LABEL
    assert len(header) == CLEAR_END
    assert len(header[:HEADER_END]) == HEADER_END
    return header


def _make_high_entropy_bytes(length: int, seed: int = 20261127) -> bytes:
    rng = random.Random(seed)
    # Exclude NUL (0x00) so high-entropy detection is tested independently of NUL-byte gate
    alphabet = list(range(1, 256))
    return bytes(rng.choice(alphabet) for _ in range(length))


def _init_temp_git_repo(repo_dir: Path) -> None:
    subprocess.run(["git", "init", "-q"], cwd=repo_dir, check=True)
    subprocess.run(["git", "config", "user.name", "Test Runner"], cwd=repo_dir, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.invalid"], cwd=repo_dir, check=True)
    gi = repo_dir / ".gitignore"
    gi.write_text("firmware/\nkeys/\n*.bin\n*.BIN\n", encoding="utf-8")


class IpGuardTests(unittest.TestCase):
    def test_layer1_blocks_all_forbidden_prefixes_and_extensions(self) -> None:
        clean_payload = b"# harmless ascii note\n"
        for prefix in BLOCKED_PREFIXES:
            target = f"{prefix}nested/item.txt"
            violations = inspect_entry(target, clean_payload)
            self.assertTrue(
                any(v.rule == "blocked-path-prefix" for v in violations),
                f"expected blocked-path-prefix for {target}, got {violations}",
            )

        # Parent traversal segment must also fail closed
        traversal_violations = inspect_entry("../outside.txt", clean_payload)
        self.assertTrue(any(v.rule == "invalid-path" for v in traversal_violations))

        for ext in BLOCKED_EXTENSIONS:
            lower_path = f"notes/sample{ext}"
            upper_path = f"notes/SAMPLE{ext.upper()}"
            for candidate in (lower_path, upper_path):
                violations = inspect_entry(candidate, clean_payload)
                self.assertTrue(
                    any(v.rule == "blocked-extension" for v in violations),
                    f"expected blocked-extension for {candidate}, got {violations}",
                )

    def test_layer2_blocks_digests_zr_headers_nul_entropy_and_hex_dumps_but_allows_sha256_docs(self) -> None:
        # Legitimate 64-character SHA-256 digest in markdown/JSON must pass cleanly
        doc_sha = next(iter(KNOWN_NIKON_SHA256))
        md_content = f"# Firmware Hash Reference\n\n- Package SHA-256: `{doc_sha}`\n".encode("utf-8")
        self.assertEqual(inspect_entry("docs/hashes.md", md_content), [])

        json_content = f'{{"expected_sha256": "{doc_sha}"}}\n'.encode("utf-8")
        self.assertEqual(inspect_entry("profiles/sample.json", json_content), [])

        # Raw blob whose own SHA-256 matches KNOWN_NIKON_SHA256 is rejected
        fake_raw = b"stand-in-blob"
        fake_digest = hashlib.sha256(fake_raw).hexdigest()
        with mock.patch("tools.ip_guard.KNOWN_NIKON_SHA256", frozenset({fake_digest})):
            digest_violations = inspect_entry("notes/blob.txt", fake_raw)
            self.assertTrue(any(v.rule == "known-nikon-sha256" for v in digest_violations))

        # Synthetic 640-byte ZR outer header is detected and rejected
        zr_head = _make_synthetic_zr_header()
        self.assertTrue(is_zr_outer_header(zr_head))
        header_violations = inspect_entry("notes/header.dat", zr_head)
        self.assertTrue(any(v.rule == "zr-outer-header" for v in header_violations))

        # NUL-containing binary blob is rejected
        nul_violations = inspect_entry("notes/raw.dat", b"ABCD" + bytes([0]) + b"EFGH")
        self.assertTrue(any(v.rule == "binary-nul-byte" for v in nul_violations))

        # Sliding 4096-byte entropy boundary: 4095 bytes below window size vs 4096 bytes high entropy
        short_high_ent = _make_high_entropy_bytes(ENTROPY_WINDOW_BYTES - 1)
        self.assertFalse(
            any(v.rule == "high-entropy-slice" for v in inspect_entry("notes/short.dat", short_high_ent))
        )

        exact_high_ent = b"A" * 512 + _make_high_entropy_bytes(ENTROPY_WINDOW_BYTES) + b"B" * 512
        ent_violations = inspect_entry("notes/slice.dat", exact_high_ent)
        self.assertTrue(any(v.rule == "high-entropy-slice" for v in ent_violations))

        # Contiguous >= 96 hex dump rejected, while 64-char SHA-256 above passed
        hex_dump = ("deadbeef" * 12).encode("ascii")  # 96 contiguous hex chars
        hex_violations = inspect_entry("notes/dump.txt", b"slice = " + hex_dump + b"\n")
        self.assertTrue(any(v.rule == "contiguous-hex-dump" for v in hex_violations))

        # >= 32 comma-separated 0x.. byte literals rejected
        byte_items = ", ".join(f"0x{(idx & 0xFF):02x}" for idx in range(32))
        arr_payload = f"DATA = [{byte_items}]\n".encode("ascii")
        arr_violations = inspect_entry("tools/table.py", arr_payload)
        self.assertTrue(any(v.rule == "dense-byte-literals" for v in arr_violations))

    def test_layer3_blocks_refs_import_syspath_and_execution_while_allowing_prose(self) -> None:
        refs_word = "re" + "fs"
        # Clean Python module mentioning refs/ in docstring and comments must pass
        clean_py = (
            f'"""Clean-room tool. Read-only study notes cite {refs_word}/Fenestra/host/repack.py."""\n'
            f"# Never execute code from {refs_word}/.\n"
            "def add_one(val: int) -> int:\n"
            "    return val + 1\n"
        ).encode("utf-8")
        self.assertEqual(inspect_entry("tools/clean_helper.py", clean_py), [])

        # Direct import from refs
        bad_import = f"import {refs_word}.Fenestra.host.repack\n".encode("utf-8")
        self.assertTrue(
            any(v.rule == "refs-python-import" for v in inspect_entry("tools/bad1.py", bad_import))
        )

        bad_from = f"from {refs_word}.NikonFirmwarePatch import z8patch\n".encode("utf-8")
        self.assertTrue(
            any(v.rule == "refs-python-import" for v in inspect_entry("tools/bad2.py", bad_from))
        )

        # sys.path mutation targeting refs/
        bad_syspath = (
            "import sys\n"
            f'sys.path.insert(0, "{refs_word}/Fenestra/host")\n'
        ).encode("utf-8")
        self.assertTrue(
            any(v.rule == "refs-sys-path" for v in inspect_entry("tools/bad3.py", bad_syspath))
        )

        # subprocess execution targeting refs/
        bad_subproc = (
            "import subprocess\n"
            f'subprocess.run(["python3", "{refs_word}/zr-qemu/tools/build.py"], check=True)\n'
        ).encode("utf-8")
        self.assertTrue(
            any(v.rule == "refs-exec" for v in inspect_entry("tools/bad4.py", bad_subproc))
        )

        # Shell script comment vs execution targeting refs/
        clean_sh = (
            "#!/bin/sh\n"
            f"# Reference material lives in {refs_word}/ (do not execute)\n"
            "echo ok\n"
        ).encode("utf-8")
        self.assertEqual(inspect_entry("scripts/ok.sh", clean_sh), [])

        bad_sh = (
            "#!/bin/sh\n"
            f"python3 {refs_word}/Fenestra/host/repack.py\n"
        ).encode("utf-8")
        self.assertTrue(
            any(v.rule == "refs-shell-exec" for v in inspect_entry("scripts/bad.sh", bad_sh))
        )

    def test_end_to_end_staged_index_pre_commit_hook_and_clean_live_repo(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo_dir = Path(tmp)
            _init_temp_git_repo(repo_dir)

            # Copy tools/ip_guard.py into the temporary repo so the installed hook executes it
            tools_dir = repo_dir / "tools"
            tools_dir.mkdir(parents=True, exist_ok=True)
            shutil.copy2(REPO_ROOT / "tools" / "ip_guard.py", tools_dir / "ip_guard.py")

            hook_path = install_pre_commit_hook(repo_dir)
            self.assertTrue(hook_path.is_file())
            mode = stat.S_IMODE(hook_path.stat().st_mode)
            self.assertEqual(mode & 0o755, 0o755)
            hook_text = hook_path.read_text(encoding="utf-8")
            self.assertIn("ip_guard.py", hook_text)
            self.assertIn("--staged", hook_text)

            # Force-stage a file inside gitignored firmware/ via git add -f
            fw_dir = repo_dir / "firmware"
            fw_dir.mkdir()
            leak_file = fw_dir / "leak.dat"
            leak_file.write_text("accidental force-staged file\n", encoding="utf-8")
            subprocess.run(["git", "add", "-f", "firmware/leak.dat"], cwd=repo_dir, check=True)

            staged_violations = inspect_staged(repo_dir)
            self.assertTrue(
                any(v.path == "firmware/leak.dat" and v.rule == "blocked-path-prefix" for v in staged_violations)
            )

            # Attempting git commit must fail closed via .git/hooks/pre-commit
            blocked_commit = subprocess.run(
                ["git", "commit", "-m", "should be blocked"],
                cwd=repo_dir,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertNotEqual(blocked_commit.returncode, 0)

            # Unstage leak.dat and commit clean .md + .py files
            subprocess.run(["git", "rm", "--cached", "-q", "firmware/leak.dat"], cwd=repo_dir, check=True)
            readme = repo_dir / "README.md"
            readme.write_text("# Clean Lab Note\n\nAll safety checks active.\n", encoding="utf-8")
            subprocess.run(["git", "add", ".gitignore", "README.md", "tools/ip_guard.py"], cwd=repo_dir, check=True)

            clean_commit = subprocess.run(
                ["git", "commit", "-m", "clean commit"],
                cwd=repo_dir,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(
                clean_commit.returncode,
                0,
                f"expected clean commit to pass hook, stderr={clean_commit.stderr}",
            )

        # Verify zero false positives across all tracked files and Plan 01-01 files in live repo
        self.assertEqual(inspect_all_tracked(REPO_ROOT), [])
        plan_paths = [
            REPO_ROOT / ".gitignore",
            REPO_ROOT / "pyproject.toml",
            REPO_ROOT / "tests" / "__init__.py",
            REPO_ROOT / "tools" / "arm64_build.py",
            REPO_ROOT / "tests" / "test_arm64_toolchain.py",
            REPO_ROOT / "tools" / "ip_guard.py",
            REPO_ROOT / "tests" / "test_ip_guard.py",
        ]
        self.assertEqual(inspect_paths(plan_paths, REPO_ROOT), [])


if __name__ == "__main__":
    unittest.main()
