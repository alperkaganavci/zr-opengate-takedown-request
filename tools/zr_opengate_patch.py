#!/usr/bin/env python3
"""Read-only C 2.00 Open-Gate ARM64 hook builder, epilogue/RET verifier, and bundle exporter.

Compiles ``patches/c200_opengate/og_hooks.S`` into a zero-writable-section flat XIP
binary using ``tools/arm64_build.py`` and encodes validated AArch64 ``B`` instructions for
the 21 C 2.00 open-gate hook sites. Verifies post-hook epilogue and RET words, never
modifies any firmware binary, and never touches USB/camera.

The hooks read one gate word per site, ``hook_enable`` at OG_CTRL + 0x44. The bit of a
site is its index in ``HOOK_SPECS``. This module has the names of the sites and of the
groups (one group = one hit counter), and the parser and the formatter of a mask text
such as ``cc,plan,ce`` or ``all,!t5``. The plan builder writes the mask into the control
block (``tools/zr_ram_injector.py``).

The bundle also carries the sensor-mode record of design N (``ram_record``): the stock
6K movie record of the firmware image with the words of the full-height window. The
hooks of the group ``mode`` hand out that record in place of the stock one. The plan
builder writes it on the page of the control block. So the bytes of the record are in
no file of the repository: each build reads them from the local firmware image.

Design P of 2026-12-06 is the group ``af``: the 5 sites that give the AF module the
geometry of the 3:2 image for the 6K N-RAW movie (a plan of type 10 or 12 in area 4).
Source: notes/research/design-p-af-geometry-20261206.md.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import struct
import sys

import capstone

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.arm64_build import BuildArtifact, build_flat_binary

CAVE_VA = 0x40AA7D00
MAIN_VA_BASE = 0x40160000
COPY1_VA_BASE = 0x40200000
COPY1_RAM_PA_BASE = 0xA16C00000
# Proven static MMU pool tail page: L3 4 KiB PA 0xA065CF000, desc 0x60000A065CF74F (AttrIndx=3 WB, AP=1 RW)
OG_CTRL_ADDR = 0xA065CF000
OG_CTRL_MAGIC = 0x4F473332  # "OG32"
OG_CTRL_MAGIC_INV = (~OG_CTRL_MAGIC) & 0xFFFFFFFF  # 0xB0B8CCCD
# +0x38..+0x43 are DONE, CALLS and FAILS of the remap stub.
CTRL_HOOK_ENABLE_OFF = 0x44
#: The length of the control block. The remap request table starts at +0x400.
CTRL_BLOCK_LEN = 0x54

# Design N of 2026-12-06: the sensor-mode record in RAM.
#: The 6K movie record that the selector 0x41260060 hands out (6048 x 3402 from row 14,
#: 4126 lines, line period 144). A record is 188 words of 16 bits and starts 8 bytes
#: before this address: id, id2, N, 0, then width, margin, rows, first row.
MODE_RECORD_VA = 0xA029CC448
MODE_RECORD_WORDS = 188
# The data of the firmware image: `eg` offset 0x4F63000 is RAM 0xA02808000. These are
# the values of the Unicorn harness of tests/test_zr_opengate_patch.py.
DATA_FILE_OFF = 0x4F63000
DATA_RAM_BASE = 0xA02808000
MODE_RECORD_FILE_OFFSET = DATA_FILE_OFF + (MODE_RECORD_VA - 8 - DATA_RAM_BASE)
#: The digest of the stock record. A build refuses an image with another record there.
MODE_RECORD_SHA256 = "ad6475574ca057a730d5691e2ea41f16d6cbf6d0ad774440e6cfb2ec252723b1"
#: The record of design N on the page of the control block, after the block (80 B).
RAM_RECORD_CTRL_OFF = 0x80
#: The words of design N: (index of the 16-bit word from the start of the record, stock
#: value, new value). The new values are the values of the full-width full-height stock
#: records (6048 x 4032 from row 4). The id, N, the line period, the line count and
#: the other words of the movie
#: family stay stock. Source: notes/research/design-m-camera-and-sensor-mode-20261206.md.
DESIGN_N_WORDS: tuple[tuple[int, int, int], ...] = (
    (6, 3402, 4032),  # rows
    (7, 14, 4),  # first row
    (14, 548, 16),
    (50, 1582, 1677),
    (54, 806, 838),
    (58, 806, 838),
    (62, 806, 838),
    (67, 0, 8),
    (72, 16, 8),
    (74, 52, 50),
    (77, 16, 8),
    (79, 52, 50),
    (82, 16, 8),
    (84, 52, 50),
    (135, 2170, 2186),
    (144, 452, 536),
    (145, 452, 537),
    (155, 1005, 1008),
    (159, 216, 256),
    (160, 116, 0),
    (164, 848, 1005),
    (165, 848, 1008),
    (175, 1005, 1008),
    (179, 216, 256),
    (183, 1696, 2016),
)
if [index for index, _old, _new in DESIGN_N_WORDS] != sorted(
    {index for index, _old, _new in DESIGN_N_WORDS}
):
    raise AssertionError("DESIGN_N_WORDS must have one entry per word index, in order")

DEFAULT_SOURCE = REPO_ROOT / "patches" / "c200_opengate" / "og_hooks.S"

TABLE5_EPILOGUE_HEX = "f37b41a9ff830091c0035fd6"  # ldp x19, x30, [sp, #0x10]; add sp, sp, #0x20; ret
RET_INSN_HEX = "c0035fd6"  # ret (0xD65F03C0)


EXTERNAL_RESUME_SYMBOLS: dict[str, int] = {
    # `c200_plan_resume` is the site `plan_block_photo`. So the `plan` hook goes through
    # the block hook, also when its bit is 0: that hook does the stock instruction.
    "c200_plan_resume": 0x4125D988,
    # The movk after the block pointer: the resume of the `plan_block_photo` hook.
    "c200_plan_block_resume": 0x4125D98C,
    "c200_cluster_e_resume": 0x4125E6A4,
    "c200_cluster_d_epilogue": 0x4125FF88,
    "c200_nrmt_resume": 0x412A0740,
    "c200_crop_resume": 0x412A1558,
    "c200_nctg_resume": 0x40707DDC,
    "c200_proxy_main_resume": 0x40708444,
    "c200_cap_clamp_resume": 0x410770A8,
    # Design P. The forward AF transform 0x4124EB58: the 3 targets of its crop site.
    "c200_af_fwd_stock": 0x4124EC80,  # `cmp w1, #8`: area 8 and area 2
    "c200_af_fwd_next": 0x4124EC58,  # the 16:9 crop (areas 4..7)
    "c200_af_fwd_skip": 0x4124ECD0,  # the merge after the crop
    # The inverse AF transform 0x4124F8B0: the 3 targets of its crop site.
    "c200_af_inv_stock": 0x4124FAD4,
    "c200_af_inv_next": 0x4124FA9C,
    "c200_af_inv_skip": 0x4124FB04,
    # The 2 instructions that the plane sites and the family site replace.
    "c200_af_family_resume": 0x4125DC24,
    "c200_af_plane_fwd_resume": 0x4124EBE4,
    "c200_af_plane_inv_resume": 0x4124F940,
}

#: The hit counters of the control block, with the byte offset of each one. The first
#: 11 are one array from +0x0C. The counters of 2026-12-06 come after `hook_enable`.
CTRL_COUNTERS: tuple[tuple[str, int], ...] = (
    ("hit_counter_t5", 0x0C),
    ("hit_counter_cc", 0x10),
    ("hit_counter_inner", 0x14),
    ("hit_counter_plan", 0x18),
    ("hit_counter_ce", 0x1C),
    ("hit_counter_cd", 0x20),
    ("hit_counter_nrmt", 0x24),
    ("hit_counter_crop", 0x28),
    ("hit_counter_nctg", 0x2C),
    ("hit_counter_proxy_main", 0x30),
    ("hit_counter_cap", 0x34),
    ("hit_counter_mode", 0x48),
    ("hit_counter_plan_block", 0x4C),
    ("hit_counter_af", 0x50),
)
CTRL_COUNTER_NAMES: tuple[str, ...] = tuple(name for name, _offs in CTRL_COUNTERS)
CTRL_COUNTER_OFFS: dict[str, int] = dict(CTRL_COUNTERS)
if CTRL_COUNTER_OFFS[CTRL_COUNTER_NAMES[-1]] + 4 != CTRL_BLOCK_LEN:
    raise AssertionError("the last hit counter does not end at the end of the control block")

# One group = the sites that count into one hit counter. The order is the order of
# the counters. A mask names a group or one site.
HOOK_GROUPS: dict[str, tuple[str, ...]] = {
    "t5": ("table5_nraw_r3d",),
    "cc": ("cluster_c_select", "cluster_c_374", "cluster_c_fallback"),
    "inner": ("inner_6060x3410",),
    "plan": ("plan_6064x3432",),
    "ce": ("cluster_e_6064x3432",),
    "cd": ("cluster_d_ret",),
    "nrmt": ("nrmt_6060x3410",),
    "crop": ("crop_6048x3402",),
    "nctg": ("nctg_height_3402",),
    "proxy_main": ("proxy_main_6048x3402",),
    "cap": ("engine152c_cap_clamp",),
    "mode": ("mode_exit_table", "mode_exit_common"),
    "plan_block": ("plan_block_photo",),
    "af": ("af_crop_fwd", "af_crop_inv", "af_family", "af_plane_fwd", "af_plane_inv"),
}
if tuple(HOOK_GROUPS) != tuple(name.removeprefix("hit_counter_") for name in CTRL_COUNTER_NAMES):
    raise AssertionError("HOOK_GROUPS and CTRL_COUNTER_NAMES do not have the same order")


@dataclass(frozen=True)
class HookSpec:
    name: str
    hook_va: int
    expected_stock_hex: str
    target_symbol: str


@dataclass(frozen=True)
class PostSiteGuard:
    name: str
    start_va: int
    expected_hex: str


HOOK_SPECS: tuple[HookSpec, ...] = (
    HookSpec("table5_nraw_r3d", 0x40F30B88, "680a00f9", "og_table5_nraw_hook"),
    HookSpec("cluster_c_select", 0x4125F36C, "28000079", "og_cluster_c_hook_a"),
    HookSpec("cluster_c_374", 0x4125F398, "28000079", "og_cluster_c_hook_c"),
    HookSpec("cluster_c_fallback", 0x4125F418, "28000079", "og_cluster_c_hook_b"),
    HookSpec("inner_6060x3410", 0x4125F490, "29040079", "og_inner_6060_hook"),
    HookSpec("plan_6064x3432", 0x4125D984, "09ad8152", "og_plan_hook"),
    HookSpec("cluster_e_6064x3432", 0x4125E0A8, "7f010014", "og_cluster_e_hook"),
    HookSpec("cluster_d_ret", 0x4125FF84, "e00313aa", "og_cluster_d_hook"),
    HookSpec("nrmt_6060x3410", 0x412A0738, "02000014", "og_nrmt_hook"),
    HookSpec("crop_6048x3402", 0x412A1548, "04000014", "og_crop_hook"),
    HookSpec("nctg_height_3402", 0x40707E44, "e6ffff17", "og_nctg_hook"),
    HookSpec("proxy_main_6048x3402", 0x40708440, "49a98152", "og_proxy_main_hook"),
    HookSpec("engine152c_cap_clamp", 0x410770A4, "4a01891a", "og_cap_clamp_hook"),
    # Design M of 2026-12-06. Bits 13..15, so that the bits 0..12 of the plans before
    # it keep their meaning.
    # `ret` after the pointer-table load of area 4 (types 10 to 13) of 0x41260060.
    HookSpec("mode_exit_table", 0x41260134, "c0035fd6", "og_mode_table_hook"),
    # `mov x0, x8` of the common exit of 0x41260060 (types 3 to 9 and more).
    HookSpec("mode_exit_common", 0x41260350, "e00308aa", "og_mode_common_hook"),
    # `mov x10, #0xa488`: the movie front-end block of the 6K path of 0x4125D8F0.
    HookSpec("plan_block_photo", 0x4125D988, "0a9194d2", "og_plan_block_hook"),
    # Design P of 2026-12-06: the AF geometry of the 6K N-RAW movie (bits 16..20). The
    # sites are the twins of the AF sites of the Z6III patch (read only).
    # Forward transform 0x4124EB58: `b.hs 0x4124EC80`, the 16:9 crop of areas 4..7.
    HookSpec("af_crop_fwd", 0x4124EC54, "62010054", "og_af_crop_fwd_hook"),
    # Inverse transform 0x4124F8B0: `b.hs 0x4124FAD4`, the same crop.
    HookSpec("af_crop_inv", 0x4124FA98, "e2010054", "og_af_crop_inv_hook"),
    # Family function 0x4125DC20: `mov w8, w0`.
    HookSpec("af_family", 0x4125DC20, "e803002a", "og_af_family_hook"),
    # `ldrh w12, [x23]`, after the call of the size function 0x4125DE50 (forward).
    HookSpec("af_plane_fwd", 0x4124EBE0, "ec024079", "og_af_plane_fwd_hook"),
    # `ldrsh w8, [sp, #0x15c]`, after the call of the size function (inverse).
    HookSpec("af_plane_inv", 0x4124F93C, "e8bbc279", "og_af_plane_inv_hook"),
)

#: the bit of a site in `hook_enable`: its index in HOOK_SPECS
HOOK_SITE_BITS: dict[str, int] = {spec.name: index for index, spec in enumerate(HOOK_SPECS)}
if sorted(HOOK_SITE_BITS.values()) != list(range(len(HOOK_SPECS))):
    raise AssertionError("a hook site name is in HOOK_SPECS two times")
if sorted(HOOK_SITE_BITS) != sorted(name for sites in HOOK_GROUPS.values() for name in sites):
    raise AssertionError("HOOK_GROUPS and HOOK_SPECS do not name the same sites")
ALL_HOOK_MASK = (1 << len(HOOK_SPECS)) - 1


def _check_hook_mask(mask: int) -> int:
    if not isinstance(mask, int) or mask < 0 or mask & ~ALL_HOOK_MASK:
        raise ValueError(f"hook mask {mask!r} is not a value in 0..{ALL_HOOK_MASK:#x}")
    return mask


def parse_hook_mask(text: str) -> int:
    """The mask of a text: `all`, `none`, a hex value, or group and site names.

    A name adds its sites. `!name` removes them. The mask starts at 0, unless `all`
    is a name of the list. Examples: `cc,plan,ce` is the three sites of Cluster C,
    `plan` and `ce`. `all,!t5` is all sites without Table 5. A group name and a site
    name of that group can come together: `cc,!cluster_c_374`.
    """
    value = text.strip().lower()
    if value.startswith("0x"):
        return _check_hook_mask(int(value, 16))
    tokens = [token.strip() for token in value.split(",") if token.strip()]
    if not tokens:
        raise ValueError("the hook mask text is empty")
    mask = 0
    for token in tokens:
        remove = token.startswith("!")
        name = token[1:].strip() if remove else token
        if name == "all":
            bits = ALL_HOOK_MASK
        elif name == "none":
            bits = 0
        elif name in HOOK_GROUPS:
            bits = sum(1 << HOOK_SITE_BITS[site] for site in HOOK_GROUPS[name])
        elif name in HOOK_SITE_BITS:
            bits = 1 << HOOK_SITE_BITS[name]
        else:
            raise ValueError(
                f"unknown hook or group {name!r}. Groups: {', '.join(HOOK_GROUPS)}."
                f" Sites: {', '.join(HOOK_SITE_BITS)}"
            )
        if remove:
            if name in ("all", "none"):
                raise ValueError(f"'!' needs the name of one hook or group, not {name!r}")
            mask &= ~bits
        else:
            mask |= bits
    return mask


def hook_mask_sites(mask: int) -> tuple[str, ...]:
    """The names of the sites that the mask turns on, in the order of HOOK_SPECS."""
    _check_hook_mask(mask)
    return tuple(spec.name for spec in HOOK_SPECS if mask >> HOOK_SITE_BITS[spec.name] & 1)


def format_hook_mask(mask: int) -> str:
    """A short text for a mask: a group name when all its sites are on, else its sites.

    `ALL_HOOK_MASK` is `t5,cc,inner,plan,ce,cd,nrmt,crop,nctg,proxy_main,cap,mode,plan_block,af`
    and 0 is `none`. The text of `parse_hook_mask` gives the mask again.
    """
    _check_hook_mask(mask)
    parts: list[str] = []
    for group, sites in HOOK_GROUPS.items():
        on = [site for site in sites if mask >> HOOK_SITE_BITS[site] & 1]
        if len(on) == len(sites):
            parts.append(group)
        else:
            parts.extend(on)
    return ",".join(parts) if parts else "none"

POST_SITE_GUARDS: tuple[PostSiteGuard, ...] = (
    PostSiteGuard("table5_nraw_r3d_epilogue", 0x40F30B8C, TABLE5_EPILOGUE_HEX),
    PostSiteGuard("table5_prores_raw_epilogue", 0x40F30DD0, TABLE5_EPILOGUE_HEX),
    PostSiteGuard("cluster_c_select_ret", 0x4125F370, RET_INSN_HEX),
    PostSiteGuard("cluster_c_374_ret", 0x4125F39C, RET_INSN_HEX),
    PostSiteGuard("cluster_c_fallback_ret", 0x4125F41C, RET_INSN_HEX),
    PostSiteGuard("inner_6060x3410_ret", 0x4125F494, RET_INSN_HEX),
    # The resume of the `plan_block_photo` site: movk x10, #0x29c, lsl #16; strh w8,
    # [x2, #6]. The `plan` site resumes at the `plan_block_photo` site.
    PostSiteGuard("plan_block_resume", 0x4125D98C, "8a53a0f2480c0079"),
    PostSiteGuard("cluster_e_resume", 0x4125E6A4, "11878052f00f1932080040fd"),
    PostSiteGuard("cluster_d_epilogue", 0x4125FF88, "f37b41a9f553c2a8c0035fd6"),
    PostSiteGuard("nrmt_resume", 0x412A0740, "e2230091ff0700f9"),
    PostSiteGuard("crop_resume", 0x412A1558, "e2230091ff0700f9"),
    PostSiteGuard("nctg_resume", 0x40707DDC, "e0030032284c0179c0035fd6"),
    PostSiteGuard("proxy_main_resume", 0x40708444, "281c027929200279"),
    PostSiteGuard("cap_clamp_resume", 0x410770A8, "df1e0071ed070032e80300326a1200b9"),
    # The selector 0x41260060. A `ret` alone is weak proof of the code, so each exit
    # has a guard before the site and one after it.
    # ldr x0, [x9, w8, sxtw #3]
    PostSiteGuard("mode_exit_table_prev", 0x41260130, "20d968f8"),
    # ldrsw x8, [x0, #4]; cmp w8, #9
    PostSiteGuard("mode_exit_table_next", 0x41260138, "080480b91f250071"),
    # mov x8, xzr
    PostSiteGuard("mode_exit_common_prev", 0x4126034C, "e8031faa"),
    PostSiteGuard("mode_exit_common_resume", 0x41260354, RET_INSN_HEX),
    # Design P: the AF transforms. Each target of a hook and the words around each site.
    # Forward: sub w12, w1, #4; cmp w12, #4 | add w10, w11, w11, lsl #3; sub w8, w8, w10, lsl #4
    PostSiteGuard("af_crop_fwd_prev", 0x4124EC4C, "2c1000519f110071"),
    PostSiteGuard("af_crop_fwd_next", 0x4124EC58, "6a0d0b0b08110a4b"),
    # cmp w1, #8; b.eq 0x4124ECB4 | ldrsh x10, [sp, #0x100]; cbz x10, 0x4124ED1C
    PostSiteGuard("af_crop_fwd_stock", 0x4124EC80, "3f20007180010054"),
    PostSiteGuard("af_crop_fwd_skip", 0x4124ECD0, "ea0382794a0200b4"),
    # Inverse: cmp w15, #4; shl v0.2s; sub v0.2s, v1.2s; mov w8, v0.s[1]
    PostSiteGuard("af_crop_inv_prev", 0x4124FA80, "ff1100710054280f2084a02e083c0c0e"),
    # mov w12, #0x5556; movk w12, #0x5555, lsl #16
    PostSiteGuard("af_crop_inv_next", 0x4124FA9C, "ccaa8a52acaaaa72"),
    # cmp w14, #8; b.eq 0x4124FAE4 | ldrsh x12, [x21]; sxtw x10, w10
    PostSiteGuard("af_crop_inv_stock", 0x4124FAD4, "df21007160000054"),
    PostSiteGuard("af_crop_inv_skip", 0x4124FB04, "ac0280794a7d4093"),
    # mov w0, wzr; sub w8, w8, #1
    PostSiteGuard("af_family_resume", 0x4125DC24, "e0031f2a08050051"),
    # The calls of the size function: bl 0x4125DE50
    PostSiteGuard("af_plane_fwd_prev", 0x4124EBDC, "9d3c0094"),
    # ldrh w12, [x23]; ldrh w8, [x22]
    PostSiteGuard("af_plane_fwd_resume", 0x4124EBE4, "c8024079ea068079"),
    PostSiteGuard("af_plane_inv_prev", 0x4124F938, "46390094"),
    # ldrsh w9, [sp, #0x15e]; fmov s0, w8
    PostSiteGuard("af_plane_inv_resume", 0x4124F940, "e9bfc2790001271e"),
)


def encode_aarch64_b(src_va: int, dst_va: int) -> bytes:
    """Encode an unconditional AArch64 B instruction and verify via Capstone."""
    if (src_va & 3) != 0 or (dst_va & 3) != 0:
        raise ValueError(f"Unaligned branch endpoint: {src_va:#x} -> {dst_va:#x}")
    delta = dst_va - src_va
    if not (-0x8000000 <= delta < 0x8000000):
        raise ValueError(f"Branch delta out of +/-128 MiB range: {delta:#x}")
    insn_word = 0x14000000 | ((delta >> 2) & 0x3FFFFFF)
    raw = struct.pack("<I", insn_word)

    md = capstone.Cs(capstone.CS_ARCH_ARM64, capstone.CS_MODE_LITTLE_ENDIAN)
    decoded = list(md.disasm(raw, src_va))
    if len(decoded) != 1 or decoded[0].mnemonic != "b":
        raise ValueError(f"Capstone failed to decode B instruction at {src_va:#x}")
    target_str = decoded[0].op_str.lstrip("#")
    if int(target_str, 16) != dst_va:
        raise ValueError(
            f"Capstone branch target mismatch: got {target_str}, expected {dst_va:#x}"
        )
    return raw


def verify_post_site_guards(fw_bytes: bytes) -> list[dict[str, object]]:
    """Verify exact 3-word Table 5 epilogues and RET words after Cluster C sites."""
    checked = []
    for guard in POST_SITE_GUARDS:
        off = guard.start_va - MAIN_VA_BASE
        n = len(guard.expected_hex) // 2
        actual = fw_bytes[off : off + n].hex()
        if actual != guard.expected_hex:
            raise ValueError(
                f"Post-site guard mismatch ({guard.name}) at VA {guard.start_va:#x}: "
                f"got {actual}, expected {guard.expected_hex}"
            )
        checked.append(
            {
                "name": guard.name,
                "start_va": hex(guard.start_va),
                "bytes": n,
                "expected_hex": guard.expected_hex,
                "verified": True,
            }
        )
    return checked


def build_opengate_cave(
    source_path: Path = DEFAULT_SOURCE,
    cave_va: int = CAVE_VA,
) -> BuildArtifact:
    """Compile and XIP-link the C 2.00 open-gate cave binary."""
    return build_flat_binary(
        [source_path],
        cave_va,
        entry_symbol="gate_entry",
        xip=True,
        extra_symbols=EXTERNAL_RESUME_SYMBOLS,
    )


def build_ram_mode_record(fw_bytes: bytes) -> bytes:
    """The sensor-mode record of design N: the stock 6K movie record with the words of
    `DESIGN_N_WORDS`.

    The function refuses an image whose record is not the stock C 2.00 record. So a
    wrong offset, or an image of another version, gives no record.
    """
    size = MODE_RECORD_WORDS * 2
    start = MODE_RECORD_FILE_OFFSET
    stock = fw_bytes[start : start + size]
    where = f"sensor-mode record at file offset {start:#x} (VA {MODE_RECORD_VA:#x})"
    if len(stock) != size:
        raise ValueError(f"{where} is outside the image")
    if hashlib.sha256(stock).hexdigest() != MODE_RECORD_SHA256:
        words = struct.unpack(f"<{MODE_RECORD_WORDS}H", stock)
        for index, old, _new in DESIGN_N_WORDS:
            if words[index] != old:
                raise ValueError(
                    f"{where}: word {index} is {words[index]}, not {old}."
                    " It is not the stock C 2.00 record."
                )
        raise ValueError(f"{where} is not the stock C 2.00 record (sha256 differs)")
    record = bytearray(stock)
    for index, _old, new in DESIGN_N_WORDS:
        struct.pack_into("<H", record, index * 2, new)
    return bytes(record)


def create_patch_bundle(
    *,
    source_path: Path = DEFAULT_SOURCE,
    firmware_path: Path | None = None,
    out_dir: Path | None = None,
    cave_va: int = CAVE_VA,
) -> dict[str, object]:
    """Build the cave + branch descriptors and verify stock + epilogue/RET bytes read-only."""
    artifact = build_opengate_cave(source_path=source_path, cave_va=cave_va)
    cave_eg_off = cave_va - MAIN_VA_BASE
    cave_copy1_pa = COPY1_RAM_PA_BASE + (cave_va - COPY1_VA_BASE)

    fw_bytes: bytes | None = None
    firmware_sha256: str | None = None
    cave_zero_verified = False
    post_guards: list[dict[str, object]] = []
    ram_record: bytes | None = None
    if firmware_path is not None:
        fw_bytes = firmware_path.read_bytes()
        firmware_sha256 = hashlib.sha256(fw_bytes).hexdigest()
        cave_slice = fw_bytes[cave_eg_off : cave_eg_off + len(artifact.binary)]
        if len(cave_slice) != len(artifact.binary):
            raise ValueError("Firmware too small for configured cave offset")
        if any(b != 0 for b in cave_slice):
            raise ValueError(
                f"Cave at eg {cave_eg_off:#x} ({len(artifact.binary)} B) is not zero-filled"
            )
        cave_zero_verified = True
        post_guards = verify_post_site_guards(fw_bytes)
        ram_record = build_ram_mode_record(fw_bytes)

    hooks_out: list[dict[str, object]] = []
    for mask_bit, spec in enumerate(HOOK_SPECS):
        if spec.target_symbol not in artifact.symbols:
            raise KeyError(f"Missing compiled symbol {spec.target_symbol}")
        dst_va = artifact.symbols[spec.target_symbol]
        patch_bytes = encode_aarch64_b(spec.hook_va, dst_va)
        eg_off = spec.hook_va - MAIN_VA_BASE
        copy1_pa = COPY1_RAM_PA_BASE + (spec.hook_va - COPY1_VA_BASE)
        if fw_bytes is not None:
            actual_stock = fw_bytes[eg_off : eg_off + 4].hex()
            if actual_stock != spec.expected_stock_hex:
                raise ValueError(
                    f"Stock bytes mismatch at VA {spec.hook_va:#x}: "
                    f"got {actual_stock}, expected {spec.expected_stock_hex}"
                )
        hooks_out.append(
            {
                "name": spec.name,
                "hook_va": hex(spec.hook_va),
                "eg_offset": hex(eg_off),
                "copy1_ram_pa": hex(copy1_pa),
                "stock_hex": spec.expected_stock_hex,
                "target_symbol": spec.target_symbol,
                "target_va": hex(dst_va),
                "patch_hex": patch_bytes.hex(),
                "mask_bit": mask_bit,
            }
        )

    # One entry per hook site, so that each site has its own bit. A target symbol
    # that two sites share would make one bit gate two sites.
    if len({str(hook["target_va"]) for hook in hooks_out}) != len(hooks_out):
        raise ValueError("two hook sites share one entry of the cave: each site needs its own bit")

    bundle: dict[str, object] = {
        "schema": "c200-opengate-patch-bundle/3",
        "dry_run_read_only": True,
        "og_ctrl_addr": hex(OG_CTRL_ADDR),
        "og_ctrl_magic": hex(OG_CTRL_MAGIC),
        "og_ctrl_magic_inv": hex(OG_CTRL_MAGIC_INV),
        "ctrl_counter_names": list(CTRL_COUNTER_NAMES),
        "ctrl_counter_offs": {name: hex(offs) for name, offs in CTRL_COUNTERS},
        "ctrl_hook_enable_off": hex(CTRL_HOOK_ENABLE_OFF),
        "ctrl_block_len": hex(CTRL_BLOCK_LEN),
        "all_hook_mask": hex(ALL_HOOK_MASK),
        "hook_mask_bits": dict(HOOK_SITE_BITS),
        "hook_groups": {group: list(sites) for group, sites in HOOK_GROUPS.items()},
        "table5_shared_note": "N-RAW (typ=6) and R3D NE (typ=7) share VA 0x40F30B4C; gated <= 30p. ProRes RAW unhooked.",
        "cave": {
            "va": hex(cave_va),
            "eg_offset": hex(cave_eg_off),
            "copy1_ram_pa": hex(cave_copy1_pa),
            "bytes": len(artifact.binary),
            "sha256": hashlib.sha256(artifact.binary).hexdigest(),
            "zero_filled_in_firmware": cave_zero_verified,
            "hex": artifact.binary.hex(),
        },
        # None without a firmware image: the plan builder refuses such a bundle.
        "ram_record": (
            None
            if ram_record is None
            else {
                "source_va": hex(MODE_RECORD_VA),
                "file_offset": hex(MODE_RECORD_FILE_OFFSET),
                "stock_sha256": MODE_RECORD_SHA256,
                "address": hex(OG_CTRL_ADDR + RAM_RECORD_CTRL_OFF),
                "ctrl_off": hex(RAM_RECORD_CTRL_OFF),
                "words": MODE_RECORD_WORDS,
                "length": len(ram_record),
                "sha256": hashlib.sha256(ram_record).hexdigest(),
                "words_changed": [
                    {"index": index, "offset": hex(2 * index - 8), "old": old, "new": new}
                    for index, old, new in DESIGN_N_WORDS
                ],
                "hex": ram_record.hex(),
            }
        ),
        "symbols": {k: hex(v) for k, v in sorted(artifact.symbols.items())},
        "hooks": hooks_out,
        "post_site_guards": post_guards,
        "firmware_path": str(firmware_path) if firmware_path else None,
        "firmware_sha256": firmware_sha256,
    }

    if out_dir is not None:
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "og_cave.bin").write_bytes(artifact.binary)
        (out_dir / "patch_bundle.json").write_text(
            json.dumps(bundle, indent=2) + "\n", encoding="utf-8"
        )
    return bundle


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Build & validate C 2.00 Open-Gate ARM64 hooks")
    ap.add_argument("--source", type=Path, default=DEFAULT_SOURCE)
    ap.add_argument("--firmware", type=Path, default=None)
    ap.add_argument("--out-dir", type=Path, default=None)
    ap.add_argument("--dry-run", action="store_true", help="Verify stock + epilogue/RET bytes read-only")
    args = ap.parse_args(argv)

    bundle = create_patch_bundle(
        source_path=args.source,
        firmware_path=args.firmware,
        out_dir=args.out_dir,
    )
    print(
        json.dumps(
            {
                "schema": bundle["schema"],
                "og_ctrl_addr": bundle["og_ctrl_addr"],
                "cave_va": bundle["cave"]["va"],
                "cave_bytes": bundle["cave"]["bytes"],
                "cave_sha256": bundle["cave"]["sha256"],
                "zero_filled_in_firmware": bundle["cave"]["zero_filled_in_firmware"],
                "hook_count": len(bundle["hooks"]),
                "post_site_guards_verified": len(bundle["post_site_guards"]),
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
