#!/usr/bin/env python3
"""Offline page-table walk simulator for the C 2.00 RAM-only injector plan.

The plan never writes the code page tables itself: the stub calls the firmware
remap routine ``0x413867D8``, which splits each touched 2 MiB block into an L3
table and installs one 4 KiB page descriptor. This module replays that result
against the live Step 1 tables: it applies the plan's new ``0x80000000`` window
(phases P1..P3) and the stub's remap pairs, then walks VAs exactly as the MMU
would and reports the final PA and descriptor attributes.

It is pure offline: no USB, no camera, no firmware file changed.
"""
from __future__ import annotations

import json
import struct
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent

# Layout constants, mirrored from tools.zr_ram_injector (import would create a
# cycle in tests that monkeypatch nothing, so the values are asserted equal).
# Plan schema 2 reserves pool pages 128..191: L2 table 128, L3 table 129, stub 130.
MMU_POOL_BASE = 0xA06510000
PLAN_LIMIT_PAGE = 128
NEW_L2_PA = MMU_POOL_BASE + PLAN_LIMIT_PAGE * 0x1000
NEW_L3_PA = MMU_POOL_BASE + (PLAN_LIMIT_PAGE + 1) * 0x1000
STUB_PA = MMU_POOL_BASE + (PLAN_LIMIT_PAGE + 2) * 0x1000
STUB_RUN_VA = 0x80001000  # read-only executable alias of the stub page (L3 entry 1)

L1_IDX_SHIFT = 30
L2_IDX_SHIFT = 21
L3_IDX_SHIFT = 12

DESC_TABLE = 0b11
DESC_BLOCK = 0b01
DESC_PAGE = 0b11


@dataclass
class WalkResult:
    va: int
    pa: int
    attr_indx: int
    ap: int
    pxn: int
    uxn: int
    via: str  # "block_2m", "split_page", "new_window"

    def as_dict(self) -> dict[str, object]:
        return {
            "va": hex(self.va),
            "pa": hex(self.pa),
            "attr_indx": self.attr_indx,
            "ap": self.ap,
            "pxn": self.pxn,
            "uxn": self.uxn,
            "via": self.via,
        }


@dataclass
class SimulatedWalk:
    """Live Step 1 tables plus the plan's P1..P3 window and the remap pairs."""

    l1: dict[int, dict[str, Any]] = field(default_factory=dict)
    l2_code: dict[int, dict[str, Any]] = field(default_factory=dict)
    new_l3: dict[int, dict[str, Any]] = field(default_factory=dict)
    split_pages: dict[int, dict[str, Any]] = field(default_factory=dict)

    def translate(self, va: int) -> WalkResult | None:
        """Walk ``va`` through the simulated tables, or None when unmapped."""
        l1 = self.l1.get(va >> L1_IDX_SHIFT)
        if l1 is None:
            return None
        if l1["kind"] == "block_1g":
            return WalkResult(
                va=va,
                pa=l1["oa"] + (va & 0x3FFFFFFF),
                attr_indx=l1["attr_indx"],
                ap=l1["ap"],
                pxn=l1["pxn"],
                uxn=l1["uxn"],
                via="block_1g",
            )
        table_pa = l1["next_table_pa"]
        if table_pa == NEW_L2_PA:
            entry = self.new_l3.get((va >> L3_IDX_SHIFT) & 0x1FF)
            if entry is None:
                return None
            return WalkResult(
                va=va,
                pa=entry["pa"],
                attr_indx=entry["attr_indx"],
                ap=entry["ap"],
                pxn=entry["pxn"],
                uxn=entry["uxn"],
                via="new_window",
            )
        block = self.l2_code.get((va >> L2_IDX_SHIFT) & 0x1FF)
        if block is None or block.get("kind") != "block_2m":
            return None
        page = self.split_pages.get(va & ~0xFFF)
        if page is not None:
            return WalkResult(
                va=va,
                pa=page["pa"],
                attr_indx=block["attr_indx"],
                ap=block["ap"],
                pxn=block["pxn"],
                uxn=block["uxn"],
                via="split_page",
            )
        return WalkResult(
            va=va,
            pa=block["oa"] + (va & 0x1FFFFF),
            attr_indx=block["attr_indx"],
            ap=block["ap"],
            pxn=block["pxn"],
            uxn=block["uxn"],
            via="block_2m",
        )


def _entry(raw: dict[str, Any]) -> dict[str, Any]:
    out = dict(raw)
    for key in ("va", "next_table_pa", "oa"):
        if key in out:
            out[key] = int(str(out[key]), 16)
    return out


def load_live_tables(receipt: dict[str, Any]) -> tuple[dict[int, dict[str, Any]],
                                                       dict[int, dict[str, Any]]]:
    """Decode the receipt's L1 entries and the L2 code blocks into int-keyed maps."""
    l1: dict[int, dict[str, Any]] = {}
    for key, raw in (receipt.get("l1_nonzero_entries") or {}).items():
        entry = _entry(raw)
        l1[entry["va"] >> L1_IDX_SHIFT] = entry
    l2_code: dict[int, dict[str, Any]] = {}
    for raw in (receipt.get("l2_code_selected") or {}).values():
        entry = _entry(raw)
        l2_code[entry["index"]] = entry
    return l1, l2_code


def _L1_BASE(receipt: dict[str, Any]) -> int:
    return int(str(receipt["mmu_ctx"]["ttbr0_ptr"]), 16)


def apply_plan_files(
    receipt_path: Path,
    plan_path: Path,
    payloads_dir: Path | None = None,
) -> SimulatedWalk:
    """Load a receipt and plan.json (+ payload files) and replay the plan.

    ``plan.json`` carries hashes only, so the bodies come from the payload files
    written next to it (``write_payloads``) unless ``payloads_dir`` is given.
    """
    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    if payloads_dir is None:
        payloads_dir = plan_path.parent

    l1, l2_code = load_live_tables(receipt)
    walk = SimulatedWalk(l1=l1, l2_code=l2_code)

    def payload_of(write_index: int) -> bytes:
        info = plan["writes"][write_index]
        path = payloads_dir / (
            "%03d-%s-%s-%s.bin" % (write_index, info["phase"], info["address"],
                                   info["purpose"])
        )
        return path.read_bytes()

    by_purpose = {w["purpose"]: i for i, w in enumerate(plan["writes"])}

    l1_write = plan["writes"][by_purpose["l1-entry-2-to-new-l2"]]
    l1_index = (int(str(l1_write["address"]), 16) - _L1_BASE(receipt)) // 8
    desc = struct.unpack("<Q", payload_of(by_purpose["l1-entry-2-to-new-l2"]))[0]
    assert desc & DESC_TABLE == DESC_TABLE and (desc & ~0xFFF) == NEW_L2_PA, (
        "P3 must point L1[2] at the new L2 table"
    )
    l1[l1_index] = {"kind": "table", "next_table_pa": NEW_L2_PA}

    l3_payload = payload_of(by_purpose["new-l3-table"])
    for index, word in enumerate(struct.unpack("<512Q", l3_payload)):
        if word == 0:
            continue
        assert word & DESC_PAGE == DESC_PAGE, f"new L3 entry {index} is not a page"
        walk.new_l3[index] = {
            "pa": word & 0x0000FFFFFFFFF000,
            "attr_indx": (word >> 2) & 0x7,
            "ap": (word >> 6) & 0x3,
            "pxn": (word >> 53) & 0x1,
            "uxn": (word >> 54) & 0x1,
        }

    table = payload_of(by_purpose["remap-request-table"])
    count, magic = struct.unpack("<2I", table[:8])
    assert magic == 0x524D5031, "request table magic must match the stub"
    for i in range(count):
        va_hook, pa_stage = struct.unpack_from("<2Q", table, 8 + i * 16)
        walk.split_pages[va_hook] = {"pa": pa_stage}
    return walk
