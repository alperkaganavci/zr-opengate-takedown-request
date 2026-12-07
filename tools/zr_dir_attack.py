#!/usr/bin/env python3
"""Known-plaintext structural attack on the Nikon ZR inner component directory.

Two Nikon ZR update packages (C 1.11 and C 2.00) use AES-256-CTR with one
keystream shared across versions, so the XOR of their ciphertexts equals the
XOR of their plaintexts at every aligned offset. This tool turns that
differential into the decrypted inner component directory of BOTH packages
(names, offsets, sizes) without ever recovering a key, decrypting a payload,
or writing firmware bytes.

Method (pure stdlib, read-only):

1. Outer-package structural checks (same rules as the Stage 0 inspection).
2. Differential head: XOR the first bytes of both ciphertexts. Directory
   fields are big-endian words at fixed positions, so each XOR word equals
   plaintext_field_111 XOR plaintext_field_200.
3. Algebraic enumeration (component count 1..8, header 48 + 32 * count,
   entries name/offset/size/reserved at 48 + 32 * i, size = payload + 2,
   16-byte alignment, 16-byte trailer): the application component has a
   publicly pinned C 1.11 payload size, and each candidate position must
   close BOTH container-length equations.
4. Boundary scan: the last differing byte before the application head marks
   the end of the last predecessor component that differs between versions;
   its trailing two-byte CRC-16 XOR pair fixes that component's size, and
   the next component offset follows from alignment. A candidate survives
   only when the whole following component span is byte-identical between
   versions.
5. Keystream-segment recovery over the directory span: keystream =
   ciphertext_111 XOR candidate_plaintext_111; the same segment decrypts the
   2.00 directory, and the attack is reported only when BOTH packages
   validate.

Recovered keystream bytes and decrypted directory bytes stay in the JSON
file under runs/ (gitignored). Standard output carries structural facts
only. Exit codes: 0 a candidate validated on both packages, 1 a structural
check failed or no candidate validated, 2 input or OS errors.
"""
from __future__ import annotations

import argparse
import json
import re
import struct
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from zr_pkg_diff import inspect_package  # shared outer-header checks

CLEAR_END = 0x280
CONTAINER_START = 0x260
DIR_HEADER_STRUCT = struct.Struct(">II")
COMPONENT_NAME_RE = re.compile(rb"[A-Za-z0-9_.-]{1,16}")
IO_CHUNK = 4 * 1024 * 1024
HEAD_SPAN = 4096
MAIN_HEAD_ZERO_SPAN = 0x1600
MAX_COMPONENTS = 8
TRAILER_BYTES = 16
ENTRY_BYTES = 32
NAME_BYTES = 16
SCAN_DELTA_LIMIT = 48
SCHEMA = "zr-dir-attack/v1"
DEFAULT_MAIN_PAYLOAD = 88_157_349
DEFAULT_OUT_DIR = Path("runs") / "zr200-diff" / "dir-attack"
# Known-plaintext name anchors. The C 1.10 name is a public Fenestra profile
# pin. Applying it against the C 1.10 package (recovered on 2026-11-28) fixes
# the C 1.11 name exactly ("eg2210_011100.b"), which then anchors the C 2.00
# name ("eg2210_0200i0.b"). The default anchor is that verified C 1.11 name.
APP_NAME_110 = "eg2210_0110k0.b"
APP_NAME_111 = "eg2210_011100.b"
DEFAULT_APP_NAME_ANCHOR = APP_NAME_111


def align16(value: int) -> int:
    return (value + 15) & ~15


def ct_read(path: Path, ct_offset: int, length: int) -> bytes:
    """Read ciphertext bytes; ciphertext offset 0 == file offset 0x280."""
    if length <= 0:
        return b""
    with path.open("rb") as handle:
        handle.seek(CLEAR_END + ct_offset)
        data = handle.read(length)
    if len(data) != length:
        raise ValueError(f"{path.name}: short read at ciphertext offset {ct_offset}")
    return data


def ct_xor(first: bytes, second: bytes) -> bytes:
    return bytes(a ^ b for a, b in zip(first, second))


def span_is_zero(first: Path, second: Path, start: int, end: int) -> bool:
    position = start
    while position < end:
        step = min(IO_CHUNK, end - position)
        data = ct_xor(ct_read(first, position, step), ct_read(second, position, step))
        if any(data):
            return False
        position += step
    return True


def be_word(data: bytes) -> int:
    return int.from_bytes(data, "big")


def entry_span(index: int) -> tuple[int, int]:
    """Ciphertext-relative span of one full directory entry (0-based)."""
    base = 16 + ENTRY_BYTES * index
    return base, base + ENTRY_BYTES


def solve_o_last(container_len: int, size_with_crc: int) -> int | None:
    """Unique 16-aligned offset whose component ends at the trailer."""
    low = container_len - TRAILER_BYTES - 15 - size_with_crc
    high = container_len - TRAILER_BYTES - size_with_crc
    candidate = align16(low)
    if low <= candidate <= high:
        return candidate
    return None


def enumerate_app_last(container_len_first: int, container_len_second: int,
                       diff_head: bytes, main_payload: int) -> list[dict]:
    """Hypothesis: the application sits at the last entry of a count-N table.

    For each count 1..8 the application offset follows uniquely from the
    1.11 container length, the 2.00 size follows from the size-field XOR,
    and the 2.00 container length must close exactly.
    """
    findings: list[dict] = []
    size_with_crc = main_payload + 2
    for count in range(1, MAX_COMPONENTS + 1):
        index = count - 1
        base, _ = entry_span(index)
        d_offset = be_word(diff_head[base + NAME_BYTES:base + NAME_BYTES + 4])
        d_size = be_word(diff_head[base + NAME_BYTES + 4:base + NAME_BYTES + 8])
        note: dict = {"count": count, "app_index": index}
        note["predecessor_fields_identical"] = all(
            diff_head[base_pred + NAME_BYTES:base_pred + NAME_BYTES + 8] == bytes(8)
            for base_pred in (entry_span(i)[0] for i in range(index))
        )
        offset = solve_o_last(container_len_first, size_with_crc)
        note["derived_offset"] = offset
        if offset is None:
            note["verdict"] = "rejected: no 16-aligned offset closes the 1.11 length"
            findings.append(note)
            continue
        size_second = size_with_crc ^ d_size
        closed = align16(offset + size_second) + TRAILER_BYTES == container_len_second
        note.update({
            "offset_field_xor": d_offset,
            "size_second": size_second,
            "growth": size_second - size_with_crc,
            "closes_second_length": closed,
        })
        if d_offset != 0:
            note["verdict"] = "rejected: offset field differs between versions"
        elif not note["predecessor_fields_identical"]:
            note["verdict"] = "rejected: a predecessor entry differs between versions"
        elif not closed:
            note["verdict"] = "rejected: 2.00 container length does not close"
        else:
            note["verdict"] = "accepted"
        findings.append(note)
    return findings


def quantify_app_mid(container_len_first: int, diff_head: bytes,
                     main_payload: int, offset_second_min: int) -> list[dict]:
    """Open alternatives: the application at entry 2 with trailing entries.

    With the application not last, the trailing entries add free sizes, so
    no unique solution exists. The tool quantifies the surviving parameter
    space instead of claiming one: the third entry's offset field must
    reproduce its observed XOR under the growth, which prunes candidate
    offsets; sampled windows estimate how many aligned offsets survive. Each
    survivor still leaves the trailing component sizes free within their
    alignment windows, so the family stays underdetermined.
    """
    size_with_crc = main_payload + 2
    size_second = size_with_crc ^ be_word(diff_head[100:104])
    growth = size_second - size_with_crc
    d_offset_3 = be_word(diff_head[128:132])
    low = offset_second_min + size_with_crc + 9
    high = container_len_first - TRAILER_BYTES - 2 - 9
    if growth <= 0 or growth % 16 or low > high:
        return [{"count": "4..8",
                 "verdict": "rejected: the growth does not permit trailing "
                            "entries on this input"}]
    window = 1 << 22
    sampled = 0
    windows = 0
    probe = align16(low)
    while probe < high and windows < 4:
        end = min(probe + window, high + 1)
        sampled += sum(1 for o in range(probe, end, 16)
                       if (o ^ (o + growth)) == d_offset_3)
        windows += 1
        probe = end
    if windows == 0:
        return [{"count": "4..8", "verdict": "rejected: empty offset range"}]
    estimate = sampled * max(1, round((high - low) / window / windows))
    return [{
        "count": "4..8",
        "verdict": "open: underdetermined family",
        "offset3_survivors_sampled": sampled,
        "windows_sampled": windows,
        "offset3_candidates_estimate": estimate,
        "offset3_range": [low, high],
        "offset3_xor_required": d_offset_3,
        "growth": growth,
        "note": "each surviving offset leaves the trailing component sizes "
                "free within their alignment windows; counts 5..8 add further "
                "free trailing sizes and are strictly more underdetermined",
    }]


def boundary_scan(first: Path, second: Path, main_start_ct: int,
                  scan_floor_ct: int) -> dict:
    """Locate the end of the last differing predecessor component.

    Binary-searches for the start of the zero differential stretch that ends
    at the application head, then tests candidate predecessor sizes by
    walking the CRC-pair position back over the last bytes. A candidate is
    valid when its CRC-16 XOR pair is nonzero, the alignment padding after
    it is zero, and the whole following component span is byte-identical
    between versions.
    """
    if span_is_zero(first, second, scan_floor_ct, main_start_ct):
        raise ValueError("no differing byte between the scan floor and the "
                         "application head")
    low, high = scan_floor_ct, main_start_ct
    while high - low > 1:
        mid = (low + high) // 2
        if span_is_zero(first, second, mid, main_start_ct):
            high = mid
        else:
            low = mid
    stretch_start = high
    last_nonzero = stretch_start - 1
    candidates = []
    for delta in range(SCAN_DELTA_LIMIT + 1):
        size_first = stretch_start - 112 - delta
        if size_first < 2:
            continue
        pair_start = stretch_start - 2 - delta
        pair = ct_xor(ct_read(first, pair_start, 2), ct_read(second, pair_start, 2))
        if pair[0] == 0 or pair[1] == 0:
            continue
        offset_next = align16(144 + size_first)
        pad0 = offset_next - 144 - size_first
        pad_zone = ct_xor(ct_read(first, pair_start + 2, max(0, stretch_start - pair_start - 2)),
                          ct_read(second, pair_start + 2, max(0, stretch_start - pair_start - 2)))
        if any(pad_zone):
            continue
        invariance_start = offset_next - 32
        invariance_end = main_start_ct - 15
        if invariance_end <= invariance_start:
            continue
        identical = span_is_zero(first, second, invariance_start, invariance_end)
        candidates.append({
            "delta": delta,
            "crc_pair_ct": [pair_start, pair_start + 2],
            "crc_pair_xor": pair.hex(),
            "size_first_component": size_first,
            "payload_first_component": size_first - 2,
            "offset_second_component": offset_next,
            "pad_before_second": pad0,
            "second_component_identical": identical,
        })
    surviving = [row for row in candidates if row["second_component_identical"]]
    return {
        "main_start_ct": main_start_ct,
        "main_head_zero_span": MAIN_HEAD_ZERO_SPAN,
        "last_differing_byte_ct": last_nonzero,
        "zero_stretch_start_ct": stretch_start,
        "deltas_tested": SCAN_DELTA_LIMIT + 1,
        "candidates": candidates,
        "surviving": surviving,
    }


def name_readings(diff_head: bytes, app_index: int,
                  anchor_name: str) -> dict:
    """Derive both application names from a known-plaintext anchor name.

    The anchor is a publicly pinned application component name for one of
    the two packages (default: the C 1.11 name that the C 1.10 anchor
    package resolves exactly). The second name follows from the name-field
    XOR: name_second = name_first XOR diff. Both readings must be valid
    component names.
    """
    base, _ = entry_span(app_index)
    d_name = diff_head[base:base + NAME_BYTES]
    name_first = anchor_name.encode("ascii")
    if len(name_first) > NAME_BYTES:
        return {"error": "the anchor name exceeds 16 bytes"}
    name_first_field = name_first.ljust(NAME_BYTES, b"\x00")
    name_second_field = bytes(a ^ b for a, b in zip(name_first_field, d_name))
    if not COMPONENT_NAME_RE.fullmatch(name_first.rstrip(b"\x00")):
        return {"error": "the anchor name is not a valid component name"}
    second = name_second_field.rstrip(b"\x00")
    if not COMPONENT_NAME_RE.fullmatch(second):
        return {"error": "the derived second name is not a valid component name"}
    differing = [i for i, value in enumerate(d_name) if value]
    return {
        "anchor_name": anchor_name,
        "name_first_package": name_first.rstrip(b"\x00").decode("ascii"),
        "name_second_package": second.decode("ascii"),
        "differing_positions": differing,
        "identical_positions": [i for i in range(NAME_BYTES) if d_name[i] == 0],
    }


def build_directory_plaintext(count: int, entries: list[dict],
                              names: list[bytes | None]) -> tuple[bytes, list[bool]]:
    """Serialize candidate 1.11 directory bytes with a known-byte mask.

    The buffer covers ciphertext offsets [0, 16 + 32 * count), i.e. the
    container span that holds the count/header word, the reserved bytes and
    every directory entry.
    """
    header = 48 + ENTRY_BYTES * count
    out = bytearray(header - 32)
    known = [True] * (header - 32)
    out[0:8] = DIR_HEADER_STRUCT.pack(count, header)
    for index, (entry, name) in enumerate(zip(entries, names)):
        base = 16 + ENTRY_BYTES * index
        if name is None:
            for offset in range(base, base + NAME_BYTES):
                known[offset] = False
        else:
            out[base:base + NAME_BYTES] = name.ljust(NAME_BYTES, b"\x00")
        out[base + NAME_BYTES:base + NAME_BYTES + 4] = struct.pack(">I", entry["offset"])
        out[base + NAME_BYTES + 4:base + NAME_BYTES + 8] = struct.pack(">I", entry["size"])
    return bytes(out), known


def validate_directory(count: int, entries: list[dict], container_len: int) -> dict:
    header = 48 + ENTRY_BYTES * count
    previous = header
    ok = True
    for entry in entries:
        if entry["offset"] != align16(previous) or entry["size"] < 2:
            ok = False
        previous = entry["offset"] + entry["size"]
    if align16(previous) != container_len - TRAILER_BYTES:
        ok = False
    return {
        "geometry_ok": ok,
        "header_bytes": header,
        "trailer_start": align16(previous),
        "pre_trailer_padding": align16(previous) - previous,
    }


def name_window_signature(diff_head: bytes, app_index: int) -> bool:
    """True when the entry's name-field differences form a version window.

    The application label carries the release characters; a version-window
    signature means every differing byte of the 16-byte name sits in the
    release-digit window [8, 12).
    """
    base, _ = entry_span(app_index)
    d_name = diff_head[base:base + NAME_BYTES]
    differing = [i for i, value in enumerate(d_name) if value]
    return bool(differing) and all(8 <= i < 12 for i in differing)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("first", type=Path, help="first Nikon ZR update package (C 1.11)")
    parser.add_argument("second", type=Path, help="second Nikon ZR update package (C 2.00)")
    parser.add_argument("--main-payload", type=int, default=DEFAULT_MAIN_PAYLOAD,
                        help="application payload size of the FIRST package")
    parser.add_argument("--app-name-anchor", default=DEFAULT_APP_NAME_ANCHOR,
                        help="known application component name of the FIRST "
                             "package (default: the C 1.11 name recovered "
                             "through the C 1.10 anchor package)")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT_DIR,
                        help="output directory under runs/ for the full JSON")
    parser.add_argument("--json", action="store_true",
                        help="print the summary as one JSON document")
    args = parser.parse_args(argv)

    inspections = []
    try:
        for path in (args.first, args.second):
            inspections.append(inspect_package(path))
        diff_head = ct_xor(ct_read(args.first, 0, HEAD_SPAN),
                           ct_read(args.second, 0, HEAD_SPAN))
    except (OSError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    failed = [item["file"] for item in inspections if not all(item["checks"].values())]
    if failed:
        print(f"error: a structural check failed: {', '.join(failed)}", file=sys.stderr)
        return 1

    len_first = inspections[0]["bytes"] - CONTAINER_START
    len_second = inspections[1]["bytes"] - CONTAINER_START
    if diff_head[:16] != bytes(16):
        print("error: the directory header bytes differ between packages; the "
              "shared-keystream premise fails on this input", file=sys.stderr)
        return 1

    findings = enumerate_app_last(len_first, len_second, diff_head, args.main_payload)
    accepted = [row for row in findings if row["verdict"] == "accepted"]
    boundary = None
    readings = None
    plaintext_first = plaintext_second = keystream = b""
    gap_positions: list[int] = []
    check_first = check_second = None
    mid_notes: list[dict] = []

    if len(accepted) > 1:
        preferred = [row for row in accepted
                     if name_window_signature(diff_head, row["app_index"])]
        if len(preferred) == 1:
            accepted = preferred
        elif len(preferred) > 1:
            readings = [
                dict(name_readings(diff_head, row["app_index"],
                                   args.app_name_anchor),
                     count=row["count"], app_index=row["app_index"])
                for row in preferred
            ]
            print("error: the pair has equal container lengths and several "
                  f"counts close: {[row['count'] for row in preferred]}; the "
                  "app-entry name signature does not single one out. Anchor "
                  "the pair with a size delta (for example C 1.10 against "
                  "C 2.00) or supply a C 1.11 anchor name.", file=sys.stderr)
            emit_report(args, inspections, diff_head, findings, mid_notes,
                        None, readings, None, None)
            return 1

    if accepted:
        best = accepted[0]
        count = best["count"]
        app_offset = best["derived_offset"]
        app_size = args.main_payload + 2
        main_start_ct = app_offset - 32
        try:
            if not span_is_zero(args.first, args.second, main_start_ct,
                                main_start_ct + MAIN_HEAD_ZERO_SPAN):
                raise ValueError("the application head is not byte-identical "
                                 "across versions; the boundary anchor is unsafe")
            scan = boundary_scan(args.first, args.second, main_start_ct, 16)
        except ValueError as error:
            print(f"error: {error}", file=sys.stderr)
            readings = name_readings(diff_head, count - 1, args.app_name_anchor)
            emit_report(args, inspections, diff_head, findings, mid_notes,
                        None, readings, None, None)
            return 1
        readings = name_readings(diff_head, count - 1, args.app_name_anchor)
        if not scan["surviving"]:
            print("error: no predecessor boundary candidate survived the "
                  "identical-component test; this pair cannot size the "
                  "predecessor components on its own", file=sys.stderr)
            emit_report(args, inspections, diff_head, findings, mid_notes,
                        None, readings, None, None, scan_full=scan)
            return 1
        try:
            boundary = scan["surviving"][-1]
            size_first = boundary["size_first_component"]
            offset_second = boundary["offset_second_component"]
            size_second_range = [app_offset - offset_second - 15,
                                 app_offset - offset_second]
            boundary["size_second_component_range"] = size_second_range
            entries_first = [
                {"offset": 144, "size": size_first},
                {"offset": offset_second, "size": size_second_range[1]},
                {"offset": app_offset, "size": app_size},
            ]
            entries_second = [
                {"offset": 144, "size": size_first},
                {"offset": offset_second, "size": size_second_range[1]},
                {"offset": app_offset, "size": best["size_second"]},
            ]
            check_first = validate_directory(count, entries_first, len_first)
            check_second = validate_directory(count, entries_second, len_second)
            if "error" not in readings:
                names_first = [None, None,
                               readings["name_first_package"].encode("ascii")]
                plaintext_first, known_mask = build_directory_plaintext(
                    count, entries_first, names_first)
                keystream = ct_xor(ct_read(args.first, 0, len(plaintext_first)),
                                   plaintext_first)
                plaintext_second = ct_xor(
                    ct_read(args.second, 0, len(plaintext_first)), keystream)
                gap_positions = [i for i, flag in enumerate(known_mask) if not flag]
                known_spans = []
                run_start = None
                for i, flag in enumerate(known_mask + [False]):
                    if flag and run_start is None:
                        run_start = i
                    elif not flag and run_start is not None:
                        known_spans.append([run_start, i])
                        run_start = None
                cipher_head_first = ct_read(args.first, 0, len(plaintext_first))
                size_field_ct = 16 + ENTRY_BYTES + NAME_BYTES + 4
                size_candidates = []
                for pad1 in range(16):
                    s1 = size_second_range[1] - pad1
                    word = struct.pack(">I", s1)
                    ks_word = ct_xor(cipher_head_first[size_field_ct:size_field_ct + 4],
                                     word)
                    size_candidates.append({
                        "pad_before_third": pad1,
                        "size_second_component": s1,
                        "keystream_at_size_field": ks_word.hex(),
                    })
            mid_notes = quantify_app_mid(len_first, diff_head,
                                         args.main_payload, offset_second + 16)
        except ValueError as error:
            print(f"error: {error}", file=sys.stderr)
            emit_report(args, inspections, diff_head, findings, mid_notes,
                        None, readings, None, None)
            return 1

    ok = bool(accepted and boundary and check_first and check_second
              and check_first["geometry_ok"] and check_second["geometry_ok"]
              and readings and "error" not in readings)
    extra = None
    if ok:
        extra = {
            "plaintext_first_hex": plaintext_first.hex(),
            "plaintext_second_hex": plaintext_second.hex(),
            "keystream_hex": keystream.hex(),
            "keystream_gap_positions": gap_positions,
            "keystream_known_spans_ct": known_spans,
            "size_field_candidates": size_candidates,
            "pad1_dependent_ct": list(range(size_field_ct, size_field_ct + 4)),
        }
    emit_report(args, inspections, diff_head, findings, mid_notes, boundary,
                readings, (check_first, check_second), extra,
                scan_full=scan if accepted else None)
    return 0 if ok else 1


def emit_report(args, inspections, diff_head, findings, mid_notes, boundary,
                readings, checks, extra=None, scan_full=None) -> None:
    """Write the full JSON under runs/ and print a structural summary."""
    out_dir = args.out
    out_dir.mkdir(parents=True, exist_ok=True)
    check_first, check_second = checks if checks else (None, None)
    report = {
        "schema": SCHEMA,
        "inputs": inspections,
        "container_lengths": {
            "first": inspections[0]["bytes"] - CONTAINER_START,
            "second": inspections[1]["bytes"] - CONTAINER_START,
        },
        "diff_head_nonzero": [
            {"ct": i, "xor": f"{value:#04x}"}
            for i, value in enumerate(diff_head) if value
        ],
        "enumeration_app_last": findings,
        "alternatives_app_not_last": mid_notes,
        "boundary_scan": scan_full,
        "boundary_scan_accepted": boundary,
        "name_readings": readings,
        "validation_first": check_first,
        "validation_second": check_second,
    }
    if extra:
        report.update(extra)
    report_path = out_dir / "dir-attack.json"
    with report_path.open("w", encoding="utf-8") as handle:
        json.dump(report, handle, indent=1)
        handle.write("\n")

    summary = {
        "schema": SCHEMA,
        "containers": report["container_lengths"],
        "accepted_app_last": [
            {"count": row["count"], "app_offset": row["derived_offset"],
             "app_size_second": row["size_second"], "growth": row["growth"]}
            for row in findings if row["verdict"] == "accepted"
        ],
        "boundary": None if boundary is None else {
            "size_first_component": boundary["size_first_component"],
            "offset_second_component": boundary["offset_second_component"],
            "size_second_component_range": boundary.get(
                "size_second_component_range"),
            "second_component_identical": boundary["second_component_identical"],
        },
        "names": readings,
        "validation_first": check_first,
        "validation_second": check_second,
        "report_file": str(report_path),
    }
    if args.json:
        print(json.dumps(summary, indent=2))
    else:
        print(f"containers: {report['container_lengths']}")
        for row in findings:
            print(f"count {row['count']}, app at entry {row['app_index']}: "
                  f"{row['verdict']}")
        for row in mid_notes:
            print(f"alternative (app not last): {row['verdict']}")
        if boundary is not None:
            print(f"boundary: first component {boundary['size_first_component']} "
                  f"bytes with payload {boundary['payload_first_component']}; "
                  f"second component at {boundary['offset_second_component']}, "
                  f"byte-identical between versions: "
                  f"{boundary['second_component_identical']}")
        if isinstance(readings, list):
            for row in readings:
                print(f"candidate names (count {row['count']}): "
                      f"{row['name_first_package']} / {row['name_second_package']}")
        elif readings and "error" not in readings:
            print(f"application names: {readings['name_first_package']} / "
                  f"{readings['name_second_package']}")
        print(f"validation (1.11): {check_first}")
        print(f"validation (2.00): {check_second}")
        print(f"full report: {report_path}")


if __name__ == "__main__":
    sys.exit(main())
