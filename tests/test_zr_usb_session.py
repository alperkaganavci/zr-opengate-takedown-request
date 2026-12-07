"""Tests for the session tool: several approved steps on one cable connection. No real USB, no camera."""
from __future__ import annotations

import contextlib
import io
import json
from pathlib import Path

import pytest

from tests import test_zr_usb_live as live_test
from tests import test_zr_usb_send_plan as send_test
from tests.test_zr_thread_table import build_memory
from tools import usb_service_protocol as proto
from tools import zr_ram_injector as injector
from tools import zr_usb_live as live
from tools import zr_usb_send_plan as send
from tools import zr_usb_session as session


class NoUsb:
    """A `usb` module double that fails on each use."""

    def __getattr__(self, name: str) -> object:
        raise AssertionError(f"USB was used: {name}")


class StaleAfterFirstSession(proto.MockPtpTransport):
    """The camera answers 0x201E to the OpenSession of each session after the first."""

    def __init__(self, **options: object) -> None:
        super().__init__(**options)  # type: ignore[arg-type]
        self.sessions = 0

    def exchange(self, command_bytes: bytes) -> tuple[bytes | None, bytes]:
        if proto.decode_container(command_bytes).code == proto.OPEN_SESSION:
            self.sessions += 1
            self.open_session_code = proto.PTP_OK if self.sessions == 1 else proto.PTP_SESSION_ALREADY_OPEN
        return super().exchange(command_bytes)


class ScriptedUsb(live_test.FakeUsb):
    """The USB double with a script for the list of the devices. It touches no hardware.

    `script` has one letter for each list: `+` the camera is there, `-` the camera left
    USB, `!` the list fails. After the script: `after` (`+`). `busy_after_claims`: each
    claim after that many good claims fails with "Resource busy".
    """

    def __init__(
        self, camera: live_test.FakeCamera, script: str = "", *, busy_after_claims: int | None = None
    ) -> None:
        super().__init__([camera])
        self.script = list(script)
        self.after = "+"
        self.finds = ""
        self.busy_after_claims = busy_after_claims
        self.good_claims = 0

    def _find(self, find_all: bool = False, idVendor: int | None = None, **_: object):
        letter = self.script.pop(0) if self.script else self.after
        self.finds += letter
        if letter == "!":
            self.calls.append(("find", idVendor))
            raise proto.TransportError("USB enumeration failed: injected")
        if letter == "-":
            self.calls.append(("find", idVendor))
            return []
        return super()._find(find_all=find_all, idVendor=idVendor)

    def _claim(self, device: live_test.FakeCamera, number: int) -> None:
        self.calls.append(("claim", number))
        if self.busy_after_claims is not None and self.busy_after_claims <= self.good_claims:
            raise RuntimeError("Resource busy")
        self.good_claims += 1
        device.claimed = True


class CableCamera(live_test.FakeCamera):
    """The USB packets of the read tests, in front of the write-capable camera of the sender tests.

    So one fake camera answers the thread reads (F032) and the write stages (F033).
    """

    def __init__(self, inner: send_test.FakeCamera) -> None:
        super().__init__(camera_mock=inner)  # type: ignore[arg-type]
        self.inner = inner
        self.command: bytes | None = None
        self.awaiting_data = False

    def write(self, endpoint: int, data: bytes, timeout: int | None = None) -> int:
        if not self.claimed:
            raise RuntimeError("interface not claimed")
        payload = bytes(data)
        self.written.append((endpoint, payload))
        if self.awaiting_data:  # the data container of the write command before it
            self.awaiting_data = False
            answer = self.inner.exchange_write(self.command, payload)
        else:
            self.command = payload
            if proto.decode_container(payload).code == proto.VENDOR_WRITE_FORBIDDEN:
                self.awaiting_data = True
                return len(payload)
            answer = self.inner.exchange(payload)
        for container in answer:
            if container is not None:
                self.pending.extend(container)
        return len(payload)


def _poke(camera: send_test.FakeCamera, address: int, data: bytes) -> None:
    """`poke` of the sender camera stops at the end of a 4 KiB page. Split there."""
    while data:
        room = 0x1000 - (address & 0xFFF)
        piece, data = data[:room], data[room:]
        camera.poke(address, piece)
        address += len(piece)


def _read_camera(**options: object) -> tuple[live_test.FakeCamera, ScriptedUsb]:
    """A camera with the synthetic kernel tables of the thread tests."""
    camera = live_test.FakeCamera(
        camera_mock=proto.MockPtpTransport(
            device_info_payload=live_test._build_synthetic_device_info(),
            memory_regions=dict(build_memory().spans),
            **options,
        )
    )
    return camera, ScriptedUsb(camera)


def _run(argv: list[str], **kwargs: object) -> tuple[int, dict, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = session.main(argv, **kwargs)  # type: ignore[arg-type]
    return code, json.loads(out.getvalue()), err.getvalue()


def _steps_argv(specs: list[str]) -> list[str]:
    argv: list[str] = []
    for spec in specs:
        argv += ["--step", spec]
    return argv


def _dry(specs: list[str], *more: str) -> list[dict]:
    code, report, _err = _run(_steps_argv(specs) + list(more))
    assert code == 0, report
    assert report["camera_commands_sent"] == 0
    return report["steps"]


def _live(gate: Path, specs: list[str], *more: str) -> list[str]:
    return _steps_argv(specs) + ["--live", "--gate-dir", str(gate), "--stack-bytes", "64", *more]


def _operator(steps: list[dict], gate: Path, *, all_at_once: bool = False):
    """A `sleep` double that releases each step at its poll, in order. The owner said yes.

    `all_at_once`: every approval file is written at the first poll. So a step that does
    not run was stopped by the tool, and not by a missing approval.
    """
    waiting = iter(steps)

    def sleep(seconds: float) -> None:
        step = next(waiting, None)
        if step is None:
            return
        batch = list(waiting) if all_at_once else []
        for item in [step, *batch]:
            (gate / item["file"]).write_text(item["phrase"] + "\n", encoding="utf-8")

    return sleep


def _release(gate: Path, number: int, reply: str) -> tuple[int, dict]:
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = session.main(
            ["--gate-dir", str(gate), "--release", str(number), "--reply", reply], usb=NoUsb()
        )
    return code, json.loads(out.getvalue())


def _ticking_clock(step: float = 1.0):
    """A `clock` double that goes one step ahead at each call. No real time passes."""
    now = [0.0]

    def clock() -> float:
        now[0] += step
        return now[0]

    return clock


def _sent(device: live_test.FakeCamera) -> list[proto.PtpContainer]:
    return [proto.decode_container(raw) for _endpoint, raw in device.written]


def _count(commands: list[proto.PtpContainer], opcode: int, subcommand: int | None = None) -> int:
    return sum(
        1
        for command in commands
        if command.code == opcode  # a data container has the same opcode and no params
        and (subcommand is None or (command.params and command.params[0] == subcommand))
    )


# Autouse: a capture of a camera session in the real `captures/` folder (for example
# `threads-stock-photo.bin`, 2026-12-05) must not make a test fail. The tool refuses a capture
# output that exists.
@pytest.fixture(autouse=True)
def captures(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "captures"
    root.mkdir()
    monkeypatch.setattr(live, "CAPTURES_DIR", root)
    return root


@pytest.fixture()
def gate(tmp_path: Path) -> Path:
    folder = tmp_path / "gate"
    folder.mkdir()
    return folder


# -- dry-run and refusals before the cable -------------------------------------


def test_dry_run_lists_each_step_with_its_approval_file_and_phrase(tmp_path: Path) -> None:
    plan_dir = send_test._plan_dir(tmp_path)
    sha = send.load_plan(plan_dir).plan_sha256
    steps = _dry(
        ["threads:stock-photo", "threads:stock-video", "inert", "trigger", "threads:frozen-video"],
        "--plan-dir",
        str(plan_dir),
    )
    assert [step["file"] for step in steps] == [
        "1-threads-stock-photo.approval",
        "2-threads-stock-video.approval",
        "3-inert.approval",
        "4-trigger.approval",
        "5-threads-frozen-video.approval",
    ]
    assert [step["phrase"] for step in steps] == [
        "approve the stock photo thread read",
        "approve the stock video thread read",
        f"approve ram write inert {sha}",
        f"approve ram write trigger {sha}",
        "approve the frozen video thread read",
    ]
    assert steps[0]["sends"] == "memory reads only"
    assert steps[0]["capture"].endswith("captures/threads-stock-photo.bin")
    assert steps[2]["sends"] == "RAM writes: the stage inert of the sender"
    assert steps[2]["plan"]["stage"] == "inert" and steps[2]["plan"]["writes_camera_ram"] is True
    assert steps[2]["plan"]["approval_needed"] == steps[2]["phrase"]


def test_a_dry_run_refuses_a_write_step_without_the_plan() -> None:
    code, report, _err = _run(_steps_argv(["threads:a", "inert"]))
    assert code == 2 and report["result"] == "refused"
    assert "writes camera RAM" in report["error"]


def test_a_gate_folder_of_an_earlier_session_is_refused_before_the_cable(
    captures: Path, gate: Path
) -> None:
    _camera, usb = _read_camera()
    (gate / "1-threads-a.approval").write_text("approve the a thread read\n", encoding="utf-8")
    code, report, _err = _run(_live(gate, ["threads:a"]), usb=usb)
    assert code == 2 and report["result"] == "refused"
    assert "approval files" in report["error"]
    (gate / "1-threads-a.approval").unlink()
    (gate / session.STEPS_FILE).write_text("{}", encoding="utf-8")
    code, report, _err = _run(_live(gate, ["threads:a"]), usb=usb)
    assert code == 2 and session.STEPS_FILE in report["error"]
    assert usb.calls == []


def test_bad_arguments_are_refused_before_the_cable(captures: Path, gate: Path, tmp_path: Path) -> None:
    _camera, usb = _read_camera()
    plan_dir = send_test._plan_dir(tmp_path / "plan-base")
    sha = send.load_plan(plan_dir).plan_sha256
    cases = [
        (_live(gate, ["inert", "trigger"]), "needs --plan-dir"),
        (_live(gate, ["threads:same", "threads:same"]), "two times"),
        (_live(gate, ["recover"]), "unknown step"),
        (_live(gate, ["threads:a!"]), "needs a label"),
        (_live(gate, ["inert:x"], "--plan-dir", str(plan_dir)), "takes no label"),
        (_live(gate, ["inert"], "--plan-dir", str(plan_dir)), "needs --approve-plan-sha256"),
        (
            _live(gate, ["inert"], "--plan-dir", str(plan_dir), "--approve-plan-sha256", "f" * 64),
            "does not match",
        ),
        (_live(gate, ["threads:a"], "--approve-plan-sha256", sha), "needs --plan-dir"),
        (_steps_argv(["threads:a"]) + ["--live"], "needs --gate-dir"),
        (_live(gate, ["threads:a"], "--stack-bytes", "8"), "stack bytes"),
    ]
    for argv, message in cases:
        code, report, _err = _run(argv, usb=usb)
        assert code == 2, (argv, report)
        assert report["result"] == "refused" and report["camera_commands_sent"] == 0
        assert message in report["error"], (argv, report)
    assert usb.calls == []


def test_wait_mode_gives_up_without_a_claim_and_without_a_command(captures: Path, gate: Path) -> None:
    camera, usb = _read_camera()
    usb.script = list("-")
    code, report, _err = _run(_live(gate, ["threads:a"], "--wait-for-camera", "0"), usb=usb)
    assert code == 2 and report["result"] == "refused"
    assert "no Nikon PTP camera" in report["error"]
    assert usb.calls == [("find", 0x04B0)] and camera.written == []
    assert (gate / session.STEPS_FILE).is_file()  # the session wrote its list before the claim


# -- thread reads on one cable connection --------------------------------------


def test_two_thread_reads_run_on_one_cable_connection(captures: Path, gate: Path) -> None:
    camera, usb = _read_camera()
    specs = ["threads:stock-photo", "threads:stock-video"]
    code, report, err = _run(_live(gate, specs), usb=usb, sleep=_operator(_dry(specs), gate))
    assert code == 0, (report, err)
    assert report["result"] == "pass" and report["error"] == "" and report["steps_run"] == 2
    assert [step["thread_count"] for step in report["steps"]] == [7, 7]
    assert [step["label"] for step in report["steps"]] == ["stock-photo", "stock-video"]
    assert camera.released == 1  # one release, at the end of the chain
    assert usb.calls.count(("claim", 0)) == 1  # one claim, at the start
    commands = _sent(camera)
    assert _count(commands, proto.VENDOR_CONTROL, proto.SUB_OPEN_INTERNAL) == 2  # one session per step
    assert _count(commands, proto.VENDOR_CONTROL, proto.SUB_CLOSE_INTERNAL) == 2
    assert {command.code for command in commands} <= live_test.READ_ONLY_WIRE_OPCODES
    assert all(step["maintenance_session"] == "close_acknowledged" for step in report["steps"])
    assert sorted(path.name for path in captures.glob("threads-*.bin")) == [
        "threads-stock-photo.bin",
        "threads-stock-video.bin",
    ]
    assert (gate / "1-threads-stock-photo.report.json").is_file()
    assert (gate / "2-threads-stock-video.report.json").is_file()


def test_the_helper_releases_each_step_of_a_running_session(captures: Path, gate: Path) -> None:
    camera, usb = _read_camera()
    specs = ["threads:a", "threads:b"]
    steps = _dry(specs)
    polls: list[int] = []

    def operator(seconds: float) -> None:
        polls.append(len(camera.written))
        if len(polls) == 1:
            code, out = _release(gate, 1, steps[0]["phrase"])
            assert code == 0 and out["result"] == "released"
        if len(polls) == 3:
            code, _out = _release(gate, 2, "approve the b read")  # not the exact phrase: no file
            assert code == 2
            code, _out = _release(gate, 2, steps[1]["phrase"])
            assert code == 0

    code, report, err = _run(_live(gate, specs), usb=usb, sleep=operator)
    assert code == 0, (report, err)
    assert report["result"] == "pass"
    assert polls[0] == 0 and polls[1] == polls[2] > 0  # nothing before the approval, then step 1
    assert camera.released == 1
    assert sorted(path.name for path in gate.iterdir()) == [
        "1-threads-a.approval",
        "1-threads-a.report.json",
        "2-threads-b.approval",
        "2-threads-b.report.json",
        "steps.json",
    ]


def test_a_step_sends_nothing_until_its_approval_file_is_there(captures: Path, gate: Path) -> None:
    camera, usb = _read_camera()
    [step] = _dry(["threads:a"])
    polls: list[int] = []

    def operator(seconds: float) -> None:
        polls.append(len(camera.written))
        if len(polls) == 3:  # the owner replies on the third poll
            (gate / step["file"]).write_text(step["phrase"] + "\n", encoding="utf-8")

    code, report, err = _run(_live(gate, ["threads:a"]), usb=usb, sleep=operator)
    assert code == 0 and report["result"] == "pass", (report, err)
    assert polls == [0, 0, 0]  # nothing on the cable while the approval is missing
    assert "wait for 1-threads-a.approval" in err


def test_a_wrong_phrase_does_not_release_the_step_and_keeps_the_cable(
    captures: Path, gate: Path
) -> None:
    camera, usb = _read_camera()
    [step] = _dry(["threads:a"])
    target = gate / step["file"]
    polls: list[int] = []

    def operator(seconds: float) -> None:
        polls.append(len(camera.written))
        if len(polls) == 1:
            target.write_text("approve the photo read\n", encoding="utf-8")  # a wrong phrase
        else:
            target.write_text(step["phrase"] + "\n", encoding="utf-8")  # the operator corrects the file

    code, report, err = _run(_live(gate, ["threads:a"]), usb=usb, sleep=operator)
    assert code == 0 and report["result"] == "pass", (report, err)
    assert polls == [0, 0]  # the wrong phrase sent nothing
    assert "does not hold the exact phrase" in err
    assert camera.released == 1


def test_a_wrong_phrase_to_the_time_limit_stops_the_session(captures: Path, gate: Path) -> None:
    camera, usb = _read_camera()
    [step] = _dry(["threads:a"])
    target = gate / step["file"]
    calls: list[float] = []

    def operator(seconds: float) -> None:
        calls.append(seconds)
        target.write_text("approve the photo read\n", encoding="utf-8")  # nobody corrects the file

    code, report, err = _run(
        _live(gate, ["threads:a"], "--session-timeout", "3"), usb=usb, sleep=operator, clock=_ticking_clock()
    )
    assert code == 1 and report["result"] == "stopped"
    assert "time limit" in report["error"] and "does not hold the exact phrase" in report["error"]
    assert len(calls) >= 2 and "does not hold the exact phrase" in err  # reported, then the limit
    assert camera.written == [] and camera.released == 1


def test_the_time_limit_stops_the_wait(captures: Path, gate: Path) -> None:
    camera, usb = _read_camera()
    _dry(["threads:a"])
    calls: list[float] = []
    code, report, _err = _run(
        _live(gate, ["threads:a"], "--session-timeout", "0"), usb=usb, sleep=calls.append
    )
    assert code == 1 and report["result"] == "stopped"
    assert "time limit" in report["error"]
    assert calls == [] and camera.written == [] and camera.released == 1


def test_a_failed_step_stops_the_later_steps(captures: Path, gate: Path) -> None:
    camera = live_test.FakeCamera(
        camera_mock=StaleAfterFirstSession(
            device_info_payload=live_test._build_synthetic_device_info(),
            memory_regions=dict(build_memory().spans),
        )
    )
    usb = ScriptedUsb(camera)
    specs = ["threads:a", "threads:b", "threads:c"]
    code, report, err = _run(
        _live(gate, specs), usb=usb, sleep=_operator(_dry(specs), gate, all_at_once=True)
    )
    assert code == 1 and report["result"] == "stopped", err
    assert (gate / "3-threads-c.approval").is_file()  # its approval is there: the failure stopped the chain
    assert "step 2 (threads b) did not pass" in report["error"]
    assert len(report["steps"]) == 2  # the third step did not run
    assert "0x201e" in report["steps"][1]["error"]
    assert report["steps"][1]["memory_reads_sent"] == 0  # step 2 failed before its first read
    sizes = {path.name: path.stat().st_size for path in captures.glob("threads-*.bin")}
    assert sizes["threads-a.bin"] > sizes["threads-b.bin"]  # the failed step kept the header of its capture only
    assert camera.released == 1


# -- the cable between the steps -------------------------------------------------


def test_wait_mode_claims_the_camera_when_it_appears(
    captures: Path, gate: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    camera, usb = _read_camera()
    specs = ["threads:a"]
    usb.script = list("--")  # the cable is out for the first two lists
    monkeypatch.setattr(send.time, "sleep", lambda seconds: None)
    code, report, err = _run(
        _live(gate, specs, "--wait-for-camera", "30"), usb=usb, sleep=_operator(_dry(specs), gate)
    )
    assert code == 0 and report["result"] == "pass", (report, err)
    assert usb.finds == "--++" and usb.calls.count(("claim", 0)) == 1


def test_a_camera_that_leaves_usb_and_comes_back_is_claimed_again(captures: Path, gate: Path) -> None:
    camera, usb = _read_camera()
    specs = ["threads:a", "threads:b"]
    usb.script = list("++--+")
    release = _operator(_dry(specs), gate)
    sleeps: list[float] = []

    def sleep(seconds: float) -> None:
        sleeps.append(seconds)
        release(seconds)

    code, report, err = _run(_live(gate, specs), usb=usb, sleep=sleep)
    assert code == 0, (report, err)
    assert [step["thread_count"] for step in report["steps"]] == [7, 7]
    assert usb.finds == "++--++"  # claim, step 1, step 2 (gone), one poll, back, claim again
    assert sleeps == [session.POLL_S] * 3  # two approvals, one poll for the return of the camera
    assert usb.calls.count(("claim", 0)) == 2 and camera.released == 2  # the dead handle, then the last
    assert "the camera is back on USB. Claim it again" in err


def test_a_camera_that_does_not_return_stops_the_session(captures: Path, gate: Path) -> None:
    camera, usb = _read_camera()
    specs = ["threads:a", "threads:b"]
    usb.script = list("++")
    usb.after = "-"  # the camera left USB and stays away
    code, report, _err = _run(
        _live(gate, specs, "--session-timeout", "20"),
        usb=usb,
        sleep=_operator(_dry(specs), gate),
        clock=_ticking_clock(),
    )
    assert code == 1 and report["result"] == "stopped"
    assert "did not come back to USB" in report["error"]
    assert len(report["steps"]) == 1  # step 2 sent nothing
    assert usb.calls.count(("claim", 0)) == 1 and camera.released == 1


def test_a_failed_device_list_keeps_the_claim(captures: Path, gate: Path) -> None:
    camera, usb = _read_camera()
    specs = ["threads:a", "threads:b"]
    usb.script = list("++!")
    code, report, err = _run(_live(gate, specs), usb=usb, sleep=_operator(_dry(specs), gate))
    assert code == 0, (report, err)
    assert usb.calls.count(("claim", 0)) == 1 and camera.released == 1


def test_a_camera_without_a_visible_ptp_interface_is_not_absent(
    captures: Path, gate: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    camera, usb = _read_camera()
    specs = ["threads:a", "threads:b"]
    real = live._ptp_interface
    lists: list[int] = []

    def hides_the_interface(device: live_test.FakeCamera):
        lists.append(1)
        return real(device) if len(lists) == 1 else None  # visible for the claim, then not

    monkeypatch.setattr(live, "_ptp_interface", hides_the_interface)
    code, report, err = _run(_live(gate, specs), usb=usb, sleep=_operator(_dry(specs), gate))
    assert code == 0, (report, err)
    assert usb.calls.count(("claim", 0)) == 1 and camera.released == 1  # the claim stays: the device is there


def test_a_failed_claim_after_the_return_stops_the_session(captures: Path, gate: Path) -> None:
    camera, usb = _read_camera()
    specs = ["threads:a", "threads:b"]
    usb.script = list("++-+")
    usb.busy_after_claims = 1  # the first claim passes, each later claim finds the interface busy
    code, report, _err = _run(
        _live(gate, specs, "--session-timeout", "20"),
        usb=usb,
        sleep=_operator(_dry(specs), gate),
        clock=_ticking_clock(),
    )
    assert code == 1 and report["result"] == "stopped"
    assert "the claim failed" in report["error"]
    assert len(report["steps"]) == 1


# -- write steps of the sender on the same cable --------------------------------


def test_write_steps_run_on_one_connection_after_their_phrases(tmp_path: Path, gate: Path) -> None:
    camera = send_test.FakeCamera()
    camera.stock()
    plan_dir = send_test._plan_dir(tmp_path / "plan-base")
    sha = send.load_plan(plan_dir).plan_sha256
    specs = ["inert", "trigger"]
    code, report, err = _run(
        _live(gate, specs, "--plan-dir", str(plan_dir), "--approve-plan-sha256", sha),
        transport=camera,
        sleep=_operator(_dry(specs, "--plan-dir", str(plan_dir)), gate),
        pre_padding_wait_s=0.0,
    )
    assert code == 0, (report, err)
    assert [step["result"] for step in report["steps"]] == ["pass", "pass"]
    assert [step["write_packets_sent"] for step in report["steps"]] == [27, 2]
    assert camera.stub_ran is True and camera.released is True
    commands = [proto.decode_container(command) for command in camera.commands]
    assert _count(commands, proto.VENDOR_CONTROL, proto.SUB_OPEN_INTERNAL) == 2  # one session per stage
    assert _count(commands, proto.VENDOR_CONTROL, proto.SUB_CLOSE_INTERNAL) == 2


def test_a_failed_write_step_stops_the_chain_before_the_trigger(tmp_path: Path, gate: Path) -> None:
    camera = send_test.FakeCamera()
    camera.stock()
    camera.drop_writes_at.add(injector.MMU_CTX_ADDR + 0x10)  # answers OK, but the bytes do not land
    plan_dir = send_test._plan_dir(tmp_path / "plan-base")
    sha = send.load_plan(plan_dir).plan_sha256
    specs = ["inert", "trigger"]
    code, report, _err = _run(
        _live(gate, specs, "--plan-dir", str(plan_dir), "--approve-plan-sha256", sha),
        transport=camera,
        sleep=_operator(_dry(specs, "--plan-dir", str(plan_dir)), gate, all_at_once=True),
        pre_padding_wait_s=0.0,
    )
    assert code == 1 and report["result"] == "stopped"
    assert len(report["steps"]) == 1 and report["steps"][0]["result"] == "fail"
    assert (gate / "2-trigger.approval").is_file()  # its approval is there: the failure stopped the chain
    assert "read-back differs" in report["steps"][0]["error"]
    assert camera.stub_ran is False  # the trigger stage did not run
    assert camera.released is True


def test_the_planned_session_passes_end_to_end_on_the_fakes(
    captures: Path, gate: Path, tmp_path: Path
) -> None:
    """Read, read, write, write, read on the cable transport classes, with the approvals one by one."""
    inner = send_test.FakeCamera()
    inner.stock()
    for address, data in build_memory().spans:
        _poke(inner, address, data)
    camera = CableCamera(inner)
    usb = ScriptedUsb(camera)
    plan_dir = send_test._plan_dir(tmp_path / "plan-base")
    sha = send.load_plan(plan_dir).plan_sha256
    specs = ["threads:stock-photo", "threads:stock-video", "inert", "trigger", "threads:frozen-video"]
    steps = _dry(specs, "--plan-dir", str(plan_dir))
    by_number = {step["index"]: step for step in steps}
    polls: list[int] = []

    def operator(seconds: float) -> None:
        # The operator releases each step after the report of the step before it.
        polls.append(len(camera.written))
        code, out = _release(gate, len(polls), by_number[len(polls)]["phrase"])
        assert code == 0, out

    code, report, err = _run(
        _live(gate, specs, "--plan-dir", str(plan_dir), "--approve-plan-sha256", sha),
        usb=usb,
        sleep=operator,
        pre_padding_wait_s=0.0,
    )
    assert code == 0, (report, err)
    assert report["result"] == "pass" and report["steps_run"] == 5
    assert [step["step"]["kind"] for step in report["steps"]] == [
        "threads", "threads", "inert", "trigger", "threads",
    ]
    assert [step["thread_count"] for step in report["steps"] if step["step"]["kind"] == "threads"] == [7, 7, 7]
    assert [step["write_packets_sent"] for step in report["steps"] if step["step"]["kind"] != "threads"] == [27, 2]
    assert inner.stub_ran is True
    commands = _sent(camera)
    assert _count(commands, proto.VENDOR_WRITE_FORBIDDEN, proto.SUB_WRITE_FORBIDDEN) == 29
    assert _count(commands, proto.VENDOR_CONTROL, proto.SUB_OPEN_INTERNAL) == 5  # one session per step
    assert _count(commands, proto.VENDOR_CONTROL, proto.SUB_CLOSE_INTERNAL) == 5
    assert usb.calls.count(("claim", 0)) == 1 and camera.released == 1
    assert polls[0] == 0  # nothing before the first approval


# -- the pieces ----------------------------------------------------------------


def test_the_release_helper_writes_the_file_only_for_the_exact_phrase(
    captures: Path, gate: Path, tmp_path: Path
) -> None:
    camera, usb = _read_camera()
    plan_dir = send_test._plan_dir(tmp_path / "plan-base")
    sha = send.load_plan(plan_dir).plan_sha256
    specs = ["threads:a", "inert"]
    steps = _dry(specs, "--plan-dir", str(plan_dir))
    usb.script = list("-")  # no camera: the session writes its list and stops before the cable
    code, report, _err = _run(
        _live(gate, specs, "--plan-dir", str(plan_dir), "--approve-plan-sha256", sha), usb=usb
    )
    assert code == 2 and report["result"] == "refused"
    listed = json.loads((gate / session.STEPS_FILE).read_text(encoding="utf-8"))
    assert listed["plan_sha256"] == sha
    assert [step["phrase"] for step in listed["steps"]] == [step["phrase"] for step in steps]

    code, report = _release(gate, 1, "approve the a read")  # not the exact phrase
    assert code == 2 and "is not the exact phrase" in report["error"]
    assert not (gate / "1-threads-a.approval").exists()
    code, report = _release(gate, 2, f"approve ram write inert {'f' * 64}")  # another plan
    assert code == 2 and not (gate / "2-inert.approval").exists()
    code, report = _release(gate, 9, "anything")
    assert code == 2 and "is not in the session" in report["error"]

    code, report = _release(gate, 1, steps[0]["phrase"] + "  ")  # the end of the line does not count
    assert code == 0 and report["result"] == "released" and report["camera_commands_sent"] == 0
    assert (gate / "1-threads-a.approval").read_text(encoding="utf-8") == steps[0]["phrase"] + "\n"
    assert [path.name for path in gate.iterdir()] == ["1-threads-a.approval", "steps.json"]  # no part file
    code, report = _release(gate, 1, steps[0]["phrase"])
    assert code == 2 and "is there already" in report["error"]
    code, report = _release(gate, 2, steps[1]["phrase"])
    assert code == 0 and (gate / "2-inert.approval").is_file()
    assert camera.written == [] and all(call[0] == "find" for call in usb.calls)


def test_the_release_helper_needs_the_folder_and_the_reply() -> None:
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = session.main(["--step", "threads:a", "--release", "1"], usb=NoUsb())  # type: ignore[arg-type]
    assert code == 2 and "needs --gate-dir" in json.loads(out.getvalue())["error"]
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
        code = session.main(["--step", "threads:a", "--release", "1", "--gate-dir", "/nonexistent"], usb=NoUsb())  # type: ignore[arg-type]
    assert code == 2 and "needs --gate-dir" in json.loads(out.getvalue())["error"]


def test_the_held_transport_keeps_the_claim_and_is_dead_after_the_release() -> None:
    released: list[object] = []
    device = live_test.FakeCamera(camera_mock=proto.MockPtpTransport())
    device.claimed = True
    inner = live.UsbPtpTransport(device=device, bulk_out=0x01, bulk_in=0x81, releaser=released.append)
    held = session.HeldTransport(inner)
    collector = proto.ServiceModeCollector(
        held, windows=(proto.AddressRange(0xA02808000, 0xA1A600000, "w"),)
    )
    collector.transport_usable = False  # no session is open: the cleanup only releases
    collector._cleanup()
    collector._cleanup()
    assert released == []  # a session that ends does not free the camera
    assert held.usable is True  # the other attributes pass through
    _data, response = held.exchange(proto.encode_command(0, proto.GET_DEVICE_INFO, ()))
    assert proto.decode_container(response).code == proto.PTP_OK
    held.release()
    held.release()
    assert released == [device]
    with pytest.raises(proto.TransportError):
        held.exchange(proto.encode_command(0, proto.GET_DEVICE_INFO, ()))


def test_between_the_steps_the_cable_refuses_each_write() -> None:
    device = live_test.FakeCamera(camera_mock=proto.MockPtpTransport())
    device.claimed = True
    composed = send.live_transport_class(live.UsbPtpTransport)
    transport = composed(
        device=device, bulk_out=0x01, bulk_in=0x81, releaser=lambda _device: None, current_write=lambda: None
    )
    held = session.HeldTransport(transport)
    command = send.encode_write_command(3, 0xA06592000, 4)
    data = send.encode_data_container(3, b"\xc0\x03\x5f\xd6")
    with pytest.raises(proto.TransportError):
        held.exchange_write(command, data)
    assert device.written == []  # refused before the cable


# -- the counter read: which hook groups ran on the camera -------------------


def test_a_counter_read_needs_the_plan_and_has_its_own_phrase(tmp_path: Path) -> None:
    code, report, _err = _run(_steps_argv(["threads:after-r1", "counters:after-r1"]))
    assert code == 2 and "needs --plan-dir" in report["error"]
    plan_dir = send_test._plan_dir(tmp_path)
    steps = _dry(["threads:after-r1", "counters:after-r1"], "--plan-dir", str(plan_dir))
    assert [step["kind"] for step in steps] == ["threads", "counters"]  # one label, two kinds
    counter = steps[1]
    assert counter["file"] == "2-counters-after-r1.approval"
    assert counter["phrase"] == "approve the after r1 counter read"
    assert counter["sends"] == "memory reads only: the control block of the hooks (84 B)"
    assert counter["plan"]["write_packets"] == 0 and counter["plan"]["read_commands"] == 1
    plan_argv = ["--plan-dir", str(plan_dir)]
    code, report, _err = _run(_steps_argv(["counters:after-r1", "counters:after-r1"]) + plan_argv)
    assert code == 2 and "two times" in report["error"]
    code, report, _err = _run(_steps_argv(["counters"]) + plan_argv)
    assert code == 2 and "needs a label" in report["error"]


def test_the_counter_step_reads_the_block_and_writes_nothing(tmp_path: Path) -> None:
    plan = send.load_plan(send_test._plan_dir(tmp_path))
    step = session.parse_steps(["counters:after-r1"], plan.plan_sha256)[0]
    camera = send_test.FakeCamera()
    counters = (3, 14, 0, 16, 26, 0, 0, 0, 0, 0, 0, 9, 4, 6)
    camera.poke(send.OG_CTRL_ADDR, send_test._control_block(counters=counters, mask=0xE))
    report = session.run_step(
        step, camera, plan=plan, stack_bytes=64, holder={}, pre_padding_wait_s=0
    )
    assert report["result"] == "pass" and report["error"] == "", report
    assert report["write_packets_sent"] == 0 and camera.writes == []
    assert report["og_ctrl"]["magic_ok"] is True
    assert report["og_ctrl"]["hit_counters"] == dict(zip(send.OG_COUNTER_NAMES, counters))
    assert session.step_passed(step, report) is True
    line = session.step_line(step, report)
    assert "magic ok" in line and '"cc": 14' in line and '"af": 6' in line and "0xe" in line
    # A block without the magic is not a pass: the plan is gone (a power off).
    stock = send_test.FakeCamera()
    stock.stock()
    report = session.run_step(step, stock, plan=plan, stack_bytes=64, holder={}, pre_padding_wait_s=0)
    assert report["error"] == "" and report["og_ctrl"]["magic_ok"] is False
    assert session.step_passed(step, report) is False
    assert "ABSENT" in session.step_line(step, report)
