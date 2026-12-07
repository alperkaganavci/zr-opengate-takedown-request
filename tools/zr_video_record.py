#!/usr/bin/env python3
"""Clean-room C 2.00 video recording & pipeline-trace runner in `zr-qemu`.

Supports both stock C 2.00 baseline (`B6.1`, no `--bundle`) and patched open-gate runs
(`--bundle build/og-bundle/patch_bundle.json`). Drives `AudioPcmFeeder`, `ShutterGpioMirror`,
`StatusPulseDriver(shared_timing=True)`, clean menu exit, physical shutter travel, and post-run
read-only `exFAT` virtual card audit. Never touches camera/USB or modifies firmware on disk.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import struct
import sys
import time
from typing import Any, Iterable

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.zr_b5_live_hooks import (  # noqa: E402
    MMU_CTX_ADDR,
    MMU_CTX_SIZE,
    _decode_mmu_ctx,
    _inject_bundle,
    _read_ctrl_block,
    _read_u16_pairs,
)
from tools.zr_mcu_frames import encode_frames, key_input_body  # noqa: E402
from tools.zr_mcu_peer import (  # noqa: E402
    C200_PEER_PINS,
    AudioSerialPeer,
    McuPeer,
    ObservedMcuPeer,
    SerialWritePeer,
    StatusPulseDriver,
    _analyze_ppm_pixels,
    _detect_menu_highlight,
    _scan_stderr_diagnostics,
    _service_tick_ex,
    _summarize_graphics_state,
    boot_to_mcu_peer,
)
from tools import zr_task_table as task_table  # noqa: E402
from tools import zr_thread_table as thread_table  # noqa: E402
from tools.zr_qemu_session import ZR_LIMITS_NOTE, QemuSession, parse_registers  # noqa: E402
from tools.zr_video_fixtures import (  # noqa: E402
    VIDEO_PRE_BOOT_QOM,
    VIDEO_ROM_IDS,
    AudioPcmFeeder,
    ShutterGpioMirror,
    build_video_base_fixtures,
    build_video_extra_props,
    create_empty_exfat_nvme_card,
    create_synthetic_cmos,
    inspect_exfat_card_files,
)

# Persistent C 2.00 video actor callbacks (see B6.1 plan Step 2c)
C200_VIDEO_STARTED_CB = 0x40F74660
C200_VIDEO_STOPPED_CB = 0x40F746B4
C200_VIDEO_ACTOR_ADDR = 0xA02830D48
# Read-only C 2.00 UI / shutter gate / key telemetry addresses
C200_SHUTTER_BLOCK_ADDR = 0xA03F18A64
C200_MENU_FSM_STATE_ADDR = 0xA0284C308 + 0x50
C200_KEY_PAUSE_FLAG_ADDR = 0xA034E64F8
C200_KEY_PARSED_STATUS_ADDR = 0xA034E64FC
C200_SELECTOR57_CACHED_ADDR = 0xA035B9478
C200_VIEW_MODE_BYTE_ADDR = 0xA02835E18
C200_APP_STATE_ADDR = 0xA0282FC78
C200_UI_KEY_CB_ADDR = 0xA034E64D8
C200_UI_KEY_READY_ADDR = 0xA03503B71
C200_UI_KEY_LOCKED_ADDR = 0xA03503EF4
C200_UI_KEY_DEFER_ADDR = 0xA03503F08
C200_UI_KEY_ASYNC_WAIT_ADDR = 0xA03508809
C200_POOL11_DESC_ADDR = 0xA032463E0
C200_VIDEO_SAVED_IMGINFO_ADDR = 0xA03F0BC28
C200_VIDEO_REC_CAPTURE_FLAG_ADDR = 0xA03F0BC48
C200_POOL11_ARRAY_FLAG_ADDR = 0xA03F0B044
C200_POOL11_ARRAY_ADDR = 0xA03F0B050
C200_POOL11_QUEUE_ADDR = 0xA03EC3968

# Read-only one-shot C 2.00 pipeline observer breakpoints
RECORD_PIPELINE_OBSERVERS: tuple[tuple[int, str], ...] = (
    (0x40F30B4C, "diag_table5_entry"),
    (0x4125F330, "diag_cluster_c_primary"),
    (0x4125F3A0, "diag_cluster_c_fallback"),
    (0x4125F484, "diag_inner_6060x3410"),
    (0x4125F774, "diag_size_6048x3402"),
    (0x4125FCA0, "diag_cluster_d_entry"),
    (0x4125DE80, "diag_cluster_e_entry"),
    (0x4125D980, "diag_plan_height_6064x3432"),
    (0x4125E040, "diag_cluster_e_3432_a"),
    (0x4125E098, "diag_cluster_e_3432_b"),
    (0x412A0730, "diag_nrmt_6060x3410"),
    (0x412A1538, "diag_crop_6048x3402"),
    (0x40707E40, "diag_nctg_height_3402"),
    (0x4070843C, "diag_proxy_main_6048x3402"),
    (0x40EBC70C, "diag_raw_dim_ebc70c"),
    (0x40F09508, "diag_raw_dim_f09508"),
    (0x40F0C9B0, "diag_raw_dim_f0c9b0"),
    (0x40F15A58, "diag_raw_dim_f15a58"),
    (0x40F05D88, "diag_pool_slot_151800"),
)

# The read plan of the task tables is in `tools/zr_task_table.py`. One parser (`collect`)
# serves the emulator (`dump_task_table` below) and the camera read
# (`tools/zr_usb_live.py tasks`). Evidence: emulator receipts lv3 and lv4 (2026-12-05).
CODE_LOW = 0x40160000
CODE_HIGH = 0x41860000
RAM_LOW = 0xA00000000
RAM_HIGH = 0xA20000000
# C 2.00 key input consumer & UI dispatch observers
KEY_CONSUMER_VA = 0x40F39BA4
KEY_EVENT_TASK_VA = 0x40F39290
UI_MODE_VIEW_DISPATCH_VA = 0x40413760
UI_MENU_KEY_HANDLER_VA = 0x40528FEC
UI_KEY_LOCK_VA = 0x40F43294
UI_KEY_UNLOCK_VA = 0x40F43330
STOP_STREAM_VA = 0x41093294
STOP_STREAM_CALLER_1_VA = 0x41178698
STOP_STREAM_CALLER_2_VA = 0x4117EA58
STOP_STREAM_CALLER_3_VA = 0x41182DD8
# Read-only lifecycle points that can be hot during streaming; never armed by default.
HOT_LIFECYCLE_NAMES: frozenset[str] = frozenset(
    {
        "native_source_forward_consume",
        "native_source_forward_vcall",
        "native_source_forward_return",
        "native_source_stream_callback",
        "native_source_stream0_consumer",
        "native_source_stream1_consumer",
        "native_source_trigger_consume",
        "native_movie_source_trigger",
        "native_movie_source_gate",
        "native_movie_source_get_call",
        "native_movie_source_get_return",
        "native_movie_source_callback",
        "native_movie_submit_return",
    }
)


def load_lifecycle_points(path: Path, *, include_hot: bool = False) -> dict[str, int]:
    """Load `{name: {"va200": "0x..."}}` and return `{name: VA}` for mapped, non-hot points."""
    raw = json.loads(path.read_text(encoding="utf-8"))
    out: dict[str, int] = {}
    for name, rec in raw.items():
        va = rec.get("va200") if isinstance(rec, dict) else None
        if not va:
            continue
        if not include_hot and name in HOT_LIFECYCLE_NAMES:
            continue
        out[name] = int(va, 16)
    return out


def dump_threads(sess: QemuSession, *, max_stack_words: int = 128) -> dict[str, Any]:
    """Read-only dump of the kernel thread table: state, wait object and stack words of each thread.

    The parser is `collect` in `tools/zr_thread_table.py`. The camera read will use the
    same parser. `max_stack_words` sets the number of bytes read from each stack. The
    emulator also keeps the raw bytes of each span that the parser reads (`raw_spans`),
    so an offline analysis can confirm the layout of the kernel structures.
    """
    assert sess.qt is not None
    stack_bytes = 8 * min(max(max_stack_words, 8), thread_table.STACK_BYTES_MAX // 8)

    def read(address: int, length: int) -> bytes:
        return sess.qt.read_bytes_chunked(address, length, chunk=0x1000)

    raw: list[tuple[int, bytes]] = []
    out = thread_table.collect(read, stack_bytes=stack_bytes, raw=raw)
    out["raw_spans"] = [
        {"address": hex(address), "length": len(data), "raw": data.hex()} for address, data in raw
    ]
    return out


def dump_task_table(sess: QemuSession, *, max_stack_words: int = 512) -> dict[str, Any]:
    """Read-only scan of the C 2.00 task tables: saved contexts, their resume addresses and stack code words.

    The parser is `collect` in `tools/zr_task_table.py`. The camera read uses the
    same parser. `max_stack_words` sets the number of bytes read from each stack.
    """
    assert sess.qt is not None
    stack_bytes = 8 * min(max(max_stack_words, 8), task_table.STACK_BYTES_MAX // 8)

    def read(address: int, length: int) -> bytes:
        return sess.qt.read_bytes_chunked(address, length, chunk=0x1000)

    out = task_table.collect(read, stack_bytes=stack_bytes)
    # The emulator also keeps the raw bytes of each block of the region that has data.
    # With them an offline analysis can learn what the tables in the region are.
    # The camera report has no such bytes.
    if out["region_base"] is not None and "stopped" not in out:
        array = read(int(out["region_base"], 16), task_table.TASK_REGION_BYTES)
        stride = task_table.TASK_REGION_STRIDE
        out["raw_blocks"] = [
            {"slot": index + 1, "raw": array[index * stride : (index + 1) * stride].hex()}
            for index in range(task_table.TASK_REGION_SLOTS)
            if any(array[index * stride : (index + 1) * stride])
        ]
    return out


def _compact_frames(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Keep only routing metadata of MCU frames (no pointers, no bytes)."""
    keys = ("index", "family", "route", "type", "complete", "tx_index")
    return [{k: row[k] for k in keys if k in row} for row in rows]


def _safe_qom_get(sess: QemuSession, prop: str) -> Any:
    assert sess.qmp is not None
    try:
        return sess.qmp.qom_get_json("/machine", prop)
    except Exception as exc:
        return {"error": repr(exc)}


def _read_ui_ram_snapshot(sess: QemuSession) -> dict[str, Any]:
    """Read C 2.00 UI/key RAM telemetry assuming the guest is already stopped."""
    assert sess.qt is not None
    shutter_block = sess.qt.read_u32(C200_SHUTTER_BLOCK_ADDR)
    menu_fsm = sess.qt.read_u32(C200_MENU_FSM_STATE_ADDR)
    key_pause_flag = sess.qt.read_bytes(C200_KEY_PAUSE_FLAG_ADDR, 1)[0]
    parsed_switches_raw = sess.qt.read_bytes(C200_KEY_PARSED_STATUS_ADDR, 12)
    parsed_switches = [hex(w) for w in struct.unpack("<3I", parsed_switches_raw)]
    parsed_selector57 = struct.unpack("<H", sess.qt.read_bytes(C200_KEY_PARSED_STATUS_ADDR + 0x26, 2))[0]
    cached_selector57 = sess.qt.read_u32(C200_SELECTOR57_CACHED_ADDR)
    view_mode_byte = sess.qt.read_bytes(C200_VIEW_MODE_BYTE_ADDR, 1)[0]
    app_state = sess.qt.read_u32(C200_APP_STATE_ADDR)
    ui_key_cb_va = sess.qt.read_u64(C200_UI_KEY_CB_ADDR)
    ui_key_ready = sess.qt.read_bytes(C200_UI_KEY_READY_ADDR, 1)[0]
    ui_key_locked = sess.qt.read_bytes(C200_UI_KEY_LOCKED_ADDR, 1)[0]
    ui_key_defer = sess.qt.read_bytes(C200_UI_KEY_DEFER_ADDR, 1)[0]
    ui_key_async_wait = sess.qt.read_bytes(C200_UI_KEY_ASYNC_WAIT_ADDR, 1)[0]
    pool11_hdr = sess.qt.read_bytes(C200_POOL11_DESC_ADDR, 0x50)
    pool11_kind = struct.unpack_from("<I", pool11_hdr, 0x14)[0]
    pool11_free_head = struct.unpack_from("<Q", pool11_hdr, 0x20)[0]
    pool11_free_count = struct.unpack_from("<Q", pool11_hdr, 0x30)[0]
    pool11_used_head = struct.unpack_from("<Q", pool11_hdr, 0x38)[0]
    pool11_used_count = struct.unpack_from("<Q", pool11_hdr, 0x48)[0]
    pool11_disabled = int(sess.qt.read_bytes(C200_POOL11_DESC_ADDR + 0x5EC0, 1)[0])
    saved_imginfo_ptr = sess.qt.read_u64(C200_VIDEO_SAVED_IMGINFO_ADDR)
    rec_capture_flag = int(sess.qt.read_bytes(C200_VIDEO_REC_CAPTURE_FLAG_ADDR, 1)[0])
    pool11_array_flag = sess.qt.read_u32(C200_POOL11_ARRAY_FLAG_ADDR)
    pool11_array_ptrs = struct.unpack("<14Q", sess.qt.read_bytes(C200_POOL11_ARRAY_ADDR, 0x70))
    pool11_array_nonzero = sum(1 for v in pool11_array_ptrs if v != 0)
    pool11_queue_state = list(sess.qt.read_bytes(C200_POOL11_QUEUE_ADDR + 0x1D, 3))
    return {
        "shutter_block_mask": hex(shutter_block),
        "menu_fsm_state": hex(menu_fsm),
        "key_pause_flag": int(key_pause_flag),
        "parsed_switches": parsed_switches,
        "parsed_selector57": int(parsed_selector57),
        "cached_selector57": int(cached_selector57),
        "view_mode_byte": int(view_mode_byte),
        "app_state": int(app_state),
        "ui_key_cb_va": hex(ui_key_cb_va),
        "ui_key_ready": int(ui_key_ready),
        "ui_key_locked": int(ui_key_locked),
        "ui_key_defer": int(ui_key_defer),
        "ui_key_async_wait": int(ui_key_async_wait),
        "pool11_kind": int(pool11_kind),
        "pool11_disabled": pool11_disabled,
        "pool11_free_empty": bool(pool11_free_head == C200_POOL11_DESC_ADDR + 0x20),
        "pool11_free_count": int(pool11_free_count),
        "pool11_used_empty": bool(pool11_used_head == C200_POOL11_DESC_ADDR + 0x38),
        "pool11_used_count": int(pool11_used_count),
        "saved_imginfo_ptr": hex(saved_imginfo_ptr),
        "rec_capture_flag": rec_capture_flag,
        "pool11_array_flag": int(pool11_array_flag),
        "pool11_array_nonzero": int(pool11_array_nonzero),
        "pool11_queue_state": pool11_queue_state,
    }


def _poll_ram_video_callback(
    sess: QemuSession, peer: McuPeer, label: str
) -> dict[str, Any] | None:
    """Build a callback receipt from the video actor's committed state.

    Code breakpoints on the RAM route's remapped pages are unsafe in this QEMU
    build. The stock C 2.00 callbacks provide a read-only alternative: the start
    callback changes actor state 5 -> 6 only for result 0, and the stop callback
    changes state 7 -> 0 only for result 0. Poll those committed states instead.
    """
    if label not in ("video_started_cb", "video_stopped_cb"):
        raise ValueError(f"unsupported video callback label: {label}")
    expected_state = 6 if label == "video_started_cb" else 0
    assert sess.qt is not None
    actor_state = sess.qt.read_u32(C200_VIDEO_ACTOR_ADDR + 0x240)
    if actor_state != expected_state:
        return None
    actor_selector = sess.qt.read_bytes(C200_VIDEO_ACTOR_ADDR + 0x254, 1)[0]
    rec = {
        "label": label,
        "cpu": None,
        "pc": hex(C200_VIDEO_STARTED_CB if label == "video_started_cb" else C200_VIDEO_STOPPED_CB),
        "x00": hex(C200_VIDEO_ACTOR_ADDR),
        "x01": None,
        "result": 0,
        "result_source": "committed actor state after the stock zero-result callback path",
        "actor_state": actor_state,
        "actor_selector": actor_selector,
        "virtual_ns": sess.virtual_ns(),
        "source": "ram-actor-state-poll",
    }
    peer.video_callbacks.append(rec)
    peer.observer_hits.append(rec)
    return rec


def _inject_bundle_with_limit_reserve(
    sess: QemuSession, bundle: dict[str, Any], *, safe_mode: int = 0
) -> dict[str, Any]:
    """Run B5 bundle injection AND set `mmu_ctx.total_pool_pages = 191` per B6.0 proof."""
    assert sess.qt is not None
    meta = _inject_bundle(sess, bundle, safe_mode=safe_mode)
    sess.qt.write_bytes(MMU_CTX_ADDR + 0x10, struct.pack("<I", 191))
    mmu_after_limit = _decode_mmu_ctx(sess.qt.read_bytes(MMU_CTX_ADDR, MMU_CTX_SIZE))
    if mmu_after_limit["total_pool_pages"] != 191 or not mmu_after_limit["page_191_allocated"]:
        raise RuntimeError(f"Failed B6.0 defense-in-depth reserve: {mmu_after_limit}")
    meta["mmu_ctx_after_limit_reserve"] = mmu_after_limit
    return meta


# L2 blocks the RAM-only plan remaps (mirrors tools.zr_ram_injector). Debugger
# breakpoint inserts on pages inside these blocks hang this QEMU build, so on
# the ram-injector route they are skipped; the OG_CTRL hit counters carry the
# hook-execution proof instead.
RAM_INJECTOR_TOUCHED_L2 = frozenset({3, 5, 7, 8, 9})


def _va_in_touched_block(va: int) -> bool:
    return ((va >> 21) & 0x1FF) in RAM_INJECTOR_TOUCHED_L2


def parse_diag_points(text: str) -> list[tuple[int, str]]:
    """Parse `--diag-points`: `0xVA=name[,0xVA=name ...]` (empty text gives no point).

    The name keeps the hit label `diag_<name>` plain: ASCII letters, digits and
    underscore, and no digit first. An address is 4-byte aligned code of the image.
    """
    points: list[tuple[int, str]] = []
    seen: set[int] = set()
    for item in text.split(","):
        item = item.strip()
        if not item:
            continue
        va_text, sep, name = item.partition("=")
        va_text = va_text.strip()
        name = name.strip()
        if not sep or not va_text.lower().startswith("0x"):
            raise ValueError(f"Bad diag point {item!r}: expected 0xVA=name")
        va = int(va_text, 16)
        if va % 4 or not 0x40000000 <= va < 0xA0000000:
            raise ValueError(f"Bad diag point address {item!r}")
        if not name or name[0] in "0123456789" or not all(ch.isascii() and (ch.isalnum() or ch == "_") for ch in name):
            raise ValueError(f"Bad diag point name {item!r}")
        if va in seen:
            raise ValueError(f"Duplicate diag point address {va:#x}")
        seen.add(va)
        points.append((va, name))
    return points


def with_vm_paused(sess: QemuSession, action: Any) -> bool:
    """Run `action` with the VM stopped. Start the VM again only if it ran before.

    A debugger point that went into a RUNNING VM got no answer from the gdb stub of
    this QEMU build (3 runs of 2026-12-06, TH15 to TH17). The points of the tool go in
    while the VM is stopped. Returns whether the VM ran before the call.
    """
    assert sess.qmp is not None
    was_running = bool(sess.qmp.query_status().get("running"))
    if was_running:
        sess.qmp.stop()
    try:
        action()
    finally:
        if was_running:
            sess.qmp.cont()
    return was_running



def _arm_observer(peer: Any, *, ram_route: bool, va: int, label: str,
                  persistent: bool = False) -> None:
    """Arm a debugger observer unless it sits on a remapped-page block.

    Breakpoint inserts on pages inside the RAM-only plan's remapped blocks hang
    this QEMU build, so those arms are skipped at the call site (the OG_CTRL hit
    counters and the card audit carry the proof). Patching peer.arm wholesale is
    not safe: it starves the display bring-up.
    """
    if ram_route and _va_in_touched_block(va):
        peer.skipped_remapped.append({"va": hex(va), "label": label})
        return
    if persistent:
        peer.arm_persistent(va, label)
    else:
        peer.arm(va, label)


def _read_ctrl_phase(sess: QemuSession, ctrl_addr: int) -> dict[str, Any]:
    """Hook counters for a phase snapshot. A failed read is recorded, never raised."""
    try:
        return _read_ctrl_block(sess, ctrl_addr)
    except Exception as exc:  # a snapshot must not stop the flow
        return {"error": repr(exc)}


class HookSafeModeSwitch:
    """Emulator test aid: set the control block's `safe_mode` word through QTest.

    Nothing here reaches a camera. `--late-enable-hooks` uses it to keep the hooks
    inert from the chain to the end of the live view and to enable them right
    before the REC key. That is the software model of a latch on the video state.
    """

    #: phase boundaries at which the hooks can be enabled
    ENABLE_PHASES = ("menu_configured", "liveview_streaming")

    def __init__(self, sess: QemuSession, ctrl_addr: int, *, enable_phase: str = "liveview_streaming") -> None:
        assert sess.qt is not None
        if enable_phase not in self.ENABLE_PHASES:
            raise ValueError(f"Unknown enable phase: {enable_phase!r}")
        self._sess = sess
        self.ctrl_addr = ctrl_addr
        #: `menu_configured` is the end of the menu configuration (the live view of
        #: the video mode starts after it). `liveview_streaming` is the last boundary
        #: before the REC key.
        self.enable_phase = enable_phase
        self.events: list[dict[str, Any]] = []

    def set(self, value: int, reason: str) -> dict[str, Any]:
        assert self._sess.qt is not None
        self._sess.qt.write_bytes(self.ctrl_addr + 8, struct.pack("<I", value))
        back = struct.unpack("<I", self._sess.qt.read_bytes(self.ctrl_addr + 8, 4))[0]
        rec = {
            "reason": reason,
            "safe_mode_written": value,
            "safe_mode_readback": back,
            "virtual_ns": self._sess.virtual_ns(),
        }
        self.events.append(rec)
        return rec

    def at_phase(self, phase_name: str) -> None:
        """Enable the hooks once, at the configured phase boundary."""
        if phase_name == self.enable_phase and not any(e["safe_mode_written"] == 0 for e in self.events):
            self.set(0, f"enable-at-{phase_name}")


def run_video_record_workflow(
    sess: QemuSession,
    peer: McuPeer,
    write_peers: list[SerialWritePeer],
    *,
    max_seconds: float,
    clip_seconds: float,
    video_format: str,
    pulse_driver: StatusPulseDriver,
    pcm_feeder: AudioPcmFeeder,
    gpio_mirror: ShutterGpioMirror,
    work_dir: Path,
    audio_peer: AudioSerialPeer | None = None,
    nav_trace_out: list[dict[str, Any]] | None = None,
    diag_out: dict[str, Any] | None = None,
    on_ui_ready: Any = None,
    flow: str = "upstream",
    stop_after: str | None = None,
    phase_hook: Any = None,
    phases_out: list[dict[str, Any]] | None = None,
    selector_half: bool = True,
    poll_ram_video_callbacks: bool = False,
    ctrl_addr: int | None = None,
    hold_after_liveview: float = 0.0,
    diag_points: list[tuple[int, str]] | None = None,
) -> dict[str, Any]:
    """Boot to HUD, configure Video format + 6.0K <=30p, exit Menu cleanly, and record 1 clip.

    `flow` is "upstream" (photo AUTO -> P -> live view -> selector 57 -> video) or "b5"
    (no photo live view before the selector switch). `stop_after` ends the workflow at a
    named phase for diagnosis. `phase_hook(name)` runs at each phase boundary. With
    `ctrl_addr`, each phase snapshot holds the hook counters of the control block. With
    `stop_after == "liveview"` and `hold_after_liveview` > 0, the running video live view
    stays on for that many host seconds after the phase `liveview_streaming`. Then the
    workflow records the phase `liveview_held`. `diag_points` are read-only debugger points
    of that window: each hit goes to `peer.observer_hits` (x0..x3, x19, x20, lr, time).
    """
    assert sess.qmp is not None
    if flow not in ("upstream", "b5"):
        raise ValueError(f"Unknown flow: {flow!r}")
    if stop_after not in (None, "ui", "photo", "switch", "menu", "liveview", "record"):
        raise ValueError(f"Unknown stop_after phase: {stop_after!r}")
    if hold_after_liveview < 0:
        raise ValueError("hold_after_liveview must be 0 or more")
    wall_start = time.monotonic()
    deadline = wall_start + max_seconds
    ui_ready_at: float | None = None
    visible_ui_ready_virtual_ns: int | None = None
    delivered_keys: list[dict[str, Any]] = []
    nav_trace: list[dict[str, Any]] = nav_trace_out if nav_trace_out is not None else []
    phases: list[dict[str, Any]] = phases_out if phases_out is not None else []
    probe_path = work_dir / "record_nav_probe.ppm"
    selectors_state: dict[int, int] = {0x57: 2}

    def _service_step(duration_sec: float, *, fetch_scanout: bool = False) -> int:
        step_end = min(deadline, time.monotonic() + duration_sec)
        frames = 0
        active_streak = 0
        while time.monotonic() < step_end:
            frames, active = _service_tick_ex(
                sess, peer, write_peers, pulse_driver, fetch_scanout=fetch_scanout
            )
            if active:
                active_streak += 1
                if (active_streak % 8) == 0:
                    pcm_feeder.tick()
            else:
                active_streak = 0
                pcm_feeder.tick()
                time.sleep(0.005)
        return frames

    def _service_virtual(target_vsec: float, max_host_sec: float = 15.0) -> int:
        v_start = sess.virtual_ns()
        h_end = min(deadline, time.monotonic() + max_host_sec)
        frames = 0
        active_streak = 0
        while time.monotonic() < h_end:
            frames, active = _service_tick_ex(
                sess, peer, write_peers, pulse_driver, fetch_scanout=False
            )
            if active:
                active_streak += 1
                if (active_streak % 8) == 0:
                    pcm_feeder.tick()
            else:
                active_streak = 0
                pcm_feeder.tick()
            if (sess.virtual_ns() - v_start) / 1e9 >= target_vsec:
                break
            if not active:
                time.sleep(0.005)
        return frames

    def _wait_audio_and_switch_settle(
        min_vsec: float = 4.0, idle_vsec: float = 3.5, max_host_sec: float = 90.0
    ) -> None:
        start_vns = sess.virtual_ns()
        h_end = min(deadline, time.monotonic() + max_host_sec)
        last_audio_tuple = (
            (audio_peer.register_writes, audio_peer.program_writes, audio_peer.register_reads)
            if audio_peer is not None
            else None
        )
        last_audio_change_vns = start_vns
        next_qom_check = 0.0
        cached_vframes = 0
        active_streak = 0
        while time.monotonic() < h_end:
            _frames, active = _service_tick_ex(
                sess, peer, write_peers, pulse_driver, fetch_scanout=False
            )
            if active:
                active_streak += 1
                if (active_streak % 8) == 0:
                    pcm_feeder.tick()
            else:
                active_streak = 0
                pcm_feeder.tick()
            now_vns = sess.virtual_ns()
            if audio_peer is not None:
                cur_audio_tuple = (
                    audio_peer.register_writes,
                    audio_peer.program_writes,
                    audio_peer.register_reads,
                )
                if cur_audio_tuple != last_audio_tuple:
                    last_audio_tuple = cur_audio_tuple
                    last_audio_change_vns = now_vns
            host_now = time.monotonic()
            if host_now >= next_qom_check:
                next_qom_check = host_now + 0.5
                raw_st = _safe_qom_get(sess, "raw-pipeline-state")
                cached_vframes = int(raw_st.get("video_frames", 0)) if isinstance(raw_st, dict) else 0
            audio_idle_for = (now_vns - last_audio_change_vns) / 1e9
            elapsed_v = (now_vns - start_vns) / 1e9
            if (cached_vframes >= 1 and audio_idle_for >= 0.5) or (
                audio_idle_for >= idle_vsec and elapsed_v >= min_vsec
            ):
                break
            if not active:
                time.sleep(0.005)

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
        active_streak = 0
        while time.monotonic() < wait_end and (peer.pending or peer.rx is not None or peer.rx_retiring):
            _frames, active = _service_tick_ex(
                sess, peer, write_peers, pulse_driver, fetch_scanout=False
            )
            if active:
                active_streak += 1
                if (active_streak % 8) == 0:
                    pcm_feeder.tick()
            else:
                active_streak = 0
                pcm_feeder.tick()
                time.sleep(0.005)

    def _enqueue_key(label: str, pressed: Iterable[str]) -> None:
        assert sess.qmp is not None
        body = key_input_body(pressed, selectors=selectors_state)
        frame = encode_frames(body, family=2)[0]
        st = sess.qmp.query_status()
        if st["running"]:
            sess.qmp.stop()
            peer.handle_stop()
        gpio_mirror.sync_from_key_body(sess, body)
        peer.enqueue_frame(2, body, frame)
        sess.qmp.cont()
        delivered_keys.append(
            {
                "index": len(delivered_keys),
                "label": label,
                "half": int(body[7]),
                "full": int(body[8]),
                "virtual_ns": sess.virtual_ns(),
            }
        )

    def _send_key_and_settle(
        key_name: str, prev_sha: str, step_idx: int, *, dump_tag: str | None = None
    ) -> dict[str, Any]:
        _wait_rx_idle(5.0)
        _enqueue_key(f"{key_name}-press", (key_name,))
        _service_virtual(0.35, max_host_sec=5.0)
        _wait_rx_idle(5.0)
        _enqueue_key(f"{key_name}-release", ())

        release_v0 = sess.virtual_ns()
        settle_end = min(deadline, time.monotonic() + 6.0)
        sha = prev_sha
        hl: dict[str, Any] = {"active_tab": None, "active_row": None}
        while time.monotonic() < settle_end:
            _service_step(0.25)
            sha, _px, hl = _probe_screen()
            if sha != prev_sha and (sess.virtual_ns() - release_v0) / 1e9 >= 0.5:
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

    def _send_shutter_cycle(tag_prefix: str) -> None:
        _wait_rx_idle(5.0)
        _enqueue_key(f"{tag_prefix}-half-press", ("half",))
        _service_virtual(0.5, max_host_sec=15.0)
        _wait_rx_idle(5.0)
        _enqueue_key(f"{tag_prefix}-full-press", ("half", "full"))
        _service_virtual(2.0, max_host_sec=30.0)
        _wait_rx_idle(5.0)
        _enqueue_key(f"{tag_prefix}-half-held", ("half",))
        _service_virtual(0.5, max_host_sec=15.0)
        _wait_rx_idle(5.0)
        _enqueue_key(f"{tag_prefix}-half-release", ())
        _service_virtual(0.5, max_host_sec=15.0)

    def _read_firmware_ui_state() -> dict[str, Any]:
        assert sess.qmp is not None and sess.qt is not None
        st = sess.qmp.query_status()
        did_stop = False
        if st.get("running"):
            sess.qmp.stop()
            peer.handle_stop()
            did_stop = True
        snap = _read_ui_ram_snapshot(sess)
        if did_stop:
            sess.qmp.cont()
        return snap

    def _phase(name: str) -> dict[str, Any]:
        """Record a phase boundary: counters, pipeline state, key RAM state, observer hit counts."""
        raw_st = _safe_qom_get(sess, "raw-pipeline-state")
        e150c_st = _safe_qom_get(sess, "engine150c-state")
        snap: dict[str, Any] = {
            "phase": name,
            "wall_s": round(time.monotonic() - wall_start, 3),
            "virtual_ns": sess.virtual_ns(),
            "tx_count": len(peer.tx_records),
            "rx_count": len(peer.rx_records),
            "raw_frames": raw_st.get("frames") if isinstance(raw_st, dict) else None,
            "raw_video_frames": raw_st.get("video_frames") if isinstance(raw_st, dict) else None,
            "engine150c_active": e150c_st.get("active") if isinstance(e150c_st, dict) else None,
            "audio_reg_writes": audio_peer.summary()["register_writes"] if audio_peer is not None else None,
            "observer_hits": peer.hit_counts() if isinstance(peer, ObservedMcuPeer) else {},
            "og_ctrl": _read_ctrl_phase(sess, ctrl_addr) if ctrl_addr is not None else None,
            **_read_firmware_ui_state(),
        }
        phases.append(snap)
        if phase_hook is not None:
            phase_hook(name)
        return snap

    def _result(stopped_after: str | None = None) -> dict[str, Any]:
        return {
            "flow": flow,
            "stopped_after": stopped_after,
            "video_format": video_format,
            "clip_seconds_target": clip_seconds,
            "delivered_keys": delivered_keys,
            "nav_trace": nav_trace,
            "phases": phases,
            "ui_ready_elapsed": (round(ui_ready_at - wall_start, 4) if ui_ready_at else None),
            "visible_ui_ready_virtual_ns": visible_ui_ready_virtual_ns,
            "started_callback": started_cb,
            "stopped_callback": stopped_cb,
            "recorded_virtual_seconds": (
                round((rec_stop_vns - rec_start_vns) / 1e9, 4)
                if (rec_start_vns is not None and rec_stop_vns is not None)
                else None
            ),
            "photo_liveview_frames": photo_liveview_frames,
            "photo_exit_trace": photo_exit_trace,
            "video_switch_trace": video_switch_trace,
            "exit_poll_trace": exit_poll_trace,
            "liveview_wait_trace": liveview_wait_trace,
            "liveview_hold_trace": liveview_hold_trace,
            "mid_qom_snapshots": mid_qom_snapshots,
        }

    sess.qmp.cont()
    started_cb: dict[str, Any] | None = None
    stopped_cb: dict[str, Any] | None = None
    mid_qom_snapshots: list[dict[str, Any]] = []
    photo_exit_trace: list[dict[str, Any]] = []
    video_switch_trace: list[dict[str, Any]] = []
    exit_poll_trace: list[dict[str, Any]] = []
    liveview_wait_trace: list[dict[str, Any]] = []
    liveview_hold_trace: list[dict[str, Any]] = []
    photo_liveview_frames: int = 0
    if diag_out is not None:
        diag_out["photo_exit_trace"] = photo_exit_trace
        diag_out["video_switch_trace"] = video_switch_trace
        diag_out["exit_poll_trace"] = exit_poll_trace
        diag_out["liveview_wait_trace"] = liveview_wait_trace
        diag_out["liveview_hold_trace"] = liveview_hold_trace
    rec_start_vns: int | None = None
    rec_stop_vns: int | None = None

    try:
        # 1. Wait for visible shooting HUD (Photo AUTO modal, selector 0x57 = 2)
        visible_deadline: float | None = None
        cur_sha = ""
        cur_hl: dict[str, Any] = {"active_tab": None, "active_row": None}
        while time.monotonic() < deadline:
            frames = _service_step(0.5, fetch_scanout=True)
            if peer.ui_activated and peer.dsi_display_on and ui_ready_at is None:
                ui_ready_at = time.monotonic()
                visible_deadline = min(deadline, ui_ready_at + 45.0)
            if ui_ready_at is not None and frames >= 2:
                cur_sha, px, cur_hl = _probe_screen()
                if px.get("visible_ui_ready") is True:
                    _capture_tag("ui_visible_ready")
                    visible_ui_ready_virtual_ns = sess.virtual_ns()
                    if on_ui_ready is not None:
                        on_ui_ready()
                    break
                if visible_deadline is not None and time.monotonic() >= visible_deadline:
                    raise RuntimeError(f"Shooting UI did not become visibly ready within 45s: {px}")
        if visible_ui_ready_virtual_ns is None:
            raise RuntimeError("Timed out before shooting UI became visibly ready")

        _phase("ui_visible")
        if stop_after == "ui":
            return _result("ui")

        _service_step(1.0)
        step_idx = 1

        def _do_key(name: str, dump_tag: str | None = None) -> dict[str, Any]:
            nonlocal step_idx, cur_sha, cur_hl
            res = _send_key_and_settle(name, cur_sha, step_idx, dump_tag=dump_tag)
            cur_sha = str(res["sha256"])
            cur_hl = {"active_tab": res["active_tab"], "active_row": res["active_row"]}
            step_idx += 1
            return res

        if flow == "upstream":
            # 2. Clear Photo AUTO -> P on Tab 0 & exit Photo Menu -> Photo P Live View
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
                raise RuntimeError(f"Photo MENU did not open: last={res}")
            _capture_tag("photo_menu_open")

            for _ in range(3):
                if res["active_tab"] is not None:
                    break
                res = _do_key("left")
            if res["active_tab"] is None:
                raise RuntimeError(f"Could not focus Photo menu left tab rail: last={res}")

            photo_tab_steps = 0
            while res["active_tab"] != 0:
                if res["active_tab"] is None or photo_tab_steps >= 7:
                    raise RuntimeError(f"Failed reaching Photo Tab 0: trace={nav_trace[-4:]}")
                res = _do_key("up" if int(res["active_tab"]) > 0 else "down")
                photo_tab_steps += 1
            res = _do_key("right")

            downs_to_photo_mode = max(0, 5 - int(res["active_row"] or 0))
            for idx in range(downs_to_photo_mode):
                res = _do_key("down", dump_tag="tab0_mode_row" if idx == downs_to_photo_mode - 1 else None)
            res = _do_key("right", dump_tag="tab0_mode_list")
            res = _do_key("down")
            res = _do_key("center", dump_tag="tab0_mode_p_after")
            _service_step(0.8)

            res = _do_key("menu", dump_tag="photo_menu_exit_rail")
            _service_step(0.8)
            photo_menu_sha, _px, cur_hl = _probe_screen()

            _wait_rx_idle(5.0)
            _enqueue_key("photo-half-press", ("half",))
            _service_virtual(0.5, max_host_sec=10.0)
            _wait_rx_idle(5.0)
            _enqueue_key("photo-half-release", ())
            p_release_vns = sess.virtual_ns()

            p_exit_start = time.monotonic()
            p_exit_deadline = min(deadline, p_exit_start + 25.0)
            p_next_probe = p_exit_start
            p_next_trace = p_exit_start
            p_rail_fallback_sent = False
            menu_closed_at: float | None = None
            while time.monotonic() < p_exit_deadline:
                _service_step(0.5)
                now_t = time.monotonic()
                if not p_rail_fallback_sent and (now_t - p_exit_start) >= 6.0:
                    cur_sha, _px, cur_hl = _probe_screen()
                    if cur_hl.get("active_tab") is not None:
                        res = _do_key("menu", dump_tag="photo_menu_exit_rail_second")
                        _service_step(1.0)
                        _wait_rx_idle(5.0)
                        _enqueue_key("photo-half-fallback-press", ("half",))
                        _service_virtual(0.5, max_host_sec=10.0)
                        _wait_rx_idle(5.0)
                        _enqueue_key("photo-half-fallback-release", ())
                        p_release_vns = sess.virtual_ns()
                    p_rail_fallback_sent = True
                if now_t >= p_next_probe:
                    p_next_probe = now_t + 1.0
                    cur_sha, _px, cur_hl = _probe_screen()
                    raw_st = _safe_qom_get(sess, "raw-pipeline-state")
                    raw_frames_now = int(raw_st.get("frames", 0)) if isinstance(raw_st, dict) else 0
                    if now_t >= p_next_trace:
                        p_next_trace = now_t + 3.0
                        ui_st = _read_firmware_ui_state()
                        photo_exit_trace.append(
                            {
                                "elapsed_s": round(now_t - p_exit_start, 2),
                                "virtual_ns": sess.virtual_ns(),
                                "sha256": cur_sha[:12],
                                "active_tab": cur_hl.get("active_tab"),
                                "active_row": cur_hl.get("active_row"),
                                "capture_gpio_state": _safe_qom_get(sess, "capture-gpio-state"),
                                "raw_pipeline_state": {
                                    k: raw_st.get(k) for k in ("frames", "video_frames")
                                }
                                if isinstance(raw_st, dict)
                                else raw_st,
                                **ui_st,
                            }
                        )
                    if cur_hl.get("active_tab") is None and cur_hl.get("active_row") is None and cur_sha != photo_menu_sha:
                        if menu_closed_at is None:
                            menu_closed_at = now_t
                        photo_liveview_frames = raw_frames_now
                        rel_vsec = (sess.virtual_ns() - p_release_vns) / 1e9
                        if rel_vsec >= 1.0 and (raw_frames_now >= 4 or (now_t - menu_closed_at) >= 10.0):
                            break
            if cur_hl.get("active_tab") is not None or cur_hl.get("active_row") is not None:
                _capture_tag("photo_menu_exit_timeout")
                raise RuntimeError(
                    f"Photo Menu did not exit cleanly: hl={cur_hl}, photo_exit_trace={photo_exit_trace[-4:]}"
                )
            _capture_tag("photo_p_liveview")
            _phase("photo_ready")
            if stop_after == "photo":
                return _result("photo")

        def _snap_switch(stage: str) -> None:
            raw_st = _safe_qom_get(sess, "raw-pipeline-state")
            scan_st = _safe_qom_get(sess, "engine1548-scanout-state")
            s2_st = _safe_qom_get(sess, "serial-write-clock-state")
            e150c_st = _safe_qom_get(sess, "engine150c-state")
            ui_st = _read_firmware_ui_state()
            ap_sum = audio_peer.summary() if audio_peer is not None else {}
            video_switch_trace.append(
                {
                    "stage": stage,
                    "virtual_ns": sess.virtual_ns(),
                    "rx_count": len(peer.rx_records),
                    "tx_count": len(peer.tx_records),
                    "raw_frames": raw_st.get("frames") if isinstance(raw_st, dict) else None,
                    "raw_video_frames": raw_st.get("video_frames") if isinstance(raw_st, dict) else None,
                    "scanout_video_frames": scan_st.get("video_frames") if isinstance(scan_st, dict) else None,
                    "last_frame_has_video": scan_st.get("last_frame_has_video") if isinstance(scan_st, dict) else None,
                    "serial2_fault": s2_st.get("fault") if isinstance(s2_st, dict) else s2_st,
                    "serial2_words": s2_st.get("words") if isinstance(s2_st, dict) else None,
                    "audio_peer_words": ap_sum.get("words"),
                    "audio_peer_reg_writes": ap_sum.get("register_writes"),
                    "audio_peer_prog_writes": ap_sum.get("program_writes"),
                    "audio_peer_prog_bursts": ap_sum.get("program_bursts"),
                    "audio_peer_fault": ap_sum.get("fault"),
                    "engine150c_active": e150c_st.get("active") if isinstance(e150c_st, dict) else None,
                    **ui_st,
                }
            )
            _phase(stage)

        _snap_switch("before_selector57")

        # 3. Switch to Video Mode: selector57-on (full set/held/half vs B5 single-step)
        selectors_state = {0x57: 1}
        if selector_half:
            _wait_rx_idle(5.0)
            _enqueue_key("selector57-on-set", ())
            _service_virtual(2.0, max_host_sec=15.0)
            _snap_switch("after_selector57_set")

            _wait_rx_idle(5.0)
            _enqueue_key("selector57-on-held", ())
            _service_virtual(2.0, max_host_sec=15.0)
            _snap_switch("after_selector57_held")

            _wait_rx_idle(5.0)
            _enqueue_key("selector57-half-press", ("half",))
            _service_virtual(0.5, max_host_sec=10.0)
            _wait_rx_idle(5.0)
            _enqueue_key("selector57-half-release", ())
            _service_virtual(1.0, max_host_sec=10.0)
            _snap_switch("after_selector57_half")
        else:
            _wait_rx_idle(5.0)
            _enqueue_key("selector57-on", ())
            _service_step(2.0)
            _snap_switch("after_selector57_set")
        _wait_audio_and_switch_settle(
            min_vsec=4.0,
            idle_vsec=3.5,
            max_host_sec=90.0,
        )
        _snap_switch("after_selector57_settle")
        _capture_tag("video_switch")
        cur_sha, _px, cur_hl = _probe_screen()
        if stop_after == "switch":
            return _result("switch")

        # 4. Open Video Menu -> Left Tab Rail -> Tab 1 -> M, R3D NE / N-RAW, 6.0K 29.97p
        res = {
            "step": step_idx - 1,
            "key": "video_switch",
            "sha256": cur_sha,
            "active_tab": cur_hl.get("active_tab"),
            "active_row": cur_hl.get("active_row"),
            "virtual_ns": sess.virtual_ns(),
        }
        for _ in range(10):
            if res["active_tab"] is not None or res["active_row"] is not None:
                break
            res = _do_key("menu")
            if res["active_tab"] is None and res["active_row"] is None:
                _service_virtual(0.8, max_host_sec=10.0)
        if res["active_tab"] is None and res["active_row"] is None:
            _snap_switch("menu_open_failed")
            raise RuntimeError(f"MENU did not open after selector57-on: last={res}")

        for _ in range(3):
            if res["active_tab"] is not None:
                break
            res = _do_key("left")
        if res["active_tab"] is None:
            raise RuntimeError(f"Could not focus left menu tab rail: last={res}")

        tab_steps = 0
        while res["active_tab"] != 1:
            if res["active_tab"] is None or tab_steps >= 7:
                raise RuntimeError(f"Failed reaching Tab 1: trace={nav_trace[-4:]}")
            previous_tab = int(res["active_tab"])
            direction = "down" if previous_tab < 1 else "up"
            res = _do_key(direction)
            if res["active_tab"] == previous_tab:
                # A stale rail highlight can accept no tab key after the mode
                # switch. Reassert focus through the item list, then retry.
                _capture_tag("menu_tab_refocus")
                res = _do_key("right")
                res = _do_key("left")
                if res["active_tab"] is None:
                    raise RuntimeError(f"Could not restore menu tab focus: trace={nav_trace[-4:]}")
                res = _do_key(direction)
            tab_steps += 1
        _capture_tag("menu_tab1")
        res = _do_key("right")

        # Shooting mode = M (Row 5 -> right -> dynamic downs to row 4 -> center)
        downs_to_mode_row = max(0, 5 - int(res["active_row"] or 0))
        for idx in range(downs_to_mode_row):
            res = _do_key("down", dump_tag="tab1_mode_row" if idx == downs_to_mode_row - 1 else None)
        res = _do_key("right", dump_tag="mode_list")
        downs_to_m = max(0, 4 - int(res["active_row"])) if res["active_row"] is not None else 4
        for _ in range(downs_to_m):
            res = _do_key("down")
        res = _do_key("center", dump_tag="mode_m_after")
        _service_step(0.8)

        # Video file type -> R3D NE (up x4) or N-RAW (up x5) -> center -> dismiss modal if needed
        res = _do_key("down", dump_tag="tab1_ft_row")
        res = _do_key("right", dump_tag="ft_list")
        ft_ups = 4 if video_format == "r3d-ne" else 5
        for idx in range(ft_ups):
            res = _do_key("up", dump_tag=f"ft_{video_format}_selected" if idx == ft_ups - 1 else None)
        res = _do_key("center", dump_tag="ft_after_center")
        if res["active_row"] is None:
            res = _do_key("down", dump_tag="ft_modal_dismiss")

        # Frame size / frame rate -> [FX] 6048x3402 29.97p (down -> right -> down x2 -> center)
        res = _do_key("down", dump_tag="tab1_framesize_row")
        res = _do_key("right", dump_tag="framesize_list")
        for idx in range(2):
            res = _do_key("down", dump_tag="framesize_30p" if idx == 1 else None)
        res = _do_key("center", dump_tag="framesize_after_center")
        _service_step(0.8)
        _phase("menu_configured")
        if stop_after == "menu":
            return _result("menu")
        pre_exit_raw = _safe_qom_get(sess, "raw-pipeline-state")
        pre_exit_vframes = int(pre_exit_raw.get("video_frames", 0)) if isinstance(pre_exit_raw, dict) else 0

        # 5. Clean Video Menu Exit -> Live Video HUD + fresh raw_pipeline_state.video_frames > pre_exit_vframes
        res = _do_key("menu", dump_tag="menu_exit_0")
        _service_step(0.8)
        _capture_tag("after_menu_press")
        menu_sha, _px, cur_hl = _probe_screen()

        _wait_rx_idle(5.0)
        _enqueue_key("half-press", ("half",))
        _service_virtual(0.5, max_host_sec=10.0)
        _wait_rx_idle(5.0)
        _enqueue_key("half-release", ())

        exit_start = time.monotonic()
        exit_deadline = min(deadline, exit_start + 150.0)
        next_probe = exit_start
        next_trace = exit_start
        rail_fallback_sent = False
        fallback_half_sent = False
        exited = False
        last_audio_tuple = (
            (audio_peer.register_writes, audio_peer.program_writes, audio_peer.register_reads)
            if audio_peer is not None
            else None
        )
        last_audio_change_vns = sess.virtual_ns()
        while time.monotonic() < exit_deadline:
            _service_step(0.5)
            now_t = time.monotonic()
            now_vns = sess.virtual_ns()
            if audio_peer is not None:
                cur_audio_tuple = (
                    audio_peer.register_writes,
                    audio_peer.program_writes,
                    audio_peer.register_reads,
                )
                if cur_audio_tuple != last_audio_tuple:
                    last_audio_tuple = cur_audio_tuple
                    last_audio_change_vns = now_vns
            audio_idle_vsec = (now_vns - last_audio_change_vns) / 1e9
            if not rail_fallback_sent and audio_idle_vsec >= 3.0 and (now_t - exit_start) >= 15.0:
                cur_sha, _px, cur_hl = _probe_screen()
                if cur_hl.get("active_tab") is not None:
                    res = _do_key("menu", dump_tag="menu_exit_rail_second")
                    _service_step(1.0)
                    _wait_rx_idle(5.0)
                    _enqueue_key("half-after-rail-press", ("half",))
                    _service_step(0.6)
                    _wait_rx_idle(5.0)
                    _enqueue_key("half-after-rail-release", ())
                rail_fallback_sent = True
            if not fallback_half_sent and audio_idle_vsec >= 5.0 and (now_t - exit_start) >= 30.0:
                _wait_rx_idle(5.0)
                _enqueue_key("half-fallback-press", ("half",))
                _service_step(0.8)
                _wait_rx_idle(5.0)
                _enqueue_key("half-fallback-release", ())
                fallback_half_sent = True
            if now_t >= next_probe:
                next_probe = now_t + (4.0 if audio_idle_vsec < 1.0 else 1.0)
                cur_sha, _px, cur_hl = _probe_screen()
                if now_t >= next_trace:
                    next_trace = now_t + 3.0
                    raw_st = _safe_qom_get(sess, "raw-pipeline-state")
                    scan_st = _safe_qom_get(sess, "engine1548-scanout-state")
                    gpio_st = _safe_qom_get(sess, "capture-gpio-state")
                    ui_st = _read_firmware_ui_state()
                    exit_poll_trace.append(
                        {
                            "elapsed_s": round(now_t - exit_start, 2),
                            "virtual_ns": sess.virtual_ns(),
                            "sha256": cur_sha[:12],
                            "active_tab": cur_hl.get("active_tab"),
                            "active_row": cur_hl.get("active_row"),
                            "capture_gpio_state": gpio_st,
                            "raw_pipeline_state": {
                                k: raw_st.get(k) for k in ("frames", "video_frames")
                            }
                            if isinstance(raw_st, dict)
                            else raw_st,
                            "engine1548_scanout": {
                                k: scan_st.get(k)
                                for k in ("frames", "video_frames", "last_frame_has_video")
                            }
                            if isinstance(scan_st, dict)
                            else scan_st,
                            "rx_count": len(peer.rx_records),
                            **ui_st,
                        }
                    )
                if cur_hl.get("active_tab") is None and cur_hl.get("active_row") is None and cur_sha != menu_sha:
                    _capture_tag("video_liveview_hud")
                    exited = True
                    break
        if not exited:
            _capture_tag("video_liveview_hud_timeout")
            raise RuntimeError(
                f"Menu did not exit cleanly to live Video HUD within 150s: hl={cur_hl}, exit_poll_trace={exit_poll_trace[-4:]}"
            )

        # Wait up to 150s for fresh post-menu live Video streaming (video_frames > pre_exit_vframes & last_frame_has_video == True)
        lv_start = time.monotonic()
        lv_deadline = min(deadline, lv_start + 150.0)
        lv_next_trace = lv_start
        lv_streaming = False
        while time.monotonic() < lv_deadline:
            _service_step(0.25)
            now_t = time.monotonic()
            raw_st = _safe_qom_get(sess, "raw-pipeline-state")
            scan_st = _safe_qom_get(sess, "engine1548-scanout-state")
            vframes = int(raw_st.get("video_frames", 0)) if isinstance(raw_st, dict) else 0
            has_vid = bool(scan_st.get("last_frame_has_video")) if isinstance(scan_st, dict) else False
            if now_t >= lv_next_trace or (vframes > pre_exit_vframes and has_vid):
                lv_next_trace = now_t + 2.0
                liveview_wait_trace.append(
                    {
                        "elapsed_s": round(now_t - lv_start, 2),
                        "virtual_ns": sess.virtual_ns(),
                        "raw_frames": raw_st.get("frames") if isinstance(raw_st, dict) else raw_st,
                        "video_frames": vframes,
                        "last_frame_has_video": has_vid,
                    }
                )
            if vframes > pre_exit_vframes and has_vid:
                _capture_tag("video_liveview_streaming")
                # rec_start already includes a 0.5s virtual half-press settle; starting immediately
                # avoids QEMU's 30 Hz alloc vs 15 Hz free pool-0x11 drain past ~0.85s virtual.
                lv_streaming = True
                _phase("liveview_streaming")
                break
        if not lv_streaming:
            _capture_tag("video_liveview_streaming_timeout")
            _phase("liveview_streaming_timeout")
            raise RuntimeError(
                f"Video liveview did not start streaming within 150s: liveview_wait_trace={liveview_wait_trace[-4:]}"
            )
        if stop_after == "liveview":
            if hold_after_liveview > 0:
                # A diagnosis window in the running video live view, for example after
                # --late-enable-hooks. The frames and the hook counters at its end show
                # what the hooks do there.
                # Read-only points of `--diag-points` (callers of a function, with x0..x3,
                # x19, x20 and lr per hit) live in this window only. The arm goes direct and
                # with the VM stopped: `_arm_observer` would skip a whole touched 2 MiB block,
                # and an insert into a running VM got no answer (TH15 to TH17).
                armed_diag: list[int] = []

                def _arm_diag(peer_obj: Any, points: list[tuple[int, str]]) -> None:
                    for va, name in points:
                        peer_obj.arm_persistent(va, f"diag_{name}")
                        armed_diag.append(va)

                if diag_points and isinstance(peer, ObservedMcuPeer):
                    with_vm_paused(sess, lambda: _arm_diag(peer, diag_points))
                    liveview_hold_trace.append(
                        {"elapsed_s": round(time.monotonic() - lv_start, 2), "diag_points_armed": len(armed_diag)}
                    )
                hold_end = time.monotonic() + hold_after_liveview
                hold_next_trace = time.monotonic()
                while time.monotonic() < hold_end:
                    _service_step(0.25)
                    now_t = time.monotonic()
                    if now_t >= hold_next_trace:
                        hold_next_trace = now_t + 2.0
                        raw_st = _safe_qom_get(sess, "raw-pipeline-state")
                        liveview_hold_trace.append(
                            {
                                "elapsed_s": round(now_t - lv_start, 2),
                                "virtual_ns": sess.virtual_ns(),
                                "raw_frames": raw_st.get("frames") if isinstance(raw_st, dict) else raw_st,
                                "video_frames": (
                                    int(raw_st.get("video_frames", 0)) if isinstance(raw_st, dict) else 0
                                ),
                            }
                        )
                if armed_diag:
                    with_vm_paused(sess, lambda: [peer.disarm(va) for va in armed_diag])
                _phase("liveview_held")
            return _result("liveview")

        # 8. REC START via continuous physical shutter waveform
        _send_shutter_cycle("rec_start")
        start_wait_deadline = min(deadline, time.monotonic() + 180.0)
        next_poll = time.monotonic()
        while time.monotonic() < start_wait_deadline:
            _service_step(0.25)
            if poll_ram_video_callbacks and not any(
                c["label"] == "video_started_cb" for c in peer.video_callbacks
            ):
                _poll_ram_video_callback(sess, peer, "video_started_cb")
            started_hits = [c for c in peer.video_callbacks if c["label"] == "video_started_cb"]
            if started_hits:
                started_cb = started_hits[-1]
                if started_cb["result"] != 0:
                    raise RuntimeError(f"app_video_started_callback returned error: {started_cb}")
                rec_start_vns = int(started_cb["virtual_ns"])
                _phase("rec_started")
                if stop_after == "record":
                    return _result("record")
                break
            if time.monotonic() >= next_poll:
                next_poll = time.monotonic() + 1.0
                mid_qom_snapshots.append(
                    {
                        "phase": "wait_start",
                        "virtual_ns": sess.virtual_ns(),
                        "wave5": _safe_qom_get(sess, "wave5-vpu-state"),
                        "raw_transport": _safe_qom_get(sess, "video-raw-transport-state"),
                    }
                )
        if started_cb is None or rec_start_vns is None:
            mid_qom_snapshots.append(
                {
                    "phase": "start_timeout",
                    "virtual_ns": sess.virtual_ns(),
                    "wave5": _safe_qom_get(sess, "wave5-vpu-state"),
                    "raw_transport": _safe_qom_get(sess, "video-raw-transport-state"),
                    "raw_pipeline": _safe_qom_get(sess, "raw-pipeline-state"),
                    "stream_rx": _safe_qom_get(sess, "engine152c-stream-receiver-state"),
                }
            )
            raise TimeoutError("Timed out (180s) waiting for app_video_started_callback (0x40F74660)")

        # 9. Hold REC until clip_seconds of virtual time elapses
        rec_hold_deadline = min(deadline, time.monotonic() + 420.0)
        captured_mid = False
        next_poll = time.monotonic() + 1.0
        while time.monotonic() < rec_hold_deadline:
            _service_step(0.25)
            elapsed_rec = (sess.virtual_ns() - rec_start_vns) / 1e9
            if not captured_mid and elapsed_rec >= max(0.3, clip_seconds * 0.5):
                _capture_tag("recording_active")
                captured_mid = True
            if elapsed_rec >= clip_seconds:
                break
            if time.monotonic() >= next_poll:
                next_poll = time.monotonic() + 1.0
                mid_qom_snapshots.append(
                    {
                        "phase": "recording",
                        "elapsed_rec_s": round(elapsed_rec, 3),
                        "wave5": _safe_qom_get(sess, "wave5-vpu-state"),
                        "main_out": _safe_qom_get(sess, "video-main-output-state"),
                    }
                )

        # 10. REC STOP via physical shutter waveform & flush wait
        prev_stopped_count = sum(1 for c in peer.video_callbacks if c["label"] == "video_stopped_cb")
        _send_shutter_cycle("rec_stop")
        stop_wait_deadline = min(deadline, time.monotonic() + 180.0)
        while time.monotonic() < stop_wait_deadline:
            _service_step(0.25)
            if poll_ram_video_callbacks and len(
                [c for c in peer.video_callbacks if c["label"] == "video_stopped_cb"]
            ) <= prev_stopped_count:
                _poll_ram_video_callback(sess, peer, "video_stopped_cb")
            stopped_hits = [c for c in peer.video_callbacks if c["label"] == "video_stopped_cb"]
            if len(stopped_hits) > prev_stopped_count:
                stopped_cb = stopped_hits[-1]
                rec_stop_vns = int(stopped_cb["virtual_ns"])
                if stopped_cb["result"] != 0:
                    raise RuntimeError(f"app_video_stopped_callback returned error: {stopped_cb}")
                break
        if stopped_cb is None:
            mid_qom_snapshots.append(
                {
                    "phase": "stop_timeout",
                    "virtual_ns": sess.virtual_ns(),
                    "wave5": _safe_qom_get(sess, "wave5-vpu-state"),
                    "raw_transport": _safe_qom_get(sess, "video-raw-transport-state"),
                    "main_out": _safe_qom_get(sess, "video-main-output-state"),
                }
            )
            raise TimeoutError("Timed out (180s) waiting for app_video_stopped_callback (0x40F746B4)")

        # Extra 3.0s host flush so exFAT metadata lands on NVMe card image
        _service_step(3.0)
        _capture_tag("after_rec_stop")
    finally:
        st_final = sess.qmp.query_status()
        if st_final["running"]:
            sess.qmp.stop()
        peer.handle_stop()

    return _result(None)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Clean-room C 2.00 video recording runner in zr-qemu")
    ap.add_argument("--qemu", type=Path, required=True)
    ap.add_argument("--firmware", type=Path, required=True)
    ap.add_argument("--roms-dir", type=Path, required=True)
    ap.add_argument("--manifest", type=Path, required=True)
    ap.add_argument("--work-dir", type=Path, required=True)
    ap.add_argument("--receipt", type=Path, required=True)
    ap.add_argument("--screens-dir", type=Path, required=True)
    ap.add_argument("--bundle", type=Path, default=None, help="Optional OG patch_bundle.json")
    ap.add_argument(
        "--ram-injector-plan",
        type=Path,
        default=None,
        help="apply this Step 2 RAM-only plan (build/ram-injector) instead of injecting "
        "the bundle into copy1 RAM; --bundle is still accepted for observer symbols",
    )
    ap.add_argument("--skip-chain", action="store_true", help="debug: apply P1..P6 only")
    ap.add_argument("--skip-baseline", action="store_true", help="debug: no baseline reads")
    ap.add_argument("--defer-chain", action="store_true",
                    help="apply P1..P6 now, write the trigger and chain after the UI is ready")
    ap.add_argument("--chain-delay", type=float, default=0.0,
                    help="wait N host seconds after the apply before the chain")
    ap.add_argument("--filter-remapped-arms", action="store_true",
                    help="skip debugger arms on remapped pages (needed after a chain)")
    ap.add_argument(
        "--apply-via-qtest",
        action="store_true",
        help="apply with QTest physical writes (VM keeps running)",
    )
    ap.add_argument("--apply-padding", action="store_true",
                    help="also apply the first cache padding pass of plan schema 2 "
                         "(QEMU has no cache model; the pass proves the padding is harmless)")
    ap.add_argument("--drop-ctrl-after-chain", action="store_true",
                    help="fail-safe test: zero the control block after the deferred chain; "
                         "the hooks must give stock geometry")
    ap.add_argument("--late-enable-hooks", action="store_true",
                    help="emulator test only: keep the hooks inert (safe_mode=1) from the chain "
                         "to the phase of --late-enable-at, then set safe_mode=0")
    ap.add_argument("--late-enable-at", choices=HookSafeModeSwitch.ENABLE_PHASES, default="liveview_streaming",
                    help="phase boundary at which --late-enable-hooks enables the hooks "
                         "(default: liveview_streaming, the last boundary before the REC key)")
    ap.add_argument("--safe-mode", action="store_true",
                    help="With --bundle: set safe_mode=1 so hooks pass through stock geometry")
    ap.add_argument("--video-format", choices=("r3d-ne", "n-raw"), default="r3d-ne")
    ap.add_argument("--clip-seconds", type=float, default=1.5)
    ap.add_argument("--settle-seconds", type=float, default=20.0)
    ap.add_argument("--max-peer-seconds", type=float, default=900.0)
    ap.add_argument("--card-mib", type=int, default=8192)
    ap.add_argument("--flow", choices=("upstream", "b5"), default="b5",
                    help="upstream: photo live view before the selector switch; b5: no photo live view")
    ap.add_argument("--stop-after", choices=("ui", "photo", "switch", "menu", "liveview", "record"), default=None,
                    help="End the workflow at this phase (diagnosis)")
    ap.add_argument("--hold-after-liveview", type=float, default=0.0,
                    help="With --stop-after liveview: keep the running video live view for this many "
                         "host seconds after the phase liveview_streaming. Then record the phase liveview_held")
    ap.add_argument("--diag-points", default="",
                    help="Read-only debugger points of the live view hold window: 0xVA=name[,0xVA=name ...]. "
                         "Each hit records x0..x3, x19, x20, lr and the virtual time (observer_hits). "
                         "Needs --stop-after liveview and --hold-after-liveview")
    ap.add_argument("--recipe", choices=("b61", "upstream"), default="b61",
                    help="b61: all video models; upstream: without the optional models")
    ap.add_argument("--lens-status-reply", action=argparse.BooleanOptionalAction, default=False)
    ap.add_argument("--lifecycle", type=Path, default=None,
                    help="Optional JSON {name: {va200}} of C 2.00 lifecycle points (persistent observers)")
    ap.add_argument("--lifecycle-hot", action="store_true",
                    help="Also arm lifecycle points that can be hot during streaming")
    ap.add_argument("--rom-set", choices=("video", "all"), default="video")
    ap.add_argument("--task-dump", action=argparse.BooleanOptionalAction, default=False,
                    help="Dump the RTOS task table at each phase boundary")
    ap.add_argument("--thread-dump", action=argparse.BooleanOptionalAction, default=False,
                    help="Dump the kernel thread table (state, wait object, stacks) at each phase boundary")
    ap.add_argument("--thread-dump-on-error", action="store_true", default=False,
                    help="Dump the kernel thread table only when the flow stops with an error. "
                         "No pause at the phase boundaries.")
    ap.add_argument("--thread-dump-phases", default="",
                    help="With --thread-dump: pause and dump only at these phases (comma-separated). "
                         "Empty means each phase.")
    ap.add_argument("--audio-peer", action=argparse.BooleanOptionalAction, default=True,
                    help="Enable Channel 2 AudioSerialPeer clocking (disable for B5 parity isolation)")
    ap.add_argument("--selector-half", action=argparse.BooleanOptionalAction, default=False,
                    help="Send selector57-on-held + half press/release after selector57-on-set")
    ap.add_argument(
        "--trace-pool11",
        action="store_true",
        help="Arm read-only persistent observers on pool 0x11 ImgInfo alloc/free entry points",
    )
    args = ap.parse_args(argv)
    args.thread_dump_phases = frozenset(p.strip() for p in args.thread_dump_phases.split(",") if p.strip())
    if args.thread_dump_phases and not args.thread_dump:
        ap.error("--thread-dump-phases needs --thread-dump")
    if args.diag_points:
        try:
            parse_diag_points(args.diag_points)
        except ValueError as exc:
            ap.error(f"--diag-points: {exc}")
        if args.stop_after != "liveview" or args.hold_after_liveview <= 0:
            ap.error("--diag-points needs --stop-after liveview and --hold-after-liveview")

    bundle = json.loads(args.bundle.read_text(encoding="utf-8")) if args.bundle else None
    if args.late_enable_hooks and (bundle is None or args.drop_ctrl_after_chain):
        ap.error("--late-enable-hooks needs --bundle and excludes --drop-ctrl-after-chain")
    if args.ram_injector_plan is not None and bundle is not None:
        # The plan must remap each page that the bundle patches. Else the flow runs for
        # minutes and the final virtual fetch proof fails (TH23 r02, 2026-12-06).
        from tools.zr_ram_injector_apply import plan_pages_missing

        uncovered = plan_pages_missing(args.ram_injector_plan, bundle)
        if uncovered:
            ap.error(
                "--ram-injector-plan does not remap the pages that --bundle patches: "
                + ", ".join(hex(page) for page in uncovered)
                + ". Use the bundle that the plan was built from."
            )
    include_ids = set(VIDEO_ROM_IDS) if args.rom_set == "video" else None
    raw_path = args.work_dir / "synth_6064x4040.raw"
    card_path = args.work_dir / "capture-card.raw"

    receipt: dict[str, Any] = {
        "schema": "b6-video-record/1",
        "mode": "patched" if bundle else "stock",
        "safe_mode": bool(args.safe_mode),
        "video_format": args.video_format,
        "clip_seconds": args.clip_seconds,
        "flow": args.flow,
        "stop_after": args.stop_after,
        "recipe": args.recipe,
        "audio_peer": bool(args.audio_peer),
        "selector_half": bool(args.selector_half),
        "lens_status_reply": args.lens_status_reply,
        "rom_ids": sorted(hex(x) for x in include_ids) if include_ids is not None else "all",
        "limits": ZR_LIMITS_NOTE,
        "passed": False,
    }
    nav_trace_live: list[dict[str, Any]] = []
    phases_live: list[dict[str, Any]] = []
    task_dumps: list[dict[str, Any]] = []
    thread_dumps: list[dict[str, Any]] = []
    wall_t0 = time.monotonic()

    cmos_meta = create_synthetic_cmos(raw_path, width=6064, height=4040, bits=14)
    card_meta = create_empty_exfat_nvme_card(card_path, size_mib=args.card_mib)
    base_fixtures = build_video_base_fixtures()
    extra_props = build_video_extra_props(raw_path, recipe=args.recipe)
    extra_qemu_args = [
        "-drive",
        f"file={card_path},if=none,id=card,format=raw",
        "-device",
        "nvme,drive=card,serial=WL-ZR-CAPTURE,bus=dw-pcie,addr=0",
    ]
    receipt["video_fixtures"] = {"cmos": cmos_meta, "card": card_meta}

    peer: McuPeer | None = None
    audio_peer: AudioSerialPeer | None = None
    pulse_driver: StatusPulseDriver | None = None
    gpio_mirror = ShutterGpioMirror()
    pcm_feeder: AudioPcmFeeder | None = None
    diag_live: dict[str, Any] = {}

    def _collect_qom_diag(s: QemuSession) -> dict[str, Any]:
        cpu_pcs: dict[str, Any] = {}
        fw_ui: dict[str, Any] = {}
        try:
            assert s.qmp is not None
            st = s.qmp.query_status()
            if st.get("running"):
                s.qmp.stop()
            for cpu_idx in range(s.smp):
                regs = parse_registers(s.qmp.hmp("info registers", cpu_idx))
                cpu_pcs[f"cpu{cpu_idx}"] = {
                    "pc": hex(regs.get("PC", 0)),
                    "lr": hex(regs.get("X30", 0)),
                }
            try:
                if s.qt is not None:
                    fw_ui = _read_ui_ram_snapshot(s)
            except Exception as exc:
                fw_ui = {"error": repr(exc)}
        except Exception as exc:
            cpu_pcs["error"] = repr(exc)
        scanout = _safe_qom_get(s, "engine1548-scanout-state")
        gfx = _safe_qom_get(s, "graphics-state")
        return {
            "capture_gpio_state": _safe_qom_get(s, "capture-gpio-state"),
            "raw_pipeline_state": _safe_qom_get(s, "raw-pipeline-state"),
            "engine1548_scanout": scanout,
            "graphics_state": _summarize_graphics_state(gfx) if isinstance(gfx, dict) else gfx,
            "wave5_vpu_state": _safe_qom_get(s, "wave5-vpu-state"),
            "video_raw_transport_state": _safe_qom_get(s, "video-raw-transport-state"),
            "video_main_output_state": _safe_qom_get(s, "video-main-output-state"),
            "serial_write_clock_state": _safe_qom_get(s, "serial-write-clock-state"),
            "serial8_write_clock_state": _safe_qom_get(s, "serial8-write-clock-state"),
            "serial_audio_register_state": _safe_qom_get(s, "serial-audio-register-state"),
            "serial5_audio_config_state": _safe_qom_get(s, "serial5-audio-config-state"),
            "serial5_pcm_state": _safe_qom_get(s, "serial5-pcm-state"),
            "engine150c_state": _safe_qom_get(s, "engine150c-state"),
            "engine1542_state": _safe_qom_get(s, "engine1542-state"),
            "engine1543_control_state": _safe_qom_get(s, "engine1543-control-state"),
            "engine152c_stream_receiver_state": _safe_qom_get(s, "engine152c-stream-receiver-state"),
            "video_secondary_sensor_state": _safe_qom_get(s, "video-secondary-sensor-state"),
            "video_primary_boundaries_state": _safe_qom_get(s, "video-primary-boundaries-state"),
            "firmware_ui_state": fw_ui,
            "final_cpu_pcs": cpu_pcs,
        }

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
            pre_boot_qom=VIDEO_PRE_BOOT_QOM,
            include_ids=include_ids,
        ) as sess:
            boot_meta = None
            injection_meta = None
            try:
                peer, write_peers, boot_meta = boot_to_mcu_peer(
                    sess,
                    pins=C200_PEER_PINS,
                    settle_seconds=args.settle_seconds,
                    screen_dir=args.screens_dir,
                    lens_status_reply=args.lens_status_reply,
                    battery_query_reply=True,
                    initial_selectors={0x57: 2} if args.flow == "upstream" else None,
                    peer_class=ObservedMcuPeer,
                )
                write_peers = [wp for wp in write_peers if wp.channel != 8]
                if args.ram_injector_plan is not None and args.filter_remapped_arms:
                    # Debugger breakpoints on remapped pages hang this QEMU
                    # build; filter them out at the source (opt-in). The
                    # OG_CTRL hit counters and the card audit carry the proof.
                    _orig_arm = peer.arm
                    _orig_arm_persistent = peer.arm_persistent

                    def _arm(va: int, label: str, *a: Any, **k: Any) -> Any:
                        if _va_in_touched_block(va):
                            peer.skipped_remapped.append({"va": hex(va), "label": label})
                            return None
                        return _orig_arm(va, label, *a, **k)

                    def _arm_persistent(va: int, label: str, *a: Any, **k: Any) -> Any:
                        if _va_in_touched_block(va):
                            peer.skipped_remapped.append({"va": hex(va), "label": label})
                            return None
                        return _orig_arm_persistent(va, label, *a, **k)

                    peer.arm = _arm  # type: ignore[method-assign]
                    peer.arm_persistent = _arm_persistent  # type: ignore[method-assign]
                    peer.skipped_remapped = []
                if args.audio_peer:
                    audio_peer = AudioSerialPeer(sess, object_base=C200_PEER_PINS["serial_objects"])
                    write_peers.append(audio_peer)
                assert sess.qt is not None and sess.qmp is not None

                peer.arm(C200_PEER_PINS["tripwire_update_from_card"], "tripwire")
                peer.arm(C200_PEER_PINS["tripwire_update_confirm"], "tripwire")
                _arm_observer(peer, ram_route=args.ram_injector_plan is not None,
                              va=C200_VIDEO_STARTED_CB, label="video_started_cb")
                _arm_observer(peer, ram_route=args.ram_injector_plan is not None,
                              va=C200_VIDEO_STOPPED_CB, label="video_stopped_cb")

                lifecycle_points: dict[str, int] = {}
                if args.lifecycle is not None:
                    lifecycle_points = load_lifecycle_points(args.lifecycle, include_hot=args.lifecycle_hot)
                    for lc_name, lc_va in lifecycle_points.items():
                        _arm_observer(peer, ram_route=args.ram_injector_plan is not None,
                                      va=lc_va, label=f"diag_lc_{lc_name}", persistent=True)
                if args.task_dump or lifecycle_points:
                    for va, label in (
                        (KEY_CONSUMER_VA, "diag_key_consumer"),
                        (KEY_EVENT_TASK_VA, "diag_key_event_task"),
                        (UI_MODE_VIEW_DISPATCH_VA, "diag_ui_mode_view_dispatch"),
                        (UI_MENU_KEY_HANDLER_VA, "diag_ui_menu_key_handler"),
                        (UI_KEY_LOCK_VA, "diag_ui_key_lock"),
                        (UI_KEY_UNLOCK_VA, "diag_ui_key_unlock"),
                        (STOP_STREAM_VA, "diag_stop_stream"),
                        (STOP_STREAM_CALLER_1_VA, "diag_stop_stream_c1"),
                        (STOP_STREAM_CALLER_2_VA, "diag_stop_stream_c2"),
                        (STOP_STREAM_CALLER_3_VA, "diag_stop_stream_c3"),
                    ):
                        _arm_observer(peer, ram_route=args.ram_injector_plan is not None,
                                      va=va, label=label, persistent=True)
                if args.trace_pool11:
                    for va, lbl in (
                        (0x41241F50, "diag_pool11_alloc"),
                        (0x41242094, "diag_pool11_free"),
                        (0x4116CB18, "diag_pool11_img_alloc"),
                        (0x4116CF68, "diag_pool11_img_free"),
                        (0x4116C57C, "diag_pool11_alloc14"),
                        (0x4116CF10, "diag_pool11_free14"),
                    ):
                        _arm_observer(peer, ram_route=args.ram_injector_plan is not None,
                                      va=va, label=lbl, persistent=True)

                safe_switch: HookSafeModeSwitch | None = None
                if args.late_enable_hooks and bundle is not None:
                    safe_switch = HookSafeModeSwitch(
                        sess, int(bundle["og_ctrl_addr"], 16), enable_phase=args.late_enable_at
                    )
                    receipt["late_enable_hooks"] = safe_switch.events
                    receipt["late_enable_at"] = args.late_enable_at

                def _phase_hook(phase_name: str) -> None:
                    if safe_switch is not None:
                        safe_switch.at_phase(phase_name)
                    want_thread = args.thread_dump and (
                        not args.thread_dump_phases or phase_name in args.thread_dump_phases
                    )
                    if not (args.task_dump or want_thread):
                        return
                    # Read the tables only while the guest is stopped.
                    running = bool(sess.qmp.query_status().get("running")) if sess.qmp is not None else False
                    if running:
                        sess.qmp.stop()
                        peer.handle_stop()
                    try:
                        if args.task_dump:
                            task_dumps.append({"phase": phase_name, **dump_task_table(sess)})
                        if want_thread:
                            thread_dumps.append({"phase": phase_name, **dump_threads(sess)})
                    finally:
                        if running:
                            sess.qmp.cont()

                geom_before = _read_u16_pairs(sess)
                if args.ram_injector_plan is not None:
                    from tools.zr_ram_injector_apply import apply_and_chain

                    mmu_before = _decode_mmu_ctx(sess.qt.read_bytes(MMU_CTX_ADDR, MMU_CTX_SIZE))
                    ri_meta: dict[str, Any] = {"plan_dir": str(args.ram_injector_plan)}
                    receipt["ram_injector"] = ri_meta
                    apply_and_chain(
                        sess, args.ram_injector_plan, ri_meta,
                        firmware_path=args.firmware, bundle_path=args.bundle,
                        rearm_parked=True, skip_chain=args.skip_chain,
                        apply_via_qtest=args.apply_via_qtest,
                        skip_baseline=args.skip_baseline,
                        chain_delay_seconds=args.chain_delay,
                        defer_trigger=args.defer_chain,
                        apply_padding=args.apply_padding,
                    )
                    # The chain disarms every breakpoint. Re-arm only observers
                    # outside remapped blocks, through the call-site filter.
                    # Patching peer.arm wholesale is not safe.
                    for pc, label in list(peer.points.items()):
                        _arm_observer(peer, ram_route=True, va=pc, label=label)
                    # Plan schema 2 reserves pool pages 128..191 in P0
                    # (total_pool_pages = 128 + the bitmap bytes of that range),
                    # with the OG_CTRL page 191 at the top, so no extra QTest
                    # reserve is needed on this route. Recorded, not enforced.
                    mmu_reserved = _decode_mmu_ctx(sess.qt.read_bytes(MMU_CTX_ADDR, MMU_CTX_SIZE))
                    ri_meta["mmu_after"] = mmu_reserved
                    injection_meta = {
                        "mode": "ram-injector",
                        "injection_verified": bool(ri_meta["passed"]),
                        "mmu_ctx_before": mmu_before,
                        "mmu_ctx_after_limit_reserve": mmu_reserved,
                        "apply": ri_meta["apply"],
                        "chain": ri_meta["chain"],
                        "remap": ri_meta["remap"],
                    }
                elif bundle:
                    injection_meta = _inject_bundle_with_limit_reserve(
                        sess, bundle, safe_mode=1 if args.safe_mode else 0
                    )
                if bundle:
                    symbols: dict[str, str] = bundle["symbols"]
                    # On the ram-injector route the hook VAs live in remapped
                    # pages; gdb breakpoint inserts there hang in this QEMU
                    # build. The OG_CTRL hit counters (QTest, no gdb) prove the
                    # hooks execute, so the cave-symbol observers are skipped.
                    if args.ram_injector_plan is None:
                        for sym_key, obs_label in (
                            ("og_table5_nraw_hook", "diag_og_table5_cave"),
                            ("og_cluster_c_hook_a", "diag_og_cluster_c_cave_a"),
                            ("og_cluster_c_hook_b", "diag_og_cluster_c_cave_b"),
                            ("og_inner_6060_hook", "diag_og_inner_cave"),
                            ("og_plan_hook", "diag_og_plan_cave"),
                            ("og_cluster_e_hook", "diag_og_cluster_e_cave"),
                            ("og_cluster_d_hook", "diag_og_cluster_d_cave"),
                            ("og_nrmt_hook", "diag_og_nrmt_cave"),
                            ("og_crop_hook", "diag_og_crop_cave"),
                            ("og_nctg_hook", "diag_og_nctg_cave"),
                            ("og_proxy_main_hook", "diag_og_proxy_main_cave"),
                            ("og_cap_clamp_hook", "diag_og_cap_clamp_cave"),
                        ):
                            if sym_key in symbols:
                                peer.arm(int(symbols[sym_key], 16), obs_label)

                if safe_switch is not None and not (
                    args.defer_chain and args.ram_injector_plan is not None
                ):
                    # Route without a deferred chain: the hooks are live from here.
                    safe_switch.set(1, "after-injection")

                for addr, obs_label in RECORD_PIPELINE_OBSERVERS:
                    _arm_observer(peer, ram_route=args.ram_injector_plan is not None,
                                  va=addr, label=obs_label)

                on_ui_ready = None
                if args.defer_chain and args.ram_injector_plan is not None:
                    from tools.zr_ram_injector_apply import (
                        _invoke_stub,
                        write_deferred_trigger,
                    )

                    chain_state: dict[str, Any] = {}

                    def on_ui_ready() -> None:
                        if chain_state.get("done"):
                            return
                        chain_state["trigger"] = write_deferred_trigger(
                            sess, args.ram_injector_plan
                        )
                        chain_state["chain"] = _invoke_stub(sess, rearm_parked=True)
                        receipt["deferred_chain"] = chain_state
                        for pc, label in list(peer.points.items()):
                            _arm_observer(peer, ram_route=True, va=pc, label=label)
                        chain_state["done"] = True
                        if args.drop_ctrl_after_chain and bundle is not None:
                            # Fail-safe test: the control block is gone after the
                            # remap. Every hook must then take its stock path.
                            ctrl_addr = int(bundle["og_ctrl_addr"], 16)
                            sess.qt.write_bytes(ctrl_addr, bytes(0x44))
                            chain_state["ctrl_dropped"] = {
                                "address": hex(ctrl_addr),
                                "readback_hex": sess.qt.read_bytes(ctrl_addr, 0x44).hex(),
                            }
                        if safe_switch is not None and not args.drop_ctrl_after_chain:
                            # The hooks are live from the chain. Keep them inert.
                            chain_state["late_enable"] = safe_switch.set(1, "after-chain")

                pulse_driver = StatusPulseDriver(sess, shared_timing=True, virtual_clock=True)
                pcm_feeder = AudioPcmFeeder(sess, {0: 48000, 1: 96000})

                loop_meta = run_video_record_workflow(
                    sess,
                    peer,
                    write_peers,
                    max_seconds=args.max_peer_seconds,
                    clip_seconds=args.clip_seconds,
                    video_format=args.video_format,
                    pulse_driver=pulse_driver,
                    pcm_feeder=pcm_feeder,
                    gpio_mirror=gpio_mirror,
                    work_dir=args.work_dir,
                    audio_peer=audio_peer,
                    nav_trace_out=nav_trace_live,
                    diag_out=diag_live,
                    on_ui_ready=on_ui_ready,
                    flow=args.flow,
                    stop_after=args.stop_after,
                    phase_hook=_phase_hook,
                    phases_out=phases_live,
                    selector_half=args.selector_half,
                    poll_ram_video_callbacks=args.ram_injector_plan is not None,
                    ctrl_addr=int(bundle["og_ctrl_addr"], 16) if bundle else None,
                    hold_after_liveview=args.hold_after_liveview,
                    diag_points=parse_diag_points(args.diag_points) if args.diag_points else None,
                )

                if args.defer_chain and args.ram_injector_plan is not None:
                    # The deferred flows prove the remap after the UI flow, so
                    # that the proof cannot change the time between the chain
                    # and the menu navigation. The proof uses no gdb: a new gdb
                    # connection breaks the MCU peer (run ia5b, 2026-12-04).
                    from tools.zr_ram_injector_apply import verify_remap_live

                    chain_state["remap"] = verify_remap_live(
                        sess,
                        args.ram_injector_plan,
                        firmware_path=args.firmware,
                        bundle_path=args.bundle,
                        ctrl_dropped=bool(args.drop_ctrl_after_chain),
                    )

                geom_after = _read_u16_pairs(sess)
                ctrl_after = (
                    _read_ctrl_block(sess, int(bundle["og_ctrl_addr"], 16))
                    if bundle
                    else None
                )
                mmu_after = _decode_mmu_ctx(sess.qt.read_bytes(MMU_CTX_ADDR, MMU_CTX_SIZE))
                unknown = sess.stderr_unknown_lines()
                diag_snapshot = _collect_qom_diag(sess)
                stderr_diag = _scan_stderr_diagnostics(sess.stderr_path)
                vns = sess.virtual_ns()

                receipt.update(
                    {
                        "boot": boot_meta,
                        "injection": injection_meta,
                        "ctrl_after": ctrl_after,
                        "geometry_before": geom_before,
                        "geometry_after": geom_after,
                        "mmu_ctx_after": mmu_after,
                        "loop": loop_meta,
                        "lifecycle_points": {k: hex(v) for k, v in lifecycle_points.items()},
                        "tx_frames": _compact_frames(peer.tx_records),
                        "rx_frames": _compact_frames(peer.rx_records),
                        "observer_hit_counts": peer.hit_counts(),
                        "observer_capped_points": list(peer.capped_points) if isinstance(peer, ObservedMcuPeer) else [],
                        "observer_budget_exceeded": bool(peer.observer_budget_exceeded)
                        if isinstance(peer, ObservedMcuPeer)
                        else False,
                        "skipped_remapped_arms": peer.skipped_remapped
                        if isinstance(peer, ObservedMcuPeer)
                        else [],
                        "task_dumps": task_dumps,
                        "thread_dumps": thread_dumps,
                        "thread_dump": bool(args.thread_dump),
                        "thread_dump_on_error": bool(args.thread_dump_on_error),
                        "thread_dump_phases": sorted(args.thread_dump_phases),
                        "pcm_stats": pcm_feeder.summary(),
                        "pulse_counts": dict(pulse_driver.pulse_counts),
                        "audio_serial_peer": audio_peer.summary() if audio_peer is not None else {"enabled": False},
                        "shutter_gpio_events": gpio_mirror.events,
                        "battery_query_replies": len(peer.battery_query_replies),
                        "tx_count": len(peer.tx_records),
                        "rx_count": len(peer.rx_records),
                        "video_callbacks": peer.video_callbacks,
                        "observer_hits": peer.observer_hits,
                        "screens": peer.screens,
                        "fault_hit": peer.fault_hit,
                        "tripwire_hit": peer.tripwire_hit,
                        "unknown_count": len(unknown),
                        "unknown_lines": unknown[:20],
                        **diag_snapshot,
                        "stderr_diagnostics": stderr_diag,
                        "virtual_ns": vns,
                    }
                )
            except Exception:
                diag_live.update(_collect_qom_diag(sess))
                diag_live["boot"] = boot_meta
                diag_live["injection"] = injection_meta
                if bundle is not None and sess.qt is not None:
                    try:
                        diag_live["ctrl_after"] = _read_ctrl_block(sess, int(bundle["og_ctrl_addr"], 16))
                    except Exception as exc:
                        diag_live["ctrl_after"] = {"error": repr(exc)}
                if sess.qt is not None:
                    try:
                        diag_live["mmu_ctx_after"] = _decode_mmu_ctx(sess.qt.read_bytes(MMU_CTX_ADDR, MMU_CTX_SIZE))
                    except Exception as exc:
                        diag_live["mmu_ctx_after"] = {"error": repr(exc)}
                if args.task_dump:
                    try:
                        task_dumps.append({"phase": "error", **dump_task_table(sess)})
                    except Exception as exc:  # diagnosis must never mask the first error
                        task_dumps.append({"phase": "error", "error": repr(exc)})
                if args.thread_dump or args.thread_dump_on_error:
                    try:
                        thread_dumps.append({"phase": "error", **dump_threads(sess)})
                    except Exception as exc:  # diagnosis must never mask the first error
                        thread_dumps.append({"phase": "error", "error": repr(exc)})
                raise

        # Session closed -> NVMe virtual card flushed on host; audit filesystem & containers read-only
        card_audit = inspect_exfat_card_files(card_path, args.work_dir)
        receipt["card_audit"] = card_audit
        receipt["phases"] = phases_live

        started_ok = bool(
            receipt.get("loop", {}).get("started_callback")
            and receipt["loop"]["started_callback"].get("result") == 0
        )
        stopped_ok = bool(
            receipt.get("loop", {}).get("stopped_callback")
            and receipt["loop"]["stopped_callback"].get("result") == 0
        )
        receipt["passed"] = bool(
            started_ok
            and stopped_ok
            and card_audit.get("fsck_ok")
            and int(card_audit.get("file_count", 0)) > 0
            and receipt.get("fault_hit") is None
            and receipt.get("tripwire_hit") is None
            and receipt.get("unknown_count", 0) == 0
        )
    except Exception as exc:
        receipt["error"] = repr(exc)
        if nav_trace_live:
            receipt["nav_trace"] = nav_trace_live
        receipt.update(diag_live)
        if pcm_feeder is not None:
            receipt["pcm_stats"] = pcm_feeder.summary()
        if pulse_driver is not None:
            receipt["pulse_counts"] = dict(pulse_driver.pulse_counts)
        receipt["audio_serial_peer"] = audio_peer.summary() if audio_peer is not None else {"enabled": False}
        receipt["shutter_gpio_events"] = gpio_mirror.events
        receipt["phases"] = phases_live
        receipt["task_dumps"] = task_dumps
        receipt["thread_dumps"] = thread_dumps
        if peer is not None:
            receipt["tx_count"] = len(peer.tx_records)
            receipt["rx_count"] = len(peer.rx_records)
            receipt["tx_frames"] = _compact_frames(peer.tx_records)
            receipt["rx_frames"] = _compact_frames(peer.rx_records)
            receipt["observer_hit_counts"] = peer.hit_counts()
            receipt["observer_capped_points"] = list(peer.capped_points) if isinstance(peer, ObservedMcuPeer) else []
            receipt["observer_budget_exceeded"] = (
                bool(peer.observer_budget_exceeded) if isinstance(peer, ObservedMcuPeer) else False
            )
            receipt["video_callbacks"] = peer.video_callbacks
            receipt["observer_hits"] = peer.observer_hits
            receipt["screens"] = peer.screens
            receipt["fault_hit"] = peer.fault_hit
            receipt["tripwire_hit"] = peer.tripwire_hit
        stderr_file = args.work_dir / "stderr.log"
        if stderr_file.is_file():
            lines = [ln for ln in stderr_file.read_text(encoding="utf-8", errors="replace").splitlines() if ln.strip()]
            receipt["stderr_head"] = lines[:30]
            receipt["stderr_tail"] = lines[-30:]
            receipt["stderr_diagnostics"] = _scan_stderr_diagnostics(stderr_file)
            receipt["stderr_rejected_lines"] = [
                ln for ln in lines if ("rejected=" in ln or "REJECT" in ln or "Z9_UNKNOWN" in ln)
            ][:20]
    receipt["host_seconds"] = round(time.monotonic() - wall_t0, 4)

    args.receipt.parent.mkdir(parents=True, exist_ok=True)
    args.receipt.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    return 0 if receipt["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
