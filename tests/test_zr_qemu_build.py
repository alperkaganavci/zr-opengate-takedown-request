"""Unit and saved-receipt verification tests for the EMU-02 zr-qemu build qualification."""
from __future__ import annotations

import json
from pathlib import Path
import unittest

from tools.zr_qemu_qualify import (
    EXPECTED_CHECK_KEYS,
    QEMU_UPSTREAM_SHA256,
    QEMU_UPSTREAM_VERSION,
    REQUIRED_BUILD_JOBS,
    ZR_QEMU_COMMIT,
    ZR_QEMU_REPO_URL,
    validate_build_and_qualify_receipts,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
BUILD_MANIFEST_PATH = REPO_ROOT / "build" / "zr-qemu" / "build-manifest.json"
EMU02_RECEIPT_PATH = REPO_ROOT / "build" / "zr-qemu" / "emu02_qualification_receipt.json"

EXPECTED_SHA256 = "821b545b92f165e57dddccac5077d76d4d436a226595b8813ad59306bbfd0746"


def make_conforming_manifest() -> dict[str, object]:
    """Return a conforming upstream build-manifest payload."""
    return {
        "qemu_version": QEMU_UPSTREAM_VERSION,
        "upstream_archive_sha256": QEMU_UPSTREAM_SHA256,
        "compiled_sources": ["nikon-z9-lab.c", "nikon-zr-lab.c"],
    }


def make_conforming_receipt() -> dict[str, object]:
    """Return a conforming EMU-02 qualification receipt payload."""
    return {
        "schema": "emu02-qualification-receipt/1",
        "stage": "full",
        "zr_qemu_commit": ZR_QEMU_COMMIT,
        "qemu_upstream_version": QEMU_UPSTREAM_VERSION,
        "build_jobs": REQUIRED_BUILD_JOBS,
        "proprietary_firmware": False,
        "vm_name": "zr-noble",
        "vm_stopped_after_run": True,
        "final_vm_status": "Stopped",
        "checks": {key: True for key in EXPECTED_CHECK_KEYS},
        "dedup_card": {
            "mapped_pages": 64,
            "unique_blocks_after_64_identical_pages": 1,
            "cross_page_unaligned_readback_ok": True,
            "nvme_qmp_query_block_ok": True,
            "remount_readback_ok": True,
            "remount_fsck_exit": 0,
            "guest_scratch_cleaned": True,
        },
    }


def mutate(payload: dict[str, object], mutator) -> dict[str, object]:
    """Deep-copy a payload via JSON round-trip, then apply one mutation."""
    copy = json.loads(json.dumps(payload))
    mutator(copy)
    return copy


class ZrQemuReceiptValidatorTests(unittest.TestCase):
    """Contract tests for validate_build_and_qualify_receipts and pinned constants."""

    def test_constants_pin_public_upstream_sources(self) -> None:
        self.assertEqual(ZR_QEMU_REPO_URL, "https://github.com/WonderLantern/zr-qemu.git")
        self.assertEqual(ZR_QEMU_COMMIT, "a188b3726b91eab6ae7ea217d0550f62887d10cf")
        self.assertEqual(QEMU_UPSTREAM_VERSION, "10.2.4")
        self.assertEqual(QEMU_UPSTREAM_SHA256, EXPECTED_SHA256)
        self.assertEqual(REQUIRED_BUILD_JOBS, 2)
        self.assertEqual(
            tuple(EXPECTED_CHECK_KEYS),
            (
                "audit_publication_ok",
                "unit_and_pixel_tests_ok",
                "qemu_build_jobs2_ok",
                "smoke_qemu_ok",
                "video_options_ok",
                "service_events_ok",
                "receiver_frames_ok",
                "dedup_card_nvme_remount_fsck_ok",
                "vm_stopped_cleanly",
            ),
        )

    def test_validator_accepts_conforming_pair(self) -> None:
        validate_build_and_qualify_receipts(
            make_conforming_manifest(), make_conforming_receipt()
        )

    def test_validator_accepts_dict_compiled_sources(self) -> None:
        manifest = mutate(
            make_conforming_manifest(),
            lambda m: m.__setitem__(
                "compiled_sources", {"nikon-z9-lab.c": 1, "nikon-zr-lab.c": 2}
            ),
        )
        validate_build_and_qualify_receipts(manifest, make_conforming_receipt())

    def test_validator_rejects_non_dict_and_empty_inputs(self) -> None:
        good_manifest = make_conforming_manifest()
        good_receipt = make_conforming_receipt()
        cases = [
            ("manifest None", None, good_receipt),
            ("manifest list", [], good_receipt),
            ("manifest empty", {}, good_receipt),
            ("receipt None", good_manifest, None),
            ("receipt list", good_manifest, []),
            ("receipt empty", good_manifest, {}),
        ]
        for label, manifest, receipt in cases:
            with self.subTest(label):
                with self.assertRaises(ValueError):
                    validate_build_and_qualify_receipts(manifest, receipt)

    def test_validator_rejects_bad_manifest_fields(self) -> None:
        good_receipt = make_conforming_receipt()
        cases = [
            (
                "wrong qemu_version",
                mutate(make_conforming_manifest(), lambda m: m.__setitem__("qemu_version", "10.2.3")),
                good_receipt,
            ),
            (
                "missing qemu_version",
                mutate(make_conforming_manifest(), lambda m: m.pop("qemu_version")),
                good_receipt,
            ),
            (
                "wrong upstream sha256",
                mutate(
                    make_conforming_manifest(),
                    lambda m: m.__setitem__(
                        "upstream_archive_sha256", "0" * 64
                    ),
                ),
                good_receipt,
            ),
            (
                "missing upstream sha256",
                mutate(make_conforming_manifest(), lambda m: m.pop("upstream_archive_sha256")),
                good_receipt,
            ),
            (
                "compiled_sources missing zr board",
                mutate(
                    make_conforming_manifest(),
                    lambda m: m.__setitem__("compiled_sources", ["nikon-z9-lab.c"]),
                ),
                good_receipt,
            ),
            (
                "compiled_sources empty",
                mutate(make_conforming_manifest(), lambda m: m.__setitem__("compiled_sources", [])),
                good_receipt,
            ),
            (
                "compiled_sources missing key",
                mutate(make_conforming_manifest(), lambda m: m.pop("compiled_sources")),
                good_receipt,
            ),
        ]
        for label, manifest, receipt in cases:
            with self.subTest(label):
                with self.assertRaises(ValueError):
                    validate_build_and_qualify_receipts(manifest, receipt)

    def test_validator_rejects_bad_receipt_fields(self) -> None:
        good_manifest = make_conforming_manifest()
        cases = [
            (
                "wrong zr_qemu_commit",
                mutate(make_conforming_receipt(), lambda r: r.__setitem__("zr_qemu_commit", "0" * 40)),
            ),
            (
                "missing zr_qemu_commit",
                mutate(make_conforming_receipt(), lambda r: r.pop("zr_qemu_commit")),
            ),
            ("build_jobs 1", mutate(make_conforming_receipt(), lambda r: r.__setitem__("build_jobs", 1))),
            ("build_jobs 6", mutate(make_conforming_receipt(), lambda r: r.__setitem__("build_jobs", 6))),
            (
                "build_jobs str",
                mutate(make_conforming_receipt(), lambda r: r.__setitem__("build_jobs", "2")),
            ),
            (
                "proprietary_firmware True",
                mutate(make_conforming_receipt(), lambda r: r.__setitem__("proprietary_firmware", True)),
            ),
            (
                "proprietary_firmware None",
                mutate(make_conforming_receipt(), lambda r: r.__setitem__("proprietary_firmware", None)),
            ),
            (
                "vm_stopped_after_run False",
                mutate(make_conforming_receipt(), lambda r: r.__setitem__("vm_stopped_after_run", False)),
            ),
            (
                "vm_stopped_after_run None",
                mutate(make_conforming_receipt(), lambda r: r.__setitem__("vm_stopped_after_run", None)),
            ),
        ]
        for label, receipt in cases:
            with self.subTest(label):
                with self.assertRaises(ValueError):
                    validate_build_and_qualify_receipts(good_manifest, receipt)

    def test_validator_rejects_bad_checks_entries(self) -> None:
        good_manifest = make_conforming_manifest()
        cases = [
            (
                "check value None",
                mutate(
                    make_conforming_receipt(),
                    lambda r: r["checks"].__setitem__("smoke_qemu_ok", None),
                ),
            ),
            (
                "check value False",
                mutate(
                    make_conforming_receipt(),
                    lambda r: r["checks"].__setitem__("receiver_frames_ok", False),
                ),
            ),
            (
                "check value 1 (not bool True)",
                mutate(
                    make_conforming_receipt(),
                    lambda r: r["checks"].__setitem__("vm_stopped_cleanly", 1),
                ),
            ),
            (
                "missing check key",
                mutate(
                    make_conforming_receipt(),
                    lambda r: r["checks"].pop("dedup_card_nvme_remount_fsck_ok"),
                ),
            ),
            (
                "extra check key",
                mutate(
                    make_conforming_receipt(),
                    lambda r: r["checks"].__setitem__("unexpected_extra_ok", True),
                ),
            ),
            (
                "checks not a dict",
                mutate(make_conforming_receipt(), lambda r: r.__setitem__("checks", None)),
            ),
            (
                "checks empty",
                mutate(make_conforming_receipt(), lambda r: r.__setitem__("checks", {})),
            ),
        ]
        for label, receipt in cases:
            with self.subTest(label):
                with self.assertRaises(ValueError):
                    validate_build_and_qualify_receipts(good_manifest, receipt)

    def test_validator_rejects_bad_dedup_card_fields(self) -> None:
        good_manifest = make_conforming_manifest()
        cases = [
            (
                "unique_blocks 0",
                mutate(
                    make_conforming_receipt(),
                    lambda r: r["dedup_card"].__setitem__(
                        "unique_blocks_after_64_identical_pages", 0
                    ),
                ),
            ),
            (
                "unique_blocks 64 (no dedup)",
                mutate(
                    make_conforming_receipt(),
                    lambda r: r["dedup_card"].__setitem__(
                        "unique_blocks_after_64_identical_pages", 64
                    ),
                ),
            ),
            (
                "remount_fsck_exit 1",
                mutate(
                    make_conforming_receipt(),
                    lambda r: r["dedup_card"].__setitem__("remount_fsck_exit", 1),
                ),
            ),
            (
                "mapped_pages 63",
                mutate(
                    make_conforming_receipt(),
                    lambda r: r["dedup_card"].__setitem__("mapped_pages", 63),
                ),
            ),
            (
                "cross_page_unaligned_readback_ok False",
                mutate(
                    make_conforming_receipt(),
                    lambda r: r["dedup_card"].__setitem__(
                        "cross_page_unaligned_readback_ok", False
                    ),
                ),
            ),
            (
                "nvme_qmp_query_block_ok False",
                mutate(
                    make_conforming_receipt(),
                    lambda r: r["dedup_card"].__setitem__("nvme_qmp_query_block_ok", False),
                ),
            ),
            (
                "remount_readback_ok False",
                mutate(
                    make_conforming_receipt(),
                    lambda r: r["dedup_card"].__setitem__("remount_readback_ok", False),
                ),
            ),
            (
                "guest_scratch_cleaned False",
                mutate(
                    make_conforming_receipt(),
                    lambda r: r["dedup_card"].__setitem__("guest_scratch_cleaned", False),
                ),
            ),
            (
                "dedup_card missing",
                mutate(make_conforming_receipt(), lambda r: r.pop("dedup_card")),
            ),
        ]
        for label, receipt in cases:
            with self.subTest(label):
                with self.assertRaises(ValueError):
                    validate_build_and_qualify_receipts(good_manifest, receipt)


class BuildManifestTracerTests(unittest.TestCase):
    """Saved build-manifest.json tracer check for the --stage build-smoke run."""

    @unittest.skipUnless(
        BUILD_MANIFEST_PATH.is_file(),
        "PENDING - run `.venv/bin/python -I tools/zr_qemu_qualify.py --stage build-smoke --json` "
        "inside zr-noble to produce build/zr-qemu/build-manifest.json (host swap gate may refuse; "
        "record the refusal and rerun in a green window)",
    )
    def test_build_manifest_records_qemu_1024_and_zr_board(self) -> None:
        manifest = json.loads(BUILD_MANIFEST_PATH.read_text(encoding="utf-8"))
        self.assertEqual(manifest.get("qemu_version"), "10.2.4")
        self.assertEqual(manifest.get("upstream_archive_sha256"), EXPECTED_SHA256)
        compiled = manifest.get("compiled_sources")
        self.assertTrue(compiled, "compiled_sources must be present and non-empty")
        if isinstance(compiled, dict):
            self.assertIn("nikon-zr-lab.c", compiled)
        else:
            self.assertIn("nikon-zr-lab.c", list(compiled))


class Emu02QualificationReceiptTests(unittest.TestCase):
    """Saved full-receipt gates for the --stage full EMU-02 qualification run."""

    @unittest.skipUnless(
        BUILD_MANIFEST_PATH.is_file(),
        "PENDING - run `.venv/bin/python -I tools/zr_qemu_qualify.py --stage build-smoke --json` "
        "inside zr-noble first; the full-receipt gates assert strictly once the build manifest exists",
    )
    def test_build_manifest_and_emu02_receipt_pass_all_gates(self) -> None:
        self.assertTrue(
            BUILD_MANIFEST_PATH.is_file(), f"missing {BUILD_MANIFEST_PATH}"
        )
        self.assertTrue(
            EMU02_RECEIPT_PATH.is_file(),
            "missing build/zr-qemu/emu02_qualification_receipt.json - run "
            "`.venv/bin/python -I tools/zr_qemu_qualify.py --stage full --json`",
        )
        manifest = json.loads(BUILD_MANIFEST_PATH.read_text(encoding="utf-8"))
        receipt = json.loads(EMU02_RECEIPT_PATH.read_text(encoding="utf-8"))
        validate_build_and_qualify_receipts(manifest, receipt)

        self.assertEqual(receipt.get("zr_qemu_commit"), ZR_QEMU_COMMIT)
        self.assertEqual(receipt.get("build_jobs"), 2)
        self.assertIs(receipt.get("proprietary_firmware"), False)
        self.assertIs(receipt.get("vm_stopped_after_run"), True)

        checks = receipt.get("checks") or {}
        self.assertEqual(set(checks.keys()), set(EXPECTED_CHECK_KEYS))
        self.assertTrue(
            all(value is True for value in checks.values()),
            f"one or more EMU-02 checks failed: {checks}",
        )

    @unittest.skipUnless(
        BUILD_MANIFEST_PATH.is_file(),
        "PENDING - run `.venv/bin/python -I tools/zr_qemu_qualify.py --stage build-smoke --json` "
        "inside zr-noble first; the dedup-card invariants assert strictly once the build manifest exists",
    )
    def test_dedup_card_receipt_invariants(self) -> None:
        self.assertTrue(
            EMU02_RECEIPT_PATH.is_file(),
            "missing build/zr-qemu/emu02_qualification_receipt.json - run "
            "`.venv/bin/python -I tools/zr_qemu_qualify.py --stage full --json`",
        )
        receipt = json.loads(EMU02_RECEIPT_PATH.read_text(encoding="utf-8"))
        dedup = receipt.get("dedup_card") or {}
        self.assertGreaterEqual(dedup.get("mapped_pages", 0), 64)
        self.assertEqual(dedup.get("unique_blocks_after_64_identical_pages"), 1)
        self.assertIs(dedup.get("cross_page_unaligned_readback_ok"), True)
        self.assertIs(dedup.get("nvme_qmp_query_block_ok"), True)
        self.assertIs(dedup.get("remount_readback_ok"), True)
        self.assertEqual(dedup.get("remount_fsck_exit"), 0)
        self.assertIs(dedup.get("guest_scratch_cleaned"), True)


if __name__ == "__main__":
    unittest.main()
