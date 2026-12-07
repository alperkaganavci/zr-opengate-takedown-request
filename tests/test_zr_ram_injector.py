"""Offline verification of the C 2.00 RAM-only F033 injector plan builder."""
from __future__ import annotations

import hashlib
import json
import pathlib
import struct
import sys
from typing import Any

import pytest

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.zr_ram_injector import (
    ALL_HOOK_MASK,
    ATTR_MASK,
    ATTR_WB,
    CTRL_BLOCK_LEN,
    CTRL_FAILS_OFF,
    CTRL_HOOK_ENABLE_OFF,
    DEFAULT_LIMIT_PAGE,
    DEFAULT_PADDING_PASSES,
    DESC_PAGE,
    L1_TABLE_PA,
    MIN_PADDING_PAGES,
    MMU_CTX_ADDR,
    MMU_CTX_BITMAP_OFF,
    MMU_CTX_TOTAL_OFF,
    NEW_L2_PA,
    NEW_L3_PA,
    MODE_RECORD_WORDS,
    NORMAL_RANGES,
    OG_CTRL_ADDR,
    OG_CTRL_POOL_PAGE,
    ORIGINAL_TARGET,
    RAM_RECORD_CTRL_OFF,
    REMAP_TABLE_MAGIC,
    STAGING_PA_BASE,
    STAGING_VA_BASE,
    STUB_PA,
    STUB_RUN_VA,
    STUB_TABLE_OFF,
    TRIGGER_SLOT,
    TRIGGER_TABLE_OFF,
    GateViolation,
    Plan,
    Write,
    _check_gates,
    build_plan,
    chunk_span,
    decode_descriptor,
    expand_block_to_pages,
    page_descriptor,
    plan_to_dict,
    pool_page_addr,
    span_is_denied,
    span_in_window,
    table_descriptor,
)
import tools.zr_ram_injector as ri

RECEIPT = REPO_ROOT / "runs" / "usb" / "2026-11-30-step1-mmu-verify.json"
BUNDLE = REPO_ROOT / "build" / "og-bundle" / "patch_bundle.json"
EG_PATH = REPO_ROOT / "payloads" / "official-2.00" / "eg2210_0200i0.b"
TRIGGER_POINTER = TRIGGER_SLOT


def _have_live_inputs() -> bool:
    return RECEIPT.is_file() and BUNDLE.is_file() and EG_PATH.is_file()


def _write_by_purpose(plan: Plan, purpose: str) -> Write:
    for write in plan.writes:
        if write.purpose == purpose:
            return write
    raise AssertionError(f"no write with purpose {purpose!r}")


def test_page_descriptor_round_trip() -> None:
    desc = page_descriptor(0xA07002000, attr_indx=4, ap=1, pxn=0, uxn=1)
    decoded = decode_descriptor(desc)
    assert desc & 0b11 == DESC_PAGE
    assert decoded["kind"] == "page"
    assert decoded["oa"] == hex(0xA07002000)
    assert decoded["attr_indx"] == 4
    assert decoded["ap"] == 1
    assert decoded["pxn"] == 0
    assert decoded["uxn"] == 1
    assert decoded["af"] == 1
    assert decoded["sh"] == 3


def test_table_descriptor_has_no_access_flags() -> None:
    desc = table_descriptor(0xA07000000)
    assert desc == 0xA07000000 | 0b11
    decoded = decode_descriptor(desc)
    assert decoded["ap"] == 0
    assert decoded["pxn"] == 0
    assert decoded["uxn"] == 0


def test_expand_block_to_pages_preserves_attributes() -> None:
    block = 0xA17400000 | (ATTR_WB << 2) | (3 << 6) | (3 << 8) | (1 << 10) | 0b01
    pages = expand_block_to_pages(block)
    assert len(pages) == 512
    for i, desc in enumerate(pages):
        decoded = decode_descriptor(desc)
        assert decoded["kind"] == "page"
        assert decoded["oa"] == hex(0xA17400000 + i * 0x1000)
        assert decoded["attr_indx"] == ATTR_WB
        assert decoded["ap"] == 3
        assert decoded["pxn"] == 0
        assert decoded["uxn"] == 0
        assert desc & ATTR_MASK == block & ATTR_MASK


def test_expand_rejects_non_block() -> None:
    with pytest.raises(ValueError):
        expand_block_to_pages(0xA17400000 | DESC_PAGE)


def test_chunk_span_is_aligned_and_bounded() -> None:
    chunks = chunk_span(0xA07000000, 4096)
    assert chunks == [(0xA07000000, 1024), (0xA07000400, 1024),
                      (0xA07000800, 1024), (0xA07000C00, 1024)]
    odd = chunk_span(0xA07000100, 2000)
    assert all(length <= 1024 for _addr, length in odd)
    assert sum(length for _addr, length in odd) == 2000
    assert odd[0] == (0xA07000100, 0x300)


def test_documented_deny_ranges() -> None:
    assert span_is_denied(0x40000000, 0x40000003) == "flash-window-and-io"
    assert span_is_denied(0x40AA7D00, 0x40AA7D03) == "flash-window-and-io"
    assert span_is_denied(0x47FFFFFF, 0x47FFFFFF) == "flash-window-and-io"
    assert span_is_denied(0xA16C00000, 0xA16C003FF) == "copy1-ram-text"
    assert span_is_denied(0xA02D49000, 0xA02D49007) == "data-tail-stub"
    assert span_is_denied(0xA037A0C00, 0xA037A0CFF) == "region-9"
    assert span_is_denied(0xA07000000, 0xA070003FF) is None
    assert span_is_denied(0x80000000, 0x800003FF) is None


def test_normal_ranges_match_the_camera_range_table() -> None:
    # Flags 0 for 0xA02808000..0xA1A5FFFFF; flags 1 on both sides of it.
    assert span_in_window(0xA02808000, 0xA02808003, list(NORMAL_RANGES)) is not None
    assert span_in_window(0xA1A5FFFFC, 0xA1A5FFFFF, list(NORMAL_RANGES)) is not None
    assert span_in_window(0xA02807FFC, 0xA02807FFF, list(NORMAL_RANGES)) is None
    assert span_in_window(0xA1A600000, 0xA1A600003, list(NORMAL_RANGES)) is None
    # A span must lie fully inside: one byte below the range rejects the span.
    assert span_in_window(0xA02807FFC, 0xA02808003, list(NORMAL_RANGES)) is None
    assert span_in_window(0xA02808000, 0xA1A5FFFFF, list(NORMAL_RANGES)) is not None
    # Every plan address class of the layout is normal.
    for address in (L1_TABLE_PA + 16, MMU_CTX_ADDR, TRIGGER_SLOT, OG_CTRL_ADDR,
                    NEW_L2_PA, NEW_L3_PA, STUB_PA, STAGING_PA_BASE):
        assert span_in_window(address, address + 0x3FF, list(NORMAL_RANGES)) is not None


def test_gate_rejects_write_into_flash_window() -> None:
    plan = Plan()
    plan.add("PX", 0x40AA7D00, b"\xc0\x03\x5f\xd6", "hook-cave")
    with pytest.raises(GateViolation):
        _check_gates(plan)


def test_gate_rejects_unmapped_new_va_before_plan_maps_it() -> None:
    plan = Plan()
    plan.add("PX", 0x80000000, b"\xc0\x03\x5f\xd6", "stub")
    with pytest.raises(GateViolation):
        _check_gates(plan)


def test_gate_rejects_new_va_even_after_l1_entry_is_planned() -> None:
    # Schema 2: the window is never a write target. F033 copies data only for a
    # "normal" address, and 0x80000000 has record flags 1 on the camera.
    plan = Plan()
    plan.add("P3", L1_TABLE_PA + 2 * 8, struct.pack("<Q", table_descriptor(NEW_L2_PA)),
             "l1-entry-2-to-new-l2")
    plan.add("P4", STUB_RUN_VA, b"\xc0\x03\x5f\xd6", "remap-stub")
    with pytest.raises(GateViolation):
        _check_gates(plan)


def test_gate_rejects_not_normal_addresses() -> None:
    for address in (0x80001000, 0x80002000, 0xA02800000, 0xA02807FFC, 0xA1A600000,
                    0x840000000):
        plan = Plan()
        plan.add("PX", address, bytes(4), "probe")
        with pytest.raises(GateViolation):
            _check_gates(plan)


def test_gate_rejects_address_above_normal_memory_limit() -> None:
    plan = Plan()
    plan.add("PX", 0xC40000000, b"\x00" * 8, "too-high")
    with pytest.raises(GateViolation):
        _check_gates(plan)


def test_static_windows_cover_the_documented_reachable_ram() -> None:
    assert span_in_window(0xA065CF000, 0xA065CF03F, list(ri.STATIC_ALLOW)) == "page-tables"
    assert span_in_window(0xA07000000, 0xA07000FFF, list(ri.STATIC_ALLOW)) == "free-ram"


def test_emulator_loader_accepts_every_phase_label() -> None:
    from tools.zr_ram_injector_apply import _ADDR_RE

    for name in (
        "000-P0-0xa05ad53b0-mmu-ctx-total-pages.bin",
        "005-P4-0xa06592000-remap-stub.bin",
        "019-PD-0xa0659e000-cache-padding.bin",
        "027-P7-0xa029de4f8-trigger-pointer-to-stub.bin",
    ):
        match = _ADDR_RE.match(name)
        assert match is not None, name
    assert _ADDR_RE.match("019-PD-0xa0659e000-cache-padding.bin").group(1) == "0xa0659e000"
    assert _ADDR_RE.match("nope.bin") is None


def test_pool_layout_reserves_the_top_of_the_pool() -> None:
    assert OG_CTRL_ADDR == 0xA065CF000
    assert NEW_L2_PA == pool_page_addr(DEFAULT_LIMIT_PAGE) == 0xA06590000
    assert NEW_L3_PA == 0xA06591000
    assert STUB_PA == 0xA06592000
    assert STAGING_PA_BASE == 0xA06593000
    # The reserved range holds the two tables, the stub, 12 staging slots and at
    # least the minimum padding before the control block page.
    free_for_padding = 191 - (DEFAULT_LIMIT_PAGE + 3 + 12)
    assert free_for_padding >= MIN_PADDING_PAGES


def _stub(tmp_path: pathlib.Path, size: int = 32) -> pathlib.Path:
    stub = tmp_path / "stub.bin"
    stub.write_bytes(b"\xc0\x03\x5f\xd6" * (size // 4))
    return stub


@pytest.mark.skipif(not _have_live_inputs(), reason="live receipt, bundle, or firmware absent")
def test_plan_structure_matches_live_page_tables(tmp_path: pathlib.Path) -> None:
    plan = build_plan(
        receipt_path=RECEIPT,
        bundle_path=BUNDLE,
        firmware_path=EG_PATH,
        trigger_pointer=None,
    )
    bundle = json.loads(BUNDLE.read_text(encoding="utf-8"))
    layout = plan.layout
    assert layout["new_l2_pa"] == hex(NEW_L2_PA)
    assert layout["new_l3_pa"] == hex(NEW_L3_PA)
    assert layout["limit_page"] == DEFAULT_LIMIT_PAGE
    assert layout["reserved_pool_pages"] == [DEFAULT_LIMIT_PAGE, 192]

    # P3 rewrites L1[2] only.
    l1 = _write_by_purpose(plan, "l1-entry-2-to-new-l2")
    assert l1.address == L1_TABLE_PA + 16
    assert struct.unpack("<Q", l1.payload)[0] == table_descriptor(NEW_L2_PA)

    # P1/P2 are one page each, written through their identity pool VAs, and the
    # new L2 table has a single table entry.
    l2_table = _write_by_purpose(plan, "new-l2-table")
    assert l2_table.address == NEW_L2_PA
    assert len(l2_table.payload) == 0x1000
    words = struct.unpack("<512Q", l2_table.payload)
    assert words[0] == table_descriptor(NEW_L3_PA)
    assert all(w == 0 for w in words[1:])

    # The fresh L3 maps the stub page once: entry 1 is the read-only executable
    # alias the guest fetches through (the EL1&0 two-range rule makes writable
    # pages XN). Entry 0 stays invalid: F033 writes through the pool VA.
    l3_write = _write_by_purpose(plan, "new-l3-table")
    assert l3_write.address == NEW_L3_PA
    l3_new = struct.unpack("<512Q", l3_write.payload)
    assert l3_new[0] == 0
    run_desc = decode_descriptor(l3_new[1])
    assert run_desc["oa"] == hex(STUB_PA)
    assert run_desc["attr_indx"] == ATTR_WB
    assert run_desc["ap"] == 3 and run_desc["pxn"] == 0 and run_desc["uxn"] == 1
    first_staging = decode_descriptor(l3_new[2])
    assert first_staging["oa"] == hex(STAGING_PA_BASE)
    assert first_staging["ap"] == 1 and first_staging["pxn"] == 1

    # Every hook branch byte sits in its staging page at the right offset, and the
    # staging page is an F033 write to the identity pool VA of that page.
    staging_by_label = {s["label"]: s for s in layout["staging"]}
    for hook in bundle["hooks"]:
        page = int(hook["hook_va"], 16) & ~0xFFF
        entry = staging_by_label[f"page-{page:#x}"]
        write = _write_by_purpose(plan, f"page-{page:#x}")
        rel = int(hook["hook_va"], 16) - page
        assert write.payload[rel:rel + 4].hex() == hook["patch_hex"]
        assert write.address == int(entry["pa"], 16)
    for entry in layout["staging"]:
        assert int(entry["va"], 16) < NORMAL_RANGES[0][0]  # the alias is not a target

    # The request table lists one (hook page VA, staging PA) pair per page and sits
    # in the stub page at +0x400, written through the pool VA.
    table_write = _write_by_purpose(plan, "remap-request-table")
    assert table_write.address == STUB_PA + STUB_TABLE_OFF
    count, magic = struct.unpack("<2I", table_write.payload[:8])
    assert magic == REMAP_TABLE_MAGIC
    assert count == len(layout["staging"]) == len(layout["remap_pairs"])
    pairs = [
        struct.unpack("<2Q", table_write.payload[8 + i * 16 : 24 + i * 16])
        for i in range(count)
    ]
    assert [(hex(va), hex(pa)) for va, pa in pairs] == [
        (p["va"], p["pa"]) for p in layout["remap_pairs"]
    ]
    staging_pa_by_label = {s["label"]: s["pa"] for s in layout["staging"]}
    for va, pa in pairs:
        assert hex(pa) == staging_pa_by_label[f"page-{va:#x}"]
        assert va in {int(h["hook_va"], 16) & ~0xFFF for h in bundle["hooks"]} or (
            va == int(bundle["cave"]["va"], 16) & ~0xFFF
            or va == (int(bundle["cave"]["va"], 16) & ~0xFFF) + 0x1000
        )

    # The chain fields sit at fixed offsets the stub reads after the pairs.
    orig, slot, svabase = struct.unpack_from(
        "<3Q", table_write.payload, TRIGGER_TABLE_OFF - STUB_TABLE_OFF
    )
    assert orig == ORIGINAL_TARGET
    assert slot == 0  # trigger_pointer=None disarms the plan
    assert svabase == STAGING_VA_BASE
    assert len(table_write.payload) <= 0x518 - STUB_TABLE_OFF

    # Nothing in the plan is in a denied window, and every staging PA is sequential.
    for write in plan.writes:
        assert span_is_denied(write.address, write.end) is None
    for n, entry in enumerate(layout["staging"]):
        assert int(entry["va"], 16) == STAGING_VA_BASE + n * 0x1000
        assert int(entry["pa"], 16) == STAGING_PA_BASE + n * 0x1000

    # The plan cannot be runnable without the stub and the trigger.
    doc = plan_to_dict(plan)
    assert doc["runnable"] is False
    assert any("stub binary missing" in b for b in doc["blockers"])
    assert any("blocked_on_trigger" in b for b in doc["blockers"])


@pytest.mark.skipif(not _have_live_inputs(), reason="live receipt, bundle, or firmware absent")
def test_plan_becomes_runnable_with_stub_and_trigger(tmp_path: pathlib.Path) -> None:
    stub = _stub(tmp_path)
    plan = build_plan(
        receipt_path=RECEIPT,
        bundle_path=BUNDLE,
        firmware_path=EG_PATH,
        stub_path=stub,
        trigger_pointer=TRIGGER_POINTER,
    )
    doc = plan_to_dict(plan)
    assert doc["runnable"] is True
    assert doc["blockers"] == []
    assert doc["schema"] == "c200-ram-injector-plan/2"
    for phase in ("P0", "P1", "P2", "P3", "P4", "P5", "P6", "PD", "P7", "P8"):
        assert phase in doc["phases"]

    # Phase order: reserve first, padding last before the trigger.
    phases = [w.phase for w in plan.writes]
    assert phases[0] == "P0" and phases[-2:] == ["P7", "P8"]
    first_pd = phases.index("PD")
    assert all(p in ("P0", "P1", "P2", "P3", "P4", "P5", "P6") for p in phases[:first_pd])
    assert all(p == "PD" for p in phases[first_pd:-2])

    # The reserve: the pool limit, then whole bitmap bytes of the reserved range.
    total = _write_by_purpose(plan, "mmu-ctx-total-pages")
    assert total.address == MMU_CTX_ADDR + MMU_CTX_TOTAL_OFF
    assert struct.unpack("<I", total.payload)[0] == DEFAULT_LIMIT_PAGE
    bits = _write_by_purpose(plan, "mmu-ctx-reserved-bits")
    first_byte = DEFAULT_LIMIT_PAGE // 8
    assert bits.address == MMU_CTX_ADDR + MMU_CTX_BITMAP_OFF + first_byte
    assert bits.payload == b"\xff" * (24 - first_byte)
    assert len(bits.payload) == 8 and bits.end < MMU_CTX_ADDR + MMU_CTX_BITMAP_OFF + 24

    stub_write = _write_by_purpose(plan, "remap-stub")
    assert stub_write.address == STUB_PA
    assert len(stub_write.payload) == 32

    trigger = _write_by_purpose(plan, "trigger-pointer-to-stub")
    assert trigger.address == TRIGGER_POINTER
    assert struct.unpack("<Q", trigger.payload)[0] == STUB_RUN_VA

    # The arming write is the next 0x94FE command: one zero byte into the
    # padding pages, so it changes no byte.
    arming = _write_by_purpose(plan, "arming-write")
    assert arming.payload == b"\x00"
    assert arming.address == int(plan.layout["padding"]["pa_base"], 16)
    assert span_in_window(arming.address, arming.end, list(NORMAL_RANGES)) is not None

    ctrl = _write_by_purpose(plan, "og-ctrl-block")
    assert len(ctrl.payload) == CTRL_BLOCK_LEN == 0x54
    magic, magic_inv, safe_mode = struct.unpack("<3I", ctrl.payload[:12])
    assert magic == 0x4F473332
    assert magic_inv == 0xB0B8CCCD
    assert safe_mode == 0
    assert struct.unpack_from("<I", ctrl.payload, CTRL_FAILS_OFF)[0] == 0
    # The word at +0x44 is `hook_enable`. Without a mask, all 21 sites are on. The 3
    # hit counters after it start at 0.
    assert struct.unpack_from("<I", ctrl.payload, CTRL_HOOK_ENABLE_OFF)[0] == ALL_HOOK_MASK == 0x1FFFFF
    assert ctrl.payload[CTRL_HOOK_ENABLE_OFF + 4 :] == bytes(12)

    # The padding: one write per pass over the reserved padding pages, all zeros,
    # each ending right before the control block page.
    padding = plan.layout["padding"]
    passes = [w for w in plan.writes if w.purpose == "cache-padding"]
    assert len(passes) == DEFAULT_PADDING_PASSES == padding["passes"]
    assert int(padding["pa_base"], 16) == STAGING_PA_BASE + len(plan.layout["staging"]) * 0x1000
    for write in passes:
        assert write.address == int(padding["pa_base"], 16)
        assert write.end + 1 == OG_CTRL_ADDR
        assert set(write.payload) == {0}
    assert padding["bytes_per_pass"] == padding["pages"] * 0x1000
    assert padding["total_bytes"] == padding["bytes_per_pass"] * padding["passes"]
    assert padding["total_bytes"] >= 1_000_000, "about 1 MiB of distinct lines per session"

    # Every write target is a normal identity RAM address.
    for write in plan.writes:
        assert span_in_window(write.address, write.end, list(NORMAL_RANGES)) is not None

    # The request table carries the chain fields, which the stub reads at +0x500.
    table_write = _write_by_purpose(plan, "remap-request-table")
    orig, slot, svabase = struct.unpack_from(
        "<3Q", table_write.payload, TRIGGER_TABLE_OFF - STUB_TABLE_OFF
    )
    assert orig == ORIGINAL_TARGET
    assert slot == TRIGGER_SLOT
    assert svabase == STAGING_VA_BASE

    # Every packet respects the F033 limit and the read-back rule.
    for packet in doc["packets"]:
        assert packet["length"] <= 1024
        assert packet["verify_with"] == "F032"
    assert sum(p["length"] for p in doc["packets"]) == doc["total_bytes"]

    # The trigger slot sits below the .data deny rule and inside the writable
    # .data window, so one F033 packet can arm it.
    assert span_is_denied(TRIGGER_SLOT, TRIGGER_SLOT + 7) is None
    assert span_in_window(TRIGGER_SLOT, TRIGGER_SLOT + 7, list(ri.STATIC_ALLOW)) == "data-fnptr"


@pytest.mark.skipif(not _have_live_inputs(), reason="live receipt, bundle, or firmware absent")
def test_plan_hash_is_deterministic_and_covers_every_packet(tmp_path: pathlib.Path) -> None:
    def build() -> dict:
        return plan_to_dict(build_plan(
            receipt_path=RECEIPT, bundle_path=BUNDLE, firmware_path=EG_PATH,
            stub_path=_stub(tmp_path), trigger_pointer=TRIGGER_POINTER,
        ))

    first, second = build(), build()
    assert first["plan_sha256"] == second["plan_sha256"]
    assert len(first["plan_sha256"]) == 64
    other = plan_to_dict(build_plan(
        receipt_path=RECEIPT, bundle_path=BUNDLE, firmware_path=EG_PATH,
        stub_path=_stub(tmp_path), trigger_pointer=TRIGGER_POINTER, safe_mode=1,
    ))
    # A different payload (safe_mode) changes a packet hash and so the plan hash.
    assert other["plan_sha256"] != first["plan_sha256"]
    # The plan hash is the digest of the packets and the checks, not of the labels.
    bound = {k: first[k] for k in ("packets", "preconditions", "post_trigger_checks")}
    import hashlib
    assert first["plan_sha256"] == hashlib.sha256(
        json.dumps(bound, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


@pytest.mark.skipif(not _have_live_inputs(), reason="live receipt, bundle, or firmware absent")
def test_plan_writes_the_ram_mode_record_after_the_control_block(tmp_path: pathlib.Path) -> None:
    """Design N: the plan writes the sensor-mode record of design N on the page of the
    control block, after the block and before the padding passes."""
    plan = build_plan(
        receipt_path=RECEIPT, bundle_path=BUNDLE, firmware_path=EG_PATH,
        stub_path=_stub(tmp_path), trigger_pointer=TRIGGER_POINTER,
    )
    bundle = json.loads(BUNDLE.read_text(encoding="utf-8"))
    record = _write_by_purpose(plan, "og-mode-record")
    assert record.phase == "P6"
    assert record.address == OG_CTRL_ADDR + RAM_RECORD_CTRL_OFF == OG_CTRL_ADDR + 0x80
    assert len(record.payload) == MODE_RECORD_WORDS * 2 == 376
    assert record.payload == bytes.fromhex(bundle["ram_record"]["hex"])
    assert record.end < OG_CTRL_ADDR + 0x400
    # The block ends before the record starts. Both are normal RAM addresses.
    ctrl = _write_by_purpose(plan, "og-ctrl-block")
    assert len(ctrl.payload) == CTRL_BLOCK_LEN and ctrl.end < record.address
    assert span_in_window(record.address, record.end, list(NORMAL_RANGES)) is not None
    purposes = [w.purpose for w in plan.writes]
    assert (
        purposes.index("og-ctrl-block") < purposes.index("og-mode-record")
        < purposes.index("cache-padding")
    )
    # The padding passes bring the record to memory with the block, before the trigger.
    doc = plan_to_dict(plan)
    record_index = [w.purpose for w in plan.writes].index("og-mode-record")
    assert record_index in [int(i) for i in doc["post_padding_verify"]]
    layout = plan.layout["ram_record"]
    assert (layout["address"], layout["length"]) == (hex(record.address), len(record.payload))
    assert layout["sha256"] == hashlib.sha256(record.payload).hexdigest()
    assert layout["sha256"] == bundle["ram_record"]["sha256"]
    # The padding passes end right before the page of the block: they do not overwrite it.
    for write in plan.writes:
        if write.purpose == "cache-padding":
            assert write.end < OG_CTRL_ADDR


def test_plan_refuses_a_bundle_without_the_ram_record(tmp_path: pathlib.Path) -> None:
    """Without the record the 2 sites of the group `mode` would hand out zeros from the
    page of the control block. The plan builder refuses such a bundle."""
    bundle = json.loads(BUNDLE.read_text(encoding="utf-8"))
    del bundle["ram_record"]
    path = tmp_path / "bundle.json"
    path.write_text(json.dumps(bundle), encoding="utf-8")
    with pytest.raises(ValueError, match="ram_record"):
        build_plan(
            receipt_path=RECEIPT, bundle_path=path, firmware_path=EG_PATH,
            stub_path=_stub(tmp_path), trigger_pointer=TRIGGER_POINTER,
        )


@pytest.mark.skipif(not _have_live_inputs(), reason="live receipt, bundle, or firmware absent")
def test_hook_mask_is_the_mask_word_of_the_control_block_and_changes_the_plan_hash(
    tmp_path: pathlib.Path,
) -> None:
    def build(hook_mask):
        plan = build_plan(
            receipt_path=RECEIPT, bundle_path=BUNDLE, firmware_path=EG_PATH,
            stub_path=_stub(tmp_path), trigger_pointer=TRIGGER_POINTER, hook_mask=hook_mask,
        )
        return plan, plan_to_dict(plan)

    plan_all, doc_all = build("all")
    plan_cc, doc_cc = build("cc,plan,ce")
    plan_none, doc_none = build("none")
    # A text and its number give the same plan.
    assert build(0x6E)[1]["plan_sha256"] == doc_cc["plan_sha256"]
    assert build(ri.ALL_HOOK_MASK)[1]["plan_sha256"] == doc_all["plan_sha256"]
    # A mask is another plan. The owner approves each mask by its own hash.
    assert len({doc_all["plan_sha256"], doc_cc["plan_sha256"], doc_none["plan_sha256"]}) == 3

    # Only the mask word of the control block differs.
    plans = (plan_all, plan_cc, plan_none)
    blocks = [_write_by_purpose(p, "og-ctrl-block").payload for p in plans]
    assert [len(block) for block in blocks] == [CTRL_BLOCK_LEN] * 3
    assert len({block[:CTRL_HOOK_ENABLE_OFF] for block in blocks}) == 1
    assert [
        struct.unpack_from("<I", block, CTRL_HOOK_ENABLE_OFF)[0] for block in blocks
    ] == [ALL_HOOK_MASK, 0x6E, 0]
    # Every other write is the same.
    others = [[w for w in p.writes if w.purpose != "og-ctrl-block"] for p in plans]
    assert others[0] == others[1] == others[2]
    # The padding passes come after P6. They bring the mask word to memory with the block.
    phases = [w.phase for w in plan_cc.writes]
    assert phases.index("P6") < phases.index("PD") < phases.index("P7")

    enable = plan_cc.layout["hook_enable"]
    assert (enable["offset"], enable["value"], enable["text"]) == ("0x44", "0x6e", "cc,plan,ce")
    assert enable["sites_on"] == [
        "cluster_c_select",
        "cluster_c_374",
        "cluster_c_fallback",
        "plan_6064x3432",
        "cluster_e_6064x3432",
    ]
    assert len(enable["sites_off"]) == 16
    assert doc_cc["layout"]["hook_enable"] == enable
    assert plan_none.layout["hook_enable"]["text"] == "none"
    assert plan_all.layout["hook_enable"]["sites_off"] == []

    # A value outside the 21 sites, or a name that is neither a site nor a group, is refused.
    for bad in (0x200000, -1, 1 << 21, "0x200000", "t6", "", "!all"):
        with pytest.raises(ValueError):
            build(bad)

@pytest.mark.skipif(not _have_live_inputs(), reason="live receipt, bundle, or firmware absent")
def test_camera_preconditions_and_post_checks(tmp_path: pathlib.Path) -> None:
    doc = plan_to_dict(build_plan(
        receipt_path=RECEIPT, bundle_path=BUNDLE, firmware_path=EG_PATH,
        stub_path=_stub(tmp_path), trigger_pointer=TRIGGER_POINTER,
    ))
    pre = {p["name"]: p for p in doc["preconditions"]}
    assert pre["trigger-slot-is-stock"]["equals_hex"] == struct.pack("<Q", ORIGINAL_TARGET).hex()
    assert pre["l1-entry-2-is-free"]["address"] == hex(L1_TABLE_PA + 16)
    assert pre["l1-entry-2-is-free"]["equals_hex"] == "00" * 8
    assert pre["pool-limit-is-stock"]["equals_hex"] == struct.pack("<I", 192).hex()
    assert pre["reserved-pool-bits-are-free"]["address"] == hex(
        MMU_CTX_ADDR + MMU_CTX_BITMAP_OFF + DEFAULT_LIMIT_PAGE // 8)
    assert pre["reserved-pool-bits-are-free"]["equals_hex"] == "00" * 8
    assert pre["control-block-magic-is-absent"]["not_equals_hex"] == struct.pack(
        "<II", 0x4F473332, 0xB0B8CCCD).hex()
    # Every precondition read is a normal address too (F032 reads only there).
    for item in doc["preconditions"]:
        address = int(item["address"], 16)
        assert span_in_window(address, address + int(item["length"]) - 1, list(NORMAL_RANGES))

    post = {c["name"]: c for c in doc["post_trigger_checks"]}
    assert post["trigger-slot-restored"]["equals_hex"] == struct.pack("<Q", ORIGINAL_TARGET).hex()
    assert post["stub-done"]["equals_hex"] == struct.pack("<I", REMAP_TABLE_MAGIC).hex()
    assert post["stub-fails"]["address"] == hex(OG_CTRL_ADDR + CTRL_FAILS_OFF)
    assert post["stub-fails"]["equals_hex"] == "00" * 4
    assert post["pool-limit-is-plan"]["equals_hex"] == struct.pack("<I", DEFAULT_LIMIT_PAGE).hex()
    for idx in (3, 5, 7, 8, 9):
        check = post[f"l2-block-{idx}-is-split-table"]
        assert check["descriptor_type"] == "table"
        assert check["table_pa_below"] == hex(pool_page_addr(DEFAULT_LIMIT_PAGE))
    hooks = [c for c in doc["post_trigger_checks"] if c["name"].startswith("hook-page-")]
    assert len(hooks) == len(doc["layout"]["remap_pairs"])
    for check, pair in zip(hooks, doc["layout"]["remap_pairs"]):
        assert check["hook_va"] == pair["va"] and check["equals_pa"] == pair["pa"]

    # The padding is verified again after it ran: the critical writes are listed.
    assert doc["post_padding_verify"] == [
        w["index"] for w in doc["writes"]
        if w["phase"] in ("P0", "P1", "P2", "P3", "P4", "P5", "P6", "PD")
    ]


@pytest.mark.skipif(not _have_live_inputs(), reason="live receipt, bundle, or firmware absent")
def test_limit_page_moves_the_whole_layout(tmp_path: pathlib.Path) -> None:
    # The highest limit on a bitmap byte boundary that leaves the minimum padding.
    # The staged pages of the bundle take the room: 12 pages gave 160 and 14 give 152.
    staged = len(build_plan(
        receipt_path=RECEIPT, bundle_path=BUNDLE, firmware_path=EG_PATH,
        stub_path=_stub(tmp_path), trigger_pointer=TRIGGER_POINTER,
    ).layout["staging"])
    first_padding_page = 3 + staged
    limit = (OG_CTRL_POOL_PAGE - MIN_PADDING_PAGES - first_padding_page) // 8 * 8
    plan = build_plan(
        receipt_path=RECEIPT, bundle_path=BUNDLE, firmware_path=EG_PATH,
        stub_path=_stub(tmp_path), trigger_pointer=TRIGGER_POINTER, limit_page=limit,
    )
    layout = plan.layout
    assert layout["new_l2_pa"] == hex(pool_page_addr(limit))
    assert layout["stub_pa"] == hex(pool_page_addr(limit + 2))
    assert layout["padding"]["pa_base"] == hex(pool_page_addr(limit + first_padding_page))
    assert layout["padding"]["pages"] == OG_CTRL_POOL_PAGE - limit - first_padding_page
    total = _write_by_purpose(plan, "mmu-ctx-total-pages")
    assert struct.unpack("<I", total.payload)[0] == limit
    # One byte of the bitmap for each 8 pages from the limit up to the control block.
    bits = _write_by_purpose(plan, "mmu-ctx-reserved-bits")
    assert bits.address == MMU_CTX_ADDR + MMU_CTX_BITMAP_OFF + limit // 8
    assert bits.payload == b"\xff" * (OG_CTRL_POOL_PAGE // 8 + 1 - limit // 8)
    # The next byte boundary has no room for the minimum padding.
    with pytest.raises(ValueError, match="padding pages left"):
        build_plan(
            receipt_path=RECEIPT, bundle_path=BUNDLE, firmware_path=EG_PATH,
            stub_path=_stub(tmp_path), trigger_pointer=TRIGGER_POINTER, limit_page=limit + 8,
        )


@pytest.mark.skipif(not _have_live_inputs(), reason="live receipt, bundle, or firmware absent")
def test_limit_page_validation(tmp_path: pathlib.Path) -> None:
    # Too high: no room for the tables, the stub and the minimum padding.
    with pytest.raises(ValueError):
        build_plan(receipt_path=RECEIPT, bundle_path=BUNDLE, firmware_path=EG_PATH,
                   stub_path=_stub(tmp_path), trigger_pointer=TRIGGER_POINTER, limit_page=176)
    # Not a bitmap byte boundary: a blind store could clear a live allocation bit.
    with pytest.raises(ValueError):
        build_plan(receipt_path=RECEIPT, bundle_path=BUNDLE, firmware_path=EG_PATH,
                   stub_path=_stub(tmp_path), trigger_pointer=TRIGGER_POINTER, limit_page=130)
    with pytest.raises(ValueError):
        build_plan(receipt_path=RECEIPT, bundle_path=BUNDLE, firmware_path=EG_PATH,
                   stub_path=_stub(tmp_path), trigger_pointer=TRIGGER_POINTER, limit_page=192)


@pytest.mark.skipif(not _have_live_inputs(), reason="live receipt, bundle, or firmware absent")
def test_padding_passes_can_be_disabled_for_the_emulator(tmp_path: pathlib.Path) -> None:
    plan = build_plan(
        receipt_path=RECEIPT, bundle_path=BUNDLE, firmware_path=EG_PATH,
        stub_path=_stub(tmp_path), trigger_pointer=TRIGGER_POINTER, padding_passes=0,
    )
    assert not [w for w in plan.writes if w.purpose == "cache-padding"]
    assert plan.layout["padding"]["passes"] == 0
    assert plan.layout["padding"]["total_bytes"] == 0
    doc = plan_to_dict(plan)
    assert "PD" not in doc["phases"]
    # The plan hash changes with the padding: an approval binds to one plan.
    full = plan_to_dict(build_plan(
        receipt_path=RECEIPT, bundle_path=BUNDLE, firmware_path=EG_PATH,
        stub_path=_stub(tmp_path), trigger_pointer=TRIGGER_POINTER,
    ))
    assert doc["plan_sha256"] != full["plan_sha256"]


@pytest.mark.skipif(not _have_live_inputs(), reason="live receipt, bundle, or firmware absent")
def test_safe_mode_plan_sets_flag(tmp_path: pathlib.Path) -> None:
    stub = _stub(tmp_path, size=4)
    plan = build_plan(
        receipt_path=RECEIPT,
        bundle_path=BUNDLE,
        firmware_path=EG_PATH,
        stub_path=stub,
        trigger_pointer=TRIGGER_POINTER,
        safe_mode=1,
    )
    ctrl = _write_by_purpose(plan, "og-ctrl-block")
    assert struct.unpack("<3I", ctrl.payload[:12])[2] == 1


def _mmu_ctx(limit: int, bitmap: bytes) -> bytes:
    """0x48 bytes of `mmu_ctx`: header, pool limit at +0x10, bitmap at +0x14."""
    ctx = bytearray(0x48)
    struct.pack_into("<I", ctx, 0x10, limit)
    ctx[0x14 : 0x14 + len(bitmap)] = bitmap
    return bytes(ctx)


def test_reserve_problem_accepts_the_schema_two_reserve() -> None:
    from tools.zr_ram_injector_apply import reserve_problem

    bitmap = bytearray(24)
    bitmap[0] = 0x1F  # five stock pages in use below the limit
    bitmap[16:24] = b"\xff" * 8
    assert reserve_problem(_mmu_ctx(128, bytes(bitmap)), 128) is None


def test_reserve_problem_rejects_the_old_one_page_reserve() -> None:
    from tools.zr_ram_injector_apply import reserve_problem

    bitmap = bytearray(24)
    bitmap[23] = 0x80  # page 191 only: the schema 1 reserve
    problem = reserve_problem(_mmu_ctx(191, bytes(bitmap)), 128)
    assert problem is not None
    assert "limit 191 (plan 128)" in problem
    assert "reserved bits 0000000000000080" in problem


def test_reserve_problem_rejects_a_cleared_bit_and_a_short_read() -> None:
    from tools.zr_ram_injector_apply import reserve_problem

    bitmap = bytearray(24)
    bitmap[16:24] = b"\xff" * 8
    bitmap[19] = 0x7F  # one cleared bit inside the reserve
    problem = reserve_problem(_mmu_ctx(128, bytes(bitmap)), 128)
    assert problem is not None
    assert "ffffff7fffffffff" in problem
    assert "short mmu_ctx read" in reserve_problem(_mmu_ctx(128, bytes(bitmap))[:0x30], 128)


class _FakeMem:
    """Byte store behind the QTest face of a fake session."""

    def __init__(self) -> None:
        self.mem: dict[int, int] = {}

    def write(self, addr: int, data: bytes) -> None:
        for offset, byte in enumerate(data):
            self.mem[addr + offset] = byte

    def read_bytes(self, addr: int, size: int) -> bytes:
        return bytes(self.mem.get(addr + i, 0) for i in range(size))

    def read_u32(self, addr: int) -> int:
        return struct.unpack("<I", self.read_bytes(addr, 4))[0]

    def read_u64(self, addr: int) -> int:
        return struct.unpack("<Q", self.read_bytes(addr, 8))[0]


class _FakeSession:
    """The least of `QemuSession` that the remap proof touches.

    It has no gdb face and no QMP face on purpose: the proof must not stop the
    VM, and it must not touch the gdb connection.
    """

    def __init__(self) -> None:
        self.qt = _FakeMem()


_PAIRS = ((0x40707000, 0xA06593000), (0x40F30000, 0xA06597000))
_HOOK_OFFSET = 0xB88
_CAVE_VA = 0x40AA7D00
_CAVE_HEX = "d503201f" * 8
_STOCK_BASE = 0xA16C00000  # copy1 PA of VA 0x40000000


def _verify_world(tmp_path: pathlib.Path) -> tuple[_FakeSession, pathlib.Path]:
    """A session and a plan dir that show a correct remap of two hook pages."""
    from tools.zr_ram_injector import (
        CTRL_CALLS_OFF as CALLS_OFF,
    )
    from tools.zr_ram_injector import (
        CTRL_DONE_OFF as DONE_OFF,
    )
    from tools.zr_ram_injector import (
        CTRL_FAILS_OFF as FAILS_OFF,
    )
    from tools.zr_ram_injector import (
        L1_TABLE_PA,
        L2_CODE_TABLE_PA,
        MMU_CTX_ADDR,
        MMU_POOL_BASE,
        OG_CTRL_ADDR,
        ORIGINAL_TARGET,
        REMAP_TABLE_MAGIC,
        TRIGGER_SLOT,
    )
    from tools.zr_ram_injector_apply import TOUCHED_L2

    sess = _FakeSession()
    qt = sess.qt
    qt.write(L1_TABLE_PA + 8, struct.pack("<Q", L2_CODE_TABLE_PA | 0b11))
    # Five touched blocks, each split into its own fresh pool page 17..21.
    for number, index in enumerate(TOUCHED_L2):
        l3_pa = MMU_POOL_BASE + (17 + number) * 0x1000
        qt.write(L2_CODE_TABLE_PA + index * 8, struct.pack("<Q", l3_pa | 0b11))
    for va, pa in _PAIRS:
        number = TOUCHED_L2.index((va >> 21) & 0x1FF)
        l3_pa = MMU_POOL_BASE + (17 + number) * 0x1000
        qt.write(l3_pa + ((va >> 12) & 0x1FF) * 8, struct.pack("<Q", pa | 0b11))
    # The first page of each split block keeps its stock bytes: its L3 entry
    # maps the stock page. The block below (0x40200000) stays a 2 MiB block.
    for number, index in enumerate(TOUCHED_L2):
        l3_pa = MMU_POOL_BASE + (17 + number) * 0x1000
        qt.write(l3_pa, struct.pack("<Q", (_STOCK_BASE + index * 0x200000) | 0b11))
    qt.write(L2_CODE_TABLE_PA + 1 * 8, struct.pack("<Q", (_STOCK_BASE + 0x200000) | 0x01 | (3 << 6)))
    # mmu_ctx: 17 stock pages and 5 new ones in use, pages 128..191 reserved.
    ctx = bytearray(0x48)
    struct.pack_into("<I", ctx, 0x10, 128)
    ctx[0x14:0x17] = b"\xff\xff\x3f"
    ctx[0x24:0x2C] = b"\xff" * 8
    qt.write(MMU_CTX_ADDR, bytes(ctx))
    hook = {
        "name": "fake",
        "hook_va": hex(_PAIRS[1][0] + _HOOK_OFFSET),
        "patch_hex": "d503201f",
    }
    # The reads are physical: the patched bytes sit at the staging PAs.
    qt.write(_PAIRS[1][1] + _HOOK_OFFSET, bytes.fromhex(hook["patch_hex"]))
    qt.write(0xA06595000 + (_CAVE_VA & 0xFFF), bytes.fromhex(_CAVE_HEX))
    qt.write(L2_CODE_TABLE_PA + 5 * 8, struct.pack("<Q", (MMU_POOL_BASE + 18 * 0x1000) | 0b11))
    qt.write(MMU_POOL_BASE + 18 * 0x1000 + ((_CAVE_VA >> 12) & 0x1FF) * 8,
             struct.pack("<Q", 0xA06595000 | 0b11))
    bundle = tmp_path / "bundle.json"
    bundle.write_text(
        json.dumps({"hooks": [hook], "cave": {"va": hex(_CAVE_VA), "hex": _CAVE_HEX}}),
        encoding="utf-8",
    )
    firmware = tmp_path / "eg.b"
    firmware.write_bytes(bytes(0x41200000 - 0x40160000 + 64))
    qt.write(OG_CTRL_ADDR, struct.pack("<III", 0x4F473332, 0xB0B8CCCD, 0))
    qt.write(OG_CTRL_ADDR + DONE_OFF, struct.pack("<I", REMAP_TABLE_MAGIC))
    qt.write(OG_CTRL_ADDR + CALLS_OFF, struct.pack("<I", 1))
    qt.write(OG_CTRL_ADDR + FAILS_OFF, struct.pack("<I", 0))
    qt.write(TRIGGER_SLOT, struct.pack("<Q", ORIGINAL_TARGET))
    plan_dir = tmp_path / "plan"
    plan_dir.mkdir()
    (plan_dir / "plan.json").write_text(
        json.dumps(
            {
                "schema": "c200-ram-injector-plan/2",
                "layout": {
                    "limit_page": 128,
                    "remap_pairs": [{"va": hex(va), "pa": hex(pa)} for va, pa in _PAIRS],
                },
            }
        ),
        encoding="utf-8",
    )
    return sess, plan_dir


def _verify(
    sess: _FakeSession, plan_dir: pathlib.Path, *, ctrl_dropped: bool = False
) -> dict[str, Any]:
    from tools.zr_ram_injector_apply import verify_remap_live

    return verify_remap_live(
        sess,
        plan_dir,
        firmware_path=plan_dir.parent / "eg.b",
        bundle_path=plan_dir.parent / "bundle.json",
        ctrl_dropped=ctrl_dropped,
    )


def test_verify_remap_live_runs_the_whole_verifier(tmp_path: pathlib.Path) -> None:
    """The unit tests must execute the emulator verifier: a `NameError` in it
    cost one emulator session on 2026-12-04."""
    sess, plan_dir = _verify_world(tmp_path)
    out = _verify(sess, plan_dir)
    assert out["pool_limit"] == 128
    assert out["pool_used_bits"] == 22
    assert out["reserved_bits_after_hex"] == "ff" * 8
    assert out["og_ctrl"]["fails"] == 0
    assert len(out["l3_checks"]) == 2 and all(c["points_to_staging"] for c in out["l3_checks"])
    by_name = {c["name"]: c for c in out["va_checks"]}
    assert by_name["fake"]["pa"] == hex(0xA06597000 + _HOOK_OFFSET)
    assert by_name["fake"]["walk"] == "page_4k" and by_name["fake"]["patched_live"]
    assert by_name["cave"]["pa"] == hex(0xA06595000 + (_CAVE_VA & 0xFFF))
    untouched = {c["va"]: c for c in out["va_checks"] if c["name"] == "untouched"}
    assert len(untouched) == 6
    # 0x40200000 is the first page of a block that the plan does not touch.
    assert untouched["0x40200000"]["walk"] == "block_2m"
    assert untouched["0x40200000"]["pa"] == hex(_STOCK_BASE + 0x200000)
    # The other five are the first pages of the split blocks.
    assert all(c["walk"] == "page_4k" for va, c in untouched.items() if va != "0x40200000")
    assert untouched["0x41200000"]["pa"] == hex(_STOCK_BASE + 9 * 0x200000)
    assert out["trigger_slot_after"] == "0x4085a670"


def test_verify_remap_live_reports_stub_failures(tmp_path: pathlib.Path) -> None:
    from tools.zr_ram_injector import CTRL_FAILS_OFF as FAILS_OFF
    from tools.zr_ram_injector import OG_CTRL_ADDR

    sess, plan_dir = _verify_world(tmp_path)
    sess.qt.write(OG_CTRL_ADDR + FAILS_OFF, struct.pack("<I", 1))
    with pytest.raises(RuntimeError, match="1 failed remap pair"):
        _verify(sess, plan_dir)


def test_verify_remap_live_sees_a_block_that_was_not_split(tmp_path: pathlib.Path) -> None:
    from tools.zr_ram_injector import L2_CODE_TABLE_PA

    sess, plan_dir = _verify_world(tmp_path)
    sess.qt.write(L2_CODE_TABLE_PA + 9 * 8, struct.pack("<Q", 0xA17AC00000 | 0x01 | (3 << 6)))
    with pytest.raises(RuntimeError, match=r"L2\[9\] was not split"):
        _verify(sess, plan_dir)


def test_verify_remap_live_sees_a_hook_that_maps_the_stock_page(tmp_path: pathlib.Path) -> None:
    from tools.zr_ram_injector import MMU_POOL_BASE

    from tools.zr_ram_injector_apply import TOUCHED_L2

    sess, plan_dir = _verify_world(tmp_path)
    va, stock_pa = _PAIRS[0][0], 0xA16C00000 + 3 * 0x200000
    l3_pa = MMU_POOL_BASE + (17 + TOUCHED_L2.index(3)) * 0x1000
    sess.qt.write(l3_pa + ((va >> 12) & 0x1FF) * 8, struct.pack("<Q", stock_pa | 0b11))
    with pytest.raises(RuntimeError, match="!= staging"):
        _verify(sess, plan_dir)


def test_walk_refuses_a_missing_l1_table(tmp_path: pathlib.Path) -> None:
    from tools.zr_ram_injector import L1_TABLE_PA

    from tools.zr_ram_injector_apply import _walk_va

    qt = _FakeMem()
    with pytest.raises(RuntimeError, match="is not a table"):
        _walk_va(qt, 0x40F30000)
    qt.write(L1_TABLE_PA + 8, struct.pack("<Q", 0xA06511000 | 0b11))
    qt.write(0xA06511000 + 7 * 8, struct.pack("<Q", 0xA17AE00000 | 0x01 | (3 << 6)))
    # A block keeps its offset: the low 21 bits of the VA select the byte.
    assert _walk_va(qt, 0x40F30123) == (0xA17AE00000 + (0x40F30123 & 0x1FFFFF), "block_2m")
    assert 0x40F30123 & 0x1FFFFF == 0x130123
    assert _walk_va(qt, 0x40FFFFFF) == (0xA17AE00000 + 0x1FFFFF, "block_2m")
    # L1[0] covers 0x00000000..0x3FFFFFFF and is still zero.
    with pytest.raises(RuntimeError, match="is not a table"):
        _walk_va(qt, 0x1000)


def test_verify_remap_live_handles_the_zeroed_control_block_of_the_fail_safe_run(
    tmp_path: pathlib.Path,
) -> None:
    from tools.zr_ram_injector import CTRL_BLOCK_LEN
    from tools.zr_ram_injector import OG_CTRL_ADDR

    sess, plan_dir = _verify_world(tmp_path)
    # Without the flag a zeroed control block is a failure: the stub left no trace.
    with pytest.raises(RuntimeError, match="was not zeroed"):
        _verify(sess, plan_dir, ctrl_dropped=True)
    sess.qt.write(OG_CTRL_ADDR, bytes(CTRL_BLOCK_LEN))
    with pytest.raises(RuntimeError, match="did not record the stub run"):
        _verify(sess, plan_dir)
    out = _verify(sess, plan_dir, ctrl_dropped=True)
    assert out["og_ctrl"] == {"dropped": True}
    assert out["trigger_slot_after"] == "0x4085a670"


def test_plan_pages_missing_names_the_pages_a_plan_does_not_remap(tmp_path: pathlib.Path) -> None:
    """The emulator takes the plan and the bundle as 2 inputs. The plan must remap each
    page that the bundle patches: the hook sites and the cave."""
    from tools.zr_ram_injector_apply import bundle_pages, plan_pages_missing

    bundle = {
        "hooks": [
            {"name": "nctg_height_3402", "hook_va": "0x40707dc4"},
            {"name": "af_crop_fwd", "hook_va": "0x4124ec54"},
            {"name": "af_plane_fwd", "hook_va": "0x4124ebe0"},
        ],
        "cave": {"va": "0x40aa7d00", "bytes": 2712},
    }
    # 2 sites in one page count once. The cave of 2712 B from 0x40AA7D00 ends in the next page.
    assert bundle_pages(bundle) == {0x40707000, 0x4124E000, 0x40AA7000, 0x40AA8000}

    def plan(name: str, pages: list[int]) -> pathlib.Path:
        folder = tmp_path / name
        folder.mkdir()
        (folder / "plan.json").write_text(
            json.dumps(
                {
                    "layout": {
                        "remap_pairs": [
                            {"va": hex(page), "pa": "0xa06593000"} for page in pages
                        ]
                    }
                }
            )
        )
        return folder

    full = plan("full", [0x40707000, 0x40AA8000, 0x40AA7000, 0x4124E000])
    assert plan_pages_missing(full, bundle) == []
    short = plan("short", [0x40707000, 0x40AA7000])
    assert plan_pages_missing(short, bundle) == [0x40AA8000, 0x4124E000]
    bare = tmp_path / "bare"
    bare.mkdir()
    (bare / "plan.json").write_text("{}")
    assert plan_pages_missing(bare, bundle) == [0x40707000, 0x40AA7000, 0x40AA8000, 0x4124E000]


@pytest.mark.skipif(not _have_live_inputs(), reason="live receipt, bundle, or firmware absent")
def test_a_plan_of_the_live_bundle_remaps_each_page_of_the_bundle() -> None:
    """The plans of the live bundle pass. A plan of the bundle before it names the pages
    that came in with the new sites (design P: 0x4124E000 and 0x4124F000)."""
    from tools.zr_ram_injector_apply import plan_pages_missing

    bundle = json.loads(BUNDLE.read_text())
    for name in ("p-all", "p-noblock-af", "p-mode-af", "p-old13-af"):
        plan_dir = REPO_ROOT / "build" / f"ram-injector-mask-{name}"
        if not (plan_dir / "plan.json").is_file():
            pytest.skip(f"build/ram-injector-mask-{name} absent")
        assert plan_pages_missing(plan_dir, bundle) == [], name
    # The real case of TH23 r02: a plan of design N with the bundle of design P names the
    # 2 pages that came in with the AF sites. With the bundle of design N the plan passes.
    old_dir = REPO_ROOT / "build" / "ram-injector-mask-n-all"
    if (old_dir / "plan.json").is_file():
        assert plan_pages_missing(old_dir, bundle) == [0x4124E000, 0x4124F000]
        old_bundle = REPO_ROOT / "build" / "og-bundle-design-n-20261206" / "patch_bundle.json"
        if old_bundle.is_file():
            assert plan_pages_missing(old_dir, json.loads(old_bundle.read_text())) == []
