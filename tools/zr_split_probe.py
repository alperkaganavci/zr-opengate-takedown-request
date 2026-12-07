"""Scratch: run the firmware map core 0x40172B88 on a real 2 MiB block with a 4 KiB request."""
from __future__ import annotations
import struct
import sys
import unicorn
import unicorn.arm64_const as uca

REPO = "<repo>"
fw = open(f"{REPO}/payloads/official-2.00/eg2210_0200i0.b", "rb").read()

CODE_BASE = 0x40160000
CODE_SIZE = 0x20000
CONST_ADDR = 0xA02C80580
CTX = 0xA05AD53A0
L1_PA = 0xA0650C000
POOL_PA = 0xA06510000
POOL_COUNT = 192
STACK = 0xA0608000
MAP_FN = 0x40172B88
REMAP_FN = 0x413867D8
ERROR_STUBS = (0x413870F8, 0x41387118, 0x41488B00, 0x41488F80)

L1_IDX = 1            # 0x40000000
L2_IDX = 5            # 0x40A00000
BLOCK_DESC = 0xA174007CD   # real live descriptor for 0x40A00000 -> 0xA17400000
HOOK_VA = 0x40AA7000
STAGE_PA = 0xA07003000


def map_u32(mu, addr, val):
    mu.mem_write(addr, struct.pack("<I", val))


def map_u64(mu, addr, val):
    mu.mem_write(addr, struct.pack("<Q", val))


def build_rig(*, call_remap_wrapper=False, flags=0xF):
    mu = unicorn.Uc(unicorn.UC_ARCH_ARM64, unicorn.UC_MODE_LITTLE_ENDIAN)
    mu.mem_map(CODE_BASE, CODE_SIZE)
    mu.mem_write(CODE_BASE, fw[:CODE_SIZE])

    # The public remap wrapper 0x413867D8 lives outside the first 128 KiB.
    mu.mem_map(0x41386000, 0x1000)
    mu.mem_write(0x41386000, fw[0x41386000 - CODE_BASE : 0x41387000 - CODE_BASE])

    mu.mem_map(CTX & ~0xFFF, 0x1000)
    mu.mem_map(0xA06500000, 0x40000)  # L1, pool, new L3
    mu.mem_map(0xA07000000, 0x10000)  # staging PA area (not executed)
    mu.mem_map(STACK & ~0xFFFF, 0x10000)

    # .data globals: attribute jump table at 0xA02D377B8
    mu.mem_map(0xA02800000, 0x560000)
    mu.mem_write(CONST_ADDR, struct.pack("<2Q", 0, 1))
    table = struct.pack("<11Q", 0x40172E88, 0x40172E90, 0x40172E78,
                        0x40172E94, 0x40172E94, 0x40172E94, 0x40172E94,
                        0x40172E80, 0x40172E78, 0x40172E80, 0x40172E78)
    mu.mem_write(0xA02D377B8, table)
    for page in sorted({stub & ~0xFFF for stub in ERROR_STUBS}):
        mu.mem_map(page, 0x1000)
        mu.mem_write(page, b"\x00\x00\x80\x52\xc0\x03\x5f\xd6")  # mov w0,#0 ; ret

    # ctx (layout from the disassembly of 0x40172720 / 0x40172844)
    map_u64(mu, CTX + 0x00, L1_PA)        # L1 base (ttbr0_ptr)
    map_u64(mu, CTX + 0x08, POOL_PA)      # pool VA
    map_u32(mu, CTX + 0x10, POOL_COUNT)   # pool count
    # bitmap: pages 0..16 used
    bitmap = bytearray(0x40)
    for i in range(17):
        bitmap[i // 8] |= 1 << (i % 8)
    mu.mem_write(CTX + 0x14, bytes(bitmap))
    map_u64(mu, CTX + 0x30, POOL_PA)      # pool base PA
    map_u32(mu, CTX + 0x38, 0)            # flag byte read when w6 == -1

    # L1 -> L2 code
    map_u64(mu, L1_PA + L1_IDX * 8, (0xA06511000 & ~0xFFF) | 3)
    # L2 code: 2 MiB block at index 5
    map_u64(mu, 0xA06511000 + L2_IDX * 8, BLOCK_DESC)

    mu.reg_write(uca.UC_ARM64_REG_SP, STACK)
    mu.reg_write(uca.UC_ARM64_REG_LR, 0xDEAD0000)
    return mu


def dump(mu, label):
    print(f"--- {label} ---")
    l1 = struct.unpack("<Q", mu.mem_read(L1_PA + L1_IDX * 8, 8))[0]
    print("L1[1] =", hex(l1))
    l2 = struct.unpack("<Q", mu.mem_read(0xA06511000 + L2_IDX * 8, 8))[0]
    print("L2[5] =", hex(l2), "type", l2 & 3)
    if (l2 & 3) == 3:
        l3_pa = l2 & ~0xFFF
        idx = (HOOK_VA >> 12) & 0x1FF
        e = struct.unpack("<Q", mu.mem_read(l3_pa + idx * 8, 8))[0]
        print("  L3 @", hex(l3_pa), "entry", idx, "=", hex(e))
    # bitmap
    bm = mu.mem_read(CTX + 0x14, 0x20)
    used = [i for i in range(POOL_COUNT) if bm[i // 8] & (1 << (i % 8))]
    print("used pages:", used)


def run(mu, *, call_remap_wrapper=False, flags=0xF, size=0x1000, pa=STAGE_PA):
    fault = []
    mu.hook_add(
        unicorn.UC_HOOK_MEM_UNMAPPED,
        lambda u, access, addr, sz, val, d: fault.append(addr),
    )
    if call_remap_wrapper:
        mu.reg_write(uca.UC_ARM64_REG_X0, HOOK_VA)
        mu.reg_write(uca.UC_ARM64_REG_X1, pa)
        mu.reg_write(uca.UC_ARM64_REG_X2, size)
        pc = REMAP_FN
    else:
        mu.reg_write(uca.UC_ARM64_REG_X0, CTX)
        mu.reg_write(uca.UC_ARM64_REG_X1, HOOK_VA)
        mu.reg_write(uca.UC_ARM64_REG_X2, size)
        mu.reg_write(uca.UC_ARM64_REG_X3, pa)
        mu.reg_write(uca.UC_ARM64_REG_X4, flags)
        mu.reg_write(uca.UC_ARM64_REG_X5, 0)
        mu.reg_write(uca.UC_ARM64_REG_X6, 0xFFFFFFFFFFFFFFFF)
        pc = MAP_FN
    mu.reg_write(uca.UC_ARM64_REG_PC, pc)
    try:
        mu.emu_start(pc, 0xDEAD0000, count=200000)
    except unicorn.UcError as exc:
        print("UcError:", exc, "PC", hex(mu.reg_read(uca.UC_ARM64_REG_PC)))
        if fault:
            print("first unmapped:", hex(fault[0]))
        return False
    print("returned w0 =", hex(mu.reg_read(uca.UC_ARM64_REG_X0) & 0xFFFFFFFF),
          "PC", hex(mu.reg_read(uca.UC_ARM64_REG_PC)))
    if fault:
        print("unmapped faults:", [hex(a) for a in fault[:5]])
    return True


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "core"
    if mode == "wrapper":
        mu = build_rig()
        dump(mu, "before")
        ok = run(mu, call_remap_wrapper=True)
        if ok:
            dump(mu, "after wrapper 0x413867D8(va,pa,0x1000)")
    else:
        mu = build_rig()
        dump(mu, "before")
        ok = run(mu, flags=0xF)
        if ok:
            dump(mu, "after core 0x40172B88(...,0x1000,0xF)")
