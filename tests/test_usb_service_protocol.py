"""Offline mock-transport unit tests for zero-contact Nikon ZR USB service-mode protocol."""
from __future__ import annotations

import ast
import hashlib
from pathlib import Path
import re
import struct
import subprocess
import sys
import unittest

from tools.usb_service_protocol import (
     CLOSE_SESSION,
    CONTAINER_COMMAND,
    CONTAINER_DATA,
    CONTAINER_RESPONSE,
    FXP2_OPCODES,
    GET_DEVICE_INFO,
    INTERNAL_ALREADY_OPEN_PARAMS,
    INTERNAL_OK_PARAMS,
    LEGACY_SERVICE_FORBIDDEN,
    MAX_CONTAINER_BYTES,
    MAX_READ_CHUNK,
    NIKON_USB_VID,
    OPEN_SESSION,
    PTP_HEADER,
    PTP_INTERFACE_CLASS,
    PTP_OK,
    PTP_SESSION_ALREADY_OPEN,
    SUB_CLOSE_INTERNAL,
    SUB_OPEN_INTERNAL,
    SUB_READ_MEMORY,
    SUB_WRITE_FORBIDDEN,
    VENDOR_CONTROL,
    VENDOR_READ,
    VENDOR_WRITE_FORBIDDEN,
    AddressRange,
    MockPtpTransport,
    ProtocolConsistencyError,
    ProtocolFramingError,
    ProtocolStateError,
    ServiceModeCollector,
    SessionOwnership,
    TransportError,
    assert_span_allowed,
    decode_container,
    encode_command,
    parse_device_info_strings,
    validate_address_windows,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
PROTOCOL_MODULE_PATH = REPO_ROOT / "tools" / "usb_service_protocol.py"


def _encode_ptp_string(text: str) -> bytes:
    if not text:
        return b"\x00"
    utf16_units = text.encode("utf-16-le") + b"\x00\x00"
    char_count = len(utf16_units) // 2
    return bytes((char_count,)) + utf16_units


def _encode_u16_array(values: tuple[int, ...]) -> bytes:
    return struct.pack(f"<I{len(values)}H", len(values), *values)


def _build_synthetic_device_info(
    *,
    vendor_desc: bytes | None = None,
    manufacturer: str = "Nikon Corporation",
    model: str = "ZR",
    device_version: str = "C 1.11",
    serial: str = "0000001",
) -> bytes:
    desc_bytes = _encode_ptp_string("nikon.co.jp: 1.0") if vendor_desc is None else vendor_desc
    return b"".join(
        (
            struct.pack("<HIH", 100, 0x0000000A, 100),
            desc_bytes,
            struct.pack("<H", 0),
            _encode_u16_array((0x1001, 0x1002, 0x1003, 0x94FD, 0x94FF)),
            _encode_u16_array(()),
            _encode_u16_array(()),
            _encode_u16_array(()),
            _encode_u16_array(()),
            _encode_ptp_string(manufacturer),
            _encode_ptp_string(model),
            _encode_ptp_string(device_version),
            _encode_ptp_string(serial),
        )
    )


class UsbServiceProtocolTests(unittest.TestCase):
    def test_wire_vectors_allowlist_and_container_roundtrip(self) -> None:
        self.assertEqual(NIKON_USB_VID, 0x04B0)
        self.assertEqual(PTP_INTERFACE_CLASS, (6, 1, 1))
        self.assertEqual(PTP_HEADER.size, 12)

        vec_devinfo = encode_command(0, GET_DEVICE_INFO, ())
        self.assertEqual(
            vec_devinfo,
            b"\x0c\x00\x00\x00\x01\x00\x01\x10\x00\x00\x00\x00",
        )
        self.assertEqual(len(vec_devinfo), 12)

        vec_open = encode_command(0, OPEN_SESSION, (1,))
        self.assertEqual(len(vec_open), 16)
        dec_open = decode_container(vec_open, expected_tid=0)
        self.assertEqual(dec_open.kind, CONTAINER_COMMAND)
        self.assertEqual(dec_open.code, OPEN_SESSION)
        self.assertEqual(dec_open.transaction_id, 0)
        self.assertEqual(dec_open.params, (1,))

        vec_close = encode_command(9, CLOSE_SESSION, ())
        self.assertEqual(len(vec_close), 12)
        self.assertEqual(decode_container(vec_close, expected_tid=9).params, ())

        vec_f001 = encode_command(1, VENDOR_CONTROL, (SUB_OPEN_INTERNAL, 0, 0, 0, 0))
        vec_f002 = encode_command(2, VENDOR_CONTROL, (SUB_CLOSE_INTERNAL, 0, 0, 0, 0))
        self.assertEqual(len(vec_f001), 32)
        self.assertEqual(len(vec_f002), 32)
        self.assertEqual(
            decode_container(vec_f001, expected_tid=1).params,
            (SUB_OPEN_INTERNAL, 0, 0, 0, 0),
        )

        # 64-bit aperture address splits at 0xa00000000 (len=1) and 0xe16c00000 (len=1024)
        addr_ram = 0xA00000000
        vec_read_min = encode_command(
            3,
            VENDOR_READ,
            (
                SUB_READ_MEMORY,
                addr_ram & 0xFFFFFFFF,
                (addr_ram >> 32) & 0xFFFFFFFF,
                1,
                0,
            ),
        )
        self.assertEqual(len(vec_read_min), 32)
        self.assertEqual(
            decode_container(vec_read_min, expected_tid=3).params,
            (SUB_READ_MEMORY, 0x00000000, 0x0000000A, 1, 0),
        )

        addr_exec = 0xE16C00000
        vec_read_max = encode_command(
            4,
            VENDOR_READ,
            (
                SUB_READ_MEMORY,
                addr_exec & 0xFFFFFFFF,
                (addr_exec >> 32) & 0xFFFFFFFF,
                MAX_READ_CHUNK,
                0,
            ),
        )
        self.assertEqual(len(vec_read_max), 32)
        self.assertEqual(
            decode_container(vec_read_max, expected_tid=4).params,
            (SUB_READ_MEMORY, 0x16C00000, 0x0000000E, 1024, 0),
        )

        # Data and response container round-trips + framing errors
        data_raw = PTP_HEADER.pack(16, CONTAINER_DATA, VENDOR_READ, 4) + b"ABCD"
        dec_data = decode_container(data_raw, expected_tid=4)
        self.assertEqual(dec_data.kind, CONTAINER_DATA)
        self.assertEqual(dec_data.payload, b"ABCD")

        resp_raw = PTP_HEADER.pack(32, CONTAINER_RESPONSE, PTP_OK, 4) + struct.pack(
            "<5I", *INTERNAL_OK_PARAMS
        )
        dec_resp = decode_container(resp_raw, expected_tid=4)
        self.assertEqual(dec_resp.kind, CONTAINER_RESPONSE)
        self.assertEqual(dec_resp.params, INTERNAL_OK_PARAMS)

        with self.assertRaises(ProtocolFramingError):
            decode_container(b"\x08\x00\x00\x00")
        with self.assertRaises(ProtocolFramingError):
            decode_container(vec_open, expected_tid=99)

    def test_pre_serialization_bans_and_window_guards(self) -> None:
        forbidden_cases: list[tuple[object, object, tuple[object, ...]]] = [
            (1, VENDOR_WRITE_FORBIDDEN, (SUB_WRITE_FORBIDDEN, 0, 0, 4, 0)),
            (1, VENDOR_WRITE_FORBIDDEN, ()),
            (1, VENDOR_CONTROL, (SUB_WRITE_FORBIDDEN, 0, 0, 4, 0)),
            (1, VENDOR_READ, (SUB_WRITE_FORBIDDEN, 0, 0, 4, 0)),
            # Hardware-actuating 0xF100..0xFFFF subcommands
            (1, VENDOR_CONTROL, (0xF100, 0, 0, 0, 0)),
            (1, VENDOR_CONTROL, (0xF155, 0, 0, 0, 0)),
            (1, VENDOR_CONTROL, (0xF200, 0, 0, 0, 0)),
            (1, VENDOR_READ, (0xF2FF, 0, 0, 16, 0)),
            (1, VENDOR_CONTROL, (0xFFFF, 0, 0, 0, 0)),
            # FXP2 and legacy service opcodes
            *[(1, op, ()) for op in FXP2_OPCODES],
            (1, LEGACY_SERVICE_FORBIDDEN, ()),
            # Survey C 1.11 read subcommands outside minimal memory-read allowlist
            *[
                (1, VENDOR_READ, (sub, 0, 0, 64, 0))
                for sub in (0xF021, 0xF025, 0xF029, 0xF02D, 0xF040, 0xF050, 0xF0FF)
            ],
            # Chunk length and trailing param boundaries
            (1, VENDOR_READ, (SUB_READ_MEMORY, 0, 0xA, 0, 0)),
            (1, VENDOR_READ, (SUB_READ_MEMORY, 0, 0xA, 1025, 0)),
            (1, VENDOR_READ, (SUB_READ_MEMORY, 0, 0xA, 64, 1)),
            (1, VENDOR_CONTROL, (SUB_OPEN_INTERNAL, 1, 0, 0, 0)),
            # OpenSession session ID != 1
            (0, OPEN_SESSION, ()),
            (0, OPEN_SESSION, (0,)),
            (0, OPEN_SESSION, (2,)),
            # Boolean, negative, and > u32 traps (isinstance(True, int) in Python)
            (True, GET_DEVICE_INFO, ()),
            (0, True, ()),
            (0, OPEN_SESSION, (True,)),
            (1, VENDOR_READ, (SUB_READ_MEMORY, False, 0xA, 16, 0)),
            (-1, GET_DEVICE_INFO, ()),
            (0, GET_DEVICE_INFO, (-1,)),
            (0x1_0000_0000, GET_DEVICE_INFO, ()),
            (1, VENDOR_READ, (SUB_READ_MEMORY, 0x1_0000_0000, 0xA, 16, 0)),
        ]
        for tid, opcode, params in forbidden_cases:
            with self.subTest(tid=tid, opcode=opcode, params=params):
                with self.assertRaises(PermissionError):
                    encode_command(tid, opcode, params)  # type: ignore[arg-type]

        # Window validation: empty, inverted, unsorted, overlapping
        with self.assertRaises(ValueError):
            validate_address_windows(())
        with self.assertRaises(ValueError):
            validate_address_windows((AddressRange(0xA00001000, 0xA00001000),))
        with self.assertRaises(ValueError):
            validate_address_windows((AddressRange(0xA00002000, 0xA00001000),))
        with self.assertRaises(ValueError):
            validate_address_windows(
                (
                    AddressRange(0xA00000000, 0xA00002000),
                    AddressRange(0xA00001000, 0xA00003000),
                )
            )

        windows = validate_address_windows(
            (
                AddressRange(0xA00000000, 0xA00001000, "ram_head"),
                AddressRange(0xE16C00000, 0xE16C01000, "exec_head"),
            )
        )
        assert_span_allowed(0xA00000000, 0x1000, windows)
        with self.assertRaises(PermissionError):
            assert_span_allowed(0xA00000800, 0x1000, windows)

        transport = MockPtpTransport(
            device_info_payload=_build_synthetic_device_info(),
            memory_regions={0xA00000000: b"\x11" * 4096},
        )
        collector = ServiceModeCollector(transport, windows=windows)
        with self.assertRaises(PermissionError):
            collector.read_window(0xA00001000, 64)
        self.assertEqual(len(transport.sent_commands), 0)

    def test_session_ownership_and_0x201e_non_close_rules(self) -> None:
        windows = (AddressRange(0xA00000000, 0xA00002000, "ram"),)
        blob = bytes((idx % 251 for idx in range(1500)))

        # 1. Clean 2-chunk double-read session (1024 + 476 bytes)
        ok_transport = MockPtpTransport(
            device_info_payload=_build_synthetic_device_info(),
            memory_regions={0xA00000000: blob},
        )
        collector = ServiceModeCollector(ok_transport, windows=windows)
        receipt = collector.read_window(0xA00000000, 1500)
        self.assertEqual(receipt.data, blob)
        self.assertEqual(receipt.sha256, hashlib.sha256(blob).hexdigest())
        self.assertEqual(receipt.chunk_count, 2)
        self.assertIs(receipt.atomic_snapshot, False)
        self.assertEqual(collector.standard_session, SessionOwnership.CLOSE_ACKNOWLEDGED)
        self.assertEqual(collector.maintenance_session, SessionOwnership.CLOSE_ACKNOWLEDGED)
        self.assertTrue(ok_transport.interface_released)

        sent = [decode_container(raw) for raw in ok_transport.sent_commands]
        # 0x1001(tid=0), 0x1002(tid=0), 0xF001(tid=1), 4x 0xF032(tid=2..5), 0xF002(tid=6), 0x1003(tid=7)
        self.assertEqual(
            [(c.code, c.transaction_id) for c in sent],
            [
                (GET_DEVICE_INFO, 0),
                (OPEN_SESSION, 0),
                (VENDOR_CONTROL, 1),
                (VENDOR_READ, 2),
                (VENDOR_READ, 3),
                (VENDOR_READ, 4),
                (VENDOR_READ, 5),
                (VENDOR_CONTROL, 6),
                (CLOSE_SESSION, 7),
            ],
        )

        # 2. Standard OpenSession returns 0x201E -> ALREADY_OPEN, zero 0x1003 sent
        std_busy_transport = MockPtpTransport(
            device_info_payload=_build_synthetic_device_info(),
            memory_regions={0xA00000000: blob},
            open_session_code=PTP_SESSION_ALREADY_OPEN,
        )
        std_busy_collector = ServiceModeCollector(std_busy_transport, windows=windows)
        with self.assertRaises(ProtocolStateError):
            std_busy_collector.read_window(0xA00000000, 64)
        self.assertEqual(std_busy_collector.standard_session, SessionOwnership.ALREADY_OPEN)
        self.assertEqual(std_busy_collector.maintenance_session, SessionOwnership.NOT_OPENED)
        self.assertTrue(std_busy_transport.interface_released)
        std_busy_codes = [decode_container(raw).code for raw in std_busy_transport.sent_commands]
        self.assertEqual(std_busy_codes, [GET_DEVICE_INFO, OPEN_SESSION])
        self.assertNotIn(CLOSE_SESSION, std_busy_codes)

        # 3. Maintenance 0x94FD(0xF001) returns outer 0x2001 with INTERNAL_ALREADY_OPEN_PARAMS
        # -> abort 0xF032, skip 0xF002, STILL close our owned standard session via 0x1003
        maint_busy_transport = MockPtpTransport(
            device_info_payload=_build_synthetic_device_info(),
            memory_regions={0xA00000000: blob},
            open_internal_params=INTERNAL_ALREADY_OPEN_PARAMS,
        )
        maint_busy_collector = ServiceModeCollector(maint_busy_transport, windows=windows)
        with self.assertRaises(ProtocolStateError):
            maint_busy_collector.read_window(0xA00000000, 64)
        self.assertEqual(
            maint_busy_collector.maintenance_session,
            SessionOwnership.ALREADY_OPEN,
        )
        self.assertEqual(
            maint_busy_collector.standard_session,
            SessionOwnership.CLOSE_ACKNOWLEDGED,
        )
        self.assertTrue(maint_busy_transport.interface_released)
        maint_sent = [decode_container(raw) for raw in maint_busy_transport.sent_commands]
        self.assertEqual(
            [(c.code, c.params[:1], c.transaction_id) for c in maint_sent],
            [
                (GET_DEVICE_INFO, (), 0),
                (OPEN_SESSION, (1,), 0),
                (VENDOR_CONTROL, (SUB_OPEN_INTERNAL,), 1),
                (CLOSE_SESSION, (), 2),
            ],
        )

    def test_probe_service_mode_enters_and_leaves_without_memory_read(self) -> None:
        # 0x1001(tid=0), 0x1002(tid=0), 0xF001(tid=1), 0xF002(tid=2), 0x1003(tid=3)
        transport = MockPtpTransport(
            device_info_payload=_build_synthetic_device_info(),
            memory_regions={0xA00000000: b"\x5A" * 64},
        )
        collector = ServiceModeCollector(
            transport, windows=(AddressRange(0, 1, "probe sends no memory read"),)
        )

        device_info = collector.probe_service_mode()

        self.assertEqual(device_info["model"], "ZR")
        self.assertEqual(device_info["device_version"], "C 1.11")
        self.assertEqual(transport.read_calls, 0)
        self.assertEqual(collector.standard_session, SessionOwnership.CLOSE_ACKNOWLEDGED)
        self.assertEqual(collector.maintenance_session, SessionOwnership.CLOSE_ACKNOWLEDGED)
        self.assertTrue(transport.interface_released)
        sent = [decode_container(raw) for raw in transport.sent_commands]
        self.assertEqual(
            [(c.code, c.params[:1], c.transaction_id) for c in sent],
            [
                (GET_DEVICE_INFO, (), 0),
                (OPEN_SESSION, (1,), 0),
                (VENDOR_CONTROL, (SUB_OPEN_INTERNAL,), 1),
                (VENDOR_CONTROL, (SUB_CLOSE_INTERNAL,), 2),
                (CLOSE_SESSION, (), 3),
            ],
        )

        # 2. The entry 0xF001 gets a refused status: tainted link, zero 0xF002 and zero 0x1003
        refused_transport = MockPtpTransport(
            scripted_replies=[
                (
                    MockPtpTransport.pack_data(
                        GET_DEVICE_INFO, 0, _build_synthetic_device_info()
                    ),
                    MockPtpTransport.pack_response(PTP_OK, 0),
                ),
                (None, MockPtpTransport.pack_response(PTP_OK, 0)),
                (None, MockPtpTransport.pack_response(PTP_OK, 1, (0x201D, 0, 0, 0, 0))),
            ],
        )
        refused_collector = ServiceModeCollector(
            refused_transport, windows=(AddressRange(0, 1, "probe sends no memory read"),)
        )
        with self.assertRaises(ProtocolStateError):
            refused_collector.probe_service_mode()
        self.assertFalse(refused_collector.transport_usable)
        self.assertEqual(refused_collector.maintenance_session, SessionOwnership.NOT_OPENED)
        self.assertTrue(refused_transport.interface_released)
        refused_codes = [decode_container(raw).code for raw in refused_transport.sent_commands]
        self.assertEqual(refused_codes, [GET_DEVICE_INFO, OPEN_SESSION, VENDOR_CONTROL])
        self.assertEqual(refused_transport.read_calls, 0)

    def test_consecutive_double_read_sha256_and_taint_on_error(self) -> None:
        windows = (AddressRange(0xA00000000, 0xA00001000, "ram"),)

        # 1. Single-shot read tearing between consecutive reads raises ProtocolConsistencyError
        torn_transport = MockPtpTransport(
            device_info_payload=_build_synthetic_device_info(),
            memory_regions={0xA00000000: b"\xAA" * 128},
            tear_on_read_call=2,
        )
        torn_collector = ServiceModeCollector(torn_transport, windows=windows)
        with self.assertRaises(ProtocolConsistencyError):
            torn_collector.read_window(0xA00000000, 64)
        self.assertTrue(torn_transport.interface_released)

        # 2. Mid-session TransportError flips transport_usable=False and suppresses 0xF002 & 0x1003
        err_transport = MockPtpTransport(
            device_info_payload=_build_synthetic_device_info(),
            memory_regions={0xA00000000: b"\xBB" * 128},
            fail_on_exchange_call=4,  # fails during first 0xF032 read
        )
        err_collector = ServiceModeCollector(err_transport, windows=windows)
        with self.assertRaises(TransportError):
            err_collector.read_window(0xA00000000, 64)
        self.assertFalse(err_collector.transport_usable)
        self.assertTrue(err_transport.interface_released)
        err_sent = [decode_container(raw) for raw in err_transport.sent_commands]
        self.assertEqual(
            [c.code for c in err_sent],
            [GET_DEVICE_INFO, OPEN_SESSION, VENDOR_CONTROL, VENDOR_READ],
        )

    def test_single_pass_reads_each_chunk_once_and_accepts_memory_that_changes(self) -> None:
        windows = (AddressRange(0xA00000000, 0xA00001000, "ram"),)
        memory = bytes(range(256)) * 8           # 2048 bytes: more than the 1500 bytes read
        # The mock changes byte 0 of the data of its second READ CALL. With two passes that is
        # the repeated read of the first chunk: the collector refuses it. With one pass it is
        # the only read of the second chunk: the collector returns that answer and does not
        # compare anything.
        torn = bytearray(memory[:1500])
        torn[1024] ^= 0xFF
        torn_transport = MockPtpTransport(
            device_info_payload=_build_synthetic_device_info(),
            memory_regions={0xA00000000: memory},
            tear_on_read_call=2,
        )
        receipt = ServiceModeCollector(torn_transport, windows=windows).read_window(
            0xA00000000, 1500, passes=1
        )
        self.assertEqual(receipt.data, bytes(torn))
        self.assertEqual((receipt.chunk_count, torn_transport.read_calls), (2, 2))
        self.assertFalse(receipt.atomic_snapshot)
        self.assertTrue(torn_transport.interface_released)
        torn_sent = [decode_container(raw) for raw in torn_transport.sent_commands]
        self.assertEqual([c.code for c in torn_sent].count(VENDOR_READ), 2)
        self.assertEqual(torn_sent[-1].code, CLOSE_SESSION)   # the session ends cleanly

        # A number of passes other than 1 or 2 is refused before the first command.
        quiet_transport = MockPtpTransport(
            device_info_payload=_build_synthetic_device_info(),
            memory_regions={0xA00000000: memory},
        )
        with self.assertRaises(ValueError):
            ServiceModeCollector(quiet_transport, windows=windows).read_window(
                0xA00000000, 64, passes=3
            )
        self.assertEqual((quiet_transport.sent_commands, quiet_transport.read_calls), ([], 0))

    def test_open_reads_shares_one_session_over_many_short_spans(self) -> None:
        windows = (AddressRange(0xA00001000, 0xA00003000, "ram"),)
        memory = bytes(range(256)) * 32           # 8192 bytes: the complete window
        transport = MockPtpTransport(
            device_info_payload=_build_synthetic_device_info(),
            memory_regions={0xA00001000: memory},
        )
        collector = ServiceModeCollector(transport, windows=windows)
        with collector.open_reads(passes=1) as reader:
            self.assertEqual(reader.read(0xA00001000, 8), bytes(range(8)))
            self.assertEqual(len(reader.read(0xA00001800, 2048)), 2048)   # 2 chunks
            # A span outside the windows is refused before one byte goes out.
            with self.assertRaises(PermissionError):
                reader.read(0xA00000000, 8)
            with self.assertRaises(PermissionError):
                reader.read(0xA00002FF8, 16)      # crosses the end of the window
            self.assertEqual(reader.read(0xA00002FF8, 8), memory[-8:])
        self.assertEqual((reader.chunk_count, reader.bytes_read), (4, 2064))
        self.assertEqual(collector.standard_session, SessionOwnership.CLOSE_ACKNOWLEDGED)
        self.assertEqual(collector.maintenance_session, SessionOwnership.CLOSE_ACKNOWLEDGED)
        self.assertTrue(transport.interface_released)
        # GetDeviceInfo, OpenSession, 0xF001, 4 reads, 0xF002, CloseSession: one session.
        self.assertEqual(
            [decode_container(raw).code for raw in transport.sent_commands],
            [GET_DEVICE_INFO, OPEN_SESSION, VENDOR_CONTROL] + 4 * [VENDOR_READ]
            + [VENDOR_CONTROL, CLOSE_SESSION],
        )

        # An error in the plan still closes the 2 sessions.
        failing = MockPtpTransport(
            device_info_payload=_build_synthetic_device_info(),
            memory_regions={0xA00001000: memory},
        )
        failing_collector = ServiceModeCollector(failing, windows=windows)
        with self.assertRaises(RuntimeError):
            with failing_collector.open_reads() as failing_reader:
                failing_reader.read(0xA00001000, 8)
                raise RuntimeError("the plan failed")
        self.assertEqual(failing_collector.maintenance_session, SessionOwnership.CLOSE_ACKNOWLEDGED)
        self.assertEqual(failing_collector.standard_session, SessionOwnership.CLOSE_ACKNOWLEDGED)
        self.assertEqual(decode_container(failing.sent_commands[-1]).code, CLOSE_SESSION)

        # A number of passes other than 1 or 2 is refused before the first command.
        with self.assertRaises(ValueError):
            with ServiceModeCollector(transport, windows=windows).open_reads(passes=3):
                pass

    def test_open_reads_with_two_passes_stops_at_a_change(self) -> None:
        windows = (AddressRange(0xA00001000, 0xA00002000, "ram"),)
        torn = MockPtpTransport(
            device_info_payload=_build_synthetic_device_info(),
            memory_regions={0xA00001000: bytes(range(256)) * 16},
            tear_on_read_call=2,                   # the repeated read of the first span differs
        )
        torn_collector = ServiceModeCollector(torn, windows=windows)
        with self.assertRaises(ProtocolConsistencyError):
            with torn_collector.open_reads() as reader:
                reader.read(0xA00001000, 64)
                reader.read(0xA00001800, 64)       # never sent
        self.assertEqual(torn.read_calls, 2)
        self.assertTrue(torn.interface_released)

    def test_bounded_utf16le_device_info_strings_and_inert_imports(self) -> None:
        valid_payload = _build_synthetic_device_info(
            manufacturer="Nikon Corporation",
            model="ZR",
            device_version="C 1.11",
            serial="2026001",
        )
        parsed = parse_device_info_strings(valid_payload)
        self.assertEqual(parsed["manufacturer"], "Nikon Corporation")
        self.assertEqual(parsed["model"], "ZR")
        self.assertEqual(parsed["device_version"], "C 1.11")
        self.assertEqual(parsed["serial"], "2026001")

        # Interior NUL UTF-16LE code unit in string -> ProtocolFramingError
        interior_nul_desc = bytes((4,)) + b"Z\x00\x00\x00R\x00\x00\x00"
        with self.assertRaises(ProtocolFramingError):
            parse_device_info_strings(
                _build_synthetic_device_info(vendor_desc=interior_nul_desc)
            )

        # Missing NUL terminator -> ProtocolFramingError
        no_term_desc = bytes((2,)) + b"Z\x00R\x00"
        with self.assertRaises(ProtocolFramingError):
            parse_device_info_strings(
                _build_synthetic_device_info(vendor_desc=no_term_desc)
            )

        # Truncated trailer / extra trailing byte / oversized container -> ProtocolFramingError
        with self.assertRaises(ProtocolFramingError):
            parse_device_info_strings(valid_payload[:-1])
        with self.assertRaises(ProtocolFramingError):
            parse_device_info_strings(valid_payload + b"\x00")
        with self.assertRaises(ProtocolFramingError):
            parse_device_info_strings(b"\x00" * (MAX_CONTAINER_BYTES + 1))

        # AST + isolated-interpreter sys.modules check for zero usb/pyusb imports
        tree = ast.parse(PROTOCOL_MODULE_PATH.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    self.assertNotIn(alias.name.split(".")[0], {"usb", "pyusb"})
            elif isinstance(node, ast.ImportFrom) and node.module:
                self.assertNotIn(node.module.split(".")[0], {"usb", "pyusb"})

        probe = subprocess.run(
            [
                sys.executable,
                "-I",
                "-c",
                (
                    "import sys, tools.usb_service_protocol; "
                    "bad = [m for m in sys.modules if m in ('usb', 'pyusb') or m.startswith('usb.')]; "
                    "raise SystemExit(1 if bad else 0)"
                ),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(probe.returncode, 0, probe.stderr)


class UsbServiceSpecDocTests(unittest.TestCase):
    def test_spec_doc_headings_opcodes_c200_dossier_and_ste100_style(self) -> None:
        spec_path = REPO_ROOT / "docs" / "zr-usb-service-mode-spec.md"
        self.assertTrue(spec_path.is_file(), f"missing specification: {spec_path}")
        text = spec_path.read_text(encoding="utf-8")
        self.assertGreaterEqual(len(text.splitlines()), 140)

        required_headings = (
            "## 1. Safety Boundary and Approval Rule",
            "## 2. USB Still Image Transport and 12-Byte PTP Container Wire Layout",
            "## 3. Read-Only Opcode Allowlist and Hard-Banned Commands",
            "## 4. Session State Machine, Double-Read Consistency, and Taint-on-Error Rules",
            "## 5. Known ZR C 1.11 Memory Apertures and Non-Atomic Capture Limits",
            "## 6. Host OS Transport Constraints (macOS ptpcamerad and Lima Apple vz)",
            "## 7. Firmware C 2.00 Risk Dossier and Phase 3 Gate Sequence",
        )
        for heading in required_headings:
            self.assertIn(heading, text)

        required_tokens = (
            "0x1001",
            "0x1002",
            "0x1003",
            "0x94FD",
            "0x94FE",
            "0x94FF",
            "0xF001",
            "0xF002",
            "0xF032",
            "0xF033",
            "0xF1",
            "0xF2",
            "0x201E",
            "The state of service mode on ZR C 2.00 is unknown",
            "UNVERIFIED",
            "ptpcamerad",
            "vz",
        )
        for token in required_tokens:
            self.assertIn(token, text)

        # Strip fenced code blocks and inline backticks, then assert zero prose semicolons
        without_fences = re.sub(r"```.*?```", "", text, flags=re.DOTALL)
        without_inline_code = re.sub(r"`[^`\n]*`", "", without_fences)
        self.assertNotIn(";", without_inline_code)


if __name__ == "__main__":
    unittest.main()
