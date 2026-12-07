#!/usr/bin/env python3
"""One cable connection for several approved commands of the RAM-injector session.

Why this tool exists. On macOS the photo-import agent takes the camera each time a
tool lets the cable go, and it leaves a PTP session open on the camera. Only a cable
replug clears that session. So each separate tool call costs the owner one replug.
This tool claims the interface one time and keeps the claim. Each step opens and
closes its own service session, as the single tools do.

Dry-run by default. A live run needs all of these on the command line:

  --live
  --gate-dir DIR             a new empty folder for the approval files
  --step SPEC                one for each command, in order (see below)
  --plan-dir DIR             needed when a step writes
  --approve-plan-sha256 SHA  the plan hash that the owner approved (write steps)

Steps:

  threads:LABEL   Read the kernel thread table. Reads only. The capture is
                  captures/threads-LABEL.bin. The same plan as `zr_usb_live.py threads`.
  counters:LABEL  Read the control block of the hooks: the hit counters, the words of
                  the remap stub and the mask word. Reads only (84 B). The report holds
                  values and counts. It shows which hook groups ran on the camera.
  inert           The stage `inert` of the sender. It writes camera RAM.
  trigger         The stage `trigger` of the sender. It writes camera RAM.

The gate. Before each step N, the tool waits for the file DIR/N-KIND[-LABEL].approval.
The file must hold the approval phrase of the owner for that step, on one line:

  threads:LABEL   approve the LABEL thread read    (each hyphen of LABEL is a space)
  counters:LABEL  approve the LABEL counter read
  inert           approve ram write inert SHA
  trigger         approve ram write trigger SHA

Make that file with the helper of this tool, after the exact reply of the owner:

  zr_usb_session.py --gate-dir DIR --release N --reply "THE REPLY OF THE OWNER"

The helper writes the file only when the reply is the exact phrase of step N. Without
the file, the tool sends nothing for that step, and it prints that it waits. A file
with other content does not release the step: the tool reports it and keeps the cable.
The time limit, a failed step or a lost camera stops the session. The later steps do
not run. The tool releases the interface at the end in each case. After each step the
report of that step goes to DIR/N-KIND[-LABEL].report.json.

Before each step, the tool lists the Nikon devices on USB. That sends nothing. If the
camera left USB (standby), the tool waits for its return to the end of the time limit.
Then it claims the camera again.

Rules. `AGENTS.md`: each command to the camera needs the approval of the owner for
that command. A step that writes needs its own approval. This tool builds no write.
It calls the sender (`tools/zr_usb_send_plan.py`) for the stages `inert` and `trigger`.
The read guard of the cable transport stays active between the steps.

pyusb loads only for a live run without a given transport. Exit codes: 0 all steps
passed, 1 the session stopped, 2 refused before the cable.
"""
from __future__ import annotations

import argparse
import datetime
import json
from pathlib import Path
import sys
import time
from typing import Any, Callable

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools import usb_service_protocol as proto
from tools import zr_thread_table as thread_table
from tools import zr_usb_live as live
from tools import zr_usb_send_plan as send

POLL_S = 0.5
WRITE_STEPS = ("inert", "trigger")
APPROVAL_SUFFIX = ".approval"
STEPS_FILE = "steps.json"
REPORT_SUFFIX = ".report.json"


class SessionRefused(PermissionError):
    """The session stops before a step. Nothing was sent for that step."""


class HeldTransport:
    """Keeps the claim of the interface while the steps open and close their sessions.

    The collector of a service session releases the interface when the session ends.
    On this wrapper that call does nothing. `release` does the real release one time,
    at the end of the chain.
    """

    def __init__(self, inner: Any) -> None:
        self._inner = inner
        self._released = False

    def exchange(self, command_bytes: bytes) -> tuple[bytes | None, bytes]:
        return self._inner.exchange(command_bytes)

    def exchange_write(self, command_bytes: bytes, data_bytes: bytes) -> tuple[bytes | None, bytes]:
        return self._inner.exchange_write(command_bytes, data_bytes)

    def release_interface(self) -> None:
        pass  # the claim stays for the next step

    def release(self) -> None:
        if not self._released:
            self._released = True
            self._inner.release_interface()

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


def approval_phrase(kind: str, label: str, plan_sha256: str | None) -> str:
    """The exact reply of the owner that releases one step."""
    if kind == "threads":
        return f"approve the {label.replace('-', ' ')} thread read"
    if kind == "counters":
        return f"approve the {label.replace('-', ' ')} counter read"
    if kind in WRITE_STEPS:
        if not plan_sha256:
            raise SessionRefused(f"step {kind!r} writes camera RAM. It needs --plan-dir and --approve-plan-sha256")
        return send.APPROVAL_TEMPLATE.format(stage=kind, sha=plan_sha256)
    raise SessionRefused(f"unknown step {kind!r}. Use threads:LABEL, counters:LABEL, inert or trigger")


def parse_steps(specs: list[str], plan_sha256: str | None) -> list[dict[str, Any]]:
    """The steps of the session. Each one has the name of its approval file and its phrase."""
    if not specs:
        raise SessionRefused("a session needs at least one --step")
    steps: list[dict[str, Any]] = []
    labels: dict[str, set[str]] = {}  # the labels of each kind of read step
    for index, spec in enumerate(specs, start=1):
        kind, sep, label = spec.partition(":")
        if kind in ("threads", "counters"):
            if not live.ADDRESS_LABEL_RE.fullmatch(label):
                raise SessionRefused(
                    f"step {spec!r}: a read of the threads or of the counters needs a label"
                    " of 1 to 32 letters, digits, '.', '_' or '-'"
                )
            seen = labels.setdefault(kind, set())
            if label in seen:
                raise SessionRefused(
                    f"step {spec!r}: the label is in the session two times for a {kind} read"
                )
            seen.add(label)
        elif kind in WRITE_STEPS and sep:
            raise SessionRefused(f"step {spec!r}: the stage {kind} takes no label")
        phrase = approval_phrase(kind, label, plan_sha256)
        name = f"{index}-{kind}" + (f"-{label}" if label else "")
        steps.append(
            {"index": index, "kind": kind, "label": label, "file": name + APPROVAL_SUFFIX, "phrase": phrase}
        )
    return steps


def step_report_path(gate_dir: Path, step: dict[str, Any]) -> Path:
    return gate_dir / (step["file"][: -len(APPROVAL_SUFFIX)] + REPORT_SUFFIX)


def release_step(gate_dir: Path, number: int, reply: str) -> dict[str, Any]:
    """Write the approval file of step `number`. No cable, no USB module, no camera.

    The list of steps comes from `steps.json` of the gate folder. The tool of the
    running session wrote it. The reply must be the exact phrase of the step. The file
    goes to its place in one piece (a new file that gets its final name), so the
    waiting tool never reads a part of it.
    """
    steps = json.loads((gate_dir / STEPS_FILE).read_text(encoding="utf-8"))["steps"]
    step = next((item for item in steps if item["index"] == number), None)
    if step is None:
        raise SessionRefused(f"step {number} is not in the session in {gate_dir}")
    if reply.strip() != step["phrase"]:
        raise SessionRefused(
            f"the reply is not the exact phrase of step {number}. Expected: {step['phrase']!r}"
        )
    target = gate_dir / step["file"]
    if target.exists():
        raise SessionRefused(f"the approval file {step['file']} is there already")
    part = gate_dir / (step["file"] + ".part")
    with open(part, "x", encoding="utf-8") as handle:
        handle.write(step["phrase"] + "\n")
    part.replace(target)
    return {
        "result": "released",
        "camera_commands_sent": 0,
        "step": {key: step[key] for key in ("index", "kind", "label", "file")},
    }


def wait_for_approval(
    gate_dir: Path,
    step: dict[str, Any],
    *,
    timeout_s: float,
    sleep: Callable[[float], None],
    clock: Callable[[], float],
    note: Callable[[str], None] | None = None,
    poll_s: float = POLL_S,
) -> None:
    """Wait for the approval file of the step. Nothing goes to the camera here.

    A file with other content does not release the step and does not end the session.
    The tool reports each content one time and keeps the cable, so that the operator
    can correct the file. The time limit ends the wait.
    """
    path = gate_dir / step["file"]
    deadline = clock() + max(0.0, timeout_s)
    reported: str | None = None
    while True:
        text: str | None = None
        if path.exists():
            try:
                text = path.read_text(encoding="utf-8").strip()
            except (OSError, UnicodeError):
                text = None  # a part of a file, or a file that goes away: read again
            if text == step["phrase"]:
                return
            if text is not None and text != reported:
                reported = text
                if note is not None:
                    note(
                        f"the approval file {step['file']} does not hold the exact phrase."
                        f" Nothing is sent. Expected: {step['phrase']!r}"
                    )
        now = clock()
        if now >= deadline:
            if text is not None:
                raise SessionRefused(
                    f"time limit: the approval file {step['file']} does not hold the exact phrase."
                    " The session stops. Nothing was sent for this step"
                )
            raise SessionRefused(
                f"time limit: the approval file {step['file']} did not come in {timeout_s:g} seconds."
                " The session stops. Nothing was sent for this step"
            )
        sleep(poll_s)


def keep_cable(
    held: HeldTransport,
    *,
    find_camera: Callable[[], bool | None],
    claim: Callable[[], Any],
    note: Callable[[str], None],
    timeout_s: float,
    sleep: Callable[[float], None],
    clock: Callable[[], float],
    poll_s: float = POLL_S,
) -> HeldTransport:
    """See that the claim is on the camera that is on USB now. Sends nothing.

    `find_camera` lists the Nikon devices: True (the camera is there), False (the list
    is complete and has no camera) or None (the list failed: keep the claim). When the
    camera left USB, the old handle is dead. The tool waits for the return of the
    camera to the end of the time limit. Then it releases the old handle and claims
    the camera again.
    """
    if find_camera() is not False:
        return held
    note("the camera is not on USB. Wait for its return. Nothing is sent")
    deadline = clock() + max(0.0, timeout_s)
    while find_camera() is not True:
        if clock() >= deadline:
            raise SessionRefused(
                f"time limit: the camera did not come back to USB in {timeout_s:g} seconds."
                " The session stops. Nothing was sent for this step"
            )
        sleep(poll_s)
    note("the camera is back on USB. Claim it again")
    held.release()
    while True:
        try:
            return HeldTransport(claim())
        except proto.TransportError as exc:
            if clock() >= deadline:
                raise SessionRefused(
                    f"the camera is back on USB, but the claim failed: {exc}."
                    " The session stops. Nothing was sent for this step"
                ) from exc
            sleep(poll_s)


def run_step(
    step: dict[str, Any],
    held: HeldTransport,
    *,
    plan: send.LoadedPlan | None,
    stack_bytes: int,
    holder: dict[str, Any],
    pre_padding_wait_s: float,
) -> dict[str, Any]:
    """One step on the held transport, in one service session. The report is the report of the single tool."""
    if step["kind"] == "threads":
        return dict(
            live._run_table_read(
                None,
                thread_table,
                window_label=live.THREADS_WINDOW_LABEL,
                default_path=live.default_threads_capture_path,
                stack_bytes=stack_bytes,
                passes=1,
                label=step["label"],
                transport=held,
            )
        )
    if step["kind"] == "counters":
        # Reads only: one read of the control block. No write exists, so the
        # transport guard lets no write container through.
        if plan is None:
            raise SessionRefused("a counter read needs the plan")
        session = send.PlanSession(
            held,
            steps=send.build_steps(plan, "counters"),
            approval=send.Approval(plan_sha256=plan.plan_sha256, stage="counters", live=True),
            pre_padding_wait_s=pre_padding_wait_s,
        )
        return dict(session.run())
    if plan is None:
        raise SessionRefused("a step that writes needs the plan")
    session = send.PlanSession(
        held,
        steps=send.build_steps(plan, step["kind"]),
        approval=send.Approval(plan_sha256=plan.plan_sha256, stage=step["kind"], live=True),
        pre_padding_wait_s=pre_padding_wait_s,
    )
    holder["session"] = session  # the transport guard reads the one write of this session
    return dict(session.run())


def step_passed(step: dict[str, Any], report: dict[str, Any]) -> bool:
    if step["kind"] == "threads":
        return report.get("error", "") == ""
    if step["kind"] == "counters":
        # The block is the control block only when the magic is there. A block
        # without magic (a power off clears the plan) is not a pass.
        return report.get("error", "") == "" and report.get("og_ctrl", {}).get("magic_ok") is True
    return report.get("result") == "pass"


def step_line(step: dict[str, Any], report: dict[str, Any]) -> str:
    """A short line about one step that ran. Counts only, no memory content."""
    if step["kind"] == "threads":
        return (
            f"error {report.get('error', '') or 'none'}. {report.get('thread_count')} threads,"
            f" {report.get('memory_reads_sent')} reads, {report.get('memory_bytes_read')} B."
            f" States: {json.dumps(report.get('state_counts'), sort_keys=True, default=str)}"
        )
    if step["kind"] == "counters":
        ctrl = report.get("og_ctrl") or {}
        return (
            f"error {report.get('error', '') or 'none'}. {report.get('read_commands_sent')} reads."
            f" Control block magic {'ok' if ctrl.get('magic_ok') else 'ABSENT'}."
            f" safe_mode {ctrl.get('safe_mode')}."
            f" Hit counters: {json.dumps(ctrl.get('hit_counters'), sort_keys=True)}."
            f" Mask word {ctrl.get('hook_enable')}."
        )
    return (
        f"result {report.get('result')}. {report.get('write_packets_sent')} write packets,"
        f" {report.get('write_bytes_sent')} B written, {report.get('read_commands_sent')} reads."
        f" Error: {report.get('error', '') or 'none'}"
    )


def dry_step(step: dict[str, Any], plan: send.LoadedPlan | None) -> dict[str, Any]:
    """What one step would do. No transport, no USB module, no memory content."""
    out = dict(step)
    if step["kind"] == "threads":
        out["capture"] = str(live.default_threads_capture_path(step["label"]))
        out["window"] = dict(thread_table.WORK_WINDOW)
        out["sends"] = "memory reads only"
    elif step["kind"] == "counters":
        out["sends"] = "memory reads only: the control block of the hooks (84 B)"
        out["plan"] = send.dry_run_report(plan, "counters") if plan is not None else "no plan loaded"
    else:
        out["sends"] = f"RAM writes: the stage {step['kind']} of the sender"
        out["plan"] = send.dry_run_report(plan, step["kind"]) if plan is not None else "no plan loaded"
    return out


def _emit(report: dict[str, object]) -> None:
    print(json.dumps(report, indent=2, default=str))


def _note(text: str) -> None:
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%H:%M:%S")
    print(f"[session {stamp} UTC] {text}", file=sys.stderr, flush=True)


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        description=(
            "Run several approved steps of the RAM-injector session on one cable connection."
            " Dry-run by default."
        )
    )
    ap.add_argument(
        "--step",
        action="append",
        metavar="SPEC",
        help="threads:LABEL | counters:LABEL | inert | trigger. Give one flag for each step, in order",
    )
    ap.add_argument(
        "--gate-dir",
        type=Path,
        default=None,
        help="live run: a new empty folder for the approval files and the step reports",
    )
    ap.add_argument("--plan-dir", type=Path, default=None)
    ap.add_argument("--approve-plan-sha256", default=None)
    ap.add_argument(
        "--release",
        type=int,
        default=None,
        metavar="N",
        help="no cable: write the approval file of step N. Needs --gate-dir and --reply",
    )
    ap.add_argument(
        "--reply",
        default=None,
        metavar="TEXT",
        help="with --release: the exact reply of the owner for that step",
    )
    ap.add_argument("--stack-bytes", type=int, default=thread_table.STACK_BYTES_DEFAULT)
    ap.add_argument(
        "--session-timeout",
        type=float,
        default=3600.0,
        metavar="SECONDS",
        help="live run: the longest wait for one approval file, or for the return of the camera",
    )
    ap.add_argument(
        "--wait-for-camera",
        type=float,
        default=0.0,
        metavar="SECONDS",
        help="live run: retry the interface claim for this many seconds. Nothing is sent while it waits",
    )
    ap.add_argument("--product-id", type=lambda v: int(v, 0), default=None)
    ap.add_argument("--timeout-ms", type=int, default=5000)
    ap.add_argument("--live", action="store_true", help="keep the cable and send each approved step")
    return ap


def main(
    argv: list[str] | None = None,
    *,
    usb: Any = None,
    transport: Any = None,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
    pre_padding_wait_s: float = send.PRE_PADDING_WAIT_S,
) -> int:
    args = build_parser().parse_args(argv)
    gate = args.gate_dir
    plan: send.LoadedPlan | None = None
    plan_sha256: str | None = None

    def refuse_before_cable(error: str) -> int:
        _emit({"result": "refused", "camera_commands_sent": 0, "error": error})
        return 2

    if args.release is not None:  # the helper: no cable, no USB module, no camera
        try:
            if gate is None or not gate.is_dir():
                raise SessionRefused("--release needs --gate-dir with the folder of the running session")
            if not args.reply:
                raise SessionRefused("--release needs --reply with the exact reply of the owner")
            report = release_step(gate, args.release, args.reply)
        except (SessionRefused, OSError, ValueError, KeyError, TypeError) as exc:
            return refuse_before_cable(f"{type(exc).__name__}: {exc}")
        _emit(report)
        return 0

    try:
        thread_table.check_stack_bytes(args.stack_bytes)
        specs = args.step or []
        kinds = [spec.partition(":")[0] for spec in specs]
        writes = any(kind in WRITE_STEPS for kind in kinds)
        if args.plan_dir is None and (
            writes or "counters" in kinds or args.approve_plan_sha256 is not None
        ):
            raise SessionRefused("a step that writes camera RAM or reads the counters needs --plan-dir")
        if args.plan_dir is not None:
            plan = send.load_plan(args.plan_dir)
            plan_sha256 = plan.plan_sha256
        steps = parse_steps(specs, plan_sha256)
        if args.live and writes and args.approve_plan_sha256 != plan_sha256:
            raise SessionRefused(
                "the approved plan hash does not match the loaded plan."
                " A live run with a write step needs --approve-plan-sha256"
            )
        for step in steps:  # the capture of a thread read must be a new file
            if step["kind"] == "threads":
                live.assert_capture_path(live.default_threads_capture_path(step["label"]))
        if args.live:
            if gate is None or not gate.is_dir():
                raise SessionRefused("a live run needs --gate-dir with a folder that exists")
            if any(gate.glob("*" + APPROVAL_SUFFIX)):
                raise SessionRefused(
                    "the gate folder holds approval files. Use a new empty folder for each session"
                )
            if (gate / STEPS_FILE).exists():
                raise SessionRefused(
                    f"the gate folder holds {STEPS_FILE} of an earlier session."
                    " Use a new empty folder for each session"
                )
    except (SessionRefused, send.PlanError, send.SenderRefused, OSError, ValueError) as exc:
        return refuse_before_cable(f"{type(exc).__name__}: {exc}")

    if not args.live:
        _emit(
            {
                "mode": "dry-run",
                "camera_commands_sent": 0,
                "plan_sha256": plan_sha256,
                "steps": [dry_step(step, plan) for step in steps],
            }
        )
        return 0

    try:
        with open(gate / STEPS_FILE, "x", encoding="utf-8") as handle:
            json.dump({"plan_sha256": plan_sha256, "steps": steps}, handle, indent=2)
            handle.write("\n")
    except OSError as exc:
        return refuse_before_cable(f"{type(exc).__name__}: {exc}")

    holder: dict[str, Any] = {}

    def current_write() -> tuple[bytes, bytes] | None:
        session = holder.get("session")
        return session.current_write() if session is not None else None

    def claim(wait_s: float) -> Any:
        return send.open_transport_with_wait(
            live.open_nikon_transport,
            usb,
            wait_s=wait_s,
            product_id=args.product_id,
            timeout_ms=args.timeout_ms,
            transport_cls=send.live_transport_class(live.UsbPtpTransport),
            transport_kwargs={"current_write": current_write},
        )

    def camera_on_usb() -> bool | None:
        """True: a Nikon device is on USB. False: the list is complete and has no Nikon
        device. None: the list failed. Keep the claim then.

        The list is by vendor only. So a camera that is there, but whose PTP interface
        does not show for a moment, is not "absent". A false "absent" would end a
        healthy session.
        """
        try:
            devices = list(usb.core.find(find_all=True, idVendor=proto.NIKON_USB_VID))
        except Exception:  # noqa: BLE001 - a failed list must not stop a healthy session
            return None
        if args.product_id is not None:
            devices = [
                device
                for device in devices
                if int(getattr(device, "idProduct", -1)) == args.product_id
            ]
        return bool(devices)

    if transport is None:
        if usb is None:
            usb = live._load_usb()
        try:
            transport = claim(args.wait_for_camera)
        except proto.TransportError as exc:
            # The claim failed, so no container went out.
            return refuse_before_cable(f"{type(exc).__name__}: {exc}")

    held = HeldTransport(transport)
    reports: list[dict[str, Any]] = []
    error = ""
    _note(f"the cable is claimed. {len(steps)} steps. Each step waits for its approval file in {gate}")
    try:
        for step in steps:
            name = step["kind"] + (f" {step['label']}" if step["label"] else "")
            where = f"step {step['index']} of {len(steps)}, {name}"
            _note(f"{where}: wait for {step['file']}")
            wait_for_approval(
                gate, step, timeout_s=args.session_timeout, sleep=sleep, clock=clock, note=_note
            )
            if usb is not None:  # the tool claimed the cable: check it before each step
                held = keep_cable(
                    held,
                    find_camera=camera_on_usb,
                    claim=lambda: claim(0.0),
                    note=_note,
                    timeout_s=args.session_timeout,
                    sleep=sleep,
                    clock=clock,
                )
            _note(f"{where}: the approval is correct. The step runs")
            report = run_step(
                step,
                held,
                plan=plan,
                stack_bytes=args.stack_bytes,
                holder=holder,
                pre_padding_wait_s=pre_padding_wait_s,
            )
            report["step"] = {key: step[key] for key in ("index", "kind", "label", "file")}
            reports.append(report)
            with open(step_report_path(gate, step), "x", encoding="utf-8") as handle:
                json.dump(report, handle, indent=2, default=str)
                handle.write("\n")
            if not step_passed(step, report):
                error = f"step {step['index']} ({name}) did not pass. The session stops here."
                _note(f"{where}: STOP. {step_line(step, report)}")
                break
            _note(f"{where}: pass. {step_line(step, report)}")
    except SessionRefused as exc:
        error = str(exc)
    except Exception as exc:  # noqa: BLE001 - the report must carry the failure of the cable
        error = f"{type(exc).__name__}: {exc}"
    finally:
        try:
            held.release()
        except Exception as exc:  # noqa: BLE001 - the release must not hide the report
            error = error or f"the release of the cable failed: {type(exc).__name__}: {exc}"
        holder.clear()
        _note("the cable is released")
    passed = not error and len(reports) == len(steps)
    _emit(
        {
            "result": "pass" if passed else "stopped",
            "error": error,
            "gate_dir": str(gate),
            "steps_run": len(reports),
            "steps": reports,
        }
    )
    if error:
        _note(f"STOP: {error}")
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
