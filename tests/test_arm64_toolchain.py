"""Unit and integration tests for bare-metal ARM64 build, XIP checks, Capstone, and Unicorn."""
from __future__ import annotations

import struct
import tempfile
import unittest
from pathlib import Path

from capstone import CS_ARCH_ARM64, CS_MODE_ARM, Cs
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from unicorn import UC_ARCH_ARM64, UC_MODE_ARM, Uc, arm64_const
import usb.util

from tools.arm64_build import (
    EM_AARCH64,
    SHF_ALLOC,
    SHF_WRITE,
    SHN_COMMON,
    SHT_NOBITS,
    SHT_SYMTAB,
    assert_xip_clean_elf64,
    build_flat_binary,
    resolve_toolchain,
)


def _build_synthetic_elf64(
    *,
    sec_name: bytes = b".text",
    sh_type: int = 1,
    sh_flags: int = SHF_ALLOC,
    sh_size: int = 4,
    include_common_sym: bool = False,
) -> bytes:
    """Construct a minimal little-endian AArch64 ELF64 object for boundary tests."""
    shstr = b"\x00" + sec_name + b"\x00.shstrtab\x00.symtab\x00"
    sec_name_off = 1
    shstr_name_off = 1 + len(sec_name) + 1
    symtab_name_off = shstr_name_off + len(b".shstrtab\x00")

    body_offset = 64
    body_bytes = b"\x1f\x20\x03\xd5" if (sh_type != SHT_NOBITS and sh_size > 0) else b""
    shstr_offset = body_offset + len(body_bytes)

    sym_bytes = b""
    if include_common_sym:
        # Null symbol (index 0) + SHN_COMMON symbol (index 1)
        sym_bytes = struct.pack("<IBBHQQ", 0, 0, 0, 0, 0, 0) + struct.pack(
            "<IBBHQQ", 0, 0x11, 0, SHN_COMMON, 4, 4
        )
    sym_offset = shstr_offset + len(shstr)
    shoff = sym_offset + len(sym_bytes)

    sections = [
        # 0: SHT_NULL
        struct.pack("<IIQQQQIIQQ", 0, 0, 0, 0, 0, 0, 0, 0, 0, 0),
        # 1: target section
        struct.pack(
            "<IIQQQQIIQQ",
            sec_name_off,
            sh_type,
            sh_flags,
            0,
            body_offset,
            sh_size,
            0,
            0,
            4,
            0,
        ),
        # 2: .shstrtab (SHT_STRTAB = 3)
        struct.pack(
            "<IIQQQQIIQQ",
            shstr_name_off,
            3,
            0,
            0,
            shstr_offset,
            len(shstr),
            0,
            0,
            1,
            0,
        ),
    ]
    if include_common_sym:
        sections.append(
            struct.pack(
                "<IIQQQQIIQQ",
                symtab_name_off,
                SHT_SYMTAB,
                0,
                0,
                sym_offset,
                len(sym_bytes),
                0,
                1,
                8,
                24,
            )
        )

    e_ident = b"\x7fELF\x02\x01\x01" + b"\x00" * 9
    ehdr = e_ident + struct.pack(
        "<HHIQQQIHHHHHH",
        1,  # ET_REL
        EM_AARCH64,
        1,
        0,
        0,
        shoff,
        0,
        64,
        0,
        0,
        64,
        len(sections),
        2,  # e_shstrndx
    )
    return ehdr + body_bytes + shstr + sym_bytes + b"".join(sections)


class Arm64ToolchainTests(unittest.TestCase):
    def test_compile_c_and_asm_and_capstone_disassemble(self) -> None:
        toolchain = resolve_toolchain()
        self.assertTrue(toolchain.clang.is_file())
        self.assertTrue(toolchain.lld.is_file())

        asm_src = """
        .section .text.entry, "ax", %progbits
        .global gate_entry
        .type gate_entry, %function
        gate_entry:
            stp x29, x30, [sp, #-16]!
            mov x29, sp
            bl gate_helper
            ldp x29, x30, [sp], #16
            ret
        """
        c_src = """
        #include <stdint.h>
        static const uint32_t kGateMagic = 0x5A523230u;
        uint32_t gate_helper(uint32_t value) {
            return value ^ kGateMagic;
        }
        """
        base_addr = 0x40960100
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            asm_path = tmp_dir / "entry.S"
            c_path = tmp_dir / "helper.c"
            asm_path.write_text(asm_src, encoding="utf-8")
            c_path.write_text(c_src, encoding="utf-8")

            artifact = build_flat_binary(
                [asm_path, c_path],
                base_addr=base_addr,
                entry_symbol="gate_entry",
                xip=True,
            )

        self.assertGreater(len(artifact.binary), 16)
        self.assertEqual(artifact.symbols.get("gate_entry"), base_addr)
        self.assertIn("gate_helper", artifact.symbols)

        md = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
        mnemonics = [insn.mnemonic for insn in md.disasm(artifact.binary, base_addr)]
        self.assertIn("stp", mnemonics)
        self.assertIn("bl", mnemonics)
        self.assertIn("ldp", mnemonics)
        self.assertTrue("ret" in mnemonics or "b" in mnemonics)

    def test_xip_rejects_data_bss_and_common_and_allows_empty_sections(self) -> None:
        # Empty .data / .bss sections (sh_size == 0) are harmless and allowed
        empty_data = _build_synthetic_elf64(
            sec_name=b".data",
            sh_type=1,
            sh_flags=SHF_ALLOC | SHF_WRITE,
            sh_size=0,
        )
        empty_bss = _build_synthetic_elf64(
            sec_name=b".bss",
            sh_type=SHT_NOBITS,
            sh_flags=SHF_ALLOC | SHF_WRITE,
            sh_size=0,
        )
        assert_xip_clean_elf64(empty_data)
        assert_xip_clean_elf64(empty_bss)

        # Synthetic SHN_COMMON symbol is rejected
        common_elf = _build_synthetic_elf64(include_common_sym=True)
        with self.assertRaises(ValueError) as common_ctx:
            assert_xip_clean_elf64(common_elf)
        self.assertIn("XIP forbids COMMON storage", str(common_ctx.exception))

        # C unit with initialized mutable global (.data) is rejected
        with tempfile.TemporaryDirectory() as tmp:
            data_c = Path(tmp) / "bad_data.c"
            data_c.write_text(
                "int mutable_counter = 7;\nint gate_entry(void) { return mutable_counter++; }\n",
                encoding="utf-8",
            )
            with self.assertRaises(ValueError) as data_ctx:
                build_flat_binary([data_c], base_addr=0x40960100, entry_symbol="gate_entry", xip=True)
            self.assertIn("XIP forbids writable storage: .data", str(data_ctx.exception))

        # C unit with zero-initialized static global (.bss) is rejected
        with tempfile.TemporaryDirectory() as tmp:
            bss_c = Path(tmp) / "bad_bss.c"
            bss_c.write_text(
                "static int zero_state = 0;\nint gate_entry(void) { return ++zero_state; }\n",
                encoding="utf-8",
            )
            with self.assertRaises(ValueError) as bss_ctx:
                build_flat_binary([bss_c], base_addr=0x40960100, entry_symbol="gate_entry", xip=True)
            self.assertIn("XIP forbids writable storage: .bss", str(bss_ctx.exception))

    def test_unicorn_thin_xip_gate_preserves_x0_x30_sp_and_nzcv(self) -> None:
        # Thin XIP gate trampoline:
        # Reads stash state at 0xA0000000:
        #   offset +0x00: active latch (u32: 0 = card absent fast-path, 1 = active)
        #   offset +0x04: active marker output slot (u32)
        # Must preserve X0..X30, SP, and NZCV across both paths.
        gate_asm = """
        .section .text.entry, "ax", %progbits
        .global gate_entry
        .type gate_entry, %function
        gate_entry:
            stp x16, x17, [sp, #-32]!
            mrs x16, nzcv
            str x16, [sp, #16]

            movz x16, #0xA000, lsl #16
            ldr w17, [x16, #0]
            cbz w17, .Lfast_exit

            movz w17, #0x3230
            movk w17, #0x5A52, lsl #16
            str w17, [x16, #4]

        .Lfast_exit:
            ldr x16, [sp, #16]
            msr nzcv, x16
            ldp x16, x17, [sp], #32
            ret
        """
        code_base = 0x40960000
        stash_base = 0xA0000000
        stack_base = 0xA0100000
        stack_top = stack_base + 0x3000
        caller_return = code_base + 0x0F00

        with tempfile.TemporaryDirectory() as tmp:
            asm_path = Path(tmp) / "thin_gate.S"
            asm_path.write_text(gate_asm, encoding="utf-8")
            artifact = build_flat_binary(
                [asm_path],
                base_addr=code_base,
                entry_symbol="gate_entry",
                xip=True,
            )

        x_regs = [getattr(arm64_const, f"UC_ARM64_REG_X{idx}") for idx in range(31)]
        initial_x = [
            caller_return if idx == 30 else (0x1122334455660000 | (idx * 0x0101))
            for idx in range(31)
        ]
        # N=1, Z=0, C=1, V=0 -> 0xA0000000
        initial_nzcv = 0xA0000000

        for active_flag, expected_marker in ((0, 0), (1, 0x5A523230)):
            mu = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
            mu.mem_map(code_base, 0x4000)
            mu.mem_map(stash_base, 0x4000)
            mu.mem_map(stack_base, 0x4000)

            mu.mem_write(code_base, artifact.binary)
            # Place a NOP at caller_return so emu_start stops cleanly at caller_return
            mu.mem_write(caller_return, struct.pack("<I", 0xD503201F))
            mu.mem_write(stash_base, struct.pack("<II", active_flag, 0))

            for reg_id, reg_val in zip(x_regs, initial_x):
                mu.reg_write(reg_id, reg_val)
            mu.reg_write(arm64_const.UC_ARM64_REG_SP, stack_top)
            mu.reg_write(arm64_const.UC_ARM64_REG_NZCV, initial_nzcv)

            mu.emu_start(code_base, caller_return)

            for idx, (reg_id, expected_val) in enumerate(zip(x_regs, initial_x)):
                self.assertEqual(
                    mu.reg_read(reg_id),
                    expected_val,
                    f"X{idx} clobbered on active_flag={active_flag}",
                )
            self.assertEqual(mu.reg_read(arm64_const.UC_ARM64_REG_SP), stack_top)
            self.assertEqual(mu.reg_read(arm64_const.UC_ARM64_REG_NZCV), initial_nzcv)

            _, observed_marker = struct.unpack("<II", bytes(mu.mem_read(stash_base, 8)))
            self.assertEqual(observed_marker, expected_marker)

    def test_offline_cryptography_aes_ctr_and_inert_pyusb_constants(self) -> None:
        key = bytes(range(32))
        iv = bytes(range(16, 32))
        plaintext = b"clean-room-offline-aes-256-ctr-vector"
        encryptor = Cipher(algorithms.AES(key), modes.CTR(iv)).encryptor()
        ciphertext = encryptor.update(plaintext) + encryptor.finalize()
        self.assertNotEqual(ciphertext, plaintext)

        decryptor = Cipher(algorithms.AES(key), modes.CTR(iv)).decryptor()
        recovered = decryptor.update(ciphertext) + decryptor.finalize()
        self.assertEqual(recovered, plaintext)

        # Inert pyusb constant check with zero hardware probing
        self.assertEqual(usb.util.ENDPOINT_IN, 0x80)
        self.assertEqual(usb.util.ENDPOINT_OUT, 0x00)


if __name__ == "__main__":
    unittest.main()
