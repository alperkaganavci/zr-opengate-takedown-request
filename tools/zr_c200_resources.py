#!/usr/bin/env python3
"""Offline C 2.00 resource capture planner, registry verifier, deny-list validator, and Flash ROM framer.

Pure stdlib module with zero USB or camera imports. Uses `runs/usb/read_image.py` command
lines, slices Span A (0x540000 B) and Span B (0x300000 B), verifies registry drift before
accepting spans, and enforces the `VA 0x4085CD74` deny list plus Region 9 (`0xA037A0C00`).
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import struct

REGISTRY_RECORD_SIZE = 0x30
REGISTRY_RECORD_STRUCT = struct.Struct("<IIQQQII")


@dataclass(frozen=True)
class ResourceSpec:
    item_id: int
    group_id: int
    name: str
    flash_addr: int
    bank_size: int
    content_bytes: int
    live_ram_ptr: int
    has_generation_word: bool = False
    span: str = "span_a"


C200_RESOURCES: tuple[ResourceSpec, ...] = (
    ResourceSpec(0x09, 0x09, "default_settings_0x09", 0x46580000, 0x20000, 0x1FFFC, 0xA037A0C00, span="flash_default"),
    ResourceSpec(0x0A, 0x0A, "resource_0x0a", 0x465A0000, 0x20000, 0x20000, 0xA1D4E3D78, span="span_a"),
    ResourceSpec(0x0B, 0x0B, "resource_0x0b", 0x465C0000, 0x20000, 0x20000, 0xA1D4C3D78, span="span_a"),
    ResourceSpec(0x0C, 0x0C, "sequence_resource_0x0c", 0x465E0000, 0x260000, 0x200000, 0xA2533DC00, has_generation_word=True, span="span_b"),
    ResourceSpec(0x0D, 0x0D, "sequence_resource_0x0d", 0x46840000, 0xA0000, 0x24DC6, 0xA2559DC00, has_generation_word=True, span="span_b"),
    ResourceSpec(0x13, 0x13, "parameter_group_0x13", 0x46DE0000, 0x20000, 0x1FFFC, 0xA1D403D80, span="span_a"),
    ResourceSpec(0x43, 0x14, "orientation_resource_0x43", 0x46E00100, 0x100, 0x100, 0xA1D423E7C, span="span_a"),
    ResourceSpec(0x50, 0x18, "integrity_0x50", 0x46F20000, 0x20000, 0x15000, 0xA1D3EED80, span="span_a"),
    ResourceSpec(0x56, 0x1E, "integrity_0x56", 0x47040000, 0xC0000, 0xBFFFC, 0xA1D509F78, span="span_a"),
    ResourceSpec(0x5A, 0x22, "integrity_0x5a", 0x472A0000, 0xE0000, 0xC7000, 0xA1D327D80, span="span_a"),
    ResourceSpec(0x62, 0x2A, "integrity_0x62", 0x47C80000, 0x200000, 0x165000, 0xA1D1C2D80, span="span_a"),
    ResourceSpec(0x64, 0x2C, "device_parameters_0x64", 0x47E80000, 0x140000, 0x135000, 0xA1D08DD80, span="span_a"),
)

C200_RESOURCE_BY_ID: dict[int, ResourceSpec] = {r.item_id: r for r in C200_RESOURCES}

REGISTRY_CAPTURE_ADDR = 0xA02942208
REGISTRY_CAPTURE_LEN = 0x1400
REGISTRY_CAPTURE_SEG = 0x400
DEFAULT_REGION9 = (0xA037A0C00, 0x1FFFC)

CAPTURE_SPANS: tuple[tuple[str, int, int, int], ...] = (
    ("reg-registry-now", REGISTRY_CAPTURE_ADDR, REGISTRY_CAPTURE_LEN, REGISTRY_CAPTURE_SEG),
    ("c200-pack-a", 0xA1D08DD80, 0x540000, 0x40000),
    ("c200-seq-0c", 0xA2533DC00, 0x300000, 0x100000),
)


def _format_read_cmd(start: int, length: int, segment: int, label: str) -> str:
    min_len_flag = f"--min-length {segment:#x} " if segment < 0x1000 else ""
    return (
        ".venv/bin/python -I runs/usb/read_image.py "
        f"--start {start:#x} --length {length:#x} --segment {segment:#x} "
        f"{min_len_flag}--label {label} --approve-read"
    )


def check_firmware_gate_exact(
    start: int,
    length: int,
    *,
    region9: tuple[int, int] = DEFAULT_REGION9,
) -> tuple[bool, str | None]:
    """Literal `eg2210_0200i0.b` `VA 0x4085CD74` gate semantics (`lsr x8, x20, #27; cmp x8, #8`)."""
    if length <= 0:
        raise ValueError("length must be positive")
    end = start + length - 1
    if start <= 0xA02D4C000 and end >= 0xA02D49000:
        return False, "data_tail_stub_code"
    if start <= 0xA1822B000 and end >= 0xA16C00000:
        return False, "ram_remapped_text"
    if (start >> 27) <= 8 and (end >> 30) != 0:
        return False, "flash_and_low_io_eg_exact"
    if start <= 0x4649FFFF and (end >> 19) > 0x8C8:
        return False, "flash_subwindow_guard"
    if region9 is not None:
        r9_base, r9_size = region9
        if r9_size > 0 and start <= (r9_base + r9_size - 1) and end >= r9_base:
            return False, "runtime_region9"
    return True, None


def check_outside_deny_list(
    start: int,
    length: int,
    *,
    region9: tuple[int, int] = DEFAULT_REGION9,
) -> tuple[bool, str | None]:
    """Conservative extra guard + exact deny checks (`< 0x480000000` conservative ceiling & Region 9)."""
    if length <= 0:
        raise ValueError("length must be positive")
    end = start + length - 1
    if start <= 0xA02D4C000 and end >= 0xA02D49000:
        return False, "data_tail_stub_code"
    if start <= 0xA1822B000 and end >= 0xA16C00000:
        return False, "ram_remapped_text"
    if start < 0x480000000 and end >= 0x40000000:
        return False, "conservative_extra_guard_flash_and_alias"
    if start <= 0x4649FFFF and end >= 0x46480000:
        return False, "flash_subwindow_guard"
    if region9 is not None:
        r9_base, r9_size = region9
        if r9_size > 0 and start <= (r9_base + r9_size - 1) and end >= r9_base:
            return False, "runtime_region9"
    return True, None


def parse_registry_bytes(data: bytes) -> dict[int, tuple[int, int]]:
    """Parse `0x30`-byte resource registry entries into `{item_id: (base_ptr, length)}`."""
    count = len(data) // REGISTRY_RECORD_SIZE
    out: dict[int, tuple[int, int]] = {}
    for idx in range(count):
        item_id, _unk4, _off, base_ptr, size, _f20, _gid = REGISTRY_RECORD_STRUCT.unpack_from(
            data, idx * REGISTRY_RECORD_SIZE
        )
        out[item_id] = (base_ptr, size)
    return out


def verify_registry_matches_plan(registry_bytes: bytes) -> tuple[bool, list[dict[str, object]]]:
    """Compare a captured resource registry against `C200_RESOURCES` (`base` and `size`)."""
    parsed = parse_registry_bytes(registry_bytes)
    diffs: list[dict[str, object]] = []
    for spec in C200_RESOURCES:
        if spec.item_id not in parsed:
            diffs.append({"id": hex(spec.item_id), "reason": "missing_in_registry"})
            continue
        obs_base, obs_size = parsed[spec.item_id]
        if obs_base != spec.live_ram_ptr or obs_size != spec.content_bytes:
            diffs.append(
                {
                    "id": hex(spec.item_id),
                    "expected_base": hex(spec.live_ram_ptr),
                    "observed_base": hex(obs_base),
                    "expected_size": hex(spec.content_bytes),
                    "observed_size": hex(obs_size),
                }
            )
    return len(diffs) == 0, diffs


def build_capture_plan(*, registry_bytes: bytes | None = None) -> dict[str, object]:
    """Return the validated read-only capture plan, refusing spans on registry drift."""
    registry_verified: bool | None = None
    if registry_bytes is not None:
        ok, diffs = verify_registry_matches_plan(registry_bytes)
        if not ok:
            raise ValueError(f"Registry drift detected; refusing spans: {diffs}")
        registry_verified = True

    spans_out = []
    for label, start, length, seg in CAPTURE_SPANS:
        allowed, blocked_by = check_outside_deny_list(start, length)
        if not allowed:
            raise AssertionError(f"Capture span {label} blocked by {blocked_by}")
        span_entry: dict[str, object] = {
            "label": label,
            "start": hex(start),
            "length": hex(length),
            "segment": hex(seg),
            "bytes": length,
            "outside_deny_list": True,
            "requires_owner_approval": True,
            "suggested_cmd": _format_read_cmd(start, length, seg, label),
        }
        if seg < 0x1000:
            span_entry["min_length"] = hex(seg)
        spans_out.append(span_entry)

    items_out = []
    for spec in C200_RESOURCES:
        allowed, blocked_by = check_outside_deny_list(spec.live_ram_ptr, spec.content_bytes)
        if spec.item_id == 0x09:
            assert not allowed and blocked_by == "runtime_region9"
            continue
        if not allowed:
            raise AssertionError(f"Item {spec.item_id:#x} blocked by {blocked_by}")
        items_out.append(
            {
                "id": hex(spec.item_id),
                "name": spec.name,
                "span": spec.span,
                "flash_addr": hex(spec.flash_addr) if spec.flash_addr is not None else "not known",
                "bank_size": hex(spec.bank_size),
                "content_bytes": hex(spec.content_bytes),
                "live_ram_ptr": hex(spec.live_ram_ptr),
                "outside_deny_list": True,
            }
        )

    return {
        "schema": "c200-resource-capture-plan/2",
        "requires_owner_approval_per_command": True,
        "registry_verified": registry_verified,
        "total_live_content_bytes": sum(r.content_bytes for r in C200_RESOURCES if r.item_id != 0x09),
        "contiguous_spans": spans_out,
        "items": items_out,
    }


def frame_flash_item(
    item_id: int,
    content: bytes,
    *,
    video_capability: bool = False,
    zero_version: bool = False,
) -> bytes:
    """Frame extracted or default item bytes into an exact QEMU Flash ROM bank image."""
    if item_id not in C200_RESOURCE_BY_ID:
        raise KeyError(f"Unknown C 2.00 resource ID {item_id:#x}")
    spec = C200_RESOURCE_BY_ID[item_id]
    if len(content) != spec.content_bytes:
        raise ValueError(
            f"Item {item_id:#x} expects {spec.content_bytes} content bytes, got {len(content)}"
        )

    payload = bytearray(content)
    if item_id == 0x09 and video_capability:
        payload[0x124] = 1
    if item_id == 0x64 and zero_version and len(payload) > 0x117AB6:
        payload[0x117AB4:0x117AB6] = b"\x00\x00"

    if spec.bank_size == spec.content_bytes:
        return bytes(payload)

    if spec.has_generation_word:
        pad_len = spec.bank_size - spec.content_bytes - 8
        if pad_len < 0:
            raise ValueError("Invalid generation-framed bank size")
        return bytes(payload) + (b"\xff" * pad_len) + struct.pack("<I", 0) + b"ENDM"

    pad_len = spec.bank_size - spec.content_bytes - 4
    if pad_len < 0:
        raise ValueError("Invalid ENDM-framed bank size")
    return bytes(payload) + (b"\xff" * pad_len) + b"ENDM"


def _extract_span(span_bytes: bytes, span_name: str, base_ptr: int, expected_len: int) -> dict[int, bytes]:
    if len(span_bytes) != expected_len:
        raise ValueError(f"{span_name} expects {expected_len:#x} ({expected_len}) bytes, got {len(span_bytes):#x}")
    out: dict[int, bytes] = {}
    for spec in C200_RESOURCES:
        if spec.span != span_name:
            continue
        off = spec.live_ram_ptr - base_ptr
        if off < 0 or off + spec.content_bytes > len(span_bytes):
            raise ValueError(f"Item {spec.item_id:#x} out of {span_name} bounds")
        out[spec.item_id] = span_bytes[off : off + spec.content_bytes]
    return out


def extract_items_from_pack_a(pack_a_bytes: bytes) -> dict[int, bytes]:
    """Slice all 9 Span A items (`0x0A`, `0x0B`, `0x13`, `0x43`, `0x50`, `0x56`, `0x5A`, `0x62`, `0x64`) from `0x540000` B."""
    _, start, length, _ = CAPTURE_SPANS[1]
    return _extract_span(pack_a_bytes, "span_a", start, length)


def extract_items_from_span_b(span_b_bytes: bytes) -> dict[int, bytes]:
    """Slice Span B items (`0x0C`, `0x0D`) from `0x300000` B."""
    _, start, length, _ = CAPTURE_SPANS[2]
    return _extract_span(span_b_bytes, "span_b", start, length)


def build_qemu_loader_args(rom_files: dict[int, Path]) -> list[str]:
    """Validate non-overlapping Flash addresses and emit QEMU `-device loader` args."""
    spans: list[tuple[int, int, int]] = []
    args: list[str] = []
    for item_id in sorted(rom_files):
        if item_id not in C200_RESOURCE_BY_ID:
            raise KeyError(f"Unknown resource ID {item_id:#x}")
        spec = C200_RESOURCE_BY_ID[item_id]
        path = rom_files[item_id]
        size = path.stat().st_size if path.is_file() else spec.bank_size
        start = spec.flash_addr
        end = start + size
        spans.append((start, end, item_id))
        args.extend(["-device", f"loader,file={path},addr={start:#x},force-raw=on"])

    spans.sort()
    for (a_start, a_end, a_id), (b_start, _b_end, b_id) in zip(spans, spans[1:]):
        if a_end > b_start:
            raise ValueError(
                f"Overlapping Flash loaders: {a_id:#x} ({a_start:#x}..{a_end:#x}) "
                f"vs {b_id:#x} ({b_start:#x})"
            )
    return args


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="C 2.00 resource capture plan and Flash framer")
    sub = ap.add_subparsers(dest="cmd", required=True)
    plan_p = sub.add_parser("plan", help="Print validated offline capture plan")
    plan_p.add_argument("--registry", type=Path, default=None, help="Verify spans against captured 0x1400 B registry")
    frame_p = sub.add_parser("frame", help="Frame captured spans into QEMU Flash ROM images")
    frame_p.add_argument("--registry", type=Path, default=None, help="Verify spans against same-boot registry first")
    frame_p.add_argument("--pack-a", type=Path, required=True)
    frame_p.add_argument("--span-b", type=Path, required=True)
    frame_p.add_argument("--item09-rom", type=Path, required=True)
    frame_p.add_argument("--out-dir", type=Path, required=True)
    frame_p.add_argument("--video-capability", action="store_true")
    args = ap.parse_args(argv)

    reg_bytes = args.registry.read_bytes() if args.registry is not None else None
    if args.cmd == "plan":
        print(json.dumps(build_capture_plan(registry_bytes=reg_bytes), indent=2))
        return 0

    if reg_bytes is not None:
        ok, diffs = verify_registry_matches_plan(reg_bytes)
        if not ok:
            raise SystemExit(f"Registry drift detected; refusing spans: {diffs}")

    pack_items = extract_items_from_pack_a(args.pack_a.read_bytes())
    span_b_items = extract_items_from_span_b(args.span_b.read_bytes())
    item09_raw = args.item09_rom.read_bytes()[: C200_RESOURCE_BY_ID[0x09].content_bytes]

    args.out_dir.mkdir(parents=True, exist_ok=True)
    rom_map: dict[int, Path] = {}
    manifest: dict[str, dict[str, object]] = {}
    all_contents = {0x09: item09_raw, **pack_items, **span_b_items}
    for item_id, raw in sorted(all_contents.items()):
        framed = frame_flash_item(
            item_id, raw, video_capability=(item_id == 0x09 and args.video_capability)
        )
        out_p = args.out_dir / f"zr-c200-item-{item_id:02x}.bin"
        out_p.write_bytes(framed)
        rom_map[item_id] = out_p
        manifest[hex(item_id)] = {
            "file": out_p.name,
            "flash_addr": hex(C200_RESOURCE_BY_ID[item_id].flash_addr),
            "bytes": len(framed),
            "sha256": hashlib.sha256(framed).hexdigest(),
        }
    loader_args = build_qemu_loader_args(rom_map)
    (args.out_dir / "c200-roms-manifest.json").write_text(
        json.dumps({"items": manifest, "loader_args": loader_args}, indent=2) + "\n",
        encoding="utf-8",
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
