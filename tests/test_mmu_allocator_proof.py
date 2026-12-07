#!/usr/bin/env python3
"""Static Capstone proof for the C 2.00 MMU page-table pool allocator (B6.0)."""
from __future__ import annotations

from pathlib import Path
import struct

from capstone import CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN, Cs
import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
MAIN_FW = REPO_ROOT / "payloads/official-2.00/eg2210_0200i0.b"
BASE_VA = 0x40160000
TEXT_END_OFF = 0x16E7000
MMU_CTX_VA = 0xA05AD53A0

pytestmark = pytest.mark.skipif(
    not MAIN_FW.is_file(),
    reason="Decrypted C 2.00 MAIN binary not present in workspace",
)


def _disasm_one(fw: bytes, cs: Cs, va: int):
    off = va - BASE_VA
    insns = list(cs.disasm(fw[off : off + 4], va))
    assert len(insns) == 1, f"Failed to decode instruction at {hex(va)}"
    return insns[0]


def test_mmu_pool_allocator_bounds_and_bitmap_access() -> None:
    fw = MAIN_FW.read_bytes()
    cs = Cs(CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN)

    expected = [
        (0x40172100, "str", "w21, [x19, #0x10]"),
        (0x401725AC, "ldr", "w9, [x8, #0x10]"),
        (0x401725D0, "ldrb", "w14, [x12, #0x14]!"),
        (0x40172600, "strb", "w8, [x12]"),
        (0x40172754, "ldr", "w14, [x0, #0x10]"),
        (0x40172780, "ldrb", "w1, [x17, #0x14]!"),
        (0x401727B0, "strb", "w14, [x17]"),
        (0x401728CC, "ldr", "w12, [x19, #0x10]"),
        (0x401728F8, "ldrb", "w17, [x15, #0x14]!"),
        (0x40172B34, "ldrb", "w13, [x12, #0x14]"),
        (0x40172B50, "strb", "w10, [x12, #0x14]"),
    ]
    for va, mnemonic, op_str in expected:
        insn = _disasm_one(fw, cs, va)
        assert (insn.mnemonic, insn.op_str) == (mnemonic, op_str), (
            f"{hex(va)}: expected {mnemonic} {op_str}, got {insn.mnemonic} {insn.op_str}"
        )


def test_mmu_ctx_xrefs_confined_to_mmu_module() -> None:
    fw = MAIN_FW.read_bytes()
    lo = MMU_CTX_VA & 0xFFFF
    hi = (MMU_CTX_VA >> 16) & 0xFFFF
    xrefs: list[int] = []
    for off in range(0, TEXT_END_OFF - 16, 4):
        w = struct.unpack_from("<I", fw, off)[0]
        if (w & 0xFFE00000) == 0xD2800000 and ((w >> 5) & 0xFFFF) == lo:
            for j in range(1, 6):
                w2 = struct.unpack_from("<I", fw, off + j * 4)[0]
                if (w2 & 0xFFE00000) == 0xF2A00000 and ((w2 >> 5) & 0xFFFF) == hi:
                    xrefs.append(BASE_VA + off)
                    break

    assert len(xrefs) == 28
    assert all(0x4016E000 <= addr < 0x40170000 for addr in xrefs)


def test_no_stray_bitmap_writers_outside_mmu_allocator_module() -> None:
    fw = MAIN_FW.read_bytes()
    cs = Cs(CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN)
    start_off = 0x40172000 - BASE_VA
    end_off = 0x40173400 - BASE_VA
    bitmap_stores: list[int] = []
    for insn in cs.disasm(fw[start_off:end_off], 0x40172000):
        if insn.mnemonic in ("strb", "stur") and "#0x14" in insn.op_str and "sp" not in insn.op_str:
            bitmap_stores.append(insn.address)

    # Initializer (0x40172118/0x4017214c) + index free helper (0x40172378) + table deallocators (0x40172a48, 0x40172aa4, 0x40172b50)
    assert bitmap_stores == [0x40172118, 0x4017214C, 0x40172378, 0x40172A48, 0x40172AA4, 0x40172B50]
