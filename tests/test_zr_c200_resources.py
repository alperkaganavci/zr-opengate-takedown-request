"""Unit tests for C 2.00 resource capture planner, registry verifier, deny list, and Flash framer."""
from __future__ import annotations

import pathlib
import struct
import sys

import pytest

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.zr_c200_resources import (
    C200_RESOURCES,
    C200_RESOURCE_BY_ID,
    REGISTRY_RECORD_SIZE,
    REGISTRY_RECORD_STRUCT,
    build_capture_plan,
    build_qemu_loader_args,
    check_firmware_gate_exact,
    check_outside_deny_list,
    extract_items_from_pack_a,
    extract_items_from_span_b,
    frame_flash_item,
    parse_registry_bytes,
    verify_registry_matches_plan,
)


def _synth_registry() -> bytearray:
    buf = bytearray(0x1400)
    for spec in C200_RESOURCES:
        off = spec.item_id * REGISTRY_RECORD_SIZE
        REGISTRY_RECORD_STRUCT.pack_into(
            buf, off, spec.item_id, 0, 0, spec.live_ram_ptr, spec.content_bytes, 0, spec.group_id
        )
    return buf


def test_deny_list_selftest_and_region9() -> None:
    # A6 required allowed addresses
    assert check_outside_deny_list(0xA02942208, 0x1400) == (True, None)
    assert check_outside_deny_list(0xA1D08DD80, 0x540000) == (True, None)
    assert check_outside_deny_list(0xA2533DC00, 0x300000) == (True, None)

    # A6 required denied addresses
    for addr in (0xA037A0C00, 0xA16C00000, 0xA02D49000, 0xA0000000):
        ok, reason = check_outside_deny_list(addr, 0x400)
        assert not ok, f"Expected {addr:#x} to be denied, got allow"
        assert reason is not None

    # Exact eg2210_0200i0.b gate difference at 0xA0000000 (lsr #27 vs 0x480000000)
    assert check_firmware_gate_exact(0xA037A0C00, 0x400) == (False, "runtime_region9")
    assert check_firmware_gate_exact(0xA0000000, 0x400) == (True, None)


def test_registry_verification_and_drift_refusal() -> None:
    reg = _synth_registry()
    parsed = parse_registry_bytes(bytes(reg))
    assert parsed[0x0A] == (0xA1D4E3D78, 0x20000)
    assert parsed[0x0D] == (0xA2559DC00, 0x24DC6)
    ok, diffs = verify_registry_matches_plan(bytes(reg))
    assert ok and diffs == []

    plan = build_capture_plan(registry_bytes=bytes(reg))
    assert plan["requires_owner_approval_per_command"] is True
    assert plan["registry_verified"] is True
    assert len(plan["contiguous_spans"]) == 3
    for span in plan["contiguous_spans"]:
        cmd = str(span["suggested_cmd"])
        assert "runs/usb/read_image.py" in cmd
        for flag in ("--start", "--length", "--segment", "--label", "--approve-read"):
            assert flag in cmd
        if span["label"] == "reg-registry-now":
            assert "--min-length 0x400" in cmd
            assert span["min_length"] == "0x400"

    # Mutate item 0x0D pointer by 0x1000 -> must refuse spans
    off_0d = 0x0D * REGISTRY_RECORD_SIZE
    struct.pack_into("<Q", reg, off_0d + 0x10, 0xA2559EC00)
    ok2, diffs2 = verify_registry_matches_plan(bytes(reg))
    assert not ok2 and diffs2[0]["id"] == "0xd"
    with pytest.raises(ValueError, match="Registry drift detected"):
        build_capture_plan(registry_bytes=bytes(reg))


def test_span_a_and_span_b_slicing_and_framing(tmp_path: pathlib.Path) -> None:
    buf_a = bytearray(0x540000)
    for spec in C200_RESOURCES:
        if spec.span != "span_a":
            continue
        off = spec.live_ram_ptr - 0xA1D08DD80
        buf_a[off : off + 4] = struct.pack("<I", spec.item_id)
    sliced_a = extract_items_from_pack_a(bytes(buf_a))
    assert set(sliced_a.keys()) == {0x0A, 0x0B, 0x13, 0x43, 0x50, 0x56, 0x5A, 0x62, 0x64}

    buf_b = bytearray(0x300000)
    for spec in C200_RESOURCES:
        if spec.span != "span_b":
            continue
        off = spec.live_ram_ptr - 0xA2533DC00
        buf_b[off : off + 4] = struct.pack("<I", spec.item_id)
    sliced_b = extract_items_from_span_b(bytes(buf_b))
    assert set(sliced_b.keys()) == {0x0C, 0x0D}

    rom_map: dict[int, pathlib.Path] = {}
    for iid, spec in C200_RESOURCE_BY_ID.items():
        raw = b"\xaa" * spec.content_bytes
        framed = frame_flash_item(iid, raw, video_capability=(iid == 0x09))
        assert len(framed) == spec.bank_size
        if iid in (0x0C, 0x0D):
            assert framed[-8:] == struct.pack("<I", 0) + b"ENDM"
        elif iid in (0x0A, 0x0B, 0x43):
            assert framed == raw
        else:
            assert framed[-4:] == b"ENDM"
        p = tmp_path / f"item-{iid:02x}.bin"
        p.write_bytes(framed)
        rom_map[iid] = p

    loader_args = build_qemu_loader_args(rom_map)
    assert len(loader_args) == len(C200_RESOURCE_BY_ID) * 2


def test_real_captured_registry_matches_plan_if_present() -> None:
    p = REPO_ROOT / "captures" / "read-0xa02942208-5120-reg-registry.bin"
    if not p.is_file():
        pytest.skip("captured 0x1400 B registry not present locally")
    ok, diffs = verify_registry_matches_plan(p.read_bytes())
    assert ok, f"Captured registry mismatches: {diffs}"
