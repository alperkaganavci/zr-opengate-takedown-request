#!/usr/bin/env python3
"""Clean-room B5 runner: inject C 2.00 open-gate hooks into QEMU RAM and run Video UI.

Validates static MMU page-table pool bitmap at `0xA05AD53A0`, reserves page 191
(`0xA065CF000`), injects the XIP cave + branch hooks into `copy1` RAM (`0xA16C00000+`),
verifies CPU VA visibility via HMP, activates Video mode + 6K R3D NE <= 30p in the
menu, and records live hook counters, geometry tables, and observer breakpoints.
Never touches camera/USB or modifies any firmware file on disk.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import struct
import sys
import time
from typing import Any, Iterable

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.zr_mcu_frames import encode_frames, key_input_body  # noqa: E402
from tools.zr_mcu_peer import (  # noqa: E402
    C200_PEER_PINS,
    UI_ROM_IDS,
    McuPeer,
    SerialWritePeer,
    StatusPulseDriver,
    _analyze_ppm_pixels,
    _detect_menu_highlight,
    _scan_stderr_diagnostics,
    _service_tick,
    _summarize_graphics_state,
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
from tools.zr_ram_injector import (  # noqa: E402
    ALL_HOOK_MASK,
    CTRL_BLOCK_LEN,
    CTRL_HOOK_ENABLE_OFF,
)

MMU_CTX_ADDR = 0xA05AD53A0
MMU_CTX_SIZE = 0x48
CTRL_PAGE_191_BIT = 191

GEOMETRY_SAMPLE_ADDRS: dict[str, int] = {
    "cluster_c_6048x3402": 0xA02D26BF0,
    "cluster_d_6048x3402": 0xA02D26E28,
    "cluster_e_6048x3402": 0xA02D27554,
    "data_6064x3416_a": 0xA02D236C8,
    "data_6064x3416_b": 0xA02D23864,
    "data_6048x3402_c": 0xA02D23AEC,
}

PIPELINE_OBSERVERS: tuple[tuple[int, str], ...] = (
    (0x40F2FCFC, "diag_table5_caller_a"),
    (0x40F30AC8, "diag_table5_caller_b"),
    (0x40F33954, "diag_table5_caller_c"),
    (0x40F30B4C, "diag_table5_entry"),
    (0x41254D44, "diag_cluster_c_caller"),
    (0x4125F330, "diag_cluster_c_select"),
    (0x4125F3A0, "diag_cluster_c_fallback"),
    (0x4125F484, "diag_cluster_c_coded6060"),
    (0x4125FCA0, "diag_cluster_d_entry"),
    (0x4125DE80, "diag_cluster_e_entry"),
    (0x40EBC70C, "diag_raw_dim_ebc70c"),
    (0x40F09508, "diag_raw_dim_f09508"),
    (0x40F0C9B0, "diag_raw_dim_f0c9b0"),
    (0x40F15A58, "diag_raw_dim_f15a58"),
    (0x40707E40, "diag_nctg_height_707e40"),
    (0x40708440, "diag_proxy_main_708440"),
    (0x412A0730, "diag_nrmt_412a0730"),
    (0x412A1540, "diag_nrmt_412a1540"),
)

_HMP_WORD_RE = re.compile(r":\s*0x([0-9a-fA-F]+)")


def _decode_mmu_ctx(raw: bytes) -> dict[str, Any]:
    """Decode `mmu_ctx` header and 28-byte page-pool allocation bitmap."""
    if len(raw) < MMU_CTX_SIZE:
        raise ValueError(f"Short mmu_ctx read: {len(raw)} < {MMU_CTX_SIZE}")
    ttbr0_ptr, pool_base = struct.unpack_from("<QQ", raw, 0x00)
    total_pages = struct.unpack_from("<I", raw, 0x10)[0]
    bitmap = raw[0x14:0x30]
    tail_words = struct.unpack_from("<3Q", raw, 0x30)
    used_pages = 0
    limit_bits = min(total_pages, len(bitmap) * 8)
    for bit_idx in range(limit_bits):
        if (bitmap[bit_idx // 8] >> (bit_idx % 8)) & 1:
            used_pages += 1
    bit191 = bool((bitmap[CTRL_PAGE_191_BIT // 8] >> (CTRL_PAGE_191_BIT % 8)) & 1)
    return {
        "ttbr0_ptr": hex(ttbr0_ptr),
        "pool_base": hex(pool_base),
        "total_pool_pages": total_pages,
        "used_pages": used_pages,
        "bitmap_hex": bitmap[: (limit_bits + 7) // 8].hex(),
        "page_191_allocated": bit191,
        "page_191_free": (total_pages == 192 and not bit191),
        "tail_u64": [hex(v) for v in tail_words],
    }


def _read_u16_pairs(sess: QemuSession) -> dict[str, list[int]]:
    """Read tracked 16-bit `[width, height]` geometry cells from guest RAM."""
    assert sess.qt is not None
    out: dict[str, list[int]] = {}
    for name, addr in GEOMETRY_SAMPLE_ADDRS.items():
        w, h = struct.unpack("<HH", sess.qt.read_bytes(addr, 4))
        out[name] = [w, h]
    return out


#: The hit counters of the control block and the word of each one. The first 11 are one
#: array from word 3. The 3 counters of 2026-12-06 come after `hook_enable`. The test
#: file of the sender checks them against tools/zr_opengate_patch.py.
_CTRL_MASK_WORD = CTRL_HOOK_ENABLE_OFF // 4
CTRL_COUNTER_WORDS: dict[str, int] = {
    "hit_counter_t5": 3,
    "hit_counter_cc": 4,
    "hit_counter_inner": 5,
    "hit_counter_plan": 6,
    "hit_counter_ce": 7,
    "hit_counter_cd": 8,
    "hit_counter_nrmt": 9,
    "hit_counter_crop": 10,
    "hit_counter_nctg": 11,
    "hit_counter_proxy_main": 12,
    "hit_counter_cap": 13,
    "hit_counter_mode": _CTRL_MASK_WORD + 1,
    "hit_counter_plan_block": _CTRL_MASK_WORD + 2,
    "hit_counter_af": _CTRL_MASK_WORD + 3,
}


def _read_ctrl_block(sess: QemuSession, ctrl_addr: int) -> dict[str, Any]:
    """Read the `OG_CTRL_ADDR` header, the 14 hook hit counters and `hook_enable`."""
    assert sess.qt is not None
    words = struct.unpack(f"<{CTRL_BLOCK_LEN // 4}I", sess.qt.read_bytes(ctrl_addr, CTRL_BLOCK_LEN))
    magic, magic_inv, safe_mode = words[:3]
    out: dict[str, Any] = {
        "addr": hex(ctrl_addr),
        "magic": hex(magic),
        "magic_inv": hex(magic_inv),
        "safe_mode": safe_mode,
    }
    for name, word in CTRL_COUNTER_WORDS.items():
        out[name] = words[word]
    # +0x44: bit n = 1 lets hook site n act. 0x1fffff is all 21 sites.
    out["hook_enable"] = words[_CTRL_MASK_WORD]
    return out


def _inject_bundle(
    sess: QemuSession, bundle: dict[str, Any], *, safe_mode: int = 0
) -> dict[str, Any]:
    """Audit `mmu_ctx`, reserve page 191, inject cave + hooks into `copy1` RAM, and verify VA/PA."""
    assert sess.qt is not None and sess.qmp is not None

    raw_mmu_before = sess.qt.read_bytes(MMU_CTX_ADDR, MMU_CTX_SIZE)
    mmu_before = _decode_mmu_ctx(raw_mmu_before)
    if not mmu_before["page_191_free"]:
        raise RuntimeError(
            f"OG_CTRL_ADDR page 191 is not free in mmu_ctx before injection: {mmu_before}"
        )

    ctrl_addr = int(bundle["og_ctrl_addr"], 16)
    ctrl_before = sess.qt.read_bytes(ctrl_addr, CTRL_BLOCK_LEN)
    if any(b != 0 for b in ctrl_before):
        raise RuntimeError(f"OG_CTRL_ADDR {ctrl_addr:#x} is non-zero before injection")

    cave_pa = int(bundle["cave"]["copy1_ram_pa"], 16)
    cave_bytes = bytes.fromhex(str(bundle["cave"]["hex"]))
    cave_before = sess.qt.read_bytes(cave_pa, len(cave_bytes))
    if any(b != 0 for b in cave_before):
        raise RuntimeError(f"Cave target PA {cave_pa:#x} is non-zero before injection")

    # Reserve page 191 in mmu_ctx bitmap so the allocator cannot claim 0xA065CF000
    byte_off = 0x14 + (CTRL_PAGE_191_BIT // 8)
    bit_mask = 1 << (CTRL_PAGE_191_BIT % 8)
    old_b = sess.qt.read_bytes(MMU_CTX_ADDR + byte_off, 1)[0]
    sess.qt.write_bytes(MMU_CTX_ADDR + byte_off, bytes([old_b | bit_mask]))
    mmu_reserved = _decode_mmu_ctx(sess.qt.read_bytes(MMU_CTX_ADDR, MMU_CTX_SIZE))

    # Write OG32 control block: magic, magic_inv, safe_mode, 11 counters, DONE, CALLS,
    # FAILS, hook_enable, 3 counters. This route has no plan, so all 21 hook sites are on.
    magic = int(bundle["og_ctrl_magic"], 16)
    magic_inv = int(bundle["og_ctrl_magic_inv"], 16)
    ctrl_init = struct.pack(
        f"<{CTRL_BLOCK_LEN // 4}I",
        magic, magic_inv, int(safe_mode), *([0] * 14), ALL_HOOK_MASK, 0, 0, 0,
    )
    sess.qt.write_bytes(ctrl_addr, ctrl_init)

    # Write XIP cave
    sess.qt.write_bytes(cave_pa, cave_bytes)
    cave_readback = sess.qt.read_bytes(cave_pa, len(cave_bytes))

    # Verify stock bytes and inject hook branches
    hook_checks: list[dict[str, Any]] = []
    all_ok = cave_readback == cave_bytes and mmu_reserved["page_191_allocated"]
    for hook in bundle["hooks"]:
        hook_va = int(hook["hook_va"], 16)
        hook_pa = int(hook["copy1_ram_pa"], 16)
        stock_bytes = bytes.fromhex(str(hook["stock_hex"]))
        patch_bytes = bytes.fromhex(str(hook["patch_hex"]))

        actual_stock = sess.qt.read_bytes(hook_pa, len(stock_bytes))
        if actual_stock != stock_bytes:
            raise RuntimeError(
                f"Stock RAM mismatch at {hook['name']} PA {hook_pa:#x}: "
                f"got {actual_stock.hex()}, expected {stock_bytes.hex()}"
            )

        sess.qt.write_bytes(hook_pa, patch_bytes)
        pa_readback = sess.qt.read_bytes(hook_pa, len(patch_bytes))

        hmp_line = sess.qmp.hmp(f"x /1wx {hook_va:#x}").strip()
        m = _HMP_WORD_RE.search(hmp_line)
        expected_word = struct.unpack("<I", patch_bytes)[0]
        va_word = int(m.group(1), 16) if m else None
        va_ok = va_word == expected_word
        pa_ok = pa_readback == patch_bytes
        all_ok = all_ok and pa_ok and va_ok
        hook_checks.append(
            {
                "name": hook["name"],
                "hook_va": hex(hook_va),
                "copy1_ram_pa": hex(hook_pa),
                "pa_match": pa_ok,
                "va_hmp": hmp_line,
                "va_match": va_ok,
            }
        )

    return {
        "injection_verified": bool(all_ok),
        "mmu_ctx_before": mmu_before,
        "mmu_ctx_after_reserve": mmu_reserved,
        "ctrl_after_init": _read_ctrl_block(sess, ctrl_addr),
        "cave_pa": hex(cave_pa),
        "cave_bytes": len(cave_bytes),
        "cave_sha256": hashlib.sha256(cave_readback).hexdigest(),
        "hooks": hook_checks,
    }


def run_b5_video_workflow(
    sess: QemuSession,
    peer: McuPeer,
    write_peers: list[SerialWritePeer],
    *,
    max_seconds: float,
    pulse_driver: StatusPulseDriver | None,
    work_dir: Path,
    nav_trace_out: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Switch to Video mode, configure M + R3D NE + <= 30p, and exit to live view."""
    assert sess.qmp is not None
    wall_start = time.monotonic()
    deadline = wall_start + max_seconds
    ui_ready_at: float | None = None
    visible_ui_ready_virtual_ns: int | None = None
    delivered_keys: list[dict[str, Any]] = []
    nav_trace: list[dict[str, Any]] = nav_trace_out if nav_trace_out is not None else []
    probe_path = work_dir / "b5_nav_probe.ppm"
    selectors_state: dict[int, int] = {}

    def _service_step(duration_sec: float) -> int:
        step_end = min(deadline, time.monotonic() + duration_sec)
        frames = 0
        while time.monotonic() < step_end:
            frames = _service_tick(sess, peer, write_peers, pulse_driver)
            time.sleep(0.005)
        return frames

    def _probe_screen() -> tuple[str, dict[str, Any], dict[str, Any]]:
        assert sess.qmp is not None
        st = sess.qmp.query_status()
        if st["running"]:
            sess.qmp.stop()
            peer.handle_stop()
        sess.qmp.screendump(probe_path)
        sha = hashlib.sha256(probe_path.read_bytes()).hexdigest()
        px = _analyze_ppm_pixels(probe_path)
        hl = _detect_menu_highlight(probe_path)
        sess.qmp.cont()
        return sha, px, hl

    def _capture_tag(tag: str) -> str:
        assert sess.qmp is not None
        st = sess.qmp.query_status()
        if st["running"]:
            sess.qmp.stop()
            peer.handle_stop()
        scr = peer._capture_screen(tag)
        sess.qmp.cont()
        return str(scr["file"]) if scr else ""

    def _wait_rx_idle(timeout_sec: float = 5.0) -> None:
        wait_end = min(deadline, time.monotonic() + timeout_sec)
        while time.monotonic() < wait_end and (peer.pending or peer.rx is not None or peer.rx_retiring):
            _service_tick(sess, peer, write_peers, pulse_driver)
            time.sleep(0.005)

    def _enqueue_key(label: str, pressed: Iterable[str]) -> None:
        assert sess.qmp is not None
        body = key_input_body(pressed, selectors=selectors_state)
        frame = encode_frames(body, family=2)[0]
        st = sess.qmp.query_status()
        if st["running"]:
            sess.qmp.stop()
            peer.handle_stop()
        peer.enqueue_frame(2, body, frame)
        sess.qmp.cont()
        delivered_keys.append({"index": len(delivered_keys), "label": label, "virtual_ns": sess.virtual_ns()})

    def _send_key_and_settle(
        key_name: str, prev_sha: str, step_idx: int, *, dump_tag: str | None = None
    ) -> dict[str, Any]:
        _wait_rx_idle(5.0)
        _enqueue_key(f"{key_name}-press", (key_name,))
        _service_step(0.35)
        _wait_rx_idle(5.0)
        _enqueue_key(f"{key_name}-release", ())

        release_t0 = time.monotonic()
        settle_end = min(deadline, release_t0 + 2.5)
        sha = prev_sha
        hl: dict[str, Any] = {"active_tab": None, "active_row": None}
        while time.monotonic() < settle_end:
            _service_step(0.35)
            sha, _px, hl = _probe_screen()
            if sha != prev_sha and (time.monotonic() - release_t0) >= 0.6:
                break

        scr_file = _capture_tag(dump_tag or f"key_{step_idx:02d}_{key_name}")
        rec = {
            "step": step_idx,
            "key": key_name,
            "sha256": sha,
            "active_tab": hl.get("active_tab"),
            "active_row": hl.get("active_row"),
            "screen": scr_file,
            "virtual_ns": sess.virtual_ns(),
        }
        nav_trace.append(rec)
        return rec

    sess.qmp.cont()
    try:
        # 1. Wait for visible shooting HUD
        visible_deadline: float | None = None
        cur_sha = ""
        cur_hl: dict[str, Any] = {"active_tab": None, "active_row": None}
        while time.monotonic() < deadline:
            frames = _service_step(0.5)
            if peer.ui_activated and peer.dsi_display_on and ui_ready_at is None:
                ui_ready_at = time.monotonic()
                visible_deadline = min(deadline, ui_ready_at + 45.0)
            if ui_ready_at is not None and frames >= 2:
                cur_sha, px, cur_hl = _probe_screen()
                if px.get("visible_ui_ready") is True:
                    _capture_tag("ui_visible_ready")
                    visible_ui_ready_virtual_ns = sess.virtual_ns()
                    break
                if visible_deadline is not None and time.monotonic() >= visible_deadline:
                    raise RuntimeError(f"Shooting UI did not become visibly ready within 45s: {px}")
        if visible_ui_ready_virtual_ns is None:
            raise RuntimeError("Timed out before shooting UI became visibly ready")

        _service_step(1.5)
        step_idx = 1

        def _do_key(name: str, dump_tag: str | None = None) -> dict[str, Any]:
            nonlocal step_idx, cur_sha, cur_hl
            res = _send_key_and_settle(name, cur_sha, step_idx, dump_tag=dump_tag)
            cur_sha = str(res["sha256"])
            cur_hl = {"active_tab": res["active_tab"], "active_row": res["active_row"]}
            step_idx += 1
            return res

        # 2. Flip Photo/Video selector (offset 0x57 = 1)
        selectors_state = {0x57: 1}
        _wait_rx_idle(5.0)
        _enqueue_key("selector57-on", ())
        _service_step(1.5)
        cur_sha, _px, cur_hl = _probe_screen()
        _capture_tag("video_switch")

        # 3. Open MENU and focus Left Tab Rail
        res: dict[str, Any] = {
            "step": 0,
            "key": "init",
            "sha256": cur_sha,
            "active_tab": cur_hl.get("active_tab"),
            "active_row": cur_hl.get("active_row"),
            "virtual_ns": sess.virtual_ns(),
        }
        for _ in range(6):
            if res["active_tab"] is not None or res["active_row"] is not None:
                break
            res = _do_key("menu")
        if res["active_tab"] is None and res["active_row"] is None:
            raise RuntimeError(f"MENU did not open after selector57-on: last={res}")

        for _ in range(3):
            if res["active_tab"] is not None:
                break
            res = _do_key("left")
        if res["active_tab"] is None:
            raise RuntimeError(f"Could not focus left menu tab rail: last={res}")

        # 4. Select Tab 1 (Movie Shooting Menu) and enter row 0
        tab_steps = 0
        while res["active_tab"] != 1:
            if res["active_tab"] is None or tab_steps >= 7:
                raise RuntimeError(f"Failed reaching Tab 1: trace={nav_trace[-4:]}")
            key_dir = "down" if int(res["active_tab"]) < 1 else "up"
            res = _do_key(key_dir)
            tab_steps += 1
        _capture_tag("menu_tab1")

        res = _do_key("right")

        # 5. Navigate to Row 5 (Shooting mode) -> right -> down x4 (M) -> center
        for idx in range(5):
            tag = "tab1_mode_row" if idx == 4 else None
            res = _do_key("down", dump_tag=tag)
        res = _do_key("right", dump_tag="mode_list")
        for _ in range(4):
            res = _do_key("down")
        res = _do_key("center", dump_tag="mode_m_after")
        _service_step(0.8)

        # 6. Move to Row 6 (Video file type) -> right -> up x4 (R3D NE 12-bit) -> center -> dismiss modal
        res = _do_key("down", dump_tag="tab1_ft_row")
        res = _do_key("right", dump_tag="ft_list")
        for idx in range(4):
            tag = "ft_r3d_selected" if idx == 3 else None
            res = _do_key("up", dump_tag=tag)
        res = _do_key("center", dump_tag="ft_after_center")
        res = _do_key("down", dump_tag="ft_modal_dismiss")

        # 7. Move to Row 7 (Frame size/frame rate) -> right -> down x2 (6K <= 30p) -> center
        res = _do_key("down", dump_tag="tab1_framesize_row")
        res = _do_key("right", dump_tag="framesize_list")
        for idx in range(2):
            tag = "framesize_30p" if idx == 1 else None
            res = _do_key("down", dump_tag=tag)
        res = _do_key("center", dump_tag="framesize_after_center")
        _service_step(0.8)

        # 8. Exit MENU via half-press to Video live view HUD and settle
        res = _do_key("half", dump_tag="half_exit")
        _service_step(2.5)
        cur_sha, _px, cur_hl = _probe_screen()
        if cur_hl.get("active_tab") is not None or cur_hl.get("active_row") is not None:
            res = _do_key("menu", dump_tag="menu_exit")
            _service_step(2.0)
        _capture_tag("video_hud_final")
    finally:
        st_final = sess.qmp.query_status()
        if st_final["running"]:
            sess.qmp.stop()
        peer.handle_stop()

    return {
        "delivered_keys": delivered_keys,
        "nav_trace": nav_trace,
        "ui_ready_elapsed": (round(ui_ready_at - wall_start, 4) if ui_ready_at else None),
        "visible_ui_ready_virtual_ns": visible_ui_ready_virtual_ns,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="B5 live C 2.00 open-gate hook execution in zr-qemu")
    ap.add_argument("--qemu", type=Path, required=True)
    ap.add_argument("--firmware", type=Path, required=True)
    ap.add_argument("--roms-dir", type=Path, required=True)
    ap.add_argument("--manifest", type=Path, required=True)
    ap.add_argument("--bundle", type=Path, required=True)
    ap.add_argument("--work-dir", type=Path, required=True)
    ap.add_argument("--receipt", type=Path, required=True)
    ap.add_argument("--screens-dir", type=Path, required=True)
    ap.add_argument("--settle-seconds", type=float, default=20.0)
    ap.add_argument("--max-peer-seconds", type=float, default=180.0)
    ap.add_argument("--rom-profile", choices=("ui", "all"), default="ui")
    ap.add_argument("--video-pipeline", action=argparse.BooleanOptionalAction, default=True)
    ap.add_argument(
        "--ram-injector-plan",
        type=Path,
        default=None,
        help="apply this Step 2 RAM-only plan (build/ram-injector) instead of injecting "
        "the bundle into copy1 RAM",
    )
    ap.add_argument("--card-mib", type=int, default=8192)
    args = ap.parse_args(argv)

    bundle = json.loads(args.bundle.read_text(encoding="utf-8"))
    if args.video_pipeline:
        include_ids: set[int] | None = set(VIDEO_ROM_IDS)
    elif args.rom_profile == "ui":
        include_ids = set(UI_ROM_IDS)
    else:
        include_ids = None
    ctrl_addr = int(bundle["og_ctrl_addr"], 16)

    receipt: dict[str, Any] = {
        "schema": "b5-live-hooks/1",
        "mode": "b5-live-hooks",
        "video_pipeline": bool(args.video_pipeline),
        "rom_profile": "video" if args.video_pipeline else args.rom_profile,
        "rom_ids": sorted(hex(x) for x in include_ids) if include_ids is not None else "all",
        "limits": ZR_LIMITS_NOTE,
        "passed": False,
    }
    nav_trace_live: list[dict[str, Any]] = []
    wall_t0 = time.monotonic()

    if args.video_pipeline:
        raw_path = args.work_dir / "synth_6064x4040.raw"
        card_path = args.work_dir / "capture-card.raw"
        cmos_meta = create_synthetic_cmos(raw_path, width=6064, height=4040, bits=14)
        card_meta = create_empty_exfat_nvme_card(card_path, size_mib=args.card_mib)
        base_fixtures = build_video_base_fixtures()
        extra_props = build_video_extra_props(raw_path)
        extra_qemu_args = [
            "-drive",
            f"file={card_path},if=none,id=card,format=raw",
            "-device",
            "nvme,drive=card,serial=WL-ZR-CAPTURE,bus=dw-pcie,addr=0",
        ]
        pre_boot_qom = VIDEO_PRE_BOOT_QOM
        receipt["video_fixtures"] = {"cmos": cmos_meta, "card": card_meta}
    else:
        base_fixtures = ZR_BASE_FIXTURES
        extra_props = ZR_UI_EXTRA_FIXTURES
        extra_qemu_args = []
        pre_boot_qom = []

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
            peer, write_peers, boot_meta = boot_to_mcu_peer(
                sess,
                pins=C200_PEER_PINS,
                settle_seconds=args.settle_seconds,
                screen_dir=args.screens_dir,
                lens_status_reply=False,
            )
            if args.video_pipeline:
                write_peers = [wp for wp in write_peers if wp.channel != 8]
            peer.arm(C200_PEER_PINS["tripwire_update_from_card"], "tripwire")
            peer.arm(C200_PEER_PINS["tripwire_update_confirm"], "tripwire")

            assert sess.qt is not None and sess.qmp is not None
            geom_before = _read_u16_pairs(sess)
            if args.ram_injector_plan is not None:
                from tools.zr_ram_injector_apply import apply_and_chain

                mmu_before = _decode_mmu_ctx(sess.qt.read_bytes(MMU_CTX_ADDR, MMU_CTX_SIZE))
                receipt["ram_injector"] = {"plan_dir": str(args.ram_injector_plan)}
                apply_and_chain(sess, args.ram_injector_plan, receipt["ram_injector"], firmware_path=args.firmware, bundle_path=args.bundle)
                injection_meta = {
                    "mode": "ram-injector",
                    "injection_verified": bool(receipt["ram_injector"]["passed"]),
                    "mmu_ctx_before": mmu_before,
                    "apply": receipt["ram_injector"]["apply"],
                    "chain": receipt["ram_injector"]["chain"],
                    "remap": receipt["ram_injector"]["remap"],
                }
            else:
                injection_meta = _inject_bundle(sess, bundle)

            # Arm one-shot observers on open-gate cave symbols and C 2.00 pipeline sites
            symbols: dict[str, str] = bundle["symbols"]
            for sym_key, obs_label in (
                ("og_table5_nraw_hook", "diag_og_table5_cave"),
                ("og_cluster_c_hook_a", "diag_og_cluster_c_cave_a"),
                ("og_cluster_c_hook_b", "diag_og_cluster_c_cave_b"),
            ):
                peer.arm(int(symbols[sym_key], 16), obs_label)
            for addr, obs_label in PIPELINE_OBSERVERS:
                peer.arm(addr, obs_label)

            pulse_driver = StatusPulseDriver(sess, shared_timing=bool(args.video_pipeline))
            loop_meta = run_b5_video_workflow(
                sess,
                peer,
                write_peers,
                max_seconds=args.max_peer_seconds,
                pulse_driver=pulse_driver,
                work_dir=args.work_dir,
                nav_trace_out=nav_trace_live,
            )

            ctrl_after = _read_ctrl_block(sess, ctrl_addr)
            geom_after = _read_u16_pairs(sess)
            mmu_after = _decode_mmu_ctx(sess.qt.read_bytes(MMU_CTX_ADDR, MMU_CTX_SIZE))
            unknown = sess.stderr_unknown_lines()
            scanout = sess.qmp.qom_get_json("/machine", "engine1548-scanout-state")
            gfx = sess.qmp.qom_get_json("/machine", "graphics-state")
            stderr_diag = _scan_stderr_diagnostics(sess.stderr_path)

            final_cpu_pcs = {}
            for cpu_idx in range(sess.smp):
                regs = parse_registers(sess.qmp.hmp("info registers", cpu_idx))
                final_cpu_pcs[f"cpu{cpu_idx}"] = {
                    "pc": hex(regs.get("PC", 0)),
                    "lr": hex(regs.get("X30", 0)),
                }

            hook_hits_any = bool(
                ctrl_after["hit_counter_t5"] > 0
                or ctrl_after["hit_counter_cc"] > 0
                or any(h["label"].startswith("diag_") for h in peer.observer_hits)
            )
            passed = bool(
                injection_meta["injection_verified"]
                and injection_meta["mmu_ctx_before"]["page_191_free"]
                and mmu_after["page_191_allocated"]
                and peer.fault_hit is None
                and peer.tripwire_hit is None
                and len(unknown) == 0
                and hook_hits_any
            )

            receipt.update(
                {
                    "passed": passed,
                    "boot": boot_meta,
                    "injection": injection_meta,
                    "ctrl_after": ctrl_after,
                    "geometry_before": geom_before,
                    "geometry_after": geom_after,
                    "mmu_ctx_after": mmu_after,
                    "loop": loop_meta,
                    "observer_hits": peer.observer_hits,
                    "screens": peer.screens,
                    "fault_hit": peer.fault_hit,
                    "tripwire_hit": peer.tripwire_hit,
                    "unknown_count": len(unknown),
                    "unknown_lines": unknown[:20],
                    "tx_count": len(peer.tx_records),
                    "rx_count": len(peer.rx_records),
                    "engine1548_scanout": scanout,
                    "graphics_state": _summarize_graphics_state(gfx),
                    "stderr_diagnostics": stderr_diag,
                    "final_cpu_pcs": final_cpu_pcs,
                    "virtual_ns": sess.virtual_ns(),
                }
            )
    except Exception as exc:
        receipt["error"] = repr(exc)
        if nav_trace_live:
            receipt["nav_trace"] = nav_trace_live
        stderr_file = args.work_dir / "stderr.log"
        if stderr_file.is_file():
            lines = [ln for ln in stderr_file.read_text(encoding="utf-8", errors="replace").splitlines() if ln.strip()]
            receipt["stderr_head"] = lines[:30]
            receipt["stderr_tail"] = lines[-30:]
    receipt["host_seconds"] = round(time.monotonic() - wall_t0, 4)

    args.receipt.parent.mkdir(parents=True, exist_ok=True)
    args.receipt.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    return 0 if receipt.get("passed") else 2


if __name__ == "__main__":
    raise SystemExit(main())
