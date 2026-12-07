#!/usr/bin/env python3
"""C 2.00 RAM-only injector plan builder: F033 write plan for the open-gate hooks.

Builds a deterministic, ordered write plan that installs the 13 open-gate hooks through
the service write command ``F033`` (max 1024 bytes per packet). The hooks cannot be
written in place: the gate denies ``0x40000000..0x47FFFFFF`` and the ``copy1`` RAM
window by address value. The plan therefore stages patched pages in reserved page-table
pool pages and re-points five 2 MiB L2 blocks at new L3 tables, then calls a one-shot
remap stub from a fresh, never-mapped VA (``0x80000000``).

Rules of plan schema 2 (review of 2026-12-04):

* Every write target is a "normal" address. The F033 response function copies data
  only when the range selector ``0x413852C4`` returns 1: record flags 0 and address
  below ``0xC40000000``. The new ``0x80000000`` window is not normal, so it is never
  a write target. It holds only the fetch alias of the stub and the clean aliases of
  the staging pages.
* Every write target is an identity-mapped RAM address (VA == PA). The pool pages are
  Write-Back memory, so the copies leave dirty cache lines in the service core.
* The plan reserves pool pages ``limit_page..191`` first: ``total_pool_pages`` and the
  whole bitmap bytes of that range. The firmware allocators scan only below the limit.
* The last writes before the trigger are padding passes over reserved pages. They
  evict the older dirty lines (tables, stub, control block) from the L1 data cache,
  so the page-table walker and the other cores see them.

The last word of the control block is ``hook_enable``. Bit n lets hook site n act
after the trigger (n = the index of the site in ``HOOK_SPECS`` of
``tools/zr_opengate_patch.py``). A clear bit gives the stock result at that site.
``--hook-mask`` selects the sites, for example ``cc,plan,ce`` or ``all,!t5``. The
word is a part of the P6 write, and a different mask is a different plan hash.

P6 has a second write: the sensor-mode record of design N (376 B), on the page of the
control block at +0x80. The hooks of the group ``mode`` hand out that record in place
of the stock 6K movie record. The bundle (``ram_record``) has the bytes of the record,
and the plan builder refuses a bundle without them: without the record those hooks
would hand out zeros.

This module is pure offline: no USB, no camera, no firmware file changed. Every span is
checked against a conservative model of the gate and of the range table before it
enters a plan.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass, field
import hashlib
import json
from pathlib import Path
import struct

REPO_ROOT = Path(__file__).resolve().parent.parent

MAIN_VA_BASE = 0x40160000
L1_TABLE_PA = 0xA0650C000
L2_CODE_TABLE_PA = 0xA06511000
FREE_RAM_BASE = 0xA07000000
FREE_RAM_END = 0xA07C00000
PAGE_SIZE = 0x1000
MMU_CTX_ADDR = 0xA05AD53A0
MMU_CTX_TOTAL_OFF = 0x10  # u32 total_pool_pages
MMU_CTX_BITMAP_OFF = 0x14  # u8[24] page bitmap, bit 1 = allocated
MMU_POOL_BASE = 0xA06510000
POOL_STOCK_PAGES = 192

# Pool page layout of the plan. The plan reserves pages limit_page..191 (64 pages with
# the default limit). Page 191 stays the control block. The firmware used 17 pool
# pages at boot and at most 40 in the emulator runs, so 128 pages stay free for it.
# The plan's own pages must not sit in the general free-RAM block: the emulator's
# display/capture bring-up allocates buffers from 0xA07000000+ without zeroing them.
OG_CTRL_POOL_PAGE = 191
DEFAULT_LIMIT_PAGE = 128
NEW_L2_PAGE_OFFSET = 0
NEW_L3_PAGE_OFFSET = 1
STUB_PAGE_OFFSET = 2
STAGING_PAGE_OFFSET = 3
# Padding passes over the reserved padding pages. One pass is about 192 KiB. Eight
# passes give about 1.5 MiB of distinct cache lines, enough to evict the older dirty
# lines of a 64 KiB four-way L1 data cache that replaces lines at random.
DEFAULT_PADDING_PASSES = 8
PADDING_PURPOSE = "cache-padding"  # the purpose string of every padding write
MIN_PADDING_PAGES = 16


def pool_page_addr(index: int) -> int:
    return MMU_POOL_BASE + index * PAGE_SIZE


NEW_L2_PA = pool_page_addr(DEFAULT_LIMIT_PAGE + NEW_L2_PAGE_OFFSET)
NEW_L3_PA = pool_page_addr(DEFAULT_LIMIT_PAGE + NEW_L3_PAGE_OFFSET)
STUB_PA = pool_page_addr(DEFAULT_LIMIT_PAGE + STUB_PAGE_OFFSET)
STAGING_PA_BASE = pool_page_addr(DEFAULT_LIMIT_PAGE + STAGING_PAGE_OFFSET)
OG_CTRL_ADDR = pool_page_addr(OG_CTRL_POOL_PAGE)
# The F033 target of the stub code and of its request table: the identity pool VA.
STUB_VA = STUB_PA

# The EL1&0 regime with two VA ranges is execute-never for privileged fetch from
# a writable page (QEMU ptw.c get_S1prot: xn = pxn || (user_rw & PAGE_WRITE)).
# The stub page therefore has one read-only executable alias in the new L3:
#   STUB_RUN_VA  entry 1: AP=3 (RO), PXN=0 - the fetch and execution alias
# The stub reads its request table through this alias at +0x400 (adr-relative).
# Entries 2.. are RW execute-never aliases of the staging pages. The stub's
# ``dc civac`` loop uses them; F033 writes the staging pages through their pool VAs.
STUB_RUN_VA = 0x80001000
STAGING_VA_BASE = 0x80002000
NEW_VA_WINDOW_END = 0x80200000
NEW_L2_VA = 0x80000000
F033_MAX = 1024
F033_ADDR_LIMIT = 0xC40000000
STUB_TABLE_OFF = 0x400
REMAP_TABLE_MAGIC = 0x524D5031  # "RMP1", must match patches/c200_opengate/og_remap_stub.S

# Control block offsets that the stub owns. The hook bundle owns +0x00..+0x37, +0x44
# (`hook_enable`, one bit for each of the 21 hook sites) and the 3 hit counters after
# it (+0x48, +0x4C, +0x50).
CTRL_DONE_OFF = 0x38
CTRL_CALLS_OFF = 0x3C
CTRL_FAILS_OFF = 0x40
CTRL_HOOK_ENABLE_OFF = 0x44
# The same value as CTRL_BLOCK_LEN of tools/zr_opengate_patch.py (build_plan checks
# that the two are equal).
CTRL_BLOCK_LEN = 0x54
CTRL_BLOCK_WORDS = CTRL_BLOCK_LEN // 4
# The sensor-mode record of design N, after the control block on its page (design N of
# 2026-12-06). The same values as RAM_RECORD_CTRL_OFF and MODE_RECORD_WORDS of
# tools/zr_opengate_patch.py (build_plan compares them with the bundle).
RAM_RECORD_CTRL_OFF = 0x80
MODE_RECORD_WORDS = 188
MODE_RECORD_LEN = MODE_RECORD_WORDS * 2

# Trigger: the 0x94FE record at RAM 0xA029DE4C8, field +0x30 (response handler).
# The dispatcher does ``ldr x2, [record, #0x30]; br x2``, so one 8-byte write
# redirects the response phase of the next command. The stub restores this slot to
# ORIGINAL_TARGET before it chains, so later commands take the stock path.
TRIGGER_SLOT = 0xA029DE4F8
ORIGINAL_TARGET = 0x4085A670
TRIGGER_TABLE_OFF = 0x500  # u64 original_target
SLOT_TABLE_OFF = 0x508  # u64 trigger_slot
STAGING_BASE_TABLE_OFF = 0x510  # u64 staging_va_base
TRIGGER_TABLE_END = 0x518

# Documented deny set of VA 0x4085CD74 (see docs/mmu-feasibility.md Q4).
DENY_RANGES: tuple[tuple[int, int, str], ...] = (
    (0x40000000, 0x48000000, "flash-window-and-io"),
    (0x46480000, 0x464A0000, "flash-subwindow"),
    (0xA02D49000, 0xA02D4C000, "data-tail-stub"),
    (0xA16C00000, 0xA1822B000, "copy1-ram-text"),
    (0xA037A0C00, 0xA037A0C00 + 0x1FFFC, "region-9"),
)

# Windows proven EL1-RW by the Step 1 live read.
STATIC_ALLOW: tuple[tuple[int, int, str], ...] = (
    (0xA0650C000, 0xA065D0000, "page-tables"),
    (0xA02D97000, 0xA06509000, "bss"),
    (FREE_RAM_BASE, FREE_RAM_END, "free-ram"),
    # .data function-pointer region: 5.25 MiB below the deny rule at 0xA02D49000
    # (docs/mmu-feasibility.md Q4/Q5). Confirm the start bound with a live read
    # before any camera session.
    (0xA02D49000 - 0x540000, 0xA02D49000, "data-fnptr"),
)

# "Normal" address ranges of the range selector 0x413852C4. The F033 response
# function copies data only for these addresses. Source: the approved camera read of
# 2026-11-28 (2048 B at 0xA058EBBE0, runs/usb/2026-11-28-step7-range-table.json,
# decoded records only): flags 0 for 0xA02808000..0xA1A5FFFFF, flags 1 for
# 0x840000000.., 0xA00000000..0xA02807FFF and 0xA1A600000..0xC3FFFFFFF.
NORMAL_RANGES: tuple[tuple[int, int, str], ...] = (
    (0xA02808000, 0xA1A600000, "camera-range-table-normal"),
)

ATTR_WB = 3
ATTR_NC = 4
DESC_PAGE = 0b11
PA_MASK_4K = 0x0000FFFFFFFFF000
PA_MASK_2M = 0x0000FFFFFFE00000
ATTR_MASK = 0xFFFF000000000FFC


INERT_PHASES = ("P0", "P1", "P2", "P3", "P4", "P5", "P6", "PD")
TRIGGER_PHASES = ("P7", "P8")

# All 21 hook sites on in `hook_enable`. The same value as ALL_HOOK_MASK of
# tools.zr_opengate_patch.py (build_plan checks that the two are equal).
ALL_HOOK_MASK = (1 << 21) - 1


class GateViolation(RuntimeError):
    """A planned span falls in a denied window or outside a proven-writable window."""


def page_descriptor(
    pa: int,
    *,
    attr_indx: int = ATTR_WB,
    ap: int = 1,
    pxn: int = 1,
    uxn: int = 1,
    sh: int = 3,
    af: int = 1,
    ng: int = 0,
    ns: int = 0,
) -> int:
    """Encode an AArch64 stage-1 4 KiB page descriptor."""
    desc = pa & PA_MASK_4K
    desc |= (attr_indx & 0x7) << 2
    desc |= (ns & 0x1) << 5
    desc |= (ap & 0x3) << 6
    desc |= (sh & 0x3) << 8
    desc |= (af & 0x1) << 10
    desc |= (ng & 0x1) << 11
    desc |= (pxn & 0x1) << 53
    desc |= (uxn & 0x1) << 54
    return desc | DESC_PAGE


def table_descriptor(pa: int) -> int:
    """Encode an AArch64 stage-1 table descriptor (APTable/PXNTable/UXNTable = 0)."""
    return (pa & PA_MASK_4K) | DESC_PAGE


def decode_descriptor(desc: int) -> dict[str, object]:
    """Decode the fields this project depends on, for audit output and tests."""
    kind = {0b11: "page", 0b01: "block"}.get(desc & 0b11, "invalid")
    out: dict[str, object] = {
        "kind": kind,
        "attr_indx": (desc >> 2) & 0x7,
        "ns": (desc >> 5) & 0x1,
        "ap": (desc >> 6) & 0x3,
        "sh": (desc >> 8) & 0x3,
        "af": (desc >> 10) & 0x1,
        "ng": (desc >> 11) & 0x1,
        "pxn": (desc >> 53) & 0x1,
        "uxn": (desc >> 54) & 0x1,
    }
    out["oa"] = hex(desc & (PA_MASK_2M if kind == "block" else PA_MASK_4K))
    return out


def expand_block_to_pages(block_desc: int) -> list[int]:
    """Expand a 2 MiB block descriptor into 512 4 KiB page descriptors.

    The attribute fields of a stage-1 block descriptor and a stage-1 page descriptor
    occupy the same bit positions ([63:48] and [11:2]), so the expansion keeps every
    attribute bit and only moves the output address from [47:21] to [47:12].
    """
    if (block_desc & 0b11) != 0b01:
        raise ValueError(f"Not a 2 MiB block descriptor: {block_desc:#x}")
    base = block_desc & PA_MASK_2M
    common = block_desc & ATTR_MASK
    return [common | ((base + i * 0x1000) & PA_MASK_4K) | DESC_PAGE for i in range(512)]


def span_is_denied(start: int, end: int) -> str | None:
    """Return the deny-rule name for an inclusive span, or None."""
    for lo, hi, name in DENY_RANGES:
        if start < hi and end >= lo:
            return name
    return None


def span_in_window(start: int, end: int, windows: list[tuple[int, int, str]] | tuple) -> str | None:
    for lo, hi, name in windows:
        if start >= lo and end < hi:
            return name
    return None


def chunk_span(start: int, length: int, *, limit: int = F033_MAX) -> list[tuple[int, int]]:
    """Split a span into F033-sized chunks aligned to ``limit`` boundaries."""
    chunks: list[tuple[int, int]] = []
    cur = start
    remaining = length
    while remaining > 0:
        room = limit - (cur % limit)
        take = min(room, remaining)
        chunks.append((cur, take))
        cur += take
        remaining -= take
    return chunks


@dataclass
class Write:
    phase: str
    address: int
    payload: bytes
    purpose: str

    @property
    def end(self) -> int:
        return self.address + len(self.payload) - 1


@dataclass
class Plan:
    writes: list[Write] = field(default_factory=list)
    blockers: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    layout: dict[str, object] = field(default_factory=dict)

    def add(self, phase: str, address: int, payload: bytes, purpose: str) -> None:
        self.writes.append(Write(phase, address, payload, purpose))


def _u64(value: int) -> bytes:
    return struct.pack("<Q", value)


def _load_receipt(path: Path) -> dict[str, object]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("schema") != "zr-step1-mmu-verify/v1":
        raise ValueError(f"Unexpected receipt schema: {data.get('schema')!r}")
    return data


def _code_block_descriptors(receipt: dict[str, object]) -> dict[int, dict[str, object]]:
    """Map L2 index -> decoded block descriptor for the copy1 code blocks."""
    out: dict[int, dict[str, object]] = {}
    selected = receipt.get("l2_code_selected") or {}
    if not isinstance(selected, dict):
        raise ValueError("receipt l2_code_selected is malformed")
    for entry in selected.values():
        if not isinstance(entry, dict) or entry.get("kind") != "block_2m":
            continue
        out[int(entry["index"])] = entry
    if not out:
        raise ValueError("no 2 MiB code block descriptors in the receipt")
    return out


def _block_descriptor_from_entry(entry: dict[str, object]) -> int:
    """Rebuild the 64-bit block descriptor from the receipt's decoded fields."""
    desc = int(str(entry["oa"]), 16) & PA_MASK_2M
    desc |= (int(entry["attr_indx"]) & 0x7) << 2
    desc |= (int(entry["ns"]) & 0x1) << 5
    desc |= (int(entry["ap"]) & 0x3) << 6
    desc |= (int(entry["sh"]) & 0x3) << 8
    desc |= (int(entry["af"]) & 0x1) << 10
    desc |= (int(entry["ng"]) & 0x1) << 11
    desc |= (int(entry["pxn"]) & 0x1) << 53
    desc |= (int(entry["uxn"]) & 0x1) << 54
    return desc | 0b01


def camera_preconditions(limit_page: int) -> list[dict[str, object]]:
    """F032 reads that must pass before the first write of the plan.

    Each item is one read with the bytes it must return. A failed item stops the
    session before any write.
    """
    first_byte = limit_page // 8
    last_byte = OG_CTRL_POOL_PAGE // 8
    return [
        {
            "name": "trigger-slot-is-stock",
            "address": hex(TRIGGER_SLOT),
            "length": 8,
            "equals_hex": _u64(ORIGINAL_TARGET).hex(),
        },
        {
            "name": "l1-entry-2-is-free",
            "address": hex(L1_TABLE_PA + 2 * 8),
            "length": 8,
            "equals_hex": bytes(8).hex(),
        },
        {
            "name": "pool-limit-is-stock",
            "address": hex(MMU_CTX_ADDR + MMU_CTX_TOTAL_OFF),
            "length": 4,
            "equals_hex": struct.pack("<I", POOL_STOCK_PAGES).hex(),
        },
        {
            "name": "reserved-pool-bits-are-free",
            "address": hex(MMU_CTX_ADDR + MMU_CTX_BITMAP_OFF + first_byte),
            "length": last_byte - first_byte + 1,
            "equals_hex": bytes(last_byte - first_byte + 1).hex(),
        },
        {
            "name": "control-block-magic-is-absent",
            "address": hex(OG_CTRL_ADDR),
            "length": 8,
            "not_equals_hex": (struct.pack("<II", 0x4F473332, 0xB0B8CCCD)).hex(),
        },
    ]


def camera_post_checks(limit_page: int, staging_pairs: list[tuple[int, int]],
                       touched_blocks: list[int]) -> list[dict[str, object]]:
    """F032 reads that prove the stub ran and the remap is live after the trigger."""
    checks: list[dict[str, object]] = [
        {
            "name": "trigger-slot-restored",
            "address": hex(TRIGGER_SLOT),
            "length": 8,
            "equals_hex": _u64(ORIGINAL_TARGET).hex(),
        },
        {
            "name": "stub-done",
            "address": hex(OG_CTRL_ADDR + CTRL_DONE_OFF),
            "length": 4,
            "equals_hex": struct.pack("<I", REMAP_TABLE_MAGIC).hex(),
        },
        {
            "name": "stub-fails",
            "address": hex(OG_CTRL_ADDR + CTRL_FAILS_OFF),
            "length": 4,
            "equals_hex": bytes(4).hex(),
        },
        {
            "name": "pool-limit-is-plan",
            "address": hex(MMU_CTX_ADDR + MMU_CTX_TOTAL_OFF),
            "length": 4,
            "equals_hex": struct.pack("<I", limit_page).hex(),
        },
    ]
    # Each touched 2 MiB block must now be an L3 table inside the firmware's part
    # of the pool (below the plan limit).
    for idx in touched_blocks:
        checks.append(
            {
                "name": f"l2-block-{idx}-is-split-table",
                "address": hex(L2_CODE_TABLE_PA + idx * 8),
                "length": 8,
                "descriptor_type": "table",
                "table_pa_below": hex(pool_page_addr(limit_page)),
            }
        )
    # Each hook page entry of its new L3 table must point at the staging page. The
    # L3 table address is known only after the firmware allocated it, so this read
    # is resolved at run time: read L2, then read the entry.
    for va_hook, pa_stage in staging_pairs:
        checks.append(
            {
                "name": f"hook-page-{va_hook:#x}-maps-staging",
                "hook_va": hex(va_hook),
                "equals_pa": hex(pa_stage),
                "resolved_through": f"l2-block-{(va_hook >> 21) & 0x1FF}-is-split-table",
            }
        )
    return checks


def build_plan(
    *,
    receipt_path: Path,
    bundle_path: Path,
    firmware_path: Path,
    stub_path: Path | None = None,
    trigger_pointer: int | None = TRIGGER_SLOT,
    original_target: int = ORIGINAL_TARGET,
    safe_mode: int = 0,
    hook_mask: int = ALL_HOOK_MASK,
    limit_page: int = DEFAULT_LIMIT_PAGE,
    padding_passes: int = DEFAULT_PADDING_PASSES,
) -> Plan:
    """Build the ordered F033 write plan for phases P0..P8.

    `hook_mask` is the word `hook_enable` at +0x44 of the control block: bit n = 1 lets
    hook site n act after the trigger, bit n = 0 gives the stock result at that site.
    The word is a part of the P6 write. So the padding passes bring it to memory with
    the magic and `safe_mode`, before the trigger. A different mask is a different
    plan hash.
    """
    # The import is here, not at the top of the module: the sender of the camera
    # session imports this module and does not need the assembler side (capstone).
    from tools.zr_opengate_patch import (
        ALL_HOOK_MASK as BUNDLE_ALL_HOOK_MASK,
        CTRL_BLOCK_LEN as BUNDLE_CTRL_BLOCK_LEN,
        format_hook_mask,
        hook_mask_sites,
        parse_hook_mask,
    )

    if BUNDLE_ALL_HOOK_MASK != ALL_HOOK_MASK:
        raise AssertionError("ALL_HOOK_MASK differs between the plan builder and the hook builder")
    if BUNDLE_CTRL_BLOCK_LEN != CTRL_BLOCK_LEN:
        raise AssertionError("CTRL_BLOCK_LEN differs between the plan builder and the hook builder")
    if isinstance(hook_mask, str):
        hook_mask = parse_hook_mask(hook_mask)
    elif not isinstance(hook_mask, int) or hook_mask < 0 or hook_mask & ~ALL_HOOK_MASK:
        raise ValueError(f"hook_mask {hook_mask!r} is not a value in 0..{ALL_HOOK_MASK:#x}")
    if limit_page % 8 != 0 or not (32 <= limit_page <= OG_CTRL_POOL_PAGE):
        raise ValueError(f"limit_page {limit_page} must be a multiple of 8 in 32..191")
    if (OG_CTRL_POOL_PAGE + 1) % 8 != 0:
        raise ValueError("the control block page must end a bitmap byte")
    new_l2_pa = pool_page_addr(limit_page + NEW_L2_PAGE_OFFSET)
    new_l3_pa = pool_page_addr(limit_page + NEW_L3_PAGE_OFFSET)
    stub_pa = pool_page_addr(limit_page + STUB_PAGE_OFFSET)
    staging_pa_base = pool_page_addr(limit_page + STAGING_PAGE_OFFSET)

    receipt = _load_receipt(receipt_path)
    bundle = json.loads(bundle_path.read_text(encoding="utf-8"))
    firmware = firmware_path.read_bytes()
    plan = Plan()

    blocks = _code_block_descriptors(receipt)
    edits: list[tuple[int, bytes, bytes | None, str]] = []  # (va, data, expected, label)
    for hook in bundle["hooks"]:
        edits.append(
            (
                int(str(hook["hook_va"]), 16),
                bytes.fromhex(str(hook["patch_hex"])),
                bytes.fromhex(str(hook["stock_hex"])),
                str(hook["name"]),
            )
        )
    cave_va = int(str(bundle["cave"]["va"]), 16)
    cave_bytes = bytes.fromhex(str(bundle["cave"]["hex"]))
    edits.append((cave_va, cave_bytes, bytes(len(cave_bytes)), "cave"))

    # --- split every edit across 4 KiB page boundaries ----------------------
    page_edits: dict[int, list[tuple[int, bytes, bytes | None, str]]] = {}
    for va, data, expected, label in edits:
        pos = 0
        while pos < len(data):
            cur = va + pos
            page = cur & ~0xFFF
            rel = cur - page
            take = min(0x1000 - rel, len(data) - pos)
            piece_expected = expected[pos : pos + take] if expected is not None else None
            page_edits.setdefault(page, []).append(
                (rel, data[pos : pos + take], piece_expected, label if pos == 0 else f"{label}-cont")
            )
            pos += take

    touched_blocks: dict[int, list[int]] = {}
    for page in sorted(page_edits):
        idx = (page >> 21) & 0x1FF
        touched_blocks.setdefault(idx, []).append(page)

    missing = [i for i in touched_blocks if i not in blocks]
    if missing:
        raise ValueError(f"no live block descriptor for L2 indices {sorted(missing)}")

    # --- patched staging pages (stock page + verified patch bytes) ----------
    staging: list[tuple[int, int, bytes, str]] = []  # (va, pa, content, label)
    pa_cursor = staging_pa_base
    va_cursor = STAGING_VA_BASE
    for page in sorted(page_edits):
        off = page - MAIN_VA_BASE
        if off < 0 or off + 0x1000 > len(firmware):
            raise ValueError(f"page {page:#x} is outside the firmware image")
        content = bytearray(firmware[off : off + 0x1000])
        for rel, patch, expected, name in page_edits[page]:
            if expected is not None and content[rel : rel + len(patch)] != expected:
                plan.blockers.append(
                    f"stock bytes differ at {name} VA {page + rel:#x}: "
                    f"{content[rel:rel + len(patch)].hex()} != {expected.hex()}"
                )
            content[rel : rel + len(patch)] = patch
        staging.append((va_cursor, pa_cursor, bytes(content), f"page-{page:#x}"))
        va_cursor += 0x1000
        pa_cursor += 0x1000
    if pa_cursor > OG_CTRL_ADDR:
        raise ValueError("the staging pages do not fit before the control block page")

    padding_pa = pa_cursor
    padding_pages = (OG_CTRL_ADDR - padding_pa) // PAGE_SIZE
    if padding_pages < MIN_PADDING_PAGES:
        raise ValueError(
            f"only {padding_pages} padding pages left between the staging pages and "
            f"the control block page (minimum {MIN_PADDING_PAGES})"
        )
    if padding_passes < 0:
        raise ValueError("padding_passes must be 0 or more")

    # --- P0: reserve pool pages limit_page..191 ----------------------------
    # The three firmware allocators scan 0 .. total_pool_pages - 1 and take the
    # first clear bit (docs/mmu-allocator-proof.md). The limit comes first, then
    # whole bitmap bytes that lie fully inside the reserved range: no blind store
    # can clear an allocation bit below the limit.
    first_byte = limit_page // 8
    last_byte = OG_CTRL_POOL_PAGE // 8
    plan.add(
        "P0",
        MMU_CTX_ADDR + MMU_CTX_TOTAL_OFF,
        struct.pack("<I", limit_page),
        "mmu-ctx-total-pages",
    )
    plan.add(
        "P0",
        MMU_CTX_ADDR + MMU_CTX_BITMAP_OFF + first_byte,
        bytes([0xFF]) * (last_byte - first_byte + 1),
        "mmu-ctx-reserved-bits",
    )

    # --- P1/P2: fresh 0x80000000 window for the stub and the staging pages --
    # Entry 1: read-only executable alias of the stub page (the fetch alias).
    # Entries 2..: staging aliases (RW data, execute-never; the dc civac loop
    # touches them). Entry 0 stays invalid: nothing needs a writable alias.
    # The stub alias keeps AttrIndx=3 (WB): index 3 is proven valid because the
    # live descriptors use it. The application boot stub sets MAIR_EL1 itself
    # (three ``msr mair_el1`` sites), and index 4 prefetch-aborted in QEMU.
    l3_new = [0] * 512
    l3_new[1] = page_descriptor(stub_pa, attr_indx=ATTR_WB, ap=3, pxn=0, uxn=1)
    for n, (va, pa, _content, _label) in enumerate(staging):
        l3_new[2 + n] = page_descriptor(pa, attr_indx=ATTR_WB, ap=1, pxn=1, uxn=1)
    l2_new = [0] * 512
    l2_new[0] = table_descriptor(new_l3_pa)

    # Every write goes to an identity pool VA. F033 copies through the stock
    # Write-Back mapping, so the data reaches the service core's cache first and
    # memory after the padding passes.
    plan.add("P1", new_l2_pa, b"".join(struct.pack("<Q", d) for d in l2_new), "new-l2-table")
    plan.add("P2", new_l3_pa, b"".join(struct.pack("<Q", d) for d in l3_new), "new-l3-table")
    plan.add(
        "P3",
        L1_TABLE_PA + 2 * 8,
        _u64(table_descriptor(new_l2_pa)),
        "l1-entry-2-to-new-l2",
    )

    # --- P4: stub, then the staging pages ----------------------------------
    if stub_path is not None and stub_path.is_file():
        stub = stub_path.read_bytes()
        if len(stub) > STUB_TABLE_OFF:
            raise ValueError(
                f"stub is {len(stub)} B, but the request table starts at +{STUB_TABLE_OFF:#x}"
            )
        plan.add("P4", stub_pa, stub, "remap-stub")
    else:
        plan.blockers.append("stub binary missing: P4 stub write not planned")

    for va, pa, content, label in staging:
        plan.add("P4", pa, content, label)

    # --- P5: request table for the one-shot stub ---------------------------
    pairs = [(page, stage[1]) for page, stage in zip(sorted(page_edits), staging)]
    table = (
        struct.pack("<2I", len(pairs), REMAP_TABLE_MAGIC)
        + b"".join(struct.pack("<2Q", va_hook, pa_stage) for va_hook, pa_stage in pairs)
    )
    # Pad up to the chain fields, which the stub reads at fixed offsets.
    pad = TRIGGER_TABLE_OFF - STUB_TABLE_OFF - len(table)
    if pad < 0:
        raise ValueError(
            f"request table is {len(table)} B, but the chain fields start at "
            f"+{TRIGGER_TABLE_OFF:#x}"
        )
    table += bytes(pad)
    table += struct.pack(
        "<3Q",
        original_target,
        trigger_pointer if trigger_pointer is not None else 0,
        STAGING_VA_BASE,
    )
    if len(table) > TRIGGER_TABLE_END - STUB_TABLE_OFF:
        raise ValueError("request table overruns its fixed layout")
    plan.add("P5", stub_pa + STUB_TABLE_OFF, table, "remap-request-table")

    # --- P6: control block (before the trigger, so the stub sees a valid magic)
    magic = int(str(bundle["og_ctrl_magic"]), 16)
    magic_inv = int(str(bundle["og_ctrl_magic_inv"]), 16)
    # Words: magic, magic_inv, safe_mode, 11 hit counters, DONE, CALLS, FAILS,
    # hook_enable, 3 hit counters (mode, plan_block, af).
    ctrl = struct.pack(
        f"<{CTRL_BLOCK_WORDS}I", magic, magic_inv, safe_mode, *([0] * 14), hook_mask, 0, 0, 0
    )
    if len(ctrl) != CTRL_BLOCK_LEN:
        raise AssertionError("control block layout changed")
    plan.add("P6", OG_CTRL_ADDR, ctrl, "og-ctrl-block")

    # --- P6: the sensor-mode record of design N, on the page of the control block ----
    ram_record = bundle.get("ram_record")
    if not isinstance(ram_record, dict):
        raise ValueError(
            "the bundle has no ram_record (design N). Build the bundle with --firmware:"
            " without the record the sites of the group `mode` hand out zeros."
        )
    record = bytes.fromhex(str(ram_record["hex"]))
    record_address = OG_CTRL_ADDR + RAM_RECORD_CTRL_OFF
    if len(record) != MODE_RECORD_LEN or int(str(ram_record["ctrl_off"]), 16) != RAM_RECORD_CTRL_OFF:
        raise ValueError(
            "the ram_record of the bundle is not "
            f"{MODE_RECORD_LEN} B at control block +{RAM_RECORD_CTRL_OFF:#x}"
        )
    if str(ram_record.get("address")) != hex(record_address):
        raise ValueError("the ram_record of the bundle names another address")
    plan.add("P6", record_address, record, "og-mode-record")

    # --- PD: padding passes (the last writes before the trigger) -----------
    # The pool pages are Write-Back memory. The copies of P0..P6 leave dirty
    # lines in the L1 data cache of the core that runs the service command. The
    # page-table walker and the other cores read memory, so those lines must
    # leave the cache before the trigger. Each pass writes every padding page
    # once, about 192 KiB of distinct lines.
    padding_pass_bytes = bytes(padding_pages * PAGE_SIZE)
    for _ in range(padding_passes):
        plan.add("PD", padding_pa, padding_pass_bytes, PADDING_PURPOSE)

    # --- P7: one-shot trigger, P8: the arming write -------------------------
    # The 0x94FE dispatcher loads the slot before the response phase of each
    # command, so the trigger acts on the next 0x94FE command. The arming write
    # is that command: one zero byte into the padding pages (already zero).
    if trigger_pointer is None:
        plan.blockers.append("blocked_on_trigger: no verified .data function pointer")
    else:
        plan.add("P7", trigger_pointer, _u64(STUB_RUN_VA), "trigger-pointer-to-stub")
        plan.add("P8", padding_pa, b"\x00", "arming-write")

    plan.layout = {
        "limit_page": limit_page,
        "reserved_pool_pages": [limit_page, OG_CTRL_POOL_PAGE + 1],
        "new_l2_pa": hex(new_l2_pa),
        "new_l3_pa": hex(new_l3_pa),
        "new_l2_va": hex(NEW_L2_VA),
        "stub_va": hex(stub_pa),
        "stub_pa": hex(stub_pa),
        "remap_table_va": hex(stub_pa + STUB_TABLE_OFF),
        "stub_run_va": hex(STUB_RUN_VA),
        "og_ctrl_addr": hex(OG_CTRL_ADDR),
        "ram_record": {
            "address": hex(record_address),
            "ctrl_off": hex(RAM_RECORD_CTRL_OFF),
            "length": len(record),
            "sha256": hashlib.sha256(record).hexdigest(),
        },
        "hook_enable": {
            "offset": hex(CTRL_HOOK_ENABLE_OFF),
            "value": hex(hook_mask),
            "text": format_hook_mask(hook_mask),
            "sites_on": list(hook_mask_sites(hook_mask)),
            "sites_off": list(hook_mask_sites(ALL_HOOK_MASK & ~hook_mask)),
        },
        "trigger_slot": hex(trigger_pointer) if trigger_pointer is not None else None,
        "original_target": hex(original_target),
        "staging_va_base": hex(STAGING_VA_BASE),
        "staging": [
            {"va": hex(va), "pa": hex(pa), "label": label} for va, pa, _c, label in staging
        ],
        "padding": {
            "pa_base": hex(padding_pa),
            "pages": padding_pages,
            "passes": padding_passes,
            "bytes_per_pass": len(padding_pass_bytes),
            "total_bytes": len(padding_pass_bytes) * padding_passes,
        },
        "remap_pairs": [
            {"va": hex(va_hook), "pa": hex(pa_stage)}
            for va_hook, pa_stage in zip(sorted(page_edits), [s[1] for s in staging])
        ],
        "touched_blocks": {str(k): [hex(p) for p in v] for k, v in sorted(touched_blocks.items())},
    }

    _check_gates(plan)
    return plan


def _check_gates(plan: Plan) -> None:
    """Reject any write that F033 would not copy to the planned address.

    A write is accepted only when the whole span is inside a "normal" range of the
    range selector, inside a proven-writable window, outside the deny set, and below
    the selector address limit.
    """
    for write in plan.writes:
        if write.address + len(write.payload) > F033_ADDR_LIMIT:
            raise GateViolation(
                f"{write.purpose}: address {write.address:#x} is not a normal-memory address"
            )
        denied = span_is_denied(write.address, write.end)
        if denied:
            raise GateViolation(
                f"{write.purpose}: [{write.address:#x}, {write.end:#x}] hits deny rule {denied}"
            )
        normal = span_in_window(write.address, write.end, list(NORMAL_RANGES))
        if normal is None:
            raise GateViolation(
                f"{write.purpose}: [{write.address:#x}, {write.end:#x}] is not in a normal "
                "range of the selector 0x413852C4: F033 makes no copy for it"
            )
        window = span_in_window(write.address, write.end, list(STATIC_ALLOW))
        if window is None:
            raise GateViolation(
                f"{write.purpose}: [{write.address:#x}, {write.end:#x}] is not in a "
                "proven-writable window"
            )


def plan_to_dict(plan: Plan, *, limit: int = F033_MAX) -> dict[str, object]:
    """Serialise the plan with per-chunk F033 packets and read-back checks.

    Stage split of the sender (tools/zr_usb_send_plan.py): ``inert`` = P0..P6
    and the padding, ``trigger`` = P7 and the arming write P8, ``post`` = the
    checks after the stub ran.
    """
    writes_out: list[dict[str, object]] = []
    packets: list[dict[str, object]] = []
    total = 0
    for index, write in enumerate(plan.writes):
        writes_out.append(
            {
                "index": index,
                "phase": write.phase,
                "address": hex(write.address),
                "length": len(write.payload),
                "sha256": hashlib.sha256(write.payload).hexdigest(),
                "purpose": write.purpose,
            }
        )
        total += len(write.payload)
        for off, length in chunk_span(write.address, len(write.payload), limit=limit):
            rel = off - write.address
            body = write.payload[rel : rel + length]
            packets.append(
                {
                    "write_index": index,
                    "phase": write.phase,
                    "address": hex(off),
                    "length": length,
                    "sha256": hashlib.sha256(body).hexdigest(),
                    "purpose": write.purpose,
                    "verify_with": "F032",
                }
            )
    limit_page = int(plan.layout.get("limit_page", DEFAULT_LIMIT_PAGE))
    staging_pairs = [
        (int(str(p["va"]), 16), int(str(p["pa"]), 16)) for p in plan.layout.get("remap_pairs", [])
    ]
    touched = [int(k) for k in (plan.layout.get("touched_blocks") or {})]
    doc: dict[str, object] = {
        "schema": "c200-ram-injector-plan/2",
        "read_only_build": True,
        "f033_max_payload": limit,
        "writes": writes_out,
        "packets": packets,
        "packet_count": len(packets),
        "write_count": len(writes_out),
        "total_bytes": total,
        "phases": sorted({w.phase for w in plan.writes}),
        "layout": plan.layout,
        "preconditions": camera_preconditions(limit_page),
        "post_trigger_checks": camera_post_checks(limit_page, staging_pairs, touched),
        "post_padding_verify": [
            w["index"] for w in writes_out if w["phase"] in INERT_PHASES
        ],
        "blockers": plan.blockers,
        "runnable": not plan.blockers,
    }
    # The plan hash binds an approval to the exact bytes: every packet and every check.
    bound = {k: doc[k] for k in ("packets", "preconditions", "post_trigger_checks")}
    doc["plan_sha256"] = hashlib.sha256(
        json.dumps(bound, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    return doc


DEFAULT_STUB_SOURCE = REPO_ROOT / "patches" / "c200_opengate" / "og_remap_stub.S"


def build_stub(
    source_path: Path = DEFAULT_STUB_SOURCE,
    *,
    base_addr: int = STUB_RUN_VA,
) -> bytes:
    """Compile the one-shot remap stub into a flat XIP binary at ``base_addr``."""
    from tools.arm64_build import build_flat_binary

    artifact = build_flat_binary(
        [source_path], base_addr, entry_symbol="gate_entry", xip=True
    )
    if len(artifact.binary) > STUB_TABLE_OFF:
        raise ValueError(
            f"stub is {len(artifact.binary)} B, but the request table starts at "
            f"+{STUB_TABLE_OFF:#x}"
        )
    return artifact.binary


def write_payloads(plan: Plan, out_dir: Path) -> list[Path]:
    """Write each plan payload to ``out_dir`` and return the paths."""
    out_dir.mkdir(parents=True, exist_ok=True)
    paths: list[Path] = []
    for index, write in enumerate(plan.writes):
        path = out_dir / f"{index:03d}-{write.phase}-{write.address:#x}-{write.purpose}.bin"
        path.write_bytes(write.payload)
        paths.append(path)
    return paths


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Build the C 2.00 RAM-only F033 write plan")
    ap.add_argument("--receipt", type=Path, required=True)
    ap.add_argument("--bundle", type=Path, required=True)
    ap.add_argument("--firmware", type=Path, required=True)
    ap.add_argument("--stub", type=Path, default=None)
    ap.add_argument(
        "--build-stub",
        type=Path,
        default=None,
        help="compile patches/c200_opengate/og_remap_stub.S and write the flat binary here",
    )
    ap.add_argument("--trigger-pointer", type=lambda v: int(v, 0), default=TRIGGER_SLOT)
    ap.add_argument("--original-target", type=lambda v: int(v, 0), default=ORIGINAL_TARGET)
    ap.add_argument("--safe-mode", type=int, choices=(0, 1), default=0)
    ap.add_argument(
        "--hook-mask",
        default="all",
        metavar="MASK",
        help="the hook sites that may act after the trigger: all, none, a hex value, or "
             "group and site names, for example cc,plan,ce or all,!t5. Default: all",
    )
    ap.add_argument(
        "--limit-page",
        type=lambda v: int(v, 0),
        default=DEFAULT_LIMIT_PAGE,
        help="first reserved pool page (the plan writes total_pool_pages = this value)",
    )
    ap.add_argument(
        "--padding-passes",
        type=int,
        default=DEFAULT_PADDING_PASSES,
        help="cache padding passes before the trigger (0 = none, emulator only)",
    )
    ap.add_argument("--out-dir", type=Path, default=None)
    args = ap.parse_args(argv)

    stub_path = args.stub
    if args.build_stub is not None:
        blob = build_stub()
        args.build_stub.parent.mkdir(parents=True, exist_ok=True)
        args.build_stub.write_bytes(blob)
        stub_path = args.build_stub

    plan = build_plan(
        receipt_path=args.receipt,
        bundle_path=args.bundle,
        firmware_path=args.firmware,
        stub_path=stub_path,
        trigger_pointer=args.trigger_pointer,
        original_target=args.original_target,
        safe_mode=args.safe_mode,
        hook_mask=args.hook_mask,
        limit_page=args.limit_page,
        padding_passes=args.padding_passes,
    )
    doc = plan_to_dict(plan)
    hook_enable = plan.layout["hook_enable"]
    if args.out_dir is not None:
        args.out_dir.mkdir(parents=True, exist_ok=True)
        write_payloads(plan, args.out_dir)
        (args.out_dir / "plan.json").write_text(
            json.dumps(doc, indent=2) + "\n", encoding="utf-8"
        )
    print(
        json.dumps(
            {
                "schema": doc["schema"],
                "plan_sha256": doc["plan_sha256"],
                "hook_mask": {
                    "value": hook_enable["value"],
                    "text": hook_enable["text"],
                },
                "write_count": doc["write_count"],
                "packet_count": doc["packet_count"],
                "total_bytes": doc["total_bytes"],
                "phases": doc["phases"],
                "blockers": doc["blockers"],
                "runnable": doc["runnable"],
            },
            indent=2,
        )
    )
    return 0 if doc["runnable"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
