#!/usr/bin/env python3
"""Bare-metal AArch64 compile, XIP ELF64 validator, ld.lld linker, and extractor.

Clean-room host helper for building freestanding ARM64 code caves and position-
independent card payloads without writable XIP sections. Never reads firmware/.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import struct
import subprocess
import sys
import tempfile

DEFAULT_LLVM_BIN = Path("/opt/homebrew/opt/llvm/bin")
DEFAULT_LLD_BIN = Path("/opt/homebrew/opt/lld/bin")

EM_AARCH64 = 183
SHF_WRITE = 0x1
SHF_ALLOC = 0x2
SHT_SYMTAB = 2
SHT_NOBITS = 8
SHN_COMMON = 0xFFF2

ELF64_MAGIC = b"\x7fELF\x02\x01"
ELF64_HEADER_SIZE = 64
ELF64_SHDR_STRUCT = struct.Struct("<IIQQQQIIQQ")
ELF64_SYM_STRUCT = struct.Struct("<IBBHQQ")
SYMBOL_IDENT_RE = re.compile(r"^[A-Za-z_.$][A-Za-z0-9_.$]*$")

BARE_METAL_CFLAGS: tuple[str, ...] = (
    "--target=aarch64-none-elf",
    "-march=armv8-a",
    "-O2",
    "-ffreestanding",
    "-fno-builtin",
    "-fno-common",
    "-fno-stack-protector",
    "-fno-unwind-tables",
    "-fno-asynchronous-unwind-tables",
    "-fno-pic",
    "-mgeneral-regs-only",
    "-mstrict-align",
    "-ffunction-sections",
    "-fdata-sections",
    "-Wall",
    "-Wextra",
    "-Werror",
)

CARD_PAYLOAD_CFLAGS: tuple[str, ...] = tuple(
    flag for flag in BARE_METAL_CFLAGS if flag != "-fno-pic"
) + (
    "-fPIC",
    "-fvisibility=hidden",
    "-fno-jump-tables",
)


@dataclass(frozen=True)
class ToolchainPaths:
    clang: Path
    lld: Path
    objcopy: Path
    nm: Path


@dataclass(frozen=True)
class BuildArtifact:
    binary: bytes
    elf_bytes: bytes
    base_addr: int
    symbols: dict[str, int]


def resolve_toolchain(
    llvm_bin: Path | None = None,
    lld_bin: Path | None = None,
) -> ToolchainPaths:
    """Resolve Homebrew LLVM and LLD binaries without requiring shell PATH edits."""
    env_llvm = os.environ.get("LLVM_BIN")
    env_lld = os.environ.get("LLD_BIN")
    resolved_llvm = llvm_bin or (Path(env_llvm) if env_llvm else DEFAULT_LLVM_BIN)
    resolved_lld = lld_bin or (Path(env_lld) if env_lld else DEFAULT_LLD_BIN)

    paths = ToolchainPaths(
        clang=resolved_llvm / "clang",
        lld=resolved_lld / "ld.lld",
        objcopy=resolved_llvm / "llvm-objcopy",
        nm=resolved_llvm / "llvm-nm",
    )
    for label, binary_path in (
        ("clang", paths.clang),
        ("ld.lld", paths.lld),
        ("llvm-objcopy", paths.objcopy),
        ("llvm-nm", paths.nm),
    ):
        if not (binary_path.is_file() and os.access(binary_path, os.X_OK)):
            raise FileNotFoundError(f"missing executable {label} at {binary_path}")
    return paths


def _extract_section_name(shstr: bytes, name_offset: int) -> str:
    if name_offset < 0 or name_offset >= len(shstr):
        raise ValueError(f"section name offset {name_offset} out of bounds")
    end_pos = shstr.find(0, name_offset)
    if end_pos < 0:
        raise ValueError("unterminated ELF64 section name string table")
    return shstr[name_offset:end_pos].decode("ascii", errors="replace")


def assert_xip_clean_elf64(raw: bytes) -> None:
    """Reject writable sections (.data, .bss) and COMMON symbols in ELF64 AArch64 objects."""
    if len(raw) < ELF64_HEADER_SIZE or raw[:6] != ELF64_MAGIC:
        raise ValueError("expected little-endian ELF64 object")

    e_type, e_machine = struct.unpack_from("<HH", raw, 16)
    if e_machine != EM_AARCH64 or e_type not in (1, 2):
        raise ValueError(f"unexpected ELF64 type/machine: {(e_type, e_machine)}")

    e_shoff = struct.unpack_from("<Q", raw, 40)[0]
    e_shentsize, e_shnum, e_shstrndx = struct.unpack_from("<HHH", raw, 58)
    if e_shnum == 0:
        return
    if e_shentsize < ELF64_SHDR_STRUCT.size:
        raise ValueError(f"unexpected ELF64 section header size: {e_shentsize}")
    if e_shstrndx >= e_shnum:
        raise ValueError(f"ELF64 shstrndx {e_shstrndx} out of range for {e_shnum} sections")
    table_end = e_shoff + e_shnum * e_shentsize
    if e_shoff == 0 or table_end > len(raw):
        raise ValueError("ELF64 section header table exceeds file bounds")

    sections = [
        ELF64_SHDR_STRUCT.unpack_from(raw, e_shoff + idx * e_shentsize)
        for idx in range(e_shnum)
    ]
    shstr_off = sections[e_shstrndx][4]
    shstr_size = sections[e_shstrndx][5]
    if shstr_off + shstr_size > len(raw):
        raise ValueError("ELF64 section string table exceeds file bounds")
    shstr = raw[shstr_off : shstr_off + shstr_size]

    for (
        sh_name,
        sh_type,
        sh_flags,
        _sh_addr,
        sh_offset,
        sh_size,
        _sh_link,
        _sh_info,
        _sh_addralign,
        sh_entsize,
    ) in sections:
        sec_name = _extract_section_name(shstr, sh_name)
        if sh_size > 0 and (sh_flags & SHF_ALLOC):
            if (sh_flags & SHF_WRITE) or sh_type == SHT_NOBITS:
                raise ValueError(f"XIP forbids writable storage: {sec_name}")

        if sh_type == SHT_SYMTAB and sh_size > 0:
            if sh_entsize != ELF64_SYM_STRUCT.size or (sh_size % ELF64_SYM_STRUCT.size) != 0:
                raise ValueError(f"unexpected ELF64 symtab entry size: {sh_entsize}")
            if sh_offset + sh_size > len(raw):
                raise ValueError("ELF64 symbol table exceeds file bounds")
            for pos in range(sh_offset, sh_offset + sh_size, ELF64_SYM_STRUCT.size):
                _, _, _, st_shndx, _, _ = ELF64_SYM_STRUCT.unpack_from(raw, pos)
                if st_shndx == SHN_COMMON:
                    raise ValueError("XIP forbids COMMON storage")


def _validate_link_params(base_addr: int, entry_symbol: str) -> None:
    if not (0 <= base_addr <= 0xFFFFFFFFFFFFFFFF):
        raise ValueError(f"base_addr out of 64-bit range: {base_addr:#x}")
    if not SYMBOL_IDENT_RE.match(entry_symbol):
        raise ValueError(f"invalid entry symbol identifier: {entry_symbol!r}")


def _validate_extra_symbols(extra_symbols: dict[str, int] | None) -> list[tuple[str, int]]:
    if not extra_symbols:
        return []
    validated: list[tuple[str, int]] = []
    for name, addr in sorted(extra_symbols.items()):
        if not SYMBOL_IDENT_RE.match(name):
            raise ValueError(f"invalid extra symbol identifier: {name!r}")
        if not (0 <= int(addr) <= 0xFFFFFFFFFFFFFFFF):
            raise ValueError(f"extra symbol {name} address out of 64-bit range: {addr:#x}")
        validated.append((name, int(addr)))
    return validated


def render_xip_linker_script(
    base_addr: int,
    entry_symbol: str = "gate_entry",
    extra_symbols: dict[str, int] | None = None,
) -> str:
    """Render an AArch64 linker script that fails closed on .data or .bss."""
    _validate_link_params(base_addr, entry_symbol)
    provides = "".join(
        f"PROVIDE({name} = 0x{addr:x});\n"
        for name, addr in _validate_extra_symbols(extra_symbols)
    )
    return (
        "OUTPUT_ARCH(aarch64)\n"
        f"ENTRY({entry_symbol})\n"
        "SECTIONS\n"
        "{\n"
        f"  . = 0x{base_addr:x};\n"
        "  .text : ALIGN(4) {\n"
        "    KEEP(*(.text.entry))\n"
        "    *(.text .text.*)\n"
        "    *(.rodata .rodata.*)\n"
        "  }\n"
        "  .data : {\n"
        "    *(.data .data.*)\n"
        "  }\n"
        "  .bss (NOLOAD) : {\n"
        "    *(.bss .bss.*)\n"
        "    *(COMMON)\n"
        "  }\n"
        "  /DISCARD/ : {\n"
        "    *(.comment)\n"
        "    *(.note*)\n"
        "    *(.eh_frame*)\n"
        "  }\n"
        "}\n"
        f"{provides}"
        'ASSERT(SIZEOF(.data) == 0, "XIP forbids .data");\n'
        'ASSERT(SIZEOF(.bss) == 0, "XIP forbids .bss");\n'
    )


def _render_ram_linker_script(
    base_addr: int,
    entry_symbol: str = "gate_entry",
    extra_symbols: dict[str, int] | None = None,
) -> str:
    _validate_link_params(base_addr, entry_symbol)
    provides = "".join(
        f"PROVIDE({name} = 0x{addr:x});\n"
        for name, addr in _validate_extra_symbols(extra_symbols)
    )
    return (
        "OUTPUT_ARCH(aarch64)\n"
        f"ENTRY({entry_symbol})\n"
        "SECTIONS\n"
        "{\n"
        f"  . = 0x{base_addr:x};\n"
        "  .text : ALIGN(4) {\n"
        "    KEEP(*(.text.entry))\n"
        "    *(.text .text.*)\n"
        "    *(.rodata .rodata.*)\n"
        "  }\n"
        "  .data : ALIGN(8) {\n"
        "    *(.data .data.*)\n"
        "  }\n"
        "  .bss (NOLOAD) : ALIGN(8) {\n"
        "    *(.bss .bss.*)\n"
        "    *(COMMON)\n"
        "  }\n"
        "  /DISCARD/ : {\n"
        "    *(.comment)\n"
        "    *(.note*)\n"
        "    *(.eh_frame*)\n"
        "  }\n"
        "}\n"
        f"{provides}"
    )


def _run_tool(cmd: list[str], step: str) -> str:
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip()
        raise RuntimeError(f"{step} failed (exit {proc.returncode}): {detail}")
    return proc.stdout


def compile_object(
    source_path: Path,
    output_obj: Path,
    *,
    card_pic: bool = False,
    extra_cflags: tuple[str, ...] = (),
    toolchain: ToolchainPaths | None = None,
) -> Path:
    """Compile a single freestanding .S or .c translation unit to ELF64 .o."""
    if not source_path.is_file():
        raise FileNotFoundError(f"source file not found: {source_path}")
    tc = toolchain or resolve_toolchain()
    base_flags = CARD_PAYLOAD_CFLAGS if card_pic else BARE_METAL_CFLAGS
    cmd = [
        str(tc.clang),
        *base_flags,
        *extra_cflags,
        "-c",
        str(source_path),
        "-o",
        str(output_obj),
    ]
    _run_tool(cmd, f"clang compile {source_path.name}")
    return output_obj


def _parse_nm_symbols(nm_output: str) -> dict[str, int]:
    symbols: dict[str, int] = {}
    for raw_line in nm_output.splitlines():
        parts = raw_line.strip().split()
        if len(parts) >= 3:
            addr_hex, _sym_kind, sym_name = parts[0], parts[1], parts[2]
            try:
                symbols[sym_name] = int(addr_hex, 16)
            except ValueError:
                continue
    return symbols


def build_flat_binary(
    sources: list[Path],
    base_addr: int,
    *,
    entry_symbol: str = "gate_entry",
    xip: bool = True,
    card_pic: bool = False,
    extra_cflags: tuple[str, ...] = (),
    extra_symbols: dict[str, int] | None = None,
    toolchain: ToolchainPaths | None = None,
) -> BuildArtifact:
    """Compile, XIP-validate, link with ld.lld, and extract flat binary + symbol map."""
    if not sources:
        raise ValueError("at least one source file is required")
    tc = toolchain or resolve_toolchain()
    script_text = (
        render_xip_linker_script(base_addr, entry_symbol, extra_symbols=extra_symbols)
        if xip
        else _render_ram_linker_script(base_addr, entry_symbol, extra_symbols=extra_symbols)
    )

    with tempfile.TemporaryDirectory() as tmp:
        work_dir = Path(tmp)
        obj_paths: list[Path] = []
        for idx, src in enumerate(sources):
            obj_path = work_dir / f"unit_{idx:03d}_{src.stem}.o"
            compile_object(
                src,
                obj_path,
                card_pic=card_pic,
                extra_cflags=extra_cflags,
                toolchain=tc,
            )
            if xip:
                assert_xip_clean_elf64(obj_path.read_bytes())
            obj_paths.append(obj_path)

        ld_path = work_dir / "link.ld"
        ld_path.write_text(script_text, encoding="utf-8")
        elf_path = work_dir / "linked.elf"
        bin_path = work_dir / "flat.img"

        _run_tool(
            [
                str(tc.lld),
                "-m",
                "aarch64elf",
                "--gc-sections",
                "-T",
                str(ld_path),
                "-o",
                str(elf_path),
                *[str(obj) for obj in obj_paths],
            ],
            "ld.lld link",
        )
        elf_bytes = elf_path.read_bytes()
        if xip:
            assert_xip_clean_elf64(elf_bytes)

        _run_tool(
            [str(tc.objcopy), "-O", "binary", str(elf_path), str(bin_path)],
            "llvm-objcopy flat extract",
        )
        nm_stdout = _run_tool(
            [str(tc.nm), "--numeric-sort", str(elf_path)],
            "llvm-nm symbol dump",
        )
        binary = bin_path.read_bytes()

    return BuildArtifact(
        binary=binary,
        elf_bytes=elf_bytes,
        base_addr=base_addr,
        symbols=_parse_nm_symbols(nm_stdout),
    )


def _run_self_test() -> dict[str, object]:
    with tempfile.TemporaryDirectory() as tmp:
        asm_path = Path(tmp) / "selftest.S"
        asm_path.write_text(
            '.section .text.entry, "ax", %progbits\n'
            ".global gate_entry\n"
            "gate_entry:\n"
            "  nop\n"
            "  ret\n",
            encoding="utf-8",
        )
        artifact = build_flat_binary([asm_path], base_addr=0x40960100, entry_symbol="gate_entry", xip=True)
    return {
        "ok": len(artifact.binary) == 8 and artifact.symbols.get("gate_entry") == 0x40960100,
        "bytes": len(artifact.binary),
        "sha256": hashlib.sha256(artifact.binary).hexdigest(),
        "base_addr": f"0x{artifact.base_addr:x}",
        "symbols": {k: f"0x{v:x}" for k, v in artifact.symbols.items()},
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--source",
        nargs="+",
        action="extend",
        type=Path,
        default=[],
        help="freestanding .S or .c source file(s)",
    )
    parser.add_argument(
        "--base-addr",
        type=lambda raw: int(raw, 0),
        default=0x40960100,
        help="link base address (hex or decimal)",
    )
    parser.add_argument("--entry", default="gate_entry", help="entry symbol name")
    parser.add_argument("--card-pic", action="store_true", help="compile with card-payload PIC flags")
    parser.add_argument("--no-xip-check", action="store_true", help="skip XIP writable-section rejection")
    parser.add_argument("--output", type=Path, help="optional path to write extracted flat binary")
    parser.add_argument("--self-test", action="store_true", help="run in-memory toolchain smoke test")
    parser.add_argument("--json", action="store_true", help="print JSON output")
    args = parser.parse_args(argv)

    try:
        if args.self_test:
            report = _run_self_test()
            if args.json:
                print(json.dumps(report, indent=2))
            else:
                print(f"self-test ok={report['ok']} bytes={report['bytes']} sha256={report['sha256']}")
            return 0 if report["ok"] else 1

        if not args.source:
            print("error: --source or --self-test is required", file=sys.stderr)
            return 2

        artifact = build_flat_binary(
            args.source,
            base_addr=args.base_addr,
            entry_symbol=args.entry,
            xip=not args.no_xip_check,
            card_pic=args.card_pic,
        )
        if args.output is not None:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_bytes(artifact.binary)
    except (FileNotFoundError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except (ValueError, RuntimeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    summary = {
        "bytes": len(artifact.binary),
        "sha256": hashlib.sha256(artifact.binary).hexdigest(),
        "base_addr": f"0x{artifact.base_addr:x}",
        "xip": not args.no_xip_check,
        "symbols": {name: f"0x{addr:x}" for name, addr in artifact.symbols.items()},
    }
    if args.json:
        print(json.dumps(summary, indent=2))
    else:
        print(f"built {summary['bytes']} bytes @ {summary['base_addr']} (sha256 {summary['sha256']})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
