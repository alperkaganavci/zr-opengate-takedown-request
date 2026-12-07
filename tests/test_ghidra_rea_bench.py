"""Unit and saved-receipt verification tests for 88 MB Ghidra + warm REA RSS benchmark."""
from __future__ import annotations

import json
from pathlib import Path
import struct
import subprocess
import unittest
from unittest import mock

from tools.bench_ghidra_rss import (
    MIN_VALID_RSS_BYTES,
    PEAK_RSS_CEILING_BYTES,
    REQUIRED_MAXMEM,
    WARM_QUERY_MAX_SEC,
    parse_ps_table,
    run_host_memory_precheck,
    sum_descendant_rss_kb,
)
from tools.gen_synthetic_arm64 import (
    CAVE_OFFSET,
    CAVE_SIZE,
    LDP_FP_LR_POST16,
    MOV_W0_ZERO,
    MOV_X29_SP,
    ODD_TAIL_BYTE,
    PADDING_OFFSET,
    RET_INSN,
    RODATA_OFFSET,
    STP_FP_LR_PRE16,
    SYNTH_BASE_ADDR,
    SYNTH_IMAGE_SIZE,
    encode_add_imm12,
    encode_adrp,
    encode_bl,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
SYNTH_BIN_PATH = REPO_ROOT / "build" / "synth" / "synth_88m.bin"
BENCH_RECEIPT_PATH = REPO_ROOT / "build" / "ghidra" / "bench_receipt.json"
FAKE_LIMACTL = Path("/opt/homebrew/bin/limactl")
BENCH_MP_OK = "System-wide memory free percentage: 71%"
BENCH_SWAP_OK = (
    "vm.swapusage: total = 14336.00M  used = 12441.12M  free = 1894.88M  (encrypted)"
)
BENCH_PS_COMM_CLEAN = (
    "  RSS  %CPU COMM\n"
    "1502080   1.6 /Applications/Claude.app/Contents/MacOS/Claude Helper\n"
)


def bench_precheck_run_factory(*, ps_args_stdout: str, lima_stdout: str):
    """Stub subprocess.run for run_host_memory_precheck dispatching on program."""

    def fake_run(cmd, **kwargs):
        argv = [str(part) for part in cmd]
        prog = argv[0]
        if prog == "memory_pressure":
            return subprocess.CompletedProcess(argv, 0, stdout=BENCH_MP_OK, stderr="")
        if prog == "sysctl" and "vm.swapusage" in argv:
            return subprocess.CompletedProcess(argv, 0, stdout=BENCH_SWAP_OK, stderr="")
        if prog == "ps":
            if "pid=,rss=,args=" in argv:
                return subprocess.CompletedProcess(argv, 0, stdout=ps_args_stdout, stderr="")
            return subprocess.CompletedProcess(argv, 0, stdout=BENCH_PS_COMM_CLEAN, stderr="")
        if "limactl" in prog:
            return subprocess.CompletedProcess(argv, 0, stdout=lima_stdout, stderr="")
        raise AssertionError(f"unexpected command in unit test: {argv}")

    return fake_run


class GhidraReaBenchmarkTests(unittest.TestCase):
    def test_sum_descendant_rss_kb_and_parse_ps_table(self) -> None:
        sample_ps = """
          1     0    32768 /sbin/launchd
        100     1    16384 /bin/zsh
        500   100     4096 /Users/user/ghidra/support/analyzeHeadless
        501   500  2097152 /opt/homebrew/opt/openjdk@25/bin/java
        502   501   131072 /Users/user/ghidra/Ghidra/Features/Decompiler/os/mac_arm_64/decompile
        503   501   131072 /Users/user/ghidra/Ghidra/Features/Decompiler/os/mac_arm_64/decompile
        504   501    65536 /Users/user/ghidra/Ghidra/Features/Decompiler/os/mac_arm_64/sleigh
        900     1   999999 /System/Library/CoreServices/WindowServer
        bad   row   ignored
        """
        rows = parse_ps_table(sample_ps)
        self.assertEqual(len(rows), 8)

        total_kb, commands = sum_descendant_rss_kb(sample_ps, 500)
        expected_kb = 4096 + 2097152 + 131072 + 131072 + 65536
        self.assertEqual(total_kb, expected_kb)
        self.assertEqual(len(commands), 5)
        self.assertTrue(any("analyzeHeadless" in cmd for cmd in commands))
        self.assertTrue(any(cmd.endswith("/java") for cmd in commands))
        self.assertEqual(sum(1 for cmd in commands if cmd.endswith("/decompile")), 2)
        self.assertEqual(sum(1 for cmd in commands if cmd.endswith("/sleigh")), 1)

        missing_kb, missing_cmds = sum_descendant_rss_kb(sample_ps, 424242)
        self.assertEqual(missing_kb, 0)
        self.assertEqual(missing_cmds, [])

    def test_synthetic_arm64_image_determinism_and_region_layout(self) -> None:
        self.assertTrue(
            SYNTH_BIN_PATH.is_file(),
            f"missing synthetic ARM64 benchmark image: {SYNTH_BIN_PATH}",
        )
        size = SYNTH_BIN_PATH.stat().st_size
        self.assertEqual(size, SYNTH_IMAGE_SIZE)
        self.assertEqual(size, 88_157_349)
        self.assertEqual(size % 4, 1)

        with SYNTH_BIN_PATH.open("rb") as handle:
            entry_words = struct.unpack("<7I", handle.read(28))
            self.assertEqual(entry_words[0], STP_FP_LR_PRE16)
            self.assertEqual(entry_words[1], MOV_X29_SP)
            self.assertEqual(entry_words[2], encode_bl(SYNTH_BASE_ADDR + 0x08, 0x40160100))
            self.assertEqual(entry_words[3], encode_bl(SYNTH_BASE_ADDR + 0x0C, 0x40160300))
            self.assertEqual(entry_words[4], MOV_W0_ZERO)
            self.assertEqual(entry_words[5], LDP_FP_LR_POST16)
            self.assertEqual(entry_words[6], RET_INSN)

            handle.seek(CAVE_OFFSET)
            cave_bytes = handle.read(CAVE_SIZE)
            self.assertEqual(len(cave_bytes), 384 * 1024)
            self.assertEqual(cave_bytes, b"\x00" * CAVE_SIZE)

            handle.seek(RODATA_OFFSET)
            rodata_record0 = handle.read(64)
            self.assertTrue(rodata_record0.startswith(b"eSYNTH_DIAG_000000\x00"))
            row0 = struct.unpack("<HH3IQ", rodata_record0[24:48])
            self.assertEqual(row0, (6048, 4032, 24000, 1001, 0, 300_000_000))

            handle.seek(PADDING_OFFSET)
            pad_head = handle.read(4096)
            self.assertEqual(pad_head, b"\xff" * 4096)

            handle.seek(SYNTH_IMAGE_SIZE - 17)
            tail = handle.read(17)
            self.assertEqual(tail[:16], b"\xff" * 16)
            self.assertEqual(tail[16], ODD_TAIL_BYTE)

        # Deterministic A64 instruction encoder checks
        self.assertEqual(encode_adrp(8, 0x40160000, 0x409C0100), 0x90004308)
        self.assertEqual(encode_add_imm12(8, 8, 0x100, sf=1), 0x91040108)
        self.assertEqual(encode_add_imm12(0, 9, 0x001, sf=0), 0x11000520)
        self.assertEqual(encode_bl(0x40160008, 0x40160100), 0x9400003E)
        with self.assertRaises(ValueError):
            encode_bl(0x40160000, 0x40160002)
        with self.assertRaises(ValueError):
            encode_add_imm12(0, 0, 0x1000)

    def test_benchmark_receipt_meets_lab01_budget(self) -> None:
        self.assertTrue(
            BENCH_RECEIPT_PATH.is_file(),
            f"missing Ghidra RSS benchmark receipt: {BENCH_RECEIPT_PATH}",
        )
        receipt = json.loads(BENCH_RECEIPT_PATH.read_text(encoding="utf-8"))

        self.assertEqual(receipt.get("maxmem"), REQUIRED_MAXMEM)
        self.assertEqual(receipt.get("image_bytes"), SYNTH_IMAGE_SIZE)

        checks = receipt.get("checks") or {}
        expected_check_keys = {
            "host_ram_precheck_ran",
            "maxmem_is_8g",
            "headless_import_ok",
            "peak_rss_under_11gib",
            "warm_rea_pseudocode_ok",
            "antigravity_doctor_healthy",
        }
        self.assertEqual(set(checks.keys()), expected_check_keys)
        self.assertTrue(
            all(val is True for val in checks.values()),
            f"one or more LAB-01 checks failed: {checks}",
        )

        peak_bytes = int(receipt["peak_tree_rss_bytes"])
        self.assertGreater(peak_bytes, MIN_VALID_RSS_BYTES)
        self.assertLess(peak_bytes, PEAK_RSS_CEILING_BYTES)

        warm = receipt.get("warm_rea_query") or {}
        self.assertIs(warm.get("checkpoint_dir_unset"), True)
        self.assertGreater(len(str(warm.get("pseudocode") or "").strip()), 0)
        self.assertLess(float(warm.get("elapsed_sec", 999.0)), WARM_QUERY_MAX_SEC)

        doctor = receipt.get("antigravity_doctor") or {}
        self.assertIs(doctor.get("healthy"), True)
        self.assertIs(doctor.get("hot_cold_catalog"), True)
        self.assertIs(doctor.get("checkpoint_dir_absent"), True)

    def test_host_memory_precheck_blocks_running_lima_vz_vm(self) -> None:
        benign_args = (
            "  501 1502080 /Applications/Claude.app/Contents/MacOS/Claude Helper\n"
            f"  700 88 {FAKE_LIMACTL} list --json\n"
        )
        vz_resident_args = benign_args + (
            "  710 9000000 com.apple.Virtualization.VirtualMachine\n"
        )

        def patched(fake):
            return (
                mock.patch("subprocess.run", side_effect=fake),
                mock.patch(
                    "tools.bench_ghidra_rss._resolve_limactl_bin",
                    return_value=FAKE_LIMACTL,
                ),
            )

        # Case 1: limactl list --json reports zr-noble Running -> RuntimeError.
        fake = bench_precheck_run_factory(
            ps_args_stdout=benign_args,
            lima_stdout='{"name": "zr-noble", "status": "Running"}\n',
        )
        patch_a, patch_b = patched(fake)
        with patch_a, patch_b:
            with self.assertRaises(RuntimeError) as ctx:
                run_host_memory_precheck()
        self.assertIn("lima:zr-noble:Running", str(ctx.exception))

        # Case 2: com.apple.Virtualization.VirtualMachine resident in ps -> RuntimeError.
        fake = bench_precheck_run_factory(
            ps_args_stdout=vz_resident_args,
            lima_stdout='{"name": "zr-noble", "status": "Stopped"}\n',
        )
        patch_a, patch_b = patched(fake)
        with patch_a, patch_b:
            with self.assertRaises(RuntimeError) as ctx:
                run_host_memory_precheck()
        self.assertIn("Virtualization.VirtualMachine", str(ctx.exception))

        # Case 3: zr-noble Stopped, no heavy jobs, benign limactl list in ps -> passes.
        fake = bench_precheck_run_factory(
            ps_args_stdout=benign_args,
            lima_stdout='{"name": "zr-noble", "status": "Stopped"}\n',
        )
        patch_a, patch_b = patched(fake)
        with patch_a, patch_b:
            result = run_host_memory_precheck()
        self.assertIs(result["ok"], True)
        self.assertEqual(result["concurrent_heavy_jobs"], [])
        self.assertEqual(result.get("lima_running_vms"), [])


if __name__ == "__main__":
    unittest.main()
