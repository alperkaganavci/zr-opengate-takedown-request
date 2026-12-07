#!/usr/bin/env python3
"""Clean-room video-pipeline fixtures, synthetic NZ9RAW1 CMOS generator, and empty exFAT card builder.

Pure Python stdlib module. Keeps `zr-sd-empty-fixture=on`, writes zero firmware files to any
virtual card, and never touches USB or camera hardware.
"""
from __future__ import annotations

from array import array
import errno
import hashlib
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
from typing import Any

RE_IMPORTS_ROOT = REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.zr_qemu_session import ZR_BASE_FIXTURES, QemuSession  # noqa: E402

VIDEO_ROM_IDS: tuple[int, ...] = (0x09, 0x0C, 0x13, 0x43, 0x50, 0x56, 0x5A, 0x62, 0x64)

VIDEO_PRE_BOOT_QOM: list[tuple[str, Any]] = [
    ("serial5-audio-config-model", True),
    ("serial5-audio-sample-input", "0:0:0:0:0"),
    ("serial5-audio-sample-input", "1:0:0:0:0"),
    ("serial5-audio-sample-input", "2:0:0:0:0"),
    ("serial5-audio-sample-input", "3:0:0:0:0"),
    ("serial5-audio-sample-input", "4:0:0:0:0"),
]

_COLOR_BARS: tuple[tuple[int, int, int], ...] = (
    (1, 1, 1),
    (1, 1, 0),
    (0, 1, 1),
    (0, 1, 0),
    (1, 0, 1),
    (1, 0, 0),
    (0, 0, 1),
    (0, 0, 0),
)


def create_synthetic_cmos(
    path: Path, width: int = 6064, height: int = 4040, bits: int = 14
) -> dict[str, Any]:
    """Generate a synthetic linear RGGB color-bar NZ9RAW1 frame in pure Python stdlib."""
    if width <= 0 or height <= 0 or width % 2 or height % 2:
        raise ValueError("Even positive width and height required")
    if bits not in (12, 14):
        raise ValueError("bits must be 12 or 14")

    path.parent.mkdir(parents=True, exist_ok=True)
    white = (1 << bits) - 1
    header = struct.pack("<8s6I", b"NZ9RAW1\0", width, height, bits, 0, 0, white)

    even_mask = [0] * width
    odd_mask = [0] * width
    for x in range(width):
        bar = _COLOR_BARS[(x * 8) // width]
        even_mask[x] = bar[0] if (x & 1) == 0 else bar[1]
        odd_mask[x] = bar[1] if (x & 1) == 0 else bar[2]

    need_swap = sys.byteorder == "big"
    with path.open("wb") as fp:
        fp.write(header)
        for y in range(height):
            lum = 0.25 if height == 1 else (0.25 + 0.75 * y / (height - 1))
            lin = lum / 12.92 if lum <= 0.04045 else ((lum + 0.055) / 1.055) ** 2.4
            val = min(white, max(0, int(round(lin * white))))
            mask = even_mask if (y & 1) == 0 else odd_mask
            row = array("H", (val if bit else 0 for bit in mask))
            if need_swap:
                row.byteswap()
            fp.write(row.tobytes())

    return {
        "path": str(path),
        "bytes": path.stat().st_size,
        "width": width,
        "height": height,
        "bits": bits,
        "white": white,
    }


def _iter_sparse_extents(fd: int, total_len: int):
    pos = 0
    while pos < total_len:
        try:
            start = os.lseek(fd, pos, os.SEEK_DATA)
        except OSError as exc:
            if exc.errno == errno.ENXIO:
                return
            raise
        end = min(total_len, os.lseek(fd, start, os.SEEK_HOLE))
        yield start, end
        pos = end


def _exfat_boot_checksum(region: bytes) -> int:
    checksum = 0
    for i, val in enumerate(region):
        if i not in (106, 107, 112):
            checksum = (((checksum >> 1) | ((checksum & 1) << 31)) + val) & 0xFFFFFFFF
    return checksum


def create_empty_exfat_nvme_card(path: Path, size_mib: int = 8192) -> dict[str, Any]:
    """Create a sparse MBR+exFAT empty recording card image with zero firmware files."""
    if size_mib < 512 or size_mib > 65536:
        raise ValueError(f"Card capacity out of range 512..65536 MiB: {size_mib}")

    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        path.unlink()
    partition = path.with_name(path.stem + "-initial-volume.raw")
    if partition.exists():
        partition.unlink()

    offset = 1024 * 1024
    total_size = size_mib * 1024 * 1024
    part_len = total_size - offset

    try:
        with path.open("wb") as fp:
            fp.truncate(total_size)
        with partition.open("wb") as fp:
            fp.truncate(part_len)

        subprocess.run(
            ["mkfs.exfat", "-L", "ZROGTEST", "-c", "128K", str(partition)],
            check=True,
            text=True,
            capture_output=True,
        )

        with partition.open("r+b") as fp:
            for boot_sec in (0, 12):
                fp.seek(boot_sec * 512)
                region = bytearray(fp.read(11 * 512))
                if region[3:11] != b"EXFAT   " or region[108] != 9:
                    raise ValueError("Expected 512-byte exFAT boot region")
                struct.pack_into("<Q", region, 64, offset // 512)
                chk = _exfat_boot_checksum(bytes(region))
                fp.seek(boot_sec * 512)
                fp.write(region)
                fp.write(struct.pack("<I", chk) * 128)

        subprocess.run(
            ["fsck.exfat", "-n", str(partition)],
            check=True,
            text=True,
            capture_output=True,
        )

        mbr = bytearray(512)
        struct.pack_into(
            "<B3sB3sII",
            mbr,
            446,
            0,
            b"\x20\x21\x00",
            0x07,
            b"\xFE\xFF\xFF",
            offset // 512,
            part_len // 512,
        )
        mbr[510:512] = b"\x55\xAA"

        with partition.open("rb") as src, path.open("r+b") as dst:
            dst.write(mbr)
            for start, end in _iter_sparse_extents(src.fileno(), part_len):
                pos = start
                while pos < end:
                    chunk = min(1024 * 1024, end - pos)
                    src.seek(pos)
                    data = src.read(chunk)
                    dst.seek(offset + pos)
                    dst.write(data)
                    pos += len(data)
            dst.flush()
    finally:
        if partition.exists():
            partition.unlink()

    return {
        "path": str(path),
        "bytes": total_size,
        "size_mib": size_mib,
        "fsck_ok": True,
        "firmware_files": 0,
    }


def build_video_base_fixtures() -> str:
    """Return base machine properties including `pcie-empty-fixture=on` and `zr-sd-empty-fixture=on`."""
    return ZR_BASE_FIXTURES


# Models that the plain recording recipe does not use. Recipe "b61" keeps them, recipe
# "upstream" drops them. Each name is a complete `name=on` property as written below.
_RECIPE_OPTIONAL_MODELS: frozenset[str] = frozenset(
    {
        "event1508-programmed-clock-model=on",
        "video-raw-he-codec-model=on",
        "video-raw-queued-input-model=on",
        "engine1543-retained-start-model=on",
    }
)


def build_video_extra_props(
    raw_path: Path, serial_objects_va: int = 0xA02808780, *, recipe: str = "b61"
) -> str:
    """Build full capture/video/DSP/Wave5/NVMe machine property string for `nikon-zr-lab`.

    `recipe` selects the model set: "b61" enables every model, "upstream" drops the
    optional models in `_RECIPE_OPTIONAL_MODELS`.
    """
    if recipe not in ("b61", "upstream"):
        raise ValueError(f"Unknown video fixture recipe: {recipe!r}")
    parts = [
        f"serial8-write-clock-peer=8:{serial_objects_va + 8 * 0x68:x}:262144",
        "zr-secondary-resample-model=on",
        "config150d-model=on",
        "engine150d-control-model=on",
        "engine150d-readback-input=0:0:0:0:0",
        "event1508-group-model=on",
        "event1508-command-model=on",
        "stream154c-stop-model=on",
        "event1508-aux-status-input=0:0:0:0:0:0:0:0",
        "event1508-aux-config-model=on",
        "engine150c-bit2-model=on",
        "engine150c-bit6-model=on",
        "zr-primary-bank1-model=on",
        "event1508-aux-model=on",
        "event1508-aux1-model=on",
        "event1508-global0-model=on",
        "event1508-global0-bit10-model=on",
        "event1508-global0-bit26-model=on",
        "event1508-channel-model=on",
        "event1508-timing-model=on",
        "event1508-timing-period-ns=33333333",
        "event1508-global0-paired-boundary=on",
        "event1508-stop-model=on",
        "event1508-secondary-timing-model=on",
        "event1508-front-boundary-model=on",
        "event1508-front-global-end-model=on",
        "event1508-output0-boundary-model=on",
        "event1508-programmed-clock-model=on",
        "image-bank-model=on",
        "engine1543-control-model=on",
        "engine151-control-model=on",
        "raw-pipeline-model=on",
        "statistics-model=on",
        "primary-empty-end-model=on",
        "event1508-front-address-model=on",
        f"statistics-raw={raw_path}",
        "primary19d-config-model=on",
        "primary19bc-config-model=on",
        "primary194-config-model=on",
        "primary194-submit-model=on",
        "primary19bc-submit-model=on",
        "primary19d-submit-model=on",
        "secondary150d-submit-model=on",
        "primary-parameter-control-model=on",
        "task1500-control-model=on",
        "engine152-control-model=on",
        "raw-source-boundary-model=on",
        "raw-pipeline-1514-completion-model=on",
        "raw-pipeline-151c-completion-model=on",
        "raw-pipeline-input-pair-model=on",
        "primary-d980-config-model=on",
        "primary-d980-stream-model=on",
        "primary-d980-single-frame-model=on",
        "primary-d980-source-notify-model=on",
        "primary-d980-prepared-start-model=on",
        "primary-d980-channel-boundary-model=on",
        "primary-capture-direct-stop-model=on",
        "primary-stopped-source-reset-model=on",
        "primary-reset-idle-stop-model=on",
        "engine1543-capture-control-model=on",
        "engine15e2-config-model=on",
        "engine151-capture-pixels-model=on",
        "engine151-average-result-model=on",
        "engine15e2-jpeg-model=on",
        "engine153-config-model=on",
        "primary-metadata14c-input=1",
        "pipeline-aux-zero-input=on",
        "primary19bc-zero-results-input=on",
        "config1524-model=on",
        "config1524-control100-input=0",
        "engine1524-control-model=on",
        "engine1524-mvd-model=on",
        "low-service-ram-model=on",
        "primary-reset-parameter-retention-model=on",
        "primary20-empty-reset-model=on",
        "engine15e2-deferred-input-model=on",
        "engine15e2-limit-disabled-model=on",
        "engine15e2-result474-model=on",
        "engine15e2-preflight-model=on",
        "capture-nv16-pipeline-model=on",
        "engine1542-ram-input-control-model=on",
        "capture-thumbnail-nv16-model=on",
        "low-service-status-input=6",
        "service-controller-model=on",
        "service-controller-status-input=32",
        "service-cluster-inputs=16:0:1",
        "primary-d980-packed14-model=on",
        "engine153-inplace-identity-model=on",
        "engine151-raw-output-model=on",
        "engine152c-config-model=on",
        "engine152c-request-model=on",
        "engine1544-config-model=on",
        "engine1544-neutral-copy-model=on",
        "engine1540-descriptors-model=on",
        "engine1540-parameters-model=on",
        "engine1540-control-model=on",
        "engine1540-frame-pass-model=on",
        "primary-preview-reset-model=on",
        "engine153-alternate-bank-model=on",
        "capture-stream-rearm-model=on",
        "engine1540-alternate-bank-model=on",
        "engine15e2-alternate-bank-model=on",
        "primary-d980-live-single-model=on",
        "yuvcmp-config-model=on",
        "yuvcmp-channels-model=on",
        "pcie-link-diagnostic-mask=4",
        "pcie-dbi-model=on",
        "pcie-ram-dma-input=on",
        "pcie-image-ram-dma-input=on",
        "pcie-intx-model=on",
        "engine1543-video-control-model=on",
        "engine1543-retained-start-model=on",
        "engine151-video-stream-model=on",
        "video-secondary-isp-model=on",
        "video-source-ram-model=on",
        "video-main-output-model=on",
        "video-preview-ram-model=on",
        "video-secondary-sensor-model=on",
        "video-secondary-source-end-model=on",
        "video-receiver-before-supplier-model=on",
        "video-primary-boundaries-model=on",
        "video-raw-receiver-banks-model=on",
        "video-raw-packet-ring-model=on",
        "video-primary-input-boundary-model=on",
        "engine151-active-program-model=on",
        "video-peripheral-control-model=on",
        "engine152c-stream-receiver-model=on",
        "video-raw-transport-model=on",
        "video-raw-he-codec-model=on",
        "video-raw-queued-input-model=on",
        "video-secondary-parallel-model=on",
        "task1500-global-pulse-model=on",
        "serial5-audio-idle-drain-model=on",
        "video-forced-stop-model=on",
        "video-backend-drain-model=on",
        "backend-program-epoch-model=on",
        "video-nr-reset-model=on",
        "video-initial-reset-model=on",
        "video-processing-config-model=on",
        "dsp-boot-mailbox-model=on",
        "dsp-ram-aperture-fixture=on",
        "dsp-session-init-model=on",
        "dsp-motion-functional-model=on",
        "dsp-correction-init-model=on",
        "wave5-vpu-model=on",
        "wave5-host-codec-diagnostic=on",
        "wave5-irq=120",
    ]
    if recipe == "upstream":
        parts = [p for p in parts if p not in _RECIPE_OPTIONAL_MODELS]
    return ",".join(parts)


class AudioPcmFeeder:
    """Virtual-time stereo zero-PCM feeder on QEMU `serial5-pcm-state` / `serial5-pcm-input`."""

    def __init__(
        self,
        sess: QemuSession,
        rates: dict[int, int] | None = None,
        *,
        max_blocks: int = 8192,
    ) -> None:
        self.sess = sess
        self.rates: dict[int, int] = dict(rates if rates is not None else {0: 48000, 1: 96000})
        self.max_blocks = max_blocks
        self.pending: dict[int, tuple[tuple[int, int, int, int, int], float]] = {}
        self.next_poll: float = 0.0
        self.blocks: int = 0
        self.bytes: int = 0
        self.stale_retries: int = 0
        self.history: list[dict[str, Any]] = []

    def tick(self, virtual_seconds: float | None = None) -> int:
        """Poll `serial5-pcm-state` every >=2 ms virtual time and submit ready zero-PCM blocks."""
        assert self.sess.qmp is not None
        now = float(self.sess.virtual_ns()) / 1e9 if virtual_seconds is None else float(virtual_seconds)
        if now < self.next_poll:
            return 0
        self.next_poll = now + 0.002

        state = self.sess.qmp.qom_get_json("/machine", "serial5-pcm-state")
        submitted = 0
        for row in state.get("channels", ()):
            ch = int(row["channel"])
            if ch not in self.rates:
                continue
            if not row.get("ready"):
                self.pending.pop(ch, None)
                continue
            phase = int(row["phase"])
            local = int(row["local"])
            words = int(row["words"])
            blocks_cnt = int(row["blocks"])
            dma_ch = int(row["dma_channel"])
            token = (phase, local, words, blocks_cnt, dma_ch)
            prev = self.pending.get(ch)
            if prev is None or prev[0] != token:
                duration = float(words) / float(2 * self.rates[ch])
                self.pending[ch] = (token, now + duration)
                continue
            if now < prev[1]:
                continue
            if self.blocks >= self.max_blocks:
                raise RuntimeError(f"AudioPcmFeeder max_blocks ({self.max_blocks}) reached")
            val = f"{ch}:{phase}:{local:x}:{words:x}:0:0"
            try:
                self.sess.qmp.qom_set("/machine", "serial5-pcm-input", val)
            except RuntimeError as exc:
                if "PCM input does not match" not in str(exc):
                    raise
                self.stale_retries += 1
                self.pending.pop(ch, None)
                continue
            self.blocks += 1
            self.bytes += words * 4
            submitted += 1
            if len(self.history) < 64:
                self.history.append(
                    {
                        "channel": ch,
                        "phase": phase,
                        "local": local,
                        "words": words,
                        "virtual_seconds": round(now, 6),
                    }
                )
            self.pending.pop(ch, None)
        return submitted

    def summary(self) -> dict[str, Any]:
        return {
            "rates": self.rates,
            "blocks": self.blocks,
            "bytes": self.bytes,
            "stale_retries": self.stale_retries,
            "history_sample": self.history[:16],
        }


class ShutterGpioMirror:
    """Mirror MCU key-body shutter contacts (`body[7]` HALF, `body[8]` FULL) onto `capture-gpio-input`."""

    def __init__(self) -> None:
        self.last_levels: int = 0
        self.events: list[dict[str, Any]] = []

    def sync_from_key_body(self, sess: QemuSession, body: bytes) -> int:
        assert sess.qmp is not None
        if len(body) < 9:
            raise ValueError(f"Key body too short for shutter mirror: {len(body)}")
        levels = (int(body[7]) & 1) | ((int(body[8]) & 1) << 1)
        if levels != self.last_levels:
            sess.qmp.qom_set("/machine", "capture-gpio-input", str(levels))
            self.last_levels = levels
            self.events.append({"levels": levels, "virtual_ns": sess.virtual_ns()})
        return levels


def _scan_nikon_raw_box_payload(blob: bytes, info: dict[str, Any]) -> None:
    """Scan bounded ISOBMFF metadata bytes for Nikon `NRMT` margin records and `CropArea` (0x0045)."""
    n = len(blob)
    if "nrmt_margins" not in info:
        pos = 0
        while True:
            idx = blob.find(b"NRMT", pos)
            if idx < 0:
                break
            if idx >= 4 and idx + 13 <= n:
                rec_len = struct.unpack_from(">I", blob, idx - 4)[0]
                if rec_len == 17 and blob[idx + 8] == 0:
                    left, right, top, bottom = blob[idx + 9 : idx + 13]
                    if min(left, right, top, bottom) > 0 and max(left, right, top, bottom) <= 64:
                        info["nrmt_margins"] = {
                            "left": left,
                            "top": top,
                            "right": right,
                            "bottom": bottom,
                        }
                        break
            pos = idx + 4

    if "nrmt_crop_area" not in info:
        pat = struct.pack("<HHI", 0x0045, 3, 4)
        pos = 0
        while True:
            idx = blob.find(pat, pos)
            if idx < 0 or idx + 16 > n:
                break
            cx, cy, cw, ch = struct.unpack_from("<4H", blob, idx + 8)
            if 1000 <= cw <= 10000 and 1000 <= ch <= 10000 and cx <= 256 and cy <= 256:
                info["nrmt_crop_area"] = {
                    "left": cx,
                    "top": cy,
                    "width": cw,
                    "height": ch,
                }
                break
            pos = idx + 2


def _parse_isobmff_stream(fp: Any, size: int) -> dict[str, Any]:
    """Parse structural ISOBMFF boxes (`ftyp`, `moov`/`tkhd`, `stsd`, `NRMT`/`NCTG`) without raw dumps."""
    info: dict[str, Any] = {"top_boxes": [], "tracks": []}

    def _walk_boxes(start: int, end: int, depth: int = 0) -> list[dict[str, Any]]:
        boxes: list[dict[str, Any]] = []
        pos = start
        while pos + 8 <= end:
            fp.seek(pos)
            hdr = fp.read(8)
            if len(hdr) < 8:
                break
            bsize, btype_raw = struct.unpack(">I4s", hdr)
            btype = btype_raw.decode("latin1", errors="replace")
            hdr_len = 8
            if bsize == 1 and pos + 16 <= end:
                ext = fp.read(8)
                if len(ext) < 8:
                    break
                bsize = struct.unpack(">Q", ext)[0]
                hdr_len = 16
            elif bsize == 0:
                bsize = end - pos
            if bsize < hdr_len or pos + bsize > end:
                break
            box_end = pos + bsize
            entry: dict[str, Any] = {"type": btype, "size": bsize}
            if depth == 0:
                info["top_boxes"].append({"type": btype, "size": bsize})
            if btype in ("NRMT", "NCTG"):
                info.setdefault("vendor_boxes", []).append({"type": btype, "size": bsize})
            if btype == "ftyp" and bsize >= 16:
                fp.seek(pos + hdr_len)
                brand = fp.read(min(16, bsize - hdr_len))
                entry["major_brand"] = brand[:4].decode("latin1", errors="replace")
            elif btype == "tkhd" and bsize >= hdr_len + 84:
                fp.seek(pos + hdr_len)
                tkhd_data = fp.read(bsize - hdr_len)
                ver = tkhd_data[0]
                w_off = 76 if ver == 0 else 88
                if len(tkhd_data) >= w_off + 8:
                    w_fp, h_fp = struct.unpack_from(">II", tkhd_data, w_off)
                    info["tracks"].append(
                        {"tkhd_width": w_fp >> 16, "tkhd_height": h_fp >> 16}
                    )
            elif btype in ("clef", "prof", "enof") and bsize >= hdr_len + 12:
                fp.seek(pos + hdr_len + 4)
                w_fp, h_fp = struct.unpack(">II", fp.read(8))
                info.setdefault("tapt_boxes", {})[btype] = {
                    "width": w_fp >> 16,
                    "height": h_fp >> 16,
                }
            elif btype == "pasp" and bsize >= hdr_len + 8:
                fp.seek(pos + hdr_len)
                h_sp, v_sp = struct.unpack(">II", fp.read(8))
                info["pasp"] = {"h_spacing": h_sp, "v_spacing": v_sp}
            elif btype == "stsd" and bsize >= hdr_len + 16:
                fp.seek(pos + hdr_len + 8)
                sample_hdr = fp.read(min(96, bsize - hdr_len - 8))
                if len(sample_hdr) >= 40:
                    entry_size = struct.unpack_from(">I", sample_hdr, 0)[0]
                    fmt = sample_hdr[4:8].decode("latin1", errors="replace")
                    w, h = struct.unpack_from(">HH", sample_hdr, 32)
                    info.setdefault("sample_entries", []).append(
                        {"format": fmt, "width": w, "height": h}
                    )
                    entry_start = pos + hdr_len + 8
                    child_start = entry_start + 86
                    child_end = min(box_end, entry_start + entry_size)
                    if entry_size > 86 and child_start + 8 <= child_end:
                        entry["children"] = _walk_boxes(child_start, child_end, depth + 1)
            elif btype in ("moov", "trak", "mdia", "minf", "stbl", "udta", "meta", "NCDT", "tapt"):
                if btype == "moov" and (bsize - hdr_len) <= 2 * 1024 * 1024:
                    fp.seek(pos + hdr_len)
                    _scan_nikon_raw_box_payload(fp.read(bsize - hdr_len), info)
                sub_off = pos + hdr_len + (4 if btype == "meta" else 0)
                if sub_off < box_end:
                    entry["children"] = _walk_boxes(sub_off, box_end, depth + 1)
            elif btype == "mdat":
                scan_len = min(16384, bsize - hdr_len)
                if scan_len > 16:
                    fp.seek(pos + hdr_len)
                    _scan_nikon_raw_box_payload(fp.read(scan_len), info)
            boxes.append(entry)
            pos = box_end
            if len(boxes) >= 64:
                break
        return boxes

    _walk_boxes(0, size, 0)
    if "nrmt_crop_area" in info:
        ca = info["nrmt_crop_area"]
        info["active_dimensions"] = {
            "width": ca["width"],
            "height": ca["height"],
            "source": "nrmt_crop_area",
        }
    elif "nrmt_margins" in info and info["tracks"]:
        m = info["nrmt_margins"]
        t0 = info["tracks"][0]
        aw = int(t0["tkhd_width"]) - int(m["left"]) - int(m["right"])
        ah = int(t0["tkhd_height"]) - int(m["top"]) - int(m["bottom"])
        if aw > 0 and ah > 0:
            info["active_dimensions"] = {
                "width": aw,
                "height": ah,
                "source": "tkhd_minus_nrmt_margins",
            }
    return info


def _parse_isobmff_metadata(path: Path) -> dict[str, Any]:
    """Parse structural ISOBMFF boxes (`ftyp`, `moov`/`tkhd`, `stsd`, `NRMT`/`NCTG`) without raw dumps."""
    size = path.stat().st_size
    with path.open("rb") as fp:
        return _parse_isobmff_stream(fp, size)


def _parse_r3d_stream(fp: Any, fsize: int) -> dict[str, Any]:
    """Inspect structural RED R3D header/atom tags and geometry words (no raw calibration output)."""
    info: dict[str, Any] = {}
    fp.seek(0)
    head = fp.read(min(256, fsize))
    if len(head) >= 8:
        atom_size, tag = struct.unpack_from(">I4s", head, 0)
        info["first_atom_size"] = atom_size
        info["first_tag"] = tag.decode("latin1", errors="replace")
    if head[:4] == b"\x00\x00\x00\x08ftyp" or head[4:8] == b"ftyp":
        info["container"] = "isobmff"
        info["isobmff"] = _parse_isobmff_stream(fp, fsize)
    else:
        info["container"] = "red_atom_stream"
        # Walk up to 32 RED1/RED2 big-endian atoms (`<size:4><tag:4>`)
        atoms: list[dict[str, Any]] = []
        pos = 0
        while pos + 8 <= fsize and len(atoms) < 32:
            fp.seek(pos)
            hdr = fp.read(16)
            if len(hdr) < 8:
                break
            asize, atag = struct.unpack_from(">I4s", hdr, 0)
            tag_str = atag.decode("latin1", errors="replace")
            if asize < 8 or pos + asize > fsize:
                break
            rec: dict[str, Any] = {"tag": tag_str, "size": asize}
            if tag_str in ("RED1", "RED2", "RDVO") and len(hdr) >= 16:
                rec["version"] = hdr[8]
                if tag_str in ("RED1", "RED2") and pos + 48 <= fsize:
                    fp.seek(pos)
                    rbuf = fp.read(min(256, fsize - pos))
                    # Record 16-bit/32-bit candidate dimensions safely if within sensor range
                    dims_be32 = [
                        {"off": hex(o), "val": v}
                        for o in range(16, len(rbuf) - 3, 4)
                        if 1000 <= (v := struct.unpack_from(">I", rbuf, o)[0]) <= 10000
                    ]
                    dims_be16 = [
                        {"off": hex(o), "val": v}
                        for o in range(16, len(rbuf) - 1, 2)
                        if 1000 <= (v := struct.unpack_from(">H", rbuf, o)[0]) <= 10000
                    ]
                    if dims_be32:
                        rec["candidate_dims_be32"] = dims_be32[:12]
                    if dims_be16:
                        rec["candidate_dims_be16"] = dims_be16[:16]
            atoms.append(rec)
            pos += asize
        info["atoms"] = atoms
    return info


def _parse_r3d_metadata(path: Path) -> dict[str, Any]:
    """Inspect structural RED R3D header/atom tags and geometry words (no raw calibration output)."""
    fsize = path.stat().st_size
    with path.open("rb") as fp:
        return _parse_r3d_stream(fp, fsize)


class _ExFatStream:
    """Clean-room read-only seekable stream over an exFAT cluster chain."""

    def __init__(
        self,
        fp: Any,
        *,
        heap_base: int,
        cluster_size: int,
        clusters: list[int],
        data_length: int,
        valid_data_length: int,
    ) -> None:
        self.fp = fp
        self.heap_base = heap_base
        self.cluster_size = cluster_size
        self.clusters = clusters
        self.data_length = max(0, data_length)
        self.valid_data_length = min(max(0, valid_data_length), self.data_length)
        self._pos = 0

    def tell(self) -> int:
        return self._pos

    def seek(self, offset: int, whence: int = 0) -> int:
        if whence == 0:
            new_pos = offset
        elif whence == 1:
            new_pos = self._pos + offset
        elif whence == 2:
            new_pos = self.data_length + offset
        else:
            raise ValueError(f"Unsupported whence: {whence}")
        self._pos = max(0, new_pos)
        return self._pos

    def read(self, n: int = -1) -> bytes:
        if self._pos >= self.data_length:
            return b""
        if n < 0:
            to_read = self.data_length - self._pos
        else:
            to_read = min(n, self.data_length - self._pos)
        if to_read <= 0:
            return b""

        out = bytearray()
        valid_end = min(self._pos + to_read, self.valid_data_length)
        while self._pos < valid_end:
            ci = self._pos // self.cluster_size
            coff = self._pos % self.cluster_size
            step = min(self.cluster_size - coff, valid_end - self._pos)
            if ci >= len(self.clusters):
                out.extend(b"\x00" * step)
                self._pos += step
                continue
            cluster = self.clusters[ci]
            phys = self.heap_base + (cluster - 2) * self.cluster_size + coff
            self.fp.seek(phys)
            chunk = self.fp.read(step)
            if len(chunk) < step:
                out.extend(chunk)
                out.extend(b"\x00" * (step - len(chunk)))
            else:
                out.extend(chunk)
            self._pos += step

        target_end = min(self._pos + (to_read - len(out)), self.data_length)
        if self._pos < target_end:
            tail_zeros = target_end - self._pos
            out.extend(b"\x00" * tail_zeros)
            self._pos += tail_zeros
        return bytes(out)


def walk_exfat_partition_files(
    card_path: Path,
    *,
    partition_offset: int = 1024 * 1024,
) -> list[dict[str, Any]]:
    """Walk an exFAT partition read-only without mounting, hashing files and inspecting containers."""
    files: list[dict[str, Any]] = []
    with card_path.open("rb") as fp:
        fp.seek(partition_offset)
        boot = fp.read(512)
        if len(boot) != 512 or boot[3:11] != b"EXFAT   " or boot[510:512] != b"\x55\xAA":
            raise ValueError(f"Invalid exFAT boot sector at offset {partition_offset}")

        fat_offset, fat_length, cluster_heap_offset, cluster_count, root_cluster = struct.unpack_from(
            "<5I", boot, 80
        )
        bps_shift = boot[108]
        spc_shift = boot[109]
        if not (9 <= bps_shift <= 12) or not (0 <= spc_shift <= 25 - bps_shift):
            raise ValueError(f"Invalid exFAT shifts: bps={bps_shift}, spc={spc_shift}")

        sector_size = 1 << bps_shift
        cluster_size = sector_size << spc_shift
        fat_base = partition_offset + fat_offset * sector_size
        heap_base = partition_offset + cluster_heap_offset * sector_size
        max_cluster = cluster_count + 1
        _ = fat_length  # kept for structural clarity

        def _cluster_chain(first_cluster: int, data_length: int | None, no_fat_chain: bool) -> list[int]:
            if first_cluster < 2 or first_cluster > max_cluster:
                return []
            if data_length is not None:
                if data_length == 0:
                    return []
                needed = (data_length + cluster_size - 1) // cluster_size
                if no_fat_chain:
                    if first_cluster + needed - 1 > max_cluster:
                        raise ValueError("exFAT contiguous chain exceeds cluster count")
                    return list(range(first_cluster, first_cluster + needed))
            else:
                needed = min(cluster_count, 65536)

            clusters: list[int] = []
            seen: set[int] = set()
            cur = first_cluster
            while 2 <= cur <= max_cluster and len(clusters) < needed:
                if cur in seen:
                    raise ValueError(f"exFAT FAT cycle at cluster {cur}")
                seen.add(cur)
                clusters.append(cur)
                if no_fat_chain and len(clusters) >= needed:
                    break
                fp.seek(fat_base + cur * 4)
                raw = fp.read(4)
                if len(raw) < 4:
                    break
                nxt = struct.unpack("<I", raw)[0]
                if nxt >= 0xFFFFFFF8 or nxt < 2 or nxt > max_cluster:
                    break
                cur = nxt
            return clusters

        def _walk_dir(
            first_cluster: int,
            data_length: int | None,
            no_fat_chain: bool,
            prefix: str,
            depth: int,
        ) -> None:
            if depth > 16:
                raise ValueError("exFAT directory nesting exceeded limit 16")
            clusters = _cluster_chain(first_cluster, data_length, no_fat_chain)
            if not clusters:
                return
            dir_len = (len(clusters) * cluster_size) if data_length is None else data_length
            dir_stream = _ExFatStream(
                fp,
                heap_base=heap_base,
                cluster_size=cluster_size,
                clusters=clusters,
                data_length=dir_len,
                valid_data_length=dir_len,
            )
            raw_dir = dir_stream.read()
            n_entries = len(raw_dir) // 32
            i = 0
            while i < n_entries:
                rec = raw_dir[i * 32 : (i + 1) * 32]
                etype = rec[0]
                if etype == 0x00:
                    break
                if (etype & 0x80) == 0:
                    i += 1
                    continue
                if etype != 0x85:
                    i += 1
                    continue

                sec_count = rec[1]
                attrs = struct.unpack_from("<H", rec, 4)[0]
                is_dir = bool(attrs & 0x0010)
                if sec_count < 2 or i + sec_count >= n_entries:
                    i += 1
                    continue
                srec = raw_dir[(i + 1) * 32 : (i + 2) * 32]
                if srec[0] != 0xC0:
                    i += 1 + sec_count
                    continue

                no_fat = bool(srec[1] & 0x02)
                name_len = srec[3]
                valid_len = struct.unpack_from("<Q", srec, 8)[0]
                f_cluster = struct.unpack_from("<I", srec, 20)[0]
                d_len = struct.unpack_from("<Q", srec, 24)[0]

                name_chunks = bytearray()
                for j in range(i + 2, i + 1 + sec_count):
                    crec = raw_dir[j * 32 : (j + 1) * 32]
                    if crec[0] == 0xC1:
                        name_chunks.extend(crec[2:32])
                name = bytes(name_chunks[: name_len * 2]).decode("utf-16-le", errors="replace")
                i += 1 + sec_count

                if not name or name in (".", ".."):
                    continue
                rel = f"{prefix}/{name}" if prefix else name
                if is_dir:
                    _walk_dir(f_cluster, d_len, no_fat, rel, depth + 1)
                    continue

                fclusters = _cluster_chain(f_cluster, d_len, no_fat)
                stream = _ExFatStream(
                    fp,
                    heap_base=heap_base,
                    cluster_size=cluster_size,
                    clusters=fclusters,
                    data_length=d_len,
                    valid_data_length=valid_len,
                )
                h = hashlib.sha256()
                while True:
                    chunk = stream.read(1024 * 1024)
                    if not chunk:
                        break
                    h.update(chunk)
                fmeta: dict[str, Any] = {
                    "path": rel,
                    "bytes": d_len,
                    "valid_bytes": min(valid_len, d_len),
                    "sha256": h.hexdigest(),
                }
                suf = Path(name).suffix.upper()
                if suf in (".MOV", ".MP4", ".NEV"):
                    stream.seek(0)
                    fmeta["container_meta"] = _parse_isobmff_stream(stream, d_len)
                elif suf == ".R3D":
                    stream.seek(0)
                    fmeta["container_meta"] = _parse_r3d_stream(stream, d_len)
                files.append(fmeta)

        _walk_dir(root_cluster, None, False, "", 0)

    return sorted(files, key=lambda r: r["path"])


def inspect_exfat_card_files(
    card_path: Path,
    work_dir: Path,
    *,
    partition_offset: int = 1024 * 1024,
) -> dict[str, Any]:
    """Run `fsck.exfat -n` via read-only loopback and audit files/headers on the virtual NVMe card."""
    _ = work_dir  # preserved for API compatibility
    loop_dev: str | None = None
    fsck_ok = False
    fsck_rc: int | None = None
    fsck_stdout = ""

    try:
        lp = subprocess.run(
            ["sudo", "losetup", "--find", "--show", "-o", str(partition_offset), "--read-only", str(card_path)],
            check=True,
            text=True,
            capture_output=True,
        )
        loop_dev = lp.stdout.strip()
        fsck_proc = subprocess.run(
            ["sudo", "fsck.exfat", "-n", loop_dev],
            check=False,
            text=True,
            capture_output=True,
        )
        fsck_rc = fsck_proc.returncode
        fsck_ok = fsck_rc == 0
        combined = "\n".join(s for s in (fsck_proc.stdout.strip(), fsck_proc.stderr.strip()) if s)
        fsck_stdout = "\n".join(combined.splitlines()[-10:])
    finally:
        if loop_dev:
            subprocess.run(["sudo", "losetup", "-d", loop_dev], check=False, capture_output=True)

    files = walk_exfat_partition_files(card_path, partition_offset=partition_offset)
    return {
        "card_path": str(card_path),
        "fsck_ok": fsck_ok,
        "fsck_rc": fsck_rc,
        "fsck_tail": fsck_stdout,
        "file_count": len(files),
        "files": files,
    }
