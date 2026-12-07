#!/usr/bin/env python3
"""Task tables of the C 2.00 firmware: read plan, parser, and capture container.

This module is pure. It has no USB code and no QEMU code. Two tools use the same
parser `collect`:

- `tools/zr_usb_live.py`, mode `tasks`, gives it a `read(address, length)`
  function over the service link of the camera. The mode `decode-tasks` reads a
  capture back, with no camera.
- `tools/zr_video_record.py`, function `dump_task_table`, gives it a read
  function of the emulator.

What the module reads:

1. The first entry of a pointer table at `0xA0592E628` (8 bytes). In the
   emulator the entry is `0xA0592CC28`.
2. The region behind that entry, `TASK_REGION_BYTES` bytes (61,440). The region
   holds the tables of the task system of the firmware: attribute tables, a
   pointer table, and tables with saved contexts.
3. The start of the stack of each saved context.

A saved context is a pair of 8-byte words at one 8-byte offset of the region: a
saved stack pointer inside the work memory (a multiple of 8), then an address of
continuation inside the code (a multiple of 4). This is a heuristic. The emulator
receipt `lv4/r01` (2026-12-05) supports it: 186 such pairs, 151 of them in one
table with a stride of 24 bytes, and no pair that is clearly not a context.

History of the model:

- A model with a stride of 120 bytes showed 30 "tasks" (`d1`, `d2`, `lv3`). LV4
  shows that those are each fifth record of a table with a stride of 24 bytes.
  The "tags" of that model are words on stacks. They are not proved task names.
- A model with a pointer table and blocks of 72 bytes gave 0 tasks in 17 dumps
  (`d3`, `b61v2`).

Not proved: the meaning of each table in the region, and the limits of the stack
of a task. The plan reads a fixed number of bytes from each saved stack pointer
up. It merges spans that overlap.

Every span must be inside the work memory `WORK_LOW..WORK_HIGH`. The plan checks
a span before it goes out. A span that fails a check is not read.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import struct
from typing import Any, Callable

TASK_REGION_PTR_ADDR = 0xA0592E628  # the first entry of a pointer table: it gives the base of the region
TASK_REGION_STRIDE = 0x78
TASK_REGION_SLOTS = 512
TASK_REGION_BYTES = TASK_REGION_SLOTS * TASK_REGION_STRIDE
CODE_LOW = 0x40160000
CODE_HIGH = 0x41860000

# The "normal" work memory of the camera (range table at 0xA058EBBE0). The task
# tables and the stacks are in it. A read stays inside it.
WORK_LOW = 0xA02808000
WORK_HIGH = 0xA1A600000

STACK_BYTES_DEFAULT = 1024
STACK_BYTES_MAX = 4096
STACK_BYTES_MIN = 64
MAX_CODE_WORDS = 24
# A stop for one read plan. The plan ends before this number of bytes.
MAX_TOTAL_BYTES = 3 * 1024 * 1024
# A stop for one read plan. The emulator shows 186 contexts. More pairs than this
# number in the region mean that the region is not what the emulator shows.
MAX_CONTEXTS = 1024
CAPTURE_MAGIC = b"ZRTASKS1"


class TaskReadStop(RuntimeError):
    """The read plan stopped by its own rule. This is a stop, not a link error."""


def check_stack_bytes(value: object) -> int:
    """Return `value` when it is a valid number of stack bytes. Else raise ValueError."""
    if type(value) is not int or not STACK_BYTES_MIN <= value <= STACK_BYTES_MAX:
        raise ValueError(
            f"stack bytes must be {STACK_BYTES_MIN}..{STACK_BYTES_MAX}, in steps of 8"
        )
    if value % 8:
        raise ValueError(
            f"stack bytes must be {STACK_BYTES_MIN}..{STACK_BYTES_MAX}, in steps of 8"
        )
    return value


def in_work(address: int, length: int) -> bool:
    """True when [address, address + length) is inside the work memory."""
    return WORK_LOW <= address and address + length <= WORK_HIGH


def is_context(sp: int, pc: int) -> bool:
    """True when a pair of words looks like a saved context."""
    return (
        in_work(sp, 8)
        and sp % 8 == 0
        and pc % 4 == 0
        and CODE_LOW <= pc < CODE_HIGH
    )


def find_contexts(region: bytes, base: int) -> list[dict[str, Any]]:
    """All pairs of words in `region` that look like a saved context, in address order."""
    found: list[dict[str, Any]] = []
    for offset in range(0, len(region) - 15, 8):
        sp, pc = struct.unpack_from("<QQ", region, offset)
        if is_context(sp, pc):
            found.append(
                {"address": hex(base + offset), "saved_sp": hex(sp), "resume_pc": hex(pc)}
            )
    return found


def merged_stack_spans(pointers: list[int], stack_bytes: int) -> list[tuple[int, int]]:
    """The stack spans of the saved stack pointers, in address order. Overlapping spans are one span."""
    spans: list[list[int]] = []
    for sp in sorted(set(pointers)):
        start = sp & ~7
        end = min(sp + stack_bytes, WORK_HIGH) & ~7
        if end <= start:
            continue
        if spans and start <= spans[-1][1]:
            spans[-1][1] = max(spans[-1][1], end)
        else:
            spans.append([start, end])
    return [(start, end) for start, end in spans]


def code_words(stack: bytes) -> list[str]:
    """Words of a stack that look like code addresses. At most `MAX_CODE_WORDS`."""
    found: list[str] = []
    for offset in range(0, len(stack) - 7, 8):
        value = struct.unpack_from("<Q", stack, offset)[0]
        if CODE_LOW <= value < CODE_HIGH and value % 4 == 0:
            found.append(hex(value))
            if len(found) >= MAX_CODE_WORDS:
                break
    return found


def collect(
    read: Callable[[int, int], bytes],
    *,
    stack_bytes: int,
    report: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Read the task tables and the stacks through `read(address, length) -> bytes`.

    The function fills `report` as the read goes on. So a caller keeps the rows
    that came before an error. When `report` is None, the function makes a dict.
    """
    check_stack_bytes(stack_bytes)
    out = report if report is not None else {}
    out.update(
        region_pointer_address=hex(TASK_REGION_PTR_ADDR),
        region_base=None,
        region_bytes=TASK_REGION_BYTES,
        stack_bytes=stack_bytes,
        work_window={"start": hex(WORK_LOW), "end": hex(WORK_HIGH)},
        bytes_planned=0,
        context_count=0,
        contexts=[],
        stacks=[],
    )
    used = 0

    def take(address: int, length: int) -> bytes:
        nonlocal used
        if used + length > MAX_TOTAL_BYTES:
            raise TaskReadStop(
                f"byte limit: the plan would read more than {MAX_TOTAL_BYTES} bytes"
            )
        if not in_work(address, length) or length % 8:
            raise PermissionError(f"span 0x{address:x} +{length} is outside the plan")
        data = read(address, length)
        used += length
        out["bytes_planned"] = used
        return data

    try:
        base = struct.unpack("<Q", take(TASK_REGION_PTR_ADDR, 8))[0]
        out["region_base"] = hex(base)
        if not in_work(base, TASK_REGION_BYTES):
            raise TaskReadStop(f"stop: the task region at 0x{base:x} is outside the work memory")
        region = take(base, TASK_REGION_BYTES)
        contexts = find_contexts(region, base)
        if len(contexts) > MAX_CONTEXTS:
            raise TaskReadStop(
                f"stop: the region has {len(contexts)} saved contexts, more than {MAX_CONTEXTS}"
            )
        # The contexts go into the report before the stacks are read.
        out["contexts"] = contexts
        out["context_count"] = len(contexts)

        spans = merged_stack_spans([int(item["saved_sp"], 16) for item in contexts], stack_bytes)
        # The stacks go into the report one by one, as they come.
        stacks = out["stacks"]
        data_of_span: dict[int, bytes] = {}
        for start, end in spans:
            data = take(start, end - start)
            data_of_span[start] = data
            stacks.append({"address": hex(start), "length": end - start, "code_words": code_words(data)})

        for item in contexts:
            sp = int(item["saved_sp"], 16)
            for stack in stacks:
                start = int(stack["address"], 16)
                if start <= sp < start + stack["length"]:
                    item["stack"] = stack["address"]
                    item["stack_code_words"] = code_words(data_of_span[start][sp - start :])
                    break
    except TaskReadStop as exc:
        out["stopped"] = str(exc)
    return out


class CaptureWriter:
    """Write the raw spans of one read to a new file. One flush for each span.

    File format: the magic (8 bytes), the length of the header (u32), the header
    (JSON), then records. One record is the address (u64), the length (u32), 0
    (u32), and the bytes. A file keeps the spans that came before an error.
    """

    def __init__(self, path: Path, header: dict[str, Any]) -> None:
        self._handle = open(path, "xb")
        self.spans = 0
        blob = json.dumps(header, sort_keys=True).encode("ascii")
        self._handle.write(CAPTURE_MAGIC + struct.pack("<I", len(blob)) + blob)
        self._handle.flush()

    def record(self, address: int, data: bytes) -> None:
        self._handle.write(struct.pack("<QII", address, len(data), 0) + data)
        self._handle.flush()
        self.spans += 1

    def close(self) -> None:
        self._handle.close()

    def __enter__(self) -> "CaptureWriter":
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()


class CaptureMemory:
    """The spans of one capture as a `read(address, length)` function."""

    def __init__(self, spans: list[tuple[int, bytes]]) -> None:
        self._spans = list(spans)

    def read(self, address: int, length: int) -> bytes:
        for start, data in self._spans:
            if start <= address and address + length <= start + len(data):
                offset = address - start
                return data[offset : offset + length]
        raise KeyError(f"span 0x{address:x} +{length} is not in the capture")


def read_capture(path: Path) -> tuple[dict[str, Any], list[tuple[int, bytes]], bool]:
    """Return (header, spans, truncated) of a capture file.

    `truncated` is True when the last record is not complete. The spans before it
    are kept.
    """
    blob = path.read_bytes()
    if blob[: len(CAPTURE_MAGIC)] != CAPTURE_MAGIC or len(blob) < 12:
        raise ValueError("not a task capture file")
    (header_length,) = struct.unpack_from("<I", blob, 8)
    if 12 + header_length > len(blob):
        raise ValueError("task capture header is not complete")
    header = json.loads(blob[12 : 12 + header_length].decode("ascii"))
    spans: list[tuple[int, bytes]] = []
    position = 12 + header_length
    truncated = False
    while position < len(blob):
        if position + 16 > len(blob):
            truncated = True
            break
        address, length, _reserved = struct.unpack_from("<QII", blob, position)
        if position + 16 + length > len(blob):
            truncated = True
            break
        spans.append((address, blob[position + 16 : position + 16 + length]))
        position += 16 + length
    return header, spans, truncated


def decode_capture(path: Path) -> dict[str, Any]:
    """Parse a capture file with the plan parameters in its header. No camera."""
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
