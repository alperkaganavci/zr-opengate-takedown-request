#!/usr/bin/env python3
"""Zero-contact Nikon ZR USB Still Image / PTP service-mode wire specification model.

This module is an offline, pure-standard-library protocol codec and deterministic
session state machine for modeling Nikon ZR vendor PTP maintenance traffic
(`0x94FD` / `0x94FF`, subcommands `0xF001`, `0xF002`, `0xF032`).

Safety guarantees:
- Zero hardware imports (`usb`, `pyusb`, or `libusb` are never imported).
- Zero live USB device enumeration or camera communication.
- Default-deny pre-serialization gate (`encode_command`) raising `PermissionError`
  before packing `<IHHI` bytes on `0x94FE` / `0xF033` writes, `0xF100..0xFFFF`
  hardware-actuating subcommands, `0x95E0..0x95E3` (`FXP2`), `0x92F0`, invalid
  types (`bool`), or unlisted opcodes/parameters.
"""
from __future__ import annotations

import argparse
import contextlib
from dataclasses import dataclass
import enum
import hashlib
import json
import struct
import sys
from typing import Protocol

NIKON_USB_VID = 0x04B0
PTP_INTERFACE_CLASS: tuple[int, int, int] = (6, 1, 1)

PTP_HEADER = struct.Struct("<IHHI")  # length: u32, kind: u16, code: u16, tid: u32
CONTAINER_COMMAND = 1
CONTAINER_DATA = 2
CONTAINER_RESPONSE = 3

MAX_CONTAINER_BYTES = 1024 * 1024
MAX_READ_CHUNK = 1024
DEFAULT_READ_PASSES = 2   # 2: each chunk twice, both must agree. 1: each chunk once.
MAX_TRANSACTION_ID = 0xFFFFFFFE

GET_DEVICE_INFO = 0x1001
OPEN_SESSION = 0x1002
CLOSE_SESSION = 0x1003

VENDOR_CONTROL = 0x94FD
VENDOR_WRITE_FORBIDDEN = 0x94FE
VENDOR_READ = 0x94FF
FXP2_OPCODES: tuple[int, ...] = (0x95E0, 0x95E1, 0x95E2, 0x95E3)
LEGACY_SERVICE_FORBIDDEN = 0x92F0

SUB_OPEN_INTERNAL = 0xF001
SUB_CLOSE_INTERNAL = 0xF002
SUB_READ_MEMORY = 0xF032
SUB_WRITE_FORBIDDEN = 0xF033

PTP_OK = 0x2001
PTP_SESSION_ALREADY_OPEN = 0x201E
INTERNAL_OK_PARAMS: tuple[int, int, int, int, int] = (0x2001, 0, 0, 0, 0)
INTERNAL_ALREADY_OPEN_PARAMS: tuple[int, int, int, int, int] = (0x201E, 0, 0, 0, 0)


class ProtocolFramingError(ValueError):
    """Raised when a PTP container or dataset violates wire framing invariants."""


class ProtocolStateError(RuntimeError):
    """Raised when session ownership or response status violates state rules."""


class ProtocolConsistencyError(RuntimeError):
    """Raised when consecutive double-reads of a memory chunk do not match."""


class TransportError(OSError):
    """Raised when the underlying transport encounters an I/O or timeout failure."""


class SessionOwnership(enum.Enum):
    """Tracks whether this collector owns a standard or internal PTP session."""

    NOT_OPENED = "not_opened"
    OWNED = "owned"
    ALREADY_OPEN = "already_open"
    UNKNOWN = "unknown"
    CLOSE_ACKNOWLEDGED = "close_acknowledged"


@dataclass(frozen=True)
class AddressRange:
    """Half-open 64-bit address interval [start, end) approved for read access."""

    start: int
    end: int
    label: str = ""


@dataclass(frozen=True)
class PtpContainer:
    """Decoded 12-byte little-endian PTP container."""

    length: int
    kind: int
    code: int
    transaction_id: int
    payload: bytes
    params: tuple[int, ...] = ()


@dataclass(frozen=True)
class ReadReceipt:
    """Verified non-atomic memory read result across consecutive double-read chunks."""

    address: int
    length: int
    data: bytes
    sha256: str
    chunk_count: int
    device_info: dict[str, str]
    atomic_snapshot: bool = False


class MemoryTransport(Protocol):
    """Abstract byte-level PTP request/response transport (no USB dependency)."""

    def exchange(self, command_bytes: bytes) -> tuple[bytes | None, bytes]:
        """Transmit one Command container and return optional Data + Response bytes."""

    def release_interface(self) -> None:
        """Release the host transport handle without transmitting PTP commands."""


def _is_strict_u32(value: object) -> bool:
    return type(value) is int and 0 <= value <= 0xFFFFFFFF


def _is_strict_u16(value: object) -> bool:
    return type(value) is int and 0 <= value <= 0xFFFF


def validate_address_windows(
    windows: tuple[AddressRange, ...],
) -> tuple[AddressRange, ...]:
    """Verify non-empty, sorted, non-overlapping 64-bit [start, end) windows."""
    if not isinstance(windows, tuple) or len(windows) == 0:
        raise ValueError("address window allowlist must be a non-empty tuple")

    prev_end = -1
    for item in windows:
        if not isinstance(item, AddressRange):
            raise ValueError(f"expected AddressRange, got {type(item).__name__}")
        if type(item.start) is not int or type(item.end) is not int:
            raise ValueError("AddressRange bounds must be strict ints")
        if not (0 <= item.start < item.end <= 0xFFFFFFFFFFFFFFFF):
            raise ValueError(
                f"invalid AddressRange bounds: [0x{item.start:x}, 0x{item.end:x})"
            )
        if item.start < prev_end:
            raise ValueError(
                "AddressRange tuple must be strictly sorted and non-overlapping"
            )
        prev_end = item.end

    return windows


def assert_span_allowed(
    address: int,
    length: int,
    windows: tuple[AddressRange, ...],
) -> None:
    """Assert [address, address + length) falls completely inside one allowed window."""
    validated = validate_address_windows(windows)
    if type(address) is not int or type(length) is not int:
        raise PermissionError("address and length must be strict ints")
    if address < 0 or length <= 0:
        raise PermissionError(
            f"invalid read span: address=0x{address:x} length={length}"
        )
    end = address + length
    if end > 0xFFFFFFFFFFFFFFFF:
        raise PermissionError("read span overflows 64-bit address space")

    for win in validated:
        if win.start <= address and end <= win.end:
            return

    raise PermissionError(
        f"read span [0x{address:x}, 0x{end:x}) is outside approved address windows"
    )


def encode_command(
    transaction_id: int,
    opcode: int,
    params: tuple[int, ...] = (),
) -> bytes:
    """Serialize a read-only PTP Command container after default-deny validation."""
    if not _is_strict_u32(transaction_id):
        raise PermissionError(
            f"transaction_id must be a strict u32 int, got {transaction_id!r}"
        )
    if not _is_strict_u16(opcode):
        raise PermissionError(
            f"opcode must be a strict u16 int, got {opcode!r}"
        )
    if not isinstance(params, tuple) or len(params) > 5:
        raise PermissionError("PTP command params must be a tuple of 0..5 u32 ints")
    for idx, param in enumerate(params):
        if not _is_strict_u32(param):
            raise PermissionError(
                f"param[{idx}] must be a strict u32 int, got {param!r}"
            )

    if opcode == VENDOR_WRITE_FORBIDDEN:
        raise PermissionError("forbidden vendor write opcode: 0x94fe")
    if opcode in FXP2_OPCODES:
        raise PermissionError(f"forbidden FXP2 opcode: 0x{opcode:04x}")
    if opcode == LEGACY_SERVICE_FORBIDDEN:
        raise PermissionError("forbidden legacy service opcode: 0x92f0")

    if params:
        sub = params[0]
        if sub == SUB_WRITE_FORBIDDEN:
            raise PermissionError("forbidden memory-write subcommand: 0xf033")
        if 0xF100 <= sub <= 0xFFFF:
            raise PermissionError(
                f"forbidden hardware-actuating subcommand: 0x{sub:04x}"
            )

    allowed = (
        (opcode in (GET_DEVICE_INFO, CLOSE_SESSION) and len(params) == 0)
        or (opcode == OPEN_SESSION and params == (1,))
        or (
            opcode == VENDOR_CONTROL
            and len(params) == 5
            and params[0] in (SUB_OPEN_INTERNAL, SUB_CLOSE_INTERNAL)
            and params[1:] == (0, 0, 0, 0)
        )
        or (
            opcode == VENDOR_READ
            and len(params) == 5
            and params[0] == SUB_READ_MEMORY
            and 1 <= params[3] <= MAX_READ_CHUNK
            and params[4] == 0
        )
    )
    if not allowed:
        raise PermissionError(
            f"command outside read-only allowlist: opcode=0x{opcode:04x} params={params!r}"
        )

    body = struct.pack(f"<{len(params)}I", *params) if params else b""
    header = PTP_HEADER.pack(
        PTP_HEADER.size + len(body),
        CONTAINER_COMMAND,
        opcode,
        transaction_id,
    )
    return header + body


def decode_container(
    raw: bytes,
    *,
    expected_tid: int | None = None,
    max_bytes: int = MAX_CONTAINER_BYTES,
) -> PtpContainer:
    """Decode and validate a 12-byte little-endian PTP container."""
    if not isinstance(raw, (bytes, bytearray, memoryview)):
        raise ProtocolFramingError("container bytes must be a byte buffer")
    buf = bytes(raw)
    if len(buf) < PTP_HEADER.size:
        raise ProtocolFramingError(
            f"container shorter than 12-byte PTP header: {len(buf)} bytes"
        )
    if len(buf) > max_bytes:
        raise ProtocolFramingError(
            f"container exceeds max_bytes ({max_bytes}): {len(buf)} bytes"
        )

    length, kind, code, transaction_id = PTP_HEADER.unpack_from(buf, 0)
    if length != len(buf):
        raise ProtocolFramingError(
            f"header length {length} does not match buffer size {len(buf)}"
        )
    if kind not in (CONTAINER_COMMAND, CONTAINER_DATA, CONTAINER_RESPONSE):
        raise ProtocolFramingError(f"invalid PTP container kind: {kind}")
    if expected_tid is not None and transaction_id != expected_tid:
        raise ProtocolFramingError(
            f"transaction_id mismatch: expected {expected_tid}, got {transaction_id}"
        )

    payload = buf[PTP_HEADER.size :]
    params: tuple[int, ...] = ()
    if kind in (CONTAINER_COMMAND, CONTAINER_RESPONSE):
        if len(payload) % 4 != 0 or len(payload) > 20:
            raise ProtocolFramingError(
                f"invalid parameter payload size {len(payload)} for kind={kind}"
            )
        param_count = len(payload) // 4
        if param_count:
            params = struct.unpack(f"<{param_count}I", payload)

    return PtpContainer(
        length=length,
        kind=kind,
        code=code,
        transaction_id=transaction_id,
        payload=payload,
        params=params,
    )


def parse_device_info_strings(raw: bytes) -> dict[str, str]:
    """Bounded ISO 15740 DeviceInfo dataset parser rejecting interior UTF-16LE NULs."""
    if not isinstance(raw, (bytes, bytearray, memoryview)):
        raise ProtocolFramingError("DeviceInfo payload must be bytes")
    buf = bytes(raw)
    if len(buf) > MAX_CONTAINER_BYTES:
        raise ProtocolFramingError(
            f"DeviceInfo exceeds {MAX_CONTAINER_BYTES} bytes: {len(buf)}"
        )

    pos = 0

    def _take(count: int) -> bytes:
        nonlocal pos
        if count < 0 or pos + count > len(buf):
            raise ProtocolFramingError(f"truncated DeviceInfo dataset at byte {pos}")
        chunk = buf[pos : pos + count]
        pos += count
        return chunk

    def _read_u16() -> int:
        return struct.unpack("<H", _take(2))[0]

    def _read_u32() -> int:
        return struct.unpack("<I", _take(4))[0]

    def _read_u16_array() -> tuple[int, ...]:
        count = _read_u32()
        if count > (MAX_CONTAINER_BYTES // 2):
            raise ProtocolFramingError(f"DeviceInfo array count overflow: {count}")
        raw_items = _take(count * 2)
        return struct.unpack(f"<{count}H", raw_items) if count else ()

    def _read_string() -> str:
        num_chars = _take(1)[0]
        if num_chars == 0:
            return ""
        raw_units = _take(num_chars * 2)
        units = struct.unpack(f"<{num_chars}H", raw_units)
        if units[-1] != 0 or 0 in units[:-1]:
            raise ProtocolFramingError(
                "invalid UTF-16LE PTP string terminator or interior NUL code unit"
            )
        try:
            return raw_units[:-2].decode("utf-16-le")
        except UnicodeDecodeError as exc:
            raise ProtocolFramingError(f"invalid UTF-16LE string: {exc}") from exc

    _read_u16()  # StandardVersion
    _read_u32()  # VendorExtensionID
    _read_u16()  # VendorExtensionVersion
    vendor_desc = _read_string()
    _read_u16()  # FunctionalMode
    _read_u16_array()  # OperationsSupported
    _read_u16_array()  # EventsSupported
    _read_u16_array()  # DevicePropertiesSupported
    _read_u16_array()  # CaptureFormats
    _read_u16_array()  # ImageFormats
    manufacturer = _read_string()
    model = _read_string()
    device_version = _read_string()
    serial = _read_string()

    if pos != len(buf):
        raise ProtocolFramingError(
            f"trailing bytes in DeviceInfo dataset: {len(buf) - pos} extra bytes"
        )

    return {
        "vendor_extension_description": vendor_desc,
        "manufacturer": manufacturer,
        "model": model,
        "device_version": device_version,
        "serial": serial,
    }


class MockPtpTransport:
    """Deterministic in-memory PTP transport for zero-contact protocol testing."""

    def __init__(
        self,
        *,
        device_info_payload: bytes = b"",
        memory_regions: dict[int, bytes] | None = None,
        open_session_code: int = PTP_OK,
        open_internal_params: tuple[int, int, int, int, int] = INTERNAL_OK_PARAMS,
        tear_on_read_call: int | None = None,
        fail_on_exchange_call: int | None = None,
        scripted_replies: list[tuple[bytes | None, bytes]] | None = None,
    ) -> None:
        self.device_info_payload = device_info_payload
        self.memory_regions = dict(memory_regions or {})
        self.open_session_code = open_session_code
        self.open_internal_params = open_internal_params
        self.tear_on_read_call = tear_on_read_call
        self.fail_on_exchange_call = fail_on_exchange_call
        self.scripted_replies = list(scripted_replies or [])
        self.sent_commands: list[bytes] = []
        self.exchange_calls = 0
        self.read_calls = 0
        self.interface_released = False

    @staticmethod
    def pack_data(code: int, tid: int, payload: bytes) -> bytes:
        return PTP_HEADER.pack(
            PTP_HEADER.size + len(payload),
            CONTAINER_DATA,
            code,
            tid,
        ) + payload

    @staticmethod
    def pack_response(
        code: int,
        tid: int,
        params: tuple[int, ...] = (),
    ) -> bytes:
        body = struct.pack(f"<{len(params)}I", *params) if params else b""
        return PTP_HEADER.pack(
            PTP_HEADER.size + len(body),
            CONTAINER_RESPONSE,
            code,
            tid,
        ) + body

    def _slice_memory(self, address: int, length: int) -> bytes:
        for base, region in self.memory_regions.items():
            if base <= address and address + length <= base + len(region):
                offset = address - base
                return region[offset : offset + length]
        raise TransportError(f"simulated USB hang on unmapped read at 0x{address:x}")

    def exchange(self, command_bytes: bytes) -> tuple[bytes | None, bytes]:
        self.sent_commands.append(bytes(command_bytes))
        self.exchange_calls += 1
        if (
            self.fail_on_exchange_call is not None
            and self.exchange_calls == self.fail_on_exchange_call
        ):
            raise TransportError(
                f"injected transport failure on exchange #{self.exchange_calls}"
            )
        if self.scripted_replies:
            return self.scripted_replies.pop(0)

        cmd = decode_container(command_bytes)
        tid = cmd.transaction_id

        if cmd.code == GET_DEVICE_INFO:
            return (
                self.pack_data(GET_DEVICE_INFO, tid, self.device_info_payload),
                self.pack_response(PTP_OK, tid),
            )
        if cmd.code == OPEN_SESSION:
            return (None, self.pack_response(self.open_session_code, tid))
        if cmd.code == CLOSE_SESSION:
            return (None, self.pack_response(PTP_OK, tid))
        if cmd.code == VENDOR_CONTROL and cmd.params[0] == SUB_OPEN_INTERNAL:
            return (
                None,
                self.pack_response(PTP_OK, tid, self.open_internal_params),
            )
        if cmd.code == VENDOR_CONTROL and cmd.params[0] == SUB_CLOSE_INTERNAL:
            return (None, self.pack_response(PTP_OK, tid, INTERNAL_OK_PARAMS))
        if cmd.code == VENDOR_READ and cmd.params[0] == SUB_READ_MEMORY:
            self.read_calls += 1
            addr = cmd.params[1] | (cmd.params[2] << 32)
            chunk_len = cmd.params[3]
            chunk = bytearray(self._slice_memory(addr, chunk_len))
            if (
                self.tear_on_read_call is not None
                and self.read_calls == self.tear_on_read_call
                and chunk
            ):
                chunk[0] ^= 0xFF
            return (
                self.pack_data(VENDOR_READ, tid, bytes(chunk)),
                self.pack_response(PTP_OK, tid, INTERNAL_OK_PARAMS),
            )

        raise TransportError(f"unhandled mock command: 0x{cmd.code:04x}")

    def release_interface(self) -> None:
        self.interface_released = True


class SpanReader:
    """Short reads inside the approved windows of one open service session.

    The collector `open_reads` hands this object out. The object has no session
    state of its own: the collector owns the sessions and the cleanup.
    """

    def __init__(
        self, collector: "ServiceModeCollector", *, passes: int, device_info: dict[str, str]
    ) -> None:
        self._collector = collector
        self._passes = passes
        self.device_info = device_info
        self.chunk_count = 0
        self.bytes_read = 0

    def _read_sent(self, address: int, length: int) -> tuple[int, bytes]:
        """One 0xF032 read command. The counters count the command when it goes out."""
        self.chunk_count += 1
        self.bytes_read += length
        return self._collector._read_chunk_once(address, length)

    def read(self, address: int, length: int) -> bytes:
        """Read [address, address + length). No retry. An error gives no partial data."""
        assert_span_allowed(address, length, self._collector.windows)
        collected = bytearray()
        offset = 0
        while offset < length:
            step = min(MAX_READ_CHUNK, length - offset)
            chunk_addr = address + offset
            tid_first, first = self._read_sent(chunk_addr, step)
            if self._passes != 1:
                tid_repeated, repeated = self._read_sent(chunk_addr, step)
                if tid_first == tid_repeated:
                    self._collector.transport_usable = False
                    raise ProtocolStateError("duplicate transaction_id in double-read")
                if (
                    hashlib.sha256(first).digest() != hashlib.sha256(repeated).digest()
                    or first != repeated
                ):
                    raise ProtocolConsistencyError(
                        f"memory changed between consecutive reads at 0x{chunk_addr:x}"
                    )
            collected.extend(first)
            offset += step
        return bytes(collected)


class ServiceModeCollector:
    """Fail-closed read-only PTP service-mode session & double-read state machine."""

    def __init__(
        self,
        transport: MemoryTransport,
        *,
        windows: tuple[AddressRange, ...],
    ) -> None:
        self.transport = transport
        self.windows = validate_address_windows(windows)
        self.standard_session = SessionOwnership.NOT_OPENED
        self.maintenance_session = SessionOwnership.NOT_OPENED
        self.transport_usable = True
        self.next_transaction_id = 1

    def _allocate_tid(self) -> int:
        if self.standard_session != SessionOwnership.OWNED:
            return 0
        if self.next_transaction_id > MAX_TRANSACTION_ID:
            self.transport_usable = False
            raise ProtocolStateError("PTP transaction_id exhausted")
        tid = self.next_transaction_id
        self.next_transaction_id += 1
        return tid

    def _exchange_checked(
        self,
        opcode: int,
        params: tuple[int, ...] = (),
    ) -> tuple[PtpContainer | None, PtpContainer]:
        if not self.transport_usable:
            raise ProtocolStateError("transport is tainted; refusing wire traffic")
        tid = self._allocate_tid()
        raw_cmd = encode_command(tid, opcode, params)
        try:
            raw_data, raw_resp = self.transport.exchange(raw_cmd)
            data_ctn = (
                decode_container(raw_data, expected_tid=tid)
                if raw_data is not None
                else None
            )
            if data_ctn is not None and data_ctn.kind != CONTAINER_DATA:
                raise ProtocolFramingError(
                    f"expected Data container (2), got kind={data_ctn.kind}"
                )
            resp_ctn = decode_container(raw_resp, expected_tid=tid)
            if resp_ctn.kind != CONTAINER_RESPONSE:
                raise ProtocolFramingError(
                    f"expected Response container (3), got kind={resp_ctn.kind}"
                )
            return (data_ctn, resp_ctn)
        except Exception:
            self.transport_usable = False
            raise

    def _read_chunk_once(self, address: int, length: int) -> tuple[int, bytes]:
        addr_lo = address & 0xFFFFFFFF
        addr_hi = (address >> 32) & 0xFFFFFFFF
        data_ctn, resp_ctn = self._exchange_checked(
            VENDOR_READ,
            (SUB_READ_MEMORY, addr_lo, addr_hi, length, 0),
        )
        if (
            resp_ctn.code != PTP_OK
            or resp_ctn.params != INTERNAL_OK_PARAMS
            or data_ctn is None
            or len(data_ctn.payload) != length
        ):
            self.transport_usable = False
            raise ProtocolStateError(
                f"invalid 0xF032 reply at 0x{address:x}: "
                f"code=0x{resp_ctn.code:04x} params={resp_ctn.params!r}"
            )
        return (resp_ctn.transaction_id, data_ctn.payload)

    def _cleanup(self) -> None:
        try:
            if (
                self.transport_usable
                and self.maintenance_session == SessionOwnership.OWNED
            ):
                try:
                    data_ctn, resp_ctn = self._exchange_checked(
                        VENDOR_CONTROL,
                        (SUB_CLOSE_INTERNAL, 0, 0, 0, 0),
                    )
                    if (
                        data_ctn is None
                        and resp_ctn.code == PTP_OK
                        and resp_ctn.params == INTERNAL_OK_PARAMS
                    ):
                        self.maintenance_session = SessionOwnership.CLOSE_ACKNOWLEDGED
                    else:
                        self.maintenance_session = SessionOwnership.UNKNOWN
                        self.transport_usable = False
                except Exception:
                    self.maintenance_session = SessionOwnership.UNKNOWN
                    self.transport_usable = False

            if (
                self.transport_usable
                and self.standard_session == SessionOwnership.OWNED
            ):
                try:
                    data_ctn, resp_ctn = self._exchange_checked(CLOSE_SESSION, ())
                    if (
                        data_ctn is None
                        and resp_ctn.code == PTP_OK
                        and resp_ctn.params == ()
                    ):
                        self.standard_session = SessionOwnership.CLOSE_ACKNOWLEDGED
                    else:
                        self.standard_session = SessionOwnership.UNKNOWN
                        self.transport_usable = False
                except Exception:
                    self.standard_session = SessionOwnership.UNKNOWN
                    self.transport_usable = False
        finally:
            self.transport.release_interface()

    def probe_service_mode(self) -> dict[str, str]:
        """Enter the internal service session and leave it again. Sends no memory read."""
        try:
            return self._open_sessions()
        finally:
            self._cleanup()

    def _open_sessions(self) -> dict[str, str]:
        """Steps 1-3: GetDeviceInfo, OpenSession(1), and internal OpenSession (0xF001)."""
        # 1. GetDeviceInfo (tid = 0)
        dev_data, dev_resp = self._exchange_checked(GET_DEVICE_INFO, ())
        if (
            dev_data is None
            or dev_resp.code != PTP_OK
            or dev_resp.params != ()
        ):
            self.transport_usable = False
            raise ProtocolStateError("GetDeviceInfo (0x1001) failed")
        try:
            device_info = parse_device_info_strings(dev_data.payload)
        except ProtocolFramingError:
            self.transport_usable = False
            raise

        # 2. OpenSession(1) (tid = 0)
        open_data, open_resp = self._exchange_checked(OPEN_SESSION, (1,))
        if (
            open_data is None
            and open_resp.code == PTP_SESSION_ALREADY_OPEN
            and open_resp.params == ()
        ):
            self.standard_session = SessionOwnership.ALREADY_OPEN
            raise ProtocolStateError(
                "standard PTP session is already open (0x201e); refusing to steal or close"
            )
        if (
            open_data is not None
            or open_resp.code != PTP_OK
            or open_resp.params != ()
        ):
            self.transport_usable = False
            raise ProtocolStateError(
                f"OpenSession (0x1002) failed: 0x{open_resp.code:04x}"
            )
        self.standard_session = SessionOwnership.OWNED
        self.next_transaction_id = 1

        # 3. Open internal service session 0x94FD(0xF001, 0, 0, 0, 0) (tid = 1)
        m_data, m_resp = self._exchange_checked(
            VENDOR_CONTROL,
            (SUB_OPEN_INTERNAL, 0, 0, 0, 0),
        )
        if (
            m_data is None
            and m_resp.code == PTP_OK
            and m_resp.params == INTERNAL_ALREADY_OPEN_PARAMS
        ):
            self.maintenance_session = SessionOwnership.ALREADY_OPEN
            raise ProtocolStateError(
                "internal maintenance session is already open (0x201e); aborting reads"
            )
        if (
            m_data is not None
            or m_resp.code != PTP_OK
            or m_resp.params != INTERNAL_OK_PARAMS
        ):
            self.transport_usable = False
            raise ProtocolStateError(
                f"internal OpenSession (0xF001) failed: code=0x{m_resp.code:04x} "
                f"params={m_resp.params!r}"
            )
        self.maintenance_session = SessionOwnership.OWNED
        return device_info

    def read_window(
        self, address: int, length: int, *, passes: int = DEFAULT_READ_PASSES
    ) -> ReadReceipt:
        """Execute zero-retry session open, chunked reads, and safe cleanup.

        `passes` is 2 by default: each chunk is read twice in a row and must agree.
        `passes` 1 reads each chunk once. Use it for a capture against time. The
        data of that capture can hold two moments of the memory.
        """
        if passes not in (1, DEFAULT_READ_PASSES):
            raise ValueError("passes must be 1 or 2")
        assert_span_allowed(address, length, self.windows)

        try:
            device_info = self._open_sessions()

            # 4. Chunked consecutive double-reads (<= 1024 bytes each, zero retries)
            collected = bytearray()
            chunk_count = 0
            offset = 0
            while offset < length:
                step = min(MAX_READ_CHUNK, length - offset)
                chunk_addr = address + offset
                tid_first, first = self._read_chunk_once(chunk_addr, step)
                if passes == 1:
                    collected.extend(first)
                    chunk_count += 1
                    offset += step
                    continue
                tid_repeated, repeated = self._read_chunk_once(chunk_addr, step)
                if tid_first == tid_repeated:
                    self.transport_usable = False
                    raise ProtocolStateError("duplicate transaction_id in double-read")
                if (
                    hashlib.sha256(first).digest()
                    != hashlib.sha256(repeated).digest()
                    or first != repeated
                ):
                    raise ProtocolConsistencyError(
                        f"memory changed between consecutive reads at 0x{chunk_addr:x}"
                    )
                collected.extend(first)
                chunk_count += 1
                offset += step

            payload = bytes(collected)
            return ReadReceipt(
                address=address,
                length=length,
                data=payload,
                sha256=hashlib.sha256(payload).hexdigest(),
                chunk_count=chunk_count,
                device_info=device_info,
                atomic_snapshot=False,
            )
        finally:
            self._cleanup()

    @contextlib.contextmanager
    def open_reads(self, *, passes: int = DEFAULT_READ_PASSES):
        """One service session for many short reads inside the approved windows.

        `read_window` opens one session for one span. Use `open_reads` for a read
        plan whose addresses come from data, for example a pointer table. The
        object that the `with` block gets has `read(address, length) -> bytes`.
        Zero retries. The first error stops the plan. The cleanup runs in all
        cases.
        """
        if passes not in (1, DEFAULT_READ_PASSES):
            raise ValueError("passes must be 1 or 2")
        try:
            device_info = self._open_sessions()
            yield SpanReader(self, passes=passes, device_info=device_info)
        finally:
            self._cleanup()


def _build_minimal_self_test_device_info() -> bytes:
    empty_arrays = struct.pack("<5I", 0, 0, 0, 0, 0)
    empty_strings = b"\x00\x00\x00\x00"
    return (
        struct.pack("<HIH", 100, 0x0000000A, 100)
        + b"\x00"
        + struct.pack("<H", 0)
        + empty_arrays
        + empty_strings
    )


def run_self_test() -> dict[str, object]:
    """Run deterministic in-memory wire vector and mock-session self-checks."""
    get_dev_info = encode_command(0, GET_DEVICE_INFO, ())
    open_session = encode_command(0, OPEN_SESSION, (1,))
    open_internal = encode_command(1, VENDOR_CONTROL, (SUB_OPEN_INTERNAL, 0, 0, 0, 0))
    read_mem = encode_command(
        2,
        VENDOR_READ,
        (SUB_READ_MEMORY, 0x00000000, 0x0000000A, 64, 0),
    )

    write_blocked = False
    try:
        encode_command(1, VENDOR_WRITE_FORBIDDEN, (SUB_WRITE_FORBIDDEN, 0, 0, 4, 0))
    except PermissionError:
        write_blocked = True

    windows = (AddressRange(0xA00000000, 0xA00001000, "ram_test"),)
    transport = MockPtpTransport(
        device_info_payload=_build_minimal_self_test_device_info(),
        memory_regions={0xA00000000: b"\x5A" * 64},
    )
    collector = ServiceModeCollector(transport, windows=windows)
    receipt = collector.read_window(0xA00000000, 64)

    hardware_modules = [
        name
        for name in sys.modules
        if name in ("usb", "pyusb") or name.startswith("usb.")
    ]

    checks = {
        "get_device_info_vector_ok": (
            get_dev_info == b"\x0c\x00\x00\x00\x01\x00\x01\x10\x00\x00\x00\x00"
        ),
        "open_session_len_16": len(open_session) == 16,
        "vendor_containers_len_32": len(open_internal) == 32 and len(read_mem) == 32,
        "write_opcode_blocked": write_blocked,
        "mock_double_read_ok": (
            receipt.length == 64
            and receipt.chunk_count == 1
            and receipt.atomic_snapshot is False
            and collector.standard_session == SessionOwnership.CLOSE_ACKNOWLEDGED
            and collector.maintenance_session == SessionOwnership.CLOSE_ACKNOWLEDGED
            and transport.interface_released is True
        ),
        "zero_hardware_imports": len(hardware_modules) == 0,
    }
    return {
        "module": "tools/usb_service_protocol.py",
        "zero_contact": True,
        "vectors": {
            "0x1001": get_dev_info.hex(),
            "0x1002": open_session.hex(),
            "0x94fd_0xf001": open_internal.hex(),
            "0x94ff_0xf032": read_mem.hex(),
        },
        "checks": checks,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--self-test",
        action="store_true",
        help="execute offline wire-vector and mock-session verification",
    )
    parser.add_argument("--json", action="store_true", help="emit JSON output")
    args = parser.parse_args(argv)

    report = run_self_test()
    if args.json:
        print(json.dumps(report, indent=2))
    elif args.self_test:
        for name, passed in report["checks"].items():
            print(f"check {name}: {'PASS' if passed else 'FAIL'}")
    else:
        parser.print_help()
        return 0

    if not all(report["checks"].values()):
        print("error: usb_service_protocol self-test failed", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
