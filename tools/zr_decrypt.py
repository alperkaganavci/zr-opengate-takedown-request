#!/usr/bin/env python3
"""Decrypt Nikon ZR update packages with the package key. Local and offline.

`AGENTS.md` Rule 2: the owner approves each decryption. The command line needs
`--approve-decrypt`.

The tool does four steps:

1. It reads the package and one key file of 48 bytes: the 32-byte AES-256 key,
   then the 16-byte counter block of file offset 0x260.
2. It decrypts from file offset 0x260 to the end with AES-256-CTR. The counter
   is one big-endian 128-bit integer that counts blocks of 16 bytes from file
   offset 0x260. The first 32 bytes (0x260 to 0x27F) are clear.
3. It reads the directory of the inner container. It checks the CRC-16 of every
   component and the CRC-16 of the whole inner container.
4. When all checks pass, it writes every component and the inner container to a
   new folder. The folder must be ignored by Git (for example `payloads/`).

The tool never prints key bytes. It writes nothing when one check fails.

    .venv/bin/python -I tools/zr_decrypt.py --key keys/KEY_FILE --out payloads/NAME \
        --approve-decrypt firmware/PACKAGE.bin
"""
from __future__ import annotations

import argparse
import binascii
from collections.abc import Sequence
import hashlib
import json
from pathlib import Path
import re
import struct
import subprocess
import sys

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

HEADER_END = 0x260            # the inner container starts here (clear)
CLEAR_END = 0x280             # AES-CTR ciphertext starts here (counter + 2)
BLOCK_BYTES = 16
KEY_BYTES = 32
COUNTER_BYTES = 16
MATERIAL_BYTES = KEY_BYTES + COUNTER_BYTES
MAX_COMPONENTS = 64
SPACE_LABEL = b" " * 32
NAME_RE = re.compile(rb"[A-Za-z0-9_.-]{1,16}")

SCHEMA = "zr-decrypt/v1"


class DecryptError(ValueError):
    """The package or the key material is not valid for the tool."""


def crc16(data: bytes | bytearray | memoryview) -> bytes:
    """The 2-byte big-endian CRC-16/XMODEM (binascii.crc_hqx, seed 0)."""
    return binascii.crc_hqx(data, 0).to_bytes(2, "big")


def decrypt_body(package: bytes, material: bytes) -> bytes:
    """Return the inner container: the plaintext of file offsets 0x260 to the end."""
    if len(material) != MATERIAL_BYTES:
        raise DecryptError(f"the key file must hold {MATERIAL_BYTES} bytes, not {len(material)}")
    if len(package) < CLEAR_END:
        raise DecryptError(f"the package is too short: {len(package)} bytes")
    key, counter = material[:KEY_BYTES], material[KEY_BYTES:]
    decryptor = Cipher(algorithms.AES(key), modes.CTR(counter)).decryptor()
    inner = bytearray(decryptor.update(package[HEADER_END:]) + decryptor.finalize())
    inner[:CLEAR_END - HEADER_END] = package[HEADER_END:CLEAR_END]       # these 32 bytes are clear
    return bytes(inner)


def parse_inner(inner: bytes) -> dict:
    """Read the directory and check every rule that does not stop the parse.

    The report holds the result of each rule. A rule that fails makes `all_ok` false.
    """
    report: dict[str, object] = {"bytes": len(inner), "checks": {}, "components": []}
    checks: dict[str, bool] = report["checks"]          # type: ignore[assignment]
    components: list[dict] = report["components"]       # type: ignore[assignment]
    checks["prefix_is_32_spaces"] = inner[:0x20] == SPACE_LABEL
    if len(inner) < 0x30 + 16:
        raise DecryptError(f"the inner container is too short: {len(inner)} bytes")
    count, header_bytes, reserved_a, reserved_b = struct.unpack_from(">IIII", inner, 0x20)
    report.update(component_count=count, header_bytes=header_bytes)
    checks["component_count_in_range"] = 1 <= count <= MAX_COMPONENTS
    if not checks["component_count_in_range"]:
        raise DecryptError(f"the directory does not decode: component count {count}")
    checks["header_bytes_ok"] = header_bytes == 48 + 32 * count
    checks["reserved_bytes_zero"] = reserved_a == 0 and reserved_b == 0
    if header_bytes > len(inner) - 16:
        raise DecryptError("the directory extends into the 16-byte trailer")
    names: list[str] = []
    aligned, padding_zero, geometry_ok, crcs_ok = True, True, True, True
    previous_end = header_bytes
    for index in range(count):
        label, offset, size, res_a, res_b = struct.unpack_from(">16s4I", inner, 48 + 32 * index)
        name_bytes = label.rstrip(b"\x00")
        name = name_bytes.decode("ascii", "replace")
        if not NAME_RE.fullmatch(name_bytes) or name_bytes.ljust(16, b"\x00") != label:
            raise DecryptError(f"the directory does not decode: component name {label!r}")
        names.append(name)
        if offset < previous_end or size < 2 or offset + size > len(inner) - 16:
            geometry_ok = False
        aligned = aligned and offset % BLOCK_BYTES == 0
        padding_zero = padding_zero and not any(inner[previous_end:min(offset, len(inner) - 16)])
        payload = inner[offset:offset + size - 2]
        crc_field = inner[offset + size - 2:offset + size]
        crc_ok = len(payload) == size - 2 and crc_field == crc16(payload)
        crcs_ok = crcs_ok and crc_ok
        components.append({
            "name": name,
            "file_offset": HEADER_END + offset,
            "bytes_with_crc": size,
            "payload_bytes": size - 2,
            "sha256": hashlib.sha256(payload).hexdigest(),
            "crc16_hex": crc_field.hex(),
            "crc16_ok": crc_ok,
        })
        previous_end = offset + size
    checks["names_unique"] = len({n.lower() for n in names}) == len(names)
    checks["geometry_ok"] = geometry_ok
    checks["offsets_multiple_of_16"] = aligned
    checks["padding_between_components_zero"] = padding_zero
    trailer_start = len(inner) - 16
    checks["padding_before_trailer_zero"] = not any(inner[previous_end:trailer_start]) and previous_end <= trailer_start
    checks["trailer_reserved_zero"] = not any(inner[trailer_start + 2:])
    body_crc = inner[trailer_start:trailer_start + 2]
    checks["component_crcs_ok"] = crcs_ok
    checks["whole_body_crc_ok"] = body_crc == crc16(inner[:trailer_start])
    # The alignment is a property of the package version, not a rule: ZR 2.00
    # pads the components to 16 bytes, other packages can pack them continuously.
    report["layout"] = "aligned" if aligned else "continuous"
    report["all_ok"] = all(ok for name, ok in checks.items() if name != "offsets_multiple_of_16")
    return report


def decrypt_package(package: bytes, material: bytes) -> tuple[dict, dict[str, bytes]]:
    """Decrypt one package. Return (report, components by name). Fails closed only on bad input."""
    inner = decrypt_body(package, material)
    report = parse_inner(inner)
    report["package_bytes"] = len(package)
    report["package_sha256"] = hashlib.sha256(package).hexdigest()
    components = {row["name"]: inner[row["file_offset"] - HEADER_END:
                                      row["file_offset"] - HEADER_END + row["payload_bytes"]]
                  for row in report["components"]}       # type: ignore[index,union-attr]
    return report, components


def git_ignores(path: Path) -> bool:
    """True when Git ignores `path`, or when `path` is not inside a Git repository."""
    current = path.resolve()
    while current != current.parent:
        if (current / ".git").exists():
            proc = subprocess.run(["git", "-C", str(current), "check-ignore", "-q", str(path.resolve())],
                                  capture_output=True, check=False)
            return proc.returncode == 0
        current = current.parent
    return True


def write_output(folder: Path, inner: bytes, report: dict, components: dict[str, bytes]) -> list[str]:
    """Write the inner container and the components into the new folder. Return the names."""
    folder.mkdir(parents=True, exist_ok=False)
    (folder / "inner-plain.bin").write_bytes(inner)
    for name, payload in components.items():
        (folder / name).write_bytes(payload)
    (folder / "report.json").write_text(json.dumps(report, indent=1) + "\n")
    for path in folder.iterdir():
        path.chmod(0o600)
    return sorted(p.name for p in folder.iterdir())


def make_synthetic_package(seed: int, layout: str) -> tuple[bytes, bytes, list[str], list[bytes]]:
    """Build a synthetic package in the ZR format. Return (package, key material, names, parts)."""
    import random
    rng = random.Random(seed)
    material = rng.randbytes(MATERIAL_BYTES)
    key, counter = material[:KEY_BYTES], material[KEY_BYTES:]
    count = rng.randrange(2, 6)
    parts = [rng.randbytes(rng.randrange(3, 5000)) for _ in range(count)]
    names = [f"cmp{index:02d}_{rng.randrange(10**6):06d}.bi" for index in range(count)]
    inner = bytearray(SPACE_LABEL)
    inner += struct.pack(">IIII", count, 48 + 32 * count, 0, 0)
    placed, cursor = [], 48 + 32 * count
    for name, part in zip(names, parts):
        if layout == "aligned":
            cursor = (cursor + 15) & ~15
        record = (name.encode().ljust(16, b"\x00"), cursor, len(part) + 2, 0, 0)
        placed.append((record, part + crc16(part)))
        cursor += len(part) + 2
    for record, _ in placed:
        inner += struct.pack(">16s4I", *record)
    body = bytearray(inner)
    for record, blob in placed:
        body += bytes(record[1] - len(body)) + blob
    trailer_at = len(body) if layout == "continuous" else (len(body) + 15) & ~15
    body += bytes(trailer_at - len(body))             # the whole-body CRC covers the padding too
    body += crc16(bytes(body)) + bytes(14)
    # The AES-CTR counter starts at file offset 0x260. The first 32 bytes stay clear.
    encryptor = Cipher(algorithms.AES(key), modes.CTR(counter)).encryptor()
    coded = encryptor.update(bytes(CLEAR_END - HEADER_END) + bytes(body[CLEAR_END - HEADER_END:]))
    package = bytearray(rng.randbytes(HEADER_END))
    package[HEADER_END:] = body[:CLEAR_END - HEADER_END] + coded[CLEAR_END - HEADER_END:]
    return bytes(package), material, names, parts


def selftest() -> int:
    """Build synthetic packages, encrypt them, then decrypt and check them."""
    cases = 0
    for layout in ("aligned", "continuous"):
        package, material, names, parts = make_synthetic_package(0xDEC0DE, layout)
        report, components = decrypt_package(package, material)
        if components != dict(zip(names, parts)) or not report["all_ok"]:
            raise DecryptError(f"self-test failed: layout {layout}: {report['checks']}")
        if report["layout"] != layout:
            raise DecryptError(f"self-test failed: layout {layout}: {report['layout']}")
        cases += 1
        # a wrong key does not decode
        import random
        try:
            decrypt_package(package, random.Random(1).randbytes(MATERIAL_BYTES))
        except DecryptError:
            cases += 1
        else:
            raise DecryptError("self-test failed: a wrong key decoded the package")
        # one changed byte fails a CRC
        broken = bytearray(package)
        broken[len(broken) // 2] ^= 0x01
        report, _ = decrypt_package(bytes(broken), material)
        if report["all_ok"]:
            raise DecryptError(f"self-test failed: layout {layout}: a changed byte passed")
        cases += 1
    print(json.dumps({"selftest": "PASS", "cases": cases}))
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command")
    run = sub.add_parser("decrypt", help="decrypt one package and write its components")
    run.add_argument("package", type=Path, help="Nikon ZR update package")
    run.add_argument("--key", type=Path, required=True, help="key file of 48 bytes: AES-256 key, then the counter block")
    run.add_argument("--out", type=Path, required=True, help="new folder for the parts, ignored by Git (payloads/NAME)")
    run.add_argument("--json", action="store_true", help="print one JSON document")
    run.add_argument("--approve-decrypt", action="store_true", required=True,
                     help="the owner approved this decryption")
    sub.add_parser("selftest", help="build synthetic packages and decrypt them")
    args = parser.parse_args(argv)
    if args.command == "selftest":
        return selftest()
    try:
        if args.out.exists():
            raise DecryptError(f"{args.out} exists; the tool does not overwrite a folder")
        if not git_ignores(args.out):
            raise DecryptError(f"Git does not ignore {args.out}; use a folder under payloads/ or private/")
        package = args.package.read_bytes()
        material = args.key.read_bytes()
        report, components = decrypt_package(package, material)
        report["package"] = args.package.name
        if report["all_ok"]:
            report["files"] = write_output(args.out, decrypt_body(package, material), report, components)
    except (DecryptError, OSError) as exc:
        print(json.dumps({"error": str(exc)}), file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(report))
    else:
        print(f"package {report['package']}: {report['package_bytes']} bytes, sha256 {report['package_sha256']}")
        print(f"inner container: {report['bytes']} bytes, {report['component_count']} components, "
              f"layout {report['layout']}")
        for name, ok in report["checks"].items():
            print(f"  {'PASS' if ok else 'FAIL'}  {name}")
        for row in report["components"]:          # type: ignore[union-attr]
            print(f"  {'ok  ' if row['crc16_ok'] else 'BAD '} {row['name']:18s} file offset {row['file_offset']:11d} "
                  f"bytes {row['bytes_with_crc']:11d} sha256 {row['sha256'][:16]}")
        print("ALL CHECKS PASS; files written" if report["all_ok"] else "A CHECK FAILED; NOTHING WRITTEN")
    return 0 if report["all_ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
