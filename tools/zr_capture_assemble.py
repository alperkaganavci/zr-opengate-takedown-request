#!/usr/bin/env python3
"""Assemble the piece files of one service-mode read into one file. No USB.

A segment reader (`tools/zr_segment_reader.py`) writes one file per piece to a
capture directory, named `read-0x<address>-<length>-<label>.bin`. The pieces of
one read can have different lengths, because the reader splits a piece in which
the memory changes. This tool puts all pieces of one read back together in
address order and reports the holes (ranges without a piece).

It reads capture files only. It writes one new local file. Capture files hold
camera memory: keep them in a gitignored directory (`captures/`, `payloads/`,
`keys/`), never in `docs/`, `tools/`, `tests/` or `notes/`. The tool prints
statistics only. It never prints memory bytes.
"""
from __future__ import annotations

import argparse
from collections.abc import Sequence
import hashlib
import json
from pathlib import Path
import re
import sys

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

SCHEMA = "zr-capture-assemble/v1"
PIECE_NAME = re.compile(r"^read-0x([0-9a-f]+)-(\d+)-([A-Za-z0-9_-]+)\.bin$")
TRACKED_DIRECTORIES = ("tools", "tests", "docs", "notes", ".claude", "lima")


class AssembleError(ValueError):
    """The pieces do not form the requested read."""


def segment_path(captures_dir: Path, address: int, length: int, label: str) -> Path:
    """Path of one piece file (the name rule of `tools/zr_usb_live.py`)."""
    return captures_dir / f"read-0x{address:x}-{length}-{label}.bin"


def output_is_safe(path: Path, repo_root: Path) -> bool:
    """False when the path is inside a directory that Git tracks."""
    try:
        parts = path.resolve().relative_to(repo_root.resolve()).parts
    except ValueError:
        return True
    return not parts or parts[0] not in TRACKED_DIRECTORIES


def collect_pieces(captures_dir: Path, *, label: str, start: int, length: int) -> list[tuple[int, int, Path]]:
    """All complete pieces of the label inside [start, start + length), by address."""
    pieces = []
    for path in captures_dir.glob(f"read-0x*-{label}.bin"):
        match = PIECE_NAME.match(path.name)
        if not match or match.group(3) != label:
            continue
        address, size = int(match.group(1), 16), int(match.group(2))
        if not start <= address < start + length:
            continue
        if size <= 0 or address + size > start + length:
            raise AssembleError(f"piece {path.name} is empty or goes past the end of the read")
        if not path.with_name(path.name + ".receipt.json").exists() or path.stat().st_size != size:
            raise AssembleError(f"piece {path.name} has no complete receipt or has the wrong size; "
                                "remove it and read it again")
        pieces.append((address, size, path))
    pieces.sort()
    for (address_a, size_a, path_a), (address_b, _, path_b) in zip(pieces, pieces[1:]):
        if address_a + size_a > address_b:
            raise AssembleError(f"pieces overlap: {path_a.name} and {path_b.name}")
    return pieces


def assemble(captures_dir: Path, *, label: str, start: int, length: int, allow_holes: bool = False,
             fill_byte: int = 0) -> tuple[bytes, list[tuple[int, int]]]:
    """Return the assembled bytes and the holes (address, length)."""
    if length <= 0:
        raise AssembleError("the length must be positive")
    if not 0 <= fill_byte <= 255:
        raise AssembleError("the fill byte must be 0 to 255")
    pieces = collect_pieces(captures_dir, label=label, start=start, length=length)
    holes: list[tuple[int, int]] = []
    parts: list[bytes] = []
    cursor = start
    end = start + length
    for address, size, path in pieces:
        if address > cursor:
            holes.append((cursor, address - cursor))
            parts.append(bytes([fill_byte]) * (address - cursor))
        parts.append(path.read_bytes())
        cursor = address + size
    if cursor < end:
        holes.append((cursor, end - cursor))
        parts.append(bytes([fill_byte]) * (end - cursor))
    if holes and not allow_holes:
        raise AssembleError(f"{len(holes)} hole(s) in this read; the first is at {holes[0][0]:#x} "
                            f"({holes[0][1]} bytes). Read again with the same command, or pass --allow-holes.")
    return b"".join(parts), holes


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--label", required=True, help="label of the read")
    parser.add_argument("--start", type=lambda s: int(s, 0), required=True, help="first address of the read")
    parser.add_argument("--length", type=lambda s: int(s, 0), required=True, help="total bytes of the read")
    parser.add_argument("--output", type=Path, required=True, help="new local file, for example captures/<label>.bin")
    parser.add_argument("--captures-dir", type=Path, default=None, help="default: captures/ in the repository")
    parser.add_argument("--allow-holes", action="store_true", help="fill holes with the fill byte")
    parser.add_argument("--fill-byte", type=lambda s: int(s, 0), default=0, help="fill byte for holes (default 0)")
    args = parser.parse_args(argv)
    repo_root = Path(__file__).resolve().parent.parent
    captures_dir = args.captures_dir if args.captures_dir is not None else repo_root / "captures"
    try:
        if args.output.exists():
            raise AssembleError(f"{args.output} exists; the tool does not overwrite a file")
        if not output_is_safe(args.output, repo_root):
            raise AssembleError("the output must not be inside a directory that Git tracks; "
                                "use captures/, payloads/ or keys/")
        data, holes = assemble(captures_dir, label=args.label, start=args.start, length=args.length,
                               allow_holes=args.allow_holes, fill_byte=args.fill_byte)
        with open(args.output, "xb") as out:
            out.write(data)
        args.output.chmod(0o600)
    except (AssembleError, OSError) as exc:
        print(json.dumps({"error": str(exc)}), file=sys.stderr)
        return 2
    print(json.dumps({"schema": SCHEMA, "output": str(args.output), "start": hex(args.start),
                      "length": args.length, "bytes": len(data),
                      "holes": [{"address": hex(a), "length": n} for a, n in holes],
                      "hole_bytes": sum(n for _, n in holes),
                      "sha256": hashlib.sha256(data).hexdigest()}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
