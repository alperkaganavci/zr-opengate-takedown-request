"""Thread table of the C 2.00 kernel: the state, the wait object and the stack of each thread.

Read only. The function `collect` reads through a `read(address, length) -> bytes`
function and returns a report with addresses and decoded fields. The report has no
raw bytes.

Evidence (Ghidra headless on the kernel code and on the object layer of
`eg2210_0200i0.b`, 2026-12-05; the first fields were confirmed in the emulator):

Kernel:

- `0xA0590D000` is the pointer table of the tasks. Entry `id - 1` gives the address
  of the control block of the thread `id`. The function that makes a task is `0x4018507C`.
  The word at `0xA02D369D8` gives the number of slots.
- A control block has `0x78` bytes (the trace code of the kernel divides by 120): next
  `+0`, prev `+8`, task block `+0x10`, state (one byte) `+0x18`, base priority `+0x19`,
  current priority `+0x1A`, flags `+0x1B`, word `+0x1C`, three bytes at `+0x20` (the
  meaning is not confirmed), saved stack pointer `+0x28`, resume address `+0x30`,
  result of the wait `+0x3C`, wake function `+0x48`, timer link `+0x50`, wait object
  `+0x58`, data `+0x60`, `+0x64` and `+0x68` (functions `0x4018507C`, `0x40189840`,
  `0x401887CC`, `0x40187B18` and `0x4017BB8C`).
- A task block has `0x48` bytes: the attributes at `+0`, the pointer of the object of
  the object layer at `+8`, the entry address at `+0x10`, the priority at `+0x18`, the
  size of the stack at `+0x20`, and the start of the stack at `+0x28`. Evidence: the
  function `0x40184238` makes the first stack pointer as the sum of the words at
  `+0x28` and `+0x20`. The emulator dumps agree. A block with the attributes
  `0xFFFFFFFF` is not in use (function `0x40183F48`). The decoder reads no stack for it.
- The object of a task keeps the entry function at `+8`, the kind at `+0x18`, and its
  name of 8 bytes at `+0x1D` (function `0x40F423E4`). The decoder reads the 32 bytes at
  `+8`, so it has the function and the name in one read.
- `0xA058F1DE8` is the table of the CPU structs. The word at index 0 of a CPU struct
  is the control block of the thread that runs on that CPU. Word 1 is the next thread
  (functions `0x40189840` and `0x401899FC`).
- A control block that is not in use is on the free list of the kernel. The head of
  that list is `0xA05AECC08` (function `0x40183F48` and `0x4018507C`).

The state byte, by the function that writes each value:

- `0x01` READY, in a ready list (`0x40184238`).
- `0x02` SLEEP (`0x40187B18`). `0x0A` DELAY (`0x40186DC4`, `0x40186F2C`).
- `0x12` receive from a data queue (`0x4017A1A8`).
- `0x22` wait on a semaphore (`0x401815E4`, `0x40181898`).
- `0x2A` receive from a data queue, with a time limit (`0x4017BB8C`, `0x4017C040`).
- `0x42` wait for a memory block of a pool (`0x4017CF00`, `0x4017D1C8`).
- `0x4A` wait on an object of class 7 (`0x4017E254`, `0x4017E334`).
- `0x52` wait for a mutex (`0x4017FD24`, `0x401801F8`).
- `0x04` SUSPEND (`0x4018846C`). `0x00`: none of these. The emulator dump of
  2026-12-05 has threads with `0x00` in the ready lists of the kernel.

A control block that is not in use has the state `0x00` and no saved stack pointer.
The decoder reports it as FREE. The emulator has 513 slots, and 200 of them are FREE
or have the state `0x00` with no name.

When a thread waits on an object, the pointer of the object is at `+0x58` and the
control block is a link of the wait list of that object (`0x401887CC`). The thread is
first in that list when its `prev` is the object.

Object layer:

- `0xA034E94C0` is the registry of the object layer (`0x40F419FC`, `0x40F41A58`).
  The entry of `id` in class `type` is at base + `type * 0x3010 + `id * 16`. Word 0 is
  the id, word 1 (`+8`) is the pointer of the object. The id is the id of the kernel
  object. A class of the object layer has one kernel class.
- The name of an object is 8 bytes. Tasks keep it at `+0x1D`, classes 5 and 6 at
  `+0x14`, class 7 at `+0x0C`, the other classes at `+4`.
- The blocks of a mutex are 40 bytes at `0xA059235E8`. The control block of the owner
  thread is at `+0x18` of the block (`0x4017FD24`). The decoder looks for the block of
  a wait object in each pointer table of the kernel. So it does not depend on the
  class that the state suggests.

The thread that runs has no mark in its control block. The CPU structs give it.
"""
from __future__ import annotations

import hashlib
import struct
from pathlib import Path
from typing import Any, Callable

from tools.zr_task_table import (
    CaptureMemory,
    TaskReadStop as ThreadReadStop,
    code_words,
    in_work,
    read_capture,
)

THREAD_PTR_TABLE = 0xA0590D000
THREAD_PTR_SLOTS_DEFAULT = 256
TABLE_SLOTS_MAX = 8192
CB_BYTES = 0x78
TASK_BYTES = 0x48
TASK_ATTR_UNUSED = 0xFFFFFFFF
STACK_BYTES_LIMIT = 16 * 1024 * 1024
FREE_TASK_HEAD = 0xA05AECC08
CPU_TABLE = 0xA058F1DE8
CPU_TABLE_ENTRIES = 4
CPU_STRUCT_BYTES = 0x10

# The word that gives the number of objects of each kernel class is in a block of 0x80 bytes.
LIMITS_ADDR = 0xA02D369D8
LIMITS_BYTES = 0x80
LIMIT_OFFSET = {0: 0x00, 1: 0x10, 2: 0x1C, 3: 0x40, 4: 0x58, 7: 0x64, 5: 0x70, 6: 0x7C}

# Class of the object layer -> pointer table of the kernel class.
KERNEL_TABLES = {0: 0xA0590D000, 1: 0xA05916408, 2: 0xA0591E008, 3: 0xA05922C48, 5: 0xA0592E628, 6: 0xA05931F28, 7: 0xA0592CB88}
MUTEX_BLOCKS = 0xA059235E8
MUTEX_STRIDE = 0x28
MUTEX_OWNER_BYTES = 0x20
MUTEX_OWNER_OFFSET = 0x18

REGISTRY_BASE = 0xA034E94C0
REGISTRY_TYPE_STRIDE = 0x3010
REGISTRY_ENTRY = 0x10
REGISTRY_ENTRIES = 0x300
OBJECT_NAME_BYTES = 8
OBJECT_NAME_OFFSETS = {0: 0x1D, 1: 4, 2: 4, 3: 4, 4: 4, 5: 0x14, 6: 0x14, 7: 0x0C}
# The 32 bytes of a task object at +8: the entry function, then the name at +0x15 of the block.
TASK_OBJECT_BLOCK = 0x08
TASK_OBJECT_BLOCK_BYTES = 0x20

WORK_LOW = 0xA02808000
WORK_HIGH = 0xA1A600000
STACK_BYTES_DEFAULT = 1024
STACK_BYTES_MAX = 4096
STACK_BYTES_MIN = 64
MAX_TOTAL_BYTES = 3 * 1024 * 1024
MAX_THREADS = TABLE_SLOTS_MAX

WORK_WINDOW = {"start": hex(WORK_LOW), "end": hex(WORK_HIGH)}

STATE_NAMES = {
    0x00: "NONE",
    0x01: "READY",
    0x02: "SLEEP",
    0x04: "SUSPEND",
    0x0A: "DELAY",
    0x12: "WRECV",
    0x22: "WSEM",
    0x2A: "WRECVT",
    0x42: "WPOOL",
    0x4A: "WTYPE7",
    0x52: "WMUTEX",
}
STATE_BITS = ((0x01, "READY"), (0x02, "WAIT"), (0x04, "SUSPEND"), (0x08, "LIMIT"), (0x10, "K1"), (0x20, "K2"), (0x40, "K4"))
# The state values that wait on a kernel object, and the class that the state suggests.
WAIT_CLASS = {0x12: 2, 0x22: 1, 0x2A: 2, 0x42: 3, 0x4A: 7, 0x52: 4}


def check_stack_bytes(value: object) -> int:
    value = int(value)
    if not STACK_BYTES_MIN <= value <= STACK_BYTES_MAX or value % 8:
        raise ValueError(f"stack bytes must be a multiple of 8 from {STACK_BYTES_MIN} to {STACK_BYTES_MAX}")
    return value


def state_name(state: int) -> str:
    if state in STATE_NAMES:
        return STATE_NAMES[state]
    names = [name for bit, name in STATE_BITS if state & bit]
    rest = state & ~sum(bit for bit, _name in STATE_BITS)
    if rest:
        names.append(f"UNK{rest:02x}")
    return "|".join(names) if names else f"UNK{state:02x}"


def _hex(value: int) -> str | None:
    return hex(value) if value else None


def _ptr(value: int) -> int | None:
    return value if in_work(value, 8) else None


def _name_block(offset: int) -> tuple[int, int]:
    """The aligned 16-byte block that holds the name of an object, and the place of the name in it."""
    return offset & ~0xF, offset & 0xF


def parse_cb(data: bytes, cb_address: int, thread_id: int) -> dict[str, Any]:
    """Decode one control block of a thread. `data` has `CB_BYTES` bytes."""
    state, prio_19, prio_1a, flags_1b = struct.unpack_from("<BBBB", data, 0x18)
    (word_1c,) = struct.unpack_from("<I", data, 0x1C)
    task_ptr, cpu_ptr = struct.unpack_from("<QQ", data, 0x10)
    sp, pc = struct.unpack_from("<QQ", data, 0x28)
    (result,) = struct.unpack_from("<i", data, 0x3C)
    (wake_fn,) = struct.unpack_from("<Q", data, 0x48)
    wait_object, data_60 = struct.unpack_from("<QQ", data, 0x58)
    data_64, data_68 = struct.unpack_from("<II", data, 0x64)
    nxt, prev = struct.unpack_from("<QQ", data, 0)
    sp_value = sp if in_work(sp, 8) and sp % 8 == 0 else 0
    free = FREE_TASK_HEAD in (nxt, prev) or (state == 0 and sp_value == 0)
    return {
        "id": thread_id,
        "cb": hex(cb_address),
        "state": state,
        "state_name": "FREE" if free else state_name(state),
        "free": free,
        "priority_19": prio_19,
        "priority_1a": prio_1a,
        "flags_1b": flags_1b,
        "word_1c": word_1c,
        "word_20": hex(cpu_ptr),
        "sp": _hex(sp_value),
        "pc": _hex(pc) if 0 < pc < 0x100000000 else None,
        "wake_fn": _hex(wake_fn) if 0 < wake_fn < 0x100000000 else None,
        "wait_result": result,
        "wait_object": _hex(wait_object),
        "wait_data_60": hex(data_60),
        "wait_data_64": hex(data_64),
        "wait_data_68": hex(data_68),
        "task_block": _hex(task_ptr),
        "next": _hex(nxt),
        "prev": _hex(prev),
    }


def parse_task_block(data: bytes) -> dict[str, Any]:
    """Decode the task block of a thread. `data` has `TASK_BYTES` bytes."""
    (attr,) = struct.unpack_from("<I", data, 0)
    obj, entry = struct.unpack_from("<QQ", data, 8)
    (priority,) = struct.unpack_from("<I", data, 0x18)
    size, area = struct.unpack_from("<QQ", data, 0x20)
    kind, mask = struct.unpack_from("<II", data, 0x40)
    return {
        "attr": hex(attr),
        "task_block_unused": attr == TASK_ATTR_UNUSED,
        "task_object": _hex(obj),
        "entry": hex(entry),
        "priority": priority,
        "stack_area": _hex(area),
        "stack_size": size,
        "kind": kind,
        "mask": hex(mask),
    }


def _read_limits(take: Callable[[int, int], bytes]) -> tuple[dict[int, int], bool]:
    """The number of objects of each kernel class. The result is empty when the block has no valid word."""
    data = take(LIMITS_ADDR, LIMITS_BYTES)
    limits: dict[int, int] = {}
    for class_type, offset in LIMIT_OFFSET.items():
        (count,) = struct.unpack_from("<I", data, offset)
        if 0 < count <= TABLE_SLOTS_MAX:
            limits[class_type] = count
    return limits, bool(limits)


def _read_cpus(take: Callable[[int, int], bytes]) -> list[dict[str, Any]]:
    """The CPU structs of the kernel. Word 0 is the thread that runs."""
    words = struct.unpack(f"<{CPU_TABLE_ENTRIES}Q", take(CPU_TABLE, CPU_TABLE_ENTRIES * 8))
    cpus: list[dict[str, Any]] = []
    for index, struct_ptr in enumerate(words):
        if not struct_ptr or not in_work(struct_ptr, CPU_STRUCT_BYTES):
            continue
        current, upcoming = struct.unpack("<QQ", take(struct_ptr, CPU_STRUCT_BYTES))
        cpus.append({"cpu": index, "struct": hex(struct_ptr), "current": _hex(current), "next": _hex(upcoming)})
    return cpus


def _object_name(take: Callable[[int, int], bytes], class_type: int, object_id: int) -> str | None:
    """The name of the object of the object layer that has the kernel id `object_id` in `class_type`."""
    if not 0 < object_id < REGISTRY_ENTRIES:
        return None
    entry_addr = REGISTRY_BASE + class_type * REGISTRY_TYPE_STRIDE + object_id * REGISTRY_ENTRY
    (registry_id, obj) = struct.unpack("<I4xQ", take(entry_addr, REGISTRY_ENTRY))
    if registry_id != object_id or not obj:
        return None
    offset = OBJECT_NAME_OFFSETS[class_type]
    block_addr, start = _name_block(offset)
    block_addr += obj
    if not in_work(block_addr, 16):
        return None
    block = take(block_addr, 16)
    return block[start : start + OBJECT_NAME_BYTES].split(b"\x00")[0].decode("ascii", "replace")


def collect(
    read: Callable[[int, int], bytes],
    *,
    stack_bytes: int,
    report: dict[str, Any] | None = None,
    raw: list[tuple[int, bytes]] | None = None,
) -> dict[str, Any]:
    """Read the thread table through `read(address, length) -> bytes`.

    The function fills `report` as the read goes on. So a caller keeps the rows that
    came before an error. When `report` is None, the function makes a dict. `raw`
    gets each span that the function reads (for the emulator).
    """
    check_stack_bytes(stack_bytes)
    out = report if report is not None else {}
    out.update(
        pointer_table=hex(THREAD_PTR_TABLE),
        registry=hex(REGISTRY_BASE),
        stack_bytes=stack_bytes,
        work_window=WORK_WINDOW,
        bytes_planned=0,
        thread_count=0,
        state_counts={},
        threads=[],
    )
    used = 0

    def take(address: int, length: int) -> bytes:
        nonlocal used
        if used + length > MAX_TOTAL_BYTES:
            raise ThreadReadStop(f"byte limit: the plan would read more than {MAX_TOTAL_BYTES} bytes")
        if not in_work(address, length) or length % 8:
            raise PermissionError(f"span 0x{address:x} +{length} is outside the plan")
        data = read(address, length)
        used += length
        out["bytes_planned"] = used
        if raw is not None:
            raw.append((address, data))
        return data

    limits: dict[int, int] = {}
    tables: dict[int, tuple[int, ...]] = {}
    names: dict[tuple[int, int], tuple[int, int | None, str | None]] = {}

    def optional(call: Callable[[], Any], default: Any) -> Any:
        """A helper table can be missing or refused. Then the report has no names from it."""
        try:
            return call()
        except (KeyError, PermissionError, OSError, ValueError):
            return default

    def find_object(pointer: int, class_type: int) -> tuple[int, int] | None:
        """The class and the id of a kernel object from the pointer of its block.

        The decoder reads the table of `class_type` first. When the pointer is not in
        that table, it reads the other tables.
        """
        if class_type == 4:
            if pointer < MUTEX_BLOCKS or (pointer - MUTEX_BLOCKS) % MUTEX_STRIDE:
                pass
            else:
                object_id = (pointer - MUTEX_BLOCKS) // MUTEX_STRIDE + 1
                if object_id <= limits.get(4, TABLE_SLOTS_MAX):
                    return 4, object_id
        order = [class_type] + [other for other in KERNEL_TABLES if other not in (class_type, 0)]
        for other in order:
            if other not in limits or other == 0:
                continue
            if other not in tables:
                table = optional(lambda: take(KERNEL_TABLES[other], limits[other] * 8), None)
                if table is None:
                    continue
                tables[other] = struct.unpack(f"<{limits[other]}Q", table)
            try:
                return other, tables[other].index(pointer) + 1
            except ValueError:
                continue
        return None

    try:
        limits, limits_ok = optional(lambda: _read_limits(take), ({}, False))
        slots = limits.get(0, THREAD_PTR_SLOTS_DEFAULT)
        pointers = struct.unpack(f"<{slots}Q", take(THREAD_PTR_TABLE, slots * 8))
        registry_base = REGISTRY_BASE  # class 0 holds the tasks
        registry = take(registry_base, REGISTRY_ENTRIES * REGISTRY_ENTRY)
        cpus = optional(lambda: _read_cpus(take), [])
        running = {cpu["current"] for cpu in cpus if cpu["current"]}
        threads = out["threads"]
        counts: dict[str, int] = {}
        id_of_cb: dict[str, int] = {}
        waits: list[dict[str, Any]] = []
        for index, cb_address in enumerate(pointers):
            if cb_address == 0:
                continue
            if len(threads) >= MAX_THREADS:
                raise ThreadReadStop(f"stop: more than {MAX_THREADS} threads")
            if not in_work(cb_address, CB_BYTES):
                raise ThreadReadStop(
                    f"stop: the control block 0x{cb_address:x} of thread {index + 1} is outside the work memory"
                )
            thread_id = index + 1
            # The thread goes into the report before its task block and stack are read.
            item = parse_cb(take(cb_address, CB_BYTES), cb_address, thread_id)
            threads.append(item)
            id_of_cb[item["cb"]] = thread_id
            out["thread_count"] = len(threads)
            counts[item["state_name"]] = counts.get(item["state_name"], 0) + 1
            out["state_counts"] = dict(sorted(counts.items()))
            item["running"] = item["cb"] in running
            if item["state"] in WAIT_CLASS and item["wait_object"]:
                waits.append(item)

            entry = registry[thread_id * REGISTRY_ENTRY : (thread_id + 1) * REGISTRY_ENTRY]
            (registry_id, obj) = (0, 0)
            if len(entry) == REGISTRY_ENTRY:
                (registry_id, obj) = struct.unpack("<I4xQ", entry)
            item["registry_id"] = registry_id
            item["registry_object"] = _hex(obj)
            object_addr = obj + TASK_OBJECT_BLOCK
            if obj and in_work(object_addr, TASK_OBJECT_BLOCK_BYTES):
                block = take(object_addr, TASK_OBJECT_BLOCK_BYTES)
                (func,) = struct.unpack_from("<Q", block, 0)
                item["func"] = _hex(func)
                start = OBJECT_NAME_OFFSETS[0] - TASK_OBJECT_BLOCK
                item["name"] = block[start : start + OBJECT_NAME_BYTES].split(b"\x00")[0].decode("ascii", "replace")

            task_ptr = int(item["task_block"], 16) if item["task_block"] else 0
            sp = int(item["sp"], 16) if item["sp"] else 0
            if not task_ptr or not in_work(task_ptr, TASK_BYTES):
                continue
            item.update(parse_task_block(take(task_ptr, TASK_BYTES)))
            area = int(item["stack_area"], 16) if item["stack_area"] else 0
            size = int(item["stack_size"])
            top = area + size
            if item["task_block_unused"] or not 0 < size <= STACK_BYTES_LIMIT or size % 8:
                continue
            if not sp or not area <= sp < top or not in_work(sp, 8):
                continue
            end = min(top, sp + stack_bytes)
            length = (end - sp) // 8 * 8
            if length:
                stack = take(sp, length)
                item["stack_read"] = length
                item["code_words"] = code_words(stack)

        # The wait objects: the id and the name of each one, and the owner of each mutex.
        out["limits"] = {str(key): value for key, value in sorted(limits.items())}
        out["limits_ok"] = limits_ok
        out["cpus"] = cpus
        for item in waits:
            class_type = WAIT_CLASS[item["state"]]
            pointer = int(item["wait_object"], 16)
            key = (class_type, pointer)
            if key not in names:
                found = find_object(pointer, class_type)
                found_class, object_id = found if found else (class_type, None)
                names[key] = (
                    found_class,
                    object_id,
                    optional(lambda: _object_name(take, found_class, object_id), None) if object_id else None,
                )
            found_class, object_id, name = names[key]
            item["wait_class"] = found_class
            item["wait_id"] = object_id
            item["wait_name"] = name
            if pointer and item["next"] == item["wait_object"] and item["prev"] == item["wait_object"]:
                item["wait_queue"] = "alone"
            elif item["prev"] == item["wait_object"]:
                item["wait_queue"] = "first"
            elif item["next"] == item["wait_object"]:
                item["wait_queue"] = "last"
            else:
                item["wait_queue"] = "middle"
            if found_class == 4 and pointer and in_work(pointer, MUTEX_OWNER_BYTES):
                block = optional(lambda: take(pointer, MUTEX_OWNER_BYTES), None)
                if block is not None:
                    (owner,) = struct.unpack_from("<Q", block, MUTEX_OWNER_OFFSET)
                    item["wait_owner"] = _hex(owner)
                    item["wait_owner_id"] = id_of_cb.get(item["wait_owner"] or "")
    except ThreadReadStop as exc:
        out["stopped"] = str(exc)
    return out


def decode_capture(path: Path) -> dict[str, Any]:
    """Parse a capture file of a thread read. The header holds the plan parameters. No camera."""
    header, spans, truncated = read_capture(path)
    report: dict[str, Any] = {}
    report["capture"] = {
        "path": str(path),
        "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "spans": len(spans),
        "truncated": truncated,
    }
    try:
        collect(
            CaptureMemory(spans).read,
            stack_bytes=int(header["stack_bytes"]),
            report=report,
        )
    except KeyError as exc:
        report["error"] = str(exc).strip("'")
    return report
