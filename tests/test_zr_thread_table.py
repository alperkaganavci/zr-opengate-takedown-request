"""Tests for the decoder of the thread table (kernel control blocks). No USB and no emulator."""
from __future__ import annotations

import json
from pathlib import Path
import struct
import tempfile
import unittest
from unittest import mock

from tests.test_zr_usb_live import READ_ONLY_WIRE_OPCODES, _camera, _run
from tools import usb_service_protocol as proto
from tools import zr_thread_table as tt
from tools import zr_usb_live as live

STACK = 0xA07020000  # the stack area of all test threads, 0x1000 bytes
MARKER = bytes(range(0x11, 0x19))  # 8 bytes of stack data that no report may print
CB_BASE = 0xA058F4F88  # the control block of thread 1; the stride is CB_BYTES
QUEUE_BLOCKS = 0xA05917C08  # data queues, 32 bytes each
FLAG_BLOCKS = 0xA0591F408  # event flags of class 5, 56 bytes each
CPU0 = 0xA058F1E08  # the struct of CPU 0
UNUSED_TASK = 0xA07010500  # a task block that is not in use
Q_OBJ = 0xA07050000  # the queue object of the object layer (name at +4)
F_OBJ = 0xA07050100  # the event flag object of the object layer (name at +0x14)
M_OBJ = 0xA07050200  # the mutex object of the object layer (name at +4)
QUEUE_ID, FLAG_ID, MUTEX_ID = 4, 2, 3
QUEUE = QUEUE_BLOCKS + (QUEUE_ID - 1) * 0x20
FLAG = FLAG_BLOCKS + (FLAG_ID - 1) * 0x38
MUTEX = tt.MUTEX_BLOCKS + (MUTEX_ID - 1) * tt.MUTEX_STRIDE


class Memory:
    """A sparse memory as a `read(address, length)` function. One span per `put`."""

    def __init__(self) -> None:
        self.spans: list[tuple[int, bytes]] = []
        self.reads: list[tuple[int, int]] = []

    def put(self, address: int, data: bytes) -> None:
        for index, (start, old) in enumerate(self.spans):
            if start <= address and address + len(data) <= start + len(old):
                merged = bytearray(old)
                merged[address - start : address - start + len(data)] = data
                self.spans[index] = (start, bytes(merged))
                return
        self.spans.append((address, data))

    def read(self, address: int, length: int) -> bytes:
        self.reads.append((address, length))
        for start, data in self.spans:
            if start <= address and address + length <= start + len(data):
                offset = address - start
                return data[offset : offset + length]
        raise KeyError(f"span 0x{address:x} +{length} is not in the memory")


def cb_of(thread_id: int) -> int:
    return CB_BASE + (thread_id - 1) * tt.CB_BYTES


def control_block(state: int, task: int, sp: int, *, wait_object: int = 0, result: int = 0, word_20: int = 0) -> bytes:
    """The control block of a thread that waits alone on `wait_object` when it has a WAIT state."""
    data = bytearray(tt.CB_BYTES)
    nxt = prev = 0
    if wait_object:
        nxt = prev = wait_object
    if not sp:
        sp = 0xA07020000  # a saved stack pointer, so that the block is not that of a FREE slot
    struct.pack_into("<QQ", data, 0, nxt, prev)
    struct.pack_into("<Q", data, 0x10, task)
    struct.pack_into("<BBBB", data, 0x18, state, 7, 7, 0)
    struct.pack_into("<Q", data, 0x20, word_20)
    struct.pack_into("<QQ", data, 0x28, sp, 0x401898CC)
    struct.pack_into("<i", data, 0x3C, result)
    struct.pack_into("<Q", data, 0x58, wait_object)
    struct.pack_into("<II", data, 0x64, 0x21, 0)
    return bytes(data)


def unused_task_block() -> bytes:
    data = bytearray(tt.TASK_BYTES)
    struct.pack_into("<I", data, 0, tt.TASK_ATTR_UNUSED)
    struct.pack_into("<QQ", data, 0x20, 0xA00FF00, 0xA07020000)  # a size that no real stack has
    return bytes(data)


def free_block(task: int) -> bytes:
    """A control block on the free list of the kernel: state 0, no stack, prev is the head of the list."""
    data = bytearray(tt.CB_BYTES)
    struct.pack_into("<QQ", data, 0, CB_BASE, tt.FREE_TASK_HEAD)
    struct.pack_into("<Q", data, 0x10, task)
    return bytes(data)


def task_block(obj: int) -> bytes:
    """Attributes, the object of the object layer, the entry of the kernel, the priority, the stack size, the stack start."""
    data = bytearray(tt.TASK_BYTES)
    struct.pack_into("<I", data, 0, 0x8000)
    struct.pack_into("<QQ", data, 8, obj, 0x40F424F8)
    struct.pack_into("<I", data, 0x18, 7)
    struct.pack_into("<QQ", data, 0x20, 0x1000, STACK)
    struct.pack_into("<II", data, 0x40, 1, 0xFFFFFFFF)
    return bytes(data)


def registry_entry(object_id: int, obj: int) -> bytes:
    return struct.pack("<I4xQ", object_id, obj)


def build_memory() -> Memory:
    """Threads 1 (READY, it runs on CPU 0), 2 (WFLAG), 3 (free), 4 (WMUTEX of thread 1) and 5 (WRECV)."""
    mem = Memory()
    task = [0xA07010000, 0xA07010100, 0xA07010200, 0xA07010300, 0xA07010400]
    obj = [0xA07030000, 0xA07030100, 0, 0xA07030300, 0xA07030400]
    limits = bytearray(tt.LIMITS_BYTES)
    struct.pack_into("<I", limits, tt.LIMIT_OFFSET[0], 7)
    struct.pack_into("<I", limits, tt.LIMIT_OFFSET[2], 8)
    struct.pack_into("<I", limits, tt.LIMIT_OFFSET[4], 8)
    struct.pack_into("<I", limits, tt.LIMIT_OFFSET[5], 4)
    mem.put(tt.LIMITS_ADDR, bytes(limits))
    mem.put(tt.THREAD_PTR_TABLE, bytes(tt.THREAD_PTR_SLOTS_DEFAULT * 8))  # the default size of the table
    mem.put(tt.THREAD_PTR_TABLE, struct.pack("<5Q", cb_of(1), cb_of(2), cb_of(3), cb_of(4), cb_of(5)))
    registry = bytearray(tt.REGISTRY_ENTRIES * tt.REGISTRY_ENTRY)
    for thread_id in (1, 2, 4, 5):
        registry[thread_id * tt.REGISTRY_ENTRY : (thread_id + 1) * tt.REGISTRY_ENTRY] = registry_entry(thread_id, obj[thread_id - 1])
    mem.put(tt.REGISTRY_BASE, bytes(registry))
    mem.put(tt.CPU_TABLE, struct.pack("<4Q", CPU0, 0, 0, 0))
    mem.put(CPU0, struct.pack("<QQ", cb_of(1), 0))
    mem.put(tt.KERNEL_TABLES[2], struct.pack("<8Q", *(QUEUE_BLOCKS + i * 0x20 for i in range(8))))
    mem.put(tt.KERNEL_TABLES[5], struct.pack("<4Q", *(FLAG_BLOCKS + i * 0x38 for i in range(4))))
    mutex = bytearray(tt.MUTEX_STRIDE)
    struct.pack_into("<Q", mutex, tt.MUTEX_OWNER_OFFSET, cb_of(1))
    mem.put(MUTEX, bytes(mutex))

    mem.put(cb_of(1), control_block(0x01, task[0], STACK + 0x800))
    mem.put(cb_of(2), control_block(0x12, task[1], STACK + 0x400, wait_object=FLAG))
    mem.put(cb_of(3), free_block(task[2]))
    mem.put(cb_of(4), control_block(0x52, task[3], STACK + 0x600, wait_object=MUTEX))
    mem.put(cb_of(5), control_block(0x2A, task[4], STACK + 0xFF0, wait_object=QUEUE))
    for index in range(5):
        mem.put(task[index], task_block(obj[index]))
    # Thread 6 has a control block with a saved context, but its task block is not in use.
    mem.put(tt.THREAD_PTR_TABLE, struct.pack("<6Q", cb_of(1), cb_of(2), cb_of(3), cb_of(4), cb_of(5), cb_of(6)))
    mem.put(cb_of(6), control_block(0x02, UNUSED_TASK, STACK + 0x200))
    # Thread 7: a slot that was never used (state 0, no stack pointer, no registry entry).
    mem.put(tt.THREAD_PTR_TABLE, struct.pack("<7Q", cb_of(1), cb_of(2), cb_of(3), cb_of(4), cb_of(5), cb_of(6), cb_of(7)))
    mem.put(cb_of(7), bytes(tt.CB_BYTES))
    mem.put(UNUSED_TASK, unused_task_block())
    mem.put(STACK, bytes(0x1000))  # the stack area is zero until a test puts words into it
    # Thread 1: one code address, one marker, one address that is not code.
    mem.put(STACK + 0x800, struct.pack("<QQQ", 0x40F12340, int.from_bytes(MARKER, "little"), STACK + 0x10))
    mem.put(STACK + 0x400, struct.pack("<QQ", 0x4017BBE0, 0x40F424F8))
    mem.put(STACK + 0xFF0, struct.pack("<Q", 0x40E00308))

    # The names. A task keeps its name at +0x1D, a queue and a mutex at +4, an event flag at +0x14.
    for thread_id, name in ((1, b"PIPLN_00"), (2, b"UI\x00EV\x00"), (4, b"LIVEVIEW"), (5, b"DISPVDSR")):
        # object + 8: the function. + 0x10: the stack size. + 0x18: the kind. + 0x1D: the name.
        block = struct.pack("<QQIB", 0x40F24F8 + thread_id, 0x1000, 1, 0) + name.ljust(8, b"\x00")[:8] + bytes(3)
        mem.put(obj[thread_id - 1] + tt.TASK_OBJECT_BLOCK, block)
    mem.put(Q_OBJ, bytes(4) + b"UIBOX\x00\x00\x00" + bytes(8))
    mem.put(F_OBJ + 0x10, bytes(4) + b"SYNC_A\x00\x00" + bytes(4))
    mem.put(M_OBJ, bytes(4) + b"LVLOCK\x00\x00" + bytes(8))

    # The registry of the other classes: the object of each id.
    for class_type, entries in ((2, (QUEUE_ID, Q_OBJ)), (4, (MUTEX_ID, M_OBJ)), (5, (FLAG_ID, F_OBJ))):
        base = tt.REGISTRY_BASE + class_type * tt.REGISTRY_TYPE_STRIDE
        table = bytearray(tt.REGISTRY_ENTRIES * tt.REGISTRY_ENTRY)
        table[entries[0] * tt.REGISTRY_ENTRY : (entries[0] + 1) * tt.REGISTRY_ENTRY] = registry_entry(entries[0], entries[1])
        mem.put(base, bytes(table))
    return mem


def thread(report: dict, thread_id: int) -> dict:
    return next(item for item in report["threads"] if item["id"] == thread_id)


class ThreadTableTests(unittest.TestCase):
    def test_reads_the_threads_with_names_stacks_and_wait_objects(self) -> None:
        report = tt.collect(build_memory().read, stack_bytes=256)
        self.assertNotIn("stopped", report)
        self.assertEqual(report["thread_count"], 7)
        self.assertEqual([item["id"] for item in report["threads"]], [1, 2, 3, 4, 5, 6, 7])
        self.assertEqual(report["state_counts"], {"FREE": 2, "READY": 1, "SLEEP": 1, "WMUTEX": 1, "WRECV": 1, "WRECVT": 1})
        self.assertEqual(report["limits"], {"0": 7, "2": 8, "4": 8, "5": 4})
        seven = thread(report, 7)
        self.assertEqual((seven["state_name"], seven["free"], seven.get("name")), ("FREE", True, None))
        six = thread(report, 6)
        self.assertTrue(six["task_block_unused"])
        self.assertEqual(six["sp"], hex(STACK + 0x200))
        self.assertNotIn("stack_read", six)  # no stack read from a task block that is not in use
        self.assertTrue(report["limits_ok"])
        self.assertEqual(report["cpus"][0]["cpu"], 0)
        one = thread(report, 1)
        self.assertEqual(one["name"], "PIPLN_00")
        self.assertTrue(one["running"])
        self.assertEqual(one["pc"], "0x401898cc")
        self.assertEqual(one["func"], hex(0x40F24F9))  # the entry function of the thread, from its object
        self.assertEqual(one["entry"], "0x40f424f8")  # the entry of the kernel (the trampoline of the object layer)
        self.assertEqual(one["task_object"], hex(0xA07030000))
        self.assertEqual(one["stack_area"], hex(STACK))
        self.assertEqual(one["stack_size"], 0x1000)
        self.assertEqual(one["code_words"], ["0x40f12340"])
        self.assertEqual(one["stack_read"], 256)
        two = thread(report, 2)
        self.assertEqual(two["name"], "UI")
        self.assertFalse(two["running"])
        # The state 0x12 suggests class 2, but the block of the object is in the table of class 5.
        self.assertEqual((two["wait_class"], two["wait_id"], two["wait_name"]), (5, FLAG_ID, "SYNC_A"))
        self.assertEqual(two["wait_queue"], "alone")
        self.assertEqual(two["code_words"], ["0x4017bbe0", "0x40f424f8"])
        three = thread(report, 3)
        self.assertEqual(three["state_name"], "FREE")
        self.assertTrue(three["free"])
        self.assertNotIn("name", three)
        self.assertNotIn("stack_read", three)
        self.assertNotIn("wait_class", three)  # a free block is not a thread that waits
        four = thread(report, 4)
        self.assertEqual(four["name"], "LIVEVIEW")
        self.assertEqual((four["wait_id"], four["wait_name"]), (MUTEX_ID, "LVLOCK"))
        self.assertEqual(four["wait_owner_id"], 1)
        self.assertEqual(four["wait_owner"], hex(cb_of(1)))
        five = thread(report, 5)
        self.assertEqual((five["wait_class"], five["wait_id"], five["wait_name"]), (2, QUEUE_ID, "UIBOX"))

    def test_stack_stops_at_the_top_of_the_stack(self) -> None:
        report = tt.collect(build_memory().read, stack_bytes=4096)
        self.assertEqual(thread(report, 5)["stack_read"], 16)
        self.assertEqual(thread(report, 1)["stack_read"], 0x800)

    def test_every_read_is_inside_the_work_memory_and_a_multiple_of_8(self) -> None:
        mem = build_memory()
        tt.collect(mem.read, stack_bytes=64)
        self.assertTrue(mem.reads)
        for address, length in mem.reads:
            self.assertTrue(tt.in_work(address, length), (hex(address), length))
            self.assertEqual(length % 8, 0)

    def test_report_holds_no_stack_bytes(self) -> None:
        report = tt.collect(build_memory().read, stack_bytes=256)
        blob = json.dumps(report)
        self.assertNotIn(MARKER.hex(), blob)
        self.assertNotIn(MARKER[::-1].hex(), blob)

    def test_raw_gets_each_span_for_the_emulator(self) -> None:
        raw: list[tuple[int, bytes]] = []
        tt.collect(build_memory().read, stack_bytes=64, raw=raw)
        self.assertEqual(raw[0][0], tt.LIMITS_ADDR)
        self.assertTrue(all(tt.in_work(address, len(data)) for address, data in raw))
        self.assertTrue(any(MARKER in data for _address, data in raw))

    def test_stop_when_a_control_block_is_outside_the_work_memory(self) -> None:
        mem = build_memory()
        mem.put(tt.THREAD_PTR_TABLE, struct.pack("<7Q", cb_of(1), cb_of(2), cb_of(3), cb_of(4), 0x1000, 0, 0))
        report = tt.collect(mem.read, stack_bytes=64)
        self.assertIn("outside the work memory", report["stopped"])
        self.assertEqual(report["thread_count"], 4)  # the threads before the error are kept

    def test_byte_limit_stops_the_read(self) -> None:
        with mock.patch.object(tt, "MAX_TOTAL_BYTES", 4096):
            report = tt.collect(build_memory().read, stack_bytes=64)
        self.assertIn("byte limit", report["stopped"])

    def test_no_limit_block_gives_the_default_slots_and_no_wait_names(self) -> None:
        mem = build_memory()
        mem.put(tt.LIMITS_ADDR, bytes(tt.LIMITS_BYTES))
        report = tt.collect(mem.read, stack_bytes=64)
        self.assertNotIn("stopped", report)
        self.assertFalse(report["limits_ok"])
        self.assertEqual(report["thread_count"], 7)  # the table has its default size of 256 slots
        self.assertIsNone(thread(report, 2)["wait_name"])

    def test_an_object_pointer_outside_the_work_memory_gives_no_name(self) -> None:
        mem = build_memory()
        base = tt.REGISTRY_BASE + 2 * tt.REGISTRY_TYPE_STRIDE
        mem.put(base + QUEUE_ID * tt.REGISTRY_ENTRY, struct.pack("<I4xQ", QUEUE_ID, 0x10))
        report = tt.collect(mem.read, stack_bytes=64)
        self.assertNotIn("stopped", report)
        self.assertEqual(thread(report, 5)["wait_id"], QUEUE_ID)
        self.assertIsNone(thread(report, 5)["wait_name"])

    def test_an_unknown_registry_entry_does_not_stop_the_read(self) -> None:
        mem = build_memory()
        mem.put(tt.REGISTRY_BASE, bytes(tt.REGISTRY_ENTRIES * tt.REGISTRY_ENTRY))
        report = tt.collect(mem.read, stack_bytes=64)
        self.assertNotIn("stopped", report)
        self.assertEqual(report["thread_count"], 7)
        self.assertNotIn("name", thread(report, 1))

    def test_a_wait_object_that_is_in_no_table_gives_no_id(self) -> None:
        mem = build_memory()
        mem.put(cb_of(2), control_block(0x12, 0xA07010100, STACK + 0x400, wait_object=0xA07060000))
        mem.put(tt.KERNEL_TABLES[1], struct.pack("<8Q", *(0xA05916000 + i * 0x30 for i in range(8))))  # read, no hit
        report = tt.collect(mem.read, stack_bytes=64)
        self.assertNotIn("stopped", report)
        self.assertIsNone(thread(report, 2)["wait_id"])
        self.assertIsNone(thread(report, 2)["wait_name"])

    def test_state_names(self) -> None:
        self.assertEqual(tt.state_name(0), "NONE")
        self.assertEqual(tt.state_name(0x01), "READY")
        self.assertEqual(tt.state_name(0x0A), "DELAY")
        self.assertEqual(tt.state_name(0x12), "WRECV")
        self.assertEqual(tt.state_name(0x2A), "WRECVT")
        self.assertEqual(tt.state_name(0x52), "WMUTEX")
        self.assertEqual(tt.state_name(0x80), "UNK80")
        self.assertEqual(tt.state_name(0x83), "READY|WAIT|UNK80")

    def test_stack_bytes_limits(self) -> None:
        self.assertEqual(tt.check_stack_bytes(64), 64)
        self.assertEqual(tt.check_stack_bytes(4096), 4096)
        for bad in (0, 100, 4104, 63):
            with self.assertRaises(ValueError):
                tt.check_stack_bytes(bad)


def planned_spans(stack_bytes: int) -> list[tuple[int, int]]:
    """The spans that the plan reads, in order, for the synthetic memory."""
    mem = build_memory()
    tt.collect(mem.read, stack_bytes=stack_bytes)
    return mem.reads


class ThreadsModeTests(unittest.TestCase):
    def _run_mode(self, argv: list[str], usb, root: Path) -> tuple[int, dict, str]:
        with mock.patch.object(live, "CAPTURES_DIR", root):
            return _run(argv, usb)

    def test_threads_mode_reads_in_one_session_and_writes_a_capture(self) -> None:
        camera, usb = _camera(memory_regions=dict(build_memory().spans))
        argv = ["threads", "--json", "--approve-threads", "--stack-bytes", "64", "--label", "unit"]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            code, report, _ = self._run_mode(argv, usb, root)
            self.assertEqual(code, 0)
            self.assertEqual(report["error"], "")
            self.assertEqual(report["thread_count"], 7)
            self.assertEqual(report["window"]["label"], live.THREADS_WINDOW_LABEL)
            self.assertEqual(
                (report["maintenance_session"], report["standard_session"]),
                ("close_acknowledged", "close_acknowledged"),
            )
            self.assertIs(report["atomic_snapshot"], False)
            self.assertEqual(thread(report, 1)["name"], "PIPLN_00")
            self.assertEqual(thread(report, 4)["wait_owner_id"], 1)

            sent = [proto.decode_container(raw) for _addr, raw in camera.written]
            self.assertTrue({command.code for command in sent} <= READ_ONLY_WIRE_OPCODES)
            self.assertNotIn(proto.VENDOR_WRITE_FORBIDDEN, {command.code for command in sent})
            reads = [command for command in sent if command.code == proto.VENDOR_READ]
            self.assertTrue(all(command.params[0] == proto.SUB_READ_MEMORY for command in reads))
            on_the_wire = [
                (command.params[1] | (command.params[2] << 32), command.params[3]) for command in reads
            ]
            expected: list[tuple[int, int]] = []
            for address, length in planned_spans(64):
                offset = 0
                while offset < length:
                    step = min(proto.MAX_READ_CHUNK, length - offset)
                    expected.append((address + offset, step))
                    offset += step
            self.assertEqual(on_the_wire, expected)  # the plan and nothing else
            self.assertTrue(all(tt.WORK_LOW <= a and a + n <= tt.WORK_HIGH for a, n in on_the_wire))

            capture = root / "threads-unit.bin"
            receipt = json.loads(capture.with_name(capture.name + ".receipt.json").read_text())
            self.assertEqual(receipt, report)
            self.assertIn(MARKER, capture.read_bytes())
            text = json.dumps(report)
            self.assertNotIn(MARKER.hex(), text)
            self.assertNotIn(MARKER[::-1].hex(), text)
            self.assertEqual(camera.released, 1)

            # The offline mode reads the capture back and needs no USB package.
            with mock.patch.object(live, "_load_usb", side_effect=AssertionError("no USB here")):
                decode_code, decoded, _ = _run(["decode-threads", "--json", "--capture", str(capture)], None)
            self.assertEqual(decode_code, 0)
            self.assertEqual(decoded["threads"], report["threads"])
            self.assertEqual(decoded["cpus"], report["cpus"])
            self.assertEqual(decoded["capture"]["truncated"], False)

    def test_the_mode_needs_the_approval_and_refuses_bad_input_before_usb(self) -> None:
        camera, usb = _camera(memory_regions=dict(build_memory().spans))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with self.assertRaises(SystemExit):  # argparse refuses the missing approval
                live.main(["threads", "--json", "--label", "unit"], usb=usb)
            for bad in ("100", "4104"):
                code, _report, err = self._run_mode(
                    ["threads", "--json", "--approve-threads", "--stack-bytes", bad, "--label", "unit"], usb, root
                )
                self.assertEqual(code, 2)
                self.assertIn("stack bytes", err)
            code, _report, err = self._run_mode(
                ["threads", "--json", "--approve-threads", "--label", "bad label", "--out", str(root / "x.bin")],
                usb,
                root,
            )
            self.assertEqual(code, 2)
            self.assertIn("invalid label", err)
            self.assertEqual(usb.calls, [])

    def test_decode_threads_rejects_a_foreign_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "foreign.bin"
            path.write_bytes(b"not a capture file")
            code, _report, _err = _run(["decode-threads", "--json", "--capture", str(path)], None)
            self.assertEqual(code, 2)


if __name__ == "__main__":
    unittest.main()
