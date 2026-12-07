#!/usr/bin/env python3
"""Clean-room continuous EXPEED7 MCU & Channel-8/9 serial peer for Nikon ZR C 2.00.

Implements continuous PIO RX/TX on MCU channels 0/1 (power, battery, RTC, config,
mode, lens status, key input), Channel-8/9 display write-clocking with guest
descriptor checks, and D2.4 shooting UI bring-up verification. Also reusable as a
library by D2.5 key navigation. Zero camera/USB access.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import struct
import sys
import time
from typing import Any, Iterable

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.zr_mcu_frames import (  # noqa: E402
    FRAME_BYTES,
    battery_status_frame,
    config_reply_frame,
    encode_frames,
    key_input_body,
    key_sequence_bodies,
    lens_reply_body,
    mode_reply_frame,
    power_status_frame,
    rtc_status_body,
    rtc_status_frame,
    verify_frame,
)
from tools.zr_mcu_deliver import (  # noqa: E402
    C200_DEFAULT_PINS,
    GPIO_DIR_STATUS_ADDR,
    deliver_channel1_frame,
    find_gic_path,
    settle_host,
)
from tools.zr_qemu_session import (  # noqa: E402
    ZR_LIMITS_NOTE,
    ZR_UI_EXTRA_FIXTURES,
    QemuSession,
    parse_registers,
)

ENTRY_PC = 0x40160000
FAULT_PC = 0x40E033F0
GPIO_TX_ACK_ADDR = 0x0D151010
UI_ROM_IDS: tuple[int, ...] = (0x09, 0x13, 0x43, 0x50, 0x56, 0x5A, 0x62, 0x64)

C200_PEER_PINS: dict[str, int] = {
    **C200_DEFAULT_PINS,
    "gpio_tx_isr": 0x40E16740,
    "tx_request": 0x40E9A5EC,
    "tx_return": 0x40E9A5F0,
    "tx_ack_read": 0x40E9A6D8,
    "tx_finished": 0x40E9A740,
    "mode_reply_consumer": 0x4137B918,
    "config_reply_consumer": 0x4137B8D4,
    "lens_status_consumer": 0x4137FE78,
    "ui_view_activate": 0x4047C104,
    "dsi_display_on": 0x402E4108,
    "firmware_version_page": 0x405CE554,
    "tripwire_update_from_card": 0x405CEF0C,
    "tripwire_update_confirm": 0x405CF500,
    "tx_state": 0xA03121718,
    "config_callback": 0xA058E2358,
}

# Byte-exact D4 C 2.00 Firmware version page with no update file on the card.
# Used only as a RAM-route fallback when a post-chain code BP does not fire.
C200_FIRMWARE_VERSION_PAGE_SHA256 = (
    "6b50b047f749b3f8af6ef66e87f01f19eb4f9b435df302ef0ba1af2d535f84c4"
)

_GRAPHICS_STATE_KEYS = (
    "fault",
    "queued",
    "header",
    "received",
    "wanted",
    "words",
    "packets",
    "table_words",
    "pending",
    "irq_mask",
    "barriers",
    "empty_engine_syncs",
    "secondary",
    "ring",
    "image",
    "path",
    "clear",
)

_STDERR_TOKENS = (
    "Z9_UNKNOWN",
    "Z9_GRAPHICS_REJECT",
    "Z9_GRAPHICS_DMA_REJECT",
    "Z9_GRAPHICS_DMA ",
    "ZR_SECONDARY_RESAMPLE",
    "ZR_SECONDARY_REJECT",
    "Z9_GRAPHICS_SECONDARY_REJECT",
    "ZR_DSI_PACKET",
    "ZR_DSI_UNDERFLOW",
    "REJECT",
)


def _parse_ppm_rgb(path: Path) -> tuple[int, int, int, bytes] | dict[str, Any]:
    """Parse binary P6 PPM header and return `(width, height, maxval, rgb_payload)` or an error dict."""
    raw = path.read_bytes()
    idx = 0
    tokens: list[bytes] = []
    n = len(raw)
    while len(tokens) < 4 and idx < n:
        while idx < n and raw[idx] in (0x20, 0x09, 0x0A, 0x0D):
            idx += 1
        if idx < n and raw[idx] == ord("#"):
            while idx < n and raw[idx] != 0x0A:
                idx += 1
            continue
        start = idx
        while idx < n and raw[idx] not in (0x20, 0x09, 0x0A, 0x0D):
            idx += 1
        if idx > start:
            tokens.append(raw[start:idx])
    if len(tokens) < 4 or tokens[0] != b"P6":
        return {"error": "not_p6_ppm"}
    width = int(tokens[1])
    height = int(tokens[2])
    maxval = int(tokens[3])
    # P6 spec separates header from binary raster by exactly one whitespace byte after maxval.
    payload = raw[idx + 1 :]
    expected = width * height * 3
    if len(payload) < expected:
        return {"width": width, "height": height, "maxval": maxval, "error": f"short_payload_{len(payload)}"}
    return (width, height, maxval, payload[:expected])


def _is_menu_yellow(r: int, g: int, b: int) -> bool:
    """Return True when RGB pixel matches Nikon menu highlight yellow."""
    return r > 100 and g > 90 and b < 120 and r > g and g > 2 * b


def _detect_menu_highlight(path: Path) -> dict[str, Any]:
    """Detect focused left-rail menu tab (`0..6`) and item row (`0..6`) from a 1280x800 PPM."""
    parsed = _parse_ppm_rgb(path)
    if isinstance(parsed, dict):
        return {"active_tab": None, "active_row": None}
    width, height, _maxval, payload = parsed
    if (width, height) != (1280, 800):
        return {"active_tab": None, "active_row": None}

    matching_tabs: list[int] = []
    for tab in range(7):
        y = 60 + 112 * tab
        ok = True
        for x in range(52, 68, 2):
            off = (y * 1280 + x) * 3
            if not _is_menu_yellow(payload[off], payload[off + 1], payload[off + 2]):
                ok = False
                break
        if ok:
            matching_tabs.append(tab)

    matching_rows: list[int] = []
    for row in range(7):
        y = 144 + 96 * row
        hits = 0
        for x in range(1170, 1190, 2):
            off = (y * 1280 + x) * 3
            if _is_menu_yellow(payload[off], payload[off + 1], payload[off + 2]):
                hits += 1
        if hits >= 8:
            matching_rows.append(row)

    return {
        "active_tab": matching_tabs[0] if len(matching_tabs) == 1 else None,
        "active_row": matching_rows[0] if matching_rows else None,
    }


def _analyze_ppm_pixels(path: Path) -> dict[str, Any]:
    """Parse binary P6 PPM metadata and edge brightness/darkness counts without external libs."""
    parsed = _parse_ppm_rgb(path)
    if isinstance(parsed, dict):
        return parsed
    width, height, maxval, payload = parsed
    nonzero_bytes = len(payload) - payload.count(0)
    stats: dict[str, Any] = {
        "width": width,
        "height": height,
        "maxval": maxval,
        "payload_bytes": len(payload),
        "nonzero_bytes": nonzero_bytes,
    }
    if (width, height) == (1280, 800):
        edge_bytes = 1280 * 100 * 3
        top = payload[:edge_bytes]
        bot = payload[-edge_bytes:]
        bright_count = 0
        dark_count = 0
        for region in (top, bot):
            for off in range(0, len(region), 3):
                r = region[off]
                g = region[off + 1]
                b = region[off + 2]
                mn = r if r <= g and r <= b else (g if g <= b else b)
                mx = r if r >= g and r >= b else (g if g >= b else b)
                if mn >= 160 and (mx - mn) <= 24:
                    bright_count += 1
                if mx <= 64:
                    dark_count += 1
        stats["bright_edge_pixels"] = bright_count
        stats["dark_edge_pixels"] = dark_count
        stats["visible_ui_ready"] = bright_count >= 256 and dark_count >= 256
    return stats


def _summarize_graphics_state(gfx: dict[str, Any]) -> dict[str, Any]:
    """Extract diagnostic GPU summary fields while omitting giant tables/config arrays."""
    return {k: gfx[k] for k in _GRAPHICS_STATE_KEYS if k in gfx}


def _scan_stderr_diagnostics(stderr_path: Path) -> dict[str, Any]:
    """Count GPU/DSI/unknown/reject markers in stderr.log without dumping raw capture data."""
    counts = {tok: 0 for tok in _STDERR_TOKENS}
    reject_lines: list[str] = []
    total_reject_lines = 0
    if stderr_path.is_file():
        for ln in stderr_path.read_text(encoding="utf-8", errors="replace").splitlines():
            for tok in _STDERR_TOKENS:
                if tok in ln:
                    counts[tok] += 1
            if "REJECT" in ln or "UNDERFLOW" in ln or "Z9_UNKNOWN" in ln:
                total_reject_lines += 1
                if len(reject_lines) < 40:
                    reject_lines.append(ln)
    return {
        "counts": counts,
        "total_reject_lines": total_reject_lines,
        "reject_lines": reject_lines,
    }


class SerialWritePeer:
    """Host PIO clock for Channel 8 (8-bit display) and Channel 9 (9-bit, dummy RX allowed)."""

    def __init__(
        self,
        sess: QemuSession,
        *,
        channel: int,
        wire_bits: int,
        object_base: int,
        allow_dummy_rx: bool = False,
        max_batches: int = 2048,
        max_words: int = 32768,
    ) -> None:
        if (channel, wire_bits) not in ((2, 16), (8, 8), (9, 9)):
            raise ValueError(f"Unsupported write peer channel/width: ({channel}, {wire_bits})")
        self.sess = sess
        self.channel = channel
        self.wire_bits = wire_bits
        self.object_base = object_base
        self.allow_dummy_rx = allow_dummy_rx
        self.max_batches = max_batches
        self.max_words = max_words
        self.batches = 0
        self.total_words = 0
        self.tx_mismatch_count = 0

    def clock_if_ready(self, ch_state: dict[str, Any], *, resume: bool = False) -> bool:
        if not ch_state.get("pio_active") or not ch_state.get("tx_queued") or ch_state.get("rx_queued", 0) >= 64:
            return False
        assert self.sess.qmp is not None and self.sess.qt is not None
        self.sess.qmp.stop()
        if self.sess.stderr_unknown_lines():
            raise RuntimeError(f"Z9_UNKNOWN encountered before ch{self.channel} write clock")
        cur = self.sess.qmp.qom_get_json("/machine", "serial-state")[self.channel]
        if not cur.get("pio_active") or not cur.get("tx_queued") or cur.get("rx_queued", 0) >= 64:
            if resume:
                self.sess.qmp.cont()
            return True
        if cur.get("pio_word_bits") != self.wire_bits:
            raise ValueError(
                f"ch{self.channel} pio_word_bits={cur.get('pio_word_bits')}, expected {self.wire_bits}"
            )
        count = min(int(cur["tx_queued"]), 64 - int(cur["rx_queued"]))
        if self.batches >= self.max_batches or self.total_words + count > self.max_words:
            raise RuntimeError(f"ch{self.channel} write peer exceeded budget ({self.batches}, {self.total_words})")

        desc_addr = self.object_base + self.channel * 0x68
        raw_desc = self.sess.qt.read_bytes(desc_addr, 0x68)
        desc_ch = struct.unpack_from("<I", raw_desc, 8)[0]
        tx_ptr = struct.unpack_from("<Q", raw_desc, 0x20)[0]
        total = struct.unpack_from("<I", raw_desc, 0x28)[0]
        rx_ptr = struct.unpack_from("<Q", raw_desc, 0x30)[0]
        if desc_ch != self.channel or not tx_ptr or (rx_ptr and not self.allow_dummy_rx) or int(cur["clocked"]) + count > total:
            raise ValueError(
                f"Invalid ch{self.channel} descriptor at {desc_addr:#x}: ch={desc_ch}, tx={tx_ptr:#x}, rx={rx_ptr:#x}, total={total}"
            )
        src_addr = tx_ptr + 2 * int(cur["clocked"])
        src_words_raw = self.sess.qt.read_bytes(src_addr, 2 * count)
        mask = (1 << self.wire_bits) - 1
        expected_words = tuple(w & mask for w in struct.unpack("<" + "H" * count, src_words_raw))

        self.sess.qmp.qom_set("/machine", "serial-clock", f"{self.channel}:" + ("0000" * count))
        sent_raw = bytes.fromhex(str(self.sess.qmp.qom_get("/machine", "serial-last-tx")))
        sent_words = struct.unpack("<" + "H" * count, sent_raw)
        if sent_words != expected_words:
            self.tx_mismatch_count += 1
            raise RuntimeError(f"ch{self.channel} TX mismatch at batch {self.batches}")

        self.batches += 1
        self.total_words += count
        if resume:
            self.sess.qmp.cont()
        return True


class AudioSerialPeer:
    """Clean-room Channel 2 16-bit audio codec register/DSP burst peer clocked via `serial-clock`."""

    def __init__(
        self,
        sess: QemuSession,
        *,
        object_base: int = 0xA02808780,
        max_batches: int = 65536,
        max_words: int = 262144,
    ) -> None:
        self.sess = sess
        self.channel = 2
        self.wire_bits = 16
        self.object_base = object_base
        self.max_batches = max_batches
        self.max_words = max_words
        self.batches = 0
        self.total_words = 0
        self.phase = 0
        self.address = 0
        self.reg_map: dict[int, int] = {}
        self.register_writes = 0
        self.register_reads = 0
        self.program_writes = 0
        self.program_bursts = 0
        self.write_counts: dict[int, int] = {}
        self.read_log: list[dict[str, Any]] = []
        self.write_log: list[dict[str, Any]] = []
        self.fault = ""

    def _fail(self, msg: str) -> None:
        self.fault = msg
        raise RuntimeError(msg)

    def clock_if_ready(self, ch_state: dict[str, Any], *, resume: bool = False) -> bool:
        """Clock ready Channel 2 PIO words, verify TX against guest descriptor, and track codec state."""
        if (
            self.fault
            or not ch_state.get("pio_active")
            or not ch_state.get("tx_queued")
            or ch_state.get("rx_queued", 0) >= 64
        ):
            return False
        assert self.sess.qmp is not None and self.sess.qt is not None
        self.sess.qmp.stop()
        cur = self.sess.qmp.qom_get_json("/machine", "serial-state")[self.channel]
        if not cur.get("pio_active") or not cur.get("tx_queued") or cur.get("rx_queued", 0) >= 64:
            if resume:
                self.sess.qmp.cont()
            return True
        if cur.get("pio_word_bits") != self.wire_bits:
            self._fail(f"ch2 pio_word_bits={cur.get('pio_word_bits')}, expected {self.wire_bits}")

        clocked = int(cur["clocked"])
        count = min(int(cur["tx_queued"]), 64 - int(cur["rx_queued"]))
        if self.batches >= self.max_batches or self.total_words + count > self.max_words:
            self._fail(f"ch2 audio peer exceeded budget ({self.batches}, {self.total_words})")

        desc_addr = self.object_base + self.channel * 0x68
        raw_desc = self.sess.qt.read_bytes(desc_addr, 0x68)
        desc_ch = struct.unpack_from("<I", raw_desc, 8)[0]
        tx_ptr = struct.unpack_from("<Q", raw_desc, 0x20)[0]
        total = struct.unpack_from("<I", raw_desc, 0x28)[0]
        rx_ptr = struct.unpack_from("<Q", raw_desc, 0x30)[0]
        rx_total = struct.unpack_from("<I", raw_desc, 0x38)[0]
        if desc_ch != self.channel or total <= 0 or clocked + count > total:
            self._fail(
                f"Invalid ch2 descriptor at {desc_addr:#x}: ch={desc_ch}, tx={tx_ptr:#x}, "
                f"rx={rx_ptr:#x}, total={total}, clocked={clocked}, count={count}"
            )

        expected_words: tuple[int, ...] = ()
        if tx_ptr:
            src_raw = self.sess.qt.read_bytes(tx_ptr + 2 * clocked, 2 * count)
            expected_words = struct.unpack("<" + "H" * count, src_raw)

        if rx_ptr != 0 and self.phase == 3:
            resp = self.reg_map.get(self.address, 0) & 0xFFFF
            rx_hex = "".join(
                f"{(resp if (clocked + i) == 1 else 0) & 0xFF:02x}"
                f"{((resp if (clocked + i) == 1 else 0) >> 8) & 0xFF:02x}"
                for i in range(count)
            )
        elif rx_ptr != 0 and self.phase == 4:
            resp = self.reg_map.get(self.address, 0) & 0xFFFF
            rx_hex = "".join(
                f"{(resp if (clocked + i) == 0 else 0) & 0xFF:02x}"
                f"{((resp if (clocked + i) == 0 else 0) >> 8) & 0xFF:02x}"
                for i in range(count)
            )
        else:
            rx_hex = "0000" * count

        self.sess.qmp.qom_set("/machine", "serial-clock", f"2:{rx_hex}")
        sent_raw = bytes.fromhex(str(self.sess.qmp.qom_get("/machine", "serial-last-tx")))
        if tx_ptr:
            sent_words = struct.unpack("<" + "H" * count, sent_raw)
            if sent_words != expected_words:
                self._fail(f"ch2 TX mismatch at batch {self.batches}: got {sent_words[:4]}, expected {expected_words[:4]}")

        self.batches += 1
        self.total_words += count

        if clocked + count == total:
            hdr: tuple[int, ...] = ()
            if tx_ptr:
                hdr_n = min(total, 2)
                if clocked == 0 and len(expected_words) >= hdr_n:
                    hdr = expected_words[:hdr_n]
                else:
                    hdr = struct.unpack("<" + "H" * hdr_n, self.sess.qt.read_bytes(tx_ptr, 2 * hdr_n))
            if self.phase == 0:
                if rx_ptr == 0 and total == 2:
                    addr = ((hdr[0] & 0x7FFF) << 16) | hdr[1]
                    if addr > 0x1FFFFF:
                        self._fail(f"addr-out-of-range:{addr:#x}")
                    self.address = addr
                    self.phase = 3 if (hdr[0] & 0x8000) else 1
                elif rx_ptr == 0 and total == 1 and hdr and (hdr[0] & 0x8000):
                    self.address = hdr[0] & 0x7FFF
                    self.phase = 4
                else:
                    self._fail(f"AudioSerialPeer phase 0 unexpected packet: total={total}, rx={rx_ptr:#x}, hdr={hdr}")
            elif self.phase == 1:
                if rx_ptr == 0 and total == 1 and hdr == (0,):
                    self.phase = 2
                elif rx_ptr == 0 and total == 2 and hdr[0] == 0:
                    self.reg_map[self.address] = hdr[1]
                    self.register_writes += 1
                    self.write_counts[self.address] = self.write_counts.get(self.address, 0) + 1
                    if len(self.write_log) < 64:
                        self.write_log.append({"addr": hex(self.address), "val": hex(hdr[1])})
                    self.phase = 0
                else:
                    self._fail(f"AudioSerialPeer phase 1 unexpected packet: total={total}, rx={rx_ptr:#x}, hdr={hdr}")
            elif self.phase == 2:
                if rx_ptr == 0 and total >= 2 and (total % 2) == 0:
                    self.program_writes += total // 2
                    self.program_bursts += 1
                    self.phase = 0
                else:
                    self._fail(f"AudioSerialPeer phase 2 unexpected packet: total={total}, rx={rx_ptr:#x}, hdr={hdr}")
            elif self.phase == 3:
                if rx_ptr != 0 and total == 2 and rx_total == 2 and hdr == (0x8000, 0xFFFF):
                    if len(self.read_log) < 64:
                        self.read_log.append(
                            {
                                "addr": hex(self.address),
                                "phase": 3,
                                "resp": hex(self.reg_map.get(self.address, 0) & 0xFFFF),
                            }
                        )
                    self.register_reads += 1
                    self.phase = 0
                else:
                    self._fail(
                        f"AudioSerialPeer phase 3 unexpected packet: total={total}, rx={rx_ptr:#x}, rx_total={rx_total}, hdr={hdr}"
                    )
            elif self.phase == 4:
                if rx_ptr != 0 and total == 1:
                    if len(self.read_log) < 64:
                        self.read_log.append(
                            {
                                "addr": hex(self.address),
                                "phase": 4,
                                "resp": hex(self.reg_map.get(self.address, 0) & 0xFFFF),
                            }
                        )
                    self.register_reads += 1
                    self.phase = 0
                else:
                    self._fail(f"AudioSerialPeer phase 4 unexpected packet: total={total}, rx={rx_ptr:#x}, hdr={hdr}")

        if resume:
            self.sess.qmp.cont()
        return True

    def summary(self) -> dict[str, Any]:
        return {
            "enabled": True,
            "channel": self.channel,
            "batches": self.batches,
            "words": self.total_words,
            "phase": self.phase,
            "address": self.address,
            "register_writes": self.register_writes,
            "register_reads": self.register_reads,
            "program_writes": self.program_writes,
            "program_bursts": self.program_bursts,
            "retained_registers": len(self.reg_map),
            "register415": self.reg_map.get(0x415, 0),
            "top_write_addrs": [
                {"addr": hex(a), "count": c}
                for a, c in sorted(self.write_counts.items(), key=lambda kv: -kv[1])[:12]
            ],
            "read_log": self.read_log,
            "write_log_head": self.write_log[:32],
            "fault": self.fault,
        }


class StatusPulseDriver:
    """Mask-gated 10 ms QOM hardware status pulses for `nikon-zr-lab` display/sensor models."""

    def __init__(
        self,
        sess: QemuSession,
        *,
        period_sec: float = 0.01,
        shared_timing: bool = False,
        virtual_clock: bool = False,
    ) -> None:
        self.sess = sess
        self.period_sec = period_sec
        self.shared_timing = shared_timing
        self.virtual_clock = virtual_clock
        self.next_tick = 0.0
        self.next_tick_wall = 0.0
        self._wall_base = False
        self.pulse_counts: dict[str, int] = {
            "primary_bit2": 0,
            "primary_bit6": 0,
            "bank1": 0,
            "aux0": 0,
            "aux1": 0,
            "global0_bit26": 0,
            "global0_bit10": 0,
            "global0_bit4_7": 0,
            "channel0": 0,
            "dropped_primary_bit2": 0,
            "dropped_primary_bit6": 0,
            "dropped_bank1": 0,
        }

    def _pulse_primary(self, *, state_prop: str, input_prop: str, input_val: str, count_key: str, drop_key: str) -> None:
        assert self.sess.qmp is not None
        before = self.sess.qmp.qom_get_json("/machine", state_prop)
        if not ((before.get("active", 0) & 2) and not (before.get("stop_requested", 0) & 2)):
            return
        try:
            self.sess.qmp.qom_set("/machine", input_prop, input_val)
            self.pulse_counts[count_key] += 1
        except RuntimeError:
            after = self.sess.qmp.qom_get_json("/machine", state_prop)
            if (after.get("active", 0) & 2) and not (after.get("stop_requested", 0) & 2):
                raise
            self.pulse_counts[drop_key] += 1

    def tick(self) -> None:
        assert self.sess.qmp is not None and self.sess.qt is not None
        if self.virtual_clock:
            clock = self.sess.qmp.qom_get_json("/machine", "runtime-clock-state")
            if clock.get("running", False):
                now = float(clock["virtual_ns"]) / 1e9
                self._wall_base = False
            else:
                # Frozen virtual clock with all CPUs halted: the firmware waits
                # for these very pulses, so gating on virtual time here would
                # deadlock (halted CPUs never advance the clock). Fall back to
                # wall time at a deliberately slow period - enough to wake the
                # firmware, never the 10 ms flood the slow-TCG fix removed.
                now = time.monotonic()
                self._wall_base = True
        else:
            now = time.monotonic()
            self._wall_base = False
        if self._wall_base:
            if now < self.next_tick_wall:
                return
            self.next_tick_wall = now + max(self.period_sec, 0.25)
            # Leave next_tick alone: it keeps its virtual base so the virtual
            # pacing resumes cleanly when the clock runs again. Fall through:
            # this tick IS the wake pulse.
        elif now < self.next_tick:
            return
        else:
            self.next_tick = now + self.period_sec

        if not self.shared_timing:
            self._pulse_primary(
                state_prop="engine150c-state",
                input_prop="engine150c-bit2-input",
                input_val="1",
                count_key="primary_bit2",
                drop_key="dropped_primary_bit2",
            )
            self._pulse_primary(
                state_prop="engine150c-state",
                input_prop="engine150c-bit6-input",
                input_val="1",
                count_key="primary_bit6",
                drop_key="dropped_primary_bit6",
            )
        self._pulse_primary(
            state_prop="zr-primary-bank1-state",
            input_prop="zr-primary-bank1-input",
            input_val="0x60",
            count_key="bank1",
            drop_key="dropped_bank1",
        )

        aux0 = self.sess.qmp.qom_get_json("/machine", "event1508-aux0-state")
        bits0 = int(aux0.get("mask", 0)) & 3
        if bits0:
            self.sess.qmp.qom_set("/machine", "event1508-aux0-input", str(bits0))
            self.pulse_counts["aux0"] += 1

        aux1 = self.sess.qmp.qom_get_json("/machine", "event1508-aux1-state")
        if int(aux1.get("mask", 0)) & 1:
            self.sess.qmp.qom_set("/machine", "event1508-aux1-input", "1")
            self.pulse_counts["aux1"] += 1

        g0 = self.sess.qmp.qom_get_json("/machine", "event1508-global0-state")
        gmask = int(g0.get("mask", 0))
        if gmask & 0x4000000:
            self.sess.qmp.qom_set("/machine", "event1508-global0-input", "67108864")
            self.pulse_counts["global0_bit26"] += 1
        if gmask & 0x400:
            self.sess.qmp.qom_set("/machine", "event1508-global0-bit10-input", "1024")
            self.pulse_counts["global0_bit10"] += 1

        if not self.shared_timing:
            e1508_10 = self.sess.qt.read_u32(0x15080010)
            e1508_28 = self.sess.qt.read_u32(0x15080028)
            if (gmask & 0x90) == 0x90 and (e1508_10 & 1) and (e1508_28 & 1):
                self.sess.qmp.qom_set("/machine", "event1508-global0-input", "144")
                self.pulse_counts["global0_bit4_7"] += 1

            ch0 = self.sess.qmp.qom_get_json("/machine", "event1508-channel-state")
            if (int(ch0.get("mask", 0)) & 1) and (e1508_10 & 1) and (e1508_28 & 1):
                self.sess.qmp.qom_set("/machine", "event1508-channel-input", "1")
                self.pulse_counts["channel0"] += 1


class McuPeer:
    """Continuous EXPEED7 MCU Channels 0/1 PIO service peer + UI/consumer observer."""

    def __init__(
        self,
        sess: QemuSession,
        pins: dict[str, int],
        *,
        battery_body: bytes,
        screen_dir: Path | None = None,
        limit_frames: int = 512,
        max_tx_dumps: int = 2,
        lens_status_reply: bool = False,
        battery_query_reply: bool = True,
    ) -> None:
        self.sess = sess
        self.pins = pins
        self.battery_body = battery_body
        self.screen_dir = screen_dir
        self.limit_frames = limit_frames
        self.max_tx_dumps = max_tx_dumps
        self.lens_status_reply = lens_status_reply
        self.battery_query_reply = battery_query_reply

        self.gic_path = find_gic_path(sess)
        assert sess.qt is not None and sess.qmp is not None
        props = {c.get("name") for c in sess.qmp.qom_list(self.gic_path)}
        for idx in (25, 26):
            if f"unnamed-gpio-in[{idx}]" not in props:
                raise RuntimeError(f"Missing unnamed-gpio-in[{idx}] on {self.gic_path}")

        self.points: dict[int, str] = {}
        self.asserted: set[int] = set()
        self.tx: dict[str, Any] | None = None
        self.rx: dict[str, Any] | None = None
        self.rx_retiring = False
        self.pending: list[tuple[int, bytes, bytes]] = []
        self.expected_modes: list[int] = []

        self.tx_records: list[dict[str, Any]] = []
        self.rx_records: list[dict[str, Any]] = []
        self.events: list[dict[str, Any]] = []
        self.observer_hits: list[dict[str, Any]] = []
        self.screens: list[dict[str, Any]] = []
        self.mode_consumers: list[dict[str, Any]] = []
        self.config_consumers: list[dict[str, Any]] = []
        self.lens_consumers: list[dict[str, Any]] = []
        self.battery_query_replies: list[dict[str, Any]] = []
        self.video_callbacks: list[dict[str, Any]] = []
        self.ui_activated = False
        self.dsi_display_on = False
        self.fault_hit: dict[str, Any] | None = None
        self.tripwire_hit: dict[str, Any] | None = None
        self.page_pin_hit: dict[str, Any] | None = None

        self.rx_clear_pc = pins["rx_after_flag_clear"]

        # Initialize GPIO ready bits and arm initial TX + fault observer
        sess.qt.write_u32(GPIO_TX_ACK_ADDR, sess.qt.read_u32(GPIO_TX_ACK_ADDR) & ~8)
        sess.qt.write_u32(GPIO_DIR_STATUS_ADDR, (sess.qt.read_u32(GPIO_DIR_STATUS_ADDR) | 4) & ~8)

        self.arm(FAULT_PC, "fault")
        self.arm(pins["ui_view_activate"], "ui_view_activate")
        self.arm(pins["dsi_display_on"], "dsi_display_on")
        self.arm(pins["tx_request"], "tx_request")
        self.raise_irq(25)

    def arm(self, pc: int, label: str) -> None:
        if pc in self.points:
            return
        self.points[pc] = label
        self.sess.arm_bp(pc)

    def disarm(self, pc: int) -> None:
        self.points.pop(pc, None)
        self.sess.disarm_bp(pc)

    def raise_irq(self, idx: int) -> None:
        assert self.sess.qt is not None
        if idx in self.asserted:
            return
        self.arm(self.pins["gpio_tx_isr" if idx == 25 else "gpio_rx_isr"], "tx_gpio_isr" if idx == 25 else "rx_gpio_isr")
        self.sess.qt.set_irq_in(self.gic_path, "unnamed-gpio-in", idx, 1)
        self.asserted.add(idx)

    def lower_irq(self, idx: int) -> None:
        assert self.sess.qt is not None
        if idx not in self.asserted:
            return
        self.sess.qt.set_irq_in(self.gic_path, "unnamed-gpio-in", idx, 0)
        self.asserted.remove(idx)

    def enqueue_frame(self, family: int, body: bytes, frame: bytes) -> None:
        if not verify_frame(frame):
            raise ValueError("Refusing invalid MCU frame")
        self.pending.append((family, body, frame))
        self.start_rx()

    def _capture_screen(self, tag: str) -> dict[str, Any] | None:
        if self.screen_dir is None or self.sess.qmp is None:
            return None
        self.screen_dir.mkdir(parents=True, exist_ok=True)
        idx = len(self.screens) + 1
        safe_tag = "".join(c if c.isalnum() or c in "-_" else "_" for c in tag)
        path = self.screen_dir / f"screen-{idx:03d}-{safe_tag}.ppm"
        self.sess.qmp.screendump(path)
        sha = hashlib.sha256(path.read_bytes()).hexdigest()
        rec: dict[str, Any] = {
            "index": idx,
            "tag": tag,
            "file": path.name,
            "bytes": path.stat().st_size,
            "sha256": sha,
            "virtual_ns": self.sess.virtual_ns(),
        }
        if int(rec["bytes"]) > 1000:
            rec["pixel_stats"] = _analyze_ppm_pixels(path)
        self.screens.append(rec)
        return rec

    def _queue_reply(self, wire: bytes) -> None:
        family = wire[0]
        kind = wire[8]
        # Battery status query (family 4, channel 2, len 8, LE32(2), LE32(1))
        if (
            self.battery_query_reply
            and wire[:8] == bytes((4, 2, 8, 0, 0, 0, 0, 0))
            and wire[252:255] == bytes((1, 1, 0))
            and wire[8:16] == struct.pack("<II", 2, 1)
        ):
            frame = encode_frames(self.battery_body, family=4)[0]
            self.battery_query_replies.append(
                {
                    "tx_index": self.tx["row"]["index"] if self.tx else None,
                    "reply_sha256": hashlib.sha256(frame).hexdigest(),
                }
            )
            self.pending.append((4, self.battery_body, frame))
            return

        body: bytes | None = None
        if family == 13 and kind in (1, 2, 3, 4):
            body = lens_reply_body(kind, token=wire[12])
        elif self.lens_status_reply and family == 13 and kind == 5:
            body = lens_reply_body(5, token=wire[12])
        elif family == 1 and kind == 8 and struct.unpack_from("<H", wire, 2)[0] == 5 and wire[12] < 12:
            body = bytes((9, 0, 0, 0, wire[12]))
        elif family == 1 and kind == 4:
            body = bytes((5, 0, 0, 0, 0))

        if body is not None:
            frame = encode_frames(body, family=family)[0]
            self.pending.append((family, body, frame))

    def start_rx(self) -> None:
        assert self.sess.qt is not None
        if self.tx is not None or self.rx is not None or self.rx_retiring or not self.pending:
            return
        if len(self.rx_records) >= self.limit_frames:
            raise RuntimeError(f"Bounded MCU RX limit reached ({self.limit_frames})")
        family, body, frame = self.pending.pop(0)
        row: dict[str, Any] = {
            "index": len(self.rx_records),
            "family": family,
            "type": body[0],
            "frame_sha256": hashlib.sha256(frame).hexdigest(),
            "complete": False,
        }
        self.rx_records.append(row)
        self.rx = {"row": row, "frame": frame, "position": 0, "wire": b""}
        if family == 1 and body[0] == 9:
            self.expected_modes.append(body[4])
            self.arm(self.pins["mode_reply_consumer"], "mode_reply_consumer")
        elif family == 13 and body[0] == 0x85:
            self.arm(self.pins["lens_status_consumer"], "lens_status_consumer")
        elif family == 1 and body[0] == 5:
            self.arm(self.pins["config_reply_consumer"], "config_reply_consumer")
        self.arm(self.pins["rx_request"], "rx_request")
        self.sess.qt.write_u32(GPIO_DIR_STATUS_ADDR, (self.sess.qt.read_u32(GPIO_DIR_STATUS_ADDR) | 8) & ~4)
        self.raise_irq(26)

    def resume_tx(self) -> None:
        assert self.sess.qt is not None
        if self.rx_retiring:
            return
        self.sess.qt.write_u32(GPIO_DIR_STATUS_ADDR, self.sess.qt.read_u32(GPIO_DIR_STATUS_ADDR) | 4)
        if 25 not in self.asserted:
            self.raise_irq(25)

    def _should_rearm_after_hit(self, pc: int, label: str) -> bool:
        return label in ("video_started_cb", "video_stopped_cb")

    def _on_rearm_skipped(self, pc: int, label: str) -> None:
        return None

    def handle_stop(self) -> bool:
        assert self.sess.qmp is not None and self.sess.qt is not None
        hits: list[tuple[int, str, int, dict[str, int]]] = []
        for cpu in range(self.sess.smp):
            regs = parse_registers(self.sess.qmp.hmp("info registers", cpu))
            pc = regs.get("PC")
            if pc in self.points:
                hits.append((pc, self.points[pc], cpu, regs))

        for pc in {h[0] for h in hits}:
            self.disarm(pc)

        rearm_labels: dict[int, str] = {}
        rearm_cpus: dict[int, list[int]] = {}
        for pc, label, cpu, regs in hits:
            if label == "fault":
                x19 = regs.get("X19", 0)
                hit_info: dict[str, Any] = {
                    "cpu": cpu,
                    "pc": hex(pc),
                    "x19": hex(x19),
                    "virtual_ns": self.sess.virtual_ns(),
                }
                if x19 >= 0xA00000000:
                    try:
                        frame = self.sess.qt.read_bytes(x19, 0x110)
                        if len(frame) >= 0x110:
                            fault_x = struct.unpack_from("<4Q", frame, 0x00)
                            fault_lr, fault_sp, fault_pc = struct.unpack_from("<3Q", frame, 0xF0)
                            fault_pstate = struct.unpack_from("<I", frame, 0x108)[0]
                            hit_info.update(
                                {
                                    "fault_pc": hex(fault_pc),
                                    "fault_lr": hex(fault_lr),
                                    "fault_sp": hex(fault_sp),
                                    "fault_pstate": hex(fault_pstate),
                                    "fault_x0_x3": [hex(v) for v in fault_x],
                                }
                            )
                    except Exception:
                        pass
                self.fault_hit = hit_info
                detail = (
                    f" (fault_pc={hit_info['fault_pc']}, fault_lr={hit_info['fault_lr']})"
                    if "fault_pc" in hit_info
                    else ""
                )
                raise RuntimeError(f"CPU fault BP hit on CPU {cpu} at {pc:#x}{detail}")
            if label == "tripwire":
                self.tripwire_hit = {"cpu": cpu, "pc": hex(pc), "lr": hex(regs.get("X30", 0)), "virtual_ns": self.sess.virtual_ns()}
                raise RuntimeError(f"Firmware update tripwire hit on CPU {cpu} at {pc:#x}")
            if label == "firmware_version_page":
                scr = self._capture_screen("firmware_version_page")
                self.page_pin_hit = {
                    "cpu": cpu,
                    "pc": hex(pc),
                    "lr": hex(regs.get("X30", 0)),
                    "x00": hex(regs.get("X00", 0)),
                    "virtual_ns": self.sess.virtual_ns(),
                    "screen": scr,
                }
                self.observer_hits.append({"label": label, "cpu": cpu, "pc": hex(pc), "virtual_ns": self.sess.virtual_ns()})
                continue

            if label.startswith("diag_"):
                self.observer_hits.append(
                    {
                        "label": label,
                        "cpu": cpu,
                        "pc": hex(pc),
                        "x00": hex(regs.get("X00", 0)),
                        "x01": hex(regs.get("X01", 0)),
                        "x02": hex(regs.get("X02", 0)),
                        "x03": hex(regs.get("X03", 0)),
                        "x19": hex(regs.get("X19", 0)),
                        "x20": hex(regs.get("X20", 0)),
                        "lr": hex(regs.get("X30", 0)),
                        "virtual_ns": self.sess.virtual_ns(),
                    }
                )
                if self._should_rearm_after_hit(pc, label):
                    rearm_labels[pc] = label
                    rearm_cpus.setdefault(pc, []).append(cpu)
                continue

            if label in ("video_started_cb", "video_stopped_cb"):
                x0 = regs.get("X00", 0)
                x1 = regs.get("X01", 0)
                res_u32 = struct.unpack("<I", self.sess.qt.read_bytes(x1, 4))[0] if x1 else None
                actor_state = struct.unpack("<I", self.sess.qt.read_bytes(x0 + 0x240, 4))[0] if x0 else None
                actor_sel = self.sess.qt.read_bytes(x0 + 0x254, 1)[0] if x0 else None
                rec = {
                    "label": label,
                    "cpu": cpu,
                    "pc": hex(pc),
                    "x00": hex(x0),
                    "x01": hex(x1),
                    "result": res_u32,
                    "actor_state": actor_state,
                    "actor_selector": actor_sel,
                    "virtual_ns": self.sess.virtual_ns(),
                }
                self.video_callbacks.append(rec)
                self.observer_hits.append(rec)
                if self._should_rearm_after_hit(pc, label):
                    rearm_labels[pc] = label
                    rearm_cpus.setdefault(pc, []).append(cpu)
                continue

            if label.endswith("gpio_isr"):
                self.lower_irq(25 if label.startswith("tx") else 26)
                continue

            if label in ("ui_view_activate", "dsi_display_on"):
                if label == "ui_view_activate":
                    self.ui_activated = True
                else:
                    self.dsi_display_on = True
                scr = self._capture_screen(label)
                self.observer_hits.append({"label": label, "cpu": cpu, "pc": hex(pc), "x00": hex(regs.get("X00", 0)), "virtual_ns": self.sess.virtual_ns(), "screen": scr})
                continue

            if label in ("tx_request", "rx_request"):
                channel = 0 if label == "tx_request" else 1
                if regs.get("X00") != channel:
                    raise RuntimeError(f"{label} expected X00={channel}, got {regs.get('X00')!r}")
                desc = self.sess.qt.read_bytes(regs["X01"], 0x20)
                tx_ptr, rx_ptr = struct.unpack_from("<QQ", desc, 0)
                expected_tx = self.sess.qt.read_bytes(tx_ptr, FRAME_BYTES)
                if channel == 0:
                    if self.tx is not None:
                        raise RuntimeError("Overlapping MCU TX request")
                    row = {
                        "index": len(self.tx_records),
                        "tx_ptr": hex(tx_ptr),
                        "rx_ptr": hex(rx_ptr),
                        "expected_sha256": hashlib.sha256(expected_tx).hexdigest(),
                        "complete": False,
                    }
                    self.tx_records.append(row)
                    self.tx = {"row": row, "expected_tx": expected_tx, "wire": b"", "serial_return": False, "ack_read": False}
                    self.sess.qt.write_u32(GPIO_DIR_STATUS_ADDR, self.sess.qt.read_u32(GPIO_DIR_STATUS_ADDR) & ~4)
                    self.arm(self.pins["tx_return"], "tx_serial_return")
                    if row["index"] < self.max_tx_dumps:
                        scr = self._capture_screen(f"tx_{row['index']:03d}")
                        self.observer_hits.append({"label": "tx_request", "cpu": cpu, "pc": hex(pc), "tx_index": row["index"], "virtual_ns": self.sess.virtual_ns(), "screen": scr})
                else:
                    if self.rx is None:
                        raise RuntimeError("Unexpected MCU RX request with empty peer queue")
                    self.rx["row"].update({"tx_ptr": hex(tx_ptr), "rx_ptr": hex(rx_ptr), "expected_tx": expected_tx})
                    self.arm(self.pins["rx_accepted"], "rx_frame_accepted")
                continue

            if label == "tx_serial_return":
                if regs.get("X00") != 0:
                    raise RuntimeError(f"tx_return expected X00=0, got {regs.get('X00')!r}")
                if self.tx is None or len(self.tx["wire"]) != FRAME_BYTES:
                    raise RuntimeError("Incomplete MCU TX wire bytes before tx_return")
                self.tx["serial_return"] = True
                self.sess.qt.write_u32(GPIO_TX_ACK_ADDR, self.sess.qt.read_u32(GPIO_TX_ACK_ADDR) | 8)
                self.arm(self.pins["tx_ack_read"], "tx_ack_read")
                self.arm(self.pins["tx_finished"], "tx_finished")
                self.raise_irq(25)
                continue

            if label == "tx_ack_read":
                if regs.get("X00") != 1:
                    raise RuntimeError(f"tx_ack_read expected X00=1, got {regs.get('X00')!r}")
                if self.tx is not None:
                    self.tx["ack_read"] = True
                continue

            if label == "tx_finished":
                assert self.tx is not None
                row = self.tx["row"]
                tx_state_val = self.sess.qt.read_u32(self.pins["tx_state"])
                if not (self.tx["serial_return"] and self.tx["ack_read"] and tx_state_val == 0):
                    raise RuntimeError(f"tx_finished contract failed: sr={self.tx['serial_return']}, ack={self.tx['ack_read']}, tx_state={tx_state_val}")
                row["complete"] = True
                wire = self.tx["wire"]
                self._queue_reply(wire)
                self.tx = None
                self.sess.qt.write_u32(GPIO_TX_ACK_ADDR, self.sess.qt.read_u32(GPIO_TX_ACK_ADDR) & ~8)
                if len(self.tx_records) >= self.limit_frames:
                    raise RuntimeError(f"MCU TX limit {self.limit_frames} reached")
                self.arm(self.pins["tx_request"], "tx_request")
                if self.rx is not None or self.pending:
                    self.sess.qt.write_u32(GPIO_DIR_STATUS_ADDR, self.sess.qt.read_u32(GPIO_DIR_STATUS_ADDR) & ~4)
                    self.start_rx()
                else:
                    self.resume_tx()
                continue

            if label == "rx_frame_accepted":
                assert self.rx is not None
                row = self.rx["row"]
                rx_ptr = int(row["rx_ptr"], 16)
                actual = self.sess.qt.read_bytes(rx_ptr, FRAME_BYTES)
                if actual != self.rx["frame"] or self.rx["position"] != FRAME_BYTES:
                    raise RuntimeError("RX buffer mismatch at rx_accepted")
                if self.rx["wire"] != row.pop("expected_tx"):
                    raise RuntimeError("Clocked TX bytes mismatched expected TX buffer during RX")
                row["complete"] = True
                self.rx = None
                self.rx_retiring = True
                self.arm(self.rx_clear_pc, "rx_frame_retired")
                continue

            if label == "rx_frame_retired":
                self.rx_retiring = False
                self.start_rx()
                if self.rx is None:
                    self.resume_tx()
                continue

            if label == "mode_reply_consumer":
                if not self.expected_modes:
                    raise RuntimeError("mode_reply_consumer hit with empty expected_modes")
                mode = self.expected_modes.pop(0)
                raw = self.sess.qt.read_bytes(regs["X00"], 16)
                ptr = struct.unpack_from("<Q", raw, 8)[0]
                payload = self.sess.qt.read_bytes(ptr, 4)
                matched = raw[0] == 14 and payload == struct.pack("<I", mode)
                scr = self._capture_screen(f"mode_{mode}") if len(self.mode_consumers) < 3 else None
                rec = {"mode": mode, "kind": raw[0], "matched": matched, "cpu": cpu, "virtual_ns": self.sess.virtual_ns(), "screen": scr}
                self.mode_consumers.append(rec)
                self.observer_hits.append({"label": label, "cpu": cpu, "pc": hex(pc), **rec})
                if not matched:
                    raise RuntimeError(f"mode_reply_consumer mismatch: {rec}")
                continue

            if label == "lens_status_consumer":
                raw = self.sess.qt.read_bytes(regs["X00"], 16)
                ptr = struct.unpack_from("<Q", raw, 8)[0]
                payload = self.sess.qt.read_bytes(ptr, 20)
                matched = raw[0] == 0x85 and payload[0] == 0x85 and payload[2:] == bytes(18)
                scr = self._capture_screen("lens_status") if not self.lens_consumers else None
                rec = {"kind": raw[0], "matched": matched, "cpu": cpu, "virtual_ns": self.sess.virtual_ns(), "screen": scr}
                self.lens_consumers.append(rec)
                self.observer_hits.append({"label": label, "cpu": cpu, "pc": hex(pc), **rec})
                if not matched:
                    raise RuntimeError(f"lens_status_consumer mismatch: {rec}")
                continue

            if label == "config_reply_consumer":
                raw = self.sess.qt.read_bytes(regs["X00"], 16)
                ptr = struct.unpack_from("<Q", raw, 8)[0]
                payload = self.sess.qt.read_bytes(ptr, 4)
                cb_val = self.sess.qt.read_u64(self.pins["config_callback"])
                matched = raw[0] == 12 and payload == bytes(4) and cb_val != 0
                scr = self._capture_screen("config_reply") if not self.config_consumers else None
                rec = {"kind": raw[0], "callback_nonzero": cb_val != 0, "matched": matched, "cpu": cpu, "virtual_ns": self.sess.virtual_ns(), "screen": scr}
                self.config_consumers.append(rec)
                self.observer_hits.append({"label": label, "cpu": cpu, "pc": hex(pc), **rec})
                if not matched:
                    raise RuntimeError(f"config_reply_consumer mismatch: {rec}")
                continue

        if rearm_labels:
            assert self.sess.gdb is not None
            cpus_to_step = sorted({c for cs in rearm_cpus.values() for c in cs})
            for cpu in cpus_to_step:
                self.sess.gdb.step_cpu(cpu)
            stepped_pcs = {
                c: parse_registers(self.sess.qmp.hmp("info registers", c)).get("PC")
                for c in cpus_to_step
            }
            for pc, label in rearm_labels.items():
                if any(stepped_pcs.get(c) == pc for c in rearm_cpus[pc]):
                    self._on_rearm_skipped(pc, label)
                    continue
                self.arm(pc, label)

        return bool(hits)

    def clock_if_ready(self, channels: list[dict[str, Any]]) -> bool:
        assert self.sess.qmp is not None
        stopped = False
        for ch, pending in ((0, self.tx), (1, self.rx)):
            if pending is None:
                continue
            sampled = channels[ch]
            if not sampled.get("pio_active") or not sampled.get("tx_queued") or sampled.get("rx_queued", 0) >= 64:
                continue
            self.sess.qmp.stop()
            if self.sess.stderr_unknown_lines():
                raise RuntimeError("Z9_UNKNOWN encountered before MCU clock")
            stopped = True
            cur = self.sess.qmp.qom_get_json("/machine", "serial-state")[ch]
            if cur.get("pio_active") and cur.get("tx_queued") and cur.get("rx_queued", 0) < 64:
                if cur.get("pio_word_bits") != 16:
                    raise ValueError(f"MCU ch{ch} expects 16-bit PIO, got {cur.get('pio_word_bits')}")
                pos = 2 * int(cur["clocked"])
                count = min(int(cur["tx_queued"]), 64 - int(cur["rx_queued"]))
                if pos + 2 * count > FRAME_BYTES:
                    raise ValueError(f"MCU ch{ch} clock overflows 256-B frame")
                if ch == 0:
                    incoming = bytes(2 * count)
                else:
                    if "rx_ptr" not in pending["row"] or pos != pending["position"]:
                        raise ValueError("MCU ch1 RX position mismatch")
                    incoming = pending["frame"][pos : pos + 2 * count]

                self.sess.qmp.qom_set("/machine", "serial-clock", f"{ch}:" + incoming.hex())
                last_tx = bytes.fromhex(str(self.sess.qmp.qom_get("/machine", "serial-last-tx")))
                pending["wire"] += last_tx
                if ch == 1:
                    pending["position"] = pos + 2 * count
                    if pending["position"] == FRAME_BYTES:
                        assert self.sess.qt is not None
                        self.sess.qt.write_u32(GPIO_DIR_STATUS_ADDR, self.sess.qt.read_u32(GPIO_DIR_STATUS_ADDR) & ~8)
                elif len(pending["wire"]) == FRAME_BYTES:
                    row = pending["row"]
                    if pending["wire"] != pending["expected_tx"] or (sum(pending["wire"]) & 0xFF) != 0xFF:
                        raise RuntimeError(f"MCU ch0 TX buffer/checksum mismatch on frame {row['index']}")
                    row.update(family=pending["wire"][0], route=pending["wire"][1], type=pending["wire"][8])
        return stopped


class ObservedMcuPeer(McuPeer):
    """McuPeer with persistent observation points (single-stepped & re-armed) and hit budgets."""

    def __init__(
        self,
        *args: Any,
        max_observer_hits: int = 4000,
        max_hits_per_point: int = 128,
        **kwargs: Any,
    ) -> None:
        super().__init__(*args, **kwargs)
        # Debugger breakpoints on remapped pages are skipped on the ram-injector
        # route; the skipped arms are recorded here for the receipt.
        self.skipped_remapped: list[dict[str, Any]] = []
        self.persistent: dict[int, str] = {}
        self.point_hit_counts: dict[int, int] = {}
        self.capped_points: list[str] = []
        self.max_observer_hits = max_observer_hits
        self.max_hits_per_point = max_hits_per_point
        self.observer_budget_exceeded = False

    def arm_persistent(self, pc: int, label: str) -> None:
        if not label.startswith("diag_"):
            raise ValueError("Persistent observers must use read-only 'diag_' labels")
        if pc in self.points and pc not in self.persistent:
            return
        self.persistent[pc] = label
        self.arm(pc, label)

    def hit_counts(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for hit in self.observer_hits:
            label = str(hit.get("label"))
            counts[label] = counts.get(label, 0) + 1
        return counts

    def _should_rearm_after_hit(self, pc: int, label: str) -> bool:
        if super()._should_rearm_after_hit(pc, label):
            return True
        if pc not in self.persistent:
            return False
        self.point_hit_counts[pc] = self.point_hit_counts.get(pc, 0) + 1
        if len(self.observer_hits) >= self.max_observer_hits:
            if not self.observer_budget_exceeded:
                self.observer_budget_exceeded = True
                for p in list(self.persistent.keys()):
                    self.disarm(p)
                self.persistent.clear()
            return False
        if self.point_hit_counts[pc] >= self.max_hits_per_point:
            self.persistent.pop(pc, None)
            if label not in self.capped_points:
                self.capped_points.append(label)
            return False
        return True

    def _on_rearm_skipped(self, pc: int, label: str) -> None:
        self.persistent.pop(pc, None)


def boot_to_mcu_peer(
    sess: QemuSession,
    *,
    pins: dict[str, int],
    settle_seconds: float,
    screen_dir: Path | None,
    lens_status_reply: bool = False,
    battery_query_reply: bool = True,
    initial_selectors: dict[int, int] | None = None,
    peer_class: type[McuPeer] = McuPeer,
) -> tuple[McuPeer, list[SerialWritePeer], dict[str, Any]]:
    """Run entry -> initial settle -> power -> battery, then instantiate McuPeer + WritePeers."""
    assert sess.qmp is not None and sess.qt is not None

    cpu, hit_pc, hit_label, _ = sess.wait_for_bp(
        {ENTRY_PC: "entry", FAULT_PC: "fault"}, timeout_sec=10.0, disarm_on_hit=True
    )
    if hit_label != "entry":
        raise RuntimeError(f"Fault before entry: {hit_pc:#x}")

    settle_info = settle_host(sess, settle_seconds)

    pwr_frame = power_status_frame({0x1C: 2})
    deliver_channel1_frame(sess, pwr_frame, pins, timeout_sec=20.0)
    _, _, label, regs_pwr = sess.wait_for_bp(
        {pins["power_event_consumer"]: "power_event_consumer", FAULT_PC: "fault"},
        timeout_sec=20.0,
        disarm_on_hit=True,
    )
    if label != "power_event_consumer" or regs_pwr.get("X00") != 0x05020101:
        raise RuntimeError(f"Power consumer check failed: label={label}, X00={regs_pwr.get('X00')!r}")

    pre_bat = settle_host(sess, 1.0)
    bat_body = bytearray(112)
    bat_body[0] = 3
    bat_body[4] = 0
    bat_frame = battery_status_frame(0)
    deliver_channel1_frame(sess, bat_frame, pins, timeout_sec=20.0)
    _, _, label, regs_bat = sess.wait_for_bp(
        {pins["battery_callback"]: "battery_callback", FAULT_PC: "fault"},
        timeout_sec=20.0,
        disarm_on_hit=True,
    )
    if label != "battery_callback" or regs_bat.get("X00") != 0x430E0001:
        raise RuntimeError(f"Battery consumer check failed: label={label}, X00={regs_bat.get('X00')!r}")

    peer = peer_class(
        sess,
        pins,
        battery_body=bytes(bat_body),
        screen_dir=screen_dir,
        lens_status_reply=lens_status_reply,
        battery_query_reply=battery_query_reply,
    )
    # Seed RTC status (family 7) and initial released key input (family 2)
    # Append to pending so TX (IRQ 25) runs first cleanly before RX begins.
    rtc_body = rtc_status_body(2026, 10, 10, 12, 34, 56)
    rtc_frame = rtc_status_frame(2026, 10, 10, 12, 34, 56)
    peer.pending.append((7, rtc_body, rtc_frame))
    key_init = key_input_body((), selectors=initial_selectors)
    peer.pending.append((2, key_init, encode_frames(key_init, family=2)[0]))

    write_peers = [
        SerialWritePeer(sess, channel=8, wire_bits=8, object_base=pins["serial_objects"], allow_dummy_rx=False),
        SerialWritePeer(sess, channel=9, wire_bits=9, object_base=pins["serial_objects"], allow_dummy_rx=True),
    ]
    boot_meta = {
        "settle_initial": settle_info,
        "settle_pre_battery": pre_bat,
        "power_x00": hex(regs_pwr.get("X00", 0)),
        "battery_x00": hex(regs_bat.get("X00", 0)),
    }
    return peer, write_peers, boot_meta


def _service_tick_ex(
    sess: QemuSession,
    peer: McuPeer,
    write_peers: list[SerialWritePeer],
    pulse_driver: StatusPulseDriver | None,
    *,
    fetch_scanout: bool = True,
) -> tuple[int, bool]:
    """Service one poll tick and return `(scanout_frames, activity_handled)`."""
    assert sess.qmp is not None
    if sess.stderr_unknown_lines():
        raise RuntimeError("Z9_UNKNOWN encountered in MCU peer loop")

    status = sess.qmp.query_status()
    was_stopped = not status["running"]
    if was_stopped:
        handled = peer.handle_stop()
        if not handled:
            pcs = {f"cpu{i}": hex(parse_registers(sess.qmp.hmp("info registers", i)).get("PC", 0)) for i in range(sess.smp)}
            raise RuntimeError(f"Unrecognized debug stop in peer loop: {pcs}")
        sess.qmp.cont()

    if pulse_driver is not None:
        pulse_driver.tick()

    channels = sess.qmp.qom_get_json("/machine", "serial-state")
    clock_stopped = peer.clock_if_ready(channels)
    for wp in write_peers:
        clock_stopped = wp.clock_if_ready(channels[wp.channel], resume=False) or clock_stopped
    if clock_stopped:
        st2 = sess.qmp.query_status()
        if not st2["running"]:
            peer.handle_stop()
        sess.qmp.cont()

    frames = 0
    if fetch_scanout:
        scanout = sess.qmp.qom_get_json("/machine", "engine1548-scanout-state")
        frames = int(scanout.get("frames", 0))
    return frames, bool(was_stopped or clock_stopped)


def _service_tick(
    sess: QemuSession,
    peer: McuPeer,
    write_peers: list[SerialWritePeer],
    pulse_driver: StatusPulseDriver | None,
) -> int:
    """Service one poll tick of stops, QOM pulses, serial clocks, and return current scanout frames."""
    return _service_tick_ex(sess, peer, write_peers, pulse_driver, fetch_scanout=True)[0]


def run_firmware_version_auto_nav(
    sess: QemuSession,
    peer: McuPeer,
    write_peers: list[SerialWritePeer],
    *,
    max_seconds: float,
    pulse_driver: StatusPulseDriver | None,
    work_dir: Path,
    nav_trace_out: list[dict[str, Any]] | None = None,
    delivered_keys_out: list[dict[str, Any]] | None = None,
    on_ui_ready: Any = None,
    visual_page_sha256: str | None = None,
) -> dict[str, Any]:
    """LCD-guided MENU navigation to the Firmware version page (Setup Menu Row 50)."""
    assert sess.qmp is not None
    wall_start = time.monotonic()
    deadline = wall_start + max_seconds
    ui_ready_at: float | None = None
    visible_ui_ready_virtual_ns: int | None = None
    delivered_keys: list[dict[str, Any]] = delivered_keys_out if delivered_keys_out is not None else []
    nav_trace: list[dict[str, Any]] = nav_trace_out if nav_trace_out is not None else []
    probe_path = work_dir / "nav_probe.ppm"
    max_total_keys = 80

    def _service_step(duration_sec: float, *, stop_on_page_hit: bool = True) -> int:
        step_end = min(deadline, time.monotonic() + duration_sec)
        frames = 0
        while time.monotonic() < step_end:
            frames = _service_tick(sess, peer, write_peers, pulse_driver)
            if stop_on_page_hit and peer.page_pin_hit is not None:
                break
            time.sleep(0.005)
        return frames

    def _service_virtual(
        virtual_sec: float, max_host_sec: float = 4.0, *, stop_on_page_hit: bool = True
    ) -> int:
        start_vns = sess.virtual_ns()
        target_vns = start_vns + int(virtual_sec * 1e9)
        host_end = min(deadline, time.monotonic() + max_host_sec)
        frames = 0
        while time.monotonic() < host_end and sess.virtual_ns() < target_vns:
            frames = _service_tick(sess, peer, write_peers, pulse_driver)
            if stop_on_page_hit and peer.page_pin_hit is not None:
                break
            time.sleep(0.002)
        return frames

    def _probe_screen() -> tuple[Path, str, dict[str, Any], dict[str, Any]]:
        assert sess.qmp is not None
        st = sess.qmp.query_status()
        if st["running"]:
            sess.qmp.stop()
            peer.handle_stop()
        sess.qmp.screendump(probe_path)
        sha = hashlib.sha256(probe_path.read_bytes()).hexdigest()
        px = _analyze_ppm_pixels(probe_path)
        hl = _detect_menu_highlight(probe_path)
        sess.qmp.cont()
        return probe_path, sha, px, hl

    def _wait_rx_idle(timeout_sec: float = 5.0) -> None:
        wait_end = min(deadline, time.monotonic() + timeout_sec)
        while time.monotonic() < wait_end and (peer.pending or peer.rx is not None or peer.rx_retiring):
            _service_tick(sess, peer, write_peers, pulse_driver)
            if peer.page_pin_hit is not None:
                break
            time.sleep(0.005)

    def _enqueue_key(label: str, pressed: Iterable[str]) -> None:
        assert sess.qmp is not None
        body = key_input_body(pressed)
        frame = encode_frames(body, family=2)[0]
        st = sess.qmp.query_status()
        if st["running"]:
            sess.qmp.stop()
            peer.handle_stop()
        peer.enqueue_frame(2, body, frame)
        sess.qmp.cont()
        delivered_keys.append({"index": len(delivered_keys), "label": label, "virtual_ns": sess.virtual_ns()})

    def _send_key_and_settle(key_name: str, prev_sha: str, step_idx: int) -> dict[str, Any]:
        assert sess.qmp is not None
        _wait_rx_idle(5.0)
        _enqueue_key(f"{key_name}-press", (key_name,))
        _service_virtual(0.35, max_host_sec=4.0)
        _wait_rx_idle(5.0)
        _enqueue_key(f"{key_name}-release", ())

        release_t0 = time.monotonic()
        settle_end = min(deadline, release_t0 + 2.5)
        sha = prev_sha
        hl: dict[str, Any] = {"active_tab": None, "active_row": None}
        while time.monotonic() < settle_end:
            _service_step(0.35)
            if peer.page_pin_hit is not None:
                break
            _, sha, _px, hl = _probe_screen()
            if sha != prev_sha and (time.monotonic() - release_t0) >= 0.6:
                break

        if peer.page_pin_hit is None and (step_idx <= 12 or key_name != "down" or step_idx % 10 == 0):
            st = sess.qmp.query_status()
            if st["running"]:
                sess.qmp.stop()
                peer.handle_stop()
            peer._capture_screen(f"key_{step_idx:02d}_{key_name}")
            sess.qmp.cont()

        if (
            peer.page_pin_hit is None
            and visual_page_sha256 is not None
            and sha == visual_page_sha256
        ):
            # The RAM route cannot trust post-chain code breakpoints. Accept
            # only the byte-exact page image already qualified by the D4 BP run.
            st = sess.qmp.query_status()
            if st["running"]:
                sess.qmp.stop()
                peer.handle_stop()
            page_scr = peer._capture_screen("firmware_version_page_visual")
            peer.page_pin_hit = {
                "cpu": None,
                "pc": hex(peer.pins["firmware_version_page"]),
                "lr": None,
                "x00": None,
                "virtual_ns": sess.virtual_ns(),
                "source": "d4-byte-exact-visual-proof",
                "sha256": sha,
                "screen": page_scr,
            }
            sess.qmp.cont()

        rec = {
            "step": step_idx,
            "key": key_name,
            "sha256": sha,
            "active_tab": hl.get("active_tab"),
            "active_row": hl.get("active_row"),
            "page_hit": peer.page_pin_hit is not None,
            "virtual_ns": sess.virtual_ns(),
        }
        nav_trace.append(rec)
        return rec

    sess.qmp.cont()
    try:
        # 1. Wait for visible shooting HUD
        visible_deadline: float | None = None
        cur_sha = ""
        cur_hl: dict[str, Any] = {"active_tab": None, "active_row": None}
        while time.monotonic() < deadline:
            frames = _service_step(0.5)
            if peer.ui_activated and peer.dsi_display_on and ui_ready_at is None:
                ui_ready_at = time.monotonic()
                visible_deadline = min(deadline, ui_ready_at + 45.0)
            if ui_ready_at is not None and frames >= 2:
                _, cur_sha, px, cur_hl = _probe_screen()
                if px.get("visible_ui_ready") is True:
                    if on_ui_ready is not None:
                        on_ui_ready()
                    st = sess.qmp.query_status()
                    if st["running"]:
                        sess.qmp.stop()
                        peer.handle_stop()
                    peer._capture_screen("ui_visible_ready")
                    visible_ui_ready_virtual_ns = sess.virtual_ns()
                    sess.qmp.cont()
                    break
                if visible_deadline is not None and time.monotonic() >= visible_deadline:
                    raise RuntimeError(f"Shooting UI did not become visibly ready within 45s: {px}")
        if visible_ui_ready_virtual_ns is None:
            raise RuntimeError("Timed out before shooting UI became visibly ready")

        _service_step(1.5)
        step_idx = 1

        def _do_key(name: str) -> dict[str, Any]:
            nonlocal step_idx, cur_sha, cur_hl
            if step_idx > max_total_keys:
                raise RuntimeError(f"Auto-navigation exceeded {max_total_keys} keys without Firmware version hit")
            res = _send_key_and_settle(name, cur_sha, step_idx)
            cur_sha = str(res["sha256"])
            cur_hl = {"active_tab": res["active_tab"], "active_row": res["active_row"]}
            step_idx += 1
            return res

        # 2. Open MENU (retry until either left rail or an item row highlights yellow)
        res = {
            "step": 0,
            "key": "init",
            "sha256": cur_sha,
            "active_tab": cur_hl.get("active_tab"),
            "active_row": cur_hl.get("active_row"),
            "page_hit": peer.page_pin_hit is not None,
            "virtual_ns": sess.virtual_ns(),
        }
        for attempt in range(10):
            if peer.page_pin_hit is not None or res["active_tab"] is not None or res["active_row"] is not None:
                break
            if attempt == 5:
                _service_virtual(2.0, max_host_sec=8.0)
            res = _do_key("menu")
        if peer.page_pin_hit is None and res["active_tab"] is None and res["active_row"] is None:
            raise RuntimeError(f"MENU did not open after retries: last={res}")

        # 3. Focus Left Tab Rail (send `left` while focus sits on an item row)
        for _ in range(3):
            if peer.page_pin_hit is not None or res["active_tab"] is not None:
                break
            res = _do_key("left")
        if peer.page_pin_hit is None and res["active_tab"] is None:
            raise RuntimeError(f"Could not focus left menu tab rail: last={res}")

        # 4. Select Tab 4 (SETUP MENU)
        tab_steps = 0
        while peer.page_pin_hit is None and res["active_tab"] != 4:
            if res["active_tab"] is None or tab_steps >= 7:
                raise RuntimeError(f"Failed reaching Setup Tab 4: trace={nav_trace[-4:]}")
            key_dir = "down" if int(res["active_tab"]) < 4 else "up"
            res = _do_key(key_dir)
            tab_steps += 1

        # 5. Enter SETUP MENU item list (Row 0)
        if peer.page_pin_hit is None:
            res = _do_key("right")

        # 6. Jump to Firmware version (Row 50, bottom of Setup Menu)
        if peer.page_pin_hit is None:
            res = _do_key("up")
            if peer.page_pin_hit is None:
                if res["active_row"] is not None and res["active_row"] != 0:
                    res = _do_key("right")
                    if peer.page_pin_hit is None:
                        _do_key("center")
                else:
                    same_sha_streak = 0
                    prev_walk_sha = res["sha256"]
                    for _ in range(56):
                        if peer.page_pin_hit is not None:
                            break
                        res = _do_key("down")
                        if res["sha256"] == prev_walk_sha:
                            same_sha_streak += 1
                            if same_sha_streak >= 2:
                                break
                        else:
                            same_sha_streak = 0
                        prev_walk_sha = res["sha256"]
                    if peer.page_pin_hit is None:
                        res = _do_key("right")
                    if peer.page_pin_hit is None:
                        _do_key("center")

        # 7. Post-hit paint settle with tripwires still armed
        if peer.page_pin_hit is not None:
            hit_scanout = sess.qmp.qom_get_json("/machine", "engine1548-scanout-state")
            page_hit_frames = int(hit_scanout.get("frames", 0))
            grace_end = min(deadline, time.monotonic() + 4.0)
            while time.monotonic() < grace_end:
                frames = _service_step(0.25, stop_on_page_hit=False)
                if frames >= page_hit_frames + 15:
                    break
    finally:
        st_final = sess.qmp.query_status()
        if st_final["running"]:
            sess.qmp.stop()
        peer.handle_stop()

    return {
        "delivered_keys": delivered_keys,
        "nav_trace": nav_trace,
        "ui_ready_elapsed": (round(ui_ready_at - wall_start, 4) if ui_ready_at else None),
        "visible_ui_ready_virtual_ns": visible_ui_ready_virtual_ns,
    }


def run_peer_loop(
    sess: QemuSession,
    peer: McuPeer,
    write_peers: list[SerialWritePeer],
    *,
    max_seconds: float,
    post_ui_grace_seconds: float = 5.0,
    key_bodies: list[tuple[str, bytes]] | None = None,
    key_interval_sec: float = 1.2,
    pulse_driver: StatusPulseDriver | None = None,
) -> dict[str, Any]:
    """Service MCU/display/observers continuously up to `max_seconds` of host time."""
    assert sess.qmp is not None
    wall_start = time.monotonic()
    deadline = wall_start + max_seconds
    ui_ready_at: float | None = None
    next_key_at: float | None = None
    key_idx = 0
    last_release_dumped_idx = -1
    page_hit_at: float | None = None
    page_hit_frames: int | None = None
    keys_exhausted_at: float | None = None
    delivered_keys: list[dict[str, Any]] = []

    sess.qmp.cont()
    try:
        while time.monotonic() < deadline:
            scanout_frames = _service_tick(sess, peer, write_peers, pulse_driver)

            if peer.ui_activated and peer.dsi_display_on and ui_ready_at is None:
                ui_ready_at = time.monotonic()

            if key_bodies is not None:
                if ui_ready_at is not None and next_key_at is None and scanout_frames >= 2:
                    next_key_at = time.monotonic() + 1.0

                if peer.page_pin_hit is not None:
                    if page_hit_at is None:
                        page_hit_at = time.monotonic()
                        page_hit_frames = scanout_frames
                    assert page_hit_frames is not None
                    if scanout_frames >= page_hit_frames + 3 or (time.monotonic() - page_hit_at) >= post_ui_grace_seconds:
                        break
                elif next_key_at is not None and key_idx < len(key_bodies) and time.monotonic() >= next_key_at:
                    if not peer.pending and peer.rx is None and not peer.rx_retiring:
                        if key_idx > 0 and delivered_keys[-1]["label"].endswith("-release") and last_release_dumped_idx != key_idx:
                            peer.sess.qmp.stop()
                            peer._capture_screen(f"key_{key_idx:02d}_{delivered_keys[-1]['label']}")
                            peer.sess.qmp.cont()
                            last_release_dumped_idx = key_idx
                        lbl, body = key_bodies[key_idx]
                        frame = encode_frames(body, family=2)[0]
                        peer.sess.qmp.stop()
                        peer.enqueue_frame(2, body, frame)
                        peer.sess.qmp.cont()
                        delivered_keys.append({"index": key_idx, "label": lbl, "virtual_ns": sess.virtual_ns()})
                        key_idx += 1
                        next_key_at = time.monotonic() + key_interval_sec
                elif next_key_at is not None and key_idx >= len(key_bodies):
                    idle_queues = not peer.pending and peer.rx is None and not peer.rx_retiring
                    if idle_queues:
                        if keys_exhausted_at is None:
                            keys_exhausted_at = time.monotonic()
                        elif time.monotonic() - keys_exhausted_at >= post_ui_grace_seconds:
                            if delivered_keys and delivered_keys[-1]["label"].endswith("-release") and last_release_dumped_idx != key_idx:
                                peer.sess.qmp.stop()
                                peer._capture_screen(f"key_{key_idx:02d}_{delivered_keys[-1]['label']}")
                                peer.sess.qmp.cont()
                                last_release_dumped_idx = key_idx
                            break
            elif ui_ready_at is not None:
                idle_queues = not peer.pending and peer.rx is None and not peer.rx_retiring
                if idle_queues and scanout_frames >= 2 and (time.monotonic() - ui_ready_at) >= post_ui_grace_seconds:
                    break

            time.sleep(0.005)
    finally:
        st_final = sess.qmp.query_status()
        if st_final["running"]:
            sess.qmp.stop()
        peer.handle_stop()

    return {
        "delivered_keys": delivered_keys,
        "ui_ready_elapsed": (round(ui_ready_at - wall_start, 4) if ui_ready_at else None),
    }


def _read_ui_ram_status(sess: QemuSession) -> dict[str, Any]:
    """Read key UI/app/orientation/ready RAM cells from guest RAM."""
    assert sess.qt is not None
    sel = sess.qt.read_u32(0xA0360A0C0)
    rb = sess.qt.read_bytes(0xA03F186B8, 0xA0)
    ui_ram_status: dict[str, Any] = {
        "ui_alert_resource_status_0xa03772eb4": hex(sess.qt.read_u32(0xA03772EB4)),
        "ui_view_guard_0xa035cdb00": hex(sess.qt.read_u32(0xA035CDB00)),
        "ui_view_selector_0xa0360a0c0": hex(sel),
        "ui_collection_key_0xa028378bc": hex(sess.qt.read_u32(0xA028378BC)),
        "ui_collection_ptr_0xa03605da8": hex(sess.qt.read_u64(0xA03605DA8)),
        "app_state_0xa0282fc78": hex(sess.qt.read_u32(0xA0282FC78)),
        "app_boot_mask_0xa02830074": hex(sess.qt.read_u32(0xA02830074)),
        "capture_ctrl_state_0xa03f102a8": hex(sess.qt.read_u32(0xA03F102A8)),
        "capture_ctrl_prev_0xa03f102ac": hex(sess.qt.read_u32(0xA03F102AC)),
        "orientation_status_words": [hex(x) for x in struct.unpack("<6I", sess.qt.read_bytes(0xA030F4250, 24))],
        "orientation_ctx_ptrs": [hex(x) for x in struct.unpack("<3Q", sess.qt.read_bytes(0xA030F44B0, 24))],
        "ready_bitmap": {
            "backing_words": {
                hex(off): hex(struct.unpack_from("<I", rb, off)[0])
                for off in (0x0C, 0x10, 0x28, 0x2C, 0x40, 0x44, 0x58, 0x70)
            },
            "callback": hex(struct.unpack_from("<Q", rb, 0x88)[0]),
            "notify_mask": hex(struct.unpack_from("<I", rb, 0x90)[0]),
            "empty_group5": rb[0x94],
            "empty_group8": rb[0x98],
        },
    }
    if sel <= 0x24:
        ui_ram_status["selected_view_obj"] = hex(sess.qt.read_u64(0xA03609F98 + sel * 8))
    return ui_ram_status


def _read_final_cpu_pcs(sess: QemuSession) -> dict[str, dict[str, str]]:
    """Read PC and LR for each guest CPU via HMP."""
    assert sess.qmp is not None
    final_cpu_pcs: dict[str, dict[str, str]] = {}
    for cpu_idx in range(sess.smp):
        regs = parse_registers(sess.qmp.hmp("info registers", cpu_idx))
        final_cpu_pcs[f"cpu{cpu_idx}"] = {
            "pc": hex(regs.get("PC", 0)),
            "lr": hex(regs.get("X30", 0)),
        }
    return final_cpu_pcs


def _collect_peer_telemetry(
    sess: QemuSession,
    peer: McuPeer | None,
    write_peers: list[SerialWritePeer],
    pulse_driver: StatusPulseDriver | None,
    bundle: dict[str, Any] | None,
    boot_meta: dict[str, Any] | None,
    injection_meta: dict[str, Any] | None,
) -> dict[str, Any]:
    """Collect MCU/QOM/RAM/bundle state safely inside an open `QemuSession`."""
    ctrl_after = None
    mmu_after = None
    if bundle is not None and sess.qt is not None:
        from tools.zr_b5_live_hooks import (  # noqa: E402
            MMU_CTX_ADDR,
            MMU_CTX_SIZE,
            _decode_mmu_ctx,
            _read_ctrl_block,
        )

        ctrl_after = _read_ctrl_block(sess, int(bundle["og_ctrl_addr"], 16))
        mmu_after = _decode_mmu_ctx(sess.qt.read_bytes(MMU_CTX_ADDR, MMU_CTX_SIZE))

    ui_ram_status: dict[str, Any] | None = None
    if sess.qt is not None:
        ui_ram_status = _read_ui_ram_status(sess)

    final_cpu_pcs: dict[str, Any] | None = None
    if sess.qmp is not None:
        final_cpu_pcs = _read_final_cpu_pcs(sess)

    out: dict[str, Any] = {
        "boot": boot_meta,
        "injection": injection_meta,
        "ctrl_after": ctrl_after,
        "mmu_ctx_after": mmu_after,
        "pulse_counts": pulse_driver.pulse_counts if pulse_driver is not None else {},
        "write_peers": [
            {"channel": wp.channel, "batches": wp.batches, "total_words": wp.total_words}
            for wp in write_peers
        ],
        "final_cpu_pcs": final_cpu_pcs,
        "ui_ram_status": ui_ram_status,
        "stderr_diagnostics": _scan_stderr_diagnostics(sess.stderr_path),
        "virtual_ns": sess.virtual_ns(),
    }
    if peer is not None:
        out.update(
            {
                "ui_view_activate_hit": peer.ui_activated,
                "dsi_display_on_hit": peer.dsi_display_on,
                "page_pin_hit": peer.page_pin_hit,
                "tripwire_hit": peer.tripwire_hit,
                "fault_hit": peer.fault_hit,
                "tx_count": len(peer.tx_records),
                "rx_count": len(peer.rx_records),
                "tx_summary": [
                    {
                        "index": r["index"],
                        "family": r.get("family"),
                        "route": r.get("route"),
                        "type": r.get("type"),
                        "complete": r["complete"],
                    }
                    for r in peer.tx_records
                ],
                "rx_summary": [
                    {
                        "index": r["index"],
                        "family": r["family"],
                        "type": r["type"],
                        "complete": r["complete"],
                    }
                    for r in peer.rx_records
                ],
                "mode_consumers": peer.mode_consumers,
                "config_consumers": peer.config_consumers,
                "lens_consumers": peer.lens_consumers,
                "battery_query_replies": len(peer.battery_query_replies),
                "observer_hits": peer.observer_hits,
                "screens": peer.screens,
            }
        )
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="D2.4/D2.5 Shooting UI & Firmware Version bring-up via continuous MCU peer")
    ap.add_argument("--mode", choices=("shooting-ui", "firmware-version"), default="shooting-ui")
    ap.add_argument("--keys", default="auto")
    ap.add_argument("--key-interval", type=float, default=1.2)
    ap.add_argument("--extra-fixtures", action=argparse.BooleanOptionalAction, default=True)
    ap.add_argument("--lens-status-reply", action="store_true")
    ap.add_argument("--qemu", type=Path, required=True)
    ap.add_argument("--firmware", type=Path, required=True)
    ap.add_argument("--roms-dir", type=Path, required=True)
    ap.add_argument("--manifest", type=Path, required=True)
    ap.add_argument("--work-dir", type=Path, required=True)
    ap.add_argument("--receipt", type=Path, required=True)
    ap.add_argument("--screens-dir", type=Path, required=True)
    ap.add_argument("--settle-seconds", type=float, default=20.0)
    ap.add_argument("--max-peer-seconds", type=float, default=180.0)
    ap.add_argument("--post-ui-grace", type=float, default=5.0)
    ap.add_argument("--diagnose-observers", action="store_true")
    ap.add_argument("--rom-profile", choices=("ui", "all"), default="ui")
    ap.add_argument("--rom-ids", default=None, help="Comma-separated hex/int ROM IDs to load (overrides --rom-profile)")
    ap.add_argument("--bundle", type=Path, default=None, help="Optional OG patch_bundle.json to inject into RAM")
    ap.add_argument(
        "--ram-injector-plan",
        type=Path,
        default=None,
        help="apply this Step 2 RAM-only plan (build/ram-injector) instead of injecting "
        "the bundle into copy1 RAM",
    )
    ap.add_argument("--safe-mode", action="store_true", help="With --bundle: set safe_mode=1")
    ap.add_argument("--apply-via-qtest", action="store_true",
                    help="Apply the RAM-only plan with QTest instead of gdb writes")
    ap.add_argument("--defer-chain", action="store_true",
                    help="Write the trigger and run the stub after the visible UI is ready")
    ap.add_argument(
        "--virtual-pulse-clock",
        action="store_true",
        help="Drive StatusPulseDriver from guest virtual_ns (period_sec=0.02)",
    )
    args = ap.parse_args(argv)

    bundle = json.loads(args.bundle.read_text(encoding="utf-8")) if args.bundle else None

    include_ids: set[int] | None
    if args.rom_ids:
        include_ids = {int(tok.strip(), 0) for tok in args.rom_ids.split(",") if tok.strip()}
    elif args.rom_profile == "ui":
        include_ids = set(UI_ROM_IDS)
    else:
        include_ids = None

    is_fw_ver = args.mode == "firmware-version"
    use_auto_nav = is_fw_ver and args.keys.strip().lower() == "auto"
    key_bodies = (
        None
        if (not is_fw_ver or use_auto_nav)
        else key_sequence_bodies([k.strip() for k in args.keys.split(",") if k.strip()])
    )

    receipt: dict[str, Any] = {
        "schema": "d2-5-update-page/1" if is_fw_ver else "d2-4-shooting-ui/1",
        "mode": args.mode,
        "patched": bool(bundle),
        "safe_mode": bool(args.safe_mode),
        "rom_profile": args.rom_profile,
        "rom_ids": sorted(hex(x) for x in include_ids) if include_ids is not None else "all",
        "limits": ZR_LIMITS_NOTE,
        "passed": False,
    }
    wall_t0 = time.monotonic()

    nav_trace_live: list[dict[str, Any]] = []
    delivered_keys_live: list[dict[str, Any]] = []
    boot_meta: dict[str, Any] | None = None
    injection_meta: dict[str, Any] | None = None
    peer: McuPeer | None = None
    write_peers: list[SerialWritePeer] = []
    pulse_driver: StatusPulseDriver | None = None
    try:
        with QemuSession(
            qemu_bin=args.qemu,
            firmware=args.firmware,
            roms_dir=args.roms_dir,
            manifest_path=args.manifest,
            work_dir=args.work_dir,
            extra_machine_props=ZR_UI_EXTRA_FIXTURES if args.extra_fixtures else "",
            include_ids=include_ids,
        ) as sess:
            try:
                peer, write_peers, boot_meta = boot_to_mcu_peer(
                    sess,
                    pins=C200_PEER_PINS,
                    settle_seconds=args.settle_seconds,
                    screen_dir=args.screens_dir,
                    lens_status_reply=args.lens_status_reply,
                )
                if bundle is not None and args.ram_injector_plan is None:
                    from tools.zr_b5_live_hooks import (  # noqa: E402
                        MMU_CTX_ADDR,
                        MMU_CTX_SIZE,
                        _decode_mmu_ctx,
                        _inject_bundle,
                    )

                    assert sess.qt is not None
                    injection_meta = _inject_bundle(
                        sess, bundle, safe_mode=1 if args.safe_mode else 0
                    )
                    sess.qt.write_bytes(MMU_CTX_ADDR + 0x10, struct.pack("<I", 191))
                    mmu_limit = _decode_mmu_ctx(sess.qt.read_bytes(MMU_CTX_ADDR, MMU_CTX_SIZE))
                    if mmu_limit["total_pool_pages"] != 191 or not mmu_limit["page_191_allocated"]:
                        raise RuntimeError(f"Failed B6.0 limit reserve: {mmu_limit}")
                    injection_meta["mmu_ctx_after_limit_reserve"] = mmu_limit
                if args.ram_injector_plan is not None:
                    from tools.zr_b5_live_hooks import (  # noqa: E402
                        MMU_CTX_ADDR,
                        MMU_CTX_SIZE,
                        _decode_mmu_ctx,
                    )
                    from tools.zr_ram_injector_apply import (
                        _plan_layout,
                        apply_and_chain,
                        reserve_problem,
                    )

                    def _rearm_after_chain() -> None:
                        # This QEMU build cannot insert code breakpoints into
                        # the plan's remapped blocks. Keep all arms at call sites.
                        if not hasattr(peer, "skipped_remapped"):
                            peer.skipped_remapped = []
                        for pc, label in list(peer.points.items()):
                            if ((pc >> 21) & 0x1FF) in {3, 5, 7, 8, 9}:
                                peer.skipped_remapped.append(
                                    {"va": hex(pc), "label": label}
                                )
                                continue
                            peer.arm(pc, label)

                    assert sess.qt is not None
                    mmu_before = _decode_mmu_ctx(sess.qt.read_bytes(MMU_CTX_ADDR, MMU_CTX_SIZE))
                    ri_meta: dict[str, Any] = {"plan_dir": str(args.ram_injector_plan)}
                    receipt["ram_injector"] = ri_meta
                    apply_and_chain(
                        sess, args.ram_injector_plan, ri_meta,
                        firmware_path=args.firmware, bundle_path=args.bundle,
                        rearm_parked=True,
                        apply_via_qtest=args.apply_via_qtest,
                        defer_trigger=args.defer_chain,
                    )
                    _rearm_after_chain()
                    # Plan schema 2 keeps the stock pages below its limit page and
                    # reserves every page from the limit up to (and with) 191.
                    mmu_raw = sess.qt.read_bytes(MMU_CTX_ADDR, 0x48)
                    mmu_limit = _decode_mmu_ctx(mmu_raw[:MMU_CTX_SIZE])
                    limit_page = _plan_layout(args.ram_injector_plan)["limit_page"]
                    problem = reserve_problem(mmu_raw, limit_page)
                    if problem is not None:
                        raise RuntimeError(
                            f"RAM-injector P0 reserve missing: {problem}; {mmu_limit}"
                        )
                    injection_meta = {
                        "mode": "ram-injector",
                        "injection_verified": bool(ri_meta["passed"]),
                        "mmu_ctx_before": mmu_before,
                        "mmu_ctx_after_limit_reserve": mmu_limit,
                        "apply": ri_meta["apply"],
                        "chain": ri_meta["chain"],
                        "remap": ri_meta["remap"],
                    }
                if is_fw_ver:
                    peer.arm(C200_PEER_PINS["firmware_version_page"], "firmware_version_page")
                    peer.arm(C200_PEER_PINS["tripwire_update_from_card"], "tripwire")
                    peer.arm(C200_PEER_PINS["tripwire_update_confirm"], "tripwire")
                if args.diagnose_observers:
                    peer.arm(0x40F39BA8, "diag_key_consumer_a")
                    peer.arm(0x40F3A1F4, "diag_key_consumer_b")
                    peer.arm(0x40F82624, "diag_ui_alert_resource_return")
                    peer.arm(0x40F739FC, "diag_app_entry_ready_cmp")
                    peer.arm(0x40F6B838, "diag_app_state_transition")
                    peer.arm(0x40F6AA28, "diag_boot_ui_ready_msg")
                    peer.arm(0x410C4B94, "diag_fault_list_append")
                    peer.arm(0x40E930C0, "diag_orientation_init_completed")
                    peer.arm(0x40E8FF08, "diag_orientation_init_failure")
                    peer.arm(0x40E8FD78, "diag_orientation_missing_params")
                    peer.arm(0x4047C204, "diag_ui_view_selector_write")
                    peer.arm(0x40439840, "diag_ui_collection_select")
                    peer.arm(0x411476BC, "diag_seq_watchdog_expired")
                    peer.arm(0x4114EB1C, "diag_seq_wait_failure")
                    peer.arm(0x40406348, "diag_ui_popup_request")
                    peer.arm(0x4024B648, "diag_graphics_secondary_geom")
                    peer.arm(0x411AC060, "diag_capture_ctrl_enter")

                on_ui_ready = None
                if args.defer_chain and args.ram_injector_plan is not None:
                    from tools.zr_ram_injector_apply import (
                        _invoke_stub,
                        verify_remap_live,
                        write_deferred_trigger,
                    )

                    chain_state: dict[str, Any] = {}

                    def on_ui_ready() -> None:
                        if chain_state.get("done"):
                            return
                        chain_state["trigger"] = write_deferred_trigger(
                            sess, args.ram_injector_plan
                        )
                        chain_state["chain"] = _invoke_stub(sess, rearm_parked=True)
                        receipt["deferred_chain"] = chain_state
                        _rearm_after_chain()
                        chain_state["done"] = True

                if args.extra_fixtures:
                    pulse_driver = (
                        StatusPulseDriver(sess, period_sec=0.02, virtual_clock=True)
                        if args.virtual_pulse_clock
                        else StatusPulseDriver(sess)
                    )
                if use_auto_nav:
                    loop_meta = run_firmware_version_auto_nav(
                        sess,
                        peer,
                        write_peers,
                        max_seconds=args.max_peer_seconds,
                        pulse_driver=pulse_driver,
                        work_dir=args.work_dir,
                        nav_trace_out=nav_trace_live,
                        delivered_keys_out=delivered_keys_live,
                        on_ui_ready=on_ui_ready,
                        visual_page_sha256=(
                            C200_FIRMWARE_VERSION_PAGE_SHA256
                            if args.ram_injector_plan is not None
                            else None
                        ),
                    )
                else:
                    loop_meta = run_peer_loop(
                        sess,
                        peer,
                        write_peers,
                        max_seconds=args.max_peer_seconds,
                        post_ui_grace_seconds=args.post_ui_grace,
                        key_bodies=key_bodies,
                        key_interval_sec=args.key_interval,
                        pulse_driver=pulse_driver,
                    )
                final_scr = peer._capture_screen("firmware_version_final" if is_fw_ver else "final")

                unknown = sess.stderr_unknown_lines()
                assert sess.qmp is not None and sess.qt is not None
                scanout = sess.qmp.qom_get_json("/machine", "engine1548-scanout-state")
                gfx = sess.qmp.qom_get_json("/machine", "graphics-state")
                zr_dsi = sess.qmp.qom_get_json("/machine", "zr-dsi-state")
                zr_lcd = sess.qmp.qom_get_json("/machine", "zr-lcd-control-state")
                zr_sec = sess.qmp.qom_get_json("/machine", "zr-secondary-state")
                zr_orient = sess.qmp.qom_get_json("/machine", "zr-orientation-state")

                injection_ok = True if injection_meta is None else bool(injection_meta.get("injection_verified"))
                if is_fw_ver:
                    passed = bool(
                        injection_ok
                        and peer.ui_activated
                        and peer.dsi_display_on
                        and peer.page_pin_hit is not None
                        and peer.tripwire_hit is None
                        and peer.fault_hit is None
                        and len(unknown) == 0
                        and final_scr is not None
                        and int(final_scr.get("bytes", 0)) > 1000
                    )
                else:
                    passed = bool(
                        injection_ok
                        and peer.ui_activated
                        and peer.dsi_display_on
                        and peer.fault_hit is None
                        and len(unknown) == 0
                    )

                if args.defer_chain and args.ram_injector_plan is not None:
                    # The deferred flow proves the remap after its UI loop (the
                    # video flow does the same, see tools/zr_video_record.py).
                    chain_state["remap"] = verify_remap_live(
                        sess,
                        args.ram_injector_plan,
                        firmware_path=args.firmware,
                        bundle_path=args.bundle,
                    )
                telemetry = _collect_peer_telemetry(
                    sess, peer, write_peers, pulse_driver, bundle, boot_meta, injection_meta
                )
                receipt.update(
                    {
                        "passed": passed,
                        "loop": loop_meta,
                        "unknown_count": len(unknown),
                        "unknown_lines": unknown[:20],
                        "final_screen": final_scr,
                        "engine1548_scanout": scanout,
                        "zr_dsi_state": zr_dsi,
                        "zr_lcd_control_state": zr_lcd,
                        "zr_secondary_state": zr_sec,
                        "zr_orientation_state": zr_orient,
                        "graphics_summary": {k: gfx.get(k) for k in ("words", "packets", "lut_words") if k in gfx},
                        "graphics_state": _summarize_graphics_state(gfx),
                        **telemetry,
                    }
                )
            except Exception:
                try:
                    receipt.update(
                        _collect_peer_telemetry(
                            sess, peer, write_peers, pulse_driver, bundle, boot_meta, injection_meta
                        )
                    )
                except Exception:
                    pass
                if delivered_keys_live:
                    receipt["delivered_keys"] = delivered_keys_live
                if nav_trace_live:
                    receipt["nav_trace"] = nav_trace_live
                raise
    except Exception as exc:
        receipt["error"] = repr(exc)
        if delivered_keys_live:
            receipt["delivered_keys"] = delivered_keys_live
        if nav_trace_live:
            receipt["nav_trace"] = nav_trace_live
    receipt["host_seconds"] = round(time.monotonic() - wall_t0, 4)

    args.receipt.parent.mkdir(parents=True, exist_ok=True)
    args.receipt.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    return 0 if receipt.get("passed") else 2


if __name__ == "__main__":
    raise SystemExit(main())
