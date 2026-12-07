"""Zero-contact tests for the camera-side plan sender (tools/zr_usb_send_plan.py).

No USB, no camera. Every live path runs against a fake transport that models the
F032 read and the F033 write of the service firmware.
"""
from __future__ import annotations

import hashlib
import json
import pathlib
import struct
import sys

import pytest

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools import usb_service_protocol as proto
from tools import zr_usb_send_plan as send
from tools.zr_ram_injector import (
    CTRL_BLOCK_LEN,
    L1_TABLE_PA,
    MMU_CTX_ADDR,
    OG_CTRL_ADDR,
    ORIGINAL_TARGET,
    REMAP_TABLE_MAGIC,
    STUB_RUN_VA,
    TRIGGER_SLOT,
    Plan,
    plan_to_dict,
    span_in_window,
    span_is_denied,
    write_payloads,
)

STOCK_L2 = 0xA06511000
SPLIT_L3 = 0xA06521000
HOOK_VA = 0x40AA7000
STAGING_PA = 0xA06593000
PADDING_PA = 0xA0659E000


def _ptp_string(text: str) -> bytes:
    units = text.encode("utf-16-le") + b"\x00\x00"
    return bytes((len(units) // 2,)) + units


def _device_info(model: str = "ZR", version: str = "V2.00") -> bytes:
    empty = struct.pack("<I", 0)
    return b"".join((
        struct.pack("<HIH", 100, 0x0000000A, 100),
        _ptp_string("nikon.co.jp: 1.0"),
        struct.pack("<H", 0),
        struct.pack("<I5H", 5, 0x1001, 0x1002, 0x1003, 0x94FD, 0x94FF),
        empty, empty, empty, empty,
        _ptp_string("Nikon Corporation"),
        _ptp_string(model),
        _ptp_string(version),
        _ptp_string("0000001"),
    ))


def _u64(value: int) -> bytes:
    return struct.pack("<Q", value)


def _table(pa: int) -> bytes:
    return _u64(pa | 0b11)


def _page(pa: int) -> bytes:
    return _u64(pa | 0b11 | (3 << 2) | (3 << 6) | (1 << 10))


class FakeCamera:
    """F032 and F033 of the service firmware over zero-filled RAM."""

    def __init__(self, *, model: str = "ZR", version: str = "V2.00") -> None:
        self.pages: dict[int, bytearray] = {}
        self.model, self.version = model, version
        self.writes: list[tuple[int, bytes]] = []
        self.reads: list[tuple[int, int]] = []
        self.commands: list[bytes] = []
        self.released = False
        self.stub_ran = False
        self.fails = 0
        self.corrupt_readback_at: int | None = None
        self.refuse_writes_at: set[int] = set()
        self.drop_writes_at: set[int] = set()  # answers OK, but the bytes do not land

    # -- memory ---------------------------------------------------------------
    def _page(self, address: int) -> bytearray:
        return self.pages.setdefault(address & ~0xFFF, bytearray(0x1000))

    def poke(self, address: int, data: bytes) -> None:
        offset = address & 0xFFF
        self._page(address)[offset : offset + len(data)] = data

    def peek(self, address: int, length: int) -> bytes:
        out = bytearray()
        while len(out) < length:
            at = address + len(out)
            take = min(0x1000 - (at & 0xFFF), length - len(out))
            out += self._page(at)[at & 0xFFF : (at & 0xFFF) + take]
        return bytes(out)

    # -- transport ------------------------------------------------------------
    @staticmethod
    def _response(code: int, tid: int, params: tuple[int, ...] = ()) -> bytes:
        body = struct.pack(f"<{len(params)}I", *params) if params else b""
        return proto.PTP_HEADER.pack(12 + len(body), proto.CONTAINER_RESPONSE, code, tid) + body

    def exchange(self, command_bytes: bytes) -> tuple[bytes | None, bytes]:
        self.commands.append(bytes(command_bytes))
        cmd = proto.decode_container(command_bytes)
        tid = cmd.transaction_id
        if cmd.code == proto.GET_DEVICE_INFO:
            payload = _device_info(self.model, self.version)
            return proto.PTP_HEADER.pack(12 + len(payload), proto.CONTAINER_DATA, cmd.code, tid) + payload, self._response(proto.PTP_OK, tid)
        if cmd.code in (proto.OPEN_SESSION, proto.CLOSE_SESSION):
            return None, self._response(proto.PTP_OK, tid)
        if cmd.code == proto.VENDOR_CONTROL:
            return None, self._response(proto.PTP_OK, tid, proto.INTERNAL_OK_PARAMS)
        if cmd.code == proto.VENDOR_READ and cmd.params[0] == proto.SUB_READ_MEMORY:
            address = cmd.params[1] | (cmd.params[2] << 32)
            length = cmd.params[3]
            self.reads.append((address, length))
            chunk = bytearray(self.peek(address, length))
            if self.corrupt_readback_at is not None and address <= self.corrupt_readback_at < address + length:
                chunk[self.corrupt_readback_at - address] ^= 0xFF
                self.corrupt_readback_at = None
            return (
                proto.PTP_HEADER.pack(12 + length, proto.CONTAINER_DATA, cmd.code, tid) + bytes(chunk),
                self._response(proto.PTP_OK, tid, proto.INTERNAL_OK_PARAMS),
            )
        raise proto.TransportError(f"unhandled fake command 0x{cmd.code:04x}")

    def exchange_write(self, command_bytes: bytes, data_bytes: bytes) -> tuple[bytes | None, bytes]:
        self.commands.append(bytes(command_bytes))
        cmd = proto.decode_container(command_bytes)
        data = proto.decode_container(data_bytes, expected_tid=cmd.transaction_id)
        assert cmd.code == proto.VENDOR_WRITE_FORBIDDEN and cmd.params[0] == proto.SUB_WRITE_FORBIDDEN
        assert data.kind == proto.CONTAINER_DATA and data.code == proto.VENDOR_WRITE_FORBIDDEN
        address = cmd.params[1] | (cmd.params[2] << 32)
        length = cmd.params[3]
        assert length == len(data.payload)
        self.writes.append((address, bytes(data.payload)))
        if address in self.refuse_writes_at:
            return None, self._response(proto.PTP_OK, cmd.transaction_id,
                                        (0x201D, length, 0, 0, 0))
        if address not in self.drop_writes_at:
            self.poke(address, data.payload)
        if address == PADDING_PA and self.peek(TRIGGER_SLOT, 8) == _u64(STUB_RUN_VA):
            self._stub_ran()
        return None, self._response(proto.PTP_OK, cmd.transaction_id,
                                    (proto.PTP_OK, length, 0, 0, 0))

    def release_interface(self) -> None:
        self.released = True

    # -- what the one-shot stub does on the arming command ---------------------
    def _stub_ran(self) -> None:
        self.stub_ran = True
        self.poke(TRIGGER_SLOT, _u64(ORIGINAL_TARGET))
        self.poke(OG_CTRL_ADDR + 0x38, struct.pack("<I", REMAP_TABLE_MAGIC))
        self.poke(OG_CTRL_ADDR + 0x3C, struct.pack("<I", 1))
        self.poke(OG_CTRL_ADDR + 0x40, struct.pack("<I", self.fails))
        self.poke(L1_TABLE_PA + 8, _table(STOCK_L2))
        self.poke(STOCK_L2 + 5 * 8, _table(SPLIT_L3))
        self.poke(SPLIT_L3 + ((HOOK_VA >> 12) & 0x1FF) * 8,
                  _page(STAGING_PA) if not self.fails else _page(0xA07000000))

    def stock(self) -> None:
        """The RAM of a camera that runs stock C 2.00 and never saw the plan."""
        self.pages.clear()
        self.poke(TRIGGER_SLOT, _u64(ORIGINAL_TARGET))
        self.poke(MMU_CTX_ADDR + 0x10, struct.pack("<I", 192))


def _plan_dir(tmp_path: pathlib.Path) -> pathlib.Path:
    plan = Plan()
    plan.add("P0", MMU_CTX_ADDR + 0x10, struct.pack("<I", 128), "mmu-ctx-total-pages")
    plan.add("P0", MMU_CTX_ADDR + 0x14 + 16, b"\xff" * 8, "mmu-ctx-reserved-bits")
    plan.add("P1", 0xA06590000, bytes(range(256)) * 16, "new-l2-table")
    plan.add("P4", STAGING_PA, b"\x11" * 0x1000, "page-0x40aa7000")
    plan.add("P6", OG_CTRL_ADDR, b"\x22" * CTRL_BLOCK_LEN, "og-ctrl-block")
    plan.add("PD", PADDING_PA, bytes(0x2000), "cache-padding")
    plan.add("PD", PADDING_PA, bytes(0x2000), "cache-padding")
    plan.add("P7", TRIGGER_SLOT, _u64(STUB_RUN_VA), "trigger-pointer-to-stub")
    plan.add("P8", PADDING_PA, b"\x00", "arming-write")
    plan.layout = {
        "limit_page": 128,
        "remap_pairs": [{"va": hex(HOOK_VA), "pa": hex(STAGING_PA)}],
        "touched_blocks": {"5": [hex(HOOK_VA)]},
    }
    doc = plan_to_dict(plan)
    out = tmp_path / "plan"
    write_payloads(plan, out)
    (out / "plan.json").write_text(json.dumps(doc), encoding="utf-8")
    return out


def _approval(plan: send.LoadedPlan, stage: str) -> send.Approval:
    return send.Approval.from_flags(
        plan_sha256=plan.plan_sha256,
        approve_plan_sha256=plan.plan_sha256,
        stage=stage,
        phrase=send.APPROVAL_TEMPLATE.format(stage=stage, sha=plan.plan_sha256),
    )


def _run(camera: FakeCamera, plan: send.LoadedPlan, stage: str) -> dict:
    session = send.PlanSession(
        camera,
        steps=send.build_steps(plan, stage),
        approval=_approval(plan, stage),
        pre_padding_wait_s=0,
    )
    return session.run()


@pytest.fixture()
def loaded(tmp_path: pathlib.Path) -> send.LoadedPlan:
    return send.load_plan(_plan_dir(tmp_path))


def test_dry_run_prints_every_stage_without_a_transport(tmp_path: pathlib.Path, capsys) -> None:
    plan_dir = _plan_dir(tmp_path)
    assert send.main(["--plan-dir", str(plan_dir), "--stage", "all"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["mode"] == "dry-run" and report["camera_commands_sent"] == 0
    stages = {s["stage"]: s for s in report["stages"]}
    assert set(stages) == set(send.STAGES)
    assert stages["preconditions"]["write_packets"] == 0
    assert stages["probe"]["write_packets"] == 2 and stages["probe"]["write_bytes"] == 8
    assert stages["probe"]["writes_camera_ram"] is True
    assert stages["probe"]["read_commands"] == 8 and stages["probe"]["steps"] == 10
    assert stages["probe"]["probe_target"] == {
        "address": "0xa065cff00", "length": 4, "pattern_hex": "50524f42"}
    assert [span["purpose"] for span in stages["probe"]["write_spans"]] == [
        "probe-pattern", "probe-restore"]
    assert stages["inert"]["write_packets"] == 1 + 1 + 4 + 4 + 1 + 2 * 8  # 7 inert writes
    assert stages["inert"]["writes_camera_ram"] is True
    assert stages["trigger"]["write_packets"] == 2
    assert stages["post"]["write_packets"] == 0 and stages["post"]["approval_needed"] == ""
    assert stages["recover"]["write_packets"] == 2
    for stage in send.WRITE_STAGES:
        assert stages[stage]["approval_needed"] == send.APPROVAL_TEMPLATE.format(
            stage=stage, sha=stages[stage]["plan_sha256"])
    # No memory content in the dry-run output.
    assert "\\x11" not in json.dumps(report) and "payload" not in json.dumps(report)


def test_live_refuses_a_wrong_plan_hash_before_any_command(tmp_path: pathlib.Path, capsys) -> None:
    plan_dir = _plan_dir(tmp_path)
    plan = send.load_plan(plan_dir)
    phrase = send.APPROVAL_TEMPLATE.format(stage="inert", sha=plan.plan_sha256)
    rc = send.main(["--plan-dir", str(plan_dir), "--stage", "inert", "--live",
                    "--approve-plan-sha256", "0" * 64, "--approve-ram-write", phrase],
                   usb=object())  # a sentinel: the tool must not reach USB
    assert rc == 2
    report = json.loads(capsys.readouterr().out)
    assert report["result"] == "refused" and "plan hash" in report["error"]


def test_live_refuses_a_write_stage_without_the_phrase(tmp_path: pathlib.Path, capsys) -> None:
    plan_dir = _plan_dir(tmp_path)
    plan = send.load_plan(plan_dir)
    for stage, phrase in (("inert", None), ("inert", "approve ram write trigger " + plan.plan_sha256),
                          ("trigger", "yes"), ("recover", "")):
        rc = send.main(["--plan-dir", str(plan_dir), "--stage", stage, "--live",
                        "--approve-plan-sha256", plan.plan_sha256,
                        "--approve-ram-write", phrase], usb=object())
        assert rc == 2, (stage, phrase)
        assert "writes camera RAM" in json.loads(capsys.readouterr().out)["error"]


def test_live_refuses_stage_all(tmp_path: pathlib.Path, capsys) -> None:
    plan_dir = _plan_dir(tmp_path)
    plan = send.load_plan(plan_dir)
    rc = send.main(["--plan-dir", str(plan_dir), "--stage", "all", "--live",
                    "--approve-plan-sha256", plan.plan_sha256], usb=object())
    assert rc == 2
    assert "exactly one --stage" in json.loads(capsys.readouterr().out)["error"]


def test_the_read_tool_never_sees_the_write_form() -> None:
    import ast

    for name in ("zr_usb_live.py", "usb_service_protocol.py"):
        tree = ast.parse((REPO_ROOT / "tools" / name).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                assert not any("zr_usb_send_plan" in alias.name for alias in node.names)
            if isinstance(node, ast.ImportFrom):
                assert "zr_usb_send_plan" not in str(node.module)
    with pytest.raises(PermissionError):
        proto.encode_command(5, proto.VENDOR_WRITE_FORBIDDEN, (proto.SUB_WRITE_FORBIDDEN, 0, 0xA0, 8, 0))
    with pytest.raises(PermissionError):
        proto.encode_command(5, proto.VENDOR_CONTROL, (proto.SUB_WRITE_FORBIDDEN, 0, 0, 0, 0))


def test_wire_form_of_one_f033_packet() -> None:
    command = send.encode_write_command(7, 0xA06592000, 4)
    assert command == (
        proto.PTP_HEADER.pack(32, proto.CONTAINER_COMMAND, 0x94FE, 7)
        + struct.pack("<5I", 0xF033, 0x06592000, 0xA, 4, 0)  # address low, high
    )
    data = send.encode_data_container(7, b"\xc0\x03\x5f\xd6")
    assert data == proto.PTP_HEADER.pack(16, proto.CONTAINER_DATA, 0x94FE, 7) + b"\xc0\x03\x5f\xd6"
    with pytest.raises(send.SenderRefused):
        send.encode_write_command(7, 0x80001000, 4)  # the window alias is not normal
    with pytest.raises(send.SenderRefused):
        send.encode_write_command(7, 0x40AA7D00, 4)  # the deny set
    with pytest.raises(send.SenderRefused):
        send.encode_write_command(7, 0xA06592000, 1025)


def test_load_plan_refuses_damaged_or_illegal_plans(tmp_path: pathlib.Path) -> None:
    plan_dir = _plan_dir(tmp_path)
    good = send.load_plan(plan_dir)
    assert good.plan_sha256 == good.doc["plan_sha256"] == send.bound_hash(good.doc)

    # A damaged payload file.
    bad_dir = _plan_dir(tmp_path / "bad1")
    (bad_dir / "007-P7-0xa029de4f8-trigger-pointer-to-stub.bin").write_bytes(_u64(0x4085A600))
    with pytest.raises(send.PlanError):
        send.load_plan(bad_dir)

    # A changed plan hash.
    bad_dir = _plan_dir(tmp_path / "bad2")
    doc = json.loads((bad_dir / "plan.json").read_text(encoding="utf-8"))
    doc["plan_sha256"] = "0" * 64
    (bad_dir / "plan.json").write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(send.PlanError):
        send.load_plan(bad_dir)

    # A packet outside the normal ranges, with a matching hash.
    bad_dir = _plan_dir(tmp_path / "bad3")
    doc = json.loads((bad_dir / "plan.json").read_text(encoding="utf-8"))
    doc["packets"][0]["address"] = hex(0x80001000)
    doc["plan_sha256"] = send.bound_hash(doc)
    (bad_dir / "plan.json").write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(send.PlanError):
        send.load_plan(bad_dir)

    with pytest.raises(send.PlanError):
        send.load_plan(tmp_path / "missing")


def test_full_stage_sequence_passes_on_a_stock_camera(loaded: send.LoadedPlan) -> None:
    camera = FakeCamera()
    camera.stock()
    pre = _run(camera, loaded, "preconditions")
    assert pre["result"] == "pass" and pre["write_packets_sent"] == 0 and pre["read_commands_sent"] == 5

    inert = _run(camera, loaded, "inert")
    assert inert["result"] == "pass", inert
    assert inert["write_packets_sent"] == 27
    assert inert["write_bytes_sent"] == 4 + 8 + 4096 + 4096 + CTRL_BLOCK_LEN + 2 * 8192
    assert camera.peek(MMU_CTX_ADDR + 0x10, 4) == struct.pack("<I", 128)
    assert camera.peek(0xA06590000, 4096) == bytes(range(256)) * 16
    assert camera.peek(TRIGGER_SLOT, 8) == _u64(ORIGINAL_TARGET)  # not armed yet
    assert camera.stub_ran is False

    trig = _run(camera, loaded, "trigger")
    assert trig["result"] == "pass", trig
    assert trig["write_packets_sent"] == 2 and trig["write_bytes_sent"] == 9
    assert camera.stub_ran is True
    # The stub restored the slot: the camera is not armed any more.
    assert camera.peek(TRIGGER_SLOT, 8) == _u64(ORIGINAL_TARGET)

    post = _run(camera, loaded, "post")
    assert post["result"] == "pass", post
    assert post["write_packets_sent"] == 0
    # Every stage closed its own session.
    assert post["maintenance_session"] == proto.SessionOwnership.CLOSE_ACKNOWLEDGED.value
    assert post["standard_session"] == proto.SessionOwnership.CLOSE_ACKNOWLEDGED.value
    # The F001 and F002 pairs: one per stage.
    f001 = sum(1 for c in camera.commands if proto.decode_container(c).code == proto.VENDOR_CONTROL
               and proto.decode_container(c).params[0] == proto.SUB_OPEN_INTERNAL)
    f002 = sum(1 for c in camera.commands if proto.decode_container(c).code == proto.VENDOR_CONTROL
               and proto.decode_container(c).params[0] == proto.SUB_CLOSE_INTERNAL)
    assert f001 == f002 == 4
    assert camera.released is True


def test_precondition_failure_stops_before_any_write(loaded: send.LoadedPlan) -> None:
    camera = FakeCamera()
    camera.stock()
    camera.poke(TRIGGER_SLOT, _u64(0x4085A600))  # not the stock handler
    report = _run(camera, loaded, "preconditions")
    assert report["result"] == "fail" and "trigger-slot-is-stock" in report["error"]
    assert report["write_packets_sent"] == 0 and camera.writes == []
    assert "read-back differs" in report["error"]


def test_wrong_camera_version_stops_the_stage(loaded: send.LoadedPlan) -> None:
    camera = FakeCamera(version="V1.11")
    camera.stock()
    report = _run(camera, loaded, "inert")
    assert report["result"] == "fail" and "not 'ZR' 'V2.00'" in report["error"]
    assert report["write_packets_sent"] == 0 and camera.writes == []


def test_inert_reads_the_stock_state_before_the_first_write(loaded: send.LoadedPlan) -> None:
    first = send.build_steps(loaded, "inert")[:5]
    assert [step.name.split("@", 1)[0] for step in first] == [
        "trigger-slot-is-stock", "l1-entry-2-is-free", "pool-limit-is-stock",
        "reserved-pool-bits-are-free", "control-block-magic-is-absent"]
    assert all(step.kind == "read" for step in first)

    # A pool page of the plan is in use by the firmware: no write goes out.
    camera = FakeCamera()
    camera.stock()
    camera.poke(MMU_CTX_ADDR + 0x14 + 16, b"\x01\x00\x00\x00\x00\x00\x00\x00")
    report = _run(camera, loaded, "inert")
    assert report["result"] == "fail" and "reserved-pool-bits-are-free" in report["error"]
    assert camera.writes == [] and report["read_commands_sent"] == 4

    # An armed slot: no write goes out either.
    camera = FakeCamera()
    camera.stock()
    camera.poke(TRIGGER_SLOT, _u64(STUB_RUN_VA))
    report = _run(camera, loaded, "inert")
    assert report["result"] == "fail" and "trigger-slot-is-stock" in report["error"]
    assert camera.writes == [] and report["read_commands_sent"] == 1


def test_readback_mismatch_stops_the_inert_stage(loaded: send.LoadedPlan) -> None:
    camera = FakeCamera()
    camera.stock()
    # The new-l2-table write is the third span: its first read-back byte flips.
    camera.corrupt_readback_at = 0xA06590000
    report = _run(camera, loaded, "inert")
    assert report["result"] == "fail" and "readback:new-l2-table" in report["error"]
    # Nothing after the bad span was written: no control block, no padding.
    assert [hex(a) for a, _ in camera.writes] == [hex(MMU_CTX_ADDR + 0x10), hex(MMU_CTX_ADDR + 0x14 + 16)] * 1 + [
        hex(0xA06590000 + off) for off in (0, 0x400, 0x800, 0xC00)]
    assert all(a != OG_CTRL_ADDR for a, _ in camera.writes)
    assert report["maintenance_session"] == proto.SessionOwnership.CLOSE_ACKNOWLEDGED.value


def test_gate_refusal_stops_the_stage(loaded: send.LoadedPlan) -> None:
    camera = FakeCamera()
    camera.stock()
    camera.refuse_writes_at = {0xA06590000}
    report = _run(camera, loaded, "inert")
    assert report["result"] == "fail" and "refused the write" in report["error"]
    assert report["write_packets_sent"] == 2  # the two reserve writes before it


def test_trigger_needs_the_complete_inert_state(loaded: send.LoadedPlan) -> None:
    # The camera restarted between the stages: RAM is stock again.
    camera = FakeCamera()
    camera.stock()
    report = _run(camera, loaded, "trigger")
    assert report["result"] == "fail" and "verify:" in report["error"]
    assert camera.writes == []  # no trigger write without the window


def test_post_fails_on_a_failed_pair(loaded: send.LoadedPlan) -> None:
    camera = FakeCamera()
    camera.stock()
    camera.fails = 1
    assert _run(camera, loaded, "inert")["result"] == "pass"
    assert _run(camera, loaded, "trigger")["result"] == "pass"
    report = _run(camera, loaded, "post")
    assert report["result"] == "fail"
    assert report["error"].startswith("CheckFailed: stub-fails@")


def test_recover_writes_the_stock_handler_and_a_zero_control_block(loaded: send.LoadedPlan) -> None:
    camera = FakeCamera()
    camera.stock()
    camera.poke(TRIGGER_SLOT, _u64(STUB_RUN_VA))
    camera.poke(OG_CTRL_ADDR, b"\x22" * CTRL_BLOCK_LEN)
    report = _run(camera, loaded, "recover")
    assert report["result"] == "pass", report
    # The control block goes first: a lost session after the first write
    # leaves an inert plan, not an active one.
    assert camera.writes == [
        (OG_CTRL_ADDR, bytes(CTRL_BLOCK_LEN)),
        (TRIGGER_SLOT, _u64(ORIGINAL_TARGET)),
    ]


def test_a_write_step_needs_its_own_stage_approval(loaded: send.LoadedPlan) -> None:
    camera = FakeCamera()
    camera.stock()
    approval = send.Approval(plan_sha256=loaded.plan_sha256, stage="preconditions", live=True)
    session = send.PlanSession(
        camera, steps=send.build_steps(loaded, "inert"), approval=approval, pre_padding_wait_s=0
    )
    report = session.run()
    assert report["result"] == "fail" and "no approval covers this write" in report["error"]
    assert camera.writes == []
    dry = send.Approval(plan_sha256=loaded.plan_sha256, stage="inert", live=False)
    assert not dry.covers(send.build_steps(loaded, "inert")[0])


def test_read_steps_never_build_a_write(loaded: send.LoadedPlan) -> None:
    for stage in ("preconditions", "post"):
        assert all(step.kind == "read" for step in send.build_steps(loaded, stage))
    # The inert stage never carries the trigger or the arming write.
    names = [step.name for step in send.build_steps(loaded, "inert") if step.kind == "write"]
    assert not any(n.startswith(("trigger-pointer", "arming-write")) for n in names)


# -- the probe: the first F033 on a ZR ---------------------------------------
FF_FILL = b"\xff\xff\xff\xff"  # the uninitialized DRAM fill of pool page 191 (Step 1)


def _stock_camera(fill: bytes = FF_FILL) -> FakeCamera:
    camera = FakeCamera()
    camera.stock()
    camera.poke(send.PROBE_ADDRESS, fill)
    return camera


def test_probe_writes_the_pattern_and_puts_the_original_bytes_back(
    loaded: send.LoadedPlan,
) -> None:
    camera = _stock_camera(b"\xde\xad\xbe\xef")
    report = _run(camera, loaded, "probe")
    assert report["result"] == "pass", report
    assert report["write_packets_sent"] == 2 and report["write_bytes_sent"] == 8
    # 5 preconditions, then the original, the pattern, and the restore read-back.
    assert report["read_commands_sent"] == 8 and report["steps_done"] == 10
    assert camera.writes == [(0xA065CFF00, b"PROB"), (0xA065CFF00, b"\xde\xad\xbe\xef")]
    assert camera.peek(0xA065CFF00, 4) == b"\xde\xad\xbe\xef"
    probe = report["probe"]
    assert probe["address"] == "0xa065cff00" and probe["length"] == 4
    assert probe["after_write_matches_pattern"] is True
    assert probe["after_write_matches_original"] is False
    assert probe["after_restore_matches_original"] is True
    assert probe["pattern_may_be_in_ram"] is False
    assert probe["original_is_ff_fill"] is False
    assert probe["original_sha256"] == hashlib.sha256(b"\xde\xad\xbe\xef").hexdigest()
    # The report carries no memory content: not the original bytes.
    assert "deadbeef" not in json.dumps(report)
    # The session closed cleanly, and nothing else in the page changed.
    assert camera.peek(0xA065CF000, 0xF00) == bytes(0xF00)
    assert camera.peek(0xA065CFF04, 0xFFC - 4) == bytes(0xFFC - 4)
    assert report["maintenance_session"] == proto.SessionOwnership.CLOSE_ACKNOWLEDGED.value
    assert report["standard_session"] == proto.SessionOwnership.CLOSE_ACKNOWLEDGED.value


def test_probe_reports_the_dram_fill_without_printing_it(loaded: send.LoadedPlan) -> None:
    camera = _stock_camera()
    report = _run(camera, loaded, "probe")
    assert report["result"] == "pass", report
    assert camera.writes == [(0xA065CFF00, b"PROB"), (0xA065CFF00, FF_FILL)]
    assert camera.peek(0xA065CFF00, 4) == FF_FILL
    assert report["probe"]["original_is_ff_fill"] is True
    assert report["probe"]["pattern_may_be_in_ram"] is False


def test_probe_stops_without_a_restore_when_the_pattern_does_not_land(
    loaded: send.LoadedPlan,
) -> None:
    camera = _stock_camera()
    camera.drop_writes_at = {0xA065CFF00}  # the camera answers OK and writes nothing
    report = _run(camera, loaded, "probe")
    assert report["result"] == "fail"
    assert "readback:probe-pattern" in report["error"] and "No restore was sent" in report["error"]
    assert [data for _address, data in camera.writes] == [b"PROB"]
    probe = report["probe"]
    assert probe["after_write_matches_pattern"] is False
    assert probe["after_write_matches_original"] is True
    assert probe["after_restore_matches_original"] is None
    assert probe["pattern_may_be_in_ram"] is False
    assert report["write_packets_sent"] == 1


def test_probe_stops_when_the_camera_refuses_the_write(loaded: send.LoadedPlan) -> None:
    camera = _stock_camera()
    camera.refuse_writes_at = {0xA065CFF00}
    report = _run(camera, loaded, "probe")
    assert report["result"] == "fail" and "refused the write (0x201D)" in report["error"]
    assert report["write_packets_sent"] == 0  # the refusal does not count as a write
    assert [data for _address, data in camera.writes] == [b"PROB"]  # no restore on the wire
    assert report["probe"]["pattern_may_be_in_ram"] is False
    assert camera.peek(0xA065CFF00, 4) == FF_FILL


def test_probe_marks_the_pattern_when_the_restore_is_refused(loaded: send.LoadedPlan) -> None:
    camera = _stock_camera()
    original = camera.exchange_write

    def refuse_second(command_bytes: bytes, data_bytes: bytes):
        if len(camera.writes) == 1:
            camera.refuse_writes_at = {0xA065CFF00}
        return original(command_bytes, data_bytes)

    camera.exchange_write = refuse_second
    report = _run(camera, loaded, "probe")
    assert report["result"] == "fail" and "probe-restore" in report["error"]
    probe = report["probe"]
    assert probe["after_write_matches_pattern"] is True
    assert probe["after_restore_matches_original"] is None
    assert probe["pattern_may_be_in_ram"] is True  # the span holds "PROB" until power off
    assert camera.peek(0xA065CFF00, 4) == b"PROB"


def test_probe_needs_the_stock_state_and_sends_no_write_without_it(
    loaded: send.LoadedPlan,
) -> None:
    # An armed slot would fire the plan on the first write of the probe.
    camera = _stock_camera()
    camera.poke(TRIGGER_SLOT, _u64(STUB_RUN_VA))
    report = _run(camera, loaded, "probe")
    assert report["result"] == "fail" and "trigger-slot-is-stock" in report["error"]
    assert camera.writes == [] and report["write_packets_sent"] == 0
    assert report["read_commands_sent"] == 1  # the stage stopped at the first read

    # A reserved page: the plan is already in the camera.
    camera = _stock_camera()
    camera.poke(MMU_CTX_ADDR + 0x14 + 16, b"\xff" * 8)
    report = _run(camera, loaded, "probe")
    assert report["result"] == "fail" and "reserved-pool-bits-are-free" in report["error"]
    assert camera.writes == []


def test_probe_refuses_when_the_bytes_already_equal_the_pattern(
    loaded: send.LoadedPlan,
) -> None:
    # A probe run before stopped after its first write. The pattern is still in RAM.
    camera = _stock_camera(b"PROB")
    report = _run(camera, loaded, "probe")
    assert report["result"] == "fail" and "already equal the pattern" in report["error"]
    assert camera.writes == [] and report["write_packets_sent"] == 0
    assert report["probe"]["pattern_may_be_in_ram"] is True  # from the run before


def test_probe_target_is_one_cache_line_of_page_191_above_the_control_block() -> None:
    from tools.zr_ram_injector import CTRL_BLOCK_LEN, NORMAL_RANGES

    assert send.PROBE_ADDRESS == 0xA065CFF00
    assert send.PROBE_ADDRESS & ~0xFFF == OG_CTRL_ADDR == 0xA065CF000
    assert send.PROBE_OFFSET % 64 == 0 and send.PROBE_LENGTH == 4
    # Above the control block, and the span stays inside the page and inside one line.
    assert send.PROBE_OFFSET >= CTRL_BLOCK_LEN
    assert send.PROBE_OFFSET + send.PROBE_LENGTH <= 0x1000
    assert (send.PROBE_ADDRESS + send.PROBE_LENGTH - 1) & ~0x3F == send.PROBE_ADDRESS & ~0x3F
    # Both guards of the builder permit the span.
    send._check_packet(send.PROBE_ADDRESS, send.PROBE_LENGTH, "probe")
    assert span_is_denied(send.PROBE_ADDRESS, send.PROBE_ADDRESS + 3) is None
    assert span_in_window(send.PROBE_ADDRESS, send.PROBE_ADDRESS + 3, list(NORMAL_RANGES))
    # The pattern is neither fill pattern (all zero, all 0xFF) nor a plan magic.
    assert send.PROBE_PATTERN not in (bytes(4), FF_FILL)
    assert send.PROBE_PATTERN != struct.pack("<I", 0x4F473332)
    # The wire form: address low then high, length 4, then the 4 bytes.
    assert send.encode_write_command(9, send.PROBE_ADDRESS, 4) == (
        proto.PTP_HEADER.pack(32, proto.CONTAINER_COMMAND, proto.VENDOR_WRITE_FORBIDDEN, 9)
        + struct.pack("<5I", proto.SUB_WRITE_FORBIDDEN, 0x065CFF00, 0xA, 4, 0))


def test_probe_needs_its_own_approval_phrase(tmp_path: pathlib.Path, capsys) -> None:
    plan_dir = _plan_dir(tmp_path)
    plan = send.load_plan(plan_dir)
    base = ["--plan-dir", str(plan_dir), "--stage", "probe", "--live",
            "--approve-plan-sha256", plan.plan_sha256]
    camera = _stock_camera()
    for phrase in (None, "yes", send.APPROVAL_TEMPLATE.format(stage="inert", sha=plan.plan_sha256)):
        argv = base + ([] if phrase is None else ["--approve-ram-write", phrase])
        assert send.main(argv, transport=camera) == 2
        assert "writes camera RAM" in json.loads(capsys.readouterr().out)["error"]
    assert camera.writes == []

    phrase = send.APPROVAL_TEMPLATE.format(stage="probe", sha=plan.plan_sha256)
    assert send.main(base + ["--approve-ram-write", phrase], transport=camera) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["result"] == "pass" and report["stage"] == "probe"
    assert report["write_packets_sent"] == 2 and report["probe"]["pattern_may_be_in_ram"] is False
    assert camera.writes == [(0xA065CFF00, b"PROB"), (0xA065CFF00, FF_FILL)]


class _BridgeDevice:
    """Bulk endpoints in front of a FakeCamera. Each container out is answered at once."""

    def __init__(self, camera: FakeCamera) -> None:
        self.camera = camera
        self.queue: list[bytes] = []
        self.command: bytes | None = None
        self.awaiting_data = False
        self.out: list[bytes] = []

    def _push(self, data: bytes | None, response: bytes) -> None:
        if data is not None:
            self.queue.append(data)
        self.queue.append(response)

    def write(self, _ep: int, payload: bytes, _timeout: int) -> int:
        self.out.append(bytes(payload))
        if self.awaiting_data:
            self.awaiting_data = False
            self._push(*self.camera.exchange_write(self.command, bytes(payload)))
        else:
            self.command = bytes(payload)
            if proto.decode_container(self.command).code == proto.VENDOR_WRITE_FORBIDDEN:
                self.awaiting_data = True  # the data container follows
            else:
                self._push(*self.camera.exchange(self.command))
        return len(payload)

    def read(self, _ep: int, size: int, _timeout: int) -> bytes:
        if not self.queue:
            return b""
        piece = self.queue[0][:size]
        self.queue[0] = self.queue[0][size:]
        if not self.queue[0]:
            self.queue.pop(0)
        return piece


def test_probe_runs_through_the_cable_transport_class(loaded: send.LoadedPlan) -> None:
    """The complete stage over the bulk transport of the cable tool, byte for byte."""
    from tools import zr_usb_live as live

    camera = _stock_camera()
    device = _BridgeDevice(camera)
    holder: dict[str, object] = {}
    composed = send.live_transport_class(live.UsbPtpTransport)
    # A small read size makes the transport assemble each container from pieces.
    transport = composed(device=device, bulk_out=1, bulk_in=2, read_size=64, timeout_ms=1000,
                         releaser=lambda _d: None,
                         current_write=lambda: holder["session"].current_write()
                         if holder.get("session") else None)
    session = send.PlanSession(
        transport, steps=send.build_steps(loaded, "probe"), approval=_approval(loaded, "probe"),
        pre_padding_wait_s=0,
    )
    holder["session"] = session
    report = session.run()
    assert report["result"] == "pass", report
    assert report["write_packets_sent"] == 2 and report["read_commands_sent"] == 8

    out = device.out
    sent = [proto.decode_container(c) for c in out]
    writes = [i for i, c in enumerate(sent) if c.kind == proto.CONTAINER_COMMAND
              and c.code == proto.VENDOR_WRITE_FORBIDDEN]
    assert len(writes) == 2
    assert [(sent[i].params[1], sent[i].params[3]) for i in writes] == [
        (0x065CFF00, 4), (0x065CFF00, 4)]
    # Each write command is followed by its own data container with the same transaction id.
    data = [sent[i + 1] for i in writes]
    assert all(c.kind == proto.CONTAINER_DATA and c.code == proto.VENDOR_WRITE_FORBIDDEN for c in data)
    assert [bytes(c.payload) for c in data] == [b"PROB", FF_FILL]
    assert [sent[i].transaction_id for i in writes] == [c.transaction_id for c in data]
    # One read-back sits between the two pairs. The last container out closes the session.
    assert sent[writes[0] + 2].kind == proto.CONTAINER_COMMAND
    assert sent[writes[0] + 2].code == proto.VENDOR_READ
    assert sent[-1].kind == proto.CONTAINER_COMMAND and sent[-1].code == proto.CLOSE_SESSION
    assert device.queue == []  # the stage consumed every response
    assert camera.peek(0xA065CFF00, 4) == FF_FILL
    assert transport._device is None  # the interface handle is released
    assert report["maintenance_session"] == proto.SessionOwnership.CLOSE_ACKNOWLEDGED.value
    assert report["standard_session"] == proto.SessionOwnership.CLOSE_ACKNOWLEDGED.value


class _FakeBulkDevice:
    def __init__(self) -> None:
        self.out: list[bytes] = []
        self.inbox: list[bytes] = []

    def write(self, _ep: int, payload: bytes, _timeout: int) -> int:
        self.out.append(bytes(payload))
        return len(payload)

    def read(self, _ep: int, _size: int, _timeout: int) -> bytes:
        return self.inbox.pop(0) if self.inbox else b""


def _live_transport(camera: FakeCamera, current_write) -> tuple:
    from tools import zr_usb_live as live

    composed = send.live_transport_class(live.UsbPtpTransport)
    device = _FakeBulkDevice()
    # Feed the fake camera through the bulk endpoints.
    transport = composed(
        device=device, bulk_out=1, bulk_in=2, read_size=512, timeout_ms=1000,
        releaser=lambda _d: None, current_write=current_write,
    )
    return transport, device


def test_composed_transport_sends_only_the_approved_packet() -> None:
    from tools import zr_usb_live as live

    composed = send.live_transport_class(live.UsbPtpTransport)
    assert issubclass(composed, live.UsbPtpTransport)
    device = _FakeBulkDevice()
    holder: dict[str, object] = {}
    transport = composed(device=device, bulk_out=1, bulk_in=2, read_size=512, timeout_ms=1000,
                         releaser=lambda _d: None,
                         current_write=lambda: holder.get("pair"))
    assert device.out == []

    # A read command passes the stock guard and goes out.
    device.inbox.append(proto.PTP_HEADER.pack(12, proto.CONTAINER_RESPONSE, proto.GET_DEVICE_INFO, 0))
    transport.exchange(proto.encode_command(0, proto.GET_DEVICE_INFO, ()))
    assert device.out == [proto.encode_command(0, proto.GET_DEVICE_INFO, ())]

    # A write that is not the session's current packet is refused before the cable.
    command = send.encode_write_command(3, 0xA06592000, 4)
    data = send.encode_data_container(3, b"\xc0\x03\x5f\xd6")
    with pytest.raises(proto.TransportError):
        transport.exchange_write(command, data)
    assert len(device.out) == 1 and transport.usable is False

    # The session's exact packet goes out as command + data container.
    transport = composed(device=device, bulk_out=1, bulk_in=2, read_size=512, timeout_ms=1000,
                         releaser=lambda _d: None, current_write=lambda: (command, data))
    device.inbox.append(proto.PTP_HEADER.pack(32, proto.CONTAINER_RESPONSE, 0x94FE, 3)
                        + struct.pack("<5I", 0x2001, 4, 0, 0, 0))
    raw_data, raw_resp = transport.exchange_write(command, data)
    assert raw_data is None and proto.decode_container(raw_resp).params == (0x2001, 4, 0, 0, 0)
    assert device.out[-2:] == [command, data]

    # Other data with the right command is refused too.
    transport = composed(device=device, bulk_out=1, bulk_in=2, read_size=512, timeout_ms=1000,
                         releaser=lambda _d: None, current_write=lambda: (command, data))
    with pytest.raises(proto.TransportError):
        transport.exchange_write(command, send.encode_data_container(3, b"\x00\x00\x00\x00"))
    # And the read path still refuses a write command.
    with pytest.raises(proto.TransportError):
        transport.exchange(command)


def test_main_live_runs_the_stage_on_a_given_transport(tmp_path: pathlib.Path, capsys) -> None:
    plan_dir = _plan_dir(tmp_path)
    plan = send.load_plan(plan_dir)
    camera = FakeCamera()
    camera.stock()
    rc = send.main(["--plan-dir", str(plan_dir), "--stage", "preconditions", "--live",
                    "--approve-plan-sha256", plan.plan_sha256], transport=camera)
    assert rc == 0
    report = json.loads(capsys.readouterr().out)
    assert report["result"] == "pass" and report["write_packets_sent"] == 0
    assert camera.writes == []


def test_dry_run_report_lists_spans_in_send_order(loaded: send.LoadedPlan) -> None:
    report = send.dry_run_report(loaded, "recover")
    assert [span["purpose"] for span in report["write_spans"]] == [
        "recover-ctrl-zero",
        "recover-trigger-slot",
    ]


def test_inert_waits_once_before_the_first_padding_write(
    loaded: send.LoadedPlan, monkeypatch: pytest.MonkeyPatch
) -> None:
    steps = send.build_steps(loaded, "inert")
    before_padding = sum(
        1
        for step in steps
        if step.kind == "write" and not step.name.startswith(f"{send.PADDING_PURPOSE}@")
    )
    assert before_padding > 0
    camera = FakeCamera()
    camera.stock()
    seen: list[int] = []
    monkeypatch.setattr(send.time, "sleep", lambda seconds: seen.append((len(camera.writes), seconds)))
    session = send.PlanSession(
        camera, steps=steps, approval=_approval(loaded, "inert"), pre_padding_wait_s=2.0
    )
    report = session.run()
    assert report["result"] == "pass", report
    # One wait, after every plan write and before the first padding packet.
    assert seen == [(before_padding, 2.0)]
    assert report["pre_padding_wait_done"] is True


class _NoCameraUsb:
    """A ``usb`` module double without a Nikon device. It can only enumerate."""

    class core:  # a stand-in for ``usb.core``
        @staticmethod
        def find(find_all: bool, idVendor: int):  # noqa: A002
            return iter(())


def test_open_transport_with_wait_retries_the_claim_and_sends_nothing(monkeypatch) -> None:
    calls: list[dict] = []
    sentinel = object()

    def opener(usb, **kwargs):
        calls.append(kwargs)
        if len(calls) < 3:
            raise proto.TransportError("cannot claim the camera interface")
        return sentinel

    sleeps: list[float] = []
    monkeypatch.setattr(send.time, "sleep", sleeps.append)
    got = send.open_transport_with_wait(opener, object(), wait_s=30.0, product_id=0x0458)
    assert got is sentinel
    # Every attempt is one claim with the same arguments. Nothing else runs.
    assert len(calls) == 3 and calls[0] == {"product_id": 0x0458}
    assert sleeps == [send.CLAIM_RETRY_S, send.CLAIM_RETRY_S]


def test_open_transport_with_wait_gives_up_when_the_time_is_over(monkeypatch) -> None:
    calls: list[int] = []
    clock = iter(range(0, 100))  # each call to monotonic is one second later

    def opener(usb, **kwargs):
        calls.append(1)
        raise proto.TransportError("cannot claim the camera interface")

    monkeypatch.setattr(send.time, "monotonic", lambda: float(next(clock)))
    sleeps: list[float] = []
    monkeypatch.setattr(send.time, "sleep", sleeps.append)
    with pytest.raises(proto.TransportError):
        send.open_transport_with_wait(opener, object(), wait_s=2.0)
    # The deadline is t=2. The first failure retries, the second ends the wait.
    assert len(calls) == 2
    assert sleeps == [send.CLAIM_RETRY_S]


def test_main_live_reports_a_failed_claim_as_a_refusal(tmp_path: pathlib.Path, capsys) -> None:
    plan_dir = _plan_dir(tmp_path)
    plan = send.load_plan(plan_dir)
    rc = send.main(
        ["--plan-dir", str(plan_dir), "--stage", "preconditions", "--live",
         "--approve-plan-sha256", plan.plan_sha256, "--product-id", "0x0458",
         "--wait-for-camera", "0"],
        usb=_NoCameraUsb(),
    )
    assert rc == 2
    report = json.loads(capsys.readouterr().out)
    assert report["result"] == "refused"
    assert report["camera_commands_sent"] == 0
    assert "no Nikon PTP camera" in report["error"]


class _ReplugUsb:
    """A ``usb`` module double. The camera answers ``present`` until ``present`` is False."""

    def __init__(self, present: bool) -> None:
        self.present = present
        self.finds = 0

    class core:  # a stand-in for ``usb.core``
        pass


def test_wait_for_replug_sees_the_camera_leave_and_claims_nothing(monkeypatch) -> None:
    usb = _ReplugUsb(present=True)

    def find_devices(usb):
        usb.finds += 1
        return [{"product_id": 0x0458}] if usb.present else []

    sleeps: list[float] = []
    checked: list[int] = []

    def sleep_then_unplug(seconds: float) -> None:
        sleeps.append(seconds)
        checked.append(usb.finds)
        usb.present = False  # the owner pulls the cable

    monkeypatch.setattr(send.time, "sleep", sleep_then_unplug)
    assert send.wait_for_replug(find_devices, usb, wait_s=30.0, product_id=0x0458) is True
    # It polls the bus only: one enumeration (present), then one more that sees nothing.
    assert usb.finds == 2 and checked == [1] and sleeps == [send.CLAIM_RETRY_S]
    # The camera is absent from the start: no wait at all.
    assert send.wait_for_replug(find_devices, usb, wait_s=30.0) is True
    assert usb.finds == 3 and sleeps == [send.CLAIM_RETRY_S]


def test_wait_for_replug_gives_up_when_the_camera_stays(monkeypatch) -> None:
    usb = _ReplugUsb(present=True)
    clock = iter(range(0, 100))  # each call to monotonic is one second later
    monkeypatch.setattr(send.time, "monotonic", lambda: float(next(clock)))
    sleeps: list[float] = []
    monkeypatch.setattr(send.time, "sleep", sleeps.append)
    find_devices = lambda usb: [{"product_id": 0x0458}]
    assert send.wait_for_replug(find_devices, usb, wait_s=5.0, product_id=0x0458) is False
    # Four waits, then the fifth poll gives up at the deadline.
    assert sleeps == [send.CLAIM_RETRY_S] * 4
    # A zero wait gives up at once when the camera is there, and passes when it is not.
    assert send.wait_for_replug(find_devices, usb, wait_s=0.0, product_id=0x0458) is False
    assert send.wait_for_replug(lambda _usb: [], usb, wait_s=0.0, product_id=0x0458) is True
    # Another product ID on the bus does not count as the camera.
    assert send.wait_for_replug(find_devices, usb, wait_s=0.0, product_id=0x04B0) is True
    assert sleeps == [send.CLAIM_RETRY_S] * 4


def test_main_live_waits_for_the_replug_before_the_claim(monkeypatch, capsys, tmp_path) -> None:
    from tools import zr_usb_live as live

    camera = _stock_camera()
    events: list[str] = []
    polls = iter(([{"product_id": 0x0458}], [], [], []))  # present, then gone (cable out)

    def find_devices(_usb):
        events.append("find")
        return next(polls, [])

    def open_transport(_usb, **_kwargs):
        events.append("claim")
        return camera

    monkeypatch.setattr(live, "find_nikon_devices", find_devices)
    monkeypatch.setattr(live, "open_nikon_transport", open_transport)
    monkeypatch.setattr(live, "_load_usb", lambda: object())
    monkeypatch.setattr(send.time, "sleep", lambda seconds: events.append("sleep"))
    plan_dir = _plan_dir(tmp_path / "plan")
    plan = send.load_plan(plan_dir)
    phrase = send.APPROVAL_TEMPLATE.format(stage="probe", sha=plan.plan_sha256)
    base = ["--plan-dir", str(plan_dir), "--stage", "probe", "--live", "--wait-for-replug",
            "--approve-plan-sha256", plan.plan_sha256, "--approve-ram-write", phrase]
    rc = send.main(base + ["--wait-for-camera", "30"])
    report = json.loads(capsys.readouterr().out)
    assert rc == 0 and report["result"] == "pass" and report["write_packets_sent"] == 2
    # Bus polls only until the camera is gone. Then one claim, then the stage.
    assert events == ["find", "sleep", "find", "claim"]

    # The camera stays on the cable: a refusal before the claim, with 0 commands.
    events.clear()

    def find_stuck(_usb):
        events.append("find")
        return [{"product_id": 0x0458}]  # always present

    monkeypatch.setattr(live, "find_nikon_devices", find_stuck)
    clock = iter(range(0, 1000))  # each call to monotonic is one second later
    monkeypatch.setattr(send.time, "monotonic", lambda: float(next(clock)))
    rc = send.main(base + ["--wait-for-camera", "3"])
    out = json.loads(capsys.readouterr().out)
    assert rc == 2 and out["result"] == "refused" and out["camera_commands_sent"] == 0
    assert "no cable replug" in out["error"]
    assert "claim" not in events and events.count("find") == 3  # 3 seconds of polls


# -- the counters: one read of the control block ----------------------------


def _control_block(
    *,
    magic_ok: bool = True,
    counters: tuple[int, ...] = (0,) * 14,
    safe_mode: int = 0,
    done: int = 1,
    calls: int = 2,
    fails: int = 0,
    mask: int = 0xE,
) -> bytes:
    """A control block of the cave: 21 words. The first 11 hit counters are one array;
    the last 3 come after `hook_enable`."""
    assert len(counters) == 14
    magic = send.OG_CTRL_MAGIC if magic_ok else 0
    magic_inv = send.OG_CTRL_MAGIC_INV if magic_ok else 0
    return struct.pack(
        "<21I", magic, magic_inv, safe_mode, *counters[:11], done, calls, fails, mask, *counters[11:]
    )


def test_the_counter_names_and_the_magic_are_those_of_the_cave() -> None:
    from tools import zr_opengate_patch

    assert send.OG_COUNTER_NAMES == tuple(
        name.removeprefix("hit_counter_") for name in zr_opengate_patch.CTRL_COUNTER_NAMES
    )
    # Each counter is the word of the control block that the cave counts into.
    assert send.OG_COUNTER_WORDS == {
        name.removeprefix("hit_counter_"): offs // 4
        for name, offs in zr_opengate_patch.CTRL_COUNTER_OFFS.items()
    }
    assert send.OG_CTRL_MAGIC == zr_opengate_patch.OG_CTRL_MAGIC
    assert send.OG_CTRL_MAGIC_INV == zr_opengate_patch.OG_CTRL_MAGIC_INV
    # The emulator tool reads the same words under the names of the cave.
    from tools import zr_b5_live_hooks

    assert zr_b5_live_hooks.CTRL_COUNTER_WORDS == {
        name: offs // 4 for name, offs in zr_opengate_patch.CTRL_COUNTER_OFFS.items()
    }
    assert send.OG_COUNTER_WORDS["af"] == send.CTRL_BLOCK_LEN // 4 - 1
    assert zr_b5_live_hooks.ALL_HOOK_MASK == zr_opengate_patch.ALL_HOOK_MASK


def test_counters_is_one_read_and_sends_no_write(loaded: send.LoadedPlan) -> None:
    steps = send.build_steps(loaded, "counters")
    assert [(s.kind, s.name, hex(s.address), s.length, s.rule) for s in steps] == [
        ("read", "og-ctrl-block", hex(OG_CTRL_ADDR), CTRL_BLOCK_LEN, "og-ctrl")
    ]
    report = send.dry_run_report(loaded, "counters")
    assert report["writes_camera_ram"] is False
    assert report["write_packets"] == 0 and report["write_bytes"] == 0
    assert report["read_commands"] == 1 and report["approval_needed"] == ""
    assert report["og_ctrl"]["length"] == CTRL_BLOCK_LEN


def test_counters_decodes_the_block_into_values_and_counts(loaded: send.LoadedPlan) -> None:
    camera = FakeCamera()
    counters = (38, 17, 0, 86, 280, 0, 0, 0, 0, 0, 0, 5, 7, 9)
    camera.poke(OG_CTRL_ADDR, _control_block(counters=counters, mask=0xE))
    report = _run(camera, loaded, "counters")
    assert report["result"] == "pass" and report["error"] == "", report
    assert report["write_packets_sent"] == 0 and report["read_commands_sent"] == 1
    assert camera.writes == [] and camera.reads == [(OG_CTRL_ADDR, CTRL_BLOCK_LEN)]
    assert report["og_ctrl"] == {
        "address": hex(OG_CTRL_ADDR),
        "length": CTRL_BLOCK_LEN,
        "magic_ok": True,
        "safe_mode": 0,
        "hit_counters": dict(zip(send.OG_COUNTER_NAMES, counters)),
        "hit_counters_total": 38 + 17 + 86 + 280 + 5 + 7 + 9,
        "stub_done": 1,
        "stub_calls": 2,
        "stub_fails": 0,
        "hook_enable": "0xe",
    }
    # The report holds values and counts. It holds no memory content.
    text = json.dumps(report, default=str)
    assert _control_block(counters=counters, mask=0xE).hex() not in text


def test_counters_decodes_a_short_block_of_the_layout_before_design_m() -> None:
    """The decoder also takes a block of 72 B (the layout before 2026-12-06). The 3
    counters after the mask word are then None. The other 11 are there."""

    class _Hollow:
        report = {"og_ctrl": {}}
        _apply_og_ctrl_rule = send.PlanSession._apply_og_ctrl_rule

    hollow = _Hollow()
    counters = (38, 17, 0, 86, 280, 0, 0, 0, 0, 0, 0)
    full = counters + (0, 0, 0)
    hollow._apply_og_ctrl_rule(_control_block(counters=full, mask=0xE)[:72])
    assert hollow.report["og_ctrl"] == {
        "magic_ok": True,
        "safe_mode": 0,
        "hit_counters": {
            **dict(zip(send.OG_COUNTER_NAMES[:11], counters)),
            "mode": None,
            "plan_block": None,
            "af": None,
        },
        "hit_counters_total": 38 + 17 + 86 + 280,
        "stub_done": 1,
        "stub_calls": 2,
        "stub_fails": 0,
        "hook_enable": "0xe",
    }
    # A block of 68 B (before the mask word existed) has no mask.
    hollow.report = {"og_ctrl": {}}
    hollow._apply_og_ctrl_rule(_control_block(counters=full)[:68])
    assert hollow.report["og_ctrl"]["hook_enable"] is None
    assert hollow.report["og_ctrl"]["hit_counters"]["plan"] == 86


def test_counters_on_a_stock_camera_says_that_the_block_is_absent(loaded: send.LoadedPlan) -> None:
    camera = FakeCamera()
    camera.stock()
    report = _run(camera, loaded, "counters")
    assert report["result"] == "pass" and report["error"] == "", report
    # A power off clears the plan. Then the page has no magic: the values mean nothing.
    assert report["og_ctrl"]["magic_ok"] is False
    assert report["write_packets_sent"] == 0 and camera.writes == []
