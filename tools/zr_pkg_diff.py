#!/usr/bin/env python3
"""Diff two Nikon ZR update packages by XORing their ciphertexts. No keys.

The ZR update packages use AES-256-CTR with one keystream shared across
versions, so the XOR of two ciphertexts equals the XOR of the two plaintexts
where offsets align. A zero XOR byte means the same plaintext byte in both
packages (unchanged). A nonzero XOR byte means a different plaintext byte
(changed). This tool only reads ciphertext bytes and computes statistics.
It never decrypts, never writes firmware bytes, and never prints firmware
content.

Segmentation has two layers:

- Run: a maximal span of adjacent bytes with the same class, zero
  (unchanged) or nonzero (changed). Adjacent equal-class bytes merge into
  one run, so a run boundary sits exactly where the class flips. Runs of
  both kinds with at least --min-run bytes (default 64) go into the run
  map, each with its length and its nonzero-byte density.
- Region: changed runs whose separating unchanged gaps are below
  --region-gap bytes (default 4096) merge into one region. A region can
  contain unchanged interior bytes, so its density (nonzero bytes over the
  whole span) is a real density and not always 1.0.

Offsets: "offset" is relative to the ciphertext start. The first ciphertext
byte sits at file offset 0x280 (640); "file_offset" is the absolute offset
inside each package file. Lengths are byte counts.

Output: the full run map JSON goes to --out (default under runs/), the
top-level summary goes to stdout. Exit codes: 0 success, 1 a package failed
its outer-header structural checks, 2 input or OS errors.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

HEADER_END = 0x260
CLEAR_END = 0x280
SPACE_LABEL = b" " * 32
XOR_CHUNK = 4 * 1024 * 1024
ZERO_RUN_RE = re.compile(rb"\x00+")
RANDOM_ZERO_FRACTION = 1 / 256
DEFAULT_MIN_RUN = 64
DEFAULT_REGION_GAP = 4096
SCHEMA = "zr-pkg-diff-runmap/v1"
SIZE_BUCKETS = (1, 8, 64, 4096)

HEADER_FIELDS = (
    ("H0", 0x000, 0x020),
    ("key envelope", 0x020, 0x120),
    ("unknown block", 0x120, 0x220),
    ("H0 reversed", 0x220, 0x240),
    ("SHA-1 digest", 0x240, 0x254),
    ("tail", 0x254, 0x260),
)
COMPARED_FIELDS = ("H0", "key envelope", "unknown block")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(XOR_CHUNK), b""):
            digest.update(block)
    return digest.hexdigest()


def tail_from_digest(digest: bytes) -> bytes:
    """The 12-byte tail rule: a generator expands the first digest byte."""
    state = digest[0]
    result = bytearray()
    for index in range(32):
        state = (214013 * state + 2531011) & 0xFFFFFFFF
        if index >= 20:
            result.append((state >> 16) & 0xFF)
    return bytes(result)


def inspect_package(path: Path) -> dict:
    """Outer-header read-only inspection, same checks as the Stage 0 tool."""
    size = path.stat().st_size
    with path.open("rb") as handle:
        head = handle.read(CLEAR_END)
        if len(head) < CLEAR_END:
            raise ValueError(f"{path.name}: {size} bytes, shorter than {CLEAR_END}")
        fields = {name: head[start:end] for name, start, end in HEADER_FIELDS}
    cipher_bytes = size - CLEAR_END
    if cipher_bytes <= 0:
        raise ValueError(f"{path.name}: no ciphertext bytes after offset {CLEAR_END}")
    checks = {
        "H0 reversed matches": fields["H0 reversed"] == fields["H0"][::-1],
        "tail matches the digest rule": fields["tail"] == tail_from_digest(fields["SHA-1 digest"]),
        "clear label is 32 spaces": head[HEADER_END:CLEAR_END] == SPACE_LABEL,
        "ciphertext is a multiple of 16": cipher_bytes % 16 == 0,
    }
    return {
        "file": path.name,
        "path": str(path),
        "bytes": size,
        "sha256": sha256_file(path),
        "fields": {name: value.hex() for name, value in fields.items()},
        "checks": checks,
        "ciphertext": {"start": CLEAR_END, "bytes": cipher_bytes},
    }


def xor_bytes(a: bytes, b: bytes) -> bytes:
    value = int.from_bytes(a, "big") ^ int.from_bytes(b, "big")
    return value.to_bytes(len(a), "big")


def leading_zeros(data: bytes) -> int:
    return len(data) - len(data.lstrip(b"\x00"))


def trailing_zeros(data: bytes) -> int:
    return len(data) - len(data.rstrip(b"\x00"))


class RunCollector:
    """Streams byte-class runs and merged changed regions from XOR chunks."""

    def __init__(self, min_run: int, region_gap: int, clear_end: int) -> None:
        self.min_run = min_run
        self.region_gap = region_gap
        self.clear_end = clear_end
        self.kind: str | None = None  # "unchanged" or "changed"
        self.start = 0
        self.end = 0
        self.runs: list[dict] = []
        self.regions: list[dict] = []
        self.longest = {"unchanged": (0, -1), "changed": (0, -1)}
        self.kept = {"unchanged": 0, "changed": 0}
        self.buckets = {
            kind: {f"ge_{size}": 0 for size in SIZE_BUCKETS}
            for kind in ("unchanged", "changed")
        }
        self.total_runs = {"unchanged": 0, "changed": 0}
        self.last_changed_end: int | None = None

    def close_run(self) -> None:
        kind, start, end = self.kind, self.start, self.end
        if kind is None:
            return
        length = end - start
        self.total_runs[kind] += 1
        for size in SIZE_BUCKETS:
            if length >= size:
                self.buckets[kind][f"ge_{size}"] += 1
        if length > self.longest[kind][0]:
            self.longest[kind] = (length, start)
        if kind == "changed":
            extendable = (
                self.regions
                and self.last_changed_end is not None
                and start - self.last_changed_end < self.region_gap
            )
            if extendable:
                region = self.regions[-1]
                region["length"] = end - region["offset"]
                region["nonzero_bytes"] += length
                region["density"] = region["nonzero_bytes"] / region["length"]
                region["changed_runs"] += 1
            else:
                self.regions.append({
                    "offset": start,
                    "file_offset": self.clear_end + start,
                    "length": length,
                    "nonzero_bytes": length,
                    "density": 1.0,
                    "changed_runs": 1,
                })
            self.last_changed_end = end
            if length >= self.min_run:
                self.runs.append({
                    "kind": kind,
                    "offset": start,
                    "file_offset": self.clear_end + start,
                    "length": length,
                    "nonzero_bytes": length,
                    "density": 1.0,
                })
                self.kept[kind] += 1
        else:
            if length >= self.min_run:
                self.runs.append({
                    "kind": kind,
                    "offset": start,
                    "file_offset": self.clear_end + start,
                    "length": length,
                    "nonzero_bytes": 0,
                    "density": 0.0,
                })
                self.kept[kind] += 1
        self.kind = None

    def feed(self, kind: str, start: int, end: int) -> None:
        if end <= start:
            return
        if self.kind == kind:
            self.end = end
            return
        self.close_run()
        self.kind = kind
        self.start = start
        self.end = end

    def finish(self) -> None:
        self.close_run()

    def add_chunk(self, diff: bytes, base: int) -> None:
        length = len(diff)
        lead = leading_zeros(diff)
        trail = trailing_zeros(diff)
        if lead == length:
            self.feed("unchanged", base, base + length)
            return
        if lead:
            self.feed("unchanged", base, base + lead)
        interior_start = lead
        interior_end = length - trail
        position = base + interior_start
        cursor = 0
        for match in ZERO_RUN_RE.finditer(diff[interior_start:interior_end]):
            begin, finish = match.start(), match.end()
            if begin > cursor:
                self.feed("changed", position + cursor, position + begin)
            self.feed("unchanged", position + begin, position + finish)
            cursor = finish
        if cursor < interior_end - interior_start:
            self.feed("changed", position + cursor, base + interior_end)
        if trail:
            self.feed("unchanged", base + interior_end, base + length)


def diff_ciphertexts(first: Path, second: Path, min_run: int, region_gap: int) -> dict:
    """XOR the two ciphertexts and segment the result into runs and regions."""
    size_first = first.stat().st_size
    size_second = second.stat().st_size
    limit = min(size_first, size_second)
    collector = RunCollector(min_run, region_gap, CLEAR_END)
    compared = 0
    equal_bytes = 0
    with first.open("rb") as handle_a, second.open("rb") as handle_b:
        handle_a.seek(CLEAR_END)
        handle_b.seek(CLEAR_END)
        base = 0
        while CLEAR_END + base < limit:
            length = min(XOR_CHUNK, limit - CLEAR_END - base)
            diff = xor_bytes(handle_a.read(length), handle_b.read(length))
            equal_bytes += diff.count(0)
            compared += length
            collector.add_chunk(diff, base)
            base += length
    collector.finish()

    changed_bytes = compared - equal_bytes
    return {
        "compared_bytes": compared,
        "tail_uncompared_bytes": abs(size_first - size_second),
        "equal_bytes": equal_bytes,
        "equal_fraction": equal_bytes / compared if compared else 0.0,
        "changed_bytes": changed_bytes,
        "changed_fraction": changed_bytes / compared if compared else 0.0,
        "random_expectation": RANDOM_ZERO_FRACTION,
        "runs_total": collector.total_runs,
        "runs_kept": collector.kept,
        "runs_by_size_bucket": collector.buckets,
        "longest_run": {
            kind: {
                "length": collector.longest[kind][0],
                "offset": collector.longest[kind][1],
                "file_offset": CLEAR_END + collector.longest[kind][1]
                if collector.longest[kind][1] >= 0 else None,
            }
            for kind in ("unchanged", "changed")
        },
        "regions_total": len(collector.regions),
        "runs": collector.runs,
        "regions": collector.regions,
    }


def compare_headers(first: dict, second: dict) -> dict:
    return {name: first["fields"][name] == second["fields"][name] for name in COMPARED_FIELDS}


def build_summary(result: dict, header_equal: dict) -> dict:
    top_regions = sorted(
        result["regions"], key=lambda region: (-region["nonzero_bytes"], region["offset"])
    )[:10]
    return {
        "compared_bytes": result["compared_bytes"],
        "tail_uncompared_bytes": result["tail_uncompared_bytes"],
        "equal_bytes": result["equal_bytes"],
        "equal_fraction": result["equal_fraction"],
        "changed_bytes": result["changed_bytes"],
        "changed_fraction": result["changed_fraction"],
        "random_expectation": result["random_expectation"],
        "runs_total": result["runs_total"],
        "runs_kept": result["runs_kept"],
        "runs_by_size_bucket": result["runs_by_size_bucket"],
        "longest_run": result["longest_run"],
        "regions_total": result["regions_total"],
        "top_regions_by_nonzero_bytes": top_regions,
        "header_equal": header_equal,
    }


def print_summary(inspections: list[dict], header_equal: dict, result: dict) -> None:
    for item in inspections:
        failed = [name for name, ok in item["checks"].items() if not ok]
        state = "FAILED: " + ", ".join(failed) if failed else "structural checks pass"
        print(f"{item['file']}: {item['bytes']} bytes, sha256 {item['sha256'][:16]}..., "
              f"ciphertext {item['ciphertext']['bytes']} bytes from file offset {CLEAR_END}, {state}")
    print("header fields equal in both packages: " + ", ".join(
        f"{name}: {str(equal).lower()}" for name, equal in header_equal.items()))
    print(f"compared ciphertext bytes: {result['compared_bytes']} "
          f"(uncompared tail of the larger package: {result['tail_uncompared_bytes']} bytes)")
    print(f"changed bytes: {result['changed_bytes']} = {result['changed_fraction']:.4%}")
    print(f"equal (zero) bytes: {result['equal_bytes']} = {result['equal_fraction']:.4%} "
          f"(random expectation {result['random_expectation']:.4%})")
    for kind in ("changed", "unchanged"):
        buckets = result["runs_by_size_bucket"][kind]
        longest = result["longest_run"][kind]
        print(f"{kind} runs: {result['runs_total'][kind]} total, "
              f"{result['runs_kept'][kind]} at >= 64 bytes, "
              f"{buckets['ge_4096']} at >= 4096 bytes, longest {longest['length']} bytes "
              f"at ciphertext offset {longest['offset']} "
              f"(file offset {longest['file_offset']})")
    print(f"merged changed regions (gap < 4096 bytes): {result['regions_total']}")
    print("top 10 changed regions by nonzero bytes (offset, length, density, runs merged):")
    top_regions = sorted(
        result["regions"], key=lambda region: (-region["nonzero_bytes"], region["offset"])
    )[:10]
    for region in top_regions:
        print(f"  ciphertext offset {region['offset']} (file offset {region['file_offset']}): "
              f"{region['length']} bytes, density {region['density']:.4f}, "
              f"{region['changed_runs']} run(s)")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("first", type=Path, help="first Nikon ZR update package")
    parser.add_argument("second", type=Path, help="second Nikon ZR update package")
    parser.add_argument(
        "--out", type=Path, default=None,
        help="run map JSON output path (default under runs/)",
    )
    parser.add_argument("--min-run", type=int, default=DEFAULT_MIN_RUN,
                        help=f"report runs of at least this many bytes (default {DEFAULT_MIN_RUN})")
    parser.add_argument("--region-gap", type=int, default=DEFAULT_REGION_GAP,
                        help=f"merge changed runs separated by fewer bytes "
                             f"(default {DEFAULT_REGION_GAP})")
    parser.add_argument("--json", action="store_true",
                        help="print the summary as one JSON document")
    args = parser.parse_args(argv)

    if args.min_run < 1 or args.region_gap < 0:
        print("error: --min-run must be >= 1 and --region-gap must be >= 0", file=sys.stderr)
        return 2

    inspections: list[dict] = []
    try:
        for path in (args.first, args.second):
            inspections.append(inspect_package(path))
    except (OSError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2

    failed = [item["file"] for item in inspections if not all(item["checks"].values())]
    if failed:
        print(f"error: a structural check failed: {', '.join(failed)}", file=sys.stderr)
        return 1

    header_equal = compare_headers(inspections[0], inspections[1])
    result = diff_ciphertexts(args.first, args.second, args.min_run, args.region_gap)
    summary = build_summary(result, header_equal)

    if args.out is None:
        pair = f"{args.first.stem}-vs-{args.second.stem}"
        args.out = Path("runs") / "zr-pkg-diff" / f"{pair}.json"
    try:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        run_map = {
            "schema": SCHEMA,
            "inputs": inspections,
            "header_equal": header_equal,
            "parameters": {
                "min_run": args.min_run,
                "region_gap": args.region_gap,
                "chunk_bytes": XOR_CHUNK,
            },
            "summary": summary,
            "runs": result["runs"],
            "regions": result["regions"],
        }
        with args.out.open("w", encoding="utf-8") as handle:
            json.dump(run_map, handle, indent=1)
            handle.write("\n")
    except OSError as error:
        print(f"error: cannot write run map: {error}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(summary, indent=2))
    else:
        print_summary(inspections, header_equal, result)
    print(f"run map written: {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
