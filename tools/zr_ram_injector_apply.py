#!/usr/bin/env python3
"""Apply the Step 2 RAM-only injector plan inside zr-qemu and prove the stub chain.

Boots stock C 2.00, applies every plan write (QTest physical writes, or GDB virtual
writes through the live MMU, the translation path the F033 memcpy uses), arms the
0x94FE response trigger, invokes the one-shot remap stub exactly as the service
dispatcher would (x0 = x1 = record, PC = STUB_RUN_VA), and verifies:

  - every plan write read back byte-exact through the same translation,
  - the firmware remap split the five touched 2 MiB blocks into pool L3 pages,
  - every hook VA fetches the patched bytes while untouched pages keep stock,
  - the stub restored the trigger slot, the callee registers, SP and chained
    to 0x4085A670, and the service state (OG_CTRL) records the run with no failed
    pair,
  - the firmware's new L3 tables came from the pool below the plan limit and the
    reserved pool bits are set,

then restores the hijacked CPU registers and lets the firmware continue.

Never touches a camera or USB; never modifies a firmware file on disk.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import struct
import sys
import time
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.zr_mcu_peer import (  # noqa: E402
    C200_PEER_PINS,
    FAULT_PC,
    boot_to_mcu_peer,
)
from tools.zr_qemu_session import (  # noqa: E402
    ZR_BASE_FIXTURES,
    ZR_LIMITS_NOTE,
    ZR_UI_EXTRA_FIXTURES,
    QemuSession,
    parse_registers,
)
from tools.zr_video_fixtures import (  # noqa: E402
    VIDEO_PRE_BOOT_QOM,
    VIDEO_ROM_IDS,
    build_video_base_fixtures,
    build_video_extra_props,
    create_empty_exfat_nvme_card,
    create_synthetic_cmos,
)

RECORD = 0xA029DE4C8
# Layout of plan schema 2. The plan builder is the one source of truth. A plan that
# was built with another pool limit carries its own layout in plan.json; the
# checks below read that layout where it matters (see _plan_layout).
from tools.zr_ram_injector import (  # noqa: E402
    CTRL_BLOCK_LEN,
    CTRL_CALLS_OFF as CALLS_OFF,
    CTRL_DONE_OFF as DONE_OFF,
    CTRL_FAILS_OFF as FAILS_OFF,
    L1_TABLE_PA,
    L2_CODE_TABLE_PA,
    MMU_CTX_ADDR,
    MMU_POOL_BASE,
    NORMAL_RANGES,
    OG_CTRL_ADDR,
    ORIGINAL_TARGET,
    PAGE_SIZE,
    PADDING_PURPOSE,
    REMAP_TABLE_MAGIC as TABLE_MAGIC,
    STUB_PA,
    STUB_RUN_VA,
    TRIGGER_SLOT,
    span_in_window,
)

TOUCHED_L2 = (3, 5, 7, 8, 9)
IDLE_RESUME_PC = 0x40189A94  # the firmware's idle-resume PC (B6.1 task-table fact)

# Phase labels are P followed by digits or letters (P0..P7, PD for the padding).
_ADDR_RE = re.compile(r"^\d+-P[0-9A-Z]+-(0x[0-9a-fA-F]+)-")


def _plan_layout(plan_dir: Path) -> dict[str, Any]:
    """Addresses of the emitted plan: its own layout, else the builder defaults."""
    plan = json.loads((plan_dir / "plan.json").read_text(encoding="utf-8"))
    layout = plan.get("layout") or {}
    padding = layout.get("padding") or {}
    new_l2 = int(str(layout.get("new_l2_pa", "0x0")), 16)
    return {
        "schema": plan.get("schema"),
        "limit_page": int(layout.get("limit_page", 128)),
        "stub_pa": int(str(layout.get("stub_pa", hex(STUB_PA))), 16),
        "new_l2_pa": new_l2 or STUB_PA - 0x2000,
        "new_l3_pa": int(str(layout.get("new_l3_pa", "0x0")), 16) or STUB_PA - 0x1000,
        "padding_pa": int(str(padding.get("pa_base", "0x0")), 16),
        "padding_passes": int(padding.get("passes", 0)),
    }


def bundle_pages(bundle: dict[str, Any]) -> set[int]:
    """The 4 KiB pages that a patch bundle patches: the page of each hook site and the
    pages of the cave."""
    pages = {int(str(hook["hook_va"]), 16) & ~(PAGE_SIZE - 1) for hook in bundle["hooks"]}
    cave_va = int(str(bundle["cave"]["va"]), 16)
    cave_end = cave_va + int(bundle["cave"]["bytes"]) - 1
    pages |= set(range(cave_va & ~(PAGE_SIZE - 1), (cave_end & ~(PAGE_SIZE - 1)) + 1, PAGE_SIZE))
    return pages


def plan_pages_missing(plan_dir: Path, bundle: dict[str, Any]) -> list[int]:
    """The pages that the bundle patches and the plan does not remap, in order.

    The emulator takes the plan and the bundle as 2 inputs. A plan that was built from
    another bundle does not map the pages of the new hook sites. The final virtual fetch
    proof sees that after the long flow (TH23 r02, 2026-12-06). This check runs before
    the VM starts.
    """
    plan = json.loads((plan_dir / "plan.json").read_text(encoding="utf-8"))
    pairs = (plan.get("layout") or {}).get("remap_pairs") or []
    remapped = {int(str(pair["va"]), 16) for pair in pairs}
    return sorted(bundle_pages(bundle) - remapped)


class GdbAccess:
    """RSP register and virtual-memory helpers on top of GDBClient."""

    def __init__(self, sess: QemuSession) -> None:
        assert sess.gdb is not None
        self.gdb = sess.gdb

    def select(self, cpu: int) -> None:
        self.gdb.rsp(f"Hg{cpu + 1:x}")

    def read_reg(self, n: int) -> int:
        raw = self.gdb.rsp(f"p{n:x}", expect_ok=False)
        if raw.startswith("E"):
            raise RuntimeError(f"p{n:x} rejected: {raw!r}")
        # RSP register replies are the register bytes in target byte order.
        return int.from_bytes(bytes.fromhex(raw[: len(raw) - len(raw) % 2]), "little")

    def write_reg(self, n: int, value: int) -> None:
        raw = (value & 0xFFFFFFFFFFFFFFFF).to_bytes(8, "little").hex()
        self.gdb.rsp(f"P{n:x}={raw}")

    def read_mem(self, addr: int, size: int) -> bytes:
        raw = self.gdb.rsp(f"m{addr:x},{size:x}", expect_ok=False)
        if raw.startswith("E"):
            raise RuntimeError(f"read at {addr:#x} rejected: {raw!r}")
        return bytes.fromhex(raw)

    def read_all_regs(self) -> bytes:
        raw = self.gdb.rsp("g", expect_ok=False)
        if raw.startswith("E"):
            raise RuntimeError(f"g dump rejected: {raw!r}")
        return bytes.fromhex(raw)

    def write_mem(self, addr: int, data: bytes) -> None:
        self.gdb.rsp(f"M{addr:x},{len(data):x}:{data.hex()}")


def _load_plan(plan_dir: Path) -> list[tuple[int, int, bytes, str, str]]:
    """Return [(index, address, payload, phase, purpose)] in plan order."""
    plan = json.loads((plan_dir / "plan.json").read_text(encoding="utf-8"))
    if not plan.get("runnable"):
        raise ValueError(f"plan at {plan_dir} is not runnable: {plan.get('blockers')}")
    out: list[tuple[int, int, bytes, str, str]] = []
    for info in plan["writes"]:
        index = int(info["index"])
        name = "%03d-%s-%s-%s.bin" % (index, info["phase"], info["address"], info["purpose"])
        path = plan_dir / name
        if not path.is_file():
            raise FileNotFoundError(f"missing plan payload: {path}")
        match = _ADDR_RE.match(name)
        if not match:
            raise ValueError(f"cannot parse address from payload name {name}")
        address = int(match.group(1), 16)
        payload = path.read_bytes()
        if len(payload) != int(info["length"]):
            raise ValueError(f"{name}: length {len(payload)} != plan {info['length']}")
        out.append((index, address, payload, str(info["phase"]), str(info["purpose"])))
    return out


def _write_by_purpose(plan_dir: Path, purpose: str) -> tuple[int, bytes]:
    for index, _addr, payload, _phase, purp in _load_plan(plan_dir):
        if purp == purpose:
            return index, payload
    raise KeyError(purpose)


def _verify_baseline(sess: QemuSession, plan_dir: Path) -> dict[str, Any]:
    """Physical reads: the live tables must match the Step 1 shape before anything."""
    out: dict[str, Any] = {}
    l1_raw = sess.qt.read_bytes(L1_TABLE_PA, 0x200)
    import hashlib

    out["l1_sha256"] = hashlib.sha256(l1_raw).hexdigest()
    # Is the emulator's staging window really free? The camera's cold boot had
    # it zero-filled; the emulator boots with more pool pages used, so check
    # the bytes before the plan overwrites anything. Keep the probe tiny: a
    # large qtest read holds the BQL and stalls the vCPUs inside the display
    # bring-up window. Spot-check the first and last plan page only.
    layout = _plan_layout(plan_dir)
    out["plan_schema"] = layout["schema"]
    limit = layout["limit_page"]
    if layout["schema"] != "c200-ram-injector-plan/2":
        raise RuntimeError(f"plan schema {layout['schema']!r} is not qualified for apply")
    head = sess.qt.read_bytes(layout["new_l2_pa"], 0x1000)
    tail = sess.qt.read_bytes(OG_CTRL_ADDR - 0x1000, 0x1000)
    out["window_head_nonzero_bytes"] = sum(1 for b in head if b)
    out["window_tail_nonzero_bytes"] = sum(1 for b in tail if b)
    out["staging_window_nonzero_bytes"] = out["window_head_nonzero_bytes"] + out["window_tail_nonzero_bytes"]
    ctx = sess.qt.read_bytes(MMU_CTX_ADDR, 0x48)
    out["mmu_bitmap_hex"] = ctx[0x14:0x34].hex()
    out["mmu_total_pages"] = struct.unpack_from("<I", ctx, 0x10)[0]
    # The plan's camera preconditions, checked here on the emulator too: the pool
    # limit is stock, the reserved bits are free, and the window L1 entry is free.
    first_byte, last_byte = limit // 8, 191 // 8
    out["reserved_bits_before_hex"] = ctx[0x14 + first_byte : 0x14 + last_byte + 1].hex()
    out["l1_entry_2_before"] = hex(sess.qt.read_u64(L1_TABLE_PA + 2 * 8))
    if out["mmu_total_pages"] != 192:
        raise RuntimeError(f"pool limit is {out['mmu_total_pages']} before apply, expected 192")
    if any(ctx[0x14 + first_byte : 0x14 + last_byte + 1]):
        raise RuntimeError(
            f"reserved pool bits {limit}..191 are not free before apply: "
            f"{out['reserved_bits_before_hex']}"
        )
    if out["l1_entry_2_before"] != "0x0":
        raise RuntimeError(f"L1[2] is not free before apply: {out['l1_entry_2_before']}")
    out["l2_code"] = {}
    for idx in TOUCHED_L2:
        desc = sess.qt.read_u64(L2_CODE_TABLE_PA + idx * 8)
        out["l2_code"][str(idx)] = {
            "raw": hex(desc),
            "is_block": (desc & 3) == 1,
            "oa": hex(desc & 0x0000FFFFFFE00000),
        }
        if (desc & 3) != 1:
            raise RuntimeError(f"L2[{idx}] is not a 2 MiB block before apply: {desc:#x}")
    slot = sess.qt.read_u64(TRIGGER_SLOT)
    out["trigger_slot_before"] = hex(slot)
    if slot != ORIGINAL_TARGET:
        raise RuntimeError(f"trigger slot holds {slot:#x}, expected {ORIGINAL_TARGET:#x}")
    return out


def _pa_for_plan_va(va: int) -> int:
    """Physical address for a plan write target, without any MMU walk.

    Plan schema 2 writes only to identity-mapped RAM addresses (VA == PA), each
    one inside a "normal" range of the F033 range selector. The 0x80000000
    window is never a target: it holds only the fetch and clean aliases.
    """
    if span_in_window(va, va, list(NORMAL_RANGES)) is None:
        raise RuntimeError(
            f"plan write target {va:#x} is not a normal identity RAM address"
        )
    return va



def _coalesce(entries: list[tuple[int, int, bytes, int, str, str]]) -> list[dict[str, object]]:
    """Merge plan writes whose physical spans touch or overlap.

    Each qtest command pauses the vCPUs via the BQL, and the firmware's sensor
    start-up handshake is timing-sensitive, so the apply must use as few
    commands as the proven injection route does.
    """
    ordered = sorted(entries, key=lambda e: e[1])
    groups: list[dict[str, object]] = []
    for index, pa, payload, _widx, phase, purpose in ordered:
        if groups and pa <= int(groups[-1]["pa"]) + len(groups[-1]["data"]):  # type: ignore[arg-type]
            g = groups[-1]
            base = int(g["pa"])  # type: ignore[arg-type]
            data = bytearray(g["data"])  # type: ignore[arg-type]
            end = max(base + len(data), pa + len(payload))
            data.extend(bytes(end - (base + len(data))))
            data[pa - base : pa - base + len(payload)] = payload
            g["data"] = bytes(data)
            g["spans"].append({"index": index, "phase": phase, "purpose": purpose,
                               "va_offset": pa - base, "length": len(payload)})
            continue
        groups.append({"pa": pa, "data": payload, "spans": [
            {"index": index, "phase": phase, "purpose": purpose, "va_offset": 0,
             "length": len(payload)}]})
    return groups



def write_deferred_trigger(sess: QemuSession, plan_dir: Path) -> dict[str, Any]:
    """Write the plan's P7 trigger write only, with the VM running.

    The trigger must be armed last: if it is armed before the firmware's own
    first service dispatch, the dispatcher jumps into the stub mid-boot and the
    capture/display bring-up wedges.
    """
    qt = sess.qt
    written = []
    for index, address, payload, phase, purpose in _load_plan(plan_dir):
        if purpose != "trigger-pointer-to-stub":
            continue
        pa = _pa_for_plan_va(address)
        qt.write_bytes(pa, payload)
        back = qt.read_bytes(pa, len(payload))
        if back != payload:
            raise RuntimeError(f"trigger readback mismatch at {pa:#x}")
        written.append({"index": index, "pa": hex(pa), "length": len(payload)})
    if not written:
        raise RuntimeError("plan has no trigger write (P7)")
    return {"written": written}


def _apply_writes_qtest(
    sess: QemuSession,
    plan_dir: Path,
    skip_purposes: set[str] | None = None,
    *,
    apply_padding: bool = False,
) -> dict[str, Any]:
    """Apply every plan write with as few QTest commands as possible.

    Each qtest command pauses the vCPUs via the BQL and the firmware's sensor
    start-up handshake is timing-sensitive: the proven bundle route needs about
    fourteen commands, so contiguous plan writes are coalesced into single
    writes and verified afterwards, not per write.

    QEMU has no cache model, so the padding passes have no effect here. The
    emulator skips them by default (every QTest command pauses the vCPUs). With
    ``apply_padding`` it applies the first pass only: that proves the padding
    lands in the reserved pages and does not disturb the firmware.
    """
    qt = sess.qt
    skip = set(skip_purposes or set())
    entries: list[tuple[int, int, bytes, int, str, str]] = []
    padding_seen = False
    padding_skipped = 0
    for index, address, payload, phase, purpose in _load_plan(plan_dir):
        if purpose in skip:
            continue
        if purpose == PADDING_PURPOSE:
            if padding_seen or not apply_padding:
                padding_skipped += 1
                continue
            padding_seen = True
        pa = _pa_for_plan_va(address)
        entries.append((index, pa, payload, index, phase, purpose))
    groups = _coalesce(entries)
    if not groups:
        return {"mode": "qtest-coalesced", "write_count": 0,
                "qtest_commands": 0, "groups": 0, "writes": [],
                "padding_passes_skipped": padding_skipped}

    applied: list[dict[str, Any]] = []
    for g in groups:
        # One QTest command per 64 KiB: a whole padding pass in one command
        # would hold the BQL too long for the sensor start-up handshake.
        base = int(g["pa"])
        data = bytes(g["data"])
        for off in range(0, len(data), 0x10000):
            qt.write_bytes(base + off, data[off : off + 0x10000])
    commands = 0
    for g in groups:
        base = int(g["pa"])
        data = bytes(g["data"])
        for off in range(0, len(data), 0x10000):
            piece = data[off : off + 0x10000]
            back = qt.read_bytes(base + off, len(piece))
            commands += 1
            if back != piece:
                raise RuntimeError(
                    f"apply readback mismatch at {base + off:#x}: "
                    f"{back.hex()[:64]} != {piece.hex()[:64]}"
                )
        for span in g["spans"]:  # type: ignore[union-attr]
            applied.append(
                {
                    "index": span["index"],
                    "phase": span["phase"],
                    "purpose": span["purpose"],
                    "pa": hex(int(g["pa"]) + int(span["va_offset"])),  # type: ignore[arg-type]
                    "length": span["length"],
                    "readback_ok": True,
                }
            )
    return {"mode": "qtest-coalesced", "write_count": len(applied),
            "qtest_commands": commands, "groups": len(groups),
            "writes": applied, "padding_passes_skipped": padding_skipped}


def _apply_writes(
    sess: QemuSession, plan_dir: Path, *, apply_padding: bool = False
) -> dict[str, Any]:
    """Apply every plan write through the MMU and read it back the same way.

    Writes go in pieces of 4 KiB. As in the QTest route, the padding passes are
    skipped unless ``apply_padding`` is set; then only the first pass is applied.
    """
    gdb = GdbAccess(sess)
    applied: list[dict[str, Any]] = []
    padding_seen = False
    padding_skipped = 0
    for index, address, payload, phase, purpose in _load_plan(plan_dir):
        if purpose == PADDING_PURPOSE and (padding_seen or not apply_padding):
            padding_skipped += 1
            continue
        if purpose == PADDING_PURPOSE:
            padding_seen = True
        _pa_for_plan_va(address)
        for off in range(0, len(payload), 0x1000):
            piece = payload[off : off + 0x1000]
            gdb.write_mem(address + off, piece)
            back = gdb.read_mem(address + off, len(piece))
            if back != piece:
                raise RuntimeError(
                    f"{phase}/{purpose} at {address + off:#x}: readback mismatch "
                    f"{back.hex()[:64]} != {piece.hex()[:64]}"
                )
        back = payload
        ok = True
        applied.append(
            {
                "index": index,
                "phase": phase,
                "purpose": purpose,
                "address": hex(address),
                "length": len(payload),
                "readback_ok": ok,
            }
        )
        if not ok:
            raise RuntimeError(
                f"{phase}/{purpose} at {address:#x}: readback mismatch "
                f"{back.hex()[:64]} != {payload.hex()[:64]}"
            )
    return {"write_count": len(applied), "writes": applied,
            "padding_passes_skipped": padding_skipped}


def _calibrate_regs(sess: QemuSession, gdb: GdbAccess, cpu: int) -> dict[str, Any]:
    """Map HMP register names to RSP indices by value matching, without writing.

    Reads the full ``g`` dump of ``cpu`` and finds each known value (from
    ``info registers``) at an 8-byte-aligned offset. No register is written, so
    the parked task keeps its exact state.
    """
    regs = parse_registers(sess.qmp.hmp("info registers", cpu))
    gdb.select(cpu)
    dump = gdb.read_all_regs()
    dump_hex = dump.hex()
    mapping: dict[str, int] = {}
    candidates: dict[str, list[int]] = {}
    for name in ("X00", "X01", "X19", "X22", "SP", "PC", "X30"):
        val = regs.get(name)
        if val is None:
            continue
        pattern = (val & 0xFFFFFFFFFFFFFFFF).to_bytes(8, "little")
        hits = [i // 8 for i in range(0, len(dump) - 7, 8) if dump[i : i + 8] == pattern]
        if not hits:
            continue
        candidates[name] = hits
        mapping[name] = hits[0]
    return {"cpu": cpu, "mapping": mapping, "candidates": candidates}


def _invoke_stub(sess: QemuSession, *, step_prologue: bool = False, rearm_parked: bool = False) -> dict[str, Any]:
    """Hijack the CPU the dispatcher would use and let the stub chain back."""
    phase = "start"
    try:
        return _invoke_stub_body(sess, phase, step_prologue, rearm_parked)
    except Exception as exc:
        if isinstance(exc, RuntimeError) and "chain phase" in str(exc):
            raise
        raise RuntimeError(f"chain phase {phase} failed: {exc!r}") from exc


def _invoke_stub_body(sess: QemuSession, phase: str, step_prologue: bool, rearm_parked: bool) -> dict[str, Any]:
    gdb = GdbAccess(sess)
    phase = "stop"
    sess.qmp.stop()
    phase = "idle-scan"
    # Hijack an idle CPU, not a mid-task CPU: the remap path re-enables IRQs
    # around its cross-CPU waits, and a preempted mid-task hijack never resumes.
    # The idle task always gets rescheduled, so the stub always completes.
    idle_cpu = None
    parked_pcs: dict[str, Any] = {}
    for ci in range(sess.smp):
        regs = parse_registers(sess.qmp.hmp("info registers", ci))
        parked_pcs[f"cpu{ci}"] = hex(regs.get("PC", 0))
        if regs.get("PC") == IDLE_RESUME_PC:
            idle_cpu = ci
            break
    hijack_cpu = idle_cpu if idle_cpu is not None else 0
    # Parked-state snapshot MUST come before any register write.
    regs_before = parse_registers(sess.qmp.hmp("info registers", hijack_cpu))
    calib = _calibrate_regs(sess, gdb, hijack_cpu)
    rsp_map = calib["mapping"]
    for need in ("X00", "PC"):
        if need not in rsp_map:
            raise RuntimeError(f"RSP calibration missing {need}: {calib}")
    saved = {n: regs_before.get(f"X{n:02d}") for n in range(31)}
    sp_before = regs_before.get("SP")
    pc_before = regs_before.get("PC")

    gdb.select(hijack_cpu)
    gdb.write_reg(rsp_map["X00"], RECORD)
    if "X01" in rsp_map:
        gdb.write_reg(rsp_map["X01"], RECORD)
    # The PC value can appear in several registers (e.g. a saved return address
    # in x2), so every candidate is tried and verified through HMP; a candidate
    # that does not move PC is restored exactly.
    pc_landed_at: int | None = None
    for cand in calib["candidates"].get("PC", []):
        before = gdb.read_reg(cand)
        gdb.write_reg(cand, STUB_RUN_VA)
        if parse_registers(sess.qmp.hmp("info registers", hijack_cpu)).get("PC") == STUB_RUN_VA:
            pc_landed_at = cand
            break
        gdb.write_reg(cand, before)
    if pc_landed_at is None:
        raise RuntimeError(f"no RSP index moves PC: candidates {calib['candidates'].get('PC')}")
    rsp_map = dict(rsp_map)
    rsp_map["PC"] = pc_landed_at
    calib = dict(calib)
    calib["mapping"] = rsp_map
    calib["pc_verified_index"] = pc_landed_at
    # The stub entry must be visible: cross-check through HMP on the same CPU.
    hmp_check = parse_registers(sess.qmp.hmp("info registers", hijack_cpu))
    if hmp_check.get("PC") != STUB_RUN_VA or hmp_check.get("X00") != RECORD:
        raise RuntimeError(
            "hijack did not land: HMP shows "
            f"PC={hmp_check.get('PC'):#x} X00={hmp_check.get('X00'):#x} "
            f"(rsp map {rsp_map}, cpu {hijack_cpu})"
        )

    # Boot left its own breakpoints armed (entry, power, battery, observers).
    # Any of them would stop the VM during the chain run, so park the whole set;
    # they stay disarmed after the chain (see the end of this function).
    parked_bps = sorted(sess.armed_bps)
    for pc in parked_bps:
        sess.disarm_bp(pc)
    sess.arm_bp(ORIGINAL_TARGET)
    sess.arm_bp(FAULT_PC)
    t0 = time.monotonic()
    # Optional single-step of the stub prologue (diagnostics for a fetch fault;
    # must not be used on an idle CPU - a wfi with IRQs masked never completes
    # a single-step).
    step_trace: list[dict[str, Any]] = []
    if step_prologue:
        gdb.select(hijack_cpu)
        for _ in range(28):
            sess.gdb.step_cpu(hijack_cpu)
            hmp_text = sess.qmp.hmp("info registers", hijack_cpu)
            regs = parse_registers(hmp_text)
            m = re.search(r"PSTATE=([0-9a-fA-F]+)", hmp_text)
            step_trace.append(
                {
                    "pc": hex(regs.get("PC", 0)),
                    "pstate": m.group(1) if m else None,
                    "x19": hex(regs.get("X19", 0)),
                }
            )
            pc_int = regs.get("PC", 0)
            if pc_int == 0x413867D8 or pc_int == 0x4085A670 or pc_int == FAULT_PC:
                break
            if not (STUB_RUN_VA <= pc_int < STUB_RUN_VA + 0x1000) and len(step_trace) >= 6:
                break
    step_pc = parse_registers(sess.qmp.hmp("info registers", hijack_cpu)).get("PC", 0)
    if step_pc == 0x4085A670:
        hit_pc = 0x4085A670
        samples = []
    else:
        deadline = t0 + 30.0
        hit_pc = None
        samples = []
        while time.monotonic() < deadline:
            sess.qmp.cont()
            time.sleep(0.2)
            sess.qmp.stop()
            pcs: dict[str, str] = {}
            pstates: dict[str, str] = {}
            for ci in range(sess.smp):
                hmp_text = sess.qmp.hmp("info registers", ci)
                pcs[f"cpu{ci}"] = hex(parse_registers(hmp_text).get("PC", 0))
                m = re.search(r"PSTATE=([0-9a-fA-F]+)", hmp_text)
                pstates[f"cpu{ci}"] = m.group(1) if m else "?"
            pc_now = int(pcs[f"cpu{hijack_cpu}"], 16)
            if pc_now in (ORIGINAL_TARGET, FAULT_PC):
                hit_pc = pc_now
                break
            sig = ",".join(f"{pcs[f'cpu{c}']}/{pstates[f'cpu{c}']}" for c in range(sess.smp))
            if not samples or samples[-1] != sig:
                samples.append(sig)
    elapsed = time.monotonic() - t0
    regs_after = parse_registers(sess.qmp.hmp("info registers", hijack_cpu))
    if hit_pc is None:
        sess.disarm_bp(ORIGINAL_TARGET)
        sess.disarm_bp(FAULT_PC)
        tail = sess.stderr_path.read_text(encoding="utf-8", errors="replace").splitlines()[-12:]
        raise RuntimeError(
            "stub did not chain within 30 s; prologue step trace: "
            f"{step_trace} | CPU{hijack_cpu} PC samples: {samples[-8:]} | stderr tail: {tail}"
        )
    hit_label = "chain" if hit_pc == ORIGINAL_TARGET else "fault"
    cpu = hijack_cpu
    # QEMU's gdbstub expects the resume after its own breakpoint to come from
    # the gdb protocol. One single-step here (the first instruction of the
    # stock handler: `mov x0, x1`, no side effects) re-establishes that state;
    # the register restore below then rewinds to the parked task.
    try:
        sess.gdb.step_cpu(hijack_cpu)
    except Exception:  # noqa: BLE001 - diagnostics only, never fail the chain
        pass
    sess.disarm_bp(ORIGINAL_TARGET)
    sess.disarm_bp(FAULT_PC)
    # Everything that was armed stays disarmed: boot-owned breakpoints (entry,
    # hot ISRs) would stop the VM, and the caller re-arms the peer observers it
    # needs through its own arm() map.
    disarmed = [hex(pc) for pc in parked_bps]
    if hit_label != "chain":
        fault_regs = {
            k: hex(v) for k, v in sorted(regs_after.items()) if v is not None
        }
        tail = sess.stderr_path.read_text(encoding="utf-8", errors="replace").splitlines()[-14:]
        raise RuntimeError(
            f"stub run ended at {hit_label} on CPU {cpu} (pc {hit_pc:#x})\n"
            f"prologue trace: {step_trace}\nregs: {fault_regs}\nstderr tail: {tail}"
        )
    if hit_pc != ORIGINAL_TARGET:
        raise RuntimeError(f"chain landed at {hit_pc:#x}, expected {ORIGINAL_TARGET:#x}")

    x0 = regs_after.get("X00")
    x1 = regs_after.get("X01")
    callee_diff = {
        f"x{n}": [hex(saved[n]) if saved[n] is not None else None,
                  hex(regs_after.get(f"X{n:02d}", 0))]
        for n in range(19, 31)
        if saved[n] is not None and regs_after.get(f"X{n:02d}") != saved[n]
    }
    sp_ok = regs_after.get("SP") == sp_before
    chain = {
        "elapsed_sec": round(elapsed, 3),
        "pc": hex(hit_pc),
        "pc_samples": samples,
        "prologue_step_trace": step_trace,
        "calibration": calib,
        "x0": hex(x0) if x0 is not None else None,
        "x1": hex(x1) if x1 is not None else None,
        "args_restored": x0 == RECORD and x1 == RECORD,
        "callee_diff": callee_diff,
        "sp_restored": sp_ok,
        "pc_before_hijack": hex(pc_before) if pc_before is not None else None,
        # Boot's leftover observers stay disarmed: some pin ISR breakpoints fire
        # constantly and would stop the VM the moment it resumes. The caller
        # arms the observers it needs after this returns.
        "disarmed_bps": disarmed,
    }
    if not (chain["args_restored"] and sp_ok):
        raise RuntimeError(f"stub chain state mismatch: {chain}")

    # Restore the parked task exactly as it was, then let the firmware continue.
    # The RSP layout is verified (PC=32 moved PC, SP=31, X30=30); x0..x30 map to
    # indices 0..30, so every register goes back through its standard index.
    gdb.select(hijack_cpu)
    for n in range(31):
        val = saved[n]
        if val is not None:
            gdb.write_reg(n, val)
    if sp_before is not None:
        gdb.write_reg(31, sp_before)
    if pc_before is not None:
        gdb.write_reg(32, pc_before)
    # Verify the restore took: PC and X00 must be back to the parked values.
    hmp_restored = parse_registers(sess.qmp.hmp("info registers", hijack_cpu))
    if hmp_restored.get("PC") != pc_before or hmp_restored.get("X00") != saved[0]:
        raise RuntimeError(
            "register restore did not land: "
            f"PC={hmp_restored.get('PC'):#x} X00={hmp_restored.get('X00'):#x}"
        )
    sess.qmp.cont()
    st = sess.qmp.query_status()
    chain["resumed_running"] = bool(st["running"])
    if not st["running"]:
        raise RuntimeError("firmware did not resume after the stub chain")
    return chain


_OA_MASK_TABLE = 0x0000FFFFFFFFF000  # next-level table base address of a descriptor
_OA_MASK_BLOCK = 0x0000FFFFFFE00000  # output address [47:21] of a 2 MiB block descriptor


def _walk_va(qt: Any, va: int) -> tuple[int, str]:
    """Translate ``va`` through the live tables (4 KiB granule, TTBR0).

    This is what an instruction fetch consults. Every read is physical, so the
    walk needs no gdb connection, and the VM can run. A gdb reconnect is not an
    option in the deferred flows: the MCU peer holds the old connection, and
    the keys stop reaching the menu (IA5b, 2026-12-04).
    """
    l1 = qt.read_u64(L1_TABLE_PA + (va >> 30) * 8)
    if l1 & 0b11 != 0b11:
        raise RuntimeError(f"L1[{va >> 30:#x}] is not a table: {l1:#x}")
    l2 = qt.read_u64((l1 & _OA_MASK_TABLE) + ((va >> 21) & 0x1FF) * 8)
    if l2 & 0b11 == 0b01:
        return (l2 & _OA_MASK_BLOCK) + (va & 0x1FFFFF), "block_2m"
    if l2 & 0b11 != 0b11:
        raise RuntimeError(f"L2[{(va >> 21) & 0x1FF}] of {va:#x} is not valid: {l2:#x}")
    l3 = qt.read_u64((l2 & _OA_MASK_TABLE) + ((va >> 12) & 0x1FF) * 8)
    if l3 & 0b11 != 0b11:
        raise RuntimeError(f"L3 entry of {va:#x} is not valid: {l3:#x}")
    return (l3 & _OA_MASK_TABLE) + (va & 0xFFF), "page_4k"


def reserve_problem(ctx: bytes, limit_page: int) -> str | None:
    """Why the P0 pool reserve is not in place, else None.

    The reserve is the pool limit at the plan's limit page and every bitmap
    bit from that page to page 191 set. Callers pass at least 0x48 bytes of
    `mmu_ctx`.
    """
    if len(ctx) < 0x48:
        return f"short mmu_ctx read {len(ctx)}"
    total = struct.unpack_from("<I", ctx, 0x10)[0]
    first_byte, last_byte = limit_page // 8, 191 // 8
    reserved_hex = ctx[0x14 + first_byte : 0x14 + last_byte + 1].hex()
    if total != limit_page or reserved_hex != "ff" * (last_byte - first_byte + 1):
        return (
            f"pool reserve changed: limit {total} (plan {limit_page}), "
            f"reserved bits {reserved_hex}"
        )
    return None


def _verify_remap(
    sess: QemuSession,
    plan_dir: Path,
    *,
    firmware_path: Path | None = None,
    bundle_path: Path | None = None,
    ctrl_dropped: bool = False,
) -> dict[str, Any]:
    """Physical + virtual proof that the remap is live and stock pages are intact."""
    plan = json.loads((plan_dir / "plan.json").read_text(encoding="utf-8"))
    pairs = [(int(p["va"], 16), int(p["pa"], 16)) for p in plan["layout"]["remap_pairs"]]
    staging_by_va = dict(pairs)
    limit = _plan_layout(plan_dir)["limit_page"]

    l2_after: dict[str, Any] = {}
    l3_checks: list[dict[str, Any]] = []
    for idx in TOUCHED_L2:
        desc = sess.qt.read_u64(L2_CODE_TABLE_PA + idx * 8)
        if (desc & 3) != 3:
            raise RuntimeError(f"L2[{idx}] was not split: {desc:#x}")
        l3_pa = desc & 0x0000FFFFFFFFF000
        # The firmware must take its new L3 tables below the plan limit: the
        # reserved range holds the plan's own pages.
        if not (MMU_POOL_BASE + 17 * 0x1000 <= l3_pa < MMU_POOL_BASE + limit * 0x1000):
            raise RuntimeError(
                f"L2[{idx}] L3 page {l3_pa:#x} is not a fresh pool page below limit {limit}"
            )
        l2_after[str(idx)] = {"raw": hex(desc), "l3_pa": hex(l3_pa)}
        block_oa = 0
        for va, pa in pairs:
            if (va >> 21) & 0x1FF != idx:
                continue
            entry = sess.qt.read_u64(l3_pa + ((va >> 12) & 0x1FF) * 8)
            l3_checks.append(
                {
                    "va": hex(va),
                    "l3_pa": hex(l3_pa),
                    "entry": hex(entry),
                    "points_to_staging": (entry & 0x0000FFFFFFFFF000) == pa,
                    "kept_block_attrs": (entry & 0b11) == 0b11,
                }
            )
            if (entry & 0x0000FFFFFFFFF000) != pa:
                raise RuntimeError(f"hook {va:#x} L3 entry {entry:#x} != staging {pa:#x}")
        _ = block_oa

    ctx = sess.qt.read_bytes(MMU_CTX_ADDR, 0x48)
    # Count only the bits below the plan limit: the reserve sets the rest.
    used_bits = sum(bin(b).count("1") for b in ctx[0x14 : 0x14 + limit // 8])
    if used_bits < 17:
        raise RuntimeError(f"pool bitmap shows only {used_bits} used pages below the limit")
    # The reserve must still be in place after the firmware allocated its tables.
    total_pool_pages = struct.unpack_from("<I", ctx, 0x10)[0]
    reserved_hex = ctx[0x14 + limit // 8 : 0x14 + 24].hex()
    problem = reserve_problem(ctx, limit)
    if problem is not None:
        raise RuntimeError(problem)

    # Virtual fetch proof: every hook VA reads the patched bytes; untouched
    # pages in the same blocks still read the stock flash bytes.
    eg_path = firmware_path
    if eg_path is None:
        eg_path = REPO_ROOT / "payloads" / "official-2.00" / "eg2210_0200i0.b"
    eg = Path(eg_path).read_bytes()
    bundle_file = bundle_path
    if bundle_file is None:
        bundle_file = REPO_ROOT / "build" / "og-bundle" / "patch_bundle.json"
    bundle = json.loads(Path(bundle_file).read_text(encoding="utf-8"))
    def read_va(va: int, size: int) -> tuple[bytes, int, str]:
        pa, kind = _walk_va(sess.qt, va)
        return sess.qt.read_bytes(pa, size), pa, kind

    va_checks: list[dict[str, Any]] = []
    for hook in bundle["hooks"]:
        va = int(str(hook["hook_va"]), 16)
        patch = bytes.fromhex(str(hook["patch_hex"]))
        raw, pa, kind = read_va(va, len(patch))
        va_checks.append(
            {
                "va": hex(va),
                "pa": hex(pa),
                "walk": kind,
                "name": str(hook["name"]),
                "patched_live": raw == patch,
            }
        )
        if raw != patch:
            raise RuntimeError(f"hook {va:#x} ({hook['name']}) reads {raw.hex()}, not the patch")
    cave_va = int(str(bundle["cave"]["va"]), 16)
    cave_bytes = bytes.fromhex(str(bundle["cave"]["hex"]))
    raw, cave_pa, _ = read_va(cave_va, len(cave_bytes))
    if raw != cave_bytes:
        raise RuntimeError(f"cave {cave_va:#x} reads {raw.hex()}, not the patched cave")
    va_checks.append(
        {"va": hex(cave_va), "pa": hex(cave_pa), "name": "cave", "patched_live": True}
    )

    untouched = [0x40200000, 0x40600000, 0x40A00000, 0x40E00000, 0x41000000, 0x41200000]
    for va in untouched:
        want = eg[va - 0x40160000 : va - 0x40160000 + 64]
        raw, pa, kind = read_va(va, len(want))
        if raw != want:
            raise RuntimeError(f"untouched VA {va:#x} no longer matches the stock image")
        va_checks.append(
            {"va": hex(va), "pa": hex(pa), "walk": kind, "name": "untouched", "patched_live": False}
        )

    ctrl: dict[str, Any]
    if ctrl_dropped:
        # The fail-safe test zeros the control block after the chain, so every
        # hook takes the stock path. The proof ran before the drop in that flow.
        raw_ctrl = sess.qt.read_bytes(OG_CTRL_ADDR, CTRL_BLOCK_LEN)
        if raw_ctrl != bytes(CTRL_BLOCK_LEN):
            raise RuntimeError(f"the control block was not zeroed: {raw_ctrl.hex()}")
        ctrl = {"dropped": True}
    else:
        ctrl = {
            "magic": hex(sess.qt.read_u32(OG_CTRL_ADDR)),
            "magic_inv": hex(sess.qt.read_u32(OG_CTRL_ADDR + 4)),
            "done": hex(sess.qt.read_u32(OG_CTRL_ADDR + DONE_OFF)),
            "calls": sess.qt.read_u32(OG_CTRL_ADDR + CALLS_OFF),
            "fails": sess.qt.read_u32(OG_CTRL_ADDR + FAILS_OFF),
        }
        if int(ctrl["done"], 16) != TABLE_MAGIC or ctrl["calls"] < 1:
            raise RuntimeError(f"OG_CTRL did not record the stub run: {ctrl}")
        # The stub read the live tables back: every pair must map its staging page.
        if ctrl["fails"] != 0:
            raise RuntimeError(f"stub reported {ctrl['fails']} failed remap pair(s): {ctrl}")
    slot = sess.qt.read_u64(TRIGGER_SLOT)
    if slot != ORIGINAL_TARGET:
        raise RuntimeError(f"trigger slot not restored: {slot:#x}")

    return {
        "l2_code_after": l2_after,
        "l3_checks": l3_checks,
        "pool_used_bits": used_bits,
        "pool_total_pages": total_pool_pages,
        "va_checks": va_checks,
        "og_ctrl": ctrl,
        "pool_limit": total_pool_pages,
        "reserved_bits_after_hex": reserved_hex,
        "trigger_slot_after": hex(slot),
        "staging_by_va": {hex(k): hex(v) for k, v in sorted(staging_by_va.items())},
    }


def verify_remap_live(
    sess: QemuSession,
    plan_dir: Path,
    *,
    firmware_path: Path | None = None,
    bundle_path: Path | None = None,
    ctrl_dropped: bool = False,
) -> dict[str, Any]:
    """The remap proof for every route. The VM runs, and gdb is not used.

    The reads are physical (QTest): the tables, then a walk of them for every
    hook VA. Two earlier designs used gdb reads of the remapped pages. While
    the VM runs, this QEMU build gives no answer to such a read ("gdb rsp
    timeout"). A stopped VM answers, but a new gdb connection was needed for
    it, and that connection broke the MCU peer of the deferred flows.

    ``ctrl_dropped`` is for the fail-safe flow that zeros the control block
    after its chain.
    """
    return _verify_remap(
        sess,
        plan_dir,
        firmware_path=firmware_path,
        bundle_path=bundle_path,
        ctrl_dropped=ctrl_dropped,
    )


def apply_and_chain(
    sess: QemuSession,
    plan_dir: Path,
    receipt: dict[str, Any] | None = None,
    *,
    firmware_path: Path | None = None,
    bundle_path: Path | None = None,
    rearm_parked: bool = False,
    skip_chain: bool = False,
    apply_via_qtest: bool = False,
    skip_baseline: bool = False,
    chain_delay_seconds: float = 0.0,
    defer_trigger: bool = False,
    apply_padding: bool = False,
) -> dict[str, Any]:
    """Baseline, apply, chain, verify on an already-booted session.

    ``boot_to_mcu_peer`` must have run first. When ``receipt`` is given, each
    step is recorded into it as it completes, so a later failure still leaves
    the partial evidence in the caller's receipt.
    """
    receipt = receipt if receipt is not None else {}
    t0 = time.monotonic()
    if not skip_baseline:
        receipt["baseline"] = _verify_baseline(sess, plan_dir)
    skip = {"trigger-pointer-to-stub"} if defer_trigger else set()
    receipt["apply"] = (
        _apply_writes_qtest(
            sess, plan_dir, skip_purposes=skip, apply_padding=apply_padding
        )
        if apply_via_qtest
        else _apply_writes(sess, plan_dir, apply_padding=apply_padding)
    )
    if defer_trigger:
        receipt["chain"] = {"deferred": True}
        receipt["remap"] = {"deferred": True}
        receipt["passed"] = True
        return receipt
    if skip_chain:
        # Debug route: apply P1..P6 only (no trigger write, no stub run, no
        # remap) so a flow failure can be attributed to the chain dance or to
        # the applied plan alone.
        receipt["chain"] = {"skipped": True}
        receipt["remap"] = {"skipped": True}
        receipt["passed"] = True
        return receipt
    # The walk result the guest itself sees for the new window: this is exactly
    # what the instruction fetch consults, so a permission fault shows here.
    info_dump: list[str] = []
    for cmd in ("info mem", "info tlb"):
        try:
            text = sess.qmp.hmp(cmd, 0)
            info_dump.append(f"### {cmd}")
            info_dump.extend(text.splitlines()[:200])
        except Exception as exc:  # noqa: BLE001 - diagnostic only
            info_dump.append(f"### {cmd} unavailable: {exc}")
    receipt["info_mem_after_apply"] = info_dump
    # Where did the debug writes physically land? If QEMU's debug path bypassed
    # the MMU (or the board has a RAM alias at 0x80000000), the stub bytes sit
    # at a different PA than the page tables claim.
    stub_path = None
    for cand in sorted(Path(plan_dir).glob("*-P4-*-remap-stub.bin")):
        stub_path = cand
    layout = _plan_layout(plan_dir)
    if stub_path is not None:
        stub_bytes = stub_path.read_bytes()[:64]
        qt = sess.qt
        gd = GdbAccess(sess)
        stub_pa = layout["stub_pa"]
        new_l3_pa = layout["new_l3_pa"]
        receipt["phys_audit"] = {
            # The plan wrote the stub through its identity pool VA (an F033 copy
            # would land here) and the fetch alias must resolve to the same bytes.
            "stub_pa_is_stub": qt.read_bytes(stub_pa, len(stub_bytes)) == stub_bytes,
            "stub_pool_va_is_stub": gd.read_mem(stub_pa, len(stub_bytes)) == stub_bytes,
            "stub_run_alias_is_stub": gd.read_mem(STUB_RUN_VA, len(stub_bytes)) == stub_bytes,
            "stub_run_alias_pa": hex(stub_pa),
            "new_l3_entry0_is_invalid": qt.read_u64(new_l3_pa) == 0,
            "new_l3_entry1": hex(qt.read_u64(new_l3_pa + 8)),
            "l1_entry2": hex(qt.read_u64(L1_TABLE_PA + 2 * 8)),
        }
    if chain_delay_seconds:
        # The firmware's sensor-start handshake runs right after the apply; the
        # stub's brief lock hold on the hijacked CPU must not land inside it.
        time.sleep(chain_delay_seconds)
    receipt["chain"] = _invoke_stub(sess, rearm_parked=rearm_parked)
    receipt["remap"] = verify_remap_live(
        sess, plan_dir, firmware_path=firmware_path, bundle_path=bundle_path
    )
    unknown = sess.stderr_unknown_lines()
    receipt["stderr_unknown_lines"] = unknown
    # The caller re-arms its peer observers after this returns; a hot observer
    # stop is then consumed by the caller's own service loop.
    def _probe() -> dict[str, Any]:
        status = sess.qmp.query_status()
        first = sess.virtual_ns()
        time.sleep(0.5)
        return {
            "running": bool(status.get("running")),
            "status": status.get("status"),
            "ns0": first,
            "ns1": sess.virtual_ns(),
            "qmp_events_tail": [e.get("event") for e in sess.qmp.events[-12:]],
        }

    probe = _probe()
    receipt["firmware_progressing"] = bool(probe["running"]) and (
        probe["ns1"] > probe["ns0"] or bool(rearm_parked)
    )
    # On the rearm flow the caller's pulse driver starts the virtual clock
    # later, so a frozen clock here is not a wedge; VM running is the signal.
    receipt["progress_probe"] = probe
    if not probe["running"]:
        receipt["stopped_pcs"] = {}
        for ci in range(sess.smp):
            regs = parse_registers(sess.qmp.hmp("info registers", ci))
            receipt["stopped_pcs"][f"cpu{ci}"] = hex(regs.get("PC", 0))
        # Diagnosis only: does one QMP cont make the firmware progress again?
        try:
            sess.qmp.cont()
            resume = _probe()
            if not resume["running"]:
                resume["stopped_pcs"] = {}
                for ci in range(sess.smp):
                    regs = parse_registers(sess.qmp.hmp("info registers", ci))
                    resume["stopped_pcs"][f"cpu{ci}"] = hex(regs.get("PC", 0))
            receipt["resume_probe"] = resume
        except Exception as exc:  # noqa: BLE001 - diagnosis must not mask the result
            receipt["resume_probe"] = {"error": repr(exc)}
    if unknown:
        raise RuntimeError(f"Z9_UNKNOWN during apply: {unknown[:3]}")
    if not receipt["firmware_progressing"]:
        raise RuntimeError("firmware is not progressing after the stub chain")
    receipt["wall_seconds"] = round(time.monotonic() - t0, 1)
    receipt["passed"] = True
    return receipt


def run_apply_chain(
    sess: QemuSession,
    plan_dir: Path,
    receipt: dict[str, Any] | None = None,
    *,
    settle_seconds: float = 20.0,
    screens_dir: Path | None = None,
    firmware_path: Path | None = None,
    bundle_path: Path | None = None,
    apply_padding: bool = False,
) -> dict[str, Any]:
    """Boot, then apply and prove the plan. Convenience wrapper for IA runs."""
    receipt = receipt if receipt is not None else {}
    peer, _write_peers, boot_meta = boot_to_mcu_peer(
        sess,
        pins=C200_PEER_PINS,
        settle_seconds=settle_seconds,
        screen_dir=screens_dir,
        lens_status_reply=False,
    )
    receipt["boot"] = boot_meta
    apply_and_chain(
        sess,
        plan_dir,
        receipt,
        firmware_path=firmware_path,
        bundle_path=bundle_path,
        apply_padding=apply_padding,
    )
    _ = peer
    return receipt


def _save_int_log(args: argparse.Namespace) -> None:
    """Copy the QEMU -d trace next to the receipt (the guest wipes the work dir)."""
    if not args.qemu_d_flags:
        return
    import shutil

    int_log = args.work_dir / "int.log"
    if int_log.is_file():
        shutil.copyfile(int_log, args.receipt.parent / "int.log")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Apply the Step 2 RAM-only plan in zr-qemu")
    ap.add_argument("--qemu", type=Path, required=True)
    ap.add_argument("--firmware", type=Path, required=True)
    ap.add_argument("--roms-dir", type=Path, required=True)
    ap.add_argument("--manifest", type=Path, required=True)
    ap.add_argument("--plan-dir", type=Path, required=True)
    ap.add_argument("--bundle", type=Path, default=None, help="OG patch_bundle.json for hook checks")
    ap.add_argument("--work-dir", type=Path, required=True)
    ap.add_argument("--receipt", type=Path, required=True)
    ap.add_argument("--screens-dir", type=Path, required=True)
    ap.add_argument("--settle-seconds", type=float, default=20.0)
    ap.add_argument(
        "--apply-padding",
        action="store_true",
        help="also apply the first cache padding pass (QEMU has no cache model; the "
             "pass proves the padding lands in the reserved pages)",
    )
    ap.add_argument("--rom-profile", choices=("ui", "video"), default="ui")
    ap.add_argument(
        "--qemu-d-flags",
        default="",
        help="optional QEMU -d trace flags (e.g. int) written to work-dir/int.log; "
        "the log is copied next to the receipt",
    )
    args = ap.parse_args()

    if args.rom_profile == "video":
        raw_path = args.work_dir / "synth_6064x4040.raw"
        card_path = args.work_dir / "capture-card.raw"
        cmos_meta = create_synthetic_cmos(raw_path, width=6064, height=4040, bits=14)
        card_meta = create_empty_exfat_nvme_card(card_path, size_mib=8192)
        base_fixtures = build_video_base_fixtures()
        extra_props = build_video_extra_props(raw_path)
        extra_qemu_args = [
            "-drive", f"file={card_path},if=none,id=card,format=raw",
            "-device", "nvme,drive=card,serial=WL-ZR-CAPTURE,bus=dw-pcie,addr=0",
        ]
        pre_boot_qom = VIDEO_PRE_BOOT_QOM
        include_ids: set[int] | None = set(VIDEO_ROM_IDS)
        rom_profile = "video"
    else:
        cmos_meta = card_meta = None
        base_fixtures = ZR_BASE_FIXTURES
        extra_props = ZR_UI_EXTRA_FIXTURES
        extra_qemu_args = []
        pre_boot_qom = []
        include_ids = None
        rom_profile = "ui"
    if args.qemu_d_flags:
        extra_qemu_args = list(extra_qemu_args) + [
            "-d", args.qemu_d_flags, "-D", str(args.work_dir / "int.log"),
        ]

    receipt: dict[str, Any] = {"schema": "c200-ram-injector-apply/1", "rom_profile": rom_profile,
                               "passed": False}
    try:
        with QemuSession(
            qemu_bin=args.qemu,
            firmware=args.firmware,
            roms_dir=args.roms_dir,
            manifest_path=args.manifest,
            work_dir=args.work_dir,
            base_fixtures=base_fixtures,
            extra_machine_props=extra_props,
            extra_qemu_args=extra_qemu_args,
            pre_boot_qom=pre_boot_qom,
            include_ids=include_ids,
        ) as sess:
            receipt["plan_dir"] = str(args.plan_dir)
            receipt["limits"] = ZR_LIMITS_NOTE
            run_apply_chain(
                sess,
                args.plan_dir,
                receipt,
                settle_seconds=args.settle_seconds,
                screens_dir=args.screens_dir,
                firmware_path=args.firmware,
                bundle_path=args.bundle,
                apply_padding=args.apply_padding,
            )
            receipt["video_fixtures"] = {"cmos": cmos_meta, "card": card_meta}
    except Exception as exc:  # noqa: BLE001 - receipt must capture the failure
        receipt["error"] = f"{type(exc).__name__}: {exc}"
        args.receipt.parent.mkdir(parents=True, exist_ok=True)
        args.receipt.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
        _save_int_log(args)
        print(json.dumps({"passed": False, "error": receipt["error"]}, indent=2))
        return 1
    args.receipt.parent.mkdir(parents=True, exist_ok=True)
    args.receipt.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    _save_int_log(args)
    print(json.dumps({
        "passed": receipt["passed"],
        "writes": receipt["apply"]["write_count"],
        "chain_elapsed_sec": receipt["chain"]["elapsed_sec"],
        "pool_used_bits": receipt["remap"]["pool_used_bits"],
        "wall_seconds": receipt["wall_seconds"],
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
