"""Unit tests for `tools/zr_capture_assemble.py` and `tools/zr_segment_reader.py`.

Every piece file below is synthetic and lives in a temporary directory. The
reader tests inject a fake loader and a fake reader: no test touches USB, and no
test reads the real `captures/` directory (`AGENTS.md` Rule 3 and the data rules).
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from tools import usb_service_protocol as proto
from tools import zr_capture_assemble as asm
from tools.zr_capture_assemble import AssembleError, assemble, collect_pieces, output_is_safe, segment_path
from tools import zr_segment_reader as rd
from tools.zr_segment_reader import PlanError, build_plan, read_block

REPO = Path(__file__).resolve().parent.parent


def write_piece(captures: Path, address: int, data: bytes, label: str = "demo") -> None:
    path = segment_path(captures, address, len(data), label)
    path.write_bytes(data)
    path.with_name(path.name + ".receipt.json").write_text("{}\n")


class AssembleTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="zr-asm-test-")
        self.tmp = Path(self._tmp.name)
        self.captures = self.tmp / "captures"
        self.captures.mkdir()

    def tearDown(self):
        self._tmp.cleanup()

    def test_segment_name_rule(self):
        path = segment_path(self.captures, 0xE037A0C00, 4096, "region9")
        self.assertEqual(path.name, "read-0xe037a0c00-4096-region9.bin")
        self.assertIsNotNone(asm.PIECE_NAME.match(path.name))

    def test_assembles_equal_pieces(self):
        write_piece(self.captures, 0x2000, b"\x00" * 16)
        write_piece(self.captures, 0x2010, b"\x11" * 16)
        write_piece(self.captures, 0x2020, b"\x22" * 16)
        data, holes = assemble(self.captures, label="demo", start=0x2000, length=48)
        self.assertEqual(holes, [])
        self.assertEqual(data, b"\x00" * 16 + b"\x11" * 16 + b"\x22" * 16)

    def test_assembles_mixed_piece_sizes_from_a_split_read(self):
        # one 64 KiB piece was split into 16 KiB pieces, and one of them again into 4 KiB pieces
        write_piece(self.captures, 0x10000, b"\xaa" * 0x10000)
        write_piece(self.captures, 0x20000, b"\x01" * 0x4000)
        write_piece(self.captures, 0x24000, b"\x02" * 0x4000)
        write_piece(self.captures, 0x28000, b"\x03" * 0x1000)
        write_piece(self.captures, 0x29000, b"\x04" * 0x1000)
        with self.assertRaises(AssembleError) as caught:
            assemble(self.captures, label="demo", start=0x10000, length=0x20000)
        self.assertIn("0x2a000", str(caught.exception))        # the hole inside the 4 KiB level
        data, holes = assemble(self.captures, label="demo", start=0x10000, length=0x20000,
                               allow_holes=True, fill_byte=0xFF)
        self.assertEqual(holes, [(0x2A000, 0x6000)])
        expected = (b"\xaa" * 0x10000 + b"\x01" * 0x4000 + b"\x02" * 0x4000 + b"\x03" * 0x1000
                    + b"\x04" * 0x1000 + b"\xff" * 0x6000)
        self.assertEqual(data, expected)

    def test_reports_holes_at_both_ends_and_refuses_without_the_flag(self):
        write_piece(self.captures, 0x2010, b"\x11" * 16)
        with self.assertRaises(AssembleError) as caught:
            assemble(self.captures, label="demo", start=0x2000, length=64)
        self.assertIn("0x2000", str(caught.exception))
        data, holes = assemble(self.captures, label="demo", start=0x2000, length=64, allow_holes=True)
        self.assertEqual(holes, [(0x2000, 16), (0x2020, 32)])
        self.assertEqual(data, b"\x00" * 16 + b"\x11" * 16 + b"\x00" * 32)

    def test_ignores_other_labels_and_other_reads_and_the_default_directory(self):
        write_piece(self.captures, 0x2000, b"\x11" * 16)
        write_piece(self.captures, 0x2010, b"\x22" * 16, label="other")
        write_piece(self.captures, 0x9000, b"\x33" * 16)
        self.assertEqual(collect_pieces(self.captures, label="demo", start=0x2000, length=32),
                         [(0x2000, 16, segment_path(self.captures, 0x2000, 16, "demo"))])

    def test_rejects_incomplete_pieces_and_overlaps(self):
        path = segment_path(self.captures, 0x2000, 16, "demo")
        path.write_bytes(b"\x11" * 16)                      # no receipt
        with self.assertRaises(AssembleError):
            collect_pieces(self.captures, label="demo", start=0x2000, length=32)
        write_piece(self.captures, 0x2000, b"\x11" * 16)
        write_piece(self.captures, 0x2008, b"\x22" * 16)    # overlaps the first piece
        with self.assertRaises(AssembleError) as caught:
            collect_pieces(self.captures, label="demo", start=0x2000, length=32)
        self.assertIn("overlap", str(caught.exception))
        with self.assertRaises(AssembleError):
            collect_pieces(self.captures, label="demo", start=0x2000, length=16)   # goes past the end

    def test_rejects_bad_parameters(self):
        with self.assertRaises(AssembleError):
            assemble(self.captures, label="demo", start=0, length=0)
        with self.assertRaises(AssembleError):
            assemble(self.captures, label="demo", start=0, length=16, fill_byte=256)

    def test_output_guard(self):
        self.assertFalse(output_is_safe(REPO / "docs" / "x.bin", REPO))
        self.assertFalse(output_is_safe(REPO / "tools" / "x.bin", REPO))
        self.assertTrue(output_is_safe(REPO / "captures" / "x.bin", REPO))
        self.assertTrue(output_is_safe(REPO / "payloads" / "x.bin", REPO))
        self.assertTrue(output_is_safe(Path("/tmp/x.bin"), REPO))


class PlanTests(unittest.TestCase):
    def test_plan_pieces(self):
        plan = build_plan(0xE01800000, 0x29100000, 0x100000)
        self.assertEqual(len(plan.pieces), 657)
        self.assertEqual(plan.pieces[0], (0xE01800000, 0x100000))
        self.assertEqual(plan.pieces[-1], (0xE2A800000, 0x100000))
        self.assertEqual(plan.end, 0xE2A900000)

    def test_rejects_bad_parameters(self):
        for start, length, segment in ((0, 0, 16), (0, 33, 16), (0, 16, 0), (-1, 16, 16)):
            with self.subTest(start=start, length=length, segment=segment), self.assertRaises(PlanError):
                build_plan(start, length, segment)
        with self.assertRaises(PlanError):
            build_plan(0, 1 << 20, 0x30000)                 # 192 KiB does not divide by 4 down to 4 KiB
        with self.assertRaises(PlanError):
            build_plan(0, 4096, 4096, split=1)
        with self.assertRaises(PlanError):
            build_plan(0, 4096, 4096, min_length=8192)


class FakeCamera:
    """A fake reader: the pieces that hold a "moving" address fail with the
    consistency error in every read. The loader counts the calls."""

    def __init__(self, captures: Path, moving: set[int] = frozenset(), fail_at: int | None = None):
        self.captures = captures
        self.moving = set(moving)
        self.fail_at = fail_at
        self.loads = 0
        self.calls: list[tuple[int, int, int, int]] = []
        self.passes_seen: list[int | None] = []      # the `passes` argument of each read call

    def loader(self):
        self.loads += 1
        return object()

    def reader(self, usb, *, window, address, length, label, passes=None):
        self.calls.append((address, length, window[0], window[1]))
        self.passes_seen.append(passes)
        if self.fail_at is not None and address <= self.fail_at < address + length:
            raise proto.TransportError("fake time-out")
        if passes != 1 and any(address <= page < address + length for page in self.moving):
            raise proto.ProtocolConsistencyError("the memory changed between the two reads")
        write_piece(self.captures, address, bytes([address & 0xFF]) * length, label)
        return {"address": hex(address)}

    def capture_path(self, address, length, label):
        return segment_path(self.captures, address, length, label)


class ReadBlockTests(unittest.TestCase):
    START, LENGTH, SEGMENT = 0x100000, 0x40000, 0x10000     # 4 pieces of 64 KiB

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="zr-reader-test-")
        self.captures = Path(self._tmp.name) / "captures"
        self.captures.mkdir()

    def tearDown(self):
        self._tmp.cleanup()

    def run_read(self, camera: FakeCamera, **options):
        base = dict(start=self.START, length=self.LENGTH, segment=self.SEGMENT, label="demo")
        base.update(options)
        return read_block(camera.loader, camera.reader, camera.capture_path, **base)

    def test_two_passes_is_the_default_and_adds_no_argument_to_the_reader(self):
        camera = FakeCamera(self.captures)
        outcome = self.run_read(camera)
        self.assertEqual(camera.passes_seen, [None, None, None, None])
        self.assertEqual(outcome.as_dict()["passes"], 2)

    def test_single_pass_accepts_moving_memory_and_reads_each_piece_once(self):
        camera = FakeCamera(self.captures, moving={self.START + 0x1000 * i for i in range(16)})
        outcome = self.run_read(camera, passes=1)
        self.assertTrue(outcome.complete)
        self.assertEqual(outcome.holes, [])
        self.assertEqual(outcome.attempts, 4)          # no retry and no split: one call per piece
        self.assertEqual(camera.passes_seen, [1, 1, 1, 1])
        self.assertEqual(outcome.as_dict()["passes"], 1)
        with self.assertRaises(PlanError):
            self.run_read(camera, passes=3)

    def test_single_pass_still_stops_at_a_link_error(self):
        camera = FakeCamera(self.captures, fail_at=self.START + 0x10000)
        outcome = self.run_read(camera, passes=1)
        self.assertFalse(outcome.complete)
        self.assertEqual(outcome.stopped_at, self.START + 0x10000)
        self.assertEqual([a for a, _ in outcome.read], [self.START])

    def test_static_memory_is_read_once_per_piece(self):
        camera = FakeCamera(self.captures)
        outcome = self.run_read(camera)
        self.assertTrue(outcome.complete)
        self.assertEqual(outcome.holes, [])
        self.assertEqual(outcome.read, list(rd.build_plan(self.START, self.LENGTH, self.SEGMENT).pieces))
        self.assertEqual(outcome.attempts, 4)
        self.assertEqual(camera.calls[0], (self.START, self.SEGMENT, self.START, self.START + self.LENGTH))
        self.assertEqual(outcome.as_dict()["read_bytes"], self.LENGTH)

    def test_moving_memory_splits_the_piece_down_to_the_smallest_piece(self):
        moving_page = self.START + 0x12000             # in the first 64 KiB piece, in its first 16 KiB part
        camera = FakeCamera(self.captures, moving={moving_page})
        outcome = self.run_read(camera)
        self.assertTrue(outcome.complete)
        self.assertEqual(outcome.holes, [(self.START + 0x12000, 0x1000)])     # one piece of 4 KiB
        # first piece: 4 attempts; then one attempt for each of the 4 parts of 16 KiB; then 1 attempt
        # and 4 attempts for the moving part; then 1 attempt for the moving piece of 4 KiB; then
        # the three static pieces
        self.assertEqual(outcome.attempts, 4 + 4 + 1 + 4 + 1 + 3)
        # every piece after a hole is read: the last 4 KiB part of the moving 16 KiB part is on disk
        self.assertIn((self.START + 0x13000, 0x1000), outcome.read)
        self.assertEqual(sorted(a for a, _ in outcome.read)[-1], self.START + 0x30000)
        data, holes = assemble(self.captures, label="demo", start=self.START, length=self.LENGTH,
                               allow_holes=True, fill_byte=0xEE)
        self.assertEqual(holes, [(self.START + 0x12000, 0x1000)])
        self.assertEqual(len(data), self.LENGTH)
        self.assertEqual(data[0x12000:0x13000], b"\xee" * 0x1000)
        self.assertEqual(data[0x13000:0x14000], bytes([0x00]) * 0x1000)      # the part after the hole

    def test_memory_that_moves_everywhere_becomes_one_hole_per_smallest_piece(self):
        camera = FakeCamera(self.captures, moving={self.START + 0x1000 * i for i in range(16)})
        outcome = self.run_read(camera)                 # the whole first piece moves
        self.assertTrue(outcome.complete)
        # the reader stops at the first split: the whole piece moves
        self.assertEqual(outcome.holes, [(self.START + 0x4000 * i, 0x4000) for i in range(4)])
        # 4 attempts and 4 smaller pieces for the moving piece, then the three static pieces
        self.assertEqual(outcome.attempts, 4 + 4 + 3)
        self.assertEqual(len(outcome.read), 3)          # the other three pieces are read
        self.assertEqual(outcome.as_dict()["hole_bytes"], self.SEGMENT)

    def test_a_second_run_skips_the_pieces_on_disk(self):
        camera = FakeCamera(self.captures)
        self.assertTrue(self.run_read(camera).complete)
        again = self.run_read(camera)
        self.assertTrue(again.complete)
        self.assertEqual(again.skipped, 4)
        self.assertEqual(again.read, [])
        self.assertEqual(len(camera.calls), 4)

    def test_a_transport_error_stops_the_run_and_reports_the_address(self):
        camera = FakeCamera(self.captures, fail_at=self.START + 0x18000)
        outcome = self.run_read(camera)
        self.assertFalse(outcome.complete)
        self.assertEqual(outcome.stopped_at, self.START + 0x10000)
        self.assertIn("fake time-out", outcome.error)
        self.assertEqual(outcome.read, [(self.START, self.SEGMENT)])
        # the same command continues: the first piece is on disk, the second piece fails again
        again = self.run_read(camera)
        self.assertEqual(again.skipped, 1)
        self.assertEqual(again.stopped_at, self.START + 0x10000)

    def test_a_stale_piece_without_receipt_stops_the_run(self):
        stale = segment_path(self.captures, self.START + 0x30000, self.SEGMENT, "demo")
        stale.write_bytes(b"\x00" * self.SEGMENT)
        camera = FakeCamera(self.captures)
        outcome = self.run_read(camera)
        self.assertFalse(outcome.complete)
        self.assertEqual(outcome.stopped_at, self.START + 0x30000)
        self.assertIn("receipt", outcome.error)

    def test_retries_change_the_number_of_attempts(self):
        camera = FakeCamera(self.captures, moving={self.START + 0x1000})
        self.assertEqual(self.run_read(camera, retries=0).attempts, 1 + 4 + 1 + 4 + 1 + 3)

    def test_the_time_limit_stops_cleanly_between_pieces(self):
        ticks = [0.0]

        def clock():
            ticks[0] += 600.0
            return ticks[0]

        camera = FakeCamera(self.captures)
        outcome = self.run_read(camera, stop_after_seconds=1000, clock=clock)
        self.assertFalse(outcome.complete)
        self.assertEqual(outcome.read, list(rd.build_plan(self.START, self.LENGTH, self.SEGMENT).pieces[:2]))
        self.assertEqual(outcome.stopped_at, self.START + 0x20000)
        self.assertIn(rd.TIME_LIMIT_MESSAGE, outcome.error)
        # the same command continues
        again = self.run_read(camera)
        self.assertTrue(again.complete)
        self.assertEqual(again.skipped, 2)
        self.assertEqual(len(again.read), 2)

    def test_rejects_a_bad_label_and_bad_retries(self):
        camera = FakeCamera(self.captures)
        with self.assertRaises(PermissionError):
            self.run_read(camera, label="bad label")
        with self.assertRaises(PlanError):
            self.run_read(camera, retries=-1)
        with self.assertRaises(PlanError):
            self.run_read(camera, stop_after_seconds=0)
        self.assertEqual(camera.calls, [])


class ReaderCliTests(unittest.TestCase):
    def run_cli(self, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, "-I", str(REPO / "tools" / "zr_segment_reader.py"), *args],
                              capture_output=True, text=True, cwd=str(REPO))

    def test_dry_run_prints_the_plan_and_touches_nothing(self):
        proc = self.run_cli("--start", "0xe01800000", "--length", "0x29100000", "--segment", "0x100000",
                            "--label", "demo", "--dry-run", "--approve-read")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(proc.stdout)["pieces"], 657)
        self.assertFalse((REPO / "runs" / "usb" / "read-demo.json").exists())

    def test_the_approval_flag_is_required(self):
        proc = self.run_cli("--start", "0x1000", "--length", "0x1000", "--segment", "0x1000", "--label", "demo")
        self.assertEqual(proc.returncode, 2)
        self.assertIn("--approve-read", proc.stderr)

    def test_bad_plan_is_rejected_before_any_usb_call(self):
        proc = self.run_cli("--start", "0x1000", "--length", "0x1800", "--segment", "0x1000", "--label", "demo",
                            "--approve-read")
        self.assertEqual(proc.returncode, 2)
        self.assertIn("multiple", proc.stderr)

    def test_passes_one_is_accepted_and_three_is_refused_in_a_dry_run(self):
        base = ("--start", "0x1000", "--length", "0x4000", "--segment", "0x1000", "--label", "demo",
                "--dry-run", "--approve-read")
        proc = self.run_cli(*base, "--passes", "1")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(proc.stdout)["pieces"], 4)
        proc = self.run_cli(*base, "--passes", "3")
        self.assertEqual(proc.returncode, 2)


class AssembleCliTests(unittest.TestCase):
    def run_cli(self, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, "-I", str(REPO / "tools" / "zr_capture_assemble.py"), *args],
                              capture_output=True, text=True, cwd=str(REPO))

    def test_cli_writes_one_file_and_never_overwrites(self):
        with tempfile.TemporaryDirectory(prefix="zr-asm-cli-") as tmp:
            tmp = Path(tmp)
            (tmp / "captures").mkdir()
            write_piece(tmp / "captures", 0x2000, b"\x11" * 16)
            write_piece(tmp / "captures", 0x2010, b"\x22" * 16)
            out = tmp / "captures" / "demo.bin"
            common = ("--label", "demo", "--start", "0x2000", "--length", "0x20",
                      "--captures-dir", str(tmp / "captures"))
            proc = self.run_cli(*common, "--output", str(out))
            self.assertEqual(proc.returncode, 0, proc.stderr)
            result = json.loads(proc.stdout)
            self.assertEqual(result["holes"], [])
            self.assertEqual(result["sha256"], hashlib.sha256(b"\x11" * 16 + b"\x22" * 16).hexdigest())
            self.assertEqual(out.read_bytes(), b"\x11" * 16 + b"\x22" * 16)
            self.assertEqual(out.stat().st_mode & 0o777, 0o600)
            again = self.run_cli(*common, "--output", str(out))
            self.assertEqual(again.returncode, 2)
            self.assertIn("exists", json.loads(again.stderr.strip().splitlines()[-1])["error"])

    def test_cli_refuses_holes_and_tracked_directories(self):
        with tempfile.TemporaryDirectory(prefix="zr-asm-cli-") as tmp:
            tmp = Path(tmp)
            (tmp / "captures").mkdir()
            out = tmp / "captures" / "demo.bin"
            common = ("--label", "demo", "--start", "0x2000", "--length", "0x20",
                      "--captures-dir", str(tmp / "captures"))
            proc = self.run_cli(*common, "--output", str(out))
            self.assertEqual(proc.returncode, 2)
            self.assertIn("hole", json.loads(proc.stderr.strip().splitlines()[-1])["error"])
            proc = self.run_cli(*common, "--output", str(REPO / "docs" / "never-written.bin"))
            self.assertEqual(proc.returncode, 2)
            self.assertIn("Git tracks", json.loads(proc.stderr.strip().splitlines()[-1])["error"])
            self.assertFalse((REPO / "docs" / "never-written.bin").exists())


if __name__ == "__main__":
    unittest.main()
