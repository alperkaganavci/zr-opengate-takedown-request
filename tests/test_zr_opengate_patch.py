"""Full-function Unicorn ARM64 and dry-run verification tests for C 2.00 Open-Gate hooks."""
from __future__ import annotations

import hashlib
import pathlib
import random
import struct
import sys

import pytest
import unicorn
import unicorn.arm64_const as uca

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.zr_opengate_patch import (
    ALL_HOOK_MASK,
    CAVE_VA,
    CTRL_BLOCK_LEN,
    CTRL_COUNTER_NAMES,
    CTRL_COUNTER_OFFS,
    CTRL_HOOK_ENABLE_OFF,
    DESIGN_N_WORDS,
    HOOK_GROUPS,
    HOOK_SITE_BITS,
    HOOK_SPECS,
    MAIN_VA_BASE,
    MODE_RECORD_FILE_OFFSET,
    MODE_RECORD_VA,
    MODE_RECORD_WORDS,
    OG_CTRL_ADDR,
    OG_CTRL_MAGIC,
    OG_CTRL_MAGIC_INV,
    RAM_RECORD_CTRL_OFF,
    build_ram_mode_record,
    create_patch_bundle,
    encode_aarch64_b,
    format_hook_mask,
    hook_mask_sites,
    parse_hook_mask,
    verify_post_site_guards,
)

EG_PATH = REPO_ROOT / "payloads" / "official-2.00" / "eg2210_0200i0.b"

# magic, magic_inv, safe_mode, 11 hit counters, DONE, CALLS, FAILS, hook_enable, 3 hit counters
CTRL_NUM_WORDS = CTRL_BLOCK_LEN // 4
CTRL_MASK_WORD = CTRL_HOOK_ENABLE_OFF // 4
#: The word of each hit counter, in the order of the counters.
COUNTER_WORDS = tuple(offs // 4 for offs in CTRL_COUNTER_OFFS.values())
assert COUNTER_WORDS[:11] == tuple(range(3, 14)) and COUNTER_WORDS[11:] == (18, 19, 20)
CTRL_AF_WORD = CTRL_COUNTER_OFFS["hit_counter_af"] // 4
assert CTRL_AF_WORD == 20
#: The 5 sites of design P (the AF geometry of the 6K N-RAW movie) are bits 16..20.
AF_BITS = sum(1 << bit for bit in range(16, 21))
# The sensor-mode record selector 0x41260060 and its two records.
SELECTOR = 0x41260060
REC_6K = 0xA029CC448
#: The record of the photo live view (6048 x 4032). The selector hands it out for type 19.
REC_FULL = 0xA029CBE68
#: The sensor-mode record of design N, on the page of the control block.
RAM_RECORD = OG_CTRL_ADDR + RAM_RECORD_CTRL_OFF
BLOCK_MOVIE = 0xA029CA488
BLOCK_PHOTO = 0xA029CA468
# The AF transforms of design P: forward 0x4124EB58, inverse 0x4124F8B0. A transform gets a
# point (2 x i32, in 1/256 px), its frame, 2 outputs and a plan (type, area, 3 fields, 1 byte).
AF_FWD, AF_INV = 0x4124EB58, 0x4124F8B0
AF_FWD_MERGE, AF_INV_MERGE = 0x4124ECD0, 0x4124FB04  # the merge after the 16:9 crop
AF_FWD_SITE, AF_INV_SITE = 0x4124EC54, 0x4124FA98  # the `b.hs` of the crop: the state before it
AF_FWD_SIZED, AF_INV_SIZED = 0x4124EC40, 0x4124F9AC  # after the plane site, before the crop
AF_FAMILY = 0x4125DC20
#: The center of the full frame 6048 x 4032. The transforms take it with no scaling.
AF_POINT = (3024 << 8, 2016 << 8)
#: The addresses where a test stops a stock function before its end. Unicorn 2 does not
#: always stop at the `until` address of `emu_start` when a later run on the same machine
#: names an address before the one of an earlier run (2026-12-06: the run went on to `ret`
#: and past it). So each stop address gets one code hook when the machine is built. The
#: hook stops the run only while `_STOP_AT` has the address.
_STOP_AT: set[int] = set()


def _stopper(uc: unicorn.Uc, address: int, _size: int, _user: None) -> None:
    if address in _STOP_AT:
        uc.emu_stop()
AF_PLANES_6K = (1, 9, 19, 21)  # the 4 words of 16 bits of the descriptor that are 1080
#: The descriptor of the size function for a plan of type 10 or 12 (6K N-RAW), stock. The
#: other 38 words are 0. The planes are 1920 x 1080; the window is 6048 x 3402.
AF_STOCK_6K = {
    0: 1920, 1: 1080, 6: 6048, 7: 3402, 8: 1920, 9: 1080, 10: 8, 11: 14,
    18: 1920, 19: 1080, 20: 1920, 21: 1080,
    36: 6064, 37: 3432, 38: 6064, 39: 3432, 50: 6064, 51: 3432,
}


def _write_ctrl(
    mu: unicorn.Uc,
    *,
    enable: int,
    safe_mode: int,
    mask: int = ALL_HOOK_MASK,
    magic: int | None = None,
    magic_inv: int | None = None,
) -> None:
    m = (OG_CTRL_MAGIC if enable else 0) if magic is None else magic
    mi = (OG_CTRL_MAGIC_INV if enable else 0) if magic_inv is None else magic_inv
    mu.mem_write(
        OG_CTRL_ADDR,
        struct.pack(
            f"<{CTRL_NUM_WORDS}I",
            m, mi, safe_mode, *([0] * 14), (mask if enable else 0), 0, 0, 0,
        ),
    )


def _read_ctrl(mu: unicorn.Uc) -> tuple[int, ...]:
    return struct.unpack(f"<{CTRL_NUM_WORDS}I", mu.mem_read(OG_CTRL_ADDR, CTRL_NUM_WORDS * 4))


def test_branch_encoding_xip_and_epilogue_guards(tmp_path: pathlib.Path) -> None:
    bundle = create_patch_bundle(out_dir=tmp_path)
    assert bundle["schema"] == "c200-opengate-patch-bundle/3"
    assert bundle["og_ctrl_addr"] == hex(0xA065CF000)
    assert bundle["og_ctrl_magic"] == hex(OG_CTRL_MAGIC)
    assert bundle["og_ctrl_magic_inv"] == hex(OG_CTRL_MAGIC_INV)
    assert len(bundle["hooks"]) == 21
    # `hook_enable`: one bit for each site, one entry of the cave for each site.
    assert bundle["ctrl_hook_enable_off"] == "0x44"
    assert bundle["all_hook_mask"] == "0x1fffff"
    assert bundle["ctrl_block_len"] == "0x54"
    assert bundle["ctrl_counter_names"][-3:] == [
        "hit_counter_mode", "hit_counter_plan_block", "hit_counter_af",
    ]
    assert bundle["ctrl_counter_offs"]["hit_counter_mode"] == "0x48"
    assert bundle["ctrl_counter_offs"]["hit_counter_plan_block"] == "0x4c"
    assert bundle["ctrl_counter_offs"]["hit_counter_af"] == "0x50"
    assert bundle["hook_mask_bits"] == {h["name"]: h["mask_bit"] for h in bundle["hooks"]}
    assert [h["mask_bit"] for h in bundle["hooks"]] == list(range(21))
    assert len({h["target_va"] for h in bundle["hooks"]}) == 21
    # The bits 0..12 keep their meaning: the plans of the camera bisect use them.
    assert [h["name"] for h in bundle["hooks"]][:13] == [
        "table5_nraw_r3d", "cluster_c_select", "cluster_c_374", "cluster_c_fallback",
        "inner_6060x3410", "plan_6064x3432", "cluster_e_6064x3432", "cluster_d_ret",
        "nrmt_6060x3410", "crop_6048x3402", "nctg_height_3402", "proxy_main_6048x3402",
        "engine152c_cap_clamp",
    ]
    assert [(h["hook_va"], h["target_symbol"]) for h in bundle["hooks"][13:]] == [
        ("0x41260134", "og_mode_table_hook"),
        ("0x41260350", "og_mode_common_hook"),
        ("0x4125d988", "og_plan_block_hook"),
        ("0x4124ec54", "og_af_crop_fwd_hook"),
        ("0x4124fa98", "og_af_crop_inv_hook"),
        ("0x4125dc20", "og_af_family_hook"),
        ("0x4124ebe0", "og_af_plane_fwd_hook"),
        ("0x4124f93c", "og_af_plane_inv_hook"),
    ]
    assert bundle["hook_groups"]["af"] == [
        "af_crop_fwd", "af_crop_inv", "af_family", "af_plane_fwd", "af_plane_inv",
    ]
    assert [h["target_symbol"] for h in bundle["hooks"]][:4] == [
        "og_table5_nraw_hook",
        "og_cluster_c_hook_a",
        "og_cluster_c_hook_c",
        "og_cluster_c_hook_b",
    ]
    for h in bundle["hooks"]:
        raw = encode_aarch64_b(int(h["hook_va"], 16), int(h["target_va"], 16))
        assert raw.hex() == h["patch_hex"]

    if not EG_PATH.is_file():
        pytest.skip("local decrypted C 2.00 MAIN not present")

    dry = create_patch_bundle(firmware_path=EG_PATH, out_dir=tmp_path)
    assert dry["cave"]["zero_filled_in_firmware"] is True
    assert len(dry["post_site_guards"]) == 31

    # Corrupt one epilogue word and verify rejection
    bad_fw = bytearray(EG_PATH.read_bytes())
    bad_fw[0x40F30B8C - MAIN_VA_BASE : 0x40F30B8C - MAIN_VA_BASE + 4] = b"\x1f\x20\x03\xd5"
    with pytest.raises(ValueError, match="Post-site guard mismatch"):
        verify_post_site_guards(bytes(bad_fw))

    # Corrupt RET after Cluster C fallback and verify rejection
    bad_fw2 = bytearray(EG_PATH.read_bytes())
    bad_fw2[0x4125F41C - MAIN_VA_BASE : 0x4125F41C - MAIN_VA_BASE + 4] = b"\x1f\x20\x03\xd5"
    with pytest.raises(ValueError, match="cluster_c_fallback_ret"):
        verify_post_site_guards(bytes(bad_fw2))

    # Corrupt the RET after the common exit of the selector and verify rejection
    bad_fw3 = bytearray(EG_PATH.read_bytes())
    bad_fw3[0x41260354 - MAIN_VA_BASE : 0x41260354 - MAIN_VA_BASE + 4] = b"\x1f\x20\x03\xd5"
    with pytest.raises(ValueError, match="mode_exit_common_resume"):
        verify_post_site_guards(bytes(bad_fw3))

    # A word that is not the stock instruction at a new site is refused.
    class _Image:
        def __init__(self, blob: bytes) -> None:
            self._blob = blob

        def read_bytes(self) -> bytes:
            return self._blob

    for site in (
        0x41260134, 0x41260350, 0x4125D988, 0x4124EC54, 0x4124FA98, 0x4125DC20, 0x4124EBE0,
        0x4124F93C,
    ):
        bad = bytearray(EG_PATH.read_bytes())
        bad[site - MAIN_VA_BASE : site - MAIN_VA_BASE + 4] = b"\x1f\x20\x03\xd5"
        with pytest.raises(ValueError, match="Stock bytes mismatch"):
            create_patch_bundle(firmware_path=_Image(bytes(bad)))  # type: ignore[arg-type]

    # A word that is not the stock code at the targets of an AF site is refused.
    for site, guard in (
        (0x4124EC80, "af_crop_fwd_stock"),
        (0x4124ECD0, "af_crop_fwd_skip"),
        (0x4124FAD4, "af_crop_inv_stock"),
        (0x4124FB04, "af_crop_inv_skip"),
        (0x4125DC24, "af_family_resume"),
    ):
        bad = bytearray(EG_PATH.read_bytes())
        bad[site - MAIN_VA_BASE : site - MAIN_VA_BASE + 4] = b"\x1f\x20\x03\xd5"
        with pytest.raises(ValueError, match=guard):
            verify_post_site_guards(bytes(bad))


def _run_full_table5(
    mu: unicorn.Uc,
    *,
    sp_top: int,
    arg_buf: int,
    out_buf: int,
    mode_hi: int,
    res_idx: int,
    rate_idx: int,
) -> bytes:
    """Execute complete VA 0x40F30B4C from prologue through RET and return 24-B output."""
    ret_addr = 0x40F30F00
    mu.mem_write(arg_buf, struct.pack("<4I", 0, res_idx, rate_idx, mode_hi))
    mu.mem_write(out_buf, b"\x00" * 24)
    mu.reg_write(uca.UC_ARM64_REG_SP, sp_top)
    mu.reg_write(uca.UC_ARM64_REG_X30, ret_addr)
    mu.reg_write(uca.UC_ARM64_REG_X0, arg_buf)
    mu.reg_write(uca.UC_ARM64_REG_X1, out_buf)
    mu.reg_write(uca.UC_ARM64_REG_X19, 0x1919191919191919)
    mu.reg_write(uca.UC_ARM64_REG_X20, 0x2020202020202020)
    mu.reg_write(uca.UC_ARM64_REG_X21, 0x2121212121212121)

    mu.emu_start(0x40F30B4C, ret_addr)

    assert mu.reg_read(uca.UC_ARM64_REG_X19) == 0x1919191919191919
    assert mu.reg_read(uca.UC_ARM64_REG_X20) == 0x2020202020202020
    assert mu.reg_read(uca.UC_ARM64_REG_X21) == 0x2121212121212121
    assert mu.reg_read(uca.UC_ARM64_REG_SP) == sp_top
    return bytes(mu.mem_read(out_buf, 24))


def test_full_stock_table5_function_in_unicorn(tmp_path: pathlib.Path) -> None:
    if not EG_PATH.is_file():
        pytest.skip("local decrypted C 2.00 MAIN not present")
    fw = EG_PATH.read_bytes()
    bundle = create_patch_bundle(firmware_path=EG_PATH, out_dir=tmp_path)
    cave_bytes = bytes.fromhex(bundle["cave"]["hex"])

    def build_mu(*, patched: bool) -> tuple[unicorn.Uc, int, int, int]:
        mu = unicorn.Uc(unicorn.UC_ARCH_ARM64, unicorn.UC_MODE_ARM)
        # Code + sentinel page 0x40F30000..0x40F32000
        mu.mem_map(0x40F30000, 0x2000)
        mu.mem_write(0x40F30B4C, fw[0x40F30B4C - MAIN_VA_BASE : 0x40F30C60 - MAIN_VA_BASE])
        if patched:
            mu.mem_write(0x40F30B88, bytes.fromhex(bundle["hooks"][0]["patch_hex"]))
        mu.mem_write(0x40F30F00, bytes.fromhex("c0035fd6"))

        # Jump tables + Table 5 data (0x42BB8B40..0x42BB9010 mapped inside 0x42BB8000..0x42BBA000)
        mu.mem_map(0x42BB8000, 0x2000)
        mu.mem_write(0x42BB8000, fw[0x42BB8000 - MAIN_VA_BASE : 0x42BBA000 - MAIN_VA_BASE])

        # Compiled XIP cave page + control block page
        mu.mem_map(0x40AA7000, 0x2000)
        mu.mem_write(CAVE_VA, cave_bytes)
        mu.mem_map(OG_CTRL_ADDR & ~0xFFF, 0x1000)

        stack_base = 0x80000000
        scratch_base = 0x80010000
        mu.mem_map(stack_base, 0x4000)
        mu.mem_map(scratch_base, 0x2000)
        return mu, stack_base + 0x2000, scratch_base, scratch_base + 0x100

    mu_stock, sp_s, arg_s, out_s = build_mu(patched=False)
    mu_hook, sp_h, arg_h, out_h = build_mu(patched=True)

    # Enumerate valid index mappings matching VA 0x40F30B98 across all 46 rows
    cases: list[tuple[int, int, int, int]] = []
    # High half (mode_hi=0): res=0 rate in 3..6 -> rows 1..4; res=1 rate in 0..6 -> rows 5..11;
    # res=2 rate in 0..3 -> rows 12..15; res=3 rate in 0..6 -> rows 16..22 (plus row 0 for mode_hi=0 res=0 rate=2? Note idx formula!)
    for mode_hi in (0, 1):
        for res_idx in range(4):
            for rate_idx in range(9):
                cases.append((mode_hi, res_idx, rate_idx, -1))

    # 1. Compare Hook OFF and Safe Mode against Stock byte-for-byte on every combination
    for mode_hi, res_idx, rate_idx, _ in cases:
        stock_rec = _run_full_table5(mu_stock, sp_top=sp_s, arg_buf=arg_s, out_buf=out_s, mode_hi=mode_hi, res_idx=res_idx, rate_idx=rate_idx)

        _write_ctrl(mu_hook, enable=0, safe_mode=0)
        off_rec = _run_full_table5(mu_hook, sp_top=sp_h, arg_buf=arg_h, out_buf=out_h, mode_hi=mode_hi, res_idx=res_idx, rate_idx=rate_idx)
        assert off_rec == stock_rec, f"OFF mismatch at ({mode_hi}, {res_idx}, {rate_idx})"

        _write_ctrl(mu_hook, enable=1, safe_mode=1)
        safe_rec = _run_full_table5(mu_hook, sp_top=sp_h, arg_buf=arg_h, out_buf=out_h, mode_hi=mode_hi, res_idx=res_idx, rate_idx=rate_idx)
        assert safe_rec == stock_rec, f"SAFE_MODE mismatch at ({mode_hi}, {res_idx}, {rate_idx})"
        assert _read_ctrl(mu_hook)[3] == 0

    # 2. Hook ON -> ONLY 6060x3410 at <= 30p changes to 6060x4040 + scaled bps
    _write_ctrl(mu_hook, enable=1, safe_mode=0)
    modified_rates: list[tuple[int, int, float, int]] = []
    high_rate_unchanged = 0
    for mode_hi, res_idx, rate_idx, _ in cases:
        stock_rec = _run_full_table5(mu_stock, sp_top=sp_s, arg_buf=arg_s, out_buf=out_s, mode_hi=mode_hi, res_idx=res_idx, rate_idx=rate_idx)
        on_rec = _run_full_table5(mu_hook, sp_top=sp_h, arg_buf=arg_h, out_buf=out_h, mode_hi=mode_hi, res_idx=res_idx, rate_idx=rate_idx)
        w, h, num, den, res, bps = struct.unpack("<HHIIIQ", stock_rec)
        ow, oh, onum, oden, ores, obps = struct.unpack("<HHIIIQ", on_rec)
        if (w, h) == (6060, 3410) and den != 0 and num <= 30 * den:
            assert (ow, oh, onum, oden, ores) == (6060, 4040, num, den, res)
            assert obps == (bps * 4032) // 3402
            modified_rates.append((mode_hi, rate_idx, num / den, obps))
        else:
            if (w, h) == (6060, 3410) and num > 30 * den:
                high_rate_unchanged += 1
            assert on_rec == stock_rec, f"Unexpected change on ({mode_hi}, {res_idx}, {rate_idx}): {w}x{h} {num}/{den}"

    # 60p/50p must remain stock (6060x3410); <=30p FX modes (High & Normal 29.97p/25p/23.976p = 6 pairs) modified
    assert high_rate_unchanged >= 3
    assert len(modified_rates) == 6
    assert _read_ctrl(mu_hook)[3] == 6


def _run_full_cluster_c(
    mu: unicorn.Uc,
    *,
    entry_va: int,
    sp_top: int,
    arg_buf: int,
    out_buf: int,
    w4: int,
    w8: int,
    special_tuple: tuple[int, int, int, int] = (1, 0, 0, 0),
) -> bytes:
    """Execute complete Cluster C function (`0x4125F330` or `0x4125F3A0`) and return written 4 bytes."""
    ret_addr = 0x4125F800
    b0, f14, f20, f24 = special_tuple
    buf = bytearray(0x28)
    struct.pack_into("<I", buf, 0, b0)
    struct.pack_into("<II", buf, 4, w4, w8)
    struct.pack_into("<I", buf, 0x14, f14)
    struct.pack_into("<II", buf, 0x20, f20, f24)
    mu.mem_write(arg_buf, bytes(buf))
    mu.mem_write(out_buf, b"\x00\x00\x00\x00")

    mu.reg_write(uca.UC_ARM64_REG_SP, sp_top)
    mu.reg_write(uca.UC_ARM64_REG_X30, ret_addr)
    mu.reg_write(uca.UC_ARM64_REG_X0, arg_buf)
    mu.reg_write(uca.UC_ARM64_REG_X1, out_buf)
    mu.reg_write(uca.UC_ARM64_REG_X19, 0x1919191919191919)
    mu.reg_write(uca.UC_ARM64_REG_X20, 0x2020202020202020)

    mu.emu_start(entry_va, ret_addr)
    assert mu.reg_read(uca.UC_ARM64_REG_X19) == 0x1919191919191919
    assert mu.reg_read(uca.UC_ARM64_REG_X20) == 0x2020202020202020
    assert mu.reg_read(uca.UC_ARM64_REG_SP) == sp_top
    return bytes(mu.mem_read(out_buf, 4))


def test_full_stock_cluster_c_functions_in_unicorn(tmp_path: pathlib.Path) -> None:
    if not EG_PATH.is_file():
        pytest.skip("local decrypted C 2.00 MAIN not present")
    fw = EG_PATH.read_bytes()
    bundle = create_patch_bundle(firmware_path=EG_PATH, out_dir=tmp_path)
    cave_bytes = bytes.fromhex(bundle["cave"]["hex"])

    data_off = 0x4F63000
    data_ram = 0xA02808000

    def build_mu(*, patched: bool) -> tuple[unicorn.Uc, int, int, int]:
        mu = unicorn.Uc(unicorn.UC_ARCH_ARM64, unicorn.UC_MODE_ARM)
        # Code page 0x4125F000..0x41260000
        mu.mem_map(0x4125F000, 0x1000)
        mu.mem_write(0x4125F000, fw[0x4125F000 - MAIN_VA_BASE : 0x41260000 - MAIN_VA_BASE])
        if patched:
            by_name = {h["name"]: bytes.fromhex(h["patch_hex"]) for h in bundle["hooks"]}
            for hname, hva in (
                ("cluster_c_select", 0x4125F36C),
                ("cluster_c_374", 0x4125F398),
                ("cluster_c_fallback", 0x4125F418),
                ("inner_6060x3410", 0x4125F490),
            ):
                mu.mem_write(hva, by_name[hname])
        mu.mem_write(0x4125F800, bytes.fromhex("c0035fd6"))

        # Real .data Cluster C page at RAM 0xA02D26000..0xA02D27000
        mu.mem_map(0xA02D26000, 0x1000)
        off_d = data_off + (0xA02D26000 - data_ram)
        mu.mem_write(0xA02D26000, fw[off_d : off_d + 0x1000])

        # Compiled XIP cave page + control block page
        mu.mem_map(0x40AA7000, 0x2000)
        mu.mem_write(CAVE_VA, cave_bytes)
        mu.mem_map(OG_CTRL_ADDR & ~0xFFF, 0x1000)

        stack_base = 0x80000000
        scratch_base = 0x80010000
        mu.mem_map(stack_base, 0x4000)
        mu.mem_map(scratch_base, 0x2000)
        return mu, stack_base + 0x2000, scratch_base, scratch_base + 0x100

    mu_stock, sp_s, arg_s, out_s = build_mu(patched=False)
    mu_hook, sp_h, arg_h, out_h = build_mu(patched=True)

    # Sweep 0x4125F330 (sel=0/1, idx=0..21), 0x4125F374 (idx=0..10), and 0x4125F3A0 (b0=0, normal idx=0..21 + special 4040x2288)
    invocations: list[tuple[int, int, int, tuple[int, int, int, int]]] = []
    for sel in (0, 1):
        for idx in range(22):
            invocations.append((0x4125F330, idx, sel, (0, 0, 0, 0)))
    for idx in range(11):
        invocations.append((0x4125F374, idx, 0, (0, 0, 0, 0)))
    for idx in range(22):
        invocations.append((0x4125F3A0, idx, 0, (0, 0, 0, 0)))
    invocations.append((0x4125F3A0, 3, 0, (0, 1, 5, 3)))  # special 4040x2288 branch

    # 1. OFF and SAFE_MODE -> byte-exact match on every single call
    for entry, idx, sel, spec in invocations:
        st = _run_full_cluster_c(mu_stock, entry_va=entry, sp_top=sp_s, arg_buf=arg_s, out_buf=out_s, w4=idx, w8=sel, special_tuple=spec)
        _write_ctrl(mu_hook, enable=0, safe_mode=0)
        off = _run_full_cluster_c(mu_hook, entry_va=entry, sp_top=sp_h, arg_buf=arg_h, out_buf=out_h, w4=idx, w8=sel, special_tuple=spec)
        assert off == st
        _write_ctrl(mu_hook, enable=1, safe_mode=1)
        safe = _run_full_cluster_c(mu_hook, entry_va=entry, sp_top=sp_h, arg_buf=arg_h, out_buf=out_h, w4=idx, w8=sel, special_tuple=spec)
        assert safe == st
    assert _read_ctrl(mu_hook)[4] == 0

    # 2. ON -> exact 6K 16:9 pairs (6048x3402, 6064x3432, 6132x3560) rewrite to 3:2; all others remain stock
    _write_ctrl(mu_hook, enable=1, safe_mode=0)
    cc_expected = {(6048, 3402): 4032, (6064, 3432): 4040, (6132, 3560): 4168}
    rewrites = 0
    for entry, idx, sel, spec in invocations:
        st = _run_full_cluster_c(mu_stock, entry_va=entry, sp_top=sp_s, arg_buf=arg_s, out_buf=out_s, w4=idx, w8=sel, special_tuple=spec)
        on = _run_full_cluster_c(mu_hook, entry_va=entry, sp_top=sp_h, arg_buf=arg_h, out_buf=out_h, w4=idx, w8=sel, special_tuple=spec)
        sw, sh = struct.unpack("<HH", st)
        ow, oh = struct.unpack("<HH", on)
        if (sw, sh) in cc_expected:
            assert (ow, oh) == (sw, cc_expected[(sw, sh)])
            rewrites += 1
        else:
            assert on == st, f"Unexpected Cluster C change at ({hex(entry)}, {idx}, {sel}): {sw}x{sh} -> {ow}x{oh}"

    assert rewrites == 7  # 6048x3402 x2, 6064x3432 x4 (incl. sel=1 idx=14), 6132x3560 x1
    assert _read_ctrl(mu_hook)[4] == rewrites

    # 3. Also test 0x4125F420 (inner_6060x3410): 6060x3410 -> 6060x4040 ON, 4040x2276 & 3996x2248 untouched, OFF/SAFE stock
    inner_cases = [
        (0, 3, 1, 0, 3),  # 6060x3410
        (0, 3, 1, 5, 3),  # 4040x2276
        (0, 4, 1, 0, 3),  # 3996x2248
    ]
    for b0, f4, f14, f20, f24 in inner_cases:
        st = _run_full_cluster_c(mu_stock, entry_va=0x4125F420, sp_top=sp_s, arg_buf=arg_s, out_buf=out_s, w4=f4, w8=0, special_tuple=(b0, f14, f20, f24))
        _write_ctrl(mu_hook, enable=0, safe_mode=0)
        assert _run_full_cluster_c(mu_hook, entry_va=0x4125F420, sp_top=sp_h, arg_buf=arg_h, out_buf=out_h, w4=f4, w8=0, special_tuple=(b0, f14, f20, f24)) == st
        _write_ctrl(mu_hook, enable=1, safe_mode=1)
        assert _run_full_cluster_c(mu_hook, entry_va=0x4125F420, sp_top=sp_h, arg_buf=arg_h, out_buf=out_h, w4=f4, w8=0, special_tuple=(b0, f14, f20, f24)) == st
    _write_ctrl(mu_hook, enable=1, safe_mode=0)
    for b0, f4, f14, f20, f24 in inner_cases:
        st = _run_full_cluster_c(mu_stock, entry_va=0x4125F420, sp_top=sp_s, arg_buf=arg_s, out_buf=out_s, w4=f4, w8=0, special_tuple=(b0, f14, f20, f24))
        on = _run_full_cluster_c(mu_hook, entry_va=0x4125F420, sp_top=sp_h, arg_buf=arg_h, out_buf=out_h, w4=f4, w8=0, special_tuple=(b0, f14, f20, f24))
        sw, sh = struct.unpack("<HH", st)
        ow, oh = struct.unpack("<HH", on)
        if (sw, sh) == (6060, 3410):
            assert (ow, oh) == (6060, 4040)
        else:
            assert on == st
    assert _read_ctrl(mu_hook)[5] == 1


def _build_full_pipeline_unicorn(
    fw: bytes, bundle: dict[str, object], *, patched: bool
) -> tuple[unicorn.Uc, int, int, int]:
    """Map all C 2.00 code/data pages touched by the 21 open-gate hooks into one Unicorn instance."""
    mu = unicorn.Uc(unicorn.UC_ARCH_ARM64, unicorn.UC_MODE_ARM)
    mu.reg_write(uca.UC_ARM64_REG_CPACR_EL1, 0x3 << 20)

    data_off = 0x4F63000
    data_ram = 0xA02808000

    # Code pages: Table5 (0x40F30000), Cluster C/D/E/Plan (0x4125D000..0x41260000),
    # the sensor-mode record selector (0x41260000..0x41261000),
    # NRMT & Crop (0x412A0000..0x412A2000), Helper 0x41385F50 (0x41385000), Memcpy (0x41488000),
    # NCTG & ProxyMain (0x40707000..0x40709000), Engine152c CapCalc (0x41076000..0x41078000),
    # Jump tables (0x42BB8000, 0x4441A000, 0x44423000),
    # the AF transforms and their helper (0x4124E000..0x41250000), the frame table reader
    # 0x4125AF14 (0x4125A000).
    for start, size in (
        (0x40F30000, 0x2000),
        (0x4124E000, 0x2000),
        (0x4125D000, 0x3000),
        (0x4125A000, 0x1000),
        (0x41260000, 0x1000),
        (0x412A0000, 0x2000),
        (0x41385000, 0x1000),
        (0x41488000, 0x2000),
        (0x40707000, 0x2000),
        (0x41076000, 0x2000),
        (0x42BB8000, 0x2000),
        (0x4441A000, 0x1000),
        (0x44423000, 0x2000),
    ):
        mu.mem_map(start, size)
        mu.mem_write(start, fw[start - MAIN_VA_BASE : start - MAIN_VA_BASE + size])

    # Sentinel RET instruction page for returns
    mu.mem_write(0x40F30F00, bytes.fromhex("c0035fd6"))

    # .data pages: Plan jump table + Cluster D + Cluster E (0xA02D26000..0xA02D28000),
    # Plan table 0xA029CA000, bpp factor table 0xA02C67000
    # 0xA02D23000 holds the frames of the AF transforms (0xA02D23704: 6048 x 4032).
    for dpage in (0xA02D26000, 0xA02D27000, 0xA029CA000, 0xA02C67000, 0xA02D23000, 0xA029C9000):
        mu.mem_map(dpage, 0x1000)
        off_d = data_off + (dpage - data_ram)
        mu.mem_write(dpage, fw[off_d : off_d + 0x1000])

    if patched:
        for h in bundle["hooks"]:  # type: ignore[index]
            mu.mem_write(int(h["hook_va"], 16), bytes.fromhex(h["patch_hex"]))

    mu.mem_map(0x40AA7000, 0x2000)
    mu.mem_write(CAVE_VA, bytes.fromhex(bundle["cave"]["hex"]))  # type: ignore[index]
    mu.mem_map(OG_CTRL_ADDR & ~0xFFF, 0x1000)

    stack_base = 0x80000000
    scratch_base = 0x80010000
    mu.mem_map(stack_base, 0x4000)
    mu.mem_map(scratch_base, 0x4000)
    for stop in (AF_FWD_MERGE, AF_INV_MERGE, AF_FWD_SIZED, AF_INV_SIZED, AF_FWD_SITE, AF_INV_SITE):
        mu.hook_add(unicorn.UC_HOOK_CODE, _stopper, begin=stop, end=stop)
    return mu, stack_base + 0x2000, scratch_base, scratch_base + 0x1000


def _af_emu(mu: unicorn.Uc, entry: int, stop: int) -> None:
    """Run a stock function from `entry` to the instruction at `stop` (not executed)."""
    _STOP_AT.add(stop)
    try:
        mu.emu_start(entry, 0x40F30F00)
    finally:
        _STOP_AT.discard(stop)
    assert mu.reg_read(uca.UC_ARM64_REG_PC) == stop, "the run did not stop at the stop address"


def _run_plan(mu: unicorn.Uc, sp_top: int, arg_buf: int, out_buf: int, *, f0: int, f4: int) -> bytes:
    ret_addr = 0x40F30F00
    mu.mem_write(arg_buf, struct.pack("<3I", f0, f4, 0))
    mu.mem_write(out_buf, b"\x00" * 0x28)
    mu.reg_write(uca.UC_ARM64_REG_SP, sp_top)
    mu.reg_write(uca.UC_ARM64_REG_X30, ret_addr)
    mu.reg_write(uca.UC_ARM64_REG_X0, 0)
    mu.reg_write(uca.UC_ARM64_REG_X1, arg_buf)
    mu.reg_write(uca.UC_ARM64_REG_X2, out_buf)
    mu.emu_start(0x4125D8F0, ret_addr)
    assert mu.reg_read(uca.UC_ARM64_REG_SP) == sp_top
    return bytes(mu.mem_read(out_buf, 0x20))


def _run_selector(
    mu: unicorn.Uc, sp_top: int, arg_buf: int, spec: tuple[int, int, int, int], *, keep: bool = False
) -> tuple[int, tuple[int, ...]]:
    """Run the sensor-mode record selector 0x41260060 from its entry to `ret`.

    The result is x0 (the record pointer, or 0). With `keep`, the callee-saved
    registers x19..x28 have a pattern before the call; the result also has them after it.
    """
    ret_addr = 0x40F30F00
    mu.mem_write(arg_buf, struct.pack("<4I", *spec))
    mu.reg_write(uca.UC_ARM64_REG_SP, sp_top)
    mu.reg_write(uca.UC_ARM64_REG_X30, ret_addr)
    mu.reg_write(uca.UC_ARM64_REG_X0, arg_buf)
    if keep:
        for index in range(19, 29):
            mu.reg_write(getattr(uca, f"UC_ARM64_REG_X{index}"), 0x1919191919191900 + index)
    mu.emu_start(SELECTOR, ret_addr)
    assert mu.reg_read(uca.UC_ARM64_REG_SP) == sp_top
    kept = (
        tuple(mu.reg_read(getattr(uca, f"UC_ARM64_REG_X{index}")) for index in range(19, 29))
        if keep
        else ()
    )
    return mu.reg_read(uca.UC_ARM64_REG_X0), kept


def _run_cluster_e(mu: unicorn.Uc, sp_top: int, arg_buf: int, out_buf: int, *, f0: int = 10, f4: int = 0) -> bytes:
    ret_addr = 0x40F30F00
    mu.mem_write(arg_buf, struct.pack("<4I", f0, f4, 0, 1))
    mu.mem_write(out_buf, b"\x00" * 0x80)
    mu.reg_write(uca.UC_ARM64_REG_SP, sp_top)
    mu.reg_write(uca.UC_ARM64_REG_X30, ret_addr)
    mu.reg_write(uca.UC_ARM64_REG_X0, arg_buf)
    mu.reg_write(uca.UC_ARM64_REG_X1, out_buf)
    mu.reg_write(uca.UC_ARM64_REG_X19, 0x1919191919191919)
    mu.reg_write(uca.UC_ARM64_REG_X20, 0x2020202020202020)
    mu.reg_write(uca.UC_ARM64_REG_X21, 0x2121212121212121)
    mu.reg_write(uca.UC_ARM64_REG_X22, 0x2222222222222222)
    mu.reg_write(uca.UC_ARM64_REG_X23, 0x2323232323232323)
    mu.emu_start(0x4125DE50, ret_addr)
    assert mu.reg_read(uca.UC_ARM64_REG_SP) == sp_top
    assert mu.reg_read(uca.UC_ARM64_REG_X19) == 0x1919191919191919
    assert mu.reg_read(uca.UC_ARM64_REG_X20) == 0x2020202020202020
    assert mu.reg_read(uca.UC_ARM64_REG_X21) == 0x2121212121212121
    assert mu.reg_read(uca.UC_ARM64_REG_X22) == 0x2222222222222222
    assert mu.reg_read(uca.UC_ARM64_REG_X23) == 0x2323232323232323
    return bytes(mu.mem_read(out_buf, 0x68))


def _run_cluster_d_epilogue(mu: unicorn.Uc, sp_top: int, x19_val: int) -> tuple[int, bytes]:
    ret_addr = 0x40F30F00
    mu.reg_write(uca.UC_ARM64_REG_SP, sp_top - 0x20)
    mu.mem_write(sp_top - 0x20, struct.pack("<QQQQ", 0x21212121, 0x20202020, 0x19191919, ret_addr))
    mu.reg_write(uca.UC_ARM64_REG_X19, x19_val)
    mu.emu_start(0x4125FF84, ret_addr)
    assert mu.reg_read(uca.UC_ARM64_REG_SP) == sp_top
    x0 = mu.reg_read(uca.UC_ARM64_REG_X0)
    return x0, bytes(mu.mem_read(x0, 32))


def _run_nrmt(mu: unicorn.Uc, sp_top: int, arg_buf: int, out_buf: int, *, mode_38c: int = 7) -> bytes:
    ret_addr = 0x40F30F00
    buf = bytearray(0x400)
    struct.pack_into("<I", buf, 0x38C, mode_38c)
    mu.mem_write(arg_buf, bytes(buf))
    mu.mem_write(out_buf, b"\x00" * 16)
    mu.reg_write(uca.UC_ARM64_REG_SP, sp_top)
    mu.reg_write(uca.UC_ARM64_REG_X30, ret_addr)
    mu.reg_write(uca.UC_ARM64_REG_X0, arg_buf)
    mu.reg_write(uca.UC_ARM64_REG_X1, out_buf)
    mu.emu_start(0x412A06C8, ret_addr)
    assert mu.reg_read(uca.UC_ARM64_REG_SP) == sp_top
    return bytes(mu.mem_read(out_buf, 8))


def _run_crop(mu: unicorn.Uc, sp_top: int, arg_buf: int, out_buf: int, *, mode_38c: int = 7) -> bytes:
    ret_addr = 0x40F30F00
    buf = bytearray(0x400)
    struct.pack_into("<I", buf, 0x38C, mode_38c)
    mu.mem_write(arg_buf, bytes(buf))
    mu.mem_write(out_buf, b"\x00" * 24)
    mu.reg_write(uca.UC_ARM64_REG_SP, sp_top)
    mu.reg_write(uca.UC_ARM64_REG_X30, ret_addr)
    mu.reg_write(uca.UC_ARM64_REG_X0, arg_buf)
    mu.reg_write(uca.UC_ARM64_REG_X1, out_buf)
    mu.emu_start(0x412A145C, ret_addr)
    assert mu.reg_read(uca.UC_ARM64_REG_SP) == sp_top
    return bytes(mu.mem_read(out_buf, 16))


def _run_nctg(mu: unicorn.Uc, sp_top: int, arg_buf: int, out_buf: int, *, res_c: int = 7) -> bytes:
    ret_addr = 0x40F30F00
    buf = bytearray(0x180)
    struct.pack_into("<B", buf, 0x15C, 0)
    struct.pack_into("<I", buf, 0x0C, res_c)
    mu.mem_write(arg_buf, bytes(buf))
    mu.mem_write(out_buf, b"\x00" * 0x120)
    mu.reg_write(uca.UC_ARM64_REG_SP, sp_top)
    mu.reg_write(uca.UC_ARM64_REG_X30, ret_addr)
    mu.reg_write(uca.UC_ARM64_REG_X0, arg_buf)
    mu.reg_write(uca.UC_ARM64_REG_X1, out_buf)
    mu.emu_start(0x40707DC4, ret_addr)
    assert mu.reg_read(uca.UC_ARM64_REG_SP) == sp_top
    return bytes(mu.mem_read(out_buf + 0xA6, 2))


def _run_proxy_main(mu: unicorn.Uc, sp_top: int, out_buf: int) -> bytes:
    ret_addr = 0x40F30F00
    mu.mem_write(out_buf, b"\x00" * 0x120)
    mu.reg_write(uca.UC_ARM64_REG_SP, sp_top)
    mu.reg_write(uca.UC_ARM64_REG_X30, ret_addr)
    mu.reg_write(uca.UC_ARM64_REG_X1, out_buf)
    mu.emu_start(0x4070843C, ret_addr)
    return bytes(mu.mem_read(out_buf + 0x10E, 5))


def _run_cap_clamp(
    mu: unicorn.Uc,
    sp_top: int,
    out_x19: int,
    out_x20: int,
    *,
    w8: int,
    w9: int,
    w10: int,
    w21: int,
    w22: int,
    w23: int,
    w24: int,
) -> tuple[int, int, int]:
    mu.mem_write(out_x19, b"\x00" * 0x40)
    mu.mem_write(out_x20, b"\x00" * 0xA0)
    mu.reg_write(uca.UC_ARM64_REG_SP, sp_top)
    mu.reg_write(uca.UC_ARM64_REG_X8, w8)
    mu.reg_write(uca.UC_ARM64_REG_X9, w9)
    mu.reg_write(uca.UC_ARM64_REG_X10, w10)
    mu.reg_write(uca.UC_ARM64_REG_X21, w21)
    mu.reg_write(uca.UC_ARM64_REG_X22, w22)
    mu.reg_write(uca.UC_ARM64_REG_X23, w23)
    mu.reg_write(uca.UC_ARM64_REG_X24, w24)
    mu.reg_write(uca.UC_ARM64_REG_X11, w22 * 8)
    mu.reg_write(uca.UC_ARM64_REG_X15, 0x00100E0E0C0C0A08)
    mu.reg_write(uca.UC_ARM64_REG_X19, out_x19)
    mu.reg_write(uca.UC_ARM64_REG_X20, out_x20)
    mu.emu_start(0x41077094, 0x410770E8)
    cap_19 = struct.unpack("<I", mu.mem_read(out_x19 + 0x10, 4))[0]
    cap_20 = struct.unpack("<I", mu.mem_read(out_x20 + 0x88, 4))[0]
    bpp_bits = mu.mem_read(out_x19 + 0x14, 1)[0]
    return cap_19, cap_20, bpp_bits


def _af_setup(mu: unicorn.Uc, sp_top: int, arg_buf: int, out_buf: int, spec: tuple[int, int]) -> None:
    """The stack and the arguments of one AF transform.

    x0 is the point, x1 its frame 6048 x 4032 (the static frame of the transforms, so the
    point is not scaled), x2 the output point, x3 the output size and x4 the plan (type,
    area, 3 fields of 0 and the byte 0x20 = 0). x19..x28 get a pattern before the call.
    """
    mu.mem_write(arg_buf, struct.pack("<2i2h4x", AF_POINT[0], AF_POINT[1], 6048, 4032))
    mu.mem_write(arg_buf + 0x10, struct.pack("<5I B 3x", spec[0], spec[1], 0, 0, 0, 0))
    mu.mem_write(out_buf, b"\x00" * 12)
    mu.reg_write(uca.UC_ARM64_REG_SP, sp_top)
    mu.reg_write(uca.UC_ARM64_REG_X30, 0x40F30F00)
    mu.reg_write(uca.UC_ARM64_REG_X0, arg_buf)
    mu.reg_write(uca.UC_ARM64_REG_X1, arg_buf + 8)
    mu.reg_write(uca.UC_ARM64_REG_X2, out_buf)
    mu.reg_write(uca.UC_ARM64_REG_X3, out_buf + 8)
    mu.reg_write(uca.UC_ARM64_REG_X4, arg_buf + 0x10)
    for index in range(19, 29):
        mu.reg_write(getattr(uca, f"UC_ARM64_REG_X{index}"), 0x1919191919191900 + index)


def _af_word(mu: unicorn.Uc, number: int) -> int:
    return mu.reg_read(getattr(uca, f"UC_ARM64_REG_X{number}")) & 0xFFFFFFFF


def _af_descriptor(mu: unicorn.Uc) -> dict[int, int]:
    """The descriptor of the AF plane at sp + 0x100 of a transform: the words that are not 0."""
    sp = mu.reg_read(uca.UC_ARM64_REG_SP)
    return {index: value for index, value in enumerate(struct.unpack("<54h", mu.mem_read(sp + 0x100, 0x6C))) if value}


def _run_af_crop(
    mu: unicorn.Uc,
    sp_top: int,
    arg_buf: int,
    out_buf: int,
    spec: tuple[int, int],
    *,
    inverse: bool,
    at_site: bool = False,
) -> tuple[int, ...]:
    """A transform from its entry to its 16:9 crop: the state at the site, or at the
    merge after it (the default).

    The result is (the size word of y, the size word of x, the register of y, the register
    of x, y at [sp + 0x17C], x at [sp + 0x178]). The size words are in 1/256 px.
    """
    _af_setup(mu, sp_top, arg_buf, out_buf, spec)
    if inverse:
        _af_emu(mu, AF_INV, AF_INV_SITE if at_site else AF_INV_MERGE)
    else:
        _af_emu(mu, AF_FWD, AF_FWD_SITE if at_site else AF_FWD_MERGE)
    sp = mu.reg_read(uca.UC_ARM64_REG_SP)
    x, y = struct.unpack("<2I", mu.mem_read(sp + 0x178, 8))
    if inverse:
        return (_af_word(mu, 8), _af_word(mu, 9), _af_word(mu, 10), _af_word(mu, 11), y, x)
    return (_af_word(mu, 8), _af_word(mu, 9), _af_word(mu, 25), _af_word(mu, 26), y, x)


def _run_af_planes(
    mu: unicorn.Uc, sp_top: int, arg_buf: int, out_buf: int, spec: tuple[int, int], *, inverse: bool
) -> dict[int, int]:
    """A transform from its entry to the instruction after its plane site."""
    _af_setup(mu, sp_top, arg_buf, out_buf, spec)
    _af_emu(mu, AF_INV if inverse else AF_FWD, AF_INV_SIZED if inverse else AF_FWD_SIZED)
    return _af_descriptor(mu)


def _run_af_family(mu: unicorn.Uc, spec_type: int, area: int, field: int = 0) -> int:
    """The coordinate family 0x4125DC20(type, area, field), from its entry to `ret`."""
    mu.reg_write(uca.UC_ARM64_REG_SP, 0x80008F00)
    mu.reg_write(uca.UC_ARM64_REG_X30, 0x40F30F00)
    mu.reg_write(uca.UC_ARM64_REG_X0, spec_type)
    mu.reg_write(uca.UC_ARM64_REG_X1, area)
    mu.reg_write(uca.UC_ARM64_REG_X2, field)
    mu.emu_start(AF_FAMILY, 0x40F30F00)
    return mu.reg_read(uca.UC_ARM64_REG_X0) & 0xFFFFFFFF


def _run_af_whole(
    mu: unicorn.Uc, sp_top: int, arg_buf: int, out_buf: int, spec: tuple[int, int], *, inverse: bool
) -> tuple[int, int, int, int]:
    """A transform from its entry to its `ret`: (out x, out y, out width, out height).

    The transform gives x19..x28 and sp back.
    """
    _af_setup(mu, sp_top, arg_buf, out_buf, spec)
    mu.emu_start(AF_INV if inverse else AF_FWD, 0x40F30F00)
    assert mu.reg_read(uca.UC_ARM64_REG_SP) == sp_top
    for index in range(19, 29):
        assert mu.reg_read(getattr(uca, f"UC_ARM64_REG_X{index}")) == 0x1919191919191900 + index, f"x{index}"
    return (
        *struct.unpack("<2i", mu.mem_read(out_buf, 8)),
        *struct.unpack("<2H", mu.mem_read(out_buf + 8, 4)),
    )


def test_full_b62_remaining_hooks_in_unicorn(tmp_path: pathlib.Path) -> None:
    if not EG_PATH.is_file():
        pytest.skip("local decrypted C 2.00 MAIN not present")
    fw = EG_PATH.read_bytes()
    bundle = create_patch_bundle(firmware_path=EG_PATH, out_dir=tmp_path)

    mu_s, sp_s, arg_s, out_s = _build_full_pipeline_unicorn(fw, bundle, patched=False)
    mu_h, sp_h, arg_h, out_h = _build_full_pipeline_unicorn(fw, bundle, patched=True)

    # 1. Plan (0x4125D8F0). With all 16 sites on, the 6K record has the rows AND the
    # front-end block of the photo path (design M).
    st_plan = _run_plan(mu_s, sp_s, arg_s, out_s, f0=10, f4=4)
    _write_ctrl(mu_h, enable=0, safe_mode=0)
    assert _run_plan(mu_h, sp_h, arg_h, out_h, f0=10, f4=4) == st_plan
    _write_ctrl(mu_h, enable=1, safe_mode=1)
    assert _run_plan(mu_h, sp_h, arg_h, out_h, f0=10, f4=4) == st_plan
    _write_ctrl(mu_h, enable=1, safe_mode=0)
    on_plan = _run_plan(mu_h, sp_h, arg_h, out_h, f0=10, f4=4)
    vals_plan = struct.unpack("<8HQ", on_plan[:24])
    # Offsets: +2=4040, +6=6064, +0xa=4040, +0xe=6064, +0x10=4040, +0x18=0xA029CA468
    assert (vals_plan[1], vals_plan[3], vals_plan[5], vals_plan[7]) == (4040, 6064, 4040, 6064)
    assert struct.unpack_from("<H", on_plan, 0x10)[0] == 4040
    assert struct.unpack_from("<Q", on_plan, 0x18)[0] == BLOCK_PHOTO
    # The stock record has the movie block and 3432 rows.
    assert struct.unpack_from("<Q", st_plan, 0x18)[0] == BLOCK_MOVIE
    assert struct.unpack_from("<3H", st_plan, 2) == (3432, 0, 6064)
    ctrl = _read_ctrl(mu_h)
    assert (ctrl[6], ctrl[19]) == (1, 1)  # `plan`, then `plan_block`

    # 2. Cluster E (0x4125DE50) — preview stays 1920x1080, x19+0x1c..0x22 stays 0, source -> 6064x4040, active -> 6048x4032
    st_ce = _run_cluster_e(mu_s, sp_s, arg_s, out_s, f0=10, f4=0)
    _write_ctrl(mu_h, enable=0, safe_mode=0)
    assert _run_cluster_e(mu_h, sp_h, arg_h, out_h, f0=10, f4=0) == st_ce
    _write_ctrl(mu_h, enable=1, safe_mode=1)
    assert _run_cluster_e(mu_h, sp_h, arg_h, out_h, f0=10, f4=0) == st_ce
    _write_ctrl(mu_h, enable=1, safe_mode=0)
    on_ce = _run_cluster_e(mu_h, sp_h, arg_h, out_h, f0=10, f4=0)
    assert struct.unpack_from("<2H", on_ce, 0x00) == (1920, 1080)
    assert struct.unpack_from("<2H", on_ce, 0x0C) == (6048, 4032)
    assert struct.unpack_from("<2H", on_ce, 0x14) == (8, 4)
    assert struct.unpack_from("<4H", on_ce, 0x1C) == (0, 0, 0, 0)
    assert struct.unpack_from("<4H", on_ce, 0x44) == (0, 0, 6064, 4040)
    assert struct.unpack_from("<2H", on_ce, 0x4C) == (6064, 4040)
    assert struct.unpack_from("<2H", on_ce, 0x64) == (6064, 4040)
    assert _read_ctrl(mu_h)[7] == 1

    # 3. Cluster D epilogue (0x4125FF84)
    x0_other, _ = _run_cluster_d_epilogue(mu_h, sp_h, 0xA02D26E48)
    assert x0_other == 0xA02D26E48
    _write_ctrl(mu_h, enable=0, safe_mode=0)
    assert _run_cluster_d_epilogue(mu_h, sp_h, 0xA02D26E28)[0] == 0xA02D26E28
    _write_ctrl(mu_h, enable=1, safe_mode=1)
    assert _run_cluster_d_epilogue(mu_h, sp_h, 0xA02D26E28)[0] == 0xA02D26E28
    _write_ctrl(mu_h, enable=1, safe_mode=0)
    x0_og, cd_words = _run_cluster_d_epilogue(mu_h, sp_h, 0xA02D26E28)
    assert x0_og != 0xA02D26E28
    assert struct.unpack("<16H", cd_words) == (
        6048, 4032, 544, 306, 6064, 4040, 6064, 4040,
        544, 306, 6064, 4040, 5376, 3024, 5376, 3024,
    )
    assert _read_ctrl(mu_h)[8] == 1

    # 4. NRMT (0x412A06C8) -> margins [6, 4, 6, 4] on coded 6060x4040
    st_nrmt = _run_nrmt(mu_s, sp_s, arg_s, out_s, mode_38c=7)
    _write_ctrl(mu_h, enable=0, safe_mode=0)
    assert _run_nrmt(mu_h, sp_h, arg_h, out_h, mode_38c=7) == st_nrmt
    _write_ctrl(mu_h, enable=1, safe_mode=1)
    assert _run_nrmt(mu_h, sp_h, arg_h, out_h, mode_38c=7) == st_nrmt
    _write_ctrl(mu_h, enable=1, safe_mode=0)
    on_nrmt = _run_nrmt(mu_h, sp_h, arg_h, out_h, mode_38c=7)
    assert list(on_nrmt[:5]) == [0, 6, 6, 4, 4]
    assert _read_ctrl(mu_h)[9] == 1

    # 5. Crop TIFF (0x412A145C) -> CropArea (6, 4, 6048, 4032)
    st_crop = _run_crop(mu_s, sp_s, arg_s, out_s, mode_38c=7)
    _write_ctrl(mu_h, enable=0, safe_mode=0)
    assert _run_crop(mu_h, sp_h, arg_h, out_h, mode_38c=7) == st_crop
    _write_ctrl(mu_h, enable=1, safe_mode=1)
    assert _run_crop(mu_h, sp_h, arg_h, out_h, mode_38c=7) == st_crop
    _write_ctrl(mu_h, enable=1, safe_mode=0)
    on_crop = _run_crop(mu_h, sp_h, arg_h, out_h, mode_38c=7)
    assert struct.unpack_from("<4H", on_crop, 8) == (6, 4, 6048, 4032)
    assert _read_ctrl(mu_h)[10] == 1

    # 6. NCTG height (0x40707DC4) -> 4032 ON vs 3402 OFF/SAFE; 1080 unaffected
    st_nctg = _run_nctg(mu_s, sp_s, arg_s, out_s, res_c=7)
    assert struct.unpack("<H", st_nctg)[0] == 3402
    _write_ctrl(mu_h, enable=0, safe_mode=0)
    assert _run_nctg(mu_h, sp_h, arg_h, out_h, res_c=7) == st_nctg
    _write_ctrl(mu_h, enable=1, safe_mode=1)
    assert _run_nctg(mu_h, sp_h, arg_h, out_h, res_c=7) == st_nctg
    _write_ctrl(mu_h, enable=1, safe_mode=0)
    assert struct.unpack("<H", _run_nctg(mu_h, sp_h, arg_h, out_h, res_c=7))[0] == 4032
    assert struct.unpack("<H", _run_nctg(mu_h, sp_h, arg_h, out_h, res_c=1))[0] == 1080
    assert _read_ctrl(mu_h)[11] == 1

    # 7. Proxy main (0x4070843C) -> (6048, 4032, 1) ON vs (6048, 3402, 1) OFF/SAFE
    st_pm = _run_proxy_main(mu_s, sp_s, out_s)
    assert struct.unpack("<HHB", st_pm) == (6048, 3402, 1)
    _write_ctrl(mu_h, enable=0, safe_mode=0)
    assert _run_proxy_main(mu_h, sp_h, out_h) == st_pm
    _write_ctrl(mu_h, enable=1, safe_mode=1)
    assert _run_proxy_main(mu_h, sp_h, out_h) == st_pm
    _write_ctrl(mu_h, enable=1, safe_mode=0)
    assert struct.unpack("<HHB", _run_proxy_main(mu_h, sp_h, out_h)) == (6048, 4032, 1)
    assert _read_ctrl(mu_h)[12] == 1

    # 8. Engine152c capacity clamp (0x41077094): 6060x4040 with >0x8A0000 clamps to 0x8A0000, preserves bpp mask & other sizes
    st_cap_stock = _run_cap_clamp(
        mu_s, sp_s, arg_s, out_s, w8=0, w9=7749632, w10=7749632, w21=0, w22=5, w23=6060, w24=3410
    )
    assert st_cap_stock == (7749632, 7749632, 14)
    st_cap_big = _run_cap_clamp(
        mu_s, sp_s, arg_s, out_s, w8=0xA, w9=9180672, w10=9181184, w21=0, w22=5, w23=6060, w24=4040
    )
    assert st_cap_big == (9181184, 9181184, 14)
    _write_ctrl(mu_h, enable=0, safe_mode=0)
    assert _run_cap_clamp(mu_h, sp_h, arg_h, out_h, w8=0xA, w9=9180672, w10=9181184, w21=0, w22=5, w23=6060, w24=4040) == st_cap_big
    _write_ctrl(mu_h, enable=1, safe_mode=1)
    assert _run_cap_clamp(mu_h, sp_h, arg_h, out_h, w8=0xA, w9=9180672, w10=9181184, w21=0, w22=5, w23=6060, w24=4040) == st_cap_big
    _write_ctrl(mu_h, enable=1, safe_mode=0)
    on_cap = _run_cap_clamp(mu_h, sp_h, arg_h, out_h, w8=0xA, w9=9180672, w10=9181184, w21=0, w22=5, w23=6060, w24=4040)
    assert on_cap == (0x8A0000, 0x8A0000, 14)
    # w22=7 checks alternate bpp csel (wzr) still preserved after hook
    assert _run_cap_clamp(mu_h, sp_h, arg_h, out_h, w8=0xA, w9=9180672, w10=9181184, w21=0, w22=7, w23=6060, w24=4040) == (0x8A0000, 0x8A0000, 0)
    # 6060x3410 stock never touched even when OG is active
    assert _run_cap_clamp(mu_h, sp_h, arg_h, out_h, w8=0, w9=7749632, w10=7749632, w21=0, w22=5, w23=6060, w24=3410) == st_cap_stock
    assert _read_ctrl(mu_h)[13] == 2


def test_random_and_adversarial_control_page_gives_stock(tmp_path: pathlib.Path) -> None:
    if not EG_PATH.is_file():
        pytest.skip("local decrypted C 2.00 MAIN not present")
    fw = EG_PATH.read_bytes()
    bundle = create_patch_bundle(firmware_path=EG_PATH, out_dir=tmp_path)

    mu_stock, sp_s, arg_s, out_s = _build_full_pipeline_unicorn(fw, bundle, patched=False)
    mu_hook, sp_h, arg_h, out_h = _build_full_pipeline_unicorn(fw, bundle, patched=True)

    # Stock baselines across ALL hooked functions
    stock_t5 = _run_full_table5(mu_stock, sp_top=sp_s, arg_buf=arg_s, out_buf=out_s, mode_hi=0, res_idx=0, rate_idx=4)
    assert struct.unpack("<HH", stock_t5[:4]) == (6060, 3410)
    stock_cc1 = _run_full_cluster_c(mu_stock, entry_va=0x4125F330, sp_top=sp_s, arg_buf=arg_s, out_buf=out_s, w4=14, w8=0)
    stock_cc2 = _run_full_cluster_c(mu_stock, entry_va=0x4125F3A0, sp_top=sp_s, arg_buf=arg_s, out_buf=out_s, w4=14, w8=0, special_tuple=(0, 0, 0, 0))
    stock_inner = _run_full_cluster_c(mu_stock, entry_va=0x4125F420, sp_top=sp_s, arg_buf=arg_s, out_buf=out_s, w4=3, w8=0, special_tuple=(0, 1, 0, 3))
    stock_plan = _run_plan(mu_stock, sp_s, arg_s, out_s, f0=10, f4=4)
    stock_ce = _run_cluster_e(mu_stock, sp_s, arg_s, out_s, f0=10, f4=0)
    stock_cd_ptr, stock_cd_words = _run_cluster_d_epilogue(mu_stock, sp_s, 0xA02D26E28)
    stock_nrmt = _run_nrmt(mu_stock, sp_s, arg_s, out_s, mode_38c=7)
    stock_crop = _run_crop(mu_stock, sp_s, arg_s, out_s, mode_38c=7)
    stock_nctg = _run_nctg(mu_stock, sp_s, arg_s, out_s, res_c=7)
    stock_pm = _run_proxy_main(mu_stock, sp_s, out_s)
    stock_cap = _run_cap_clamp(mu_stock, sp_s, arg_s, out_s, w8=0xA, w9=9180672, w10=9181184, w21=0, w22=7, w23=6060, w24=4040)
    stock_af = (
        [_run_af_crop(mu_stock, sp_s, arg_s, out_s, (10, 4), inverse=inverse) for inverse in (False, True)]
        + [_run_af_planes(mu_stock, sp_s, arg_s, out_s, (10, 4), inverse=inverse) for inverse in (False, True)]
        + [_run_af_whole(mu_stock, sp_s, arg_s, out_s, (10, 4), inverse=inverse) for inverse in (False, True)]
        + [_run_af_family(mu_stock, 10, 4)]
    )

    # Sanity check: valid magic + ~magic + safe_mode=0 DOES rewrite
    _write_ctrl(mu_hook, enable=1, safe_mode=0)
    assert struct.unpack("<HH", _run_full_table5(mu_hook, sp_top=sp_h, arg_buf=arg_h, out_buf=out_h, mode_hi=0, res_idx=0, rate_idx=4)[:4]) == (6060, 4040)

    def pad_page(prefix: bytes) -> bytes:
        return prefix + (b"\x00" * (4096 - len(prefix)))

    adversarial_pages: list[bytes] = [
        b"\x00" * 4096,
        b"\xff" * 4096,
        pad_page(struct.pack("<5I", 1, 0, 0, 0, 0)),  # legacy enable=1 without magic
        pad_page(struct.pack("<5I", OG_CTRL_MAGIC, 0, 0, 0, 0)),  # magic with zero inv
        pad_page(struct.pack("<5I", OG_CTRL_MAGIC, OG_CTRL_MAGIC, 0, 0, 0)),  # magic repeated
        pad_page(struct.pack("<5I", OG_CTRL_MAGIC, OG_CTRL_MAGIC_INV ^ 1, 0, 0, 0)),  # 1-bit flip in inv
        pad_page(struct.pack("<5I", 0x12345678, (~0x12345678) & 0xFFFFFFFF, 0, 0, 0)),  # non-magic complement pair
        pad_page(struct.pack("<5I", 1, 0xFFFFFFFE, 0, 0, 0)),  # 1 / ~1
        pad_page(struct.pack("<Q", 0x60000A065CF74F)),  # sample L3 page-table entry
    ]
    rng = random.Random(20261129)
    for _ in range(64):
        adversarial_pages.append(rng.randbytes(4096))

    for idx, page_bytes in enumerate(adversarial_pages):
        mu_hook.mem_write(OG_CTRL_ADDR, page_bytes)
        assert _run_full_table5(mu_hook, sp_top=sp_h, arg_buf=arg_h, out_buf=out_h, mode_hi=0, res_idx=0, rate_idx=4) == stock_t5, f"page {idx} t5"
        assert _run_full_cluster_c(mu_hook, entry_va=0x4125F330, sp_top=sp_h, arg_buf=arg_h, out_buf=out_h, w4=14, w8=0) == stock_cc1, f"page {idx} cc1"
        assert _run_full_cluster_c(mu_hook, entry_va=0x4125F3A0, sp_top=sp_h, arg_buf=arg_h, out_buf=out_h, w4=14, w8=0, special_tuple=(0, 0, 0, 0)) == stock_cc2, f"page {idx} cc2"
        assert _run_full_cluster_c(mu_hook, entry_va=0x4125F420, sp_top=sp_h, arg_buf=arg_h, out_buf=out_h, w4=3, w8=0, special_tuple=(0, 1, 0, 3)) == stock_inner, f"page {idx} inner"
        assert _run_plan(mu_hook, sp_h, arg_h, out_h, f0=10, f4=4) == stock_plan, f"page {idx} plan"
        # The two exits of the selector and the photo block give the stock result.
        for spec, name in (((6, 4, 0, 0), "common"), ((10, 4, 0, 6), "table")):
            got, _kept = _run_selector(mu_hook, sp_h, arg_h, spec)
            assert got == REC_6K, f"page {idx} mode_{name}"
        assert struct.unpack_from("<Q", stock_plan, 0x18)[0] == BLOCK_MOVIE
        assert _run_cluster_e(mu_hook, sp_h, arg_h, out_h, f0=10, f4=0) == stock_ce, f"page {idx} ce"
        cd_ptr, cd_words = _run_cluster_d_epilogue(mu_hook, sp_h, 0xA02D26E28)
        assert (cd_ptr, cd_words) == (stock_cd_ptr, stock_cd_words), f"page {idx} cd"
        assert _run_nrmt(mu_hook, sp_h, arg_h, out_h, mode_38c=7) == stock_nrmt, f"page {idx} nrmt"
        assert _run_crop(mu_hook, sp_h, arg_h, out_h, mode_38c=7) == stock_crop, f"page {idx} crop"
        assert _run_nctg(mu_hook, sp_h, arg_h, out_h, res_c=7) == stock_nctg, f"page {idx} nctg"
        assert _run_proxy_main(mu_hook, sp_h, out_h) == stock_pm, f"page {idx} pm"
        assert _run_cap_clamp(mu_hook, sp_h, arg_h, out_h, w8=0xA, w9=9180672, w10=9181184, w21=0, w22=7, w23=6060, w24=4040) == stock_cap, f"page {idx} cap"
        got_af = (
            [_run_af_crop(mu_hook, sp_h, arg_h, out_h, (10, 4), inverse=inverse) for inverse in (False, True)]
            + [_run_af_planes(mu_hook, sp_h, arg_h, out_h, (10, 4), inverse=inverse) for inverse in (False, True)]
            + [_run_af_whole(mu_hook, sp_h, arg_h, out_h, (10, 4), inverse=inverse) for inverse in (False, True)]
            + [_run_af_family(mu_hook, 10, 4)]
        )
        assert got_af == stock_af, f"page {idx} af"
        assert bytes(mu_hook.mem_read(OG_CTRL_ADDR, 4096)) == page_bytes, f"Control page #{idx} mutated by inactive hook"


def test_hook_mask_text():
    """The mask text names groups (one hit counter) or single sites, and comes back."""
    assert ALL_HOOK_MASK == 0x1FFFFF
    assert HOOK_SITE_BITS == {spec.name: index for index, spec in enumerate(HOOK_SPECS)}
    # The order of the groups is the order of the hit counters.
    assert tuple(HOOK_GROUPS) == tuple(
        name.removeprefix("hit_counter_") for name in CTRL_COUNTER_NAMES
    )
    assert sorted(name for sites in HOOK_GROUPS.values() for name in sites) == sorted(HOOK_SITE_BITS)
    # Each counter is one word of the control block; the 14 counters are 14 different words.
    assert sorted(CTRL_COUNTER_OFFS.values()) == [
        0x0C, 0x10, 0x14, 0x18, 0x1C, 0x20, 0x24, 0x28, 0x2C, 0x30, 0x34, 0x48, 0x4C, 0x50,
    ]

    assert parse_hook_mask("all") == ALL_HOOK_MASK
    assert parse_hook_mask("none") == 0
    assert parse_hook_mask("0x38") == 0x38
    # Cluster C is bits 1, 2 and 3; `plan` is bit 5 and `ce` is bit 6.
    assert parse_hook_mask("cc,plan,ce") == 0x6E
    assert parse_hook_mask("all,!t5") == ALL_HOOK_MASK ^ 1
    assert parse_hook_mask("cc,!cluster_c_374") == (1 << 1) | (1 << 3)
    assert parse_hook_mask("cluster_c_374") == 1 << 2
    assert parse_hook_mask(" CC , Plan ") == (1 << 1) | (1 << 2) | (1 << 3) | (1 << 5)
    # Design M: `mode` is bits 13 and 14; `plan_block` is bit 15.
    assert parse_hook_mask("mode") == (1 << 13) | (1 << 14)
    assert parse_hook_mask("plan_block,mode,!mode_exit_common") == (1 << 15) | (1 << 13)
    assert parse_hook_mask("all,!mode,!plan_block") == 0x1FFF | AF_BITS
    # Design P: `af` is bits 16..20.
    assert parse_hook_mask("af") == AF_BITS
    assert parse_hook_mask("af,!af_crop_fwd") == AF_BITS ^ (1 << 16)
    assert parse_hook_mask("af_crop_inv,plan") == (1 << 17) | (1 << 5)
    assert parse_hook_mask("all,!af") == 0xFFFF

    # Every mask of the 13 sites of the camera bisect, and the 16 values of the bits 13..16.
    masks = list(range(0x2000)) + [high << 13 for high in range(16)]
    rng = random.Random(20261206)
    masks += [rng.randrange(ALL_HOOK_MASK + 1) for _ in range(2000)]
    for mask in masks:
        assert parse_hook_mask(format_hook_mask(mask)) == mask
    assert format_hook_mask(ALL_HOOK_MASK) == (
        "t5,cc,inner,plan,ce,cd,nrmt,crop,nctg,proxy_main,cap,mode,plan_block,af"
    )
    # All sites without `mode`, `plan_block` and `af` is the set of the 13 sites of 2026-12-05.
    assert format_hook_mask(ALL_HOOK_MASK ^ 0xE000 ^ AF_BITS) == (
        "t5,cc,inner,plan,ce,cd,nrmt,crop,nctg,proxy_main,cap"
    )
    assert format_hook_mask(ALL_HOOK_MASK ^ 0xE000) == (
        "t5,cc,inner,plan,ce,cd,nrmt,crop,nctg,proxy_main,cap,af"
    )
    assert format_hook_mask(AF_BITS) == "af"
    assert format_hook_mask(AF_BITS ^ (1 << 18)) == "af_crop_fwd,af_crop_inv,af_plane_fwd,af_plane_inv"
    assert hook_mask_sites(AF_BITS ^ (1 << 18)) == ("af_crop_fwd", "af_crop_inv", "af_plane_fwd", "af_plane_inv")
    assert format_hook_mask(0xE000) == "mode,plan_block"
    assert format_hook_mask(0x6) == "cluster_c_select,cluster_c_374"  # 2 of the 3 Cluster C sites
    assert format_hook_mask((1 << 13) | (1 << 15)) == "mode_exit_table,plan_block"
    assert format_hook_mask(0) == "none"
    assert hook_mask_sites(0x6) == ("cluster_c_select", "cluster_c_374")
    assert hook_mask_sites(ALL_HOOK_MASK) == tuple(spec.name for spec in HOOK_SPECS)
    assert hook_mask_sites(1 << 14) == ("mode_exit_common",)

    with pytest.raises(ValueError, match="unknown hook or group 't6'"):
        parse_hook_mask("t6")
    with pytest.raises(ValueError, match="0\\.\\.0x1fffff"):
        parse_hook_mask("0x200000")
    with pytest.raises(ValueError, match="empty"):
        parse_hook_mask(" , ")
    with pytest.raises(ValueError, match="'!'"):
        parse_hook_mask("!all")
    for bad in (-1, 1 << 21, None):
        with pytest.raises(ValueError):
            format_hook_mask(bad)  # type: ignore[arg-type]


def test_hook_mask_selects_each_site_in_unicorn(tmp_path: pathlib.Path) -> None:
    """`hook_enable` bit n is the gate of site n, and of no other site.

    For each of the 21 sites the test runs the hooked functions with only that
    site on, and then with only that site off. A hit of the run with all sites on
    comes from one site. It is counted in exactly one of the two runs of its
    site. A run without a hit gives the stock result. A run with all the hits of
    a call gives the result with all sites on.
    """
    if not EG_PATH.is_file():
        pytest.skip("local decrypted C 2.00 MAIN not present")
    fw = EG_PATH.read_bytes()
    bundle = create_patch_bundle(firmware_path=EG_PATH, out_dir=tmp_path)
    mu_s, sp_s, arg_s, out_s = _build_full_pipeline_unicorn(fw, bundle, patched=False)
    mu_h, sp_h, arg_h, out_h = _build_full_pipeline_unicorn(fw, bundle, patched=True)

    def cluster_c(entry: int, idx: int, sel: int, spec: tuple[int, int, int, int]):
        def call(mu: unicorn.Uc, sp: int, arg: int, out: int) -> bytes:
            return _run_full_cluster_c(
                mu, entry_va=entry, sp_top=sp, arg_buf=arg, out_buf=out, w4=idx, w8=sel,
                special_tuple=spec,
            )

        return call

    def table5(mu: unicorn.Uc, sp: int, arg: int, out: int) -> bytes:
        return _run_full_table5(mu, sp_top=sp, arg_buf=arg, out_buf=out, mode_hi=0, res_idx=0, rate_idx=4)

    def inner(mu: unicorn.Uc, sp: int, arg: int, out: int) -> bytes:
        return _run_full_cluster_c(
            mu, entry_va=0x4125F420, sp_top=sp, arg_buf=arg, out_buf=out, w4=3, w8=0,
            special_tuple=(0, 1, 0, 3),
        )

    def plan(mu: unicorn.Uc, sp: int, arg: int, out: int) -> bytes:
        return _run_plan(mu, sp, arg, out, f0=10, f4=4)

    def mode_table(mu: unicorn.Uc, sp: int, arg: int, out: int) -> int:
        return _run_selector(mu, sp, arg, (10, 4, 0, 6))[0]

    def mode_common(mu: unicorn.Uc, sp: int, arg: int, out: int) -> int:
        return _run_selector(mu, sp, arg, (6, 4, 0, 0))[0]

    def cluster_e(mu: unicorn.Uc, sp: int, arg: int, out: int) -> bytes:
        return _run_cluster_e(mu, sp, arg, out, f0=10, f4=0)

    def cluster_d(mu: unicorn.Uc, sp: int, arg: int, out: int):
        return _run_cluster_d_epilogue(mu, sp, 0xA02D26E28)

    def nrmt(mu: unicorn.Uc, sp: int, arg: int, out: int) -> bytes:
        return _run_nrmt(mu, sp, arg, out, mode_38c=7)

    def crop(mu: unicorn.Uc, sp: int, arg: int, out: int) -> bytes:
        return _run_crop(mu, sp, arg, out, mode_38c=7)

    def nctg(mu: unicorn.Uc, sp: int, arg: int, out: int) -> bytes:
        return _run_nctg(mu, sp, arg, out, res_c=7)

    def proxy_main(mu: unicorn.Uc, sp: int, arg: int, out: int):
        return _run_proxy_main(mu, sp, out)

    def cap(mu: unicorn.Uc, sp: int, arg: int, out: int):
        return _run_cap_clamp(
            mu, sp, out, out + 0x800, w8=0xA, w9=9180672, w10=9181184, w21=0, w22=5, w23=6060,
            w24=4040,
        )

    def af_crop(inverse: bool):
        def call(mu: unicorn.Uc, sp: int, arg: int, out: int) -> tuple[int, ...]:
            return _run_af_crop(mu, sp, arg, out, (10, 4), inverse=inverse)

        return call

    def af_planes(inverse: bool):
        def call(mu: unicorn.Uc, sp: int, arg: int, out: int) -> dict[int, int]:
            return _run_af_planes(mu, sp, arg, out, (10, 4), inverse=inverse)

        return call

    def af_family(mu: unicorn.Uc, sp: int, arg: int, out: int) -> int:
        return _run_af_family(mu, 10, 4)

    # (name, one call, the sites that the call can reach). The three Cluster C sites
    # are in three functions, so one call reaches at most one of them.
    calls: list = [
        ("t5", table5, (0,)),
        ("inner", inner, (4,)),
        ("plan", plan, (5, 6, 15)),  # the rows, then the block, in one call
        ("ce", cluster_e, (6,)),
        ("cd", cluster_d, (7,)),
        ("nrmt", nrmt, (8,)),
        ("crop", crop, (9,)),
        ("nctg", nctg, (10,)),
        ("proxy_main", proxy_main, (11,)),
        ("cap", cap, (12,)),
        ("mode_table", mode_table, (13,)),
        ("mode_common", mode_common, (14,)),
        # The AF transforms (design P) call the size function, so they pass the site `ce`.
        ("af_crop_fwd", af_crop(False), (6, 16, 19)),
        ("af_crop_inv", af_crop(True), (6, 17, 18, 20)),
        ("af_plane_fwd", af_planes(False), (6, 19)),
        ("af_plane_inv", af_planes(True), (6, 20)),
        ("af_family", af_family, (18,)),
    ]
    for sel in (0, 1):
        for idx in range(22):
            calls.append((f"cc_select_{sel}_{idx}", cluster_c(0x4125F330, idx, sel, (0, 0, 0, 0)), (1, 2, 3)))
    for idx in range(11):
        calls.append((f"cc_374_{idx}", cluster_c(0x4125F374, idx, 0, (0, 0, 0, 0)), (1, 2, 3)))
    for idx in range(22):
        calls.append((f"cc_fallback_{idx}", cluster_c(0x4125F3A0, idx, 0, (0, 0, 0, 0)), (1, 2, 3)))
    calls.append(("cc_fallback_special", cluster_c(0x4125F3A0, 3, 0, (0, 1, 5, 3)), (1, 2, 3)))

    # The index of the hit counter of each site, in the 14 counters of the control block.
    group_of_site = {
        HOOK_SITE_BITS[name]: group for group, sites in HOOK_GROUPS.items() for name in sites
    }
    counter_index = {
        bit: CTRL_COUNTER_NAMES.index(f"hit_counter_{group}") for bit, group in group_of_site.items()
    }
    assert counter_index[0] == 0 and counter_index[4] == 2 and counter_index[12] == 10
    assert counter_index[13] == counter_index[14] == 11 and counter_index[15] == 12
    assert all(counter_index[bit] == 13 for bit in range(16, 21))
    zero = (0,) * len(CTRL_COUNTER_NAMES)

    def run_all(mu: unicorn.Uc, sp: int, arg: int, out: int, *, mask: int):
        """One pass of all calls with one mask: the results and the hits that each call adds."""
        _write_ctrl(mu, enable=True, safe_mode=0, mask=mask)
        results: list = []
        hits: list = []
        for _name, call, _sites in calls:
            before = _read_ctrl(mu)
            results.append(call(mu, sp, arg, out))
            after = _read_ctrl(mu)
            deltas = [b - a for a, b in zip(before, after)]
            # Only hit counters move. The mask, the magic, safe_mode and the words of
            # the remap stub do not.
            assert {i for i, delta in enumerate(deltas) if delta} <= set(COUNTER_WORDS), deltas
            hits.append(tuple(deltas[word] for word in COUNTER_WORDS))
        return results, hits

    stock, _ = run_all(mu_s, sp_s, arg_s, out_s, mask=0)
    on, on_hits = run_all(mu_h, sp_h, arg_h, out_h, mask=ALL_HOOK_MASK)
    # Bits above the 21 sites have no meaning.
    wide, wide_hits = run_all(mu_h, sp_h, arg_h, out_h, mask=0xFFFFFFFF)
    assert (wide, wide_hits) == (on, on_hits)

    none, none_hits = run_all(mu_h, sp_h, arg_h, out_h, mask=0)
    assert none == stock, "no site on must give the stock result of every call"
    assert none_hits == [zero] * len(calls)

    # Every site acts in at least one call when all sites are on.
    on_total = [sum(hit[word] for hit in on_hits) for word in range(len(zero))]
    assert all(count > 0 for count in on_total), on_total

    # The design N result is there with all sites on: the RAM record comes out of both
    # exits of the selector.
    by_name = {name: index for index, (name, _call, _sites) in enumerate(calls)}
    assert stock[by_name["mode_table"]] == stock[by_name["mode_common"]] == REC_6K
    assert on[by_name["mode_table"]] == on[by_name["mode_common"]] == RAM_RECORD

    sites_of_group = {
        group: tuple(HOOK_SITE_BITS[name] for name in sites) for group, sites in HOOK_GROUPS.items()
    }
    solo_totals: dict[int, int] = {}

    for bit in range(21):
        index = counter_index[bit]
        only, only_hits = run_all(mu_h, sp_h, arg_h, out_h, mask=1 << bit)
        without, without_hits = run_all(mu_h, sp_h, arg_h, out_h, mask=ALL_HOOK_MASK ^ (1 << bit))
        for index_, (name, _call, sites) in enumerate(calls):
            all_hit, solo, rest = on_hits[index_], only_hits[index_], without_hits[index_]
            where = f"site {bit}, call {name}"
            # The site on alone counts hits in the counter of its group only.
            assert all(count == 0 for i, count in enumerate(solo) if i != index), where
            # The site off: the hits of the other counters are all there.
            assert all(rest[i] == all_hit[i] for i in range(len(zero)) if i != index), where
            # Each hit of the call comes from one site: exactly one of the two runs has it.
            assert tuple(a + b for a, b in zip(solo, rest)) == all_hit, where
            if solo == zero:
                assert only[index_] == stock[index_], f"{where}: no hit, but not the stock result"
            if rest == zero:
                assert without[index_] == stock[index_], f"{where}: no hit, but not the stock result"
            if solo == all_hit:
                assert only[index_] == on[index_], f"{where}: all hits, but not the all-on result"
            if rest == all_hit:
                assert without[index_] == on[index_], f"{where}: all hits, but not the all-on result"
            if bit not in sites:
                assert solo == zero and rest == all_hit, where
            elif sites == (bit,):
                assert rest == zero, where
        # The site is reached: it has hits of its own.
        solo_totals[bit] = sum(hit[index] for hit in only_hits)
        assert solo_totals[bit] > 0, f"site {bit} has no hit when it is the only site on"
        if len(sites_of_group[group_of_site[bit]]) == 1:
            assert solo_totals[bit] == on_total[index]
    # The three Cluster C sites share one counter. The two selector sites share one
    # counter. The hits of the counter are the hits of its sites.
    assert sum(solo_totals[bit] for bit in (1, 2, 3)) == on_total[counter_index[1]]
    assert solo_totals[13] + solo_totals[14] == on_total[11]


def test_design_n_selector_and_plan_block_in_unicorn(tmp_path: pathlib.Path) -> None:
    """Design N: the 6K movie spec gets the sensor-mode record of design N from RAM, and
    the plan record of the 6K path gets the front-end block of the photo path.

    The records that the selector hands out: `0xA029CC448` is the 6K movie record
    (6048 x 3402 from row 14); `0xA029CBE68` is the record of the photo live view
    (6048 x 4032 from row 4). The decoder of the records is local (`recdump.py`), so
    the sizes are in the docstring only. Design N is the 6K movie record with the 25
    words of the full-height window. The plan writes it on the page of the control
    block, so the page is mapped for every context that reads the control block.
    """
    if not EG_PATH.is_file():
        pytest.skip("local decrypted C 2.00 MAIN not present")
    fw = EG_PATH.read_bytes()
    bundle = create_patch_bundle(firmware_path=EG_PATH, out_dir=tmp_path)
    mu_s, sp_s, arg_s, out_s = _build_full_pipeline_unicorn(fw, bundle, patched=False)
    mu_h, sp_h, arg_h, out_h = _build_full_pipeline_unicorn(fw, bundle, patched=True)
    # The plan writes the record after the control block. The area after the block is
    # zero until then, so a wrong pointer gives zeros and not an old record.
    assert bytes(mu_h.mem_read(RAM_RECORD, MODE_RECORD_WORDS * 2)) == bytes(MODE_RECORD_WORDS * 2)
    mu_h.mem_write(RAM_RECORD, build_ram_mode_record(fw))

    # A spec is (type, image area, field +8, field +0xC).
    six_k = [  # the specs that give the 6K movie record in stock, and the exit that each one takes
        ((5, 4, 0, 0), "common"), ((6, 4, 0, 0), "common"), ((9, 4, 0, 0), "common"),
        ((10, 4, 0, 6), "table"), ((10, 4, 0, 7), "table"), ((11, 4, 0, 7), "table"),
        ((12, 4, 0, 6), "table"), ((13, 4, 0, 7), "table"),
    ]
    others = [  # the specs that give another record: design M does not change them
        ((10, 4, 0, 5), 0xA029CC738), ((13, 4, 0, 5), 0xA029CC738),
        ((6, 5, 0, 0), 0xA029CC5C0), ((13, 5, 0, 6), 0xA029CC5C0), ((11, 5, 0, 5), 0xA029CC8B0),
        ((19, 4, 0, 0), REC_FULL), ((16, 0, 0, 0), 0xA029CCBA0), ((17, 1, 0, 0), 0xA029CCA28),
        ((4, 4, 1, 0), 0xA029CC2D0), ((4, 4, 2, 0), 0xA029CBFE0), ((3, 5, 0, 0), 0xA029CC158),
        ((3, 4, 0, 0), 0xA029CBFE0), ((5, 5, 0, 0), 0), ((24, 4, 0, 0), 0), ((7, 4, 0, 0), 0),
    ]
    for spec, _exit in six_k:
        assert _run_selector(mu_s, sp_s, arg_s, spec)[0] == REC_6K, spec
    for spec, record in others:
        assert _run_selector(mu_s, sp_s, arg_s, spec)[0] == record, spec

    bit_table, bit_common, bit_rows, bit_block = 1 << 13, 1 << 14, 1 << 5, 1 << 15
    pattern = tuple(0x1919191919191900 + index for index in range(19, 29))

    # 1. The selector: each spec of the 6K movie record gets the RAM record from the
    # exit that it takes, and from that exit only. The record has the full-height window
    # (4032 rows from row 4) and the stock movie timing (period 144, 4126 lines).
    for spec, exit_ in six_k:
        _write_ctrl(mu_h, enable=1, safe_mode=0, mask=ALL_HOOK_MASK)
        got, kept = _run_selector(mu_h, sp_h, arg_h, spec, keep=True)
        assert got == RAM_RECORD and kept == pattern, (spec, exit_)
        words = struct.unpack("<188H", mu_h.mem_read(got, MODE_RECORD_WORDS * 2))
        assert (words[0], words[2], words[4], words[6], words[7]) == (242, 3, 6048, 4032, 4)
        assert (words[16], words[18], words[19]) == (144, 144, 4126)
        assert _read_ctrl(mu_h)[18] == 1
        own, other = (bit_table, bit_common) if exit_ == "table" else (bit_common, bit_table)
        _write_ctrl(mu_h, enable=1, safe_mode=0, mask=own)
        assert _run_selector(mu_h, sp_h, arg_h, spec)[0] == RAM_RECORD, (spec, exit_)
        assert _read_ctrl(mu_h)[18] == 1
        _write_ctrl(mu_h, enable=1, safe_mode=0, mask=other)
        assert _run_selector(mu_h, sp_h, arg_h, spec)[0] == REC_6K, (spec, exit_)
        assert _read_ctrl(mu_h)[18] == 0
        _write_ctrl(mu_h, enable=1, safe_mode=1, mask=ALL_HOOK_MASK)
        assert _run_selector(mu_h, sp_h, arg_h, spec)[0] == REC_6K, (spec, exit_)
        assert _read_ctrl(mu_h)[18] == 0
        _write_ctrl(mu_h, enable=0, safe_mode=0, mask=ALL_HOOK_MASK)
        assert _run_selector(mu_h, sp_h, arg_h, spec)[0] == REC_6K, (spec, exit_)
        assert _read_ctrl(mu_h)[18] == 0

    # 2. The selector: every other spec gives its stock record, and no hit is counted.
    for spec, record in others:
        _write_ctrl(mu_h, enable=1, safe_mode=0, mask=bit_table | bit_common)
        got, kept = _run_selector(mu_h, sp_h, arg_h, spec, keep=True)
        assert got == record and kept == pattern, spec
        assert _read_ctrl(mu_h)[18] == 0, spec

    def plan_fields(blob: bytes) -> tuple[int, int, int]:
        """(rows, width, front-end block) of one output of the plan function."""
        return (
            struct.unpack_from("<H", blob, 2)[0],
            struct.unpack_from("<H", blob, 6)[0],
            struct.unpack_from("<Q", blob, 0x18)[0],
        )

    # 3. The plan function: the rows and the block of the 6K path are 2 sites.
    stock_plan = _run_plan(mu_s, sp_s, arg_s, out_s, f0=10, f4=4)
    assert plan_fields(stock_plan) == (3432, 6064, BLOCK_MOVIE)
    for mask, expected in {
        0: (3432, 6064, BLOCK_MOVIE),
        bit_rows: (4040, 6064, BLOCK_MOVIE),
        bit_block: (3432, 6064, BLOCK_PHOTO),
        bit_rows | bit_block: (4040, 6064, BLOCK_PHOTO),
    }.items():
        _write_ctrl(mu_h, enable=1, safe_mode=0, mask=mask)
        assert plan_fields(_run_plan(mu_h, sp_h, arg_h, out_h, f0=10, f4=4)) == expected, mask
        hits = _read_ctrl(mu_h)
        assert (hits[6], hits[19]) == (1 if mask & bit_rows else 0, 1 if mask & bit_block else 0), mask
    for spec_type in (5, 6, 9, 12):
        _write_ctrl(mu_h, enable=1, safe_mode=0, mask=ALL_HOOK_MASK)
        assert plan_fields(_run_plan(mu_h, sp_h, arg_h, out_h, f0=spec_type, f4=4)) == (
            4040, 6064, BLOCK_PHOTO,
        ), spec_type

    # 4. The plan function: the other paths are the stock paths. The 4K record of the
    # types 11 and 13 keeps the movie block (it has its own instruction for it).
    for spec_type, area in ((11, 4), (13, 4), (6, 5), (9, 5), (2, 4), (4, 4)):
        _write_ctrl(mu_h, enable=1, safe_mode=0, mask=ALL_HOOK_MASK)
        assert _run_plan(mu_h, sp_h, arg_h, out_h, f0=spec_type, f4=area) == _run_plan(
            mu_s, sp_s, arg_s, out_s, f0=spec_type, f4=area
        ), (spec_type, area)
    _write_ctrl(mu_h, enable=1, safe_mode=0, mask=0)
    before = _read_ctrl(mu_h)
    for spec_type, area in ((11, 4), (13, 4), (6, 5), (9, 5)):
        _run_plan(mu_h, sp_h, arg_h, out_h, f0=spec_type, f4=area)
    assert _read_ctrl(mu_h) == before


def test_design_p_af_geometry_in_unicorn(tmp_path: pathlib.Path) -> None:
    """Design P: the AF geometry of the 6K N-RAW movie follows the 3:2 image.

    The AF module has 2 transforms: forward 0x4124EB58 and inverse 0x4124F8B0. Each one
    reads its sizes from the size function 0x4125DE50 (the site `ce` is in it). For a plan
    of type 10 or 12 (6K N-RAW) the stock descriptor has 4 planes 1920 x 1080. Then the
    forward transform cuts a 16:9 window from the full frame 6048 x 4032 (315 rows at the
    top and 315 rows at the bottom). The inverse transform puts the 1080 rows into the
    middle of a 1280-row frame. With an image of 6048 x 4032 that is the geometry of a
    16:9 image.

    The 5 sites of the group `af` give the 3:2 geometry when the plan has type 10 or 12
    and area 4. z63patch reports the same instruction sequence and the same changes for
    the Z6III:
      - `af_plane_fwd` and `af_plane_inv` come after the call of the size function. The 4
        planes 1920 x 1080 become 1920 x 1280.
      - `af_crop_fwd` and `af_crop_inv` replace the `b.hs` of the 16:9 crop. The transform
        goes to the merge with no crop.
      - `af_family` replaces the first instruction of the family function. The family is 0
        in place of 2.

    The point of the forward transform is known (it is the input). The inverse transform
    makes its point from the descriptor with the float lens mapping 0x4124EE88. The test
    does not model that mapping: for the inverse transform the test compares the state at
    the crop site with the state at the merge. The emulator has no lens data for the AF.
    So these tests show the geometry in the firmware code only. The camera must show the
    rest.
    """
    if not EG_PATH.is_file():
        pytest.skip("local decrypted C 2.00 MAIN not present")
    fw = EG_PATH.read_bytes()
    bundle = create_patch_bundle(firmware_path=EG_PATH, out_dir=tmp_path)
    mu_s, sp_s, arg_s, out_s = _build_full_pipeline_unicorn(fw, bundle, patched=False)
    mu_h, sp_h, arg_h, out_h = _build_full_pipeline_unicorn(fw, bundle, patched=True)

    six_k = ((10, 4), (12, 4))
    others = (  # the 4K movie, the other areas and the other types: design P does not change them
        (11, 4), (13, 4), (10, 5), (12, 5), (12, 8), (10, 1), (10, 0),
        (5, 4), (6, 4), (9, 4), (2, 4), (8, 4), (0, 0), (1, 1), (24, 4), (0x7FFFFFFF, 4),
    )
    bit_crop_fwd, bit_crop_inv, bit_family, bit_plane_fwd, bit_plane_inv = (1 << bit for bit in range(16, 21))
    bit_ce = 1 << 6
    planes_3_2 = {**AF_STOCK_6K, **{index: 1280 for index in AF_PLANES_6K}}

    def crop(mu, sp, arg, out, spec, inverse=False, at_site=False):
        return _run_af_crop(mu, sp, arg, out, spec, inverse=inverse, at_site=at_site)

    def both(mu, sp, arg, out, spec, at_site=False):
        """The state of the 2 transforms, the forward one and then the inverse one."""
        return (
            crop(mu, sp, arg, out, spec, at_site=at_site),
            crop(mu, sp, arg, out, spec, inverse=True, at_site=at_site),
        )

    def planes(mu, sp, arg, out, spec, inverse=False):
        return _run_af_planes(mu, sp, arg, out, spec, inverse=inverse)

    def whole(mu, sp, arg, out, spec, inverse=False):
        return _run_af_whole(mu, sp, arg, out, spec, inverse=inverse)

    def family(mu, spec_type, area):
        return _run_af_family(mu, spec_type, area)

    def af_hits(mu, call):
        """The hits of the counter of the group `af` during one call, and the result."""
        before = _read_ctrl(mu)[CTRL_AF_WORD]
        result = call()
        return _read_ctrl(mu)[CTRL_AF_WORD] - before, result

    # 1. Stock. The forward transform gets the point (3024, 2016) in 1/256 px: 0x7E000.
    #    Its crop takes 315 rows: 0x7E000 - 0x13B00 = 0x6A500. Its effective size is
    #    6048 x 3402: 0x17A000, 0xD4A00.
    #    The inverse transform gets its point from the descriptor. Its crop adds 100 of
    #    the 1280 rows: 0x27B27 + 0x6400 = 0x2DF27. Its effective size is 1920 x 1280:
    #    0x78000, 0x50000.
    fwd_site = (0xFC000, 0x17A000, 0x7E000, 0xBD000, 0x7E000, 0xBD000)
    fwd_stock = (0xD4A00, 0x17A000, 0x6A500, 0xBD000, 0x6A500, 0xBD000)
    inv_site_stock = (0x27B27, 0x43800, 0x3BD1E, 0x78000, 0x27B27, 0x3BD1E)
    inv_stock = (0x2DF27, 0x50000, 0x3BD1E, 0x78000, 0x2DF27, 0x3BD1E)
    for spec in six_k:
        assert both(mu_s, sp_s, arg_s, out_s, spec, at_site=True) == (fwd_site, inv_site_stock), spec
        assert both(mu_s, sp_s, arg_s, out_s, spec) == (fwd_stock, inv_stock), spec
        assert planes(mu_s, sp_s, arg_s, out_s, spec) == AF_STOCK_6K, spec
        assert planes(mu_s, sp_s, arg_s, out_s, spec, inverse=True) == AF_STOCK_6K, spec
        assert family(mu_s, *spec) == 2, spec
    stock_whole = {
        (spec, inverse): whole(mu_s, sp_s, arg_s, out_s, spec, inverse=inverse)
        for spec in six_k + others
        for inverse in (False, True)
    }
    stock_others = {
        spec: (
            both(mu_s, sp_s, arg_s, out_s, spec, at_site=True)
            + both(mu_s, sp_s, arg_s, out_s, spec)
            + (
                planes(mu_s, sp_s, arg_s, out_s, spec),
                planes(mu_s, sp_s, arg_s, out_s, spec, inverse=True),
                family(mu_s, *spec),
            )
        )
        for spec in others
    }

    # 2. The 5 sites on, and only them (`ce` is off, so the window rows stay 3402).
    #    No crop: each merge has the state of its site. The forward transform keeps the
    #    input point and gets the effective size 6048 x 4032 (0xFC000). The inverse
    #    transform makes its point with planes of 1280 rows, so its effective size is
    #    1920 x 1280 (0x50000) from the site on. The lens mapping gives 0x27B56 for the
    #    point of the inverse transform. x does not change.
    inv_site_3_2 = (0x27B56, 0x50000, 0x3BD1E, 0x78000, 0x27B56, 0x3BD1E)
    _write_ctrl(mu_h, enable=1, safe_mode=0, mask=AF_BITS)
    for spec in six_k:
        hits, state = af_hits(mu_h, lambda spec=spec: both(mu_h, sp_h, arg_h, out_h, spec, at_site=True))
        assert state == (fwd_site, inv_site_3_2), spec
        assert hits == 3, spec  # the 2 plane sites and the family site
        hits, state_merge = af_hits(mu_h, lambda spec=spec: both(mu_h, sp_h, arg_h, out_h, spec))
        assert state_merge == state, spec
        assert hits == 5, spec  # and the 2 crop sites
        assert planes(mu_h, sp_h, arg_h, out_h, spec) == planes_3_2, spec
        assert planes(mu_h, sp_h, arg_h, out_h, spec, inverse=True) == planes_3_2, spec
        assert family(mu_h, *spec) == 0, spec
    # The 4 planes changed, and no other word of the descriptor appeared or went away.
    assert set(planes(mu_h, sp_h, arg_h, out_h, (10, 4))) == set(AF_STOCK_6K)

    # 3. Each site alone acts, and only on its own part.
    _write_ctrl(mu_h, enable=1, safe_mode=0, mask=bit_crop_fwd)
    assert both(mu_h, sp_h, arg_h, out_h, (10, 4), at_site=True) == (fwd_site, inv_site_stock)
    assert both(mu_h, sp_h, arg_h, out_h, (10, 4)) == (fwd_site, inv_stock)
    assert planes(mu_h, sp_h, arg_h, out_h, (10, 4)) == AF_STOCK_6K
    assert planes(mu_h, sp_h, arg_h, out_h, (10, 4), inverse=True) == AF_STOCK_6K
    assert family(mu_h, 10, 4) == 2

    _write_ctrl(mu_h, enable=1, safe_mode=0, mask=bit_crop_inv)
    assert both(mu_h, sp_h, arg_h, out_h, (10, 4), at_site=True) == (fwd_site, inv_site_stock)
    assert both(mu_h, sp_h, arg_h, out_h, (10, 4)) == (fwd_stock, inv_site_stock)

    _write_ctrl(mu_h, enable=1, safe_mode=0, mask=bit_plane_fwd)
    assert both(mu_h, sp_h, arg_h, out_h, (10, 4), at_site=True) == (fwd_site, inv_site_stock)
    assert both(mu_h, sp_h, arg_h, out_h, (10, 4)) == (fwd_stock, inv_stock)
    assert planes(mu_h, sp_h, arg_h, out_h, (10, 4)) == planes_3_2
    assert planes(mu_h, sp_h, arg_h, out_h, (10, 4), inverse=True) == AF_STOCK_6K

    _write_ctrl(mu_h, enable=1, safe_mode=0, mask=bit_plane_inv)
    assert both(mu_h, sp_h, arg_h, out_h, (10, 4), at_site=True) == (fwd_site, inv_site_3_2)
    # With 1280 rows in the plane, the stock crop adds 0 rows. So the merge has the state
    # of the site, and the crop site alone adds no change to this.
    assert both(mu_h, sp_h, arg_h, out_h, (10, 4)) == (fwd_stock, inv_site_3_2)
    assert planes(mu_h, sp_h, arg_h, out_h, (10, 4)) == AF_STOCK_6K
    assert planes(mu_h, sp_h, arg_h, out_h, (10, 4), inverse=True) == planes_3_2

    _write_ctrl(mu_h, enable=1, safe_mode=0, mask=bit_family)
    assert family(mu_h, 10, 4) == 0 and family(mu_h, 12, 4) == 0
    assert family(mu_h, 11, 4) == 2 and family(mu_h, 11, 5) == 3
    assert planes(mu_h, sp_h, arg_h, out_h, (10, 4)) == AF_STOCK_6K
    assert both(mu_h, sp_h, arg_h, out_h, (10, 4)) == (fwd_stock, inv_stock)

    # 4. With `ce` on, the window is 6048 x 4032 and the readout is 6064 x 4040: the
    #    sizes of the descriptor of the photo live view, with planes of 1920 x 1280.
    #    The 2 transforms still go from their site to the merge with no change.
    _write_ctrl(mu_h, enable=1, safe_mode=0, mask=AF_BITS | bit_ce)
    expected = {
        **planes_3_2, 7: 4032, 11: 4, 36: 6064, 37: 4040, 38: 6064, 39: 4040, 50: 6064, 51: 4040,
    }
    assert planes(mu_h, sp_h, arg_h, out_h, (10, 4)) == expected
    assert planes(mu_h, sp_h, arg_h, out_h, (10, 4), inverse=True) == expected
    state = both(mu_h, sp_h, arg_h, out_h, (10, 4), at_site=True)
    assert state[0] == fwd_site
    assert both(mu_h, sp_h, arg_h, out_h, (10, 4)) == state

    # 5. The other plans keep the stock geometry, and count no hit of the group. This is
    #    also true with each other site on. (`ce` is not part of design P. It acts for the
    #    types 10 and 12 in each area, so it is off in the comparison with stock.)
    def state(mu, sp, arg, out, spec):
        return (
            both(mu, sp, arg, out, spec, at_site=True)
            + both(mu, sp, arg, out, spec)
            + (
                planes(mu, sp, arg, out, spec),
                planes(mu, sp, arg, out, spec, inverse=True),
                family(mu, *spec),
            )
        )

    for spec in others:
        _write_ctrl(mu_h, enable=1, safe_mode=0, mask=ALL_HOOK_MASK ^ bit_ce)
        before = _read_ctrl(mu_h)
        got = state(mu_h, sp_h, arg_h, out_h, spec)
        assert got == stock_others[spec], spec
        assert _read_ctrl(mu_h)[CTRL_AF_WORD] == before[CTRL_AF_WORD], spec
        for mask in (ALL_HOOK_MASK, ALL_HOOK_MASK ^ bit_ce):
            _write_ctrl(mu_h, enable=1, safe_mode=0, mask=mask)
            with_af = state(mu_h, sp_h, arg_h, out_h, spec)
            assert _read_ctrl(mu_h)[CTRL_AF_WORD] == before[CTRL_AF_WORD], (spec, mask)
            _write_ctrl(mu_h, enable=1, safe_mode=0, mask=mask ^ AF_BITS)
            assert state(mu_h, sp_h, arg_h, out_h, spec) == with_af, (spec, mask)
    # The family of other plans, in stock and with all sites on. Stock (the jump table
    # 0xA02D264E0, index = type - 1): the types 5, 10 and 12 give 2. The types 6, 9, 11 and
    # 13 give 3 in area 5, 2 in area 4 and 0 elsewhere. The types 2, 3, 4 and 8 give 3 in
    # area 5, 5 in area 4, and 0 elsewhere.
    for spec_type, area, stock_value in (
        (11, 4, 2), (13, 4, 2), (10, 5, 2), (12, 5, 2), (11, 5, 3), (13, 5, 3), (6, 5, 3), (6, 1, 0),
        (6, 4, 2), (5, 4, 2), (2, 4, 5), (1, 4, 6), (23, 4, 7), (0, 4, 0), (7, 4, 0), (99, 4, 0),
        (9, 4, 2), (9, 5, 3), (8, 4, 5), (8, 5, 3), (8, 1, 0), (3, 4, 5), (4, 5, 3),
        (14, 4, 0), (15, 1, 1), (15, 4, 0), (16, 1, 1), (17, 1, 1), (18, 4, 0), (19, 4, 0),
        (20, 4, 0), (21, 4, 8), (22, 4, 8),
    ):
        assert family(mu_s, spec_type, area) == stock_value, (spec_type, area)
        assert family(mu_h, spec_type, area) == stock_value, (spec_type, area)
    # Field 2 in area 4: the types 2, 3, 4 and 8 give 4.
    for spec_type in (2, 3, 4, 8):
        assert _run_af_family(mu_s, spec_type, 4, 2) == 4, spec_type
        assert _run_af_family(mu_h, spec_type, 4, 2) == 4, spec_type

    # 6. safe_mode, a block that is off, and a wrong magic give the stock geometry.
    for enable, safe_mode, magic, magic_inv in (
        (1, 1, None, None),
        (0, 0, None, None),
        (1, 0, OG_CTRL_MAGIC ^ 1, None),
        (1, 0, None, OG_CTRL_MAGIC_INV ^ 1),
    ):
        _write_ctrl(mu_h, enable=enable, safe_mode=safe_mode, magic=magic, magic_inv=magic_inv)
        assert both(mu_h, sp_h, arg_h, out_h, (10, 4)) == (fwd_stock, inv_stock)
        assert both(mu_h, sp_h, arg_h, out_h, (10, 4), at_site=True) == (fwd_site, inv_site_stock)
        assert planes(mu_h, sp_h, arg_h, out_h, (10, 4)) == AF_STOCK_6K
        assert planes(mu_h, sp_h, arg_h, out_h, (10, 4), inverse=True) == AF_STOCK_6K
        assert family(mu_h, 10, 4) == 2

    # 7. The whole transforms. With all sites on, the 6K N-RAW plan gives another result
    #    than stock. The other plans give the stock result (`ce` is off for them, as in
    #    step 5), also with the 5 sites on. Each call gives x19..x28 and sp back
    #    (`_run_af_whole` checks them).
    _write_ctrl(mu_h, enable=1, safe_mode=0, mask=ALL_HOOK_MASK)
    for (spec, inverse), stock_value in stock_whole.items():
        value = whole(mu_h, sp_h, arg_h, out_h, spec, inverse=inverse)
        if spec in six_k:
            assert value != stock_value, (spec, inverse)
        else:
            _write_ctrl(mu_h, enable=1, safe_mode=0, mask=ALL_HOOK_MASK ^ bit_ce ^ AF_BITS)
            assert whole(mu_h, sp_h, arg_h, out_h, spec, inverse=inverse) == stock_value, (spec, inverse)
            _write_ctrl(mu_h, enable=1, safe_mode=0, mask=ALL_HOOK_MASK ^ bit_ce)
            assert whole(mu_h, sp_h, arg_h, out_h, spec, inverse=inverse) == stock_value, (spec, inverse)
            _write_ctrl(mu_h, enable=1, safe_mode=0, mask=ALL_HOOK_MASK)
    # The 5 sites alone change the result of both transforms too.
    _write_ctrl(mu_h, enable=1, safe_mode=0, mask=AF_BITS)
    for spec in six_k:
        for inverse in (False, True):
            value = whole(mu_h, sp_h, arg_h, out_h, spec, inverse=inverse)
            assert value != stock_whole[(spec, inverse)], (spec, inverse)
    # The family site alone changes nothing visible in the 2 whole transforms: the family
    # record of the family 0 and of the family 2 is the same pair (1, 1).
    _write_ctrl(mu_h, enable=1, safe_mode=0, mask=bit_family)
    for spec in six_k:
        for inverse in (False, True):
            assert whole(mu_h, sp_h, arg_h, out_h, spec, inverse=inverse) == stock_whole[(spec, inverse)]
    _write_ctrl(mu_h, enable=1, safe_mode=0, mask=0)
    for (spec, inverse), stock_value in stock_whole.items():
        assert whole(mu_h, sp_h, arg_h, out_h, spec, inverse=inverse) == stock_value, (spec, inverse)


def _stock_record(fw: bytes) -> bytes:
    return fw[MODE_RECORD_FILE_OFFSET : MODE_RECORD_FILE_OFFSET + MODE_RECORD_WORDS * 2]


def test_ram_mode_record_changes_exactly_the_window_words() -> None:
    """Design N is the stock 6K movie record with the 25 words of the full-height window.

    Every other word is the stock word: the id, N, the line period, the line count and
    the words of the movie family stay.
    """
    if not EG_PATH.is_file():
        pytest.skip("local decrypted C 2.00 MAIN not present")
    fw = EG_PATH.read_bytes()
    stock = _stock_record(fw)
    record = build_ram_mode_record(fw)
    assert len(record) == MODE_RECORD_WORDS * 2 == 376
    assert build_ram_mode_record(fw) == record
    old_words = struct.unpack(f"<{MODE_RECORD_WORDS}H", stock)
    new_words = struct.unpack(f"<{MODE_RECORD_WORDS}H", record)
    changed = [index for index, _old, _new in DESIGN_N_WORDS]
    assert len(changed) == 25 and len(set(changed)) == 25
    assert [i for i in range(MODE_RECORD_WORDS) if old_words[i] != new_words[i]] == changed
    for index, old, new in DESIGN_N_WORDS:
        assert old_words[index] == old, index
        assert new_words[index] == new, index

    # Second facts for the file-to-RAM mapping: the header is the 6K movie window, and
    # the record grid has the step 0x178 with the ids 234 before and 154 after.
    assert MODE_RECORD_FILE_OFFSET == 0x4F63000 + (MODE_RECORD_VA - 8 - 0xA02808000)
    assert old_words[:8] == (242, 0, 3, 0, 6048, 8, 3402, 14)
    next_id = struct.unpack_from("<H", fw, MODE_RECORD_FILE_OFFSET + 0x178)[0]
    prev_id = struct.unpack_from("<H", fw, MODE_RECORD_FILE_OFFSET - 0x178)[0]
    assert (prev_id, next_id) == (234, 154)

    # The header is the full-height window now: 4032 rows from row 4.
    assert new_words[4:8] == (6048, 8, 4032, 4)
    # The timing stays: period 144 in the two period words, 4126 lines and their doubles.
    for index, value in ((16, 144), (18, 144), (19, 4126), (70, 4126), (75, 8252), (80, 8252), (85, 8252)):
        assert new_words[index] == old_words[index] == value, index


def test_ram_mode_record_refuses_a_record_that_is_not_the_stock_one() -> None:
    """The builder reads the record by a file offset. An image with one other byte there
    gives no record: a wrong offset must not give a record that looks valid."""
    if not EG_PATH.is_file():
        pytest.skip("local decrypted C 2.00 MAIN not present")
    fw = bytearray(EG_PATH.read_bytes())
    record_len = MODE_RECORD_WORDS * 2
    # 1. A word that design N changes has another stock value.
    struct.pack_into("<H", fw, MODE_RECORD_FILE_OFFSET + 2 * 6, 4032)
    with pytest.raises(ValueError, match="sensor-mode record"):
        build_ram_mode_record(bytes(fw))
    # 2. A word that design N does not change differs.
    fw = bytearray(EG_PATH.read_bytes())
    struct.pack_into("<H", fw, MODE_RECORD_FILE_OFFSET + 2 * 100, 0xFFFF)
    with pytest.raises(ValueError, match="sensor-mode record"):
        build_ram_mode_record(bytes(fw))
    # 3. The image is too short for the record, or there is no image.
    fw = bytearray(EG_PATH.read_bytes())
    with pytest.raises(ValueError, match="sensor-mode record"):
        build_ram_mode_record(bytes(fw[: MODE_RECORD_FILE_OFFSET + record_len - 2]))
    with pytest.raises(ValueError, match="sensor-mode record"):
        build_ram_mode_record(b"")


def test_bundle_has_the_ram_record_of_design_n(tmp_path: pathlib.Path) -> None:
    """The bundle carries the record of design N for the plan builder. The plan writes
    it on the page of the control block. Without a firmware image there is no record."""
    assert create_patch_bundle(out_dir=tmp_path)["ram_record"] is None
    if not EG_PATH.is_file():
        pytest.skip("local decrypted C 2.00 MAIN not present")
    fw = EG_PATH.read_bytes()
    bundle = create_patch_bundle(firmware_path=EG_PATH, out_dir=tmp_path)
    ram = bundle["ram_record"]
    record = build_ram_mode_record(fw)
    assert ram["source_va"] == hex(MODE_RECORD_VA)
    assert ram["ctrl_off"] == hex(RAM_RECORD_CTRL_OFF) == "0x80"
    assert ram["address"] == hex(OG_CTRL_ADDR + RAM_RECORD_CTRL_OFF)
    assert ram["length"] == len(record) == 376
    assert bytes.fromhex(ram["hex"]) == record
    assert ram["sha256"] == hashlib.sha256(record).hexdigest()
    assert ram["sha256"] != hashlib.sha256(_stock_record(fw)).hexdigest()
    assert [[c["index"], c["old"], c["new"]] for c in ram["words_changed"]] == [
        [index, old, new] for index, old, new in DESIGN_N_WORDS
    ]
    assert [int(c["offset"], 16) for c in ram["words_changed"][:2]] == [4, 6]
    # The record ends well before the probe of the sender (+0xF00) and inside one page.
    assert RAM_RECORD_CTRL_OFF + len(record) <= 0x400
    assert OG_CTRL_ADDR + RAM_RECORD_CTRL_OFF + len(record) <= (OG_CTRL_ADDR | 0xFFF) + 1
