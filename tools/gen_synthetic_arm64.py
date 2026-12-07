#!/usr/bin/env python3
"""Generate a deterministic 88,157,349-byte synthetic ARM64 image with zero Nikon IP.

Emits a reproducible 5-region raw AArch64 image at base address 0x40160000 for
benchmarking headless Ghidra 12.2 import/analysis RSS and warm REA queries:

    [0x00000000, 0x00000100)  256 B       synth_entry dispatcher at 0x40160000
    [0x00000100, 0x00800100)  8 MiB       16,384 x 512 B AAPCS64 functions
    [0x00800100, 0x00860100)  384 KiB     0x00 XIP slack cave
    [0x00860100, 0x01060100)  8 MiB       synthetic ASCII strings + <HH3IQ rows
    [0x01060100, 88,157,349)  ~71.31 MiB  0xFF NOR padding + 0xA5 odd-tail byte

This generator reads zero external files and embeds zero Nikon bytes.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import struct
import sys

SYNTH_BASE_ADDR = 0x40160000
SYNTH_IMAGE_SIZE = 88_157_349
SYNTH_FUNC_COUNT = 16_384
SYNTH_FUNC_STRIDE = 512

ENTRY_OFFSET = 0x00000000
ENTRY_SIZE = 0x00000100
TEXT_OFFSET = 0x00000100
TEXT_SIZE = SYNTH_FUNC_COUNT * SYNTH_FUNC_STRIDE
CAVE_OFFSET = 0x00800100
CAVE_SIZE = 384 * 1024
RODATA_OFFSET = 0x00860100
RODATA_SIZE = 8 * 1024 * 1024
PADDING_OFFSET = RODATA_OFFSET + RODATA_SIZE
ODD_TAIL_BYTE = 0xA5

NOP_INSN = 0xD503201F
RET_INSN = 0xD65F03C0

STP_FP_LR_PRE16 = 0xA9BF7BFD   # stp x29, x30, [sp, #-16]!
LDP_FP_LR_POST16 = 0xA8C17BFD  # ldp x29, x30, [sp], #16
STP_FP_LR_PRE32 = 0xA9BE7BFD   # stp x29, x30, [sp, #-32]!
LDP_FP_LR_POST32 = 0xA8C27BFD  # ldp x29, x30, [sp], #32
MOV_X29_SP = 0x910003FD        # mov x29, sp
MOV_W0_ZERO = 0x52800000       # mov w0, #0
LDR_W9_X8 = 0xB9400109         # ldr w9, [x8]
EOR_W9_W9_W0 = 0x4A000129      # eor w9, w9, w0
STR_W9_SP_16 = 0xB90013E9      # str w9, [sp, #16]
LDR_W9_SP_16 = 0xB94013E9      # ldr w9, [sp, #16]
ADD_W0_W0_W9 = 0x0B090000      # add w0, w0, w9

RODATA_RECORD_SIZE = 64
STREAM_CHUNK_BYTES = 4 * 1024 * 1024
DEFAULT_OUTPUT_REL = Path("build/synth/synth_88m.bin")


def encode_adrp(rd: int, pc: int, target: int) -> int:
    """Encode A64 ADRP Xd, <target_4k_page>."""
    if not (0 <= rd <= 31):
        raise ValueError(f"rd out of range: {rd}")
    page_delta = (target >> 12) - (pc >> 12)
    if not (-(1 << 20) <= page_delta < (1 << 20)):
        raise ValueError(f"ADRP page delta out of +-4 GiB range: {page_delta}")
    imm21 = page_delta & 0x1FFFFF
    immlo = imm21 & 0x3
    immhi = (imm21 >> 2) & 0x7FFFF
    return 0x90000000 | (immlo << 29) | (immhi << 5) | rd


def encode_add_imm12(rd: int, rn: int, imm12: int, *, sf: int = 1) -> int:
    """Encode A64 ADD Xd/Wd, Xn/Wn, #imm12 (unshifted)."""
    if not (0 <= rd <= 31 and 0 <= rn <= 31):
        raise ValueError(f"register out of range: rd={rd}, rn={rn}")
    if not (0 <= imm12 <= 0xFFF):
        raise ValueError(f"imm12 out of 12-bit range: {imm12}")
    if sf not in (0, 1):
        raise ValueError(f"sf must be 0 or 1, got {sf}")
    base = 0x91000000 if sf == 1 else 0x11000000
    return base | (imm12 << 10) | (rn << 5) | rd


def encode_bl(pc: int, target: int) -> int:
    """Encode A64 BL <target> within +-128 MiB."""
    delta = target - pc
    if delta % 4 != 0:
        raise ValueError(f"BL byte delta must be 4-byte aligned: {delta}")
    if not (-(1 << 27) <= delta < (1 << 27)):
        raise ValueError(f"BL byte delta out of +-128 MiB range: {delta}")
    imm26 = (delta >> 2) & 0x03FFFFFF
    return 0x94000000 | imm26


def _encode_lsl_w(rd: int, rn: int, shift: int) -> int:
    """Encode 32-bit LSL Wd, Wn, #shift via UBFM."""
    if not (1 <= shift <= 31):
        raise ValueError(f"32-bit shift out of 1..31 range: {shift}")
    immr = (-shift) & 0x1F
    imms = 31 - shift
    return 0x53000000 | (immr << 16) | (imms << 10) | (rn << 5) | rd


def build_entry_block(base_addr: int = SYNTH_BASE_ADDR) -> bytes:
    """Build the 256-byte synth_entry block at file offset 0 (VA base_addr)."""
    fn0_va = base_addr + TEXT_OFFSET
    fn1_va = base_addr + TEXT_OFFSET + SYNTH_FUNC_STRIDE
    words = [
        STP_FP_LR_PRE16,
        MOV_X29_SP,
        encode_bl(base_addr + 0x08, fn0_va),
        encode_bl(base_addr + 0x0C, fn1_va),
        MOV_W0_ZERO,
        LDP_FP_LR_POST16,
        RET_INSN,
    ]
    pad_words = (ENTRY_SIZE // 4) - len(words)
    words.extend([NOP_INSN] * pad_words)
    return struct.pack(f"<{len(words)}I", *words)


def build_function_block(func_index: int, base_addr: int = SYNTH_BASE_ADDR) -> bytes:
    """Build one 512-byte AAPCS64 synthetic function with .rodata and BL xrefs."""
    if not (0 <= func_index < SYNTH_FUNC_COUNT):
        raise ValueError(f"func_index out of range: {func_index}")

    func_va = base_addr + TEXT_OFFSET + func_index * SYNTH_FUNC_STRIDE
    rodata_record_index = func_index * 8
    rodata_field_offset = 0 if (func_index % 2 == 0) else 24
    rodata_va = (
        base_addr
        + RODATA_OFFSET
        + rodata_record_index * RODATA_RECORD_SIZE
        + rodata_field_offset
    )

    shift = (func_index % 7) + 1
    if func_index < SYNTH_FUNC_COUNT - 4:
        callee_a = base_addr + TEXT_OFFSET + (func_index + 1) * SYNTH_FUNC_STRIDE
        callee_b = base_addr + TEXT_OFFSET + (func_index + 2) * SYNTH_FUNC_STRIDE
        call_a = encode_bl(func_va + 0x24, callee_a)
        call_b = encode_bl(func_va + 0x28, callee_b)
    else:
        call_a = NOP_INSN
        call_b = NOP_INSN

    words = [
        STP_FP_LR_PRE32,
        MOV_X29_SP,
        encode_adrp(8, func_va + 0x08, rodata_va),
        encode_add_imm12(8, 8, rodata_va & 0xFFF, sf=1),
        LDR_W9_X8,
        encode_add_imm12(0, 9, (func_index + 1) & 0xFFF, sf=0),
        EOR_W9_W9_W0,
        _encode_lsl_w(9, 9, shift),
        STR_W9_SP_16,
        call_a,
        call_b,
        LDR_W9_SP_16,
        ADD_W0_W0_W9,
        LDP_FP_LR_POST32,
        RET_INSN,
    ]
    pad_words = (SYNTH_FUNC_STRIDE // 4) - len(words)
    words.extend([NOP_INSN] * pad_words)
    return struct.pack(f"<{len(words)}I", *words)


def build_rodata_region(size: int = RODATA_SIZE) -> bytes:
    """Build deterministic 8 MiB .rodata of ASCII strings and 24-byte <HH3IQ rows."""
    if size <= 0 or size % RODATA_RECORD_SIZE != 0:
        raise ValueError(f"rodata size must be a positive multiple of {RODATA_RECORD_SIZE}")

    record_count = size // RODATA_RECORD_SIZE
    row_struct = struct.Struct("<HH3IQ")
    tail_struct = struct.Struct("<4I")
    buf = bytearray(size)

    for idx in range(record_count):
        base = idx * RODATA_RECORD_SIZE
        label = f"eSYNTH_DIAG_{idx:06d}\x00".encode("ascii")
        buf[base : base + len(label)] = label
        row_struct.pack_into(
            buf,
            base + 24,
            6048,
            4032,
            24000,
            1001,
            idx,
            300_000_000,
        )
        tail_struct.pack_into(buf, base + 48, 0x53594E54, idx, 6048 * 4032, 12)

    return bytes(buf)


def file_sha256(path: Path) -> str:
    """Compute streaming SHA-256 digest of a file on disk."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(STREAM_CHUNK_BYTES)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def generate_synthetic_image(output_path: Path) -> dict[str, object]:
    """Write the deterministic 88,157,349-byte synthetic ARM64 image and return receipt."""
    if ENTRY_SIZE + TEXT_SIZE != CAVE_OFFSET:
        raise AssertionError("text region end does not match CAVE_OFFSET")
    if CAVE_OFFSET + CAVE_SIZE != RODATA_OFFSET:
        raise AssertionError("cave region end does not match RODATA_OFFSET")
    if PADDING_OFFSET >= SYNTH_IMAGE_SIZE:
        raise AssertionError("rodata region exceeds SYNTH_IMAGE_SIZE")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256()
    written = 0

    def _emit(handle, data: bytes) -> None:
        nonlocal written
        handle.write(data)
        digest.update(data)
        written += len(data)

    with output_path.open("wb") as handle:
        _emit(handle, build_entry_block(SYNTH_BASE_ADDR))

        text_chunk = bytearray()
        for func_idx in range(SYNTH_FUNC_COUNT):
            text_chunk.extend(build_function_block(func_idx, SYNTH_BASE_ADDR))
            if len(text_chunk) >= STREAM_CHUNK_BYTES:
                _emit(handle, bytes(text_chunk))
                text_chunk.clear()
        if text_chunk:
            _emit(handle, bytes(text_chunk))

        _emit(handle, b"\x00" * CAVE_SIZE)
        _emit(handle, build_rodata_region(RODATA_SIZE))

        ff_total = (SYNTH_IMAGE_SIZE - 1) - PADDING_OFFSET
        ff_block = b"\xff" * min(STREAM_CHUNK_BYTES, ff_total)
        remaining = ff_total
        while remaining > 0:
            step = min(len(ff_block), remaining)
            _emit(handle, ff_block[:step])
            remaining -= step

        _emit(handle, bytes((ODD_TAIL_BYTE,)))

    if written != SYNTH_IMAGE_SIZE:
        raise RuntimeError(f"expected {SYNTH_IMAGE_SIZE} bytes, wrote {written}")

    return {
        "output": str(output_path),
        "bytes": written,
        "odd_tail_mod_4": written % 4,
        "odd_tail_byte": f"0x{ODD_TAIL_BYTE:02x}",
        "sha256": digest.hexdigest(),
        "base_addr": f"0x{SYNTH_BASE_ADDR:08x}",
        "function_count": SYNTH_FUNC_COUNT,
        "function_stride": SYNTH_FUNC_STRIDE,
        "regions": {
            "entry": {"offset": f"0x{ENTRY_OFFSET:08x}", "bytes": ENTRY_SIZE},
            "text": {"offset": f"0x{TEXT_OFFSET:08x}", "bytes": TEXT_SIZE},
            "cave": {"offset": f"0x{CAVE_OFFSET:08x}", "bytes": CAVE_SIZE},
            "rodata": {"offset": f"0x{RODATA_OFFSET:08x}", "bytes": RODATA_SIZE},
            "nor_padding": {
                "offset": f"0x{PADDING_OFFSET:08x}",
                "bytes": (SYNTH_IMAGE_SIZE - 1) - PADDING_OFFSET,
            },
            "trailer": {"offset": f"0x{SYNTH_IMAGE_SIZE - 1:08x}", "bytes": 1},
        },
        "nikon_bytes": 0,
    }


def _default_output_path() -> Path:
    repo_root = Path(__file__).resolve().parent.parent
    return repo_root / DEFAULT_OUTPUT_REL


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--output",
        type=Path,
        default=_default_output_path(),
        help="destination path (default: build/synth/synth_88m.bin)",
    )
    parser.add_argument("--json", action="store_true", help="emit JSON receipt")
    args = parser.parse_args(argv)

    try:
        receipt = generate_synthetic_image(args.output)
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(receipt, indent=2))
    else:
        print(f"generated {receipt['output']}")
        print(f"  bytes: {receipt['bytes']} (mod 4 = {receipt['odd_tail_mod_4']})")
        print(f"  sha256: {receipt['sha256']}")
        print(f"  base_addr: {receipt['base_addr']}")
        print(f"  functions: {receipt['function_count']} x {receipt['function_stride']} B")
    return 0


if __name__ == "__main__":
    sys.exit(main())
