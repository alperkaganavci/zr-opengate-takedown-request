"""Unicorn tests for the C 2.00 one-shot remap stub (option B, chaining form).

The stub is entered where the 0x94FE response handler normally runs
(``ldr x2, [record, #0x30]; br x2``). It must leave the service command in the
same state a direct call to ``0x4085A670`` would: arguments restored, callee
registers restored, and control at the original handler with the trigger slot
put back to stock.
"""
from __future__ import annotations

import pathlib
import struct
import sys

import unicorn
import unicorn.arm64_const as uca

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.zr_ram_injector import (
    CTRL_CALLS_OFF,
    CTRL_DONE_OFF,
    CTRL_FAILS_OFF,
    L1_TABLE_PA,
    L2_CODE_TABLE_PA,
    OG_CTRL_ADDR,
    REMAP_TABLE_MAGIC,
    STUB_RUN_VA,
    STUB_TABLE_OFF,
    TRIGGER_TABLE_OFF,
    TRIGGER_SLOT,
    build_stub,
    page_descriptor,
    table_descriptor,
)

OG_CTRL_MAGIC = 0x4F473332
OG_CTRL_MAGIC_INV = 0xB0B8CCCD
REMAP_FN = 0x413867D8
STACK_TOP = 0x7F008000
LR_SENTINEL = 0xDEAD0000
RECORD = 0xA029DE4C8  # what the dispatcher passes in x0 and x1
CHAIN_TARGET = 0xFEED0000  # stands in for the stock response handler
L3_PA = 0xA06520000  # stands in for the L3 table the firmware allocates per block
RET = b"\xc0\x03\x5f\xd6"

CALLEE_SAVED = (
    uca.UC_ARM64_REG_X19,
    uca.UC_ARM64_REG_X20,
    uca.UC_ARM64_REG_X21,
    uca.UC_ARM64_REG_X22,
    uca.UC_ARM64_REG_X23,
    uca.UC_ARM64_REG_X24,
    uca.UC_ARM64_REG_X25,
    uca.UC_ARM64_REG_X26,
    uca.UC_ARM64_REG_X27,
    uca.UC_ARM64_REG_X28,
)
ARGS = (
    uca.UC_ARM64_REG_X0,
    uca.UC_ARM64_REG_X1,
    uca.UC_ARM64_REG_X2,
    uca.UC_ARM64_REG_X3,
    uca.UC_ARM64_REG_X4,
    uca.UC_ARM64_REG_X5,
    uca.UC_ARM64_REG_X6,
    uca.UC_ARM64_REG_X7,
)
REG_NAMES = tuple(["x%d" % n for n in range(8)] + ["x%d" % n for n in range(19, 29)])

STUB = build_stub()


class _Rig:
    def __init__(self) -> None:
        self.mu = unicorn.Uc(unicorn.UC_ARCH_ARM64, unicorn.UC_MODE_LITTLE_ENDIAN)
        for base, size in (
            (STUB_RUN_VA, 0x10000),  # fetch alias plus staging VAs the clean loop touches
            (OG_CTRL_ADDR, 0x1000),
            (0x41386000, 0x1000),
            (CHAIN_TARGET, 0x1000),
            (TRIGGER_SLOT & ~0xFFF, 0x1000),
            (0x7F000000, 0x10000),
            (LR_SENTINEL, 0x1000),
            (L1_TABLE_PA, 0x1000),
            (L2_CODE_TABLE_PA, 0x1000),
            (L3_PA, 0x1000),
        ):
            self.mu.mem_map(base, size)
        self.mu.mem_write(STUB_RUN_VA, STUB)
        self.mu.mem_write(REMAP_FN, RET)
        self.mu.mem_write(CHAIN_TARGET, RET)
        # Live tables before the remap: L1[1] is a table, L2 holds 2 MiB blocks.
        self.mu.mem_write(L1_TABLE_PA + 8, struct.pack("<Q", table_descriptor(L2_CODE_TABLE_PA)))
        for index in range(512):
            self.mu.mem_write(L2_CODE_TABLE_PA + index * 8,
                              struct.pack("<Q", 0xA16C00000 + (index << 21) | 0x7ED))
        # The firmware remap routine installs the split and the page. A test can
        # switch that off to model a remap that did not take.
        self.install_tables = True
        self.calls: list[tuple[int, int, int]] = []
        self.mu.hook_add(
            unicorn.UC_HOOK_CODE,
            self._on_remap,
            begin=REMAP_FN,
            end=REMAP_FN + 3,
        )
        self.at_chain: dict[str, int] = {}
        self.mu.hook_add(
            unicorn.UC_HOOK_CODE,
            self._on_chain,
            begin=CHAIN_TARGET,
            end=CHAIN_TARGET + 3,
        )

    def _on_remap(self, mu: unicorn.Uc, _address: int, _size: int, _data: object) -> None:
        va = mu.reg_read(uca.UC_ARM64_REG_X0)
        pa = mu.reg_read(uca.UC_ARM64_REG_X1)
        self.calls.append((va, pa, mu.reg_read(uca.UC_ARM64_REG_X2)))
        if self.install_tables:
            self.install_page(va, pa)

    def install_page(self, va: int, pa: int) -> None:
        """Do what the firmware remap routine does: split the block, map the page."""
        index = (va >> 21) & 0x1FF
        self.mu.mem_write(L2_CODE_TABLE_PA + index * 8,
                          struct.pack("<Q", table_descriptor(L3_PA)))
        self.mu.mem_write(L3_PA + ((va >> 12) & 0x1FF) * 8,
                          struct.pack("<Q", page_descriptor(pa, ap=3, pxn=0, uxn=0)))

    def _on_chain(self, mu: unicorn.Uc, _address: int, _size: int, _data: object) -> None:
        for name, reg in zip(REG_NAMES, ARGS + CALLEE_SAVED):
            self.at_chain[name] = mu.reg_read(reg)
        self.at_chain["x29"] = mu.reg_read(uca.UC_ARM64_REG_FP)
        self.at_chain["sp"] = mu.reg_read(uca.UC_ARM64_REG_SP)
        self.at_chain["cpsr"] = mu.reg_read(uca.UC_ARM64_REG_PSTATE)

    def set_control(self, magic: int = OG_CTRL_MAGIC, *, done: int = 0) -> None:
        block = bytearray(struct.pack("<17I", magic, OG_CTRL_MAGIC_INV, 0, *([0] * 14)))
        struct.pack_into("<I", block, CTRL_DONE_OFF, done)
        struct.pack_into("<I", block, CTRL_CALLS_OFF, 0)
        struct.pack_into("<I", block, CTRL_FAILS_OFF, 0)
        self.mu.mem_write(OG_CTRL_ADDR, bytes(block))

    def set_table(
        self,
        pairs: list[tuple[int, int]],
        *,
        magic: int = REMAP_TABLE_MAGIC,
        count: int | None = None,
        original_target: int = CHAIN_TARGET,
        trigger_slot: int = TRIGGER_SLOT,
        staging_va_base: int = 0x80001000,
    ) -> None:
        n = len(pairs) if count is None else count
        blob = bytearray(
            struct.pack("<2I", n, magic)
            + b"".join(struct.pack("<2Q", va, pa) for va, pa in pairs)
        )
        blob += bytes(TRIGGER_TABLE_OFF - STUB_TABLE_OFF - len(blob))
        blob += struct.pack("<3Q", original_target, trigger_slot, staging_va_base)
        assert len(blob) == 0x518 - STUB_TABLE_OFF
        self.mu.mem_write(STUB_RUN_VA + STUB_TABLE_OFF, bytes(blob))

    def arm_trigger(self, value: int = STUB_RUN_VA) -> None:
        self.mu.mem_write(TRIGGER_SLOT, struct.pack("<Q", value))

    def trigger_slot(self) -> int:
        return struct.unpack("<Q", self.mu.mem_read(TRIGGER_SLOT, 8))[0]

    def run(self) -> None:
        mu = self.mu
        for idx, reg in enumerate(CALLEE_SAVED):
            mu.reg_write(reg, 0x11110000 + idx)
        for idx, reg in enumerate(ARGS):
            mu.reg_write(reg, RECORD if idx in (0, 1) else 0x22220000 + idx)
        mu.reg_write(uca.UC_ARM64_REG_FP, 0x33330000)  # x29, part of the saved set
        mu.reg_write(uca.UC_ARM64_REG_SP, STACK_TOP)
        mu.reg_write(uca.UC_ARM64_REG_LR, LR_SENTINEL)
        mu.reg_write(uca.UC_ARM64_REG_PSTATE, 0x600003C5)  # EL1h, IRQs enabled
        mu.reg_write(uca.UC_ARM64_REG_PC, STUB_RUN_VA)
        mu.emu_start(STUB_RUN_VA, LR_SENTINEL)

    def rerun(self) -> None:
        self.mu.reg_write(uca.UC_ARM64_REG_PC, STUB_RUN_VA)
        self.mu.emu_start(STUB_RUN_VA, LR_SENTINEL)

    def u32(self, addr: int) -> int:
        return struct.unpack("<I", self.mu.mem_read(addr, 4))[0]

    def sp(self) -> int:
        return self.mu.reg_read(uca.UC_ARM64_REG_SP)


def test_stub_binary_fits_the_page_before_the_table() -> None:
    assert 0 < len(STUB) <= STUB_TABLE_OFF
    import capstone

    md = capstone.Cs(capstone.CS_ARCH_ARM64, capstone.CS_MODE_LITTLE_ENDIAN)
    first = next(md.disasm(STUB[:4], STUB_RUN_VA))
    assert first.mnemonic == "stp"
    assert first.op_str == "x0, x1, [sp, #-0xb0]!"
    assert STUB[-4:] == b"\xc0\x03\x5f\xd6"  # both exits: br x16 ends the chain path


def test_stub_remaps_every_pair_then_chains_to_original() -> None:
    rig = _Rig()
    rig.set_control()
    pairs = [
        (0x40AA7000, 0xA07003000),
        (0x40AA8000, 0xA07004000),
        (0x4125F000, 0xA0700B000),
    ]
    rig.set_table(pairs)
    rig.arm_trigger()
    rig.run()

    assert rig.calls == [(va, pa, 0x1000) for va, pa in pairs]
    assert rig.u32(OG_CTRL_ADDR + CTRL_DONE_OFF) == REMAP_TABLE_MAGIC
    assert rig.u32(OG_CTRL_ADDR + CTRL_CALLS_OFF) == 1
    # The stub read the live tables back: every pair maps its staging page.
    assert rig.u32(OG_CTRL_ADDR + CTRL_FAILS_OFF) == 0
    # The trigger slot is back to stock, so later commands take the stock path.
    assert rig.trigger_slot() == CHAIN_TARGET
    # The stub continued the command: control reached the original handler with
    # the dispatcher's arguments intact.
    assert rig.at_chain["x0"] == RECORD
    assert rig.at_chain["x1"] == RECORD
    assert rig.at_chain["x2"] == 0x22220002
    assert rig.sp() == STACK_TOP


def test_stub_is_one_shot_and_still_chains_on_second_call() -> None:
    rig = _Rig()
    rig.set_control()
    rig.set_table([(0x40AA7000, 0xA07003000)])
    rig.arm_trigger()
    rig.run()
    assert len(rig.calls) == 1

    rig.arm_trigger()  # simulate a later dispatch through the same slot
    rig.rerun()
    assert len(rig.calls) == 1
    assert rig.u32(OG_CTRL_ADDR + CTRL_CALLS_OFF) == 1
    assert rig.at_chain["x0"] == RECORD


def test_stub_chains_without_work_when_plan_is_not_armed() -> None:
    rig = _Rig()
    rig.set_control(magic=0)
    rig.set_table([(0x40AA7000, 0xA07003000)])
    rig.arm_trigger()
    rig.run()
    assert rig.calls == []
    assert rig.u32(OG_CTRL_ADDR + 0x38) == 0
    # Still chains: the service command must complete normally.
    assert rig.at_chain["x0"] == RECORD


def test_stub_returns_when_the_table_is_absent() -> None:
    rig = _Rig()
    rig.set_control()
    rig.set_table([(0x40AA7000, 0xA07003000)], magic=0)
    rig.arm_trigger()
    rig.run()
    assert rig.calls == []
    assert rig.u32(OG_CTRL_ADDR + 0x38) == 0
    # No valid chain target: return to the dispatcher caller instead of a
    # branch through garbage.
    assert rig.at_chain == {}


def test_stub_ignores_zero_count_but_chains() -> None:
    rig = _Rig()
    rig.set_control()
    rig.set_table([(0x40AA7000, 0xA07003000)], count=0)
    rig.arm_trigger()
    rig.run()
    assert rig.calls == []
    assert rig.at_chain["x0"] == RECORD


def test_stub_counts_pairs_that_the_remap_did_not_install() -> None:
    # The firmware remap routine returns no status. The stub must detect a remap
    # that did not take, record it, and still finish the command.
    rig = _Rig()
    rig.install_tables = False
    rig.set_control()
    pairs = [(0x40AA7000, 0xA06593000), (0x4125F000, 0xA06594000)]
    rig.set_table(pairs)
    rig.arm_trigger()
    rig.run()
    assert rig.calls == [(va, pa, 0x1000) for va, pa in pairs]
    assert rig.u32(OG_CTRL_ADDR + CTRL_FAILS_OFF) == 2
    assert rig.u32(OG_CTRL_ADDR + CTRL_DONE_OFF) == REMAP_TABLE_MAGIC
    assert rig.u32(OG_CTRL_ADDR + CTRL_CALLS_OFF) == 1
    assert rig.trigger_slot() == CHAIN_TARGET
    assert rig.at_chain["x0"] == RECORD


def test_stub_counts_only_the_failed_pairs() -> None:
    rig = _Rig()
    rig.set_control()
    pairs = [(0x40AA7000, 0xA06593000), (0x40AA8000, 0xA06594000)]
    rig.set_table(pairs)
    rig.arm_trigger()
    # The first remap call takes, the second leaves its block as it was.
    rig.install_tables = False
    first = pairs[0]
    def mixed(mu: unicorn.Uc, _address: int, _size: int, _data: object) -> None:
        va = mu.reg_read(uca.UC_ARM64_REG_X0)
        pa = mu.reg_read(uca.UC_ARM64_REG_X1)
        if (va, pa) == first:
            rig.install_page(va, pa)

    rig.mu.hook_add(unicorn.UC_HOOK_CODE, mixed, begin=REMAP_FN, end=REMAP_FN + 3)
    rig.run()
    assert rig.calls == [(va, pa, 0x1000) for va, pa in pairs]
    assert rig.u32(OG_CTRL_ADDR + CTRL_FAILS_OFF) == 1
    assert rig.trigger_slot() == CHAIN_TARGET


def test_stub_restores_callee_saved_and_stack() -> None:
    rig = _Rig()
    rig.set_control()
    rig.set_table([(0x40AA7000, 0xA07003000)])
    rig.arm_trigger()
    rig.run()
    for idx, reg in enumerate(CALLEE_SAVED):
        assert rig.at_chain["x%d" % (19 + idx)] == 0x11110000 + idx
    assert rig.at_chain["x29"] == 0x33330000
    assert rig.sp() == STACK_TOP
    # The stub masks IRQs for the remap and restores the entry PSTATE.
    assert rig.at_chain["cpsr"] == 0x600003C5
