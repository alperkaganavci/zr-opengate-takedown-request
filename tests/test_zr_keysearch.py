"""Unit tests for `tools/zr_keysearch.py` (AES-256-CTR key material search in a memory dump).

Every dump and every keystream file below is synthetic and built in memory or
in a temporary directory. No test reads `firmware/`, `keys/`, `captures/`,
`payloads/`, or `runs/`, no test decrypts a Nikon package, and no test touches
USB (`AGENTS.md` Rules 2, 3 and the data rules).
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import random
import subprocess
import sys
import tempfile
import unittest

from tools import zr_keysearch as ks
from tools.zr_keysearch import (
    CONVENTIONS,
    DEFAULT_CONVENTIONS,
    DEFAULT_LAYOUTS,
    IV_BYTES,
    KEY_BYTES,
    LAYOUTS,
    KeySearchError,
    Hit,
    block_index,
    counter_block,
    keystream_block,
    scan_dump,
    write_key,
)

REPO = Path(__file__).resolve().parent.parent
KS_BODY_OFFSET = 0x15FCF0   # keys/keystream-15fcd0-1800000.bin, byte 0


def make_keystream(key: bytes, iv: bytes, block_offset: int, convention: str, counter_base: str,
                   size: int = 0x1080) -> bytes:
    index = block_index(KS_BODY_OFFSET, block_offset, counter_base)
    out = bytearray(size)
    for i in range(1 + ks.VERIFY_BLOCKS):
        off = block_offset + ks.BLOCK_BYTES * i
        out[off:off + ks.BLOCK_BYTES] = keystream_block(key, iv, index + i, convention)
    return bytes(out)


class CounterBlockTests(unittest.TestCase):
    def test_be128_adds_the_block_index(self):
        iv = bytes(range(16))
        self.assertEqual(counter_block(iv, 1, "be128"), (int.from_bytes(iv, "big") + 1).to_bytes(16, "big"))
        self.assertEqual(counter_block(iv, 0, "be128"), iv)
        self.assertEqual(counter_block(iv, 5, "be128+1"), (int.from_bytes(iv, "big") + 6).to_bytes(16, "big"))

    def test_be64_keeps_the_first_eight_bytes(self):
        iv = bytes(range(16))
        low = (int.from_bytes(iv[8:], "big") + 3) & ((1 << 64) - 1)
        self.assertEqual(counter_block(iv, 3, "be64"), iv[:8] + low.to_bytes(8, "big"))

    def test_be32_wraps_at_32_bits(self):
        iv = b"\x01" * 12 + b"\xff\xff\xff\xfe"
        self.assertEqual(counter_block(iv, 3, "be32"), b"\x01" * 12 + b"\x00\x00\x00\x01")

    def test_be128_wraps_at_128_bits(self):
        iv = b"\xff" * 16
        self.assertEqual(counter_block(iv, 2, "be128"), (1).to_bytes(16, "big"))

    def test_le64_counts_in_the_first_eight_bytes(self):
        iv = bytes(range(16))
        low = (int.from_bytes(iv[:8], "little") + 9) & ((1 << 64) - 1)
        self.assertEqual(counter_block(iv, 9, "le64"), low.to_bytes(8, "little") + iv[8:])

    def test_unknown_convention_is_rejected(self):
        with self.assertRaises(KeySearchError):
            counter_block(bytes(16), 0, "middle64")

    def test_every_listed_convention_has_a_rule(self):
        for convention in CONVENTIONS:
            self.assertEqual(len(counter_block(bytes(range(16)), 7, convention)), IV_BYTES)


class BlockIndexTests(unittest.TestCase):
    def test_body_base_counts_from_the_outer_header(self):
        # body offset 0x15fcf0 + 0x1000, in 16-byte blocks
        self.assertEqual(block_index(KS_BODY_OFFSET, 0x1000, "body"), 0x160CF)

    def test_file_base_counts_from_the_file_start(self):
        # the file base is 608 bytes (38 blocks) higher
        self.assertEqual(block_index(KS_BODY_OFFSET, 0x1000, "file"), 0x160CF + 38)

    def test_unknown_base_is_rejected(self):
        with self.assertRaises(KeySearchError):
            block_index(KS_BODY_OFFSET, 0x1000, "package")


class ScanTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="zr-keysearch-test-")
        self.tmp = Path(self._tmp.name)
        self.rng = random.Random(0xC0FFEE)

    def tearDown(self):
        self._tmp.cleanup()

    def make_dump(self, size: int, plants: list[tuple[int, str, str, str]]) -> tuple[Path, list[bytes]]:
        """plants: (position, layout, convention, counter_base); one keystream per plant."""
        dump = bytearray(self.rng.randbytes(size))
        streams = []
        for pos, layout, convention, base in plants:
            key, iv = self.rng.randbytes(KEY_BYTES), self.rng.randbytes(IV_BYTES)
            dump[pos:pos + KEY_BYTES] = key
            iv_pos = pos + LAYOUTS[layout]
            dump[iv_pos:iv_pos + IV_BYTES] = iv
            streams.append(make_keystream(key, iv, 0x40, convention, base))
        path = self.tmp / "dump.bin"
        path.write_bytes(dump)
        return path, streams

    def run_scan(self, dump: Path, keystream: bytes, **overrides) -> dict:
        options = dict(keystream=keystream, keystream_body_offset=KS_BODY_OFFSET, block_offset=0x40,
                       counter_base="body", layouts=DEFAULT_LAYOUTS, conventions=DEFAULT_CONVENTIONS,
                       align=1, jobs=1, quiet=True)
        options.update(overrides)
        return scan_dump(dump, **options)

    def test_finds_a_planted_key_and_counter(self):
        dump, (stream,) = self.make_dump(1 << 15, [(0x2345, "key-iv", "be128", "body")])
        result = self.run_scan(dump, stream)
        self.assertEqual(result["hits"], [Hit(0x2345, "key-iv", "be128").as_dict()])
        self.assertEqual(result["candidates"], ((1 << 15) - KEY_BYTES + 1) * len(DEFAULT_LAYOUTS))

    def test_finds_the_counter_in_front_of_the_key(self):
        dump, (stream,) = self.make_dump(1 << 15, [(0x2345, "iv-key", "be128", "body")])
        self.assertEqual(self.run_scan(dump, stream)["hits"], [Hit(0x2345, "iv-key", "be128").as_dict()])

    def test_a_hit_must_match_the_verification_blocks(self):
        # the test block is right, the next block is wrong: no hit
        dump, (stream,) = self.make_dump(1 << 14, [(0x2345, "key-iv", "be128", "body")])
        broken = bytearray(stream)
        broken[0x40 + ks.BLOCK_BYTES] ^= 0x01
        self.assertEqual(self.run_scan(dump, bytes(broken))["hits"], [])

    def test_a_dump_without_the_key_gives_no_hit(self):
        dump, _ = self.make_dump(1 << 14, [])
        stream = make_keystream(self.rng.randbytes(KEY_BYTES), self.rng.randbytes(IV_BYTES), 0x40, "be128", "body")
        self.assertEqual(self.run_scan(dump, stream, conventions=CONVENTIONS, layouts=tuple(LAYOUTS))["hits"], [])

    def test_other_conventions_and_bases_need_to_be_requested(self):
        for convention, base in (("be64", "file"), ("be32", "body"), ("le64", "body"), ("be128+1", "file")):
            with self.subTest(convention=convention, base=base):
                dump, (stream,) = self.make_dump(1 << 14, [(0x2345, "key-gap16-iv", convention, base)])
                self.assertEqual(self.run_scan(dump, stream)["hits"], [])
                found = self.run_scan(dump, stream, conventions=(convention,), layouts=("key-gap16-iv",),
                                      counter_base=base)
                self.assertEqual(found["hits"], [Hit(0x2345, "key-gap16-iv", convention).as_dict()])

    def test_alignment_skips_positions(self):
        dump, (stream,) = self.make_dump(1 << 14, [(0x2345, "key-iv", "be128", "body")])
        self.assertEqual(self.run_scan(dump, stream, align=16)["hits"], [])
        dump, (stream,) = self.make_dump(1 << 14, [(0x2340, "key-iv", "be128", "body")])
        result = self.run_scan(dump, stream, align=16)
        self.assertEqual(result["hits"], [Hit(0x2340, "key-iv", "be128").as_dict()])
        self.assertEqual(result["candidates"], (((1 << 14) - KEY_BYTES) // 16 + 1) * len(DEFAULT_LAYOUTS))

    def test_limit_stops_early(self):
        dump, (stream,) = self.make_dump(1 << 14, [(0x3000, "key-iv", "be128", "body")])
        result = self.run_scan(dump, stream, limit=0x2000)
        self.assertEqual(result["hits"], [])
        self.assertEqual(result["scanned_bytes"], 0x2000)

    def test_two_processes_find_a_key_beyond_the_first_work_piece(self):
        # more than one piece of 1 MiB, so that the process pool is used
        dump, (stream,) = self.make_dump((2 << 20) + 4096, [(0x13F123, "iv-key", "be64", "file")])
        result = self.run_scan(dump, stream, jobs=2, conventions=("be64",), counter_base="file")
        self.assertEqual(result["hits"], [Hit(0x13F123, "iv-key", "be64").as_dict()])

    def test_bad_inputs_are_rejected(self):
        dump, _ = self.make_dump(1 << 14, [])
        stream = make_keystream(self.rng.randbytes(KEY_BYTES), self.rng.randbytes(IV_BYTES), 0x40, "be128", "body")
        with self.assertRaises(KeySearchError):
            self.run_scan(dump, stream, layouts=("key-iv", "nonsense"))
        with self.assertRaises(KeySearchError):
            self.run_scan(dump, stream, conventions=("middle64",))
        with self.assertRaises(KeySearchError):
            self.run_scan(dump, stream, align=0)
        with self.assertRaises(KeySearchError):
            self.run_scan(dump, stream, block_offset=0x41)
        with self.assertRaises(KeySearchError):
            self.run_scan(dump, stream, keystream_body_offset=KS_BODY_OFFSET + 1)
        with self.assertRaises(KeySearchError):
            self.run_scan(dump, stream[:0x50])     # no verification block after the test block

    def test_write_key_writes_48_bytes_and_never_overwrites(self):
        dump, _ = self.make_dump(1 << 14, [(0x2345, "key-iv", "be128", "body")])
        raw = dump.read_bytes()
        target = self.tmp / "hit.bin"
        write_key(target, dump, Hit(0x2345, "key-iv", "be128"))
        self.assertEqual(target.read_bytes(), raw[0x2345:0x2345 + KEY_BYTES + IV_BYTES])
        self.assertEqual(target.stat().st_mode & 0o777, 0o600)
        with self.assertRaises(KeySearchError):
            write_key(target, dump, Hit(0x2345, "key-iv", "be128"))

    def test_result_holds_positions_only(self):
        dump, (stream,) = self.make_dump(1 << 14, [(0x2345, "key-iv", "be128", "body")])
        raw = dump.read_bytes()
        key = raw[0x2345:0x2345 + KEY_BYTES].hex()
        result = json.dumps(self.run_scan(dump, stream))
        self.assertIn('"hits": [{"offset": "0x2345"', result)
        self.assertNotIn(key, result)


class ScanKeyTests(unittest.TestCase):
    """The key alone: no counter is in the dump."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="zr-keysearch-key-")
        self.tmp = Path(self._tmp.name)
        self.rng = random.Random(0xBEEF)

    def tearDown(self):
        self._tmp.cleanup()

    def plant(self, form: str, convention: str, pos: int = 0x1231, size: int = 1 << 13
              ) -> tuple[Path, bytes, bytes, bytes]:
        """Write a dump that holds the key only. Return (dump path, keystream, key, counter of block 0)."""
        dump = bytearray(self.rng.randbytes(size))
        key, iv = self.rng.randbytes(KEY_BYTES), self.rng.randbytes(IV_BYTES)
        dump[pos:pos + KEY_BYTES] = ks.key_in_form(key, form)
        path = self.tmp / "dump.bin"
        path.write_bytes(dump)
        return path, make_keystream(key, iv, 0x40, convention, "body"), key, iv

    def run_scan(self, dump: Path, keystream: bytes, **overrides) -> dict:
        options = dict(keystream=keystream, block_offset=0x40, form="natural", align=1, jobs=1, quiet=True)
        options.update(overrides)
        return ks.scan_key_dump(dump, **options)

    def decrypts_test_block(self, key: bytes, counter_zero: bytes, convention: str, stream: bytes) -> bool:
        index = block_index(KS_BODY_OFFSET, 0x40, "body")
        blocks = ks.load_blocks(stream, 0x40)
        return all(keystream_block(key, counter_zero, index + i, convention) == block
                   for i, block in enumerate(blocks))

    def test_finds_the_key_with_no_counter_near_it(self):
        for convention in ks.PLAIN_CONVENTIONS:
            dump, stream, key, iv = self.plant("natural", convention)
            hits = self.run_scan(dump, stream)["hits"]
            self.assertEqual([hit["offset"] for hit in hits], ["0x1231"], convention)
            hit = hits[0]
            material = ks.write_key_only(self.tmp / f"key-{convention}.bin", dump, hit, stream, 0x40,
                                         block_index(KS_BODY_OFFSET, 0x40, "body"))
            self.assertEqual(material[:KEY_BYTES], key, convention)
            self.assertTrue(self.decrypts_test_block(key, material[KEY_BYTES:], hit["convention"], stream),
                            convention)

    def test_finds_the_key_in_the_word_form_only_in_that_form(self):
        dump, stream, key, _ = self.plant("words", "be128", pos=0x1234)
        self.assertEqual(self.run_scan(dump, stream)["hits"], [])
        for align in (1, 4):
            hits = self.run_scan(dump, stream, form="words", align=align)["hits"]
            self.assertEqual([(hit["offset"], hit["form"]) for hit in hits], [("0x1234", "words")], align)
        material = ks.write_key_only(self.tmp / "key-words.bin", dump, hits[0], stream, 0x40,
                                     block_index(KS_BODY_OFFSET, 0x40, "body"))
        self.assertEqual(material[:KEY_BYTES], key)

    def test_a_dump_without_the_key_gives_no_hit(self):
        dump = self.tmp / "none.bin"
        dump.write_bytes(self.rng.randbytes(1 << 14))
        key, iv = self.rng.randbytes(KEY_BYTES), self.rng.randbytes(IV_BYTES)
        stream = make_keystream(key, iv, 0x40, "be32", "file")
        for form in ks.KEY_FORMS:
            self.assertEqual(self.run_scan(dump, stream, form=form)["hits"], [])

    def test_two_processes_find_a_key_beyond_the_first_work_piece(self):
        dump, stream, _, _ = self.plant("natural", "le64", pos=(2 << 20) + 0x321, size=3 << 20)
        result = self.run_scan(dump, stream, jobs=2)
        self.assertEqual([hit["offset"] for hit in result["hits"]], [hex((2 << 20) + 0x321)])
        self.assertEqual(result["scanned_bytes"], 3 << 20)

    def test_limit_and_alignment_apply(self):
        dump, stream, _, _ = self.plant("natural", "be128")
        self.assertEqual(self.run_scan(dump, stream, limit=0x1200)["hits"], [])
        self.assertEqual(self.run_scan(dump, stream, align=4)["hits"], [])

    def test_bad_inputs_are_rejected(self):
        dump, stream, _, _ = self.plant("natural", "be128")
        with self.assertRaises(KeySearchError):
            self.run_scan(dump, stream, form="bytes")
        with self.assertRaises(KeySearchError):
            self.run_scan(dump, stream, align=0)
        with self.assertRaises(KeySearchError):
            self.run_scan(dump, stream, block_offset=0x41)
        with self.assertRaises(KeySearchError):
            ks.key_matches(bytes(KEY_BYTES), "bytes", ks.load_blocks(stream, 0x40))
        with self.assertRaises(KeySearchError):
            ks.is_next_counter(bytes(16), bytes(16), "be128+1")

    def test_counter_at_zero_is_the_inverse_of_counter_block(self):
        iv = bytes(range(16))
        for convention in ks.PLAIN_CONVENTIONS:
            for index in (0, 1, 0x160A7):
                self.assertEqual(ks.counter_at_zero(counter_block(iv, index, convention), index, convention), iv,
                                 (convention, index))

    def test_write_key_only_never_overwrites(self):
        dump, stream, _, _ = self.plant("natural", "be128")
        target = self.tmp / "key.bin"
        hit = self.run_scan(dump, stream)["hits"][0]
        ks.write_key_only(target, dump, hit, stream, 0x40, 0x160A7)
        self.assertEqual(target.stat().st_mode & 0o777, 0o600)
        with self.assertRaises(KeySearchError):
            ks.write_key_only(target, dump, hit, stream, 0x40, 0x160A7)

    def test_result_holds_positions_only(self):
        dump, stream, key, _ = self.plant("natural", "be128")
        result = self.run_scan(dump, stream)
        self.assertEqual(result["schema"], ks.KEYONLY_SCHEMA)
        self.assertNotIn(key.hex(), json.dumps(result))
        self.assertNotIn(key.hex(), json.dumps(result["hits"]))
        swapped = ks.key_in_form(key, "words")
        self.assertEqual(swapped, b"".join(key[i:i + 4][::-1] for i in range(0, KEY_BYTES, 4)))
        self.assertNotIn(swapped.hex(), json.dumps(result))


class CliTests(unittest.TestCase):
    def run_cli(self, *args: str) -> subprocess.CompletedProcess:
        env = dict(os.environ)
        env["COVERAGE_FILE"] = ""   # keep a coverage hook in the parent environment out of the child
        return subprocess.run([sys.executable, "-I", str(REPO / "tools" / "zr_keysearch.py"), *args],
                              capture_output=True, text=True, cwd=str(REPO), env=env)

    def test_selftest_passes(self):
        proc = self.run_cli("selftest")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(proc.stdout)["planted_cases"],
                 2 * len(LAYOUTS) * len(CONVENTIONS) + len(ks.KEY_FORMS) * len(ks.PLAIN_CONVENTIONS))

    def test_scan_reports_json_and_writes_one_key(self):
        rng = random.Random(3)
        with tempfile.TemporaryDirectory(prefix="zr-keysearch-cli-") as tmp:
            tmp = Path(tmp)
            dump = bytearray(rng.randbytes(1 << 14))
            key, iv = rng.randbytes(KEY_BYTES), rng.randbytes(IV_BYTES)
            dump[0x1230:0x1230 + KEY_BYTES] = key
            dump[0x1220:0x1230] = iv
            (tmp / "dump.bin").write_bytes(dump)
            stream_path = tmp / "ks.bin"
            stream_path.write_bytes(make_keystream(key, iv, 0x40, "be128", "body"))
            target = tmp / "found" / "key.bin"
            target.parent.mkdir()
            proc = self.run_cli("scan", "--dump", str(tmp / "dump.bin"), "--keystream", str(stream_path),
                                "--block-offset", "0x40", "--jobs", "1", "--quiet", "--write-key", str(target))
            self.assertEqual(proc.returncode, 0, proc.stderr)
            result = json.loads(proc.stdout.strip().splitlines()[-1])
            self.assertEqual(result["hits"], [Hit(0x1230, "iv-key", "be128").as_dict()])
            self.assertEqual(result["block_index"], block_index(KS_BODY_OFFSET, 0x40, "body"))
            self.assertEqual(target.read_bytes(), key + iv)

    def test_scankey_reports_json_and_writes_one_key(self):
        rng = random.Random(4)
        with tempfile.TemporaryDirectory(prefix="zr-keysearch-cli-") as tmp:
            tmp = Path(tmp)
            dump = bytearray(rng.randbytes(1 << 14))
            key, iv = rng.randbytes(KEY_BYTES), rng.randbytes(IV_BYTES)
            dump[0x1234:0x1234 + KEY_BYTES] = ks.key_in_form(key, "words")
            (tmp / "dump.bin").write_bytes(dump)
            stream_path = tmp / "ks.bin"
            stream_path.write_bytes(make_keystream(key, iv, 0x40, "be32", "file"))
            target = tmp / "key.bin"
            proc = self.run_cli("scankey", "--dump", str(tmp / "dump.bin"), "--keystream", str(stream_path),
                                "--block-offset", "0x40", "--counter-base", "file", "--form", "words",
                                "--align", "4", "--jobs", "1", "--quiet", "--write-key", str(target))
            self.assertEqual(proc.returncode, 0, proc.stderr)
            result = json.loads(proc.stdout.strip().splitlines()[-1])
            # be32 counts in the last 4 bytes only: with no carry there, it agrees with be128,
            # and the tool reports the first plain convention that agrees
            self.assertEqual(result["hits"], [{"offset": "0x1234", "form": "words", "convention": "be128"}])
            self.assertEqual(target.read_bytes(), key + iv)
            self.assertEqual(target.stat().st_mode & 0o777, 0o600)

    def test_scan_refuses_a_missing_file(self):
        with tempfile.TemporaryDirectory(prefix="zr-keysearch-cli-") as tmp:
            proc = self.run_cli("scan", "--dump", str(Path(tmp) / "no.bin"),
                                "--keystream", str(Path(tmp) / "no-ks.bin"))
            self.assertEqual(proc.returncode, 2)
            self.assertIn("error", json.loads(proc.stderr.strip().splitlines()[-1]))


if __name__ == "__main__":
    unittest.main()
