#!/usr/bin/env python3
"""Map the plaintext parts of Nikon ZR firmware packages. Read-only, no keys.

The ZR update package layout comes from the public Fenestra source
(host/repack.py, host/zr_plain_container.py, host/release_exact.py):

    [0x000, 0x020)  32 bytes   field H0 (role not known)
    [0x020, 0x120)  256 bytes  key envelope (RSAES-PKCS1-v1_5 wraps 48 bytes)
    [0x120, 0x220)  256 bytes  unknown block
    [0x220, 0x240)  32 bytes   H0 in reverse order
    [0x240, 0x254)  20 bytes   SHA-1(plain body || 8-byte suffix)
    [0x254, 0x260)  12 bytes   tail from the first digest byte
    [0x260, 0x280)  32 bytes   clear: 32 space characters
    [0x280, end)    AES-256-CTR ciphertext of the remaining body

This tool prints what is visible without a key. It does not decrypt, it does
not search for a key, and it writes nothing.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools.container_codec import (
    assert_safe_input_path,
    build_inner_container,
    inspect_inner_container,
    repair_inner_crcs,
    replace_component_fixed_size,
)

HEADER_END = 0x260
CLEAR_END = 0x280
SPACE_LABEL = b" " * 32
ENTROPY_WINDOW = 1024 * 1024
XOR_CHUNK = 4 * 1024 * 1024
ZERO_RUN = re.compile(rb"\x00{8,}")
RANDOM_ZERO_FRACTION = 1 / 256

HEADER_FIELDS = (
    ("H0", 0x000, 0x020),
    ("key envelope", 0x020, 0x120),
    ("unknown block", 0x120, 0x220),
    ("H0 reversed", 0x220, 0x240),
    ("SHA-1 digest", 0x240, 0x254),
    ("tail", 0x254, 0x260),
)
COMPARED_FIELDS = ("H0", "key envelope", "unknown block")


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def entropy(data: bytes) -> float:
    """Shannon entropy in bits per byte."""
    if not data:
        return 0.0
    total = len(data)
    result = 0.0
    for value in set(data):
        share = data.count(value) / total
        result -= share * math.log2(share)
    return result


def tail_from_digest(digest: bytes) -> bytes:
    """The tail rule from Fenestra host/repack.py: zr_tail."""
    state = digest[0]
    result = bytearray()
    for index in range(32):
        state = (214013 * state + 2531011) & 0xFFFFFFFF
        if index >= 20:
            result.append((state >> 16) & 0xFF)
    return bytes(result)


def file_sha256(handle) -> str:
    digest = hashlib.sha256()
    handle.seek(0)
    block = handle.read(XOR_CHUNK)
    while block:
        digest.update(block)
        block = handle.read(XOR_CHUNK)
    return digest.hexdigest()


def ciphertext_entropy(handle, size: int) -> list[float]:
    """Entropy of three windows: start, middle and end of the ciphertext."""
    length = size - CLEAR_END
    if length <= 0:
        return []
    starts = (0, max(0, length // 2 - ENTROPY_WINDOW // 2), max(0, length - ENTROPY_WINDOW))
    values = []
    for start in starts:
        handle.seek(CLEAR_END + start)
        values.append(round(entropy(handle.read(ENTROPY_WINDOW)), 5))
    return values


def inspect_package(path: Path) -> dict:
    size = path.stat().st_size
    with path.open("rb") as handle:
        head = handle.read(CLEAR_END)
        if len(head) < CLEAR_END:
            raise ValueError(f"{path.name}: {size} bytes, shorter than 0x{CLEAR_END:x}")
        fields = {name: head[start:end] for name, start, end in HEADER_FIELDS}
        return {
            "file": path.name,
            "bytes": size,
            "sha256": file_sha256(handle),
            "fields": {
                "H0": fields["H0"].hex(),
                "key envelope": block_summary(fields["key envelope"]),
                "unknown block": block_summary(fields["unknown block"]),
                "H0 reversed": fields["H0 reversed"].hex(),
                "SHA-1 digest": fields["SHA-1 digest"].hex(),
                "tail": fields["tail"].hex(),
            },
            "checks": {
                "H0 reversed matches": fields["H0 reversed"] == fields["H0"][::-1],
                "tail matches the digest rule": fields["tail"] == tail_from_digest(fields["SHA-1 digest"]),
                "clear label is 32 spaces": head[HEADER_END:CLEAR_END] == SPACE_LABEL,
            },
            "ciphertext": {
                "start": CLEAR_END,
                "bytes": size - CLEAR_END,
                "multiple_of_16": (size - CLEAR_END) % 16 == 0,
                "entropy_windows": ciphertext_entropy(handle, size),
            },
        }


def block_summary(block: bytes) -> dict:
    return {"sha256": sha256(block), "entropy": round(entropy(block), 4)}


def leading_zeros(data: bytes) -> int:
    return len(data) - len(data.lstrip(b"\x00"))


def trailing_zeros(data: bytes) -> int:
    return len(data) - len(data.rstrip(b"\x00"))


def compare_ciphertexts(first: Path, second: Path) -> dict:
    """XOR the two ciphertexts. Equal plaintext under one keystream gives zeros."""
    limit = min(first.stat().st_size, second.stat().st_size)
    compared = 0
    zero_bytes = 0
    runs = 0
    page_runs = 0
    longest = (0, -1)
    open_run_start = None

    def finish_run(start: int, length: int) -> None:
        nonlocal runs, page_runs, longest
        if length < 8:
            return
        runs += 1
        if length >= 4096:
            page_runs += 1
        if length > longest[0]:
            longest = (length, start)

    with first.open("rb") as a, second.open("rb") as b:
        a.seek(CLEAR_END)
        b.seek(CLEAR_END)
        position = CLEAR_END
        while position < limit:
            length = min(XOR_CHUNK, limit - position)
            diff = xor_bytes(a.read(length), b.read(length))
            zero_bytes += diff.count(0)
            compared += length

            # A run can start at the end of one chunk and end in the next one.
            consumed = 0
            if open_run_start is not None:
                consumed = leading_zeros(diff)
                if consumed == length:
                    position += length
                    continue
                finish_run(open_run_start, position + consumed - open_run_start)
                open_run_start = None
            trailing = trailing_zeros(diff)
            interior = diff[consumed:length - trailing]
            for match in ZERO_RUN.finditer(interior):
                finish_run(position + consumed + match.start(), match.end() - match.start())
            if trailing:
                open_run_start = position + length - trailing
            position += length

    if open_run_start is not None:
        finish_run(open_run_start, limit - open_run_start)

    return {
        "compared_bytes": compared,
        "zero_bytes": zero_bytes,
        "zero_fraction": zero_bytes / compared if compared else 0.0,
        "random_expectation": RANDOM_ZERO_FRACTION,
        "runs_of_8_or_more": runs,
        "runs_of_4096_or_more": page_runs,
        "longest_run": {"offset": longest[1], "length": longest[0]},
    }


def xor_bytes(a: bytes, b: bytes) -> bytes:
    value = int.from_bytes(a, "big") ^ int.from_bytes(b, "big")
    return value.to_bytes(len(a), "big")


def compare_headers(first: dict, second: dict) -> dict:
    return {name: first["fields"][name] == second["fields"][name] for name in COMPARED_FIELDS}


def print_report(report: dict) -> None:
    for item in report["packages"]:
        print(item["file"])
        print(f"  bytes: {item['bytes']}")
        print(f"  sha256: {item['sha256']}")
        print("  outer header: [0x000, 0x260) = 608 bytes, plaintext")
        for name, start, end in HEADER_FIELDS:
            value = item["fields"][name]
            shown = value if isinstance(value, str) else summarize_block(value)
            print(f"    [{start:#07x}, {end:#07x}) {name}: {shown}")
        for name, ok in item["checks"].items():
            print(f"    check: {name}: {'match' if ok else 'NO MATCH'}")
        cipher = item["ciphertext"]
        print("  body:")
        print("    [0x260, 0x280) clear label: 32 bytes")
        print(f"    [{cipher['start']:#07x}, {item['bytes']:#x}) ciphertext: {cipher['bytes']} bytes, "
              f"multiple of 16: {cipher['multiple_of_16']}")
        print(f"    ciphertext entropy (start, middle, end): {cipher['entropy_windows']}")
        print("  plaintext ranges: [0x000, 0x280)")
        print("  directory and components: encrypted, not readable without the key")
        print()
    for pair in report["pairs"]:
        print(f"Comparison: {pair['first']} and {pair['second']}")
        for name, same in pair["header_equal"].items():
            print(f"  header field {name} equal in both files: {same}")
        result = pair["ciphertext_xor"]
        print(f"  ciphertext bytes compared: {result['compared_bytes']}")
        print(f"  zero bytes in the XOR: {result['zero_bytes']} = {result['zero_fraction']:.4%} "
              f"(random expectation {result['random_expectation']:.4%})")
        print(f"  zero runs of 8 bytes or more: {result['runs_of_8_or_more']}")
        print(f"  zero runs of 4096 bytes or more: {result['runs_of_4096_or_more']}")
        print(f"  longest zero run: {result['longest_run']['length']} bytes "
              f"at file offset {result['longest_run']['offset']:#x}")
        print()


def summarize_block(block: dict) -> str:
    return f"sha256 {block['sha256'][:16]}..., entropy {block['entropy']} bits/byte"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("package", nargs="+", type=Path, help="Nikon ZR update package")
    parser.add_argument(
        "--plain",
        action="store_true",
        help="inspect synthetic/approved inner plaintext container(s)",
    )
    parser.add_argument("--json", action="store_true", help="print one JSON document")
    args = parser.parse_args(argv)

    if args.plain:
        results = []
        try:
            for path in args.package:
                assert_safe_input_path(path)
                results.append(inspect_inner_container(path.read_bytes(), require_crcs=True))
        except (OSError, ValueError) as error:
            print(f"error: {error}", file=sys.stderr)
            return 2
        if args.json:
            print(json.dumps({"packages": results}, indent=2))
        else:
            for item in results:
                print(
                    f"inner plaintext container: {item['bytes']} bytes,"
                    f" {item['component_count']} component(s)"
                )
                for row in item["components"]:
                    print(
                        f"  {row['name']}: offset={row['offset']}"
                        f" bytes_with_crc={row['bytes_with_crc']}"
                        f" payload={row['payload_bytes']} crc16={row['crc16_hex']}"
                        f" verified={row['crc16_verified']}"
                    )
                for name, ok in item["checks"].items():
                    print(f"  check {name}: {'match' if ok else 'NO MATCH'}")
        return 0

    try:
        entries = [(path, inspect_package(path)) for path in args.package]
    except (OSError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2

    pairs = []
    for index, (first_path, first) in enumerate(entries):
        for second_path, second in entries[index + 1:]:
            pairs.append({
                "first": first["file"],
                "second": second["file"],
                "header_equal": compare_headers(first, second),
                "ciphertext_xor": compare_ciphertexts(first_path, second_path),
            })
    report = {"packages": [item for _, item in entries], "pairs": pairs}

    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print_report(report)
    failed = [item["file"] for _, item in entries if not all(item["checks"].values())]
    if failed:
        print(f"error: a structural check failed: {', '.join(failed)}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
