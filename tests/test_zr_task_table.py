"""Fake-USB tests for the read of the task tables (mode `tasks`). No test touches real USB."""
from __future__ import annotations

import json
from pathlib import Path
import struct
import tempfile
import unittest
from unittest import mock

from tests.test_zr_usb_live import (
    READ_ONLY_WIRE_OPCODES,
    _camera,
    _run,
)
from tools import usb_service_protocol as proto
from tools import zr_task_table as tasks
from tools import zr_usb_live as live
from tools import zr_video_record as emulator

REGION_BASE = 0xA05940000  # the region of the task tables in the fake camera
STACK_A = 0xA06000000
STACK_B = 0xA06010000
STACK_C = 0xA06020000
WAIT_PC_A = 0x40F77260
WAIT_PC_B = 0x40E7E464
WAIT_PC_C = 0x4127DC70
MARKER = b"ZRMARKER"  # 8 bytes of stack data that no report may print

# offset in the region -> (saved stack pointer, resume address)
PAIRS = {
    0x10: (STACK_A + 0x800, WAIT_PC_A),
    0x28: (STACK_A + 0x900, WAIT_PC_B),  # on the same stack as the pair at 0x10
    0x40: (STACK_B + 0x108, WAIT_PC_C),
    0x58: (STACK_C + 0x401, WAIT_PC_A),  # the stack pointer is not a multiple of 8
    0x70: (STACK_C + 0x400, 0x40000000),  # the resume address is outside the code
    0x88: (STACK_C + 0x400, WAIT_PC_A),
    0x100: (tasks.WORK_HIGH + 0x1000, WAIT_PC_A),  # the stack pointer is outside the work memory
    0x118: (STACK_C + 0x400, WAIT_PC_A + 1),  # the resume address is not a multiple of 4
}
CONTEXTS = [0x10, 0x28, 0x40, 0x88]  # the offsets that are saved contexts


def _put(region: bytearray, offset: int, sp: int, pc: int) -> None:
    struct.pack_into("<QQ", region, offset, sp, pc)


def _regions() -> dict[int, bytes]:
    """A small camera memory: the pointer, the region with 4 saved contexts and 4 other pairs, 3 stacks."""
    region = bytearray(tasks.TASK_REGION_BYTES)
    for offset, (sp, pc) in PAIRS.items():
        _put(region, offset, sp, pc)

    stack_a = bytearray(0x2000)
    struct.pack_into("<QQQ", stack_a, 0x800, 0x40F43294, 0xA034E62F0, 0x40F43330)
    stack_a[0x880:0x888] = MARKER
    struct.pack_into("<Q", stack_a, 0x900, 0x41093294)
    stack_a[0x980:0x988] = MARKER
    stack_b = bytearray(0x2000)
    struct.pack_into("<Q", stack_b, 0x108, 0x40F77260)
    stack_b[0x188:0x190] = MARKER
    stack_c = bytearray(0x2000)
    struct.pack_into("<Q", stack_c, 0x400, 0x4127DDA8)
    stack_c[0x480:0x488] = MARKER

    return {
        tasks.TASK_REGION_PTR_ADDR: struct.pack("<Q", REGION_BASE),
        REGION_BASE: bytes(region),
        STACK_A: bytes(stack_a),
        STACK_B: bytes(stack_b),
        STACK_C: bytes(stack_c),
    }


def _spans_of(stack_bytes: int) -> list[tuple[int, int]]:
    """The spans that the plan must read, in order. Nothing else."""
    stack_a = [(STACK_A + 0x800, stack_bytes), (STACK_A + 0x900, stack_bytes)]
    if stack_bytes >= 0x100:  # the 2 contexts of stack A make one span
        stack_a = [(STACK_A + 0x800, 0x100 + stack_bytes)]
    return [
        (tasks.TASK_REGION_PTR_ADDR, 8),
        (REGION_BASE, tasks.TASK_REGION_BYTES),
        *stack_a,
        (STACK_B + 0x108, stack_bytes),
        (STACK_C + 0x400, stack_bytes),
    ]


def _collect(regions: dict[int, bytes], stack_bytes: int) -> tuple[dict, list[tuple[int, int]]]:
    requested: list[tuple[int, int]] = []

    def read(address: int, length: int) -> bytes:
        requested.append((address, length))
        for base, data in regions.items():
            if base <= address and address + length <= base + len(data):
                offset = address - base
                return data[offset : offset + length]
        raise AssertionError(f"unplanned span 0x{address:x} +{length}")

    return tasks.collect(read, stack_bytes=stack_bytes), requested


class TaskTableRegionTests(unittest.TestCase):
    def test_the_region_constants_are_the_one_of_the_emulator_receipts(self) -> None:
        # Receipt lv4/r01 (2026-12-05): the region of the task tables is behind the first
        # entry of a pointer table at 0xA0592E628. The emulator shows 186 saved contexts.
        self.assertEqual(tasks.TASK_REGION_PTR_ADDR, 0xA0592E628)
        self.assertEqual(tasks.TASK_REGION_BYTES, 61440)

    def test_the_fixed_addresses_are_inside_the_work_memory(self) -> None:
        self.assertTrue(tasks.in_work(tasks.TASK_REGION_PTR_ADDR, 8))

    def test_find_contexts_takes_each_pair_that_looks_like_a_saved_context(self) -> None:
        region = bytearray(0x200)
        for offset, (sp, pc) in PAIRS.items():
            if offset < 0x200:
                _put(region, offset, sp, pc)
        found = tasks.find_contexts(bytes(region), REGION_BASE)
        self.assertEqual([item["address"] for item in found], [hex(REGION_BASE + o) for o in CONTEXTS])
        self.assertEqual(found[0], {"address": hex(REGION_BASE + 0x10), "saved_sp": hex(STACK_A + 0x800), "resume_pc": hex(WAIT_PC_A)})

    def test_the_emulator_tool_uses_the_same_parser(self) -> None:
        regions = _regions()
        requested: list[tuple[int, int]] = []

        class _Qt:
            def read_bytes_chunked(self, address: int, size: int, *, chunk: int = 0x1000) -> bytes:
                requested.append((address, size))
                for base, data in regions.items():
                    if base <= address and address + size <= base + len(data):
                        return data[address - base : address - base + size]
                raise AssertionError("unplanned span")

        class _Session:
            qt = _Qt()

        expected, _ = _collect(regions, stack_bytes=4096)
        result = emulator.dump_task_table(_Session())  # type: ignore[arg-type]
        raw_blocks = result.pop("raw_blocks")
        self.assertEqual(result, expected)
        self.assertEqual(
            requested, _spans_of(4096) + [(REGION_BASE, tasks.TASK_REGION_BYTES)]  # the second region read
        )
        self.assertEqual([block["slot"] for block in raw_blocks], [1, 2, 3])
        self.assertEqual(raw_blocks[0]["raw"], regions[REGION_BASE][: tasks.TASK_REGION_STRIDE].hex())

        smaller = emulator.dump_task_table(_Session(), max_stack_words=32)  # type: ignore[arg-type]
        self.assertEqual((smaller["stack_bytes"], smaller["stacks"][0]["length"]), (256, 0x200))


class TaskTableCollectTests(unittest.TestCase):
    def test_collect_reads_only_the_planned_spans_inside_the_work_memory(self) -> None:
        report, requested = _collect(_regions(), stack_bytes=1024)
        self.assertEqual(requested, _spans_of(1024))
        for address, length in requested:
            self.assertTrue(tasks.in_work(address, length), (hex(address), length))
            self.assertEqual(length % 8, 0)
        self.assertEqual(report["region_base"], hex(REGION_BASE))
        self.assertEqual(report["bytes_planned"], 8 + 61440 + 0x500 + 1024 + 1024)
        self.assertEqual(report["context_count"], 4)
        self.assertEqual([int(item["address"], 16) - REGION_BASE for item in report["contexts"]], CONTEXTS)
        self.assertEqual(
            report["stacks"],
            [
                {"address": hex(STACK_A + 0x800), "length": 0x500, "code_words": ["0x40f43294", "0x40f43330", "0x41093294"]},
                {"address": hex(STACK_B + 0x108), "length": 1024, "code_words": ["0x40f77260"]},
                {"address": hex(STACK_C + 0x400), "length": 1024, "code_words": ["0x4127dda8"]},
            ],
        )
        self.assertNotIn("stopped", report)

    def test_collect_decodes_the_contexts(self) -> None:
        report, _ = _collect(_regions(), stack_bytes=1024)
        first, second, third, fourth = report["contexts"]
        self.assertEqual(
            first,
            {
                "address": hex(REGION_BASE + 0x10),
                "saved_sp": hex(STACK_A + 0x800),
                "resume_pc": hex(WAIT_PC_A),
                "stack": hex(STACK_A + 0x800),
                "stack_code_words": ["0x40f43294", "0x40f43330", "0x41093294"],
            },
        )
        # The second context is on the same stack. Its words start at its own stack pointer.
        self.assertEqual(
            (second["saved_sp"], second["stack"], second["stack_code_words"]),
            (hex(STACK_A + 0x900), hex(STACK_A + 0x800), ["0x41093294"]),
        )
        self.assertEqual((third["stack"], third["stack_code_words"]), (hex(STACK_B + 0x108), ["0x40f77260"]))
        self.assertEqual((fourth["saved_sp"], fourth["stack"]), (hex(STACK_C + 0x400), hex(STACK_C + 0x400)))

    def test_a_small_stack_limit_cuts_the_stack_spans(self) -> None:
        report, requested = _collect(_regions(), stack_bytes=256)
        self.assertEqual(requested, _spans_of(256))
        self.assertEqual([stack["length"] for stack in report["stacks"]], [0x200, 256, 256])
        self.assertEqual(report["contexts"][0]["stack_code_words"], ["0x40f43294", "0x40f43330", "0x41093294"])

    def test_two_contexts_on_one_stack_make_two_spans_when_the_limit_is_small(self) -> None:
        report, requested = _collect(_regions(), stack_bytes=64)
        self.assertEqual(requested, _spans_of(64))
        self.assertEqual([stack["length"] for stack in report["stacks"]], [64, 64, 64, 64])
        self.assertEqual(report["contexts"][1]["stack"], hex(STACK_A + 0x900))

    def test_a_stack_that_reaches_the_end_of_the_work_memory_is_cut(self) -> None:
        end = STACK_B + 0x108 + 0x180
        with mock.patch.object(tasks, "WORK_HIGH", end):
            report, requested = _collect(_regions(), stack_bytes=1024)
        self.assertEqual(report["context_count"], 3)  # the contexts of stack C are outside now
        self.assertEqual(
            [stack["length"] for stack in report["stacks"]], [0x500, 0x180]
        )
        self.assertTrue(all(tasks.in_work(address, length) for address, length in requested))

    def test_a_region_base_outside_the_work_memory_stops_the_plan(self) -> None:
        for bad in (0, tasks.WORK_HIGH - 0x1000, 0xA02807FF8):
            with self.subTest(bad=hex(bad)):
                requested: list[tuple[int, int]] = []

                def read(address: int, length: int) -> bytes:
                    requested.append((address, length))
                    return struct.pack("<Q", bad)

                report = tasks.collect(read, stack_bytes=1024)
                self.assertEqual(requested, [(tasks.TASK_REGION_PTR_ADDR, 8)])
                self.assertIn("outside the work memory", report["stopped"])
                self.assertEqual(report["contexts"], [])

    def test_the_byte_limit_stops_the_plan_before_the_region_read(self) -> None:
        with mock.patch.object(tasks, "MAX_TOTAL_BYTES", 8 + 0x1000):
            report, requested = _collect(_regions(), stack_bytes=1024)
        self.assertEqual(requested, [(tasks.TASK_REGION_PTR_ADDR, 8)])
        self.assertIn("byte limit", report["stopped"])
        self.assertEqual(report["contexts"], [])

    def test_too_many_contexts_stop_the_plan_before_the_stack_reads(self) -> None:
        with mock.patch.object(tasks, "MAX_CONTEXTS", 2):
            report, requested = _collect(_regions(), stack_bytes=1024)
        self.assertEqual(requested, _spans_of(1024)[:2])
        self.assertIn("more than 2", report["stopped"])
        self.assertEqual(report["contexts"], [])
        self.assertEqual(report["stacks"], [])

    def test_check_stack_bytes(self) -> None:
        for value in (1024, 64, 4096):
            self.assertEqual(tasks.check_stack_bytes(value), value)
        for value in (0, 100, 4104, 8, True, "1024"):
            with self.assertRaises(ValueError):
                tasks.check_stack_bytes(value)


class TaskCaptureTests(unittest.TestCase):
    def test_capture_round_trip_and_a_truncated_last_record(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "tasks-test.bin"
            with tasks.CaptureWriter(path, {"stack_bytes": 1024, "label": "test"}) as sink:
                sink.record(0xA06000000, b"\x01" * 16)
                sink.record(0xA06001000, b"\x02" * 8)
            header, spans, truncated = tasks.read_capture(path)
            self.assertEqual((header["stack_bytes"], truncated), (1024, False))
            self.assertEqual(spans, [(0xA06000000, b"\x01" * 16), (0xA06001000, b"\x02" * 8)])

            blob = path.read_bytes()
            path.write_bytes(blob[:-3])
            header, spans, truncated = tasks.read_capture(path)
            self.assertTrue(truncated)
            self.assertEqual(spans, [(0xA06000000, b"\x01" * 16)])

    def test_decode_capture_parses_the_spans_of_a_capture(self) -> None:
        regions = _regions()
        _, requested = _collect(regions, stack_bytes=512)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "tasks-test.bin"
            with tasks.CaptureWriter(path, {"stack_bytes": 512, "label": "test"}) as sink:
                for address, length in requested:
                    for base, data in regions.items():
                        if base <= address and address + length <= base + len(data):
                            sink.record(address, data[address - base : address - base + length])
            report = tasks.decode_capture(path)
            self.assertNotIn("error", report)
            self.assertEqual(report["context_count"], 4)
            self.assertEqual([item["stack"] for item in report["contexts"]], [hex(STACK_A + 0x800), hex(STACK_A + 0x800), hex(STACK_B + 0x108), hex(STACK_C + 0x400)])
            self.assertEqual(report["capture"]["spans"], len(requested))

            # A capture without one span reports the missing span and keeps the contexts.
            with tasks.CaptureWriter(path.with_name("short.bin"), {"stack_bytes": 512}) as sink:
                for address, length in requested[:-1]:
                    for base, data in regions.items():
                        if base <= address and address + length <= base + len(data):
                            sink.record(address, data[address - base : address - base + length])
            short = tasks.decode_capture(path.with_name("short.bin"))
            self.assertIn("is not in the capture", short["error"])
            self.assertEqual(short["context_count"], 4)
            self.assertEqual(len(short["stacks"]), 2)

    def test_decode_capture_rejects_a_foreign_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "other.bin"
            path.write_bytes(b"NOTASKCP" + b"\x00" * 32)
            with self.assertRaises(ValueError):
                tasks.read_capture(path)


class TasksModeTests(unittest.TestCase):
    def _run_tasks(self, argv: list[str], usb, root: Path) -> tuple[int, dict, str]:
        with mock.patch.object(live, "CAPTURES_DIR", root):
            return _run(argv, usb)

    def test_tasks_mode_reads_in_one_session_and_writes_a_capture(self) -> None:
        camera, usb = _camera(memory_regions=_regions())
        argv = [
            "tasks", "--json", "--approve-tasks", "--stack-bytes", "1024", "--label", "unit",
        ]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            code, report, _ = self._run_tasks(argv, usb, root)
            self.assertEqual(code, 0)
            self.assertEqual(report["error"], "")
            self.assertEqual(report["region_base"], hex(REGION_BASE))
            self.assertEqual(report["context_count"], 4)
            self.assertEqual(len(report["stacks"]), 3)
            # 1 pointer + 60 region chunks + 2 (the merged stack A, 1,280 B) + 1 + 1
            self.assertEqual(report["memory_reads_sent"], 65)
            self.assertEqual(report["memory_bytes_read"], 8 + 61440 + 0x500 + 1024 + 1024)
            self.assertEqual(
                (report["maintenance_session"], report["standard_session"]),
                ("close_acknowledged", "close_acknowledged"),
            )
            self.assertIs(report["atomic_snapshot"], False)
            self.assertEqual((report["model"], report["device_version"]), ("ZR", "C 2.00"))

            sent = [proto.decode_container(raw) for _, raw in camera.written]
            self.assertTrue({command.code for command in sent} <= READ_ONLY_WIRE_OPCODES)
            self.assertNotIn(proto.VENDOR_WRITE_FORBIDDEN, {command.code for command in sent})
            self.assertEqual(len(sent), 3 + 65 + 2)  # GetDeviceInfo, OpenSession, 0xF001, reads, 0xF002, close
            reads = [command for command in sent if command.code == proto.VENDOR_READ]
            self.assertTrue(all(command.params[0] == proto.SUB_READ_MEMORY for command in reads))
            on_the_wire = [
                (command.params[1] | (command.params[2] << 32), command.params[3]) for command in reads
            ]
            expected: list[tuple[int, int]] = []
            for address, length in _spans_of(1024):
                offset = 0
                while offset < length:
                    step = min(proto.MAX_READ_CHUNK, length - offset)
                    expected.append((address + offset, step))
                    offset += step
            self.assertEqual(on_the_wire, expected)

            capture = root / "tasks-unit.bin"
            receipt = json.loads((capture.with_name(capture.name + ".receipt.json")).read_text())
            self.assertEqual(receipt, report)
            self.assertIn(MARKER, capture.read_bytes())
            text = json.dumps(report)
            self.assertNotIn(MARKER.decode("ascii"), text)
            self.assertNotIn(MARKER.hex(), text)
            self.assertEqual(camera.released, 1)

            # The offline mode reads the capture back and needs no USB package.
            with mock.patch.object(live, "_load_usb", side_effect=AssertionError("no USB here")):
                decode_code, decoded, _ = _run(["decode-tasks", "--json", "--capture", str(capture)], None)
            self.assertEqual(decode_code, 0)
            self.assertEqual(decoded["contexts"], report["contexts"])
            self.assertEqual(decoded["capture"]["truncated"], False)

    def test_an_error_stops_the_plan_and_keeps_the_contexts(self) -> None:
        regions = _regions()
        region = bytearray(regions[REGION_BASE])
        _put(region, 0x88, STACK_C + 0x1D00, WAIT_PC_A)  # this stack ends outside the memory
        regions[REGION_BASE] = bytes(region)
        camera, usb = _camera(memory_regions=regions)
        argv = ["tasks", "--json", "--approve-tasks", "--label", "unit"]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            code, report, _ = self._run_tasks(argv, usb, root)
            self.assertEqual(code, 2)
            self.assertIn("simulated USB hang on unmapped read", report["error"])
            # The contexts are in the report. The 2 stacks before the error are in the report.
            self.assertEqual(report["context_count"], 4)
            self.assertEqual([item.get("stack") for item in report["contexts"]][3], None)
            self.assertEqual(len(report["stacks"]), 2)
            # 1 pointer + 60 region chunks + 2 (stack A) + 1, then the read that failed
            self.assertEqual(report["memory_reads_sent"], 1 + 60 + 2 + 1 + 1)
            self.assertEqual(report["maintenance_session"], "owned")
            self.assertEqual(camera.released, 1)
            capture = root / "tasks-unit.bin"
            self.assertTrue(capture.exists())
            header, spans, truncated = tasks.read_capture(capture)
            self.assertEqual(len(spans), 1 + 1 + 2)
            self.assertFalse(truncated)

    def test_two_passes_stop_the_plan_when_the_memory_changes(self) -> None:
        camera, usb = _camera(memory_regions=_regions())
        camera.camera_mock.tear_on_read_call = 2  # the repeated read of the pointer differs
        argv = ["tasks", "--json", "--approve-tasks", "--passes", "2", "--label", "unit"]
        with tempfile.TemporaryDirectory() as tmp:
            code, report, _ = self._run_tasks(argv, usb, Path(tmp))
            self.assertEqual(code, 2)
            self.assertIn("memory changed between consecutive reads", report["error"])
            self.assertEqual(report["contexts"], [])
            # A change between 2 reads is not a link error: the 2 sessions close cleanly.
            self.assertEqual(
                (report["maintenance_session"], report["standard_session"]),
                ("close_acknowledged", "close_acknowledged"),
            )

    def test_the_mode_needs_the_approval_and_refuses_bad_input_before_usb(self) -> None:
        camera, usb = _camera(memory_regions=_regions())
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(SystemExit):
                live.main(["tasks", "--json"], usb=usb)
            for bad in ("8", "100", "4104"):
                code, _, err = _run(
                    ["tasks", "--json", "--approve-tasks", "--stack-bytes", bad, "--label", "unit"], usb
                )
                self.assertEqual(code, 2)
                self.assertIn("stack bytes", err)
            code, _, err = _run(
                ["tasks", "--json", "--approve-tasks", "--label", "bad label", "--out", str(Path(tmp) / "x.bin")],
                usb,
            )
            self.assertEqual(code, 2)
            self.assertIn("invalid label", err)
            self.assertEqual(usb.calls, [])

    def test_a_used_capture_name_is_refused_before_usb(self) -> None:
        camera, usb = _camera(memory_regions=_regions())
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            argv = ["tasks", "--json", "--approve-tasks", "--label", "unit"]
            self.assertEqual(self._run_tasks(argv, usb, root)[0], 0)
            calls_after_the_read = list(usb.calls)
            self.assertEqual([name for name, _ in calls_after_the_read], ["find", "claim", "release"])
            code, _, err = self._run_tasks(argv, usb, root)
            self.assertEqual(code, 2)
            self.assertIn("exists", err)
            self.assertEqual(usb.calls, calls_after_the_read)

    def test_wait_helpers_retry_the_claim_and_give_up_after_the_time(self) -> None:
        attempts: list[int] = []

        def opener(_usb: object, **_kwargs: object) -> str:
            attempts.append(1)
            if len(attempts) < 3:
                raise proto.TransportError("the camera is held")
            return "transport"

        seconds = iter(range(0, 100))  # each call to monotonic is one second later
        with mock.patch.object(live.time, "monotonic", side_effect=lambda: float(next(seconds))), \
                mock.patch.object(live.time, "sleep") as sleep:
            self.assertEqual(live.open_transport_with_wait(opener, object(), wait_s=30.0), "transport")
        self.assertEqual((len(attempts), sleep.call_count), (3, 2))

        attempts.clear()
        seconds = iter(range(0, 100))
        with mock.patch.object(live.time, "monotonic", side_effect=lambda: float(next(seconds))), \
                mock.patch.object(live.time, "sleep"), self.assertRaises(proto.TransportError):
            live.open_transport_with_wait(opener, object(), wait_s=2.0)
        self.assertEqual(len(attempts), 2)

    def test_the_wait_options_see_the_camera_leave_and_then_claim_it(self) -> None:
        camera, usb = _camera(memory_regions=_regions())
        findings: list[list] = [[camera], [], [camera]]  # present, absent, back
        looks: list[int] = []

        def fake_find(**_: object) -> list:
            looks.append(1)  # USB enumeration only: no interface claim, no command
            return findings.pop(0) if len(findings) > 1 else findings[0]

        usb.core.find = fake_find
        seconds = iter(range(0, 1000))
        argv = [
            "tasks", "--json", "--approve-tasks", "--label", "unit",
            "--wait-for-replug", "--wait-for-camera", "30",
        ]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with mock.patch.object(live.time, "monotonic", side_effect=lambda: float(next(seconds))), \
                    mock.patch.object(live.time, "sleep"):
                code, report, _ = self._run_tasks(argv, usb, root)
            self.assertEqual(code, 0)
            self.assertEqual(report["error"], "")
            self.assertEqual((report["wait_for_camera_s"], report["wait_for_replug"]), (30.0, True))
            # The tool looks 2 times, then it claims. It sends nothing before the claim.
            self.assertEqual(len(looks), 3)
            self.assertEqual([name for name, _ in usb.calls], ["claim", "release"])
            self.assertTrue((root / "tasks-unit.bin").exists())

    def test_the_wait_options_stop_when_the_camera_stays(self) -> None:
        camera, usb = _camera(memory_regions=_regions())
        looks: list[int] = []
        real_find = usb.core.find

        def counting_find(**kwargs: object) -> list:
            looks.append(1)
            return real_find(**kwargs)

        usb.core.find = counting_find
        seconds = iter(range(0, 1000))
        argv = [
            "tasks", "--json", "--approve-tasks", "--label", "unit",
            "--wait-for-replug", "--wait-for-camera", "5",
        ]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with mock.patch.object(live.time, "monotonic", side_effect=lambda: float(next(seconds))), \
                    mock.patch.object(live.time, "sleep"):
                code, _, err = self._run_tasks(argv, usb, root)
            self.assertEqual(code, 2)
            self.assertIn("no cable replug", err)
            self.assertEqual(len(looks), 5)  # one look for each second of the wait
            self.assertEqual(set(usb.calls), {("find", proto.NIKON_USB_VID)})  # no claim, no command
            self.assertEqual(list(root.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
