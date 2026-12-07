"""Find the twin of a Z6III instruction site in the ZR MAIN by masked instruction match.

The Z6III (C 2.01) and the ZR (C 2.00) share the sensor-mode record grid and much of the
firmware code. A twin is found by reading `words` consecutive 32-bit instructions at a Z6III
site, masking the parts that differ between builds (branch offsets, registers, immediates),
and scanning the ZR image for a window of words that matches all masks.

Masks (default strategy `struct`):
- a B or BL word: keep the opcode class only (the whole 26-bit offset is masked);
- any other word: keep bits 31..10 (opcode, flags, second operand), mask bits 9..0
  (register fields and small immediates).
`--strategy op` keeps bits 31..24 only (loosest). `raw` keeps every bit (probe only).
More words make the match stricter. Prints every match as a ZR virtual address.

Virtual address to file offset: each image maps one code base (probed from a known internal
branch) and one data base (a constant of the build). The scan searches the whole file; a
candidate must start on a 4-byte boundary.

Usage:
  .venv/bin/python -I tools/zr_twin_finder.py --probe
  .venv/bin/python -I tools/zr_twin_finder.py --site 0x41175E5C --words 8
  .venv/bin/python -I tools/zr_twin_finder.py --batch sites.json
"""

from __future__ import annotations

import argparse
import json
import mmap
import struct
import sys
from pathlib import Path

ZR_MAIN_DEFAULT = "payloads/official-2.00/eg2210_0200i0.b"
Z6_MAIN_DEFAULT = "payloads/z6iii-2.01/eg2010_0201i0.bi"
ZR_DATA_BASE = 0x9FD8A5000  # file_offset = va - base (DATA_FILE_OFF 0x4F63000 -> DATA_RAM_BASE 0xA02808000)
Z6_DATA_BASE = 0x9FD773000  # file_offset = va - base (0xA02808000 + (off - 0x5095000))
# Known internal branch for the probe of the code base: word at `at` is `b/bl callee`.
ZR_PROBE = (0x4125B694, 0x41260060, False)  # (at, callee, is_bl)
Z6_PROBE = (0x40EB4DE0, 0x4104E4A8, True)

B_OPCODES = frozenset((0x14, 0x94 >> 2))  # (word >> 26) of B and BL: 0x05, 0x25
B_CLASS = frozenset((0x05, 0x25))  # B, BL
BCOND_CLASS = frozenset((0x15,))  # B.cond
CMPBR_CLASS = frozenset((0x0D,))  # CBZ, CBNZ, TBZ, TBNZ (imm19)
LDRLIT_CLASS = frozenset((0x06, 0x16, 0x26, 0x36))  # LDR/LDRSW/PRFM literal (imm19)


def mask_word(word: int, strategy: str) -> int:
    if strategy == "raw":
        return word
    op = (word >> 26) & 0x3F
    if op in B_CLASS:
        return word & 0xFC000000
    if strategy == "op":
        return word & 0xFF000000
    if op in BCOND_CLASS:
        return word & 0xFF000000  # drop imm19 (build offsets differ), keep cond
    if op in CMPBR_CLASS:
        return word & 0xFF000000  # drop imm19 and bitlist
    if op in LDRLIT_CLASS:
        return word & 0xFF000000  # drop the PC-relative literal offset
    if (word >> 24) & 0x1F == 0x10:
        return word & 0x9F000000  # ADR/ADRP: keep op and the class, drop immlo/immhi
    if (word >> 23) & 0x3F == 0x25:
        return word & 0xFF800000  # MOV/MOVK wide: keep sf/opc, drop hw and imm16
    return word & 0xFFFFFC00  # struct: keep opcode class + flags + operand bits 21..10


def needle(word: int, strategy: str) -> bytes:
    """The largest whole top bytes that the mask keeps fully, raw from the word.

    The scan finds this byte string; every candidate is then verified word by word with
    mask_word, so false positives of a short needle cost time only.
    """
    if strategy == "raw":
        return struct.pack("<I", word)
    masked = mask_word(word, strategy)
    count = 0
    for shift in (24, 16, 8):  # byte3, byte2, byte1: fully kept by the mask?
        if (masked >> shift) & 0xFF == 0xFF:
            count += 1
        else:
            break
    if count == 0:
        count = 1
    return struct.pack("<I", word)[4 - count : 4]


class Image:
    """One decrypted MAIN file with a virtual-address map."""

    def __init__(self, path: Path, code_base: int, data_base: int):
        self.path = path
        self._handle = open(path, "rb")
        self._map = mmap.mmap(self._handle.fileno(), 0, access=mmap.ACCESS_READ)
        self.code_base = code_base  # va = file_offset + code_base for the code window
        self.data_base = data_base

    def file_offset(self, va: int) -> int:
        return va - self.code_base

    def words_at(self, va: int, count: int) -> list[int]:
        off = self.file_offset(va)
        if off < 0 or off + 4 * count > len(self._map):
            raise ValueError(f"{self.path.name}: va {va:#x} is outside the image (file offset {off:#x})")
        return list(struct.unpack_from(f"<{count}I", self._map, off))

    def scan(self, first_word: int, strategy: str) -> list[int]:
        """File offsets of every 4-byte-aligned word whose mask equals `first_word`."""
        pat = needle(first_word, strategy)
        hits: list[int] = []
        pos = self._map.find(pat)
        while pos != -1:
            # a whole-byte needle of the top bytes sits at off+1..off+3 of the word at off
            for off in (pos - 1, pos - 2, pos - 3):
                if off >= 0 and off % 4 == 0 and off + 4 <= len(self._map):
                    w = struct.unpack_from("<I", self._map, off)[0]
                    if mask_word(int(w), strategy) == mask_word(first_word, strategy):
                        hits.append(off)
            pos = self._map.find(pat, pos + 1)
        return hits

    def close(self) -> None:
        self._map.close()
        self._handle.close()


def probe_code_base(path: Path, at: int, callee: int, is_bl: bool) -> int:
    """Find the code base of an image: search the file for the branch word of a known branch."""
    op = 0x94000000 if is_bl else 0x14000000
    word = op | (((callee - at) >> 2) & 0x3FFFFFF)
    with open(path, "rb") as handle:
        mm = mmap.mmap(handle.fileno(), 0, access=mmap.ACCESS_READ)
    w = struct.pack("<I", word)
    pos = mm.find(w)
    while pos != -1 and pos % 4 != 0:
        pos = mm.find(w, pos + 1)
    mm.close()
    if pos == -1:
        raise ValueError(f"{path.name}: the probe word {word:#010x} is not in the file")
    return at - pos


def find_twins(z6: Image, zr: Image, site: int, words: int, strategy: str, limit: int = 20) -> list[int]:
    """Every ZR address whose masked word window equals the Z6III window at `site`."""
    src = z6.words_at(site, words)
    want = [mask_word(w, strategy) for w in src]
    out: list[int] = []
    for off in zr.scan(src[0], strategy):
        if off + 4 * words > len(zr._map):
            continue
        rest = struct.unpack_from(f"<{words}I", zr._map, off)
        if all(mask_word(int(w), strategy) == want[k] for k, w in enumerate(rest)):
            out.append(zr.code_base + off)
            if len(out) >= limit:
                break
    return out


AUTO_STEPS = ((8, "struct"), (6, "struct"), (4, "struct"), (16, "op"), (24, "op"), (32, "op"))


def find_twins_auto(z6: Image, zr: Image, site: int, limit: int = 12) -> tuple[int, str, list[int]]:
    """Relax step by step until at least one twin exists; return (words, strategy, hits)."""
    for words, strategy in AUTO_STEPS:
        hits = find_twins(z6, zr, site, words, strategy, limit)
        if hits:
            return words, strategy, hits
    return 0, "", []


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--zr", default=ZR_MAIN_DEFAULT)
    ap.add_argument("--z6", default=Z6_MAIN_DEFAULT)
    ap.add_argument("--site", type=lambda v: int(v, 0), help="Z6III virtual address")
    ap.add_argument("--words", type=int, default=6)
    ap.add_argument("--strategy", choices=("struct", "op", "raw"), default="struct")
    ap.add_argument("--limit", type=int, default=20)
    ap.add_argument("--auto", action="store_true", help="relax words/strategy until a twin exists")
    ap.add_argument("--batch", help='JSON file: [{"site": va, "name": str, "words": n?}, ...]')
    ap.add_argument("--probe", action="store_true", help="print the probed code bases and exit")
    args = ap.parse_args(argv)

    zr_path, z6_path = Path(args.zr), Path(args.z6)
    zr_code = probe_code_base(zr_path, *ZR_PROBE[:2], ZR_PROBE[2])
    z6_code = probe_code_base(z6_path, *Z6_PROBE[:2], Z6_PROBE[2])
    if args.probe:
        print(f"ZR code base {zr_code:#x} data base {ZR_DATA_BASE:#x} file {zr_path}")
        print(f"Z6 code base {z6_code:#x} data base {Z6_DATA_BASE:#x} file {z6_path}")
        return 0
    zr = Image(zr_path, zr_code, ZR_DATA_BASE)
    z6 = Image(z6_path, z6_code, Z6_DATA_BASE)
    try:
        if args.batch:
            doc = json.loads(Path(args.batch).read_text(encoding="utf-8"))
            jobs = [(int(j["site"], 0) if isinstance(j["site"], str) else int(j["site"]), j.get("name", ""), int(j.get("words", args.words))) for j in doc]
        else:
            jobs = [(args.site, "", args.words)]
        for site, name, words in jobs:
            if args.auto:
                words, strategy, hits = find_twins_auto(z6, zr, site, args.limit)
                label = f" {name}" if name else ""
                line = " ".join(f"{h:#x}" for h in hits) if hits else "no twin at any step"
                print(f"site {site:#x}{label} -> words {words} strategy {strategy or '-'}: {len(hits)} twin(s): {line}")
            else:
                hits = find_twins(z6, zr, site, words, args.strategy, args.limit)
                label = f" {name}" if name else ""
                line = " ".join(f"{h:#x}" for h in hits) if hits else "no twin"
                print(f"site {site:#x}{label} words {words} -> {len(hits)} twin(s): {line}")
    finally:
        zr.close()
        z6.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
