"""Unit tests for `tools/zr_decrypt.py` (AES-256-CTR decryption of ZR packages).

Every package, key and folder below is synthetic: built in memory or in a
temporary directory. No test reads `firmware/`, `keys/`, `captures/` or
`payloads/`, and no test decrypts a Nikon package (`AGENTS.md` Rule 2).
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from tools import zr_decrypt as zd

REPO = Path(__file__).resolve().parent.parent


class DecryptTests(unittest.TestCase):
    def test_decrypts_synthetic_packages_and_returns_the_parts(self):
        for seed in range(3):
            for layout in ("aligned", "continuous"):
                package, material, names, parts = zd.make_synthetic_package(seed, layout)
                report, components = zd.decrypt_package(package, material)
                self.assertTrue(report["all_ok"], (seed, layout, report["checks"]))
                self.assertEqual(components, dict(zip(names, parts)), (seed, layout))
                self.assertEqual(report["layout"], layout)
                self.assertEqual(report["checks"]["offsets_multiple_of_16"], layout == "aligned")
                self.assertEqual(report["package_bytes"], len(package))
                self.assertEqual([row["name"] for row in report["components"]], names)
                for row, part in zip(report["components"], parts):
                    self.assertEqual(row["payload_bytes"], len(part))
                    self.assertEqual(row["crc16_ok"], True)

    def test_the_counter_starts_at_file_offset_0x260_and_the_first_32_bytes_are_clear(self):
        package, material, _, _ = zd.make_synthetic_package(11, "continuous")
        inner = zd.decrypt_body(package, material)
        self.assertEqual(inner[:32], b" " * 32)
        key, counter = material[:zd.KEY_BYTES], material[zd.KEY_BYTES:]
        plus_two = ((int.from_bytes(counter, "big") + 2) & ((1 << 128) - 1)).to_bytes(16, "big")
        decryptor = Cipher(algorithms.AES(key), modes.CTR(plus_two)).decryptor()
        self.assertEqual(decryptor.update(package[0x280:0x280 + 512]), inner[32:32 + 512])
        self.assertEqual(len(inner), len(package) - 0x260)

    def test_a_wrong_key_does_not_decode(self):
        package, _, _, _ = zd.make_synthetic_package(12, "aligned")
        with self.assertRaises(zd.DecryptError):
            zd.decrypt_package(package, bytes(zd.MATERIAL_BYTES))

    def test_the_key_file_size_is_checked(self):
        package, material, _, _ = zd.make_synthetic_package(13, "aligned")
        for size in (0, 32, 47, 49):
            bad = material[:size] if size < zd.MATERIAL_BYTES else material + bytes(size - zd.MATERIAL_BYTES)
            with self.assertRaises(zd.DecryptError):
                zd.decrypt_body(package, bad)

    def test_a_short_package_is_refused(self):
        with self.assertRaises(zd.DecryptError):
            zd.decrypt_body(bytes(100), bytes(zd.MATERIAL_BYTES))

    def test_a_changed_byte_inside_a_component_fails_the_crc(self):
        package, material, _, _ = zd.make_synthetic_package(14, "aligned")
        good, _ = zd.decrypt_package(package, material)
        position = good["components"][0]["file_offset"] + 10
        broken = bytearray(package)
        broken[position] ^= 0x80
        report, _ = zd.decrypt_package(bytes(broken), material)
        self.assertFalse(report["all_ok"])
        self.assertFalse(report["checks"]["component_crcs_ok"])
        self.assertFalse(report["checks"]["whole_body_crc_ok"])

    def test_a_changed_byte_in_the_trailer_fails_the_body_crc_only(self):
        package, material, _, _ = zd.make_synthetic_package(15, "continuous")
        broken = bytearray(package)
        broken[len(broken) - 16] ^= 0x01           # the first byte of the stored whole-body CRC
        report, _ = zd.decrypt_package(bytes(broken), material)
        self.assertTrue(report["checks"]["component_crcs_ok"])
        self.assertFalse(report["checks"]["whole_body_crc_ok"])
        self.assertFalse(report["all_ok"])

    def test_crc16_is_the_xmodem_crc_big_endian(self):
        self.assertEqual(zd.crc16(b"123456789"), (0x31C3).to_bytes(2, "big"))   # CRC-16/XMODEM check value


class OutputTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="zr-decrypt-test-")
        self.tmp = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_write_output_writes_the_container_the_parts_and_a_report(self):
        package, material, names, parts = zd.make_synthetic_package(21, "aligned")
        report, components = zd.decrypt_package(package, material)
        out = self.tmp / "parts"
        written = zd.write_output(out, zd.decrypt_body(package, material), report, components)
        self.assertEqual(sorted(written), sorted(names + ["inner-plain.bin", "report.json"]))
        for name, part in zip(names, parts):
            self.assertEqual((out / name).read_bytes(), part)
        self.assertEqual((out / "report.json").stat().st_mode & 0o777, 0o600)
        self.assertEqual(json.loads((out / "report.json").read_text())["component_count"], len(names))

    def test_write_output_refuses_an_existing_folder(self):
        out = self.tmp / "parts"
        out.mkdir()
        with self.assertRaises(FileExistsError):
            zd.write_output(out, b"", {"components": []}, {})


class GitIgnoreTests(unittest.TestCase):
    def test_payloads_is_ignored_and_docs_is_not(self):
        if shutil.which("git") is None:
            self.skipTest("git is not installed")
        self.assertTrue(zd.git_ignores(REPO / "payloads" / "x"))
        self.assertTrue(zd.git_ignores(REPO / "private" / "x"))
        self.assertFalse(zd.git_ignores(REPO / "docs" / "x"))

    def test_a_folder_outside_a_repository_is_allowed(self):
        with tempfile.TemporaryDirectory(prefix="zr-decrypt-outside-") as tmp:
            self.assertTrue(zd.git_ignores(Path(tmp) / "x"))


class CliTests(unittest.TestCase):
    def run_cli(self, *args: str) -> subprocess.CompletedProcess:
        env = dict(os.environ)
        env["COVERAGE_FILE"] = ""   # keep a coverage hook in the parent environment out of the child
        return subprocess.run([sys.executable, "-I", str(REPO / "tools" / "zr_decrypt.py"), *args],
                              capture_output=True, text=True, cwd=str(REPO), env=env)

    def test_selftest_passes(self):
        proc = self.run_cli("selftest")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(proc.stdout), {"selftest": "PASS", "cases": 6})

    def test_decrypt_writes_the_files_and_prints_no_key_bytes(self):
        package, material, names, _ = zd.make_synthetic_package(31, "aligned")
        with tempfile.TemporaryDirectory(prefix="zr-decrypt-cli-") as tmp:
            tmp = Path(tmp)
            (tmp / "package.bin").write_bytes(package)
            (tmp / "key.bin").write_bytes(material)
            out = tmp / "parts"
            proc = self.run_cli("decrypt", str(tmp / "package.bin"), "--key", str(tmp / "key.bin"),
                                "--out", str(out), "--approve-decrypt")
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn("ALL CHECKS PASS", proc.stdout)
            self.assertTrue((out / "report.json").is_file())
            self.assertEqual(sorted(p.name for p in out.iterdir() if p.name.startswith("cmp")), sorted(names))
            printed = proc.stdout + proc.stderr + (out / "report.json").read_text()
            for secret in (material.hex(), material[:32].hex(), material[32:].hex()):
                self.assertNotIn(secret, printed)

    def test_decrypt_needs_the_approval_flag(self):
        with tempfile.TemporaryDirectory(prefix="zr-decrypt-cli-") as tmp:
            tmp = Path(tmp)
            package, material, _, _ = zd.make_synthetic_package(32, "aligned")
            (tmp / "package.bin").write_bytes(package)
            (tmp / "key.bin").write_bytes(material)
            proc = self.run_cli("decrypt", str(tmp / "package.bin"), "--key", str(tmp / "key.bin"),
                                "--out", str(tmp / "parts"))
            self.assertNotEqual(proc.returncode, 0)
            self.assertFalse((tmp / "parts").exists())

    def test_decrypt_refuses_an_existing_folder_and_a_tracked_folder(self):
        with tempfile.TemporaryDirectory(prefix="zr-decrypt-cli-") as tmp:
            tmp = Path(tmp)
            package, material, _, _ = zd.make_synthetic_package(33, "aligned")
            (tmp / "package.bin").write_bytes(package)
            (tmp / "key.bin").write_bytes(material)
            (tmp / "parts").mkdir()
            proc = self.run_cli("decrypt", str(tmp / "package.bin"), "--key", str(tmp / "key.bin"),
                                "--out", str(tmp / "parts"), "--approve-decrypt")
            self.assertEqual(proc.returncode, 2)
            self.assertIn("error", json.loads(proc.stderr.strip().splitlines()[-1]))
            if shutil.which("git") is not None:
                tracked = REPO / "docs" / "decrypt-test-folder"
                proc = self.run_cli("decrypt", str(tmp / "package.bin"), "--key", str(tmp / "key.bin"),
                                    "--out", str(tracked), "--approve-decrypt")
                self.assertEqual(proc.returncode, 2, proc.stderr)
                self.assertFalse(tracked.exists())

    def test_decrypt_writes_nothing_when_a_check_fails(self):
        with tempfile.TemporaryDirectory(prefix="zr-decrypt-cli-") as tmp:
            tmp = Path(tmp)
            package, material, _, _ = zd.make_synthetic_package(34, "aligned")
            good, _ = zd.decrypt_package(package, material)
            broken = bytearray(package)
            broken[good["components"][0]["file_offset"] + 5] ^= 0x01
            (tmp / "package.bin").write_bytes(bytes(broken))
            (tmp / "key.bin").write_bytes(material)
            out = tmp / "parts"
            proc = self.run_cli("decrypt", str(tmp / "package.bin"), "--key", str(tmp / "key.bin"),
                                "--out", str(out), "--approve-decrypt", "--json")
            self.assertEqual(proc.returncode, 1)
            self.assertFalse(out.exists())
            self.assertIn('"component_crcs_ok": false', proc.stdout)


if __name__ == "__main__":
    unittest.main()
