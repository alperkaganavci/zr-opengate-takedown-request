#!/usr/bin/env python3
"""Read a contiguous block of camera memory in pieces (approved read path only).

Each piece is one session through `tools.zr_usb_live.run_read` and goes to disk
at once. Pieces that are on disk are skipped, so an interrupted run continues
with the same command.

Memory that changes between the two reads of a chunk makes the piece fail. The
reader then repeats the piece up to `retries` times. If it still fails, it
tries `split` smaller pieces once each:

- all smaller pieces fail too: the whole piece moves. It becomes holes. The
  reader does not go deeper, so moving memory costs little time.
- some smaller pieces succeed: the reader repeats the procedure for the pieces
  that failed, down to `min_length`. A piece that still fails at that size is
  a hole of `min_length`.

At the first real error (time-out, stall, refusal, file error) the run stops
and reports the address. With `stop_after_seconds` the run stops cleanly
between two pieces when the time is over; the same command continues later.

With `--passes 1` each byte is read once, in half the time. Nothing compares
two reads, so memory that changes makes no hole and causes no retry. Use it
only for a capture against time: the file can hold two moments of the memory.

No USB code is in this module. The transport loader and the read function are
injected; the command line uses `tools.zr_usb_live`. The command line needs
`--approve-read`, because a memory read in service mode is a camera command
(`AGENTS.md` Rule 3).
"""
from __future__ import annotations

import argparse
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
import json
from pathlib import Path
import re
import sys
import time

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools import usb_service_protocol as proto  # noqa: E402  (pure standard library)

SCHEMA = "zr-segment-reader/v1"
LABEL_RE = re.compile(r"[A-Za-z0-9_-]+")
DEFAULT_RETRIES = 3
DEFAULT_SPLIT = 4
DEFAULT_MIN_LENGTH = 4096
DEFAULT_PASSES = 2          # 2: each chunk twice, both must agree. 1: each chunk once.

# Errors that stop the run. `proto.ProtocolConsistencyError` is a RuntimeError
# and is not in this tuple: it is the "memory changed" case.
READ_ERRORS = (proto.TransportError, proto.ProtocolStateError, proto.ProtocolFramingError,
               PermissionError, OSError)
TIME_LIMIT_MESSAGE = "time limit reached; run the same command again to continue"


class PlanError(ValueError):
    """The parameters do not form a valid read."""


class _Stopped(Exception):
    def __init__(self, address: int, error: object):
        super().__init__(str(error))
        self.address = address
        self.error = error


@dataclass(frozen=True)
class Plan:
    start: int
    length: int
    segment: int
    pieces: tuple[tuple[int, int], ...]

    @property
    def end(self) -> int:
        return self.start + self.length

    def as_dict(self) -> dict:
        return {"start": hex(self.start), "length": self.length, "segment": self.segment,
                "pieces": len(self.pieces), "end": hex(self.end)}


@dataclass
class Outcome:
    plan: Plan
    complete: bool = False
    read: list[tuple[int, int]] = field(default_factory=list)    # pieces read in this run
    skipped: int = 0                                               # pieces that were on disk before
    holes: list[tuple[int, int]] = field(default_factory=list)    # memory changed in every read
    attempts: int = 0                                              # read calls of this run
    stopped_at: int | None = None
    error: str | None = None
    seconds: float = 0.0
    passes: int = DEFAULT_PASSES     # how many times each byte was read

    def as_dict(self) -> dict:
        return {
            "schema": SCHEMA,
            **self.plan.as_dict(),
            "passes": self.passes,
            "complete": self.complete,
            "read": len(self.read),
            "read_bytes": sum(size for _, size in self.read),
            "skipped": self.skipped,
            "holes": [{"address": hex(a), "length": n} for a, n in self.holes],
            "hole_bytes": sum(size for _, size in self.holes),
            "attempts": self.attempts,
            "stopped_at": None if self.stopped_at is None else hex(self.stopped_at),
            "error": self.error,
            "seconds": round(self.seconds, 1),
        }


def build_plan(start: int, length: int, segment: int, *, split: int = DEFAULT_SPLIT,
               min_length: int = DEFAULT_MIN_LENGTH) -> Plan:
    """The pieces of one read before the first call. Validates the parameters."""
    if start < 0 or length <= 0 or segment <= 0:
        raise PlanError("start must be 0 or more; length and segment must be positive")
    if length % segment:
        raise PlanError("the length must be a positive multiple of the segment")
    if split < 2 or min_length < 1 or segment < min_length:
        raise PlanError("split must be 2 or more; min_length must be 1 or more and not above the segment")
    size = segment
    while size > min_length:
        if size % split:
            raise PlanError(f"the segment {segment} does not divide by {split} down to {min_length}")
        size //= split
    return Plan(start, length, segment, tuple((start + offset, segment) for offset in range(0, length, segment)))


def read_block(loader: Callable[[], object], reader: Callable[..., dict], capture_path: Callable[[int, int, str], Path],
               *, start: int, length: int, segment: int, label: str, retries: int = DEFAULT_RETRIES,
               split: int = DEFAULT_SPLIT, min_length: int = DEFAULT_MIN_LENGTH,
               stop_after_seconds: float | None = None,
               passes: int = DEFAULT_PASSES,
               progress: Callable[[Outcome, float], None] | None = None,
               clock: Callable[[], float] = time.monotonic) -> Outcome:
    """Read a block piece by piece. Return the outcome. Fail closed.

    loader: returns the USB handle. reader(usb, window=(start, end), address, length, label):
    reads one piece and writes it to disk; raises `proto.ProtocolConsistencyError`
    when the memory changes, and one of READ_ERRORS when the link fails. With
    `passes` 1 the reader gets the argument `passes=1` and reads each byte once.
    capture_path(address, length, label): the file of one piece.
    """
    if not LABEL_RE.fullmatch(label):
        raise PermissionError(f"invalid label: {label!r}")
    if retries < 0:
        raise PlanError("retries must be 0 or more")
    if passes not in (1, DEFAULT_PASSES):
        raise PlanError("passes must be 1 or 2")
    if stop_after_seconds is not None and stop_after_seconds <= 0:
        raise PlanError("the time limit must be positive")
    plan = build_plan(start, length, segment, split=split, min_length=min_length)
    usb = loader()
    outcome = Outcome(plan, passes=passes)
    t0 = clock()
    done_bytes = 0

    def on_disk(address: int, size: int) -> bool:
        path = capture_path(address, size, label)
        if not path.exists():
            return False
        if not path.with_name(path.name + ".receipt.json").exists() or path.stat().st_size != size:
            raise _Stopped(address, OSError(f"{path} exists without a complete receipt; remove it, then run again"))
        return True

    def attempt(address: int, size: int) -> bool:
        """One read call. True when the piece is on disk. False when the memory changed."""
        nonlocal done_bytes
        outcome.attempts += 1
        try:
            if passes == DEFAULT_PASSES:
                reader(usb, window=(plan.start, plan.end), address=address, length=size, label=label)
            else:
                reader(usb, window=(plan.start, plan.end), address=address, length=size, label=label,
                       passes=passes)
        except proto.ProtocolConsistencyError:
            return False
        except FileExistsError:
            outcome.skipped += 1              # another run wrote it in the meantime
        except READ_ERRORS as exc:
            raise _Stopped(address, exc) from exc
        else:
            outcome.read.append((address, size))
            if progress is not None:
                progress(outcome, done_bytes / plan.length)
        done_bytes += size
        return True

    def read_piece(address: int, size: int, deep: bool) -> bool:
        """True when the whole piece is on disk. False when it has holes."""
        nonlocal done_bytes
        if on_disk(address, size):
            outcome.skipped += 1
            done_bytes += size
            return True
        for _ in range(1 if deep else retries + 1):
            if attempt(address, size):
                return True
        if size // split < min_length:
            outcome.holes.append((address, size))
            return False
        sub = size // split
        results = [attempt(address + i * sub, sub) for i in range(split)]
        if not any(results):
            # the whole piece moves: stop here, so that moving memory costs little time
            outcome.holes.extend((address + i * sub, sub) for i in range(split))
            return False
        complete = True
        for i, ok in enumerate(results):
            if not ok:
                complete = read_piece(address + i * sub, sub, True) and complete
        return complete

    try:
        for index, (address, size) in enumerate(plan.pieces):
            if index and stop_after_seconds is not None and clock() - t0 >= stop_after_seconds:
                raise _Stopped(address, TIME_LIMIT_MESSAGE)
            read_piece(address, size, False)
    except _Stopped as stopped:
        outcome.complete = False
        outcome.stopped_at = stopped.address
        outcome.error = str(stopped.error)
    else:
        outcome.complete = True
    outcome.seconds = clock() - t0
    return outcome


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--start", type=lambda s: int(s, 0), required=True, help="first address of the read")
    parser.add_argument("--length", type=lambda s: int(s, 0), required=True, help="total bytes of the read")
    parser.add_argument("--segment", type=lambda s: int(s, 0), default=1 << 20, help="bytes per piece (default 1 MiB)")
    parser.add_argument("--label", required=True)
    parser.add_argument("--retries", type=int, default=DEFAULT_RETRIES,
                        help="repeats of a first-level piece in which the memory changes (default 3)")
    parser.add_argument("--split", type=int, default=DEFAULT_SPLIT,
                        help="number of smaller pieces for a piece that keeps changing (default 4)")
    parser.add_argument("--min-length", type=lambda s: int(s, 0), default=DEFAULT_MIN_LENGTH,
                        help="smallest piece; below it a changing piece is a hole (default 4096)")
    parser.add_argument("--stop-after", type=float, default=None,
                        help="stop cleanly between two pieces when this many seconds are over")
    parser.add_argument("--passes", type=int, choices=(1, DEFAULT_PASSES), default=DEFAULT_PASSES,
                        help="2 (default): each byte is read twice and must agree. 1: each byte is read once, "
                             "in half the time, for a capture against time")
    parser.add_argument("--summary-dir", type=Path, default=None, help="default: runs/usb/ in the repository")
    parser.add_argument("--dry-run", action="store_true", help="print the plan only, no USB")
    parser.add_argument("--approve-read", action="store_true", required=True,
                        help="the owner approved this read")
    parser.add_argument("--quiet", action="store_true", help="no progress lines")
    args = parser.parse_args(argv)

    repo_root = Path(__file__).resolve().parent.parent
    try:
        plan = build_plan(args.start, args.length, args.segment, split=args.split, min_length=args.min_length)
    except PlanError as exc:
        parser.error(str(exc))
    print(json.dumps(plan.as_dict()), flush=True)
    if args.dry_run:
        return 0

    from tools import zr_usb_live as live  # noqa: E402  (loads pyusb only now)

    summary_path = (args.summary_dir if args.summary_dir is not None else repo_root / "runs" / "usb") / f"read-{args.label}.json"
    began = [time.monotonic()]

    def progress(outcome: Outcome, fraction: float) -> None:
        now = time.monotonic()
        if not args.quiet and now - began[0] >= 10:
            began[0] = now
            print(f"{fraction:6.1%} of the read, {len(outcome.read)} pieces, {len(outcome.holes)} holes, "
                  f"{outcome.attempts} read calls", file=sys.stderr, flush=True)

    try:
        outcome = read_block(live._load_usb, live.run_read, live.default_capture_path,
                             start=args.start, length=args.length, segment=args.segment, label=args.label,
                             retries=args.retries, split=args.split, min_length=args.min_length,
                             stop_after_seconds=args.stop_after, passes=args.passes, progress=progress)
    except PlanError as exc:
        parser.error(str(exc))
    summary_path.parent.mkdir(parents=True, exist_ok=True)
    summary_path.write_text(json.dumps(outcome.as_dict(), indent=1) + "\n")
    print(json.dumps(outcome.as_dict()))
    if not outcome.complete:
        print(f"STOPPED at {outcome.stopped_at:#x}: {outcome.error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
