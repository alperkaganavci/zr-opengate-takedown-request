#!/usr/bin/env python3
"""Unit tests for clean-room Nikon ZR C 2.00 video-pipeline fixture builders."""
from __future__ import annotations

from pathlib import Path
import hashlib
import struct
import subprocess
import sys

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.zr_mcu_peer import AudioSerialPeer
from tools.zr_video_fixtures import (
    VIDEO_PRE_BOOT_QOM,
    VIDEO_ROM_IDS,
    AudioPcmFeeder,
    ShutterGpioMirror,
    build_video_base_fixtures,
    build_video_extra_props,
    create_synthetic_cmos,
    inspect_exfat_card_files,
    walk_exfat_partition_files,
)


def test_create_synthetic_cmos_nz9raw1(tmp_path: Path) -> None:
    out = tmp_path / "cmos.raw"
    meta = create_synthetic_cmos(out, width=64, height=48, bits=14)
    raw = out.read_bytes()
    assert meta["width"] == 64 and meta["height"] == 48 and meta["bits"] == 14
    assert len(raw) == 32 + 64 * 48 * 2
    magic, w, h, bits, cfa, black, white = struct.unpack_from("<8s6I", raw, 0)
    assert magic == b"NZ9RAW1\0"
    assert (w, h, bits, cfa, black, white) == (64, 48, 14, 0, 0, 16383)


def test_build_video_props_and_roms(tmp_path: Path) -> None:
    base = build_video_base_fixtures()
    assert "zr-sd-empty-fixture=on" in base
    assert "pcie-empty-fixture=on" in base
    raw_path = tmp_path / "synth.raw"
    extra = build_video_extra_props(raw_path)
    assert f"statistics-raw={raw_path}" in extra
    assert "event1508-timing-model=on" in extra
    assert "wave5-vpu-model=on" in extra
    assert 0x0C in VIDEO_ROM_IDS and len(VIDEO_ROM_IDS) == 9
    assert ("serial5-audio-config-model", True) in VIDEO_PRE_BOOT_QOM
    assert ("serial-audio-register-retention", True) not in VIDEO_PRE_BOOT_QOM
    assert "serial-write-clock-peer=2:" not in extra


class _FakeQMP:
    def __init__(self, pcm_state: dict) -> None:
        self.pcm_state = pcm_state
        self.sets: list[tuple[str, str, str]] = []

    def qom_get_json(self, path: str, prop: str) -> dict:
        assert path == "/machine" and prop == "serial5-pcm-state"
        return self.pcm_state

    def qom_set(self, path: str, prop: str, val: str) -> None:
        self.sets.append((path, prop, val))


class _FakeSess:
    def __init__(self, pcm_state: dict | None = None) -> None:
        self.qmp = _FakeQMP(pcm_state or {"channels": []})
        self.ns = 1_000_000_000

    def virtual_ns(self) -> int:
        return self.ns


def test_audio_pcm_feeder_rate_and_token_pacing() -> None:
    # ch0 = 48 kHz, words = 4800 => 4800 / (2 * 48000) = 0.050 s virtual duration
    state = {
        "channels": [
            {"channel": 0, "ready": True, "phase": 1, "local": 0x1000, "words": 4800, "blocks": 0, "dma_channel": 0},
            {"channel": 2, "ready": True, "phase": 0, "local": 0x2000, "words": 4800, "blocks": 0, "dma_channel": 2},
        ]
    }
    sess = _FakeSess(state)
    feeder = AudioPcmFeeder(sess, {0: 48000, 1: 96000})  # type: ignore[arg-type]

    # Initial poll registers token, sets deadline = 1.000 + 0.050 = 1.050 s
    assert feeder.tick(1.000) == 0
    assert feeder.blocks == 0
    # Before deadline (1.040 < 1.050): nothing sent
    assert feeder.tick(1.040) == 0
    assert feeder.blocks == 0
    # At deadline (1.051 >= 1.050): submits ch0 with hex local & words
    assert feeder.tick(1.051) == 1
    assert feeder.blocks == 1
    assert feeder.bytes == 4800 * 4
    assert sess.qmp.sets == [("/machine", "serial5-pcm-input", "0:1:1000:12c0:0:0")]


def test_shutter_gpio_mirror_transitions() -> None:
    sess = _FakeSess()
    mirror = ShutterGpioMirror()

    def _body(half: int, full: int) -> bytes:
        b = bytearray(124)
        b[7] = half
        b[8] = full
        return bytes(b)

    assert mirror.sync_from_key_body(sess, _body(0, 0)) == 0
    assert sess.qmp.sets == []

    for half, full, expected_lvl in [(1, 0, 1), (1, 1, 3), (1, 0, 1), (0, 0, 0)]:
        sess.ns += 10_000_000
        assert mirror.sync_from_key_body(sess, _body(half, full)) == expected_lvl

    assert [s[2] for s in sess.qmp.sets] == ["1", "3", "1", "0"]
    assert [e["levels"] for e in mirror.events] == [1, 3, 1, 0]


class _MockAudioQTest:
    def __init__(self, mem: dict[int, bytes]) -> None:
        self.mem = mem

    def read_bytes(self, addr: int, size: int) -> bytes:
        for base, blob in self.mem.items():
            if base <= addr and addr + size <= base + len(blob):
                off = addr - base
                return blob[off : off + size]
        raise KeyError(f"Unmapped mock read {addr:#x}+{size}")


class _MockAudioQMP:
    def __init__(self, qt: _MockAudioQTest, desc_addr: int) -> None:
        self.qt = qt
        self.desc_addr = desc_addr
        self.tx_buf = b""
        self.clocked = 0
        self.total = 0
        self.active = False
        self.last_tx = b""
        self.clocks: list[str] = []

    def stop(self) -> None:
        return None

    def cont(self) -> None:
        return None

    def qom_get_json(self, path: str, prop: str) -> list[dict]:
        assert path == "/machine" and prop == "serial-state"
        queued = min(64, max(0, self.total - self.clocked)) if self.active else 0
        return [{}, {}, {"pio_active": self.active, "pio_word_bits": 16, "tx_queued": queued, "rx_queued": 0, "clocked": self.clocked}]

    def qom_set(self, path: str, prop: str, val: str) -> None:
        assert path == "/machine" and prop == "serial-clock" and val.startswith("2:")
        self.clocks.append(val)
        n = (len(val) - 2) // 4
        self.last_tx = self.tx_buf[2 * self.clocked : 2 * (self.clocked + n)]
        self.clocked += n
        if self.clocked >= self.total:
            self.active = False

    def qom_get(self, path: str, prop: str) -> str:
        assert path == "/machine" and prop == "serial-last-tx"
        return self.last_tx.hex()


class _MockAudioSess:
    def __init__(self, obj_base: int = 0xA02808780) -> None:
        self.mem: dict[int, bytes] = {}
        self.qt = _MockAudioQTest(self.mem)
        self.desc_addr = obj_base + 2 * 0x68
        self.qmp = _MockAudioQMP(self.qt, self.desc_addr)

    def stderr_unknown_lines(self) -> list[str]:
        return []

    def queue_transfer(self, tx_words: list[int], *, rx_ptr: int = 0, rx_total: int = 0) -> None:
        tx_ptr = 0xA10000000
        tx_bytes = struct.pack("<" + "H" * len(tx_words), *tx_words)
        desc = bytearray(0x68)
        struct.pack_into("<I", desc, 8, 2)
        struct.pack_into("<QI", desc, 0x20, tx_ptr, len(tx_words))
        struct.pack_into("<QI", desc, 0x30, rx_ptr, rx_total)
        self.mem[self.desc_addr] = bytes(desc)
        self.mem[tx_ptr] = tx_bytes
        self.qmp.tx_buf = tx_bytes
        self.qmp.clocked = 0
        self.qmp.total = len(tx_words)
        self.qmp.active = True

    def drain(self, peer: AudioSerialPeer) -> None:
        while self.qmp.active:
            ch2 = self.qmp.qom_get_json("/machine", "serial-state")[2]
            assert peer.clock_if_ready(ch2, resume=True)


def test_audio_serial_peer_reg_rw_and_burst_dsp() -> None:
    sess = _MockAudioSess()
    peer = AudioSerialPeer(sess)  # type: ignore[arg-type]

    # 1. 16-bit register write: addr=0x415, val=0x1234
    sess.queue_transfer([0x0000, 0x0415])
    sess.drain(peer)
    sess.queue_transfer([0x0000, 0x1234])
    sess.drain(peer)
    assert peer.register_writes == 1
    assert peer.reg_map[0x415] == 0x1234

    # 2. 16-bit register read: addr=0x415 -> expects "2:00003412"
    sess.queue_transfer([0x8000, 0x0415])
    sess.drain(peer)
    sess.queue_transfer([0x8000, 0xFFFF], rx_ptr=0xA20000000, rx_total=2)
    sess.drain(peer)
    assert peer.register_reads == 1
    assert sess.qmp.clocks[-1] == "2:00003412"

    # 3. 1374-word DSP program burst write at addr=0x80000 (22 chunks of up to 64 words)
    sess.queue_transfer([0x0008, 0x0000])
    sess.drain(peer)
    sess.queue_transfer([0x0000])
    sess.drain(peer)
    burst = [(i * 13 + 7) & 0xFFFF for i in range(1374)]
    sess.queue_transfer(burst)
    sess.drain(peer)
    assert peer.program_writes == 687
    assert peer.program_bursts == 1
    assert peer.phase == 0
    assert peer.fault == ""

    # 4. Invalid packet in phase 0 raises RuntimeError and sets fault
    sess.queue_transfer([0x0001, 0x0002, 0x0003])
    with pytest.raises(RuntimeError, match="unexpected packet"):
        sess.drain(peer)
    assert peer.fault != ""


def _make_exfat_entry_set(
    name: str,
    *,
    is_dir: bool,
    first_cluster: int,
    data_length: int,
    valid_length: int | None = None,
    no_fat_chain: bool = False,
    deleted: bool = False,
) -> bytes:
    """Build 0x85 + 0xC0 + 0xC1... exFAT directory entry set."""
    utf16 = name.encode("utf-16-le")
    name_chunks = [utf16[i : i + 30] for i in range(0, len(utf16), 30)] or [b""]
    sec_count = 1 + len(name_chunks)
    if valid_length is None:
        valid_length = data_length

    file_ent = bytearray(32)
    file_ent[0] = 0x05 if deleted else 0x85
    file_ent[1] = sec_count
    struct.pack_into("<H", file_ent, 4, 0x0010 if is_dir else 0x0020)

    stream_ent = bytearray(32)
    stream_ent[0] = 0x40 if deleted else 0xC0
    stream_ent[1] = 0x01 | (0x02 if no_fat_chain else 0x00)
    stream_ent[3] = len(name)
    struct.pack_into("<Q", stream_ent, 8, valid_length)
    struct.pack_into("<I", stream_ent, 20, first_cluster)
    struct.pack_into("<Q", stream_ent, 24, data_length)

    out = bytearray()
    out.extend(file_ent)
    out.extend(stream_ent)
    for chunk in name_chunks:
        name_ent = bytearray(32)
        name_ent[0] = 0x41 if deleted else 0xC1
        name_ent[2 : 2 + len(chunk)] = chunk
        out.extend(name_ent)
    return bytes(out)


def _build_synthetic_exfat_image(card_path: Path) -> tuple[int, dict[str, bytes]]:
    """Create a tiny valid exFAT partition inside a sparse card file for unit testing."""
    part_off = 4096
    bps = 512
    spc = 8
    cluster_size = bps * spc  # 4096
    fat_offset_sec = 24
    fat_len_sec = 8
    heap_offset_sec = 32
    cluster_count = 32
    root_cluster = 2

    img = bytearray(part_off + (heap_offset_sec + cluster_count * spc) * bps)
    boot = bytearray(bps)
    boot[3:11] = b"EXFAT   "
    struct.pack_into("<5I", boot, 80, fat_offset_sec, fat_len_sec, heap_offset_sec, cluster_count, root_cluster)
    boot[108] = 9
    boot[109] = 3
    boot[510:512] = b"\x55\xAA"
    img[part_off : part_off + bps] = boot

    fat_base = part_off + fat_offset_sec * bps
    heap_base = part_off + heap_offset_sec * bps

    def put_fat(cluster: int, nxt: int) -> None:
        struct.pack_into("<I", img, fat_base + cluster * 4, nxt)

    def put_cluster(cluster: int, data: bytes) -> None:
        off = heap_base + (cluster - 2) * cluster_size
        img[off : off + len(data)] = data[:cluster_size]

    # File 1: contiguous .R3D spanning 2 clusters (clusters 5, 6), 5000 bytes
    red2_hdr = bytearray(64)
    struct.pack_into(">I4s", red2_hdr, 0, 5000, b"RED2")
    red2_hdr[8] = 1
    struct.pack_into(">II", red2_hdr, 24, 6060, 3410)
    r3d_payload = bytes(red2_hdr) + b"\xAB" * (5000 - len(red2_hdr))

    # File 2: non-contiguous FAT-chained .MP4 (cluster 9 -> cluster 7), ISOBMFF + tkhd + NRMT
    tkhd_body = bytearray(92)
    struct.pack_into(">II", tkhd_body, 76, 1920 << 16, 1080 << 16)
    tkhd_box = struct.pack(">I4s", 8 + len(tkhd_body), b"tkhd") + bytes(tkhd_body)
    trak_box = struct.pack(">I4s", 8 + len(tkhd_box), b"trak") + tkhd_box
    moov_box = struct.pack(">I4s", 8 + len(trak_box), b"moov") + trak_box
    ftyp_box = struct.pack(">I4s", 20, b"ftyp") + b"mp42" + b"\x00" * 8
    nrmt_box = struct.pack(">I4s", 16, b"NRMT") + b"\x00" * 8
    mp4_payload = ftyp_box + moov_box + nrmt_box + b"\xCD" * (4500 - len(ftyp_box) - len(moov_box) - len(nrmt_box))

    # File 3: tail zero-filled file where valid_data_length (10) < data_length (32) at cluster 10
    tail_written = b"0123456789"
    tail_expected = tail_written + b"\x00" * 22

    # Directories: root (cluster 2) -> DCIM (cluster 3) -> 100NCZ_R (cluster 4)
    root_dir = _make_exfat_entry_set("DCIM", is_dir=True, first_cluster=3, data_length=cluster_size, no_fat_chain=True)
    dcim_dir = _make_exfat_entry_set("100NCZ_R", is_dir=True, first_cluster=4, data_length=cluster_size, no_fat_chain=True)
    sub_dir = (
        _make_exfat_entry_set("DELETED.R3D", is_dir=False, first_cluster=11, data_length=128, no_fat_chain=True, deleted=True)
        + _make_exfat_entry_set("CLIP0001.R3D", is_dir=False, first_cluster=5, data_length=len(r3d_payload), no_fat_chain=True)
        + _make_exfat_entry_set("CLIP0001.MP4", is_dir=False, first_cluster=9, data_length=len(mp4_payload), no_fat_chain=False)
        + _make_exfat_entry_set(
            "TAILZERO.BIN",
            is_dir=False,
            first_cluster=10,
            data_length=len(tail_expected),
            valid_length=len(tail_written),
            no_fat_chain=True,
        )
    )

    put_fat(2, 0xFFFFFFFF)
    put_cluster(2, root_dir)
    put_cluster(3, dcim_dir)
    put_cluster(4, sub_dir)
    put_cluster(5, r3d_payload[:cluster_size])
    put_cluster(6, r3d_payload[cluster_size:])
    put_fat(9, 7)
    put_fat(7, 0xFFFFFFFF)
    put_cluster(9, mp4_payload[:cluster_size])
    put_cluster(7, mp4_payload[cluster_size:])
    put_cluster(10, tail_written)

    card_path.write_bytes(img)
    expected = {
        "DCIM/100NCZ_R/CLIP0001.R3D": r3d_payload,
        "DCIM/100NCZ_R/CLIP0001.MP4": mp4_payload,
        "DCIM/100NCZ_R/TAILZERO.BIN": tail_expected,
    }
    return part_off, expected


def test_walk_exfat_partition_files_contiguous_chained_and_r3d(tmp_path: Path) -> None:
    card_path = tmp_path / "card.raw"
    part_off, expected = _build_synthetic_exfat_image(card_path)

    files = walk_exfat_partition_files(card_path, partition_offset=part_off)
    by_path = {f["path"]: f for f in files}
    assert sorted(by_path) == sorted(expected)

    for rel, raw in expected.items():
        assert by_path[rel]["bytes"] == len(raw)
        assert by_path[rel]["sha256"] == hashlib.sha256(raw).hexdigest()

    r3d_meta = by_path["DCIM/100NCZ_R/CLIP0001.R3D"]["container_meta"]
    assert r3d_meta["container"] == "red_atom_stream"
    assert r3d_meta["atoms"][0]["tag"] == "RED2"
    assert {"off": "0x18", "val": 6060} in r3d_meta["atoms"][0]["candidate_dims_be32"]
    assert {"off": "0x1c", "val": 3410} in r3d_meta["atoms"][0]["candidate_dims_be32"]

    mp4_meta = by_path["DCIM/100NCZ_R/CLIP0001.MP4"]["container_meta"]
    assert mp4_meta["tracks"] == [{"tkhd_width": 1920, "tkhd_height": 1080}]
    assert mp4_meta["vendor_boxes"] == [{"type": "NRMT", "size": 16}]
    assert by_path["DCIM/100NCZ_R/TAILZERO.BIN"]["valid_bytes"] == 10


def test_inspect_exfat_card_files_uses_losetup_and_never_mounts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    card_path = tmp_path / "card.raw"
    part_off, _expected = _build_synthetic_exfat_image(card_path)
    calls: list[list[str]] = []

    def fake_run(cmd: list[str], **_kwargs):
        calls.append(list(cmd))
        assert "mount" not in cmd and "umount" not in cmd
        if "losetup" in cmd and "--show" in cmd:
            return subprocess.CompletedProcess(cmd, 0, stdout="/dev/loop99\n", stderr="")
        if "fsck.exfat" in cmd:
            return subprocess.CompletedProcess(cmd, 0, stdout="clean: 2 directories, 3 files\n", stderr="")
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr("tools.zr_video_fixtures.subprocess.run", fake_run)
    res = inspect_exfat_card_files(card_path, tmp_path, partition_offset=part_off)
    assert res["fsck_ok"] is True
    assert res["fsck_rc"] == 0
    assert res["file_count"] == 3
    assert [c[1] for c in calls] == ["losetup", "fsck.exfat", "losetup"]


def test_parse_r3d_isobmff_nrmt_margins_and_crop_area(tmp_path: Path) -> None:
    from tools.zr_video_fixtures import _parse_r3d_metadata

    for coded_h, active_h in ((3410, 3402), (4040, 4032)):
        ftyp = struct.pack(">I4s", 20, b"ftyp") + b"mp42" + b"\x00" * 8
        tkhd_body = bytearray(92)
        struct.pack_into(">II", tkhd_body, 76, 6060 << 16, coded_h << 16)
        tkhd = struct.pack(">I4s", 8 + len(tkhd_body), b"tkhd") + bytes(tkhd_body)

        nr3d = bytearray(86)
        struct.pack_into(">I4s", nr3d, 0, len(nr3d), b"NR3D")
        struct.pack_into(">HH", nr3d, 32, 6060, coded_h)
        stsd_body = b"\x00" * 8 + bytes(nr3d)
        stsd = struct.pack(">I4s", 8 + len(stsd_body), b"stsd") + stsd_body

        nrmt_margin = struct.pack(">I4sI5B", 17, b"NRMT", 0x101, 0, 6, 6, 4, 4)
        crop_tlv = struct.pack("<HHI4H", 0x0045, 3, 4, 6, 4, 6048, active_h)
        ncdt_inner = nrmt_margin + crop_tlv
        ncdt = struct.pack(">I4s", 8 + len(ncdt_inner), b"NCDT") + ncdt_inner
        udta = struct.pack(">I4s", 8 + len(ncdt), b"udta") + ncdt
        trak = struct.pack(">I4s", 8 + len(tkhd) + len(stsd), b"trak") + tkhd + stsd
        moov = struct.pack(">I4s", 8 + len(trak) + len(udta), b"moov") + trak + udta
        mdat = struct.pack(">I4s", 16, b"mdat") + b"\x00" * 8

        p = tmp_path / f"clip_{coded_h}.R3D"
        p.write_bytes(ftyp + moov + mdat)
        meta = _parse_r3d_metadata(p)
        assert meta["container"] == "isobmff"
        iso = meta["isobmff"]
        assert iso["tracks"] == [{"tkhd_width": 6060, "tkhd_height": coded_h}]
        assert iso["sample_entries"] == [{"format": "NR3D", "width": 6060, "height": coded_h}]
        assert iso["nrmt_margins"] == {"left": 6, "top": 4, "right": 6, "bottom": 4}
        assert iso["nrmt_crop_area"] == {"left": 6, "top": 4, "width": 6048, "height": active_h}
        assert iso["active_dimensions"] == {"width": 6048, "height": active_h, "source": "nrmt_crop_area"}
