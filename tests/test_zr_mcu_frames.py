"""Unit tests for clean-room MCU 256-byte PIO transport frame builders."""
from __future__ import annotations

import pathlib
import struct
import sys

import pytest

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.zr_mcu_frames import (
    FRAME_BYTES,
    battery_status_frame,
    config_reply_frame,
    encode_frames,
    key_input_body,
    key_input_frame,
    key_sequence_bodies,
    lens_reply_body,
    lens_status_frame,
    mode_reply_frame,
    power_status_frame,
    rtc_status_frame,
    verify_frame,
)


@pytest.mark.parametrize(
    ("length", "channel", "expected_frags"),
    [
        (1, 1, 1),
        (128, 1, 1),
        (240, 1, 1),
        (241, 3, 2),
        (1500, 3, 7),
    ],
)
def test_encode_frames_fragmentation_headers_and_checksum(
    length: int, channel: int, expected_frags: int
) -> None:
    body = bytes((i & 0xFF) for i in range(length))
    frames = encode_frames(body, family=7, channel=channel)
    assert len(frames) == expected_frags

    reassembled = bytearray()
    for idx, frame in enumerate(frames):
        assert len(frame) == FRAME_BYTES
        assert verify_frame(frame) is True
        assert (sum(frame) & 0xFF) == 0xFF
        assert frame[0] == 7
        assert frame[1] == channel
        assert struct.unpack_from("<H", frame, 2)[0] == length
        assert frame[0xFC] == expected_frags
        assert frame[0xFD] == idx + 1
        frag_len = min(240, length - idx * 240)
        reassembled.extend(frame[8 : 8 + frag_len])
        # Corrupting 1 bit must fail checksum check
        bad = bytearray(frame)
        bad[8] ^= 1
        assert verify_frame(bytes(bad)) is False

    assert bytes(reassembled) == body


def test_encode_frames_validation() -> None:
    with pytest.raises(ValueError):
        encode_frames(b"", family=1, channel=1)
    with pytest.raises(ValueError):
        encode_frames(b"x" * 241, family=1, channel=1)
    with pytest.raises(ValueError):
        encode_frames(b"x" * 1501, family=1, channel=3)
    with pytest.raises(ValueError):
        encode_frames(b"x", family=0, channel=1)
    with pytest.raises(ValueError):
        encode_frames(b"x", family=19, channel=1)
    with pytest.raises(ValueError):
        encode_frames(b"x", family=1, channel=4)


def test_all_mcu_frame_builders() -> None:
    pwr = power_status_frame({0x1C: 2})
    assert verify_frame(pwr) and pwr[0] == 1 and struct.unpack_from("<H", pwr, 2)[0] == 128
    assert pwr[8] == 3 and pwr[8 + 0x1C] == 2

    bat = battery_status_frame(0)
    assert verify_frame(bat) and bat[0] == 4 and struct.unpack_from("<H", bat, 2)[0] == 112
    assert bat[8] == 3 and bat[12] == 0

    rtc = rtc_status_frame(2026, 10, 10, 12, 34, 56)
    assert verify_frame(rtc) and rtc[0] == 7 and struct.unpack_from("<H", rtc, 2)[0] == 14
    assert rtc[8] == 1 and rtc[12:18] == bytes((26, 9, 9, 12, 34, 56))

    key = key_input_frame(("full",))
    assert verify_frame(key) and key[0] == 2 and struct.unpack_from("<H", key, 2)[0] == 124
    assert key[8] == 1 and key[12] == 1 and key[8 + 7] == 1 and key[8 + 8] == 1

    seq = key_sequence_bodies(["menu", "center"])
    assert len(seq) == 4
    assert seq[0][0] == "menu-press" and seq[0][1][67] == 1
    assert seq[1][0] == "menu-release" and seq[1][1] == key_input_body(())

    cfg = config_reply_frame(0)
    assert verify_frame(cfg) and cfg[0] == 1 and cfg[8:13] == bytes((5, 0, 0, 0, 0))

    mode = mode_reply_frame(8)
    assert verify_frame(mode) and mode[0] == 1 and mode[8:13] == bytes((9, 0, 0, 0, 8))

    lens_k1 = lens_reply_body(1, token=0x42)
    assert lens_k1[0] == 0x81 and lens_k1[4] == 0x42
    lens = lens_status_frame(token=0x11)
    assert verify_frame(lens) and lens[0] == 13 and lens[8] == 0x85 and lens[12] == 0x11
