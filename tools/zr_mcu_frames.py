#!/usr/bin/env python3
"""Clean-room EXPEED7 MCU 256-byte PIO transport frame encoder and builders.

Pure Python stdlib module. Builds validated 256-byte frames with LE16 body lengths,
240-byte fragment headers (0xFC count, 0xFD 1-based index), and 8-bit ones'-complement
sum-check bytes at 0xFF. Zero hardware/USB/emulator dependencies.
"""
from __future__ import annotations

import struct
from typing import Iterable

FRAME_BYTES = 256
FRAGMENT_MAX_BYTES = 240
CHANNEL_CAPACITIES: dict[int, int] = {1: 240, 2: 240, 3: 1500}

KEY_OFFSETS: dict[str, int] = {
    "menu": 67,
    "fn2": 60,
    "exp-mode": 14,
    "release-mode": 16,
    "i": 72,
    "left": 35,
    "right": 34,
    "up": 36,
    "down": 37,
    "center": 42,
    "half": 7,
    "full": 8,
    "movie": 9,
    "liveview": 88,
}


def compute_checksum(prefix: bytes) -> int:
    """Return 8-bit ones'-complement sum byte for the 255-byte prefix `[0..0xFE]`."""
    if len(prefix) != FRAME_BYTES - 1:
        raise ValueError(f"Expected {FRAME_BYTES - 1} prefix bytes, got {len(prefix)}")
    return (~sum(prefix)) & 0xFF


def verify_frame(frame: bytes) -> bool:
    """Return True iff frame is 256 bytes and all 256 bytes sum to 0xFF mod 256."""
    return len(frame) == FRAME_BYTES and (sum(frame) & 0xFF) == 0xFF


def encode_frames(body: bytes, *, family: int, channel: int = 1) -> list[bytes]:
    """Pack a variable-length body into one or more 256-byte transport frames."""
    if not 1 <= family <= 18:
        raise ValueError(f"Unsupported MCU frame family {family} (expected 1..18)")
    if channel not in CHANNEL_CAPACITIES:
        raise ValueError(f"Unsupported MCU channel {channel} (expected {sorted(CHANNEL_CAPACITIES)})")
    max_len = CHANNEL_CAPACITIES[channel]
    if not 0 < len(body) <= max_len:
        raise ValueError(f"Body length {len(body)} out of range 1..{max_len} for channel {channel}")

    count = (len(body) + FRAGMENT_MAX_BYTES - 1) // FRAGMENT_MAX_BYTES
    frames_out: list[bytes] = []
    for idx in range(count):
        pkt = bytearray(FRAME_BYTES)
        pkt[0] = family
        pkt[1] = channel
        struct.pack_into("<H", pkt, 2, len(body))
        frag = body[idx * FRAGMENT_MAX_BYTES : (idx + 1) * FRAGMENT_MAX_BYTES]
        pkt[8 : 8 + len(frag)] = frag
        pkt[0xFC] = count
        pkt[0xFD] = idx + 1
        pkt[0xFF] = (~sum(pkt[:0xFF])) & 0xFF
        frames_out.append(bytes(pkt))
    return frames_out


def power_status_body(changes: dict[int, int] | None = None) -> bytes:
    """Build 128-byte family-1 power/device status body (`body[0] = 3`)."""
    body = bytearray(128)
    body[0] = 3
    for offset, value in (changes or {}).items():
        if not 1 <= offset < len(body) or not 0 <= value <= 0xFF:
            raise ValueError(f"Invalid status offset/value: ({offset}, {value})")
        body[offset] = value
    return bytes(body)


def power_status_frame(changes: dict[int, int] | None = None, *, channel: int = 1) -> bytes:
    """Encode a 128-byte family-1 power status frame."""
    return encode_frames(power_status_body(changes), family=1, channel=channel)[0]


def battery_status_body(source_variant: int = 0) -> bytes:
    """Build 112-byte family-4 battery status body (`body[0] = 3`, `body[4] = source_variant`)."""
    if not 0 <= source_variant <= 0xFF:
        raise ValueError(f"Invalid battery source_variant {source_variant}")
    body = bytearray(112)
    body[0] = 3
    body[4] = source_variant
    return bytes(body)


def battery_status_frame(source_variant: int = 0, *, channel: int = 1) -> bytes:
    """Encode a 112-byte family-4 battery status frame."""
    return encode_frames(battery_status_body(source_variant), family=4, channel=channel)[0]


def rtc_status_body(
    year: int = 2026,
    month: int = 10,
    day: int = 10,
    hour: int = 12,
    minute: int = 34,
    second: int = 56,
    *,
    reset_flag: int = 0,
    auxiliary_status: int = 0,
) -> bytes:
    """Build 14-byte family-7 RTC status body."""
    if not 2000 <= year <= 2255:
        raise ValueError(f"RTC year {year} out of 2000..2255")
    if not (1 <= month <= 12 and 1 <= day <= 31 and 0 <= hour <= 23 and 0 <= minute <= 59 and 0 <= second <= 59):
        raise ValueError("Invalid RTC date/time field")
    if reset_flag not in (0, 1) or auxiliary_status not in range(4):
        raise ValueError("Invalid RTC reset_flag or auxiliary_status")
    body = bytearray(14)
    body[0] = 1
    body[4:10] = bytes((year - 2000, month - 1, day - 1, hour, minute, second))
    body[12] = reset_flag
    body[13] = auxiliary_status
    return bytes(body)


def rtc_status_frame(
    year: int = 2026,
    month: int = 10,
    day: int = 10,
    hour: int = 12,
    minute: int = 34,
    second: int = 56,
    *,
    reset_flag: int = 0,
    auxiliary_status: int = 0,
    channel: int = 1,
) -> bytes:
    """Encode a 14-byte family-7 RTC status frame."""
    body = rtc_status_body(
        year, month, day, hour, minute, second, reset_flag=reset_flag, auxiliary_status=auxiliary_status
    )
    return encode_frames(body, family=7, channel=channel)[0]


def key_input_body(
    pressed_keys: Iterable[str] = (),
    *,
    selectors: dict[int, int] | None = None,
) -> bytes:
    """Build 124-byte family-2 button/selector input body (`body[0] = 1`, `body[4] = 1`)."""
    body = bytearray(124)
    body[0] = 1
    body[4] = 1
    for off, val in (selectors or {}).items():
        if not 0 <= off < len(body) or not 0 <= val <= 0xFF:
            raise ValueError(f"Invalid selector offset/value: ({off}, {val})")
        body[off] = val
    for key in pressed_keys:
        if key not in KEY_OFFSETS:
            raise ValueError(f"Unknown key {key!r}; expected one of {sorted(KEY_OFFSETS)}")
        body[KEY_OFFSETS[key]] = 1
        if key == "full":
            body[KEY_OFFSETS["half"]] = 1
    return bytes(body)


def key_input_frame(
    pressed_keys: Iterable[str] = (),
    *,
    selectors: dict[int, int] | None = None,
    channel: int = 1,
) -> bytes:
    """Encode a 124-byte family-2 key input frame."""
    return encode_frames(key_input_body(pressed_keys, selectors=selectors), family=2, channel=channel)[0]


def key_sequence_bodies(
    keys: Iterable[str],
    *,
    selectors: dict[int, int] | None = None,
) -> list[tuple[str, bytes]]:
    """Build ordered `(label, 124-B body)` press and release pairs for key navigation."""
    seq: list[tuple[str, bytes]] = []
    for key in keys:
        seq.append((f"{key}-press", key_input_body((key,), selectors=selectors)))
        seq.append((f"{key}-release", key_input_body((), selectors=selectors)))
    return seq


def config_reply_body(status: int = 0) -> bytes:
    """Build 5-byte family-1 config reply body (`kind=5`)."""
    if not 0 <= status <= 0xFF:
        raise ValueError(f"Invalid config reply status {status}")
    return bytes((5, 0, 0, 0, status))


def config_reply_frame(status: int = 0, *, channel: int = 1) -> bytes:
    """Encode a 5-byte family-1 config reply frame."""
    return encode_frames(config_reply_body(status), family=1, channel=channel)[0]


def mode_reply_body(mode: int) -> bytes:
    """Build 5-byte family-1 mode reply body (`kind=9`, `0 <= mode < 12`)."""
    if not 0 <= mode < 12:
        raise ValueError(f"Mode {mode} out of range 0..11")
    return bytes((9, 0, 0, 0, mode))


def mode_reply_frame(mode: int, *, channel: int = 1) -> bytes:
    """Encode a 5-byte family-1 mode reply frame."""
    return encode_frames(mode_reply_body(mode), family=1, channel=channel)[0]


def lens_reply_body(kind: int, token: int = 0) -> bytes:
    """Build 16-byte family-13 lens reply (`0x81..0x85`)."""
    if kind not in (1, 2, 3, 4, 5):
        raise ValueError(f"Invalid lens reply kind {kind} (expected 1..5)")
    if not 0 <= token <= 0xFF:
        raise ValueError(f"Invalid lens reply token {token}")
    body = bytearray(16)
    body[0] = 0x80 | kind
    body[4] = token
    return bytes(body)


def lens_status_frame(token: int = 0, *, channel: int = 1) -> bytes:
    """Encode a 16-byte family-13 lens status (`0x85`) frame."""
    return encode_frames(lens_reply_body(5, token=token), family=13, channel=channel)[0]
