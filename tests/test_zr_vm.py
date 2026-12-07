"""Firmware-free unit tests for the zr-noble Lima vz VM host manager (EMU-01).

Covers the 24 GB Mac RAM/swap boundary and unit precision, the Ghidra heavy-job
forward mutex, `limactl list --json` NDJSON parsing, `--tty=false` lifecycle
builders, `WSL_DISTRO_NAME` stripping, the `build/zr-qemu/` receipt copy
allowlist, the static `lima/zr-noble.yaml` zero-mount schema, and the saved
`vm_lifecycle_receipt.json` EMU-01 lifecycle contract.
"""
from __future__ import annotations

import json
from pathlib import Path
import re
import subprocess
import tempfile
import unittest
from unittest import mock

from tools.zr_vm import (
    ALLOWED_RECEIPT_SUFFIXES,
    DEFAULT_LIMA_YAML,
    DEFAULT_MIN_FREE_PERCENT,
    DEFAULT_MIN_SWAP_FREE_MIB,
    DEFAULT_VM_NAME,
    GHIDRA_HEAVY_TOKENS,
    RECEIPT_DIR,
    build_copy_cmd,
    build_create_cmd,
    build_limactl_shell_cmd,
    build_start_cmd,
    build_stop_cmd,
    build_validate_cmd,
    copy_receipt_from_vm,
    get_vm_status,
    parse_limactl_list_json,
    parse_memory_free_percent,
    parse_swap_free_mib,
    parse_swap_used_mib,
    run_vm_host_precheck,
    snapshot_vm_rss_bytes,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
LIMA_YAML_PATH = REPO_ROOT / "lima" / "zr-noble.yaml"
VM_RECEIPT_PATH = REPO_ROOT / "build" / "zr-qemu" / "vm_lifecycle_receipt.json"
FAKE_LIMACTL = Path("/opt/homebrew/bin/limactl")

MP_20 = "System-wide memory free percentage: 20%"
MP_19 = "System-wide memory free percentage: 19%"
MP_LOW = "System-wide memory free percentage: 5%"
SWAP_EXACT = "vm.swapusage: total = 8192.00M  used = 7168.00M  free = 1024.00M  (encrypted)"
SWAP_LOW = "vm.swapusage: total = 8192.00M  used = 7168.10M  free = 1023.90M  (encrypted)"
SWAP_ZERO = "vm.swapusage: total = 14336.00M  used = 14336.00M  free = 0.00M  (encrypted)"
PS_COMM_CLEAN = (
    "  RSS  %CPU COMM\n"
    "1502080   1.6 /Applications/Claude.app/Contents/MacOS/Claude Helper\n"
    "937664  12.7 /Applications/Brave Browser.app/Contents/MacOS/Brave Browser Helper\n"
)
PS_ARGS_CLEAN = (
    "  501 1502080 /Applications/Claude.app/Contents/MacOS/Claude Helper\n"
    f"  700 88 {FAKE_LIMACTL} list --json\n"
)


def fake_run_factory(
    *,
    mp_stdout: str,
    swap_stdout: str,
    ps_comm_stdout: str = PS_COMM_CLEAN,
    ps_args_stdout: str = PS_ARGS_CLEAN,
    lima_stdout: str | None = None,
):
    """Build a subprocess.run stub that dispatches on the host probe program."""

    def fake_run(cmd, **kwargs):
        argv = [str(part) for part in cmd]
        prog = argv[0]
        if prog == "memory_pressure":
            return subprocess.CompletedProcess(argv, 0, stdout=mp_stdout, stderr="")
        if prog == "sysctl" and "vm.swapusage" in argv:
            return subprocess.CompletedProcess(argv, 0, stdout=swap_stdout, stderr="")
        if prog == "ps":
            if "pid=,rss=,args=" in argv:
                return subprocess.CompletedProcess(argv, 0, stdout=ps_args_stdout, stderr="")
            return subprocess.CompletedProcess(argv, 0, stdout=ps_comm_stdout, stderr="")
        if "limactl" in prog and lima_stdout is not None:
            return subprocess.CompletedProcess(argv, 0, stdout=lima_stdout, stderr="")
        raise AssertionError(f"unexpected command in unit test: {argv}")

    return fake_run


class ZrVmConstantsTests(unittest.TestCase):
    def test_module_constants_match_emu01_contract(self) -> None:
        self.assertEqual(DEFAULT_VM_NAME, "zr-noble")
        self.assertEqual(DEFAULT_LIMA_YAML, REPO_ROOT / "lima" / "zr-noble.yaml")
        self.assertEqual(RECEIPT_DIR, REPO_ROOT / "build" / "zr-qemu")
        self.assertEqual(ALLOWED_RECEIPT_SUFFIXES, (".json", ".txt"))
        self.assertEqual(DEFAULT_MIN_FREE_PERCENT, 20)
        self.assertEqual(DEFAULT_MIN_SWAP_FREE_MIB, 1024.0)
        self.assertEqual(
            GHIDRA_HEAVY_TOKENS,
            ("analyzeHeadless", "ghidraRun", "Ghidra-Headless", "mac_arm_64/decompile"),
        )


class ZrVmYamlSchemaTests(unittest.TestCase):
    def test_yaml_declares_isolated_vz_aarch64_ubuntu2404_vm(self) -> None:
        self.assertTrue(
            LIMA_YAML_PATH.is_file(),
            f"missing Lima VM config: {LIMA_YAML_PATH}",
        )
        text = LIMA_YAML_PATH.read_text(encoding="utf-8")
        self.assertIn('vmType: "vz"', text)
        self.assertIn('arch: "aarch64"', text)
        self.assertIn("cpus: 6", text)
        self.assertIn('memory: "10GiB"', text)
        self.assertIn('disk: "64GiB"', text)
        self.assertIn("mounts: []", text)
        self.assertIn("template:ubuntu-24.04", text)

        containerd_idx = text.index("containerd:")
        block = text[containerd_idx:]
        indented_system = re.search(r"(?m)^\s+system:\s+false\s*$", block)
        indented_user = re.search(r"(?m)^\s+user:\s+false\s*$", block)
        self.assertIsNotNone(indented_system, "containerd.system must be false")
        self.assertIsNotNone(indented_user, "containerd.user must be false")

        # Zero host VirtioFS/sshfs mounts: no mount location entries anywhere.
        self.assertNotIn("location:", text)
        self.assertNotIn("writable:", text)
        self.assertNotRegex(text, r"(?m)^\s*-\s*path:")


class ZrVmParserTests(unittest.TestCase):
    def test_parse_memory_free_percent(self) -> None:
        self.assertEqual(parse_memory_free_percent("System-wide memory free percentage: 71%"), 71)
        self.assertEqual(parse_memory_free_percent(f"noise\n{MP_20}\n"), 20)
        self.assertEqual(parse_memory_free_percent(MP_19), 19)
        with self.assertRaises(ValueError):
            parse_memory_free_percent("no percentage line here")

    def test_parse_swap_free_mib_unit_conversions_are_exact(self) -> None:
        self.assertEqual(
            parse_swap_free_mib("vm.swapusage: total = 4096.00M  used = 3072.00M  free = 1024.00M  (encrypted)"),
            1024.0,
        )
        self.assertEqual(parse_swap_free_mib("free = 1.00G"), 1024.0)
        self.assertEqual(parse_swap_free_mib("free = 1024.00M"), 1024.0)
        self.assertEqual(parse_swap_free_mib("free = 1048576K"), 1024.0)
        self.assertEqual(parse_swap_free_mib("free = 1894.88M"), 1894.88)
        self.assertEqual(parse_swap_free_mib("2.50G"), 2560.0)
        self.assertEqual(parse_swap_free_mib(SWAP_EXACT), 1024.0)
        self.assertEqual(parse_swap_free_mib(SWAP_LOW), 1023.9)
        with self.assertRaises(ValueError):
            parse_swap_free_mib("vm.swapusage: total = 4096.00M  used = 4096.00M  (encrypted)")

    def test_parse_swap_used_mib_unit_conversions_are_exact(self) -> None:
        self.assertEqual(
            parse_swap_used_mib("vm.swapusage: total = 3072.00M  used = 2533.00M  free = 539.00M"),
            2533.0,
        )
        self.assertEqual(parse_swap_used_mib("used = 8.00G"), 8192.0)
        self.assertEqual(parse_swap_used_mib("used = 1048576K"), 1024.0)
        with self.assertRaises(ValueError):
            parse_swap_used_mib("vm.swapusage: total = 4096.00M  free = 1024.00M")


class ZrVmPrecheckTests(unittest.TestCase):
    def run_precheck(self, *, mp_out, swap_out, ps_args_out=PS_ARGS_CLEAN, **kwargs):
        fake = fake_run_factory(mp_stdout=mp_out, swap_stdout=swap_out, ps_args_stdout=ps_args_out)
        with mock.patch("subprocess.run", side_effect=fake):
            return run_vm_host_precheck(**kwargs)

    def test_precheck_passes_at_exact_thresholds(self) -> None:
        result = self.run_precheck(mp_out=MP_20, swap_out=SWAP_EXACT)
        self.assertIs(result["ok"], True)
        self.assertEqual(result["memory_free_percent"], 20)
        self.assertEqual(result["swap_free_mib"], 1024.0)
        self.assertEqual(result["concurrent_heavy_jobs"], [])

    def test_precheck_blocks_one_percent_below_free_threshold(self) -> None:
        with self.assertRaises(RuntimeError) as ctx:
            self.run_precheck(mp_out=MP_19, swap_out=SWAP_EXACT)
        self.assertIn("20%", str(ctx.exception))

    def test_precheck_blocks_one_tenth_mib_below_swap_threshold(self) -> None:
        with self.assertRaises(RuntimeError) as ctx:
            self.run_precheck(mp_out=MP_20, swap_out=SWAP_LOW)
        self.assertIn("1024.0", str(ctx.exception))

    def test_precheck_blocks_ghidra_tokens_in_full_args_ps(self) -> None:
        for token in GHIDRA_HEAVY_TOKENS:
            with self.subTest(token=token):
                poisoned = PS_ARGS_CLEAN + f"  900 2097152 /Users/x/ghidra/{token} --project p\n"
                with self.assertRaises(RuntimeError) as ctx:
                    self.run_precheck(mp_out=MP_20, swap_out=SWAP_EXACT, ps_args_out=poisoned)
                self.assertIn(token, str(ctx.exception))

    def test_precheck_allows_exec_when_vm_already_running_and_clean(self) -> None:
        result = self.run_precheck(mp_out=MP_LOW, swap_out=SWAP_ZERO, vm_already_running=True)
        self.assertIs(result["ok"], True)
        self.assertIs(result["vm_already_running"], True)

    def test_precheck_still_blocks_ghidra_when_vm_already_running(self) -> None:
        poisoned = PS_ARGS_CLEAN + "  901 2097152 /Users/x/ghidra/ghidraRun\n"
        with self.assertRaises(RuntimeError):
            self.run_precheck(mp_out=MP_LOW, swap_out=SWAP_ZERO, ps_args_out=poisoned, vm_already_running=True)

    def test_precheck_ignores_benign_limactl_list_queries(self) -> None:
        result = self.run_precheck(mp_out=MP_20, swap_out=SWAP_EXACT)
        self.assertIs(result["ok"], True)

    def test_precheck_max_swap_used_mib_allows_low_free_within_budget(self) -> None:
        low_free_budget = "vm.swapusage: total = 3072.00M  used = 2533.00M  free = 539.00M  (encrypted)"
        with self.assertRaises(RuntimeError):
            self.run_precheck(mp_out=MP_20, swap_out=low_free_budget)
        result = self.run_precheck(mp_out=MP_20, swap_out=low_free_budget, max_swap_used_mib=8192.0)
        self.assertIs(result["ok"], True)
        self.assertEqual(result["swap_used_mib"], 2533.0)
        self.assertEqual(result["thresholds"]["max_swap_used_mib"], 8192.0)

    def test_precheck_max_swap_used_mib_blocks_over_budget_and_nonpositive(self) -> None:
        over_budget = "vm.swapusage: total = 9216.00M  used = 8192.10M  free = 1023.90M  (encrypted)"
        with self.assertRaises(RuntimeError) as ctx:
            self.run_precheck(mp_out=MP_20, swap_out=over_budget, max_swap_used_mib=8192.0)
        self.assertIn("8192.0 MiB", str(ctx.exception))
        with self.assertRaises(ValueError):
            self.run_precheck(mp_out=MP_20, swap_out=SWAP_EXACT, max_swap_used_mib=0.0)


class ZrVmLimactlParsingTests(unittest.TestCase):
    def test_parse_limactl_list_json_ndjson_lines(self) -> None:
        raw = '{"name":"zr-noble","status":"Running"}\n{"name":"other","status":"Stopped"}\n'
        rows = parse_limactl_list_json(raw)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["name"], "zr-noble")
        self.assertEqual(rows[0]["status"], "Running")

    def test_parse_limactl_list_json_single_object(self) -> None:
        rows = parse_limactl_list_json('{"name":"zr-noble","status":"Stopped"}')
        self.assertEqual(rows, [{"name": "zr-noble", "status": "Stopped"}])

    def test_parse_limactl_list_json_array(self) -> None:
        raw = '[{"name":"a","status":"Stopped"},{"name":"b","status":"Running"},42,null]'
        rows = parse_limactl_list_json(raw)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[1]["name"], "b")

    def test_parse_limactl_list_json_empty_and_invalid(self) -> None:
        self.assertEqual(parse_limactl_list_json(""), [])
        self.assertEqual(parse_limactl_list_json("   \n"), [])
        with self.assertRaises(ValueError):
            parse_limactl_list_json("not json at all")

    def test_parse_limactl_list_json_skips_non_dict_lines(self) -> None:
        raw = '42\n{"name":"zr-noble","status":"Stopped"}\n"stray"\n'
        rows = parse_limactl_list_json(raw)
        self.assertEqual(rows, [{"name": "zr-noble", "status": "Stopped"}])


class ZrVmCommandBuilderTests(unittest.TestCase):
    def test_shell_cmd_strips_wsl_distro_name_with_workdir(self) -> None:
        argv = build_limactl_shell_cmd(FAKE_LIMACTL, "zr-noble", ["python3", "-c", "print(1)"], workdir="/home/u")
        self.assertEqual(
            argv,
            [
                str(FAKE_LIMACTL),
                "shell",
                "--workdir",
                "/home/u",
                "zr-noble",
                "--",
                "env",
                "-u",
                "WSL_DISTRO_NAME",
                "python3",
                "-c",
                "print(1)",
            ],
        )

    def test_shell_cmd_without_workdir_omits_workdir_pair(self) -> None:
        argv = build_limactl_shell_cmd(FAKE_LIMACTL, "zr-noble", ["uname", "-m"])
        self.assertEqual(
            argv,
            [
                str(FAKE_LIMACTL),
                "shell",
                "zr-noble",
                "--",
                "env",
                "-u",
                "WSL_DISTRO_NAME",
                "uname",
                "-m",
            ],
        )

    def test_lifecycle_builders_pass_tty_false(self) -> None:
        create_argv = build_create_cmd(FAKE_LIMACTL, "zr-noble", LIMA_YAML_PATH)
        start_argv = build_start_cmd(FAKE_LIMACTL, "zr-noble")
        stop_argv = build_stop_cmd(FAKE_LIMACTL, "zr-noble")
        validate_argv = build_validate_cmd(FAKE_LIMACTL, LIMA_YAML_PATH)
        self.assertEqual(
            create_argv,
            [
                str(FAKE_LIMACTL),
                "create",
                "--tty=false",
                "--mount-none",
                "--name",
                "zr-noble",
                str(LIMA_YAML_PATH),
            ],
        )
        self.assertEqual(start_argv, [str(FAKE_LIMACTL), "start", "--tty=false", "zr-noble"])
        self.assertEqual(stop_argv, [str(FAKE_LIMACTL), "stop", "--tty=false", "zr-noble"])
        self.assertEqual(validate_argv, [str(FAKE_LIMACTL), "validate", str(LIMA_YAML_PATH)])
        for argv in (create_argv, start_argv, stop_argv):
            self.assertIn("--tty=false", argv)

    def test_copy_cmd_sources_from_vm_and_targets_host_dest(self) -> None:
        dest = RECEIPT_DIR / "vm_lifecycle_receipt.json"
        argv = build_copy_cmd(FAKE_LIMACTL, "zr-noble", "/home/u.lima/rcpt.json", dest)
        self.assertEqual(argv, [str(FAKE_LIMACTL), "copy", "zr-noble:/home/u.lima/rcpt.json", str(dest)])


class ZrVmStatusTests(unittest.TestCase):
    def test_get_vm_status_running_and_missing(self) -> None:
        ndjson = '{"name":"zr-noble","status":"Running"}\n{"name":"other","status":"Stopped"}\n'
        fake = fake_run_factory(mp_stdout=MP_20, swap_stdout=SWAP_EXACT, lima_stdout=ndjson)
        with mock.patch("tools.zr_vm.resolve_limactl", return_value=FAKE_LIMACTL), \
                mock.patch("subprocess.run", side_effect=fake):
            self.assertEqual(get_vm_status("zr-noble"), "Running")
        ndjson_stopped = '{"name":"zr-noble","status":"Stopped"}\n'
        fake = fake_run_factory(mp_stdout=MP_20, swap_stdout=SWAP_EXACT, lima_stdout=ndjson_stopped)
        with mock.patch("tools.zr_vm.resolve_limactl", return_value=FAKE_LIMACTL), \
                mock.patch("subprocess.run", side_effect=fake):
            self.assertEqual(get_vm_status("zr-noble"), "Stopped")
        fake = fake_run_factory(mp_stdout=MP_20, swap_stdout=SWAP_EXACT, lima_stdout='{"name":"other","status":"Running"}\n')
        with mock.patch("tools.zr_vm.resolve_limactl", return_value=FAKE_LIMACTL), \
                mock.patch("subprocess.run", side_effect=fake):
            self.assertEqual(get_vm_status("zr-noble"), "Missing")

    def test_get_vm_status_raises_when_limactl_unresolved(self) -> None:
        with mock.patch(
            "tools.zr_vm.resolve_limactl",
            side_effect=RuntimeError("limactl not found; install with: brew install lima"),
        ):
            with self.assertRaises(RuntimeError):
                get_vm_status("zr-noble")


class ZrVmReceiptCopyTests(unittest.TestCase):
    def setUp(self) -> None:
        self.dest = RECEIPT_DIR / "_unit_tmp_receipt_copy.json"

    def tearDown(self) -> None:
        if self.dest.exists():
            self.dest.unlink()

    def test_copy_receipt_allows_json_txt_inside_receipt_dir(self) -> None:
        for suffix in (".json", ".txt"):
            with self.subTest(suffix=suffix):
                dest = RECEIPT_DIR / f"_unit_tmp_receipt_copy{suffix}"
                fake = mock.Mock(return_value=subprocess.CompletedProcess([], 0, stdout="", stderr=""))
                with mock.patch("tools.zr_vm.resolve_limactl", return_value=FAKE_LIMACTL), \
                        mock.patch("subprocess.run", side_effect=fake):
                    info = copy_receipt_from_vm("zr-noble", "/home/u.lima/rcpt.json", dest)
                self.assertIs(info["returncode"], 0)
                called_argv = fake.call_args.args[0]
                self.assertEqual(called_argv, build_copy_cmd(FAKE_LIMACTL, "zr-noble", "/home/u.lima/rcpt.json", dest))
                if dest.exists():
                    dest.unlink()

    def test_copy_receipt_rejects_forbidden_suffixes(self) -> None:
        fake = mock.Mock()
        for suffix in (".bin", ".raw", ".sqlite", ".elf"):
            with self.subTest(suffix=suffix):
                dest = RECEIPT_DIR / f"leak{suffix}"
                with mock.patch("tools.zr_vm.resolve_limactl", return_value=FAKE_LIMACTL), \
                        mock.patch("subprocess.run", side_effect=fake):
                    with self.assertRaises(ValueError):
                        copy_receipt_from_vm("zr-noble", "/home/u.lima/card.raw", dest)
        self.assertFalse(fake.called)

    def test_copy_receipt_rejects_destinations_outside_receipt_dir(self) -> None:
        fake = mock.Mock()
        outside = [
            REPO_ROOT / "vm_lifecycle_receipt.json",
            REPO_ROOT / "build" / "other" / "rcpt.json",
            REPO_ROOT / "docs" / "rcpt.txt",
            REPO_ROOT / "build" / "zr-qemu2" / "rcpt.json",
        ]
        for dest in outside:
            with self.subTest(dest=str(dest)):
                with mock.patch("tools.zr_vm.resolve_limactl", return_value=FAKE_LIMACTL), \
                        mock.patch("subprocess.run", side_effect=fake):
                    with self.assertRaises(ValueError):
                        copy_receipt_from_vm("zr-noble", "/home/u.lima/rcpt.json", dest)
        self.assertFalse(fake.called)


class ZrVmLifecycleReceiptTests(unittest.TestCase):
    @unittest.skipUnless(
        VM_RECEIPT_PATH.is_file(),
        "PENDING - host precheck gate: rerun "
        "`.venv/bin/python -I tools/zr_vm.py qualify-lifecycle "
        "--receipt build/zr-qemu/vm_lifecycle_receipt.json --json` once "
        ">= 1024.0 MiB swap is free (sysctl vm.swapusage) and no Ghidra job "
        "is resident; see build/zr-qemu/vm_lifecycle_precheck_refusal.txt",
    )
    def test_vm_lifecycle_receipt_meets_emu01_contract(self) -> None:
        self.assertTrue(
            VM_RECEIPT_PATH.is_file(),
            f"missing Lima lifecycle receipt: {VM_RECEIPT_PATH}",
        )
        receipt = json.loads(VM_RECEIPT_PATH.read_text(encoding="utf-8"))
        checks = receipt.get("checks") or {}
        expected_check_keys = {
            "host_precheck_ok",
            "yaml_validated",
            "vm_started",
            "guest_arch_aarch64",
            "guest_ubuntu_2404",
            "guest_ext4_root",
            "zero_virtiofs_mounts",
            "wsl_distro_unset",
            "vm_stopped_cleanly",
            "zero_vm_rss_after_stop",
        }
        self.assertEqual(set(checks.keys()), expected_check_keys)
        self.assertTrue(
            all(val is True for val in checks.values()),
            f"one or more EMU-01 lifecycle checks failed: {checks}",
        )
        self.assertEqual(receipt.get("guest_arch"), "aarch64")
        self.assertEqual(receipt.get("guest_os_version"), "24.04")
        self.assertEqual(receipt.get("guest_root_fstype"), "ext4")
        self.assertEqual(receipt.get("guest_nproc"), 6)
        self.assertEqual(receipt.get("virtiofs_mounts"), [])
        self.assertIsNone(receipt.get("wsl_distro_name"))
        self.assertEqual(receipt.get("final_vm_status"), "Stopped")
        self.assertEqual(receipt.get("post_stop_vz_rss_bytes"), 0)


class ZrVmPostStopRssTests(unittest.TestCase):
    VZ_XPC = (
        "/System/Library/Frameworks/Virtualization.framework/XPCServices/"
        "com.apple.Virtualization.VirtualMachine.xpc/Contents/MacOS/"
        "com.apple.Virtualization.VirtualMachine"
    )

    def rss_run_factory(self, ps_out: str, lsof_out: str):
        def fake_run(cmd, **kwargs):
            argv = [str(part) for part in cmd]
            if argv[0] == "ps" and "rss=,pid=,args=" in argv:
                return subprocess.CompletedProcess(argv, 0, stdout=ps_out, stderr="")
            if argv[0] == "lsof":
                return subprocess.CompletedProcess(argv, 0, stdout=lsof_out, stderr="")
            raise AssertionError(f"unexpected command in unit test: {argv}")

        return fake_run

    def test_snapshot_rss_attributes_only_zr_noble_processes(self) -> None:
        ps_out = (
            f" 301792 20787 {self.VZ_XPC}\n"
            f" 129360 4242 {self.VZ_XPC}\n"
            "   5000  8000 /opt/homebrew/bin/limactl hostagent zr-noble\n"
            "    100   700 /opt/homebrew/bin/limactl list --json\n"
            "  12345 5151 /Applications/Docker.app/Contents/MacOS/com.docker.virtualization --memoryMiB 3880\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            instance_dir = Path(tmp)
            (instance_dir / "disk").write_bytes(b"")
            # pid 4242 holds the zr-noble instance disk open.
            with mock.patch("subprocess.run", side_effect=self.rss_run_factory(ps_out, "4242\n")):
                snapshot = snapshot_vm_rss_bytes("zr-noble", instance_dir=instance_dir)
        self.assertEqual(snapshot["vz_total_rss_bytes"], (301792 + 129360) * 1024)
        self.assertEqual(snapshot["attributed_vm_rss_bytes"], (5000 + 129360) * 1024)

    def test_snapshot_rss_zero_when_only_foreign_vz_resident(self) -> None:
        ps_out = (
            f" 301792 20787 {self.VZ_XPC}\n"
            "  12345 5151 /Applications/Docker.app/Contents/MacOS/com.docker.virtualization --memoryMiB 3880\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            instance_dir = Path(tmp)
            (instance_dir / "disk").write_bytes(b"")
            with mock.patch("subprocess.run", side_effect=self.rss_run_factory(ps_out, "")):
                snapshot = snapshot_vm_rss_bytes("zr-noble", instance_dir=instance_dir)
        self.assertEqual(snapshot["attributed_vm_rss_bytes"], 0)
        self.assertEqual(snapshot["vz_total_rss_bytes"], 301792 * 1024)

    def test_cli_max_swap_used_mib_honored_before_or_after_start(self) -> None:
        seen: list[float | None] = []

        def fake_start_vm(vm_name: str = "zr-noble", *, max_swap_used_mib: float | None = None):
            seen.append(max_swap_used_mib)
            return {"already_running": False, "returncode": 0, "status": "Running"}

        with mock.patch("tools.zr_vm.start_vm", side_effect=fake_start_vm):
            from tools import zr_vm

            assert zr_vm.main(["--max-swap-used-mib", "8192", "start", "--json"]) == 0
            assert zr_vm.main(["start", "--max-swap-used-mib", "8192", "--json"]) == 0
            assert zr_vm.main(["start"]) == 0
        self.assertEqual(seen, [8192.0, 8192.0, None])


if __name__ == "__main__":
    unittest.main()
