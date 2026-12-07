#!/usr/bin/env python3
"""Search a memory dump for the AES-256-CTR key material of a ZR package. No USB.

The ZR packages use AES-256-CTR with one key and one initial counter for all
versions. Known plaintext gives the keystream: the XOR of a memory image and the
package ciphertext at the same position. A candidate is correct when AES-256
under the candidate key encrypts the counter block of a known keystream block to
that keystream block.

The tool reads two local files and writes nothing, unless `--write-key` is set:

  dump       a raw memory image (for example an assembled service-mode read);
  keystream  known keystream bytes, byte 0 at a known package file offset.

For every position of the dump it tests a 32-byte key. The 16-byte initial
counter must be at a fixed distance from the key (a "layout"). The tool reports
the positions of hits only. It never prints key bytes. The counter arithmetic
of the format is not public, so more than one convention can be tested.

The subcommand `scankey` searches for the key alone: no counter must be near
the key. It decrypts the known keystream blocks with each 32-byte candidate.
Only the true key gives counter blocks that follow each other (counter + 1).
The form "words" tests each candidate with the 32-bit words in reversed byte
order. A software AES keeps the key so in its round keys on a little-endian
processor.

This is a local research tool. It does not decrypt a package by itself, it does
not touch a camera, and it must not be used to upload anything.
"""
from __future__ import annotations

import argparse
from collections.abc import Sequence
from dataclasses import dataclass
import json
import mmap
import multiprocessing
import os
from pathlib import Path
import random
import sys
import tempfile
import time

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

# Outer container (public layout, `.claude/memory/zr-container-layout.md`).
# Coordinates: "file offset" is the offset inside the firmware file. "body
# offset" is the offset inside the encrypted body (file offset minus 608).
# The counter of AES-CTR counts body blocks of 16 bytes.
OUTER_HEADER_BYTES = 0x260          # the body starts at file offset 608
DEFAULT_KEYSTREAM_BODY_OFFSET = 0x15FCF0   # keys/keystream-15fcd0-1800000.bin: file offset 0x15ff50
BLOCK_BYTES = 16
KEY_BYTES = 32
IV_BYTES = 16
VERIFY_BLOCKS = 3                   # extra keystream blocks that a hit must match

# Name of a layout -> distance of the initial counter from the first key byte.
LAYOUTS: dict[str, int] = {
    "key-iv": 32,          # key, then the counter
    "iv-key": -16,         # the counter, then the key
    "key-gap16-iv": 48,    # 16 bytes between key and counter
    "iv-gap16-key": -32,
    "key-gap32-iv": 64,
    "iv-gap32-key": -48,
}
DEFAULT_LAYOUTS = ("key-iv", "iv-key")

# Counter arithmetic. "be128": the counter block is one big-endian 128-bit
# integer and the format adds the block index. "be64", "be32": only the low
# 64 or 32 bits count. "le64", "le32": a little-endian counter in the first
# bytes. A suffix "+1" adds one to the block index.
CONVENTIONS = ("be128", "be64", "be32", "le64", "le32",
               "be128+1", "be64+1", "be32+1", "le64+1", "le32+1")
DEFAULT_CONVENTIONS = ("be128",)

SCHEMA = "zr-ram-keysearch/v1"
CHUNK_BYTES = 8 << 20
_ZERO = bytes(BLOCK_BYTES)


class KeySearchError(ValueError):
    """Bad input for the key search."""


@dataclass(frozen=True)
class Hit:
    offset: int        # position of the first key byte in the dump
    layout: str
    convention: str

    def as_dict(self) -> dict[str, str]:
        return {"offset": hex(self.offset), "layout": self.layout, "convention": self.convention}


def counter_block(iv: bytes, index: int, convention: str) -> bytes:
    """Return the counter block of block `index` for one convention."""
    name = convention
    step = 0
    if name.endswith("+1"):
        step, name = 1, name[:-2]
    index += step
    if name == "be128":
        return ((int.from_bytes(iv, "big") + index) & ((1 << 128) - 1)).to_bytes(16, "big")
    if name == "be64":
        return iv[:8] + ((int.from_bytes(iv[8:], "big") + index) & ((1 << 64) - 1)).to_bytes(8, "big")
    if name == "be32":
        return iv[:12] + ((int.from_bytes(iv[12:], "big") + index) & 0xFFFFFFFF).to_bytes(4, "big")
    if name == "le64":
        return ((int.from_bytes(iv[:8], "little") + index) & ((1 << 64) - 1)).to_bytes(8, "little") + iv[8:]
    if name == "le32":
        return ((int.from_bytes(iv[:4], "little") + index) & 0xFFFFFFFF).to_bytes(4, "little") + iv[4:]
    raise KeySearchError(f"unknown counter convention: {convention}")


def keystream_block(key: bytes, iv: bytes, index: int, convention: str) -> bytes:
    """Return the 16 keystream bytes of block `index` (AES-CTR over zeros)."""
    enc = Cipher(algorithms.AES(key), modes.CTR(counter_block(iv, index, convention))).encryptor()
    return enc.update(_ZERO)


def block_index(keystream_body_offset: int, block_offset: int, counter_base: str) -> int:
    """Block index of a keystream block.

    `keystream_body_offset` is the body offset of byte 0 of the keystream file.
    `block_offset` is the position of the block inside the keystream file.
    """
    body_offset = keystream_body_offset + block_offset
    if counter_base == "body":
        return body_offset // BLOCK_BYTES
    if counter_base == "file":
        return (body_offset + OUTER_HEADER_BYTES) // BLOCK_BYTES
    raise KeySearchError(f"unknown counter base: {counter_base}")


def load_blocks(keystream: bytes, block_offset: int) -> list[bytes]:
    """The test block and the verification blocks after it."""
    blocks = []
    for i in range(1 + VERIFY_BLOCKS):
        start = block_offset + i * BLOCK_BYTES
        if start + BLOCK_BYTES > len(keystream):
            break
        blocks.append(bytes(keystream[start:start + BLOCK_BYTES]))
    if len(blocks) < 2:
        raise KeySearchError("the keystream file needs the test block and at least one verification block")
    return blocks


def scan_range(dump, start: int, end: int, *, align: int, layouts: Sequence[str],
               conventions: Sequence[str], index: int, blocks: Sequence[bytes]) -> list[Hit]:
    """Test every aligned position in [start, end) of the dump. Return verified hits."""
    aes, ctr, cipher = algorithms.AES, modes.CTR, Cipher
    first, rest = blocks[0], list(blocks[1:])
    limit = len(dump)
    iv_offsets = [(name, LAYOUTS[name]) for name in layouts]
    hits: list[Hit] = []
    zero = _ZERO
    for pos in range(start, min(end, limit - KEY_BYTES + 1), align):
        key = dump[pos:pos + KEY_BYTES]
        for name, delta in iv_offsets:
            iv_pos = pos + delta
            if iv_pos < 0 or iv_pos + IV_BYTES > limit:
                continue
            iv = dump[iv_pos:iv_pos + IV_BYTES]
            for convention in conventions:
                if cipher(aes(key), ctr(counter_block(iv, index, convention))).encryptor().update(zero) != first:
                    continue
                if all(cipher(aes(key), ctr(counter_block(iv, index + i + 1, convention))).encryptor().update(zero) == block
                       for i, block in enumerate(rest)):
                    hits.append(Hit(pos, name, convention))
    return hits


_WORK: dict[str, object] = {}


def _init_worker(dump_path: str, spec: dict) -> None:
    handle = open(dump_path, "rb")
    _WORK["handle"] = handle
    _WORK["dump"] = mmap.mmap(handle.fileno(), 0, access=mmap.ACCESS_READ)
    _WORK["spec"] = spec


def scan_dump(dump_path: Path, *, keystream: bytes, keystream_body_offset: int, block_offset: int,
              counter_base: str, layouts: Sequence[str], conventions: Sequence[str], align: int,
              jobs: int, limit: int | None = None, quiet: bool = False) -> dict:
    """Scan a dump file. Return the result record (positions of hits only)."""
    if align < 1:
        raise KeySearchError("--align must be 1 or more")
    for name in layouts:
        if name not in LAYOUTS:
            raise KeySearchError(f"unknown layout: {name} (known: {', '.join(LAYOUTS)})")
    for convention in conventions:
        counter_block(bytes(IV_BYTES), 0, convention)
    if keystream_body_offset % BLOCK_BYTES or block_offset % BLOCK_BYTES:
        raise KeySearchError("the keystream body offset and the block offset must be multiples of 16")
    blocks = load_blocks(keystream, block_offset)
    index = block_index(keystream_body_offset, block_offset, counter_base)
    dump_bytes = Path(dump_path).stat().st_size
    end = dump_bytes if limit is None else min(dump_bytes, limit)
    spec = {"align": align, "layouts": tuple(layouts), "conventions": tuple(conventions),
            "index": index, "blocks": blocks}
    # Work pieces: at least six per job, so that every job gets work; never
    # larger than CHUNK_BYTES; a multiple of the alignment, so that the pieces
    # test the same positions as one pass.
    piece = max(1 << 20, min(CHUNK_BYTES, end // (max(jobs, 1) * 6) + 1))
    piece = -(-piece // align) * align
    chunks = [(s, min(s + piece, end)) for s in range(0, end, piece)]
    # A key and its counter can cross a chunk end: overlap every chunk by the
    # largest layout distance, and ignore hits that start before the chunk.
    reach = max(abs(LAYOUTS[name]) for name in layouts) + IV_BYTES
    hits: list[Hit] = []
    t0 = time.monotonic()
    scanned = 0
    if jobs > 1 and len(chunks) > 1:
        ctx = multiprocessing.get_context()
        with ctx.Pool(processes=jobs, initializer=_init_worker, initargs=(str(dump_path), spec)) as pool:
            done = 0
            for lo, hi, found in pool.imap_unordered(
                    _scan_chunk_overlap, [(lo, hi, reach) for lo, hi in chunks]):
                hits.extend(h for h in found if h.offset >= lo)
                done += 1
                scanned = hi
                if not quiet and done % 16 == 0:
                    _progress(scanned, end, t0)
    else:
        handle = open(dump_path, "rb")
        with handle, mmap.mmap(handle.fileno(), 0, access=mmap.ACCESS_READ) as dump:
            for lo, hi in chunks:
                found = scan_range(dump, lo, min(hi + reach, end), **spec)
                hits.extend(found if lo == 0 else (h for h in found if h.offset >= lo))
                scanned = hi
                if not quiet:
                    _progress(scanned, end, t0)
    seconds = time.monotonic() - t0
    positions = max(0, (end - KEY_BYTES) // align + 1) if end >= KEY_BYTES else 0
    return {
        "schema": SCHEMA,
        "dump_bytes": dump_bytes,
        "scanned_bytes": end,
        "align": align,
        "layouts": list(layouts),
        "conventions": list(conventions),
        "counter_base": counter_base,
        "keystream_body_offset": hex(keystream_body_offset),
        "block_offset": hex(block_offset),
        "block_index": index,
        "positions": positions,
        "candidates": positions * len(layouts) * len(conventions),
        "jobs": jobs,
        "seconds": round(seconds, 1),
        "hits": [hit.as_dict() for hit in sorted(set(hits))],
    }


def _scan_chunk_overlap(args: tuple[int, int, int]) -> tuple[int, int, list[Hit]]:
    lo, hi, reach = args
    dump = _WORK["dump"]
    spec = _WORK["spec"]
    end = min(hi + reach, len(dump))
    return lo, hi, scan_range(dump, lo, end, **spec)  # type: ignore[arg-type]


def _progress(scanned: int, end: int, t0: float) -> None:
    print(f"scanned {scanned / (1 << 20):.0f} of {end / (1 << 20):.0f} MiB in {time.monotonic() - t0:.0f} s",
          file=sys.stderr, flush=True)


def write_key(path: Path, dump_path: Path, hit: Hit) -> None:
    """Write the 48 bytes of one hit (key, then counter) to a new local file."""
    if path.exists():
        raise KeySearchError(f"{path} exists; the tool does not overwrite a file")
    with open(dump_path, "rb") as handle, mmap.mmap(handle.fileno(), 0, access=mmap.ACCESS_READ) as dump:
        key = bytes(dump[hit.offset:hit.offset + KEY_BYTES])
        iv_pos = hit.offset + LAYOUTS[hit.layout]
        iv = bytes(dump[iv_pos:iv_pos + IV_BYTES])
    with open(path, "xb") as out:
        out.write(key + iv)
    path.chmod(0o600)


# ---- Key-only search ----
# A program that uses the key does not always keep the counter near it. A
# software AES keeps the round keys of an AES-256 key schedule in an array; the
# first 8 words are the key itself. The key-only search needs no counter: the
# true key decrypts known keystream blocks to counter blocks that follow each
# other (counter + 1). Each test is a condition on 128 bits, so a wrong key
# passes only with a probability of 2^-128.
PLAIN_CONVENTIONS = ("be128", "be64", "be32", "le64", "le32")
KEY_FORMS = ("natural", "words")
KEYONLY_SCHEMA = "zr-ram-keysearch-keyonly/v1"


def key_in_form(raw: bytes, form: str) -> bytes:
    """The AES key for the test. "natural": the bytes as they are. "words": a software AES
    on a little-endian processor keeps each 32-bit word of the key in reversed byte order."""
    if form == "natural":
        return raw
    if form == "words":
        return b"".join(raw[i:i + 4][::-1] for i in range(0, KEY_BYTES, 4))
    raise KeySearchError(f"unknown key form: {form}")


def is_next_counter(counter: bytes, following: bytes, convention: str) -> bool:
    """True when `following` is `counter` + 1 under one plain convention."""
    if convention == "be128":
        return int.from_bytes(following, "big") == int.from_bytes(counter, "big") + 1
    if convention == "be64":
        return (following[:8] == counter[:8]
                and int.from_bytes(following[8:], "big") == int.from_bytes(counter[8:], "big") + 1)
    if convention == "be32":
        return (following[:12] == counter[:12]
                and int.from_bytes(following[12:], "big") == int.from_bytes(counter[12:], "big") + 1)
    if convention == "le64":
        return (following[8:] == counter[8:]
                and int.from_bytes(following[:8], "little") == int.from_bytes(counter[:8], "little") + 1)
    if convention == "le32":
        return (following[4:] == counter[4:]
                and int.from_bytes(following[:4], "little") == int.from_bytes(counter[:4], "little") + 1)
    raise KeySearchError(f"unknown plain counter convention: {convention}")


def counter_at_zero(counter_at_index: bytes, index: int, convention: str) -> bytes:
    """The counter block of block 0, from the counter block of block `index`."""
    if convention == "be128":
        return ((int.from_bytes(counter_at_index, "big") - index) & ((1 << 128) - 1)).to_bytes(16, "big")
    if convention == "be64":
        return counter_at_index[:8] + ((int.from_bytes(counter_at_index[8:], "big") - index)
                                       & ((1 << 64) - 1)).to_bytes(8, "big")
    if convention == "be32":
        return counter_at_index[:12] + ((int.from_bytes(counter_at_index[12:], "big") - index)
                                        & 0xFFFFFFFF).to_bytes(4, "big")
    if convention == "le64":
        return ((int.from_bytes(counter_at_index[:8], "little") - index)
                & ((1 << 64) - 1)).to_bytes(8, "little") + counter_at_index[8:]
    if convention == "le32":
        return ((int.from_bytes(counter_at_index[:4], "little") - index)
                & 0xFFFFFFFF).to_bytes(4, "little") + counter_at_index[4:]
    raise KeySearchError(f"unknown plain counter convention: {convention}")


def decrypt_blocks(key: bytes, blocks: Sequence[bytes]) -> list[bytes]:
    """AES-256 electronic codebook decryption of 16-byte blocks with one key."""
    decryptor = Cipher(algorithms.AES(key), modes.ECB()).decryptor()
    plain = decryptor.update(b"".join(blocks)) + decryptor.finalize()
    return [plain[i:i + BLOCK_BYTES] for i in range(0, len(plain), BLOCK_BYTES)]


def key_matches(raw_key: bytes, form: str, blocks: Sequence[bytes]) -> str | None:
    """The convention under which `raw_key` is the key of the keystream blocks, else None."""
    counters = decrypt_blocks(key_in_form(raw_key, form), blocks)
    for convention in PLAIN_CONVENTIONS:
        if all(is_next_counter(counters[i], counters[i + 1], convention) for i in range(len(counters) - 1)):
            return convention
    return None


def scan_key_range(dump, start: int, end: int, *, align: int, form: str,
                   blocks: Sequence[bytes]) -> list[tuple[int, str]]:
    """Test every aligned position in [start, end) of the dump as a key. Return (offset, convention)."""
    limit = len(dump)
    hits: list[tuple[int, str]] = []
    for pos in range(start, min(end, limit - KEY_BYTES + 1), align):
        convention = key_matches(dump[pos:pos + KEY_BYTES], form, blocks)
        if convention is not None:
            hits.append((pos, convention))
    return hits


def _scan_key_chunk(args: tuple[int, int]) -> tuple[int, list[tuple[int, str]]]:
    lo, hi = args
    return lo, scan_key_range(_WORK["dump"], lo, hi, **_WORK["spec"])  # type: ignore[arg-type]


def scan_key_dump(dump_path: Path, *, keystream: bytes, block_offset: int, form: str, align: int,
                  jobs: int, limit: int | None = None, quiet: bool = False) -> dict:
    """Scan a dump file for the key alone. Return the result record (positions of hits only)."""
    if align < 1:
        raise KeySearchError("--align must be 1 or more")
    if form not in KEY_FORMS:
        raise KeySearchError(f"unknown key form: {form} (known: {', '.join(KEY_FORMS)})")
    if block_offset % BLOCK_BYTES:
        raise KeySearchError("the block offset must be a multiple of 16")
    blocks = load_blocks(keystream, block_offset)
    dump_bytes = Path(dump_path).stat().st_size
    end = dump_bytes if limit is None else min(dump_bytes, limit)
    spec = {"align": align, "form": form, "blocks": blocks}
    piece = max(1 << 20, min(CHUNK_BYTES, end // (max(jobs, 1) * 6) + 1))
    piece = -(-piece // align) * align
    chunks = [(s, min(s + piece, end)) for s in range(0, end, piece)]
    hits: list[tuple[int, str]] = []
    t0 = time.monotonic()
    scanned = 0
    if jobs > 1 and len(chunks) > 1:
        ctx = multiprocessing.get_context()
        with ctx.Pool(processes=jobs, initializer=_init_worker, initargs=(str(dump_path), spec)) as pool:
            done = 0
            for lo, found in pool.imap_unordered(_scan_key_chunk, chunks):
                hits.extend(found)
                done += 1
                scanned += piece
                if not quiet and done % 16 == 0:
                    _progress(min(scanned, end), end, t0)
    else:
        handle = open(dump_path, "rb")
        with handle, mmap.mmap(handle.fileno(), 0, access=mmap.ACCESS_READ) as dump:
            for lo, hi in chunks:
                hits.extend(scan_key_range(dump, lo, hi, **spec))
                scanned = hi
                if not quiet:
                    _progress(scanned, end, t0)
    seconds = time.monotonic() - t0
    positions = max(0, (end - KEY_BYTES) // align + 1) if end >= KEY_BYTES else 0
    return {
        "schema": KEYONLY_SCHEMA,
        "dump_bytes": dump_bytes,
        "scanned_bytes": end,
        "align": align,
        "form": form,
        "conventions": list(PLAIN_CONVENTIONS),
        "block_offset": hex(block_offset),
        "positions": positions,
        "candidates": positions,
        "jobs": jobs,
        "seconds": round(seconds, 1),
        "hits": [{"offset": hex(pos), "form": form, "convention": convention}
                 for pos, convention in sorted(set(hits))],
    }


def write_key_only(path: Path, dump_path: Path, hit: dict, keystream: bytes, block_offset: int,
                   index: int) -> bytes:
    """Write the 48 bytes of one key-only hit (key, then the counter of block 0) to a new local file.
    Return the 48 bytes."""
    if path.exists():
        raise KeySearchError(f"{path} exists; the tool does not overwrite a file")
    offset, form, convention = int(hit["offset"], 16), hit["form"], hit["convention"]
    with open(dump_path, "rb") as handle, mmap.mmap(handle.fileno(), 0, access=mmap.ACCESS_READ) as dump:
        raw = bytes(dump[offset:offset + KEY_BYTES])
    key = key_in_form(raw, "words") if form == "words" else raw
    counters = decrypt_blocks(key, load_blocks(keystream, block_offset))
    material = key + counter_at_zero(counters[0], index, convention)
    with open(path, "xb") as out:
        out.write(material)
    path.chmod(0o600)
    return material


def selftest() -> int:
    """Plant a key in synthetic dumps and find it under every convention."""
    rng = random.Random(0x5EED)
    cases = 0
    with tempfile.TemporaryDirectory(prefix="zr-keysearch-") as tmp:
        tmp_path = Path(tmp)
        for counter_base in ("body", "file"):
            for layout in LAYOUTS:
                for convention in CONVENTIONS:
                    dump = bytearray(rng.randbytes(1 << 13))
                    pos = 0x1230
                    key, iv = rng.randbytes(KEY_BYTES), rng.randbytes(IV_BYTES)
                    dump[pos:pos + KEY_BYTES] = key
                    iv_pos = pos + LAYOUTS[layout]
                    dump[iv_pos:iv_pos + IV_BYTES] = iv
                    keystream_body_offset = DEFAULT_KEYSTREAM_BODY_OFFSET
                    block_offset = 0x40
                    index = block_index(keystream_body_offset, block_offset, counter_base)
                    keystream = bytearray(0x80)
                    for i in range(1 + VERIFY_BLOCKS):
                        off = block_offset + i * BLOCK_BYTES
                        keystream[off:off + BLOCK_BYTES] = keystream_block(key, iv, index + i, convention)
                    dump_path = tmp_path / "dump.bin"
                    dump_path.write_bytes(dump)
                    result = scan_dump(dump_path, keystream=bytes(keystream),
                                       keystream_body_offset=keystream_body_offset, block_offset=block_offset,
                                       counter_base=counter_base, layouts=(layout,), conventions=(convention,),
                                       align=1, jobs=1, quiet=True)
                    if result["hits"] != [Hit(pos, layout, convention).as_dict()]:
                        raise KeySearchError(
                            f"self-test failed: base {counter_base}, layout {layout}, convention {convention}: "
                            f"{result['hits']}")
                    cases += 1
        # negative: a dump without the key gives no hit under all conventions
        dump_path = tmp_path / "neg.bin"
        dump_path.write_bytes(rng.randbytes(1 << 14))
        keystream = bytearray(0x80)
        key, iv = rng.randbytes(KEY_BYTES), rng.randbytes(IV_BYTES)
        for i in range(1 + VERIFY_BLOCKS):
            off = 0x40 + i * BLOCK_BYTES
            keystream[off:off + BLOCK_BYTES] = keystream_block(key, iv, 0x160A7 + i, "be128")
        result = scan_dump(dump_path, keystream=bytes(keystream),
                           keystream_body_offset=DEFAULT_KEYSTREAM_BODY_OFFSET,
                           block_offset=0x40, counter_base="body", layouts=tuple(LAYOUTS),
                           conventions=CONVENTIONS, align=1, jobs=1, quiet=True)
        if result["hits"]:
            raise KeySearchError(f"self-test failed: a dump without the key gave {result['hits']}")
        # key-only: the key alone, with no counter near it, in both forms and under every plain convention
        for form in KEY_FORMS:
            for convention in PLAIN_CONVENTIONS:
                dump = bytearray(rng.randbytes(1 << 13))
                pos = 0x1234 if form == "words" else 0x1231
                key, iv = rng.randbytes(KEY_BYTES), rng.randbytes(IV_BYTES)
                dump[pos:pos + KEY_BYTES] = key_in_form(key, form)
                keystream = bytearray(0x80)
                index = 0x160A7
                for i in range(1 + VERIFY_BLOCKS):
                    off = 0x40 + i * BLOCK_BYTES
                    keystream[off:off + BLOCK_BYTES] = keystream_block(key, iv, index + i, convention)
                dump_path.write_bytes(dump)
                result = scan_key_dump(dump_path, keystream=bytes(keystream), block_offset=0x40,
                                       form=form, align=1, jobs=1, quiet=True)
                # Two conventions give the same keystream when no carry crosses their boundary.
                # The tool reports the first plain convention that agrees with all test blocks.
                reported = next(c for c in PLAIN_CONVENTIONS
                                if all(counter_block(iv, index + i, c) == counter_block(iv, index + i, convention)
                                       for i in range(1 + VERIFY_BLOCKS)))
                expected = [{"offset": hex(pos), "form": form, "convention": reported}]
                if result["hits"] != expected:
                    raise KeySearchError(f"self-test failed: key-only, form {form}, convention {convention}: "
                                         f"{result['hits']}")
                material = write_key_only(tmp_path / f"key-{form}-{convention}.bin", dump_path, result["hits"][0],
                                          bytes(keystream), 0x40, index)
                if material != key + counter_block(iv, 0, reported):
                    raise KeySearchError(f"self-test failed: key file, form {form}, convention {convention}")
                cases += 1
        # key-only negative: a dump without the key gives no hit
        dump_path.write_bytes(rng.randbytes(1 << 14))
        keystream = bytearray(0x80)
        key, iv = rng.randbytes(KEY_BYTES), rng.randbytes(IV_BYTES)
        for i in range(1 + VERIFY_BLOCKS):
            off = 0x40 + i * BLOCK_BYTES
            keystream[off:off + BLOCK_BYTES] = keystream_block(key, iv, 0x160A7 + i, "be32")
        result = scan_key_dump(dump_path, keystream=bytes(keystream), block_offset=0x40,
                               form="natural", align=1, jobs=1, quiet=True)
        if result["hits"]:
            raise KeySearchError(f"self-test failed: key-only, a dump without the key gave {result['hits']}")
    print(json.dumps({"selftest": "PASS", "planted_cases": cases, "negative_cases": 1}))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    scan = sub.add_parser("scan", help="scan a dump for the key material")
    scan.add_argument("--dump", type=Path, required=True, help="raw memory image")
    scan.add_argument("--keystream", type=Path, required=True, help="known keystream bytes")
    scan.add_argument("--keystream-body-offset", type=lambda s: int(s, 0), default=DEFAULT_KEYSTREAM_BODY_OFFSET,
                      help="body offset (firmware file offset minus 608) of byte 0 of the keystream file; "
                           "default 0x15fcf0 for keys/keystream-15fcd0-1800000.bin, whose name uses the package "
                           "offset (file offset minus 640)")
    scan.add_argument("--block-offset", type=lambda s: int(s, 0), default=0x1000,
                      help="keystream block to test, byte offset inside the keystream file (default 0x1000); "
                           "the test block and the next 48 bytes must be known keystream")
    scan.add_argument("--counter-base", choices=("body", "file"), default="body",
                      help="count the block index from the body start (608) or from the file start")
    scan.add_argument("--layouts", default=",".join(DEFAULT_LAYOUTS),
                      help="comma list; known: " + ", ".join(LAYOUTS))
    scan.add_argument("--conventions", default=",".join(DEFAULT_CONVENTIONS),
                      help="comma list; known: " + ", ".join(CONVENTIONS))
    scan.add_argument("--align", type=int, default=1, help="test every Nth byte position (default 1)")
    scan.add_argument("--jobs", type=int, default=max(1, min(12, (os.cpu_count() or 2) - 3)))
    scan.add_argument("--limit", type=lambda s: int(s, 0), help="scan only the first N bytes of the dump")
    scan.add_argument("--write-key", type=Path, help="with exactly one hit: write key and counter (48 bytes) "
                                                     "to this new local file, for example under keys/")
    scan.add_argument("--quiet", action="store_true", help="no progress lines on stderr")

    key = sub.add_parser("scankey", help="scan a dump for the key alone: no counter must be near the key")
    key.add_argument("--dump", type=Path, required=True, help="raw memory image")
    key.add_argument("--keystream", type=Path, required=True, help="known keystream bytes")
    key.add_argument("--keystream-body-offset", type=lambda s: int(s, 0), default=DEFAULT_KEYSTREAM_BODY_OFFSET,
                     help="body offset of byte 0 of the keystream file (for --write-key only)")
    key.add_argument("--block-offset", type=lambda s: int(s, 0), default=0x1000,
                     help="keystream block to test, byte offset inside the keystream file (default 0x1000); "
                          "this block and the next 48 bytes must be known keystream")
    key.add_argument("--counter-base", choices=("body", "file"), default="body",
                     help="count the block index from the body start (608) or from the file start (for --write-key)")
    key.add_argument("--form", choices=KEY_FORMS, default="natural",
                     help="natural: the key bytes as they are. words: each 32-bit word in reversed byte order, "
                          "as a software AES keeps the first round keys on a little-endian processor")
    key.add_argument("--align", type=int, default=1, help="test every Nth byte position (default 1)")
    key.add_argument("--jobs", type=int, default=max(1, min(12, (os.cpu_count() or 2) - 3)))
    key.add_argument("--limit", type=lambda s: int(s, 0), help="scan only the first N bytes of the dump")
    key.add_argument("--write-key", type=Path, help="with exactly one hit: write key and counter (48 bytes) "
                                                     "to this new local file, for example under keys/")
    key.add_argument("--quiet", action="store_true", help="no progress lines on stderr")
    sub.add_parser("selftest", help="plant a key in synthetic dumps and find it")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "selftest":
        return selftest()
    try:
        if args.command == "scankey":
            result = scan_key_dump(
                args.dump, keystream=args.keystream.read_bytes(), block_offset=args.block_offset,
                form=args.form, align=args.align, jobs=args.jobs, limit=args.limit, quiet=args.quiet)
            if args.write_key and len(result["hits"]) == 1:
                index = block_index(args.keystream_body_offset, args.block_offset, args.counter_base)
                write_key_only(args.write_key, args.dump, result["hits"][0], args.keystream.read_bytes(),
                               args.block_offset, index)
                result["key_file"] = str(args.write_key)
        else:
            result = scan_dump(
                args.dump, keystream=args.keystream.read_bytes(),
                keystream_body_offset=args.keystream_body_offset, block_offset=args.block_offset,
                counter_base=args.counter_base,
                layouts=tuple(s for s in args.layouts.split(",") if s),
                conventions=tuple(s for s in args.conventions.split(",") if s),
                align=args.align, jobs=args.jobs, limit=args.limit, quiet=args.quiet)
            if args.write_key and len(result["hits"]) == 1:
                hit = result["hits"][0]
                write_key(args.write_key, args.dump, Hit(int(hit["offset"], 16), hit["layout"], hit["convention"]))
                result["key_file"] = str(args.write_key)
    except (KeySearchError, OSError) as exc:
        print(json.dumps({"error": str(exc)}), file=sys.stderr)
        return 2
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
