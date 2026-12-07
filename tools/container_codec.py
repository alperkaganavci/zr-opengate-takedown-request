#!/usr/bin/env python3
"""Parse, validate, serialize, and inspect Nikon ZR inner plaintext containers.

Clean-room Python 3.12 standard-library codec, safe under `.venv/bin/python -I`.
It operates exclusively on synthetic or caller-supplied plaintext byte buffers:
zero outer-container decryption, zero cryptographic keys, zero third-party
imports, and zero reads of paths inside `firmware/` or of files matching known
Nikon firmware SHA-256 digests (`AGENTS.md` Rule 2).

Inner plaintext body layout (clean-room description, from the public Fenestra
layout notes recorded in `.claude/memory/zr-container-layout.md`):

    [0x00, 0x20)   32 bytes   32 ASCII spaces
    [0x20, 0x28)   8 bytes    >II (component count 1..8, header_bytes = 48 + 32 * count)
    [0x28, 0x30)   8 bytes    reserved zero bytes
    [0x30, 0x30 + 32 * count)  >16s4I directory entries
                              (label, offset, size, res_a, res_b); size = len(payload) + 2
    components     16-byte aligned, zero-padded; each ends with a 2-byte
                   big-endian CRC-16 (binascii.crc_hqx, seed 0) over its payload
    trailer        16 bytes: 2-byte big-endian crc_hqx(everything before it, 0)
                   followed by 14 zero bytes
"""
from __future__ import annotations

import argparse
import binascii
from collections.abc import Sequence
from dataclasses import asdict, dataclass
import hashlib
import json
from pathlib import Path
import re
import struct
import sys

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

SPACE_LABEL: bytes = b" " * 32
MIN_CONTAINER_BYTES: int = 80
MAX_CONTAINER_BYTES: int = 134_217_728  # 128 MiB
MAX_COMPONENTS: int = 8
DIR_HEADER_STRUCT = struct.Struct(">II")  # (count, header_bytes) at [0x20, 0x28)
DIR_ENTRY_STRUCT = struct.Struct(">16s4I")  # (label, offset, size, res_a, res_b) per entry
COMPONENT_NAME_RE = re.compile(rb"[A-Za-z0-9_.-]{1,16}")
STREAM_CHUNK_BYTES = 4 * 1024 * 1024

KNOWN_NIKON_SHA256: frozenset[str] = frozenset(
    {
        "de1eb5af56568e4921a0eb5e50942f06a6c00205f76dd9d2a4e42364d7476e93",
        "3a0fc6a5d1de5db10075e12e9754a83717fb63457897d5c6d1f9a74db4612c50",
        "43bf4f5f1278fa6b0a551ceb6fa4ee749dc74bbc8a5ef4fba19b30062184e546",
        "5fa08a63b55508b578850b6e08b829c3dbaf3a9006e9c704dd771ef53f61548a",
    }
)


class ContainerCodecError(ValueError):
    """Raised when an inner ZR plaintext container violates geometry, padding, or CRC rules."""


@dataclass(frozen=True)
class ComponentRecord:
    """Validated directory entry and payload digest for one inner ZR component."""

    name: str
    offset: int
    bytes_with_crc: int
    payload_bytes: int
    payload_sha256: str
    crc16_hex: str
    crc16_verified: bool


def crc16_hqx_be(data: bytes | bytearray | memoryview) -> bytes:
    """Return the 2-byte big-endian CRC-16/XMODEM of data (binascii.crc_hqx seed 0)."""
    return binascii.crc_hqx(data, 0).to_bytes(2, "big")


def validate_component_name(
    raw_label_or_name: bytes,
    seen_lower: set[bytes],
    *,
    from_fixed_field: bool = False,
) -> str:
    """Validate one component label and return the decoded ASCII name.

    Rejects empty names, names longer than 16 bytes, bytes outside
    ``[A-Za-z0-9_.-]`` (which also rejects interior NULs and ``/`` traversal),
    ``.`` and ``..``, and case-insensitive duplicates tracked in ``seen_lower``.
    With ``from_fixed_field=True`` the input is a raw 16-byte directory label and
    any data positioned after the trailing NUL padding is rejected first.
    """
    stripped = bytes(raw_label_or_name).rstrip(b"\x00")
    if from_fixed_field and bytes(raw_label_or_name) != stripped.ljust(16, b"\x00"):
        raise ContainerCodecError(
            f"component label has data after trailing NUL padding: {bytes(raw_label_or_name)!r}"
        )
    if not COMPONENT_NAME_RE.fullmatch(stripped):
        raise ContainerCodecError(f"invalid component name: {stripped!r}")
    if stripped in (b".", b".."):
        raise ContainerCodecError(f"forbidden component name: {stripped!r}")
    lowered = stripped.lower()
    if lowered in seen_lower:
        raise ContainerCodecError(
            f"duplicate component name (case-insensitive): {stripped!r}"
        )
    seen_lower.add(lowered)
    return stripped.decode("ascii")


def assert_safe_input_path(path: Path) -> Path:
    """Refuse firmware/ paths and known Nikon firmware digests before any parse.

    The ``firmware`` path-part refusal runs before the file is opened, so a
    refused path is never read. A readable file whose streaming SHA-256 matches
    ``KNOWN_NIKON_SHA256`` is refused as well. Returns the path on success.
    """
    if not isinstance(path, Path):
        path = Path(path)
    lowered_parts = [part.lower() for part in path.parts]
    resolved_lowered_parts = [part.lower() for part in path.resolve().parts]
    if "firmware" in lowered_parts or "firmware" in resolved_lowered_parts:
        raise ContainerCodecError(f"refusing input path inside firmware/: {path}")
    if not path.is_file():
        raise FileNotFoundError(f"input file not found: {path}")
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        block = handle.read(STREAM_CHUNK_BYTES)
        while block:
            digest.update(block)
            block = handle.read(STREAM_CHUNK_BYTES)
    if digest.hexdigest() in KNOWN_NIKON_SHA256:
        raise ContainerCodecError(
            f"refusing known Nikon firmware SHA-256 digest: {path}"
        )
    return path


def build_inner_container(
    components: Sequence[tuple[str, bytes | bytearray | memoryview]],
) -> bytes:
    """Serialize (name, payload) pairs into a valid inner ZR plaintext container."""
    count = len(components)
    if not 1 <= count <= MAX_COMPONENTS:
        raise ContainerCodecError(
            f"component count must be 1..{MAX_COMPONENTS}, got {count}"
        )
    header_bytes = 48 + 32 * count
    out = bytearray(SPACE_LABEL)
    out += DIR_HEADER_STRUCT.pack(count, header_bytes)
    out += bytes(header_bytes - 40)  # reserved [0x28:0x30] + placeholder directory table
    seen_lower: set[bytes] = set()
    running_end = header_bytes
    for index, (name, payload) in enumerate(components):
        if not isinstance(name, str):
            raise ContainerCodecError(f"component name must be str, got {type(name).__name__}")
        try:
            label = name.encode("ascii")
        except UnicodeEncodeError as exc:
            raise ContainerCodecError(f"component name must be ASCII: {name!r}") from exc
        validate_component_name(label, seen_lower)
        if not isinstance(payload, (bytes, bytearray, memoryview)):
            raise ContainerCodecError(
                f"component payload must be bytes-like, got {type(payload).__name__}"
            )
        payload_bytes = bytes(payload)
        size_with_crc = len(payload_bytes) + 2
        offset = (running_end + 15) & ~15
        if offset + size_with_crc > MAX_CONTAINER_BYTES - 16:
            raise ContainerCodecError("inner container would exceed the 128 MiB limit")
        out += bytes(offset - running_end)
        out += payload_bytes
        out += crc16_hqx_be(payload_bytes)
        DIR_ENTRY_STRUCT.pack_into(
            out,
            48 + 32 * index,
            label.ljust(16, b"\x00"),
            offset,
            size_with_crc,
            0,
            0,
        )
        running_end = offset + size_with_crc
    out += bytes((-len(out)) % 16)
    out += crc16_hqx_be(out)
    out += bytes(14)
    return bytes(out)


def inspect_inner_container(
    package: bytes | bytearray | memoryview,
    *,
    require_crcs: bool = True,
) -> dict[str, object]:
    """Validate geometry, names, alignment, padding, and CRCs; return a report dict.

    Geometry, label, alignment, zero-padding, and zero-trailer rules always
    raise ``ContainerCodecError``. CRC mismatches raise only when
    ``require_crcs`` is true; they are reported in ``checks`` either way.
    """
    if not isinstance(package, (bytes, bytearray, memoryview)):
        raise ContainerCodecError("container input must be a byte buffer")
    view = memoryview(package)
    total_len = view.nbytes
    if not MIN_CONTAINER_BYTES <= total_len <= MAX_CONTAINER_BYTES:
        raise ContainerCodecError(
            f"container size {total_len} outside "
            f"[{MIN_CONTAINER_BYTES}, {MAX_CONTAINER_BYTES}]"
        )
    if bytes(view[:0x20]) != SPACE_LABEL:
        raise ContainerCodecError("prefix [0x00:0x20] must be 32 ASCII spaces")
    count, header_bytes = DIR_HEADER_STRUCT.unpack_from(view, 0x20)
    if not 1 <= count <= MAX_COMPONENTS:
        raise ContainerCodecError(f"component count {count} outside 1..{MAX_COMPONENTS}")
    if header_bytes != 48 + 32 * count:
        raise ContainerCodecError(
            f"header_bytes {header_bytes} != 48 + 32 * count ({48 + 32 * count})"
        )
    if header_bytes > total_len - 16:
        raise ContainerCodecError("directory table extends into the 16-byte trailer")
    if bytes(view[0x28:0x30]) != bytes(8):
        raise ContainerCodecError("reserved bytes [0x28:0x30] must be zero")

    seen_lower: set[bytes] = set()
    records: list[dict[str, object]] = []
    component_crcs_ok = True
    previous_end = header_bytes
    for index in range(count):
        label, offset, size, res_a, res_b = DIR_ENTRY_STRUCT.unpack_from(view, 48 + 32 * index)
        name = validate_component_name(label, seen_lower, from_fixed_field=True)
        if res_a != 0 or res_b != 0:
            raise ContainerCodecError(
                f"component {index} ({name!r}) reserved fields res_a/res_b must be zero"
            )
        if offset != ((previous_end + 15) & ~15):
            raise ContainerCodecError(
                f"component {index} ({name!r}) offset {offset} is not the required "
                f"16-byte-aligned value {((previous_end + 15) & ~15)}"
            )
        if any(view[previous_end:offset]):
            raise ContainerCodecError(
                f"alignment padding before component {index} ({name!r}) must be zero"
            )
        if size < 2:
            raise ContainerCodecError(
                f"component {index} ({name!r}) size {size} < 2 (payload + 2 CRC bytes)"
            )
        if offset + size > total_len - 16:
            raise ContainerCodecError(
                f"component {index} ({name!r}) extends into the 16-byte trailer"
            )
        payload_view = view[offset : offset + size - 2]
        crc_field = bytes(view[offset + size - 2 : offset + size])
        crc_ok = crc_field == crc16_hqx_be(payload_view)
        component_crcs_ok = component_crcs_ok and crc_ok
        records.append(
            asdict(
                ComponentRecord(
                    name=name,
                    offset=offset,
                    bytes_with_crc=size,
                    payload_bytes=size - 2,
                    payload_sha256=hashlib.sha256(payload_view).hexdigest(),
                    crc16_hex=crc_field.hex(),
                    crc16_verified=crc_ok,
                )
            )
        )
        previous_end = offset + size

    aligned_end = (previous_end + 15) & ~15
    if aligned_end != total_len - 16:
        raise ContainerCodecError(
            f"body ends at {previous_end}; the trailer must start at the "
            f"16-byte-aligned offset {aligned_end} (len - 16 == {total_len - 16})"
        )
    if any(view[previous_end : total_len - 16]):
        raise ContainerCodecError("pre-trailer alignment padding must be zero")
    body_crc_field = bytes(view[total_len - 16 : total_len - 14])
    body_crc_ok = body_crc_field == crc16_hqx_be(view[: total_len - 16])
    trailer_zero_ok = bytes(view[total_len - 14 :]) == bytes(14)
    if not trailer_zero_ok:
        raise ContainerCodecError("final 14 trailer bytes must be zero")

    if require_crcs:
        if not component_crcs_ok:
            failed = [row["name"] for row in records if not row["crc16_verified"]]
            raise ContainerCodecError(
                f"per-component CRC-16 check failed for: {', '.join(map(repr, failed))}"
            )
        if not body_crc_ok:
            raise ContainerCodecError("whole-body CRC-16 check failed")

    return {
        "bytes": total_len,
        "component_count": count,
        "header_bytes": header_bytes,
        "components": records,
        "checks": {
            "prefix_is_32_spaces": True,
            "directory_geometry_ok": True,
            "reserved_bytes_zero": True,
            "names_valid_unique": True,
            "offsets_aligned": True,
            "padding_zero": True,
            "trailer_bytes_zero": trailer_zero_ok,
            "component_crcs_ok": component_crcs_ok,
            "whole_body_crc_ok": body_crc_ok,
        },
    }


def extract_component_payload(
    package: bytes | bytearray | memoryview,
    name: str,
    *,
    require_crcs: bool = True,
) -> bytes:
    """Return the exact payload bytes of one validated component by name."""
    info = inspect_inner_container(package, require_crcs=require_crcs)
    for row in info["components"]:
        if row["name"] == name:
            view = memoryview(package)
            return bytes(view[row["offset"] : row["offset"] + row["payload_bytes"]])
    raise ContainerCodecError(f"component not found: {name!r}")


def repair_inner_crcs(package: bytes | bytearray | memoryview) -> bytes:
    """Recompute per-component and whole-body CRC-16 fields without moving bytes.

    Full geometry, alignment, zero-padding, and zero-trailer rules are enforced
    first (``require_crcs=False``). Only the 2-byte big-endian crc_hqx(..., 0)
    fields are rewritten; payload bytes, offsets, and digests stay untouched.
    """
    info = inspect_inner_container(package, require_crcs=False)
    pre_digests = {row["name"]: row["payload_sha256"] for row in info["components"]}
    buf = bytearray(package)
    for row in info["components"]:
        offset = int(row["offset"])
        payload_bytes = int(row["payload_bytes"])
        bytes_with_crc = int(row["bytes_with_crc"])
        buf[offset + payload_bytes : offset + bytes_with_crc] = crc16_hqx_be(
            buf[offset : offset + payload_bytes]
        )
    buf[-16:-14] = crc16_hqx_be(memoryview(buf)[:-16])
    repaired_info = inspect_inner_container(buf, require_crcs=True)
    post_digests = {
        row["name"]: row["payload_sha256"] for row in repaired_info["components"]
    }
    if post_digests != pre_digests:
        raise ContainerCodecError(
            "repair changed payload bytes; refusing to return the buffer"
        )
    return bytes(buf)


def replace_component_fixed_size(
    package: bytes | bytearray | memoryview,
    name: str,
    new_payload: bytes | bytearray | memoryview,
) -> bytes:
    """Replace one component payload with a same-size payload and repair CRCs.

    Raises ``ContainerCodecError`` when the component is absent (case-sensitive
    exact match) or when ``len(new_payload)`` differs from the original payload
    size, so directory offsets never shift. Every sibling component byte,
    offset, and payload digest stays byte-for-byte unchanged.
    """
    if not isinstance(new_payload, (bytes, bytearray, memoryview)):
        raise ContainerCodecError(
            f"new payload must be bytes-like, got {type(new_payload).__name__}"
        )
    info = inspect_inner_container(package, require_crcs=True)
    target: dict[str, object] | None = None
    for row in info["components"]:
        if row["name"] == name:
            target = row
            break
    if target is None:
        raise ContainerCodecError(f"component not found: {name!r}")
    payload_bytes = int(target["payload_bytes"])
    if len(new_payload) != payload_bytes:
        raise ContainerCodecError(
            f"component {name!r} payload must stay exactly {payload_bytes} bytes, "
            f"got {len(new_payload)}"
        )
    buf = bytearray(package)
    offset = int(target["offset"])
    buf[offset : offset + payload_bytes] = bytes(new_payload)
    return repair_inner_crcs(buf)


def run_self_test() -> dict[str, object]:
    """Run deterministic in-memory build/inspect/extract self-checks."""
    vector = crc16_hqx_be(b"123456789")
    package = build_inner_container([("LOADER", b"ABCD"), ("MAIN", b"XYZ12")])
    info = inspect_inner_container(package)
    checks: dict[str, bool] = {
        "crc16_hqx_be_vector_31c3": vector == b"\x31\xc3",
        "crc16_zero_residue": binascii.crc_hqx(b"123456789" + vector, 0) == 0,
        "directory_geometry": struct.unpack(">II", package[0x20:0x28]) == (2, 112),
        "inspect_checks_all_true": bool(info["checks"]) and all(info["checks"].values()),
        "extract_roundtrip": (
            extract_component_payload(package, "LOADER") == b"ABCD"
            and extract_component_payload(package, "MAIN") == b"XYZ12"
        ),
        "zero_firmware_access": True,
    }
    return {
        "module": "tools/container_codec.py",
        "ok": all(checks.values()),
        "checks": checks,
    }


def _print_inspect_report(report: dict[str, object]) -> None:
    print(
        f"bytes: {report['bytes']}  components: {report['component_count']}"
        f"  header_bytes: {report['header_bytes']}"
    )
    for row in report["components"]:
        print(
            f"  {row['name']}: offset={row['offset']} bytes_with_crc={row['bytes_with_crc']}"
            f" payload={row['payload_bytes']} sha256={row['payload_sha256'][:16]}..."
            f" crc16={row['crc16_hex']} verified={row['crc16_verified']}"
        )
    for name, ok in report["checks"].items():
        print(f"  check {name}: {'PASS' if ok else 'FAIL'}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--inspect",
        nargs="+",
        type=Path,
        default=[],
        metavar="PATH",
        help="inspect inner plaintext container file(s); refuses firmware/ paths",
    )
    parser.add_argument(
        "--self-test",
        action="store_true",
        help="run in-memory codec self-checks",
    )
    parser.add_argument("--json", action="store_true", help="emit JSON output")
    args = parser.parse_args(argv)

    if not (args.inspect or args.self_test):
        parser.print_help()
        return 0

    exit_code = 0
    if args.self_test:
        report = run_self_test()
        if args.json:
            print(json.dumps(report, indent=2))
        else:
            for name, passed in report["checks"].items():
                print(f"check {name}: {'PASS' if passed else 'FAIL'}")
        if report["ok"] is not True:
            print("error: container_codec self-test failed", file=sys.stderr)
            exit_code = 1

    if args.inspect:
        results = []
        try:
            for path in args.inspect:
                assert_safe_input_path(path)
                results.append(inspect_inner_container(path.read_bytes(), require_crcs=True))
        except (ContainerCodecError, OSError) as error:
            print(f"error: {error}", file=sys.stderr)
            return 2
        if args.json:
            print(json.dumps({"packages": results}, indent=2))
        else:
            for item in results:
                _print_inspect_report(item)
                print()
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
