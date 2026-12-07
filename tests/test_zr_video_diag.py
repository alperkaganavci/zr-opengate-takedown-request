#!/usr/bin/env python3
"""Unit tests for the B6.1 diagnosis helpers (no emulator, no firmware)."""
from __future__ import annotations

import json
import time
from pathlib import Path
import struct
import sys
import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.zr_mcu_peer import (  # noqa: E402
    AudioSerialPeer,
    C200_PEER_PINS,
    ObservedMcuPeer,
    StatusPulseDriver,
    _service_tick_ex,
)
from tools import zr_task_table as task_table
from tools import zr_thread_table as thread_table  # noqa: E402
from tools.zr_video_fixtures import _RECIPE_OPTIONAL_MODELS, build_video_extra_props  # noqa: E402
from tools.zr_video_record import (  # noqa: E402
    C200_VIDEO_ACTOR_ADDR,
    HookSafeModeSwitch,
    HOT_LIFECYCLE_NAMES,
    _compact_frames,
    _poll_ram_video_callback,
    _read_ctrl_phase,
    dump_task_table,
    dump_threads,
    load_lifecycle_points,
    parse_diag_points,
    with_vm_paused,
)


class _FakeQMP:
    def __init__(self, sess: "_FakeSession") -> None:
        self.sess = sess

    def qom_list(self, path: str) -> list[dict[str, str]]:
        if path == "/machine/unattached":
            return [{"name": "gic", "type": "child<arm-gicv3>"}]
        return [{"name": "unnamed-gpio-in[25]"}, {"name": "unnamed-gpio-in[26]"}]

    def hmp(self, _cmd: str, cpu: int = 0) -> str:
        pc = self.sess.pcs[cpu]
        return f"PC={pc:016x} X00=00000000a02830858 X01=00000000a02831000 X30=0000000040160100"


class _FakeQT:
    def __init__(self) -> None:
        self.mem: dict[int, int] = {}

    def read_u32(self, addr: int) -> int:
        return self.mem.get(addr, 0)

    def write_u32(self, addr: int, val: int) -> None:
        self.mem[addr] = val

    def set_irq_in(self, _path: str, _name: str, _idx: int, _lvl: int) -> None:
        return None

    def read_bytes(self, _addr: int, size: int) -> bytes:
        return struct.pack("<I", 0) + b"\x00" * max(0, size - 4)


class _FakeGDB:
    def __init__(self, sess: "_FakeSession", *, advance_on_step: bool = True) -> None:
        self.sess = sess
        self.advance_on_step = advance_on_step

    def step_cpu(self, cpu: int) -> str:
        self.sess.events.append(("step", cpu, self.sess.pcs[cpu]))
        if self.advance_on_step:
            self.sess.pcs[cpu] += 4
        return "T05"


class _FakeSession:
    def __init__(self, *, smp: int = 2, advance_on_step: bool = True) -> None:
        self.smp = smp
        self.pcs = [0x40189A94] * smp
        self.events: list[tuple[str, int, int]] = []
        self.qmp = _FakeQMP(self)
        self.qt = _FakeQT()
        self.gdb = _FakeGDB(self, advance_on_step=advance_on_step)

    def arm_bp(self, pc: int) -> None:
        self.events.append(("arm", -1, pc))

    def disarm_bp(self, pc: int) -> None:
        self.events.append(("disarm", -1, pc))

    def virtual_ns(self) -> int:
        return 123456


def _make_observed_peer(
    *, max_observer_hits: int = 4000, max_hits_per_point: int = 128, advance_on_step: bool = True
) -> tuple[ObservedMcuPeer, _FakeSession]:
    sess = _FakeSession(smp=2, advance_on_step=advance_on_step)
    peer = ObservedMcuPeer(
        sess,  # type: ignore[arg-type]
        C200_PEER_PINS,
        battery_body=b"\x03" + b"\x00" * 111,
        max_observer_hits=max_observer_hits,
        max_hits_per_point=max_hits_per_point,
    )
    sess.events.clear()
    return peer, sess


def test_recipe_upstream_drops_only_the_optional_models() -> None:
    full = build_video_extra_props(Path("x.raw"), recipe="b61").split(",")
    lean = build_video_extra_props(Path("x.raw"), recipe="upstream").split(",")
    assert set(full) - set(lean) == set(_RECIPE_OPTIONAL_MODELS)
    assert not (set(lean) & set(_RECIPE_OPTIONAL_MODELS))
    assert len(lean) == len(full) - len(_RECIPE_OPTIONAL_MODELS)


def test_load_lifecycle_points_skips_unmapped_and_hot(tmp_path: Path) -> None:
    hot = sorted(HOT_LIFECYCLE_NAMES)[0]
    doc = {"a": {"va200": "0x40160000"}, "b": {}, "c": {"va200": None}, hot: {"va200": "0x40160004"}}
    path = tmp_path / "points.json"
    path.write_text(json.dumps(doc), encoding="utf-8")
    assert load_lifecycle_points(path) == {"a": 0x40160000}
    assert load_lifecycle_points(path, include_hot=True) == {"a": 0x40160000, hot: 0x40160004}


def test_parse_diag_points_keeps_order_and_rejects_bad_items() -> None:
    assert parse_diag_points("") == []
    assert parse_diag_points(" 0x410a89e8 = gf ,0x410A8CD0=d1,, 0x41249824=w_1 ") == [
        (0x410A89E8, "gf"),
        (0x410A8CD0, "d1"),
        (0x41249824, "w_1"),
    ]
    for bad in ("410a89e8=gf", "0x410a89e9=gf", "0x20000000=gf", "0x410a89e8", "0x410a89e8=", "0x410a89e8=1gf",
                "0x410a89e8=a b", "0x410a89e8=gf,0x410a89e8=d1"):
        try:
            parse_diag_points(bad)
        except ValueError:
            continue
        raise AssertionError(f"accepted {bad!r}")


def test_with_vm_paused_stops_and_restarts_only_a_running_vm() -> None:
    class _QMP:
        def __init__(self, running: bool) -> None:
            self.running = running
            self.events: list[str] = []

        def query_status(self) -> dict:
            return {"running": self.running}

        def stop(self) -> None:
            self.events.append("stop")
            self.running = False

        def cont(self) -> None:
            self.events.append("cont")
            self.running = True

    class _Sess:
        def __init__(self, running: bool) -> None:
            self.qmp = _QMP(running)

    calls: list[str] = []
    running = _Sess(True)
    assert with_vm_paused(running, lambda: calls.append("act")) is True
    assert running.qmp.events == ["stop", "cont"] and calls == ["act"]
    stopped = _Sess(False)
    assert with_vm_paused(stopped, lambda: calls.append("act2")) is False
    assert stopped.qmp.events == [] and calls == ["act", "act2"]

    def _boom() -> None:
        raise RuntimeError("defect in the action")

    try:
        with_vm_paused(running, _boom)
    except RuntimeError:
        pass
    assert running.qmp.events == ["stop", "cont", "stop", "cont"]


def test_compact_frames_keeps_routing_metadata_only() -> None:
    rows = [
        {"index": 0, "family": 2, "type": 1, "tx_ptr": "0x1", "expected_sha256": "ab"},
        {"index": 1, "complete": True},
    ]
    assert _compact_frames(rows) == [{"index": 0, "family": 2, "type": 1}, {"index": 1, "complete": True}]


def test_observed_peer_disarms_steps_then_rearms_persistent_point() -> None:
    peer, sess = _make_observed_peer()
    pc = 0x40F39BA4
    peer.arm_persistent(pc, "diag_key_consumer")
    sess.events.clear()
    sess.pcs[0] = pc

    assert peer.handle_stop() is True
    assert sess.events == [("disarm", -1, pc), ("step", 0, pc), ("arm", -1, pc)]
    assert sess.pcs[0] == pc + 4
    assert pc in peer.points and pc in peer.persistent


def test_observed_peer_caps_hot_point_without_dropping_others() -> None:
    peer, sess = _make_observed_peer(max_observer_hits=100, max_hits_per_point=2)
    hot_pc = 0x40F39BA4
    cool_pc = 0x40F7416C
    peer.arm_persistent(hot_pc, "diag_hot")
    peer.arm_persistent(cool_pc, "diag_cool")

    sess.pcs[0] = hot_pc
    assert peer.handle_stop() is True
    assert hot_pc in peer.points and hot_pc in peer.persistent

    sess.pcs[0] = hot_pc
    assert peer.handle_stop() is True
    assert hot_pc not in peer.points
    assert hot_pc not in peer.persistent
    assert cool_pc in peer.points and cool_pc in peer.persistent
    assert peer.capped_points == ["diag_hot"]


def test_observed_peer_total_budget_disarms_all_persistent_points() -> None:
    peer, sess = _make_observed_peer(max_observer_hits=2, max_hits_per_point=10)
    pc_a = 0x40F39BA4
    pc_b = 0x40F7416C
    peer.arm_persistent(pc_a, "diag_a")
    peer.arm_persistent(pc_b, "diag_b")

    sess.pcs[0] = pc_a
    assert peer.handle_stop() is True
    assert not peer.observer_budget_exceeded

    sess.pcs[1] = pc_b
    assert peer.handle_stop() is True
    assert peer.observer_budget_exceeded is True
    assert peer.persistent == {}
    assert pc_a not in peer.points and pc_b not in peer.points


def test_arm_persistent_does_not_shadow_non_persistent_point() -> None:
    peer, _sess = _make_observed_peer()
    cb_pc = 0x40F74660
    peer.arm(cb_pc, "video_started_cb")
    peer.arm_persistent(cb_pc, "diag_lc_app_video_started_callback")
    assert peer.points[cb_pc] == "video_started_cb"
    assert cb_pc not in peer.persistent


def test_video_callback_steps_and_rearms_even_after_observer_budget() -> None:
    peer, sess = _make_observed_peer(max_observer_hits=1, max_hits_per_point=1)
    cb_pc = 0x40F74660
    diag_pc = 0x40F39BA4
    peer.arm(cb_pc, "video_started_cb")
    peer.arm_persistent(diag_pc, "diag_a")
    sess.pcs[0] = diag_pc
    assert peer.handle_stop() is True
    assert peer.observer_budget_exceeded is True

    sess.events.clear()
    sess.pcs[1] = cb_pc
    assert peer.handle_stop() is True
    assert sess.events == [("disarm", -1, cb_pc), ("step", 1, cb_pc), ("arm", -1, cb_pc)]
    assert peer.points[cb_pc] == "video_started_cb"
    assert len(peer.video_callbacks) == 1


def test_ram_video_start_poll_requires_committed_success_state() -> None:
    peer, sess = _make_observed_peer()
    sess.qt.mem[C200_VIDEO_ACTOR_ADDR + 0x240] = 5
    assert _poll_ram_video_callback(sess, peer, "video_started_cb") is None
    assert peer.video_callbacks == []

    sess.qt.mem[C200_VIDEO_ACTOR_ADDR + 0x240] = 6
    rec = _poll_ram_video_callback(sess, peer, "video_started_cb")
    assert rec is not None
    assert rec["result"] == 0
    assert rec["actor_state"] == 6
    assert rec["source"] == "ram-actor-state-poll"
    assert peer.video_callbacks == [rec]


def test_ram_video_stop_poll_requires_committed_success_state() -> None:
    peer, sess = _make_observed_peer()
    sess.qt.mem[C200_VIDEO_ACTOR_ADDR + 0x240] = 7
    assert _poll_ram_video_callback(sess, peer, "video_stopped_cb") is None

    sess.qt.mem[C200_VIDEO_ACTOR_ADDR + 0x240] = 0
    rec = _poll_ram_video_callback(sess, peer, "video_stopped_cb")
    assert rec is not None
    assert rec["result"] == 0
    assert rec["actor_state"] == 0
    assert rec["source"] == "ram-actor-state-poll"


def test_observed_peer_skips_rearm_if_step_does_not_advance_pc() -> None:
    peer, sess = _make_observed_peer(advance_on_step=False)
    pc = 0x40F39BA4
    peer.arm_persistent(pc, "diag_stuck")
    sess.events.clear()
    sess.pcs[0] = pc

    assert peer.handle_stop() is True
    assert sess.events == [("disarm", -1, pc), ("step", 0, pc)]
    assert pc not in peer.points
    assert pc not in peer.persistent


def test_task_region_constants_are_the_one_of_the_emulator_receipts() -> None:
    # Receipt lv4/r01 (2026-12-05): the region of the task tables is behind the first
    # entry of a pointer table at 0xA0592E628. The emulator shows 186 saved contexts in it.
    assert task_table.TASK_REGION_PTR_ADDR == 0xA0592E628
    assert task_table.TASK_REGION_BYTES == 61440


def test_audio_serial_peer_logs_writes_and_reads() -> None:
    obj_base = 0xA02808780
    desc_addr = obj_base + 2 * 0x68
    tx_addr = 0xA03000000
    rx_addr = 0xA03001000
    ram = bytearray_mem = {}

    def put_bytes(addr: int, data: bytes) -> None:
        for i, b in enumerate(data):
            bytearray_mem[addr + i] = b

    def get_bytes(addr: int, size: int) -> bytes:
        return bytes(bytearray_mem.get(addr + i, 0) for i in range(size))

    class _AudioQMP:
        def __init__(self) -> None:
            self.last_tx = b""

        def stop(self) -> None:
            return None

        def qom_get_json(self, _path: str, prop: str):
            assert prop == "serial-state"
            return [{} for _ in range(2)] + [
                {"pio_active": True, "tx_queued": self.cur_total, "rx_queued": 0, "pio_word_bits": 16, "clocked": 0}
            ]

        def qom_set(self, _path: str, prop: str, val: str) -> None:
            assert prop == "serial-clock" and val.startswith("2:")
            self.last_tx = get_bytes(tx_addr, self.cur_total * 2)

        def qom_get(self, _path: str, prop: str) -> str:
            assert prop == "serial-last-tx"
            return self.last_tx.hex()

    class _AudioQT:
        def read_bytes(self, addr: int, size: int) -> bytes:
            return get_bytes(addr, size)

    class _AudioSess:
        def __init__(self) -> None:
            self.qmp = _AudioQMP()
            self.qt = _AudioQT()

        def stderr_unknown_lines(self) -> list[str]:
            return []

    sess = _AudioSess()
    peer = AudioSerialPeer(sess, object_base=obj_base)  # type: ignore[arg-type]

    def run_pkt(words: tuple[int, ...], rx: int = 0, rx_total: int = 0) -> None:
        desc = bytearray(0x68)
        struct.pack_into("<I", desc, 8, 2)
        struct.pack_into("<Q", desc, 0x20, tx_addr)
        struct.pack_into("<I", desc, 0x28, len(words))
        struct.pack_into("<Q", desc, 0x30, rx)
        struct.pack_into("<I", desc, 0x38, rx_total)
        put_bytes(desc_addr, bytes(desc))
        put_bytes(tx_addr, struct.pack("<" + "H" * len(words), *words))
        sess.qmp.cur_total = len(words)
        assert peer.clock_if_ready({"pio_active": True, "tx_queued": len(words), "rx_queued": 0}) is True

    # Write reg 0x415 = 0x380
    run_pkt((0x0000, 0x0415))
    run_pkt((0x0000, 0x0380))
    # Read reg 0x415 (phase 3)
    run_pkt((0x8000, 0x0415))
    run_pkt((0x8000, 0xFFFF), rx=rx_addr, rx_total=2)

    summ = peer.summary()
    assert summ["register_writes"] == 1
    assert summ["register_reads"] == 1
    assert summ["register415"] == 0x380
    assert summ["top_write_addrs"] == [{"addr": "0x415", "count": 1}]
    assert summ["write_log_head"] == [{"addr": "0x415", "val": "0x380"}]
    assert summ["read_log"] == [{"addr": "0x415", "phase": 3, "resp": "0x380"}]


def test_dump_task_table_reads_the_saved_contexts_through_the_shared_parser() -> None:
    mem: dict[int, int] = {}

    def put_bytes(addr: int, data: bytes) -> None:
        for i, b in enumerate(data):
            mem[addr + i] = b

    def get_bytes(addr: int, size: int) -> bytes:
        return bytes(mem.get(addr + i, 0) for i in range(size))

    region_base = 0xA0592CC28  # the base in the receipts
    sp0 = 0xA04000000

    put_bytes(task_table.TASK_REGION_PTR_ADDR, struct.pack("<Q", region_base))

    # One saved context at offset 0x10 of the region.
    put_bytes(region_base + 0x10, struct.pack("<QQ", sp0, 0x40E7E464))
    put_bytes(sp0, struct.pack("<QQ", 0x40E7E464, 0x40E88370))
    put_bytes(sp0 + 0x278, struct.pack("<Q", 0x40413760))

    class _TaskQT:
        def read_bytes_chunked(self, addr: int, size: int, *, chunk: int = 0x1000) -> bytes:
            return get_bytes(addr, size)

    class _TaskSess:
        qt = _TaskQT()

    res = dump_task_table(_TaskSess())  # type: ignore[arg-type]
    assert res["region_base"] == hex(region_base)
    assert res["region_bytes"] == 61440
    assert res["stack_bytes"] == 4096
    assert res["context_count"] == 1
    assert res["contexts"] == [
        {
            "address": hex(region_base + 0x10),
            "saved_sp": hex(sp0),
            "resume_pc": "0x40e7e464",
            "stack": hex(sp0),
            "stack_code_words": ["0x40e7e464", "0x40e88370", "0x40413760"],
        }
    ]
    # The pointer table entry lies inside the region in the layout of the receipts (block 56).
    assert [block["slot"] for block in res["raw_blocks"]] == [1, 56]

    # `max_stack_words` sets the stack span.
    small = dump_task_table(_TaskSess(), max_stack_words=32)  # type: ignore[arg-type]
    assert small["stack_bytes"] == 256
    assert small["contexts"][0]["stack_code_words"] == ["0x40e7e464", "0x40e88370"]
    assert small["stacks"][0]["length"] == 256


def test_status_pulse_driver_virtual_clock_pauses_and_coalesces() -> None:
    class _PulseQMP:
        def __init__(self) -> None:
            self.running = False
            self.virtual_ns = 0
            self.calls: list[tuple[str, str]] = []

        def qom_get_json(self, _path: str, prop: str):
            if prop == "runtime-clock-state":
                return {"running": self.running, "virtual_ns": self.virtual_ns}
            if prop == "zr-primary-bank1-state":
                return {"active": 0, "stop_requested": 0}
            if prop in ("event1508-aux0-state", "event1508-aux1-state"):
                return {"mask": 1}
            if prop == "event1508-global0-state":
                return {"mask": 0x4000400}
            raise AssertionError(f"Unexpected QOM property: {prop}")

        def qom_set(self, _path: str, prop: str, val: str) -> None:
            self.calls.append((prop, val))

    class _PulseSess:
        def __init__(self) -> None:
            self.qmp = _PulseQMP()
            self.qt = object()

    sess = _PulseSess()
    drv = StatusPulseDriver(sess, period_sec=0.01, shared_timing=True, virtual_clock=True)  # type: ignore[arg-type]

    # While QEMU is paused, the FIRST tick fires a wake pulse immediately (the
    # deadlock break: all CPUs halted waiting for these pulses), then the slow
    # wall period (>= 0.25 s) keeps it from flooding.
    sess.qmp.running = False
    sess.qmp.virtual_ns = 50_000_000
    drv.tick()
    assert drv.pulse_counts["aux0"] == 1
    assert drv.pulse_counts["aux1"] == 1
    assert drv.next_tick == 0.0  # the virtual base is untouched
    drv.tick()
    assert drv.pulse_counts["aux0"] == 1

    # After the slow wall period passes, the next wake pulse fires.
    time.sleep(0.26)
    drv.tick()
    assert drv.pulse_counts["aux0"] == 2
    assert drv.pulse_counts["aux1"] == 2

    # Resume at t=0.05s virtual: the virtual base takes over and fires once.
    sess.qmp.running = True
    drv.tick()
    assert drv.pulse_counts["aux0"] == 3
    assert drv.pulse_counts["aux1"] == 3
    assert drv.pulse_counts["global0_bit26"] == 3
    assert drv.pulse_counts["global0_bit10"] == 3
    assert abs(drv.next_tick - 0.06) < 1e-9

    # Sub-period check at +5 ms does not pulse again.
    sess.qmp.virtual_ns = 55_000_000
    drv.tick()
    assert drv.pulse_counts["aux0"] == 3

    # Jump 100 ms forward (missed 9 periods): coalesces into 1 pulse with zero catch-up burst.
    sess.qmp.virtual_ns = 155_000_000
    drv.tick()
    assert drv.pulse_counts["aux0"] == 4
    assert abs(drv.next_tick - 0.165) < 1e-9
    drv.tick()
    assert drv.pulse_counts["aux0"] == 4


def test_service_tick_ex_reports_write_peer_activity() -> None:
    class _TickQMP:
        def __init__(self) -> None:
            self.cont_calls = 0

        def query_status(self):
            return {"running": True}

        def qom_get_json(self, _path: str, prop: str):
            if prop == "serial-state":
                return [{}, {}, {"pio_active": True, "tx_queued": 2, "rx_queued": 0}]
            if prop == "engine1548-scanout-state":
                return {"frames": 17}
            raise AssertionError(prop)

        def cont(self) -> None:
            self.cont_calls += 1

    class _TickSess:
        def __init__(self) -> None:
            self.smp = 4
            self.qmp = _TickQMP()

        def stderr_unknown_lines(self) -> list[str]:
            return []

    class _TickPeer:
        def clock_if_ready(self, _channels) -> bool:
            return False

    class _WritePeer:
        def __init__(self, active: bool) -> None:
            self.channel = 2
            self.active = active

        def clock_if_ready(self, _ch_state, *, resume: bool = False) -> bool:
            assert resume is False
            return self.active

    sess = _TickSess()
    assert _service_tick_ex(sess, _TickPeer(), [_WritePeer(True)], None) == (17, True)  # type: ignore[arg-type]
    assert sess.qmp.cont_calls == 1
    assert _service_tick_ex(sess, _TickPeer(), [_WritePeer(False)], None) == (17, False)  # type: ignore[arg-type]
    assert sess.qmp.cont_calls == 1

    # fetch_scanout=False skips querying engine1548-scanout-state while preserving activity detection
    orig_qom_get_json = sess.qmp.qom_get_json

    def _no_scanout_get_json(path: str, prop: str):
        assert prop != "engine1548-scanout-state"
        return orig_qom_get_json(path, prop)

    sess.qmp.qom_get_json = _no_scanout_get_json  # type: ignore[method-assign]
    assert _service_tick_ex(sess, _TickPeer(), [_WritePeer(True)], None, fetch_scanout=False) == (0, True)  # type: ignore[arg-type]
    assert _service_tick_ex(sess, _TickPeer(), [_WritePeer(False)], None, fetch_scanout=False) == (0, False)  # type: ignore[arg-type]


def test_virtual_pulse_clock_period_and_mcu_peer_flags() -> None:
    import inspect
    from tools.zr_mcu_peer import main as mcu_main, run_firmware_version_auto_nav

    assert "delivered_keys_out" in inspect.signature(run_firmware_version_auto_nav).parameters
    # Verify --virtual-pulse-clock is accepted cleanly by argparse
    try:
        mcu_main(["--virtual-pulse-clock", "--help"])
    except SystemExit as exc:
        assert exc.code == 0

    class _ClockQMP:
        def __init__(self) -> None:
            self.virtual_ns = 10_000_000

        def qom_get_json(self, _path: str, prop: str):
            if prop == "runtime-clock-state":
                return {"running": True, "virtual_ns": self.virtual_ns}
            if prop in ("engine150c-state", "zr-primary-bank1-state"):
                return {"active": 0, "stop_requested": 0}
            if prop in ("event1508-aux0-state", "event1508-aux1-state"):
                return {"mask": 1}
            if prop == "event1508-global0-state":
                return {"mask": 0}
            if prop == "event1508-channel-state":
                return {"mask": 0}
            raise AssertionError(prop)

        def qom_set(self, _path: str, _prop: str, _val: str) -> None:
            return None

    class _ClockQT:
        def read_u32(self, _addr: int) -> int:
            return 0

    class _ClockSess:
        def __init__(self) -> None:
            self.qmp = _ClockQMP()
            self.qt = _ClockQT()

    sess = _ClockSess()
    drv = StatusPulseDriver(sess, period_sec=0.02, virtual_clock=True)  # type: ignore[arg-type]
    drv.tick()
    assert drv.pulse_counts["aux0"] == 1
    assert abs(drv.next_tick - 0.03) < 1e-9

    sess.qmp.virtual_ns = 25_000_000  # +15 ms < 20 ms period
    drv.tick()
    assert drv.pulse_counts["aux0"] == 1

    sess.qmp.virtual_ns = 30_000_000  # +20 ms reaches 0.03s threshold
    drv.tick()
    assert drv.pulse_counts["aux0"] == 2
    assert abs(drv.next_tick - 0.05) < 1e-9


def test_fault_handler_decodes_saved_register_frame() -> None:
    from tools.zr_mcu_peer import FAULT_PC, McuPeer

    x19_addr = 0xA07D00000
    frame = bytearray(0x110)
    struct.pack_into("<4Q", frame, 0x00, 0x11, 0x22, 0x33, 0x44)
    struct.pack_into("<3Q", frame, 0xF0, 0x41251234, 0xA07D10000, 0x40AA7D18)
    struct.pack_into("<II", frame, 0x108, 0x600003C5, 1)

    class _FaultQMP(_FakeQMP):
        def hmp(self, _cmd: str, cpu: int = 0) -> str:
            pc = FAULT_PC if cpu == 1 else 0x40189A94
            return f"PC={pc:016x} X19={x19_addr:016x} X30=0000000040e033e8"

    class _FaultQT(_FakeQT):
        def read_bytes(self, addr: int, size: int) -> bytes:
            assert addr == x19_addr and size == 0x110
            return bytes(frame)

    class _FaultSess(_FakeSession):
        def __init__(self) -> None:
            super().__init__(smp=2)
            self.qmp = _FaultQMP(self)
            self.qt = _FaultQT()

        def virtual_ns(self) -> int:
            return 987654321

    sess = _FaultSess()
    peer = McuPeer(sess, C200_PEER_PINS, battery_body=b"\x03" + b"\x00" * 111)  # type: ignore[arg-type]
    peer.arm(FAULT_PC, "fault")
    try:
        peer.handle_stop()
    except RuntimeError as exc:
        msg = str(exc)
    else:
        raise AssertionError("Expected RuntimeError on FAULT_PC")

    assert "fault_pc=0x40aa7d18" in msg
    assert "fault_lr=0x41251234" in msg
    assert peer.fault_hit == {
        "cpu": 1,
        "pc": hex(FAULT_PC),
        "x19": hex(x19_addr),
        "virtual_ns": 987654321,
        "fault_pc": "0x40aa7d18",
        "fault_lr": "0x41251234",
        "fault_sp": "0xa07d10000",
        "fault_pstate": "0x600003c5",
        "fault_x0_x3": ["0x11", "0x22", "0x33", "0x44"],
    }


def test_read_ui_ram_snapshot_decodes_pool11_state() -> None:
    from tools.zr_video_record import (
        C200_APP_STATE_ADDR,
        C200_KEY_PARSED_STATUS_ADDR,
        C200_POOL11_ARRAY_ADDR,
        C200_POOL11_ARRAY_FLAG_ADDR,
        C200_POOL11_DESC_ADDR,
        C200_POOL11_QUEUE_ADDR,
        C200_SELECTOR57_CACHED_ADDR,
        C200_SHUTTER_BLOCK_ADDR,
        C200_UI_KEY_CB_ADDR,
        C200_VIDEO_REC_CAPTURE_FLAG_ADDR,
        C200_VIDEO_SAVED_IMGINFO_ADDR,
        C200_VIEW_MODE_BYTE_ADDR,
        _read_ui_ram_snapshot,
    )

    mem: dict[int, bytes] = {
        C200_KEY_PARSED_STATUS_ADDR: struct.pack("<3I", 0x200, 0, 0),
        C200_KEY_PARSED_STATUS_ADDR + 0x26: struct.pack("<H", 1),
        C200_VIEW_MODE_BYTE_ADDR: b"\x06",
        C200_VIDEO_REC_CAPTURE_FLAG_ADDR: b"\x01",
        C200_POOL11_ARRAY_ADDR: struct.pack("<14Q", 0x1001, 0x1002, *([0] * 12)),
        C200_POOL11_QUEUE_ADDR + 0x1D: bytes([2, 1, 0]),
    }
    pool11_hdr = bytearray(0x50)
    struct.pack_into("<I", pool11_hdr, 0x14, 0)
    struct.pack_into("<Q", pool11_hdr, 0x20, C200_POOL11_DESC_ADDR + 0x20)
    struct.pack_into("<Q", pool11_hdr, 0x30, 0)
    struct.pack_into("<Q", pool11_hdr, 0x38, 0xA2A648000)
    struct.pack_into("<Q", pool11_hdr, 0x48, 20)
    mem[C200_POOL11_DESC_ADDR] = bytes(pool11_hdr)
    mem[C200_POOL11_DESC_ADDR + 0x5EC0] = b"\x01"

    u32_map = {
        C200_SHUTTER_BLOCK_ADDR: 0,
        C200_SELECTOR57_CACHED_ADDR: 1,
        C200_APP_STATE_ADDR: 4,
        C200_POOL11_ARRAY_FLAG_ADDR: 1,
    }
    u64_map = {
        C200_UI_KEY_CB_ADDR: 0x40F69BBC,
        C200_VIDEO_SAVED_IMGINFO_ADDR: 0xA2A648008,
    }

    class _SnapQT:
        def read_u32(self, addr: int) -> int:
            return u32_map.get(addr, 0)

        def read_u64(self, addr: int) -> int:
            return u64_map.get(addr, 0)

        def read_bytes(self, addr: int, size: int) -> bytes:
            return mem.get(addr, b"\x00" * size)

    class _SnapSess:
        qt = _SnapQT()

    snap = _read_ui_ram_snapshot(_SnapSess())  # type: ignore[arg-type]
    assert snap["pool11_kind"] == 0
    assert snap["pool11_disabled"] == 1
    assert snap["pool11_free_empty"] is True
    assert snap["pool11_free_count"] == 0
    assert snap["pool11_used_empty"] is False
    assert snap["pool11_used_count"] == 20
    assert snap["saved_imginfo_ptr"] == "0xa2a648008"
    assert snap["rec_capture_flag"] == 1
    assert snap["pool11_array_flag"] == 1
    assert snap["pool11_array_nonzero"] == 2
    assert snap["pool11_queue_state"] == [2, 1, 0]


class _MemQT:
    """QTest stand-in: one byte memory that records every write."""

    def __init__(self, mem: dict[int, int] | None = None) -> None:
        self.mem = mem if mem is not None else {}
        self.writes: list[tuple[int, bytes]] = []

    def write_bytes(self, addr: int, data: bytes) -> None:
        self.writes.append((addr, bytes(data)))
        for i, b in enumerate(data):
            self.mem[addr + i] = b

    def read_bytes(self, addr: int, size: int) -> bytes:
        return bytes(self.mem.get(addr + i, 0) for i in range(size))


class _SwitchSession:
    def __init__(self, mem: dict[int, int] | None = None) -> None:
        self.qt = _MemQT(mem)

    @staticmethod
    def virtual_ns() -> int:
        return 1000


def _safe_switch(mem: dict[int, int] | None = None) -> HookSafeModeSwitch:
    return HookSafeModeSwitch(_SwitchSession(mem), 0xA065CF000)  # type: ignore[arg-type]


def test_hook_safe_mode_switch_writes_only_the_safe_mode_word() -> None:
    switch = _safe_switch()
    rec = switch.set(1, "after-chain")
    assert switch._sess.qt.writes == [(0xA065CF008, b"\x01\x00\x00\x00")]
    assert rec == {
        "reason": "after-chain",
        "safe_mode_written": 1,
        "safe_mode_readback": 1,
        "virtual_ns": 1000,
    }
    assert switch.events == [rec]


def test_hook_safe_mode_switch_enables_once_before_the_rec_key() -> None:
    switch = _safe_switch()
    switch.set(1, "after-chain")
    for phase in ("ui_visible", "photo_ready", "menu_configured", "liveview_streaming", "rec_started"):
        switch.at_phase(phase)
    switch.at_phase("liveview_streaming")
    assert [(e["reason"], e["safe_mode_written"]) for e in switch.events] == [
        ("after-chain", 1),
        ("enable-at-liveview_streaming", 0),
    ]
    assert switch._sess.qt.writes[1] == (0xA065CF008, b"\x00\x00\x00\x00")


def test_hook_safe_mode_switch_enables_without_an_inert_event() -> None:
    switch = _safe_switch()
    switch.at_phase("liveview_streaming")
    assert [e["safe_mode_written"] for e in switch.events] == [0]


def test_hook_safe_mode_switch_can_enable_at_the_end_of_the_menu() -> None:
    switch = HookSafeModeSwitch(_SwitchSession(), 0xA065CF000, enable_phase="menu_configured")  # type: ignore[arg-type]
    switch.set(1, "after-chain")
    switch.at_phase("menu_configured")
    switch.at_phase("liveview_streaming")
    switch.at_phase("rec_started")
    assert [(e["reason"], e["safe_mode_written"]) for e in switch.events] == [
        ("after-chain", 1),
        ("enable-at-menu_configured", 0),
    ]


def test_hook_safe_mode_switch_rejects_an_unknown_phase() -> None:
    try:
        HookSafeModeSwitch(_SwitchSession(), 0xA065CF000, enable_phase="rec_started")  # type: ignore[arg-type]
    except ValueError as exc:
        assert "rec_started" in str(exc)
    else:
        raise AssertionError("unknown enable phase was accepted")


def test_read_ctrl_phase_decodes_the_hook_counters() -> None:
    base = 0xA065CF000
    mem: dict[int, int] = {}
    for off, value in (
        (0x00, 0x4F473332),
        (0x04, 0xB0B8CCCD),
        (0x08, 0),
        (0x0C, 38),  # t5
        (0x10, 17),  # cc
        (0x18, 86),  # plan
        (0x1C, 280),  # ce
    ):
        for i in range(4):
            mem[base + off + i] = (value >> (8 * i)) & 0xFF
    ctrl = _read_ctrl_phase(_SwitchSession(mem), base)  # type: ignore[arg-type]
    assert ctrl["magic"] == "0x4f473332"
    assert ctrl["safe_mode"] == 0
    assert ctrl["hit_counter_t5"] == 38
    assert ctrl["hit_counter_cc"] == 17
    assert ctrl["hit_counter_inner"] == 0
    assert ctrl["hit_counter_plan"] == 86
    assert ctrl["hit_counter_ce"] == 280


def test_read_ctrl_phase_records_an_error_and_does_not_raise() -> None:
    class _Broken:
        @staticmethod
        def read_bytes(addr: int, size: int) -> bytes:
            raise RuntimeError("qtest gone")

    class _Sess:
        qt = _Broken()

    ctrl = _read_ctrl_phase(_Sess(), 0xA065CF000)  # type: ignore[arg-type]
    assert list(ctrl.keys()) == ["error"]
    assert "qtest gone" in ctrl["error"]


def test_dump_threads_reads_the_kernel_thread_table_through_the_shared_parser() -> None:
    mem: dict[int, int] = {}

    def put_bytes(addr: int, data: bytes) -> None:
        for i, b in enumerate(data):
            mem[addr + i] = b

    def get_bytes(addr: int, size: int) -> bytes:
        return bytes(mem.get(addr + i, 0) for i in range(size))

    cb, task, stack, obj, wait_object = 0xA07000000, 0xA07010000, 0xA07020000, 0xA07030000, 0xA07040000
    slots = thread_table.THREAD_PTR_SLOTS_DEFAULT  # no limit block: the decoder uses the default size
    pointers = [cb] + [0] * (slots - 1)
    put_bytes(thread_table.THREAD_PTR_TABLE, struct.pack(f"<{slots}Q", *pointers))
    block = bytearray(thread_table.CB_BYTES)
    struct.pack_into("<Q", block, 0x10, task)
    struct.pack_into("<B", block, 0x18, 0x2A)
    struct.pack_into("<QQ", block, 0x28, stack + 0x100, 0x401898CC)
    struct.pack_into("<Q", block, 0x58, wait_object)
    put_bytes(cb, bytes(block))
    info = bytearray(thread_table.TASK_BYTES)
    struct.pack_into("<QQ", info, 8, obj, 0x40F424F8)  # the object of the object layer, the entry of the kernel
    struct.pack_into("<QQ", info, 0x20, 0x1000, stack)  # the size of the stack, the start of the stack
    put_bytes(task, bytes(info))
    put_bytes(stack + 0x100, struct.pack("<QQ", 0x4017BBE0, 0x40F424F8))
    registry = bytearray(thread_table.REGISTRY_ENTRIES * thread_table.REGISTRY_ENTRY)
    struct.pack_into("<I4xQ", registry, 16, 1, obj)
    put_bytes(thread_table.REGISTRY_BASE, bytes(registry))
    put_bytes(obj + thread_table.TASK_OBJECT_BLOCK, struct.pack("<QQIB", 0x40F24F8, 0x1000, 1, 0) + b"PIPLN_00" + bytes(3))

    class _ThreadQT:
        def read_bytes_chunked(self, addr: int, size: int, *, chunk: int = 0x1000) -> bytes:
            return get_bytes(addr, size)

    class _ThreadSess:
        qt = _ThreadQT()

    res = dump_threads(_ThreadSess())  # type: ignore[arg-type]
    assert res["thread_count"] == 1
    thread = res["threads"][0]
    assert thread["id"] == 1
    assert thread["state"] == 0x2A
    assert thread["state_name"] == "WRECVT"
    assert thread["name"] == "PIPLN_00"
    assert thread["func"] == "0x40f24f8"
    assert thread["stack_area"] == hex(stack)
    assert thread["stack_size"] == 0x1000
    assert thread["sp"] == hex(stack + 0x100)
    assert thread["pc"] == "0x401898cc"
    assert thread["wait_object"] == hex(wait_object)
    assert thread["code_words"] == ["0x4017bbe0", "0x40f424f8"]
    assert thread["stack_read"] == 1024
    assert res["stack_bytes"] == 1024
    assert res["raw_spans"][0]["address"] == hex(thread_table.LIMITS_ADDR)
    assert any(span["address"] == hex(thread_table.THREAD_PTR_TABLE) for span in res["raw_spans"])
    assert all("raw" in span for span in res["raw_spans"])


def test_emulator_refuses_a_plan_that_does_not_remap_the_bundle_pages(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The plan and the bundle are 2 inputs of the emulator. A plan of another bundle does
    not map the pages of the new hook sites. The tool refuses before the VM starts. On
    2026-12-06 (TH23 r02) such a pair ran the long flow and failed at the final proof."""
    from tools import zr_video_record as emulator

    def no_vm(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("the tool must refuse before it makes the card or starts the VM")

    # A moved check must fail here, and must not reach the card or the VM.
    monkeypatch.setattr(emulator, "create_empty_exfat_nvme_card", no_vm)
    monkeypatch.setattr(emulator, "QemuSession", no_vm)
    bundle = tmp_path / "bundle.json"
    bundle.write_text(
        json.dumps(
            {
                "hooks": [{"name": "af_crop_fwd", "hook_va": "0x4124ec54", "patch_hex": "01000014"}],
                "cave": {"va": "0x40aa7d00", "bytes": 16, "hex": "00"},
            }
        )
    )
    plan_dir = tmp_path / "plan"
    plan_dir.mkdir()
    (plan_dir / "plan.json").write_text(
        json.dumps({"layout": {"remap_pairs": [{"va": "0x40aa7000", "pa": "0xa06593000"}]}})
    )
    argv = [
        "--qemu", str(tmp_path / "qemu"), "--firmware", str(tmp_path / "eg.b"),
        "--roms-dir", str(tmp_path), "--manifest", str(tmp_path / "manifest.json"),
        "--work-dir", str(tmp_path), "--receipt", str(tmp_path / "receipt.json"),
        "--screens-dir", str(tmp_path / "screens"),
        "--bundle", str(bundle), "--ram-injector-plan", str(plan_dir),
    ]
    with pytest.raises(SystemExit) as excinfo:
        emulator.main(argv)
    assert excinfo.value.code == 2
    assert "0x4124e000" in capsys.readouterr().err
