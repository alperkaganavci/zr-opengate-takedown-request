"""Firmware-free unit tests for the Nikon ZR inner plaintext container codec.

Every vector below is synthetic and built in memory. No test reads, decrypts,
patches, or repacks a real Nikon firmware file, and no test touches `firmware/`,
`keys/`, `captures/`, `payloads/`, or `refs/` (`AGENTS.md` Rules 2 and data rules).
"""
from __future__ import annotations

import binascii
from dataclasses import fields, FrozenInstanceError
import hashlib
import json
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tools import container_codec as container_codec_module
from tools.container_codec import (
    KNOWN_NIKON_SHA256,
    MAX_CONTAINER_BYTES,
    ContainerCodecError,
    ComponentRecord,
    assert_safe_input_path,
    build_inner_container,
    crc16_hqx_be,
    extract_component_payload,
    inspect_inner_container,
    repair_inner_crcs,
    replace_component_fixed_size,
)
from tools.ip_guard import KNOWN_NIKON_SHA256 as IP_GUARD_KNOWN_NIKON_SHA256
from tools.zr_container import tail_from_digest

REPO_ROOT = Path(__file__).resolve().parent.parent


class ContainerCodecTests(unittest.TestCase):
    def test_crc16_hqx_be_standard_vector_and_zero_residue(self) -> None:
        """CRC-16/XMODEM check value and the zero-residue property with seed 0."""
        self.assertEqual(crc16_hqx_be(b"123456789"), b"\x31\xc3")
        self.assertEqual(binascii.crc_hqx(b"123456789", 0), 0x31C3)
        self.assertEqual(binascii.crc_hqx(b"123456789\x31\xc3", 0), 0)
        # The Z 8 / Z 9 seed 0xcd18 must never appear in the ZR codec.
        self.assertNotEqual(
            binascii.crc_hqx(b"123456789", 0xCD18).to_bytes(2, "big"), b"\x31\xc3"
        )

    def test_component_record_is_frozen_dataclass(self) -> None:
        record = ComponentRecord(
            name="MAIN",
            offset=80,
            bytes_with_crc=2,
            payload_bytes=0,
            payload_sha256="0" * 64,
            crc16_hex="0000",
            crc16_verified=True,
        )
        self.assertEqual(
            {item.name for item in fields(ComponentRecord)},
            {
                "name",
                "offset",
                "bytes_with_crc",
                "payload_bytes",
                "payload_sha256",
                "crc16_hex",
                "crc16_verified",
            },
        )
        with self.assertRaises(FrozenInstanceError):
            record.name = "OTHER"  # type: ignore[misc]

    def test_build_inspect_extract_tracer_end_to_end(self) -> None:
        """Build -> inspect -> extract a two-component synthetic plaintext container."""
        package = build_inner_container([("LOADER", b"ABCD"), ("MAIN", b"XYZ12")])

        self.assertEqual(package[0x00:0x20], b" " * 32)
        self.assertEqual(struct.unpack(">II", package[0x20:0x28]), (2, 112))
        self.assertEqual(package[0x28:0x30], bytes(8))

        label0, offset0, size0, res_a0, res_b0 = struct.unpack(">16s4I", package[0x30:0x50])
        self.assertEqual(label0, b"LOADER".ljust(16, b"\x00"))
        self.assertEqual((offset0, size0, res_a0, res_b0), (112, 6, 0, 0))
        label1, offset1, size1, res_a1, res_b1 = struct.unpack(">16s4I", package[0x50:0x70])
        self.assertEqual(label1, b"MAIN".ljust(16, b"\x00"))
        self.assertEqual((offset1, size1, res_a1, res_b1), (128, 7, 0, 0))

        # size == len(payload) + 2 with per-component CRC-16 seed 0 (never 0xcd18)
        self.assertEqual(
            package[offset0 + 4 : offset0 + 6],
            binascii.crc_hqx(b"ABCD", 0).to_bytes(2, "big"),
        )
        self.assertEqual(binascii.crc_hqx(package[offset0 : offset0 + 6], 0), 0)
        self.assertEqual(binascii.crc_hqx(package[offset1 : offset1 + 7], 0), 0)

        info = inspect_inner_container(package)
        self.assertTrue(info["checks"])
        self.assertTrue(all(info["checks"].values()))
        self.assertEqual(info["bytes"], len(package))
        self.assertEqual(info["component_count"], 2)
        self.assertEqual(info["header_bytes"], 112)

        self.assertEqual(extract_component_payload(package, "LOADER"), b"ABCD")
        self.assertEqual(extract_component_payload(package, "MAIN"), b"XYZ12")
        with self.assertRaises(ContainerCodecError):
            extract_component_payload(package, "NOPE")

        # whole-body trailer: big-endian crc_hqx(body, 0) + 14 zero bytes
        self.assertEqual(package[-16:-14], binascii.crc_hqx(package[:-16], 0).to_bytes(2, "big"))
        self.assertEqual(package[-14:], bytes(14))
        self.assertEqual(binascii.crc_hqx(package[:-14], 0), 0)

    def test_cli_self_test_json_isolated(self) -> None:
        """`--self-test --json` passes in an isolated interpreter with zero firmware access."""
        proc = subprocess.run(
            [sys.executable, "-I", "-m", "tools.container_codec", "--self-test", "--json"],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertIs(payload["ok"], True)
        self.assertIs(payload["checks"]["zero_firmware_access"], True)

    def test_known_nikon_digests_match_ip_guard(self) -> None:
        """The codec's firmware digest allowlist equals the git pre-commit guard's."""
        self.assertEqual(KNOWN_NIKON_SHA256, IP_GUARD_KNOWN_NIKON_SHA256)
        self.assertEqual(len(KNOWN_NIKON_SHA256), 4)

    def test_component_counts_1_to_8_and_all_16_payload_residues(self) -> None:
        """1..8 components and every mod-16 payload length round-trip, incl. 0-byte."""
        for count in range(1, 9):
            with self.subTest(count=count):
                components = [
                    (f"COMP{idx}", bytes((0x41 + idx) for _ in range(idx + 3)))
                    for idx in range(count)
                ]
                package = build_inner_container(components)
                info = inspect_inner_container(package)
                self.assertTrue(all(info["checks"].values()))
                self.assertEqual(info["component_count"], count)
                self.assertEqual(info["header_bytes"], 48 + 32 * count)
                for name, payload in components:
                    self.assertEqual(extract_component_payload(package, name), payload)

        # 88,157,349 % 16 == 5 (the ZR C 1.11 MAIN size class): residue 5 gives
        # bytes_with_crc % 16 == 7 and 9 zero-padding bytes before the trailer.
        for residue in range(16):
            with self.subTest(residue=residue):
                payload = bytes((idx * 7 + 3) % 251 for idx in range(residue))
                package = build_inner_container([("MAIN", payload)])
                info = inspect_inner_container(package)
                self.assertTrue(all(info["checks"].values()))
                row = info["components"][0]
                self.assertEqual(row["bytes_with_crc"], residue + 2)
                self.assertEqual(row["payload_bytes"], residue)
                offset = row["offset"]
                self.assertEqual(
                    binascii.crc_hqx(package[offset : offset + residue + 2], 0), 0
                )
                self.assertEqual(binascii.crc_hqx(package[:-14], 0), 0)
                if residue == 0:
                    self.assertEqual(row["bytes_with_crc"], 2)
                    self.assertEqual(extract_component_payload(package, "MAIN"), b"")
                if residue == 5:
                    self.assertEqual(row["bytes_with_crc"] % 16, 7)
                    self.assertEqual(package[offset + 7 : len(package) - 16], bytes(9))
                    self.assertEqual(len(package), 112)

    def test_replace_component_fixed_size_and_repair_inner_crcs(self) -> None:
        """Fixed-size replacement touches only CRC fields; repair restores CRCs only."""
        package = build_inner_container(
            [("LOADER", b"A" * 10), ("MAIN", b"B" * 20), ("DSP", b"C" * 5)]
        )
        info = inspect_inner_container(package)
        rows = {row["name"]: row for row in info["components"]}
        main_row = rows["MAIN"]
        main_crc_offset = main_row["offset"] + main_row["payload_bytes"]

        # size deltas and unknown names refuse; offsets never shift
        for bad_payload in (b"X" * 19, b"X" * 21, b""):
            with self.subTest(bad_len=len(bad_payload)):
                with self.assertRaises(ContainerCodecError):
                    replace_component_fixed_size(package, "MAIN", bad_payload)
        with self.assertRaises(ContainerCodecError):
            replace_component_fixed_size(package, "NOPE", b"X" * 20)
        with self.assertRaises(ContainerCodecError):
            replace_component_fixed_size(package, "main", b"X" * 20)  # case-sensitive

        # same-size replacement validates and changes ONLY MAIN's payload+CRC span.
        # The whole-body CRC at [-16:-14] stays byte-identical here by the
        # crc_hqx residue identity: crc_hqx(payload || crc_be(payload), 0) == 0
        # makes a length-preserving, CRC-consistent component block invisible
        # to the outer crc_hqx chain (it contributes only its byte length).
        # repair_inner_crcs still recomputes and rewrites that field whenever
        # it is actually corrupted, which the body-CRC restore case below proves.
        new_payload = bytes([0xEE]) * 20
        updated = replace_component_fixed_size(package, "MAIN", new_payload)
        self.assertEqual(len(updated), len(package))
        updated_info = inspect_inner_container(updated)
        self.assertTrue(all(updated_info["checks"].values()))
        main_span = set(
            range(main_row["offset"], main_row["offset"] + main_row["bytes_with_crc"])
        )
        changed = {i for i in range(len(package)) if package[i] != updated[i]}
        self.assertEqual(changed, main_span)
        self.assertEqual(
            package[len(package) - 16 : len(package) - 14],
            updated[len(package) - 16 : len(package) - 14],
        )
        self.assertEqual(extract_component_payload(updated, "MAIN"), new_payload)
        updated_rows = {row["name"]: row for row in updated_info["components"]}
        for name, row in rows.items():
            self.assertEqual(updated_rows[name]["offset"], row["offset"])
            self.assertEqual(updated_rows[name]["bytes_with_crc"], row["bytes_with_crc"])
        # sibling payload digests are preserved; MAIN's digest tracks the new payload
        for sibling in ("LOADER", "DSP"):
            self.assertEqual(
                updated_rows[sibling]["payload_sha256"],
                rows[sibling]["payload_sha256"],
            )
        self.assertNotEqual(
            updated_rows["MAIN"]["payload_sha256"], rows["MAIN"]["payload_sha256"]
        )
        self.assertEqual(
            updated_rows["MAIN"]["payload_sha256"],
            hashlib.sha256(new_payload).hexdigest(),
        )

        # repair of an already-valid container is byte-identical (idempotent)
        self.assertEqual(repair_inner_crcs(package), package)
        # repair enforces geometry before touching any CRC byte
        geometry_broken = bytearray(package)
        geometry_broken[40] = 1
        with self.assertRaises(ContainerCodecError):
            repair_inner_crcs(geometry_broken)

        # a mutated payload byte breaks both CRCs; repair fixes both without
        # shifting any offset and keeps sibling payload digests unchanged
        mutated = bytearray(package)
        mutated[main_row["offset"]] ^= 0xFF
        with self.assertRaises(ContainerCodecError):
            inspect_inner_container(mutated)
        repaired = repair_inner_crcs(mutated)
        repaired_info = inspect_inner_container(repaired)
        self.assertTrue(all(repaired_info["checks"].values()))
        self.assertEqual(hashlib.sha256(repaired[main_row["offset"] : main_row["offset"] + 20]).hexdigest(), repaired_info["components"][1]["payload_sha256"])
        repaired_rows = {row["name"]: row for row in repaired_info["components"]}
        for name, row in rows.items():
            self.assertEqual(repaired_rows[name]["offset"], row["offset"])
            self.assertEqual(repaired_rows[name]["bytes_with_crc"], row["bytes_with_crc"])
        self.assertEqual(
            repaired_rows["LOADER"]["payload_sha256"], rows["LOADER"]["payload_sha256"]
        )
        self.assertEqual(
            repaired_rows["DSP"]["payload_sha256"], rows["DSP"]["payload_sha256"]
        )

        # a corrupted whole-body CRC repairs back to the exact original bytes
        body_corrupt = bytearray(repaired)
        body_corrupt[len(body_corrupt) - 16] ^= 0xFF
        with self.assertRaises(ContainerCodecError):
            inspect_inner_container(body_corrupt)
        self.assertEqual(repair_inner_crcs(body_corrupt), repaired)

    def test_negative_validation_matrix_and_firmware_guard(self) -> None:
        """Every malformed header, label, alignment, pad, and CRC case fails closed."""
        valid = build_inner_container([("LOADER", b"A" * 10), ("MAIN", b"B" * 20)])
        total = len(valid)

        def patched(offset: int, value: int | bytes) -> bytes:
            buf = bytearray(valid)
            if isinstance(value, int):
                buf[offset] = value
            else:
                buf[offset : offset + len(value)] = value
            return bytes(buf)

        def patched_u32(offset: int, value: int) -> bytes:
            buf = bytearray(valid)
            struct.pack_into(">I", buf, offset, value)
            return bytes(buf)

        corrupt_cases: list[tuple[str, object]] = [
            (
                "count_is_zero",
                b" " * 32 + struct.pack(">II", 0, 48) + bytes(8) + bytes(32) + bytes(16),
            ),
            (
                "count_is_nine",
                b" " * 32 + struct.pack(">II", 9, 336) + bytes(8) + bytes(288) + bytes(16),
            ),
            (
                "wrong_header_bytes",
                b" " * 32 + struct.pack(">II", 2, 111) + bytes(8) + bytes(64) + bytes(16),
            ),
            ("bad_space_prefix", patched(0, b"\x00\x01\x02\x03")),
            ("nonzero_reserved_0x28_0x30", patched(40, 1)),
            ("nonzero_res_a", patched(48 + 20, 1)),
            ("nonzero_res_b", patched(48 + 24, 1)),
            ("empty_label", patched(48, bytes(16))),
            ("dot_name", patched(48, b"." + bytes(15))),
            ("dotdot_name", patched(48, b".." + bytes(14))),
            ("traversal_name", patched(48, b"../MAIN" + bytes(9))),
            ("slash_name", patched(80, b"A/B" + bytes(13))),
            ("interior_nul_label", patched(48, b"MA\x00IN" + bytes(11))),
            ("case_insensitive_duplicate", patched(80, b"main" + bytes(12))),
            ("misaligned_offset", patched_u32(64, 113)),
            ("size_zero", patched_u32(68, 0)),
            ("size_one", patched_u32(68, 1)),
            ("component_past_trailer", patched_u32(100, 33)),
            ("nonzero_inter_component_pad", patched(124, 1)),
            ("nonzero_pre_trailer_pad", patched(150, 1)),
            ("corrupt_component_crc", patched(122, valid[122] ^ 0xFF)),
            ("corrupt_whole_body_crc", patched(total - 16, valid[total - 16] ^ 0xFF)),
            ("nonzero_final_14_trailer", patched(total - 1, 1)),
        ]
        for case_name, buffer in corrupt_cases:
            with self.subTest(case=case_name):
                with self.assertRaises(ContainerCodecError):
                    inspect_inner_container(buffer)

        for case_name, bad_input in (
            ("non_bytes_int", 123),
            ("non_bytes_str", "x" * 100),
            ("non_bytes_none", None),
            ("non_bytes_list", [1, 2, 3]),
            ("below_80_bytes", b"\x00" * 79),
        ):
            with self.subTest(case=case_name):
                with self.assertRaises(ContainerCodecError):
                    inspect_inner_container(bad_input)  # type: ignore[arg-type]

        with self.subTest(case="oversized_128mib_plus_one_memoryview_refused"):
            oversized = bytearray(MAX_CONTAINER_BYTES + 1)
            try:
                with self.assertRaises(ContainerCodecError):
                    inspect_inner_container(memoryview(oversized))
            finally:
                del oversized

        # builder-side rejections
        for case_name, bad_components in (
            ("build_empty", []),
            ("build_nine", [(f"C{idx}", b"A") for idx in range(9)]),
            ("build_dot", [(".", b"A")]),
            ("build_dotdot", [("..", b"A")]),
            ("build_slash", [("A/B", b"A")]),
            ("build_17_char_name", [("A" * 17, b"A")]),
            ("build_non_ascii_name", [("M\xC3\x84IN".encode("latin-1").decode("latin-1"), b"A")]),
            ("build_case_insensitive_duplicate", [("MAIN", b"A"), ("main", b"B")]),
            ("build_non_bytes_payload", [("MAIN", 123)]),
        ):
            with self.subTest(case=case_name):
                with self.assertRaises(ContainerCodecError):
                    build_inner_container(bad_components)  # type: ignore[arg-type]

        # CRC corruption is tolerated only when require_crcs=False
        crc_corrupt = bytearray(valid)
        crc_corrupt[122] ^= 0xFF
        relaxed = inspect_inner_container(crc_corrupt, require_crcs=False)
        self.assertFalse(relaxed["checks"]["component_crcs_ok"])
        self.assertFalse(relaxed["components"][0]["crc16_verified"])
        body_corrupt = bytearray(valid)
        body_corrupt[total - 16] ^= 0xFF
        relaxed_body = inspect_inner_container(body_corrupt, require_crcs=False)
        self.assertFalse(relaxed_body["checks"]["whole_body_crc_ok"])
        self.assertTrue(relaxed_body["checks"]["component_crcs_ok"])
        with self.assertRaises(ContainerCodecError):
            inspect_inner_container(body_corrupt, require_crcs=True)
        with self.assertRaises(ContainerCodecError):
            inspect_inner_container(patched(total - 1, 1), require_crcs=False)

        # firmware path guard: parts-based refusal without reading any file
        with self.subTest(case="firmware_path_refused"):
            with self.assertRaises(ContainerCodecError):
                assert_safe_input_path(REPO_ROOT / "firmware" / "ZR__0200.bin")

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            firmware_named = tmp_dir / "firmware" / "synthetic.bin"
            firmware_named.parent.mkdir(parents=True)
            firmware_named.write_bytes(b"synthetic bytes")
            with self.subTest(case="firmware_named_dir_refused"):
                with self.assertRaises(ContainerCodecError):
                    assert_safe_input_path(firmware_named)

            benign = tmp_dir / "synthetic_ok.bin"
            benign.write_bytes(b"synthetic benign bytes")
            with self.subTest(case="benign_synthetic_path_passes"):
                self.assertEqual(assert_safe_input_path(benign), benign)

            missing = tmp_dir / "does_not_exist.bin"
            with self.subTest(case="missing_path_raises_oserror"):
                with self.assertRaises(FileNotFoundError):
                    assert_safe_input_path(missing)

            digest_payload = b"synthetic digest-guard payload"
            guarded = tmp_dir / "guarded.bin"
            guarded.write_bytes(digest_payload)
            with self.subTest(case="known_digest_refused"):
                with mock.patch.object(
                    container_codec_module,
                    "KNOWN_NIKON_SHA256",
                    frozenset({hashlib.sha256(digest_payload).hexdigest()}),
                ):
                    with self.assertRaises(ContainerCodecError):
                        assert_safe_input_path(guarded)

    def test_zr_container_plain_cli_and_outer_backwards_compatibility(self) -> None:
        """`--plain` inspects synthetic plaintext; outer mode stays byte-for-byte."""
        plain = build_inner_container([("LOADER", b"ABCD"), ("MAIN", b"XYZ12")])
        zr_container_path = REPO_ROOT / "tools" / "zr_container.py"
        with tempfile.TemporaryDirectory() as tmp:
            plain_path = Path(tmp) / "synthetic_inner.bin"
            plain_path.write_bytes(plain)

            plain_proc = subprocess.run(
                [sys.executable, "-I", str(zr_container_path), "--plain", str(plain_path), "--json"],
                cwd=REPO_ROOT,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(plain_proc.returncode, 0, plain_proc.stdout + plain_proc.stderr)
            plain_payload = json.loads(plain_proc.stdout)
            plain_report = plain_payload["packages"][0]
            self.assertTrue(all(plain_report["checks"].values()))
            self.assertEqual(
                [row["name"] for row in plain_report["components"]], ["LOADER", "MAIN"]
            )

            # a firmware/... path exits 2 without reading the file (parts refusal)
            firmware_proc = subprocess.run(
                [
                    sys.executable,
                    "-I",
                    str(zr_container_path),
                    "--plain",
                    str(REPO_ROOT / "firmware" / "ZR__0200.bin"),
                    "--json",
                ],
                cwd=REPO_ROOT,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(firmware_proc.returncode, 2, firmware_proc.stdout)
            self.assertIn("firmware", firmware_proc.stderr)

            # outer-header inspection without --plain is unchanged on a synthetic package
            h0 = bytes((idx + 1) % 256 for idx in range(32))
            digest = hashlib.sha1(h0).digest()
            outer_head = (
                h0
                + b"\x11" * 256
                + b"\x22" * 256
                + h0[::-1]
                + digest
                + tail_from_digest(digest)
                + b" " * 32
            )
            outer_path = Path(tmp) / "synthetic_outer.bin"
            outer_path.write_bytes(outer_head + b"\x5A" * 48)
            outer_proc = subprocess.run(
                [sys.executable, "-I", str(zr_container_path), str(outer_path), "--json"],
                cwd=REPO_ROOT,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(outer_proc.returncode, 0, outer_proc.stdout + outer_proc.stderr)
            outer_payload = json.loads(outer_proc.stdout)
            self.assertEqual(len(outer_payload["packages"]), 1)
            self.assertEqual(outer_payload["packages"][0]["file"], "synthetic_outer.bin")
            self.assertEqual(outer_payload["pairs"], [])
            self.assertTrue(all(outer_payload["packages"][0]["checks"].values()))


if __name__ == "__main__":
    unittest.main()
