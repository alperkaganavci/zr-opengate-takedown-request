"""Fake-USB unit tests for the live Nikon ZR cable link. No test here touches real USB."""
from __future__ import annotations

import contextlib
import hashlib
import io
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

from tools import usb_service_protocol as proto
from tools import zr_usb_live as live

REPO_ROOT = Path(__file__).resolve().parent.parent
READ_ONLY_WIRE_OPCODES = {
    proto.GET_DEVICE_INFO,
    proto.OPEN_SESSION,
    proto.VENDOR_CONTROL,
    proto.VENDOR_READ,
    proto.CLOSE_SESSION,
}


def _encode_ptp_string(text: str) -> bytes:
    if not text:
        return b"\x00"
    utf16_units = text.encode("utf-16-le") + b"\x00\x00"
    return bytes((len(utf16_units) // 2,)) + utf16_units


def _encode_u16_array(values: tuple[int, ...]) -> bytes:
    return struct.pack(f"<I{len(values)}H", len(values), *values)


def _build_synthetic_device_info(
    *,
    model: str = "ZR",
    device_version: str = "C 2.00",
    operations: tuple[int, ...] = (0x1001, 0x1002, 0x1003, 0x94FD, 0x94FE, 0x94FF),
) -> bytes:
    return b"".join(
        (
            struct.pack("<HIH", 100, 0x0000000A, 100),
            _encode_ptp_string("nikon.co.jp: 1.0"),
            struct.pack("<H", 0),
            _encode_u16_array(operations),
            _encode_u16_array(()),
            _encode_u16_array(()),
            _encode_u16_array(()),
            _encode_u16_array(()),
            _encode_ptp_string("Nikon Corporation"),
            _encode_ptp_string(model),
            _encode_ptp_string(device_version),
            _encode_ptp_string("0000001"),
        )
    )


class FakeEndpoint:
    def __init__(self, address: int, attributes: int, packet: int) -> None:
        self.bEndpointAddress = address
        self.bmAttributes = attributes
        self.wMaxPacketSize = packet


class FakeInterface:
    def __init__(
        self,
        endpoints: list[FakeEndpoint],
        *,
        number: int = 0,
        klass: tuple[int, int, int] = (6, 1, 1),
    ) -> None:
        self.bInterfaceNumber = number
        self.bInterfaceClass, self.bInterfaceSubClass, self.bInterfaceProtocol = klass
        self._endpoints = list(endpoints)

    def __iter__(self):
        return iter(self._endpoints)


class FakeConfiguration:
    def __init__(self, interfaces: list[FakeInterface]) -> None:
        self._interfaces = list(interfaces)

    def __iter__(self):
        return iter(self._interfaces)


class FakeCamera:
    """A Nikon PTP camera at the USB packet level. A MockPtpTransport answers commands."""

    def __init__(
        self,
        *,
        product_id: int = 0x0458,
        packet: int = 64,
        camera_mock: proto.MockPtpTransport,
        interface: FakeInterface | None = None,
    ) -> None:
        self.idVendor = 0x04B0
        self.idProduct = product_id
        self.bcdDevice = 0x0100
        self.iProduct = 2
        self.product = "NIKON ZR (fake)"
        self.speed = 4
        self.interface = interface or FakeInterface(
            [
                FakeEndpoint(0x01, 0x02, packet),  # bulk OUT
                FakeEndpoint(0x81, 0x02, packet),  # bulk IN
                FakeEndpoint(0x82, 0x03, packet),  # interrupt IN
            ]
        )
        self.camera_mock = camera_mock
        self.packet = packet
        self.claimed = False
        self.released = 0
        self.disposed = 0
        self.pending = bytearray()
        self.written: list[tuple[int, bytes]] = []
        self.read_sizes: list[int] = []
        self.fail_next_read: Exception | None = None

    def get_active_configuration(self) -> FakeConfiguration:
        return FakeConfiguration([self.interface])

    def write(self, endpoint: int, data: bytes, timeout: int | None = None) -> int:
        if not self.claimed:
            raise RuntimeError("interface not claimed")
        payload = bytes(data)
        self.written.append((endpoint, payload))
        for container in self.camera_mock.exchange(payload):
            if container is not None:
                self.pending.extend(container)
        return len(payload)

    def read(self, endpoint: int, size: int, timeout: int | None = None) -> bytes:
        if not self.claimed:
            raise RuntimeError("interface not claimed")
        if self.fail_next_read is not None:
            error, self.fail_next_read = self.fail_next_read, None
            raise error
        self.read_sizes.append(size)
        chunk = bytes(self.pending[: self.packet])
        del self.pending[: self.packet]
        return chunk


class FakeUsb:
    """Stand-in for the `usb` package. It records each call and touches no hardware."""

    def __init__(self, cameras: list[FakeCamera], *, busy: bool = False) -> None:
        self.cameras = list(cameras)
        self.busy = busy
        self.calls: list[tuple[str, object]] = []
        self.core = SimpleNamespace(find=self._find)
        self.util = SimpleNamespace(
            claim_interface=self._claim,
            release_interface=self._release,
            dispose_resources=self._dispose,
            get_string=lambda device, index: device.product,
        )

    def _find(self, find_all: bool = False, idVendor: int | None = None, **_: object):
        self.calls.append(("find", idVendor))
        return [camera for camera in self.cameras if camera.idVendor == idVendor]

    def _claim(self, device: FakeCamera, number: int) -> None:
        self.calls.append(("claim", number))
        if self.busy:
            raise RuntimeError("Resource busy")
        device.claimed = True

    def _release(self, device: FakeCamera, number: int) -> None:
        self.calls.append(("release", number))
        device.claimed = False
        device.released += 1

    def _dispose(self, device: FakeCamera) -> None:
        device.disposed += 1


def _camera(**camera_options: object) -> tuple[FakeCamera, FakeUsb]:
    camera_mock_options = {
        key: camera_options.pop(key)
        for key in list(camera_options)
        if key
        in (
            "device_info_payload",
            "memory_regions",
            "open_session_code",
            "open_internal_params",
        )
    }
    camera_mock_options.setdefault(
        "device_info_payload", _build_synthetic_device_info()
    )
    camera = FakeCamera(camera_mock=proto.MockPtpTransport(**camera_mock_options), **camera_options)
    return camera, FakeUsb([camera])


def _run(argv: list[str], usb: FakeUsb) -> tuple[int, dict[str, object], str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = live.main(argv, usb=usb)
    text = out.getvalue()
    try:
        report = json.loads(text)
    except json.JSONDecodeError:
        report = {}
    return code, report, err.getvalue()


class UsbPtpTransportTests(unittest.TestCase):
    def test_parse_device_info_operations_agrees_with_the_strings_parser(self) -> None:
        payload = _build_synthetic_device_info(operations=(0x1001, 0x94FD, 0x94FF))
        self.assertEqual(live.parse_device_info_operations(payload), (0x1001, 0x94FD, 0x94FF))
        self.assertEqual(proto.parse_device_info_strings(payload)["model"], "ZR")
        empty = _build_synthetic_device_info(operations=())
        self.assertEqual(live.parse_device_info_operations(empty), ())
        self.assertEqual(proto.parse_device_info_strings(empty)["device_version"], "C 2.00")
        with self.assertRaises(proto.ProtocolFramingError):
            live.parse_device_info_operations(payload[:5])
        with self.assertRaises(proto.ProtocolFramingError):
            live.parse_device_info_operations(b"")

    def test_guard_refuses_write_bytes_before_the_cable(self) -> None:
        camera, usb = _camera()
        transport = live.open_nikon_transport(usb)
        memory_write = struct.pack(
            "<IHHI5I", 32, proto.CONTAINER_COMMAND, proto.VENDOR_WRITE_FORBIDDEN,
            1, proto.SUB_WRITE_FORBIDDEN, 0, 0, 4, 0,
        )
        with self.assertRaises(proto.TransportError):
            transport.exchange(memory_write)
        self.assertEqual(camera.written, [])
        self.assertFalse(transport.usable)
        with self.assertRaises(proto.TransportError):
            transport.exchange(proto.encode_command(0, proto.GET_DEVICE_INFO, ()))
        self.assertEqual(camera.written, [])

    def test_exchange_reassembles_multi_packet_data_and_response(self) -> None:
        payload = bytes(range(256)) * 2  # 512 payload bytes = 9 packets of 64
        camera, usb = _camera(device_info_payload=payload)
        transport = live.open_nikon_transport(usb)
        self.assertEqual(transport.description["product_id"], 0x0458)
        self.assertEqual(transport.description["usb_speed"], "super")

        raw_data, raw_resp = transport.exchange(
            proto.encode_command(0, proto.GET_DEVICE_INFO, ())
        )

        data = proto.decode_container(raw_data, expected_tid=0)
        self.assertEqual((data.kind, data.code, data.payload), (proto.CONTAINER_DATA, proto.GET_DEVICE_INFO, payload))
        resp = proto.decode_container(raw_resp, expected_tid=0)
        self.assertEqual((resp.kind, resp.code, resp.params), (proto.CONTAINER_RESPONSE, proto.PTP_OK, ()))
        command = proto.encode_command(0, proto.GET_DEVICE_INFO, ())
        self.assertEqual(camera.written, [(0x01, command)])
        self.assertEqual(set(camera.read_sizes), {live.DEFAULT_READ_SIZE})

    def test_response_only_and_leftover_bytes_in_one_packet(self) -> None:
        # 13-byte Data container + 12-byte Response = 25 bytes: one packet holds both
        camera, usb = _camera(packet=32, device_info_payload=b"\xAA")
        transport = live.open_nikon_transport(usb)

        raw_data, raw_resp = transport.exchange(
            proto.encode_command(0, proto.GET_DEVICE_INFO, ())
        )

        self.assertEqual(len(raw_data), 13)
        self.assertEqual(len(raw_resp), 12)
        self.assertEqual(len(camera.read_sizes), 1)
        none_data, none_resp = transport.exchange(
            proto.encode_command(0, proto.OPEN_SESSION, (1,))
        )
        self.assertIsNone(none_data)
        self.assertEqual(proto.decode_container(none_resp, expected_tid=0).code, proto.PTP_OK)

    def test_timeout_taints_the_link_and_releases_once(self) -> None:
        camera, usb = _camera()
        transport = live.open_nikon_transport(usb)
        camera.fail_next_read = RuntimeError("Operation timed out")
        command = proto.encode_command(0, proto.GET_DEVICE_INFO, ())
        with self.assertRaises(proto.TransportError):
            transport.exchange(command)
        self.assertFalse(transport.usable)
        with self.assertRaises(proto.TransportError):
            transport.exchange(command)
        self.assertEqual(len(camera.written), 1)
        transport.release_interface()
        transport.release_interface()
        self.assertEqual((camera.released, camera.disposed, camera.claimed), (1, 1, False))

    def test_endpoint_rules_and_busy_interface_fail_closed(self) -> None:
        self.assertEqual(
            live.resolve_ptp_endpoints([(0x01, 0x02), (0x81, 0x02)]), (0x01, 0x81, 1024)
        )
        super_speed = FakeInterface(
            [FakeEndpoint(0x01, 0x02, 1024), FakeEndpoint(0x81, 0x02, 1024)]
        )
        self.assertEqual(live.resolve_ptp_endpoints(super_speed), (0x01, 0x81, 1024))
        with self.assertRaises(proto.TransportError):
            live.resolve_ptp_endpoints(
                FakeInterface([FakeEndpoint(0x81, 0x02, 64)])  # bulk IN only
            )

        # A non-PTP interface (for example webcam mode) is not a candidate
        webcam, webcam_usb = _camera()
        webcam.interface = FakeInterface(
            [FakeEndpoint(0x01, 0x02, 64), FakeEndpoint(0x81, 0x02, 64)], klass=(0x0E, 1, 0)
        )
        with self.assertRaisesRegex(proto.TransportError, "no Nikon PTP camera"):
            live.open_nikon_transport(webcam_usb)
        self.assertEqual(webcam_usb.calls, [("find", proto.NIKON_USB_VID)])

        # The photo-import agent holds the interface: clear error, nothing sent
        camera, usb = _camera()
        usb.busy = True
        with self.assertRaisesRegex(proto.TransportError, live.BUSY_INTERFACE_TEXT):
            live.open_nikon_transport(usb)
        self.assertEqual(camera.written, [])
        self.assertEqual(camera.disposed, 1)


class LiveCliTests(unittest.TestCase):
    def test_identify_sends_one_standard_command_and_reports_service_opcodes(self) -> None:
        camera, usb = _camera()

        code, report, _ = _run(["identify", "--json"], usb)

        self.assertEqual(code, 0)
        self.assertEqual((report["model"], report["device_version"]), ("ZR", "C 2.00"))
        self.assertEqual((report["ptp_commands_sent"], report["vendor_commands_sent"]), (1, 0))
        self.assertEqual(
            report["service_opcodes"], {"0x94fd": True, "0x94fe": True, "0x94ff": True}
        )
        self.assertIs(report["serial_number_withheld"], True)
        self.assertNotIn("0000001", json.dumps(report))
        sent = [proto.decode_container(raw) for _, raw in camera.written]
        self.assertEqual([(c.code, c.transaction_id) for c in sent], [(proto.GET_DEVICE_INFO, 0)])
        self.assertEqual((camera.claimed, camera.released), (False, 1))

    def test_identify_reports_absent_service_opcodes_without_error(self) -> None:
        camera, usb = _camera(
            device_info_payload=_build_synthetic_device_info(
                operations=(0x1001, 0x1002, 0x1003)
            )
        )

        code, report, _ = _run(["identify", "--json"], usb)

        self.assertEqual(code, 0)
        self.assertEqual(
            report["service_opcodes"], {"0x94fd": False, "0x94fe": False, "0x94ff": False}
        )
        self.assertEqual(report["vendor_operations"], [])

    def test_no_camera_and_two_cameras_fail_closed(self) -> None:
        code, _, err = _run(["identify", "--json"], FakeUsb([]))
        self.assertEqual(code, 2)
        self.assertIn("no Nikon PTP camera", err)

        second_camera, _ = _camera(product_id=0x0459)
        first_camera, usb = _camera()
        usb.cameras.append(second_camera)
        code, _, err = _run(["identify", "--json"], usb)
        self.assertEqual(code, 2)
        self.assertIn("more than one Nikon device", err)
        self.assertEqual(first_camera.written, [])
        self.assertEqual(second_camera.written, [])

        code, report, _ = _run(["identify", "--json", "--product-id", "0x0459"], usb)
        self.assertEqual(code, 0)
        self.assertEqual(report["transport"]["product_id"], 0x0459)
        self.assertEqual(first_camera.written, [])
        self.assertEqual(len(second_camera.written), 1)

    def test_list_mode_claims_nothing_and_sends_nothing(self) -> None:
        camera, usb = _camera()

        with mock.patch.object(live, "ptp_agent_pids", return_value=[42]):
            code, report, _ = _run(["list", "--json"], usb)

        self.assertEqual(code, 0)
        self.assertEqual(usb.calls, [("find", proto.NIKON_USB_VID)])
        self.assertEqual(report["ptp_commands_sent"], 0)
        self.assertEqual(report["devices"][0]["product"], "NIKON ZR (fake)")
        self.assertEqual(report["ptp_agent_pids"], [42])
        self.assertIn("killall PTPCamera", str(report["ptp_agent_hint"]))
        self.assertEqual(camera.written, [])

    def test_no_mode_and_unapproved_probe_need_no_usb(self) -> None:
        _, usb = _camera()
        for argv in ([], ["probe"], ["read", "--window", "0", "1"], ["read", "--approve-read"]):
            with self.subTest(argv=argv):
                with contextlib.redirect_stderr(io.StringIO()):
                    with self.assertRaises(SystemExit) as ctx:
                        live.main(argv, usb=usb)
                self.assertEqual(ctx.exception.code, 2)
        self.assertEqual(usb.calls, [])

    def test_approved_probe_enters_and_leaves_with_no_memory_read(self) -> None:
        camera, usb = _camera()

        code, report, _ = _run(["probe", "--json", "--approve-probe"], usb)

        self.assertEqual(code, 0)
        self.assertIs(report["entered_and_left"], True)
        self.assertEqual(report["memory_reads_sent"], 0)
        self.assertEqual(
            (report["maintenance_session"], report["standard_session"]),
            ("close_acknowledged", "close_acknowledged"),
        )
        sent = [proto.decode_container(raw) for _, raw in camera.written]
        self.assertEqual(
            [(c.code, c.params[:1]) for c in sent],
            [
                (proto.GET_DEVICE_INFO, ()),
                (proto.OPEN_SESSION, (1,)),
                (proto.VENDOR_CONTROL, (proto.SUB_OPEN_INTERNAL,)),
                (proto.VENDOR_CONTROL, (proto.SUB_CLOSE_INTERNAL,)),
                (proto.CLOSE_SESSION, ()),
            ],
        )
        self.assertEqual(camera.camera_mock.read_calls, 0)
        self.assertEqual((camera.claimed, camera.released), (False, 1))

    def test_probe_with_a_refused_entry_reports_the_state_and_exits_2(self) -> None:
        camera, usb = _camera(open_internal_params=(0x201D, 0, 0, 0, 0))

        code, report, _ = _run(["probe", "--json", "--approve-probe"], usb)

        self.assertEqual(code, 2)
        self.assertIs(report["entered_and_left"], False)
        self.assertIs(report["link_usable_after_run"], False)
        self.assertEqual(report["maintenance_session"], "not_opened")
        self.assertIn("0xf001", str(report["error"]).lower())
        sent = [proto.decode_container(raw) for _, raw in camera.written]
        self.assertEqual(
            [c.code for c in sent],
            [proto.GET_DEVICE_INFO, proto.OPEN_SESSION, proto.VENDOR_CONTROL],
        )
        self.assertEqual((camera.claimed, camera.released), (False, 1))

    def test_read_needs_approval_window_and_the_capture_folder(self) -> None:
        camera, usb = _camera(memory_regions={0xA00000000: b"\x5A" * 64})
        approved = [
            "--approve-read",
            "--window",
            "0xA00000000",
            "0xA00001000",
            "--address",
            "0xA00000000",
            "--length",
            "64",
            "--label",
            "test",
        ]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with mock.patch.object(live, "CAPTURES_DIR", root):
                # Output outside captures/ is refused before the link opens
                code, _, err = _run(
                    ["read", "--json", *approved, "--out", str(root.parent / "escape.bin")], usb
                )
                self.assertEqual(code, 2)
                self.assertIn("capture output must be a file inside", err)
                # An address outside the approved window is refused before the link opens
                code, _, err = _run(
                    [
                        "read", "--json", "--approve-read", "--window", "0xA00001000",
                        "0xA00002000", "--address", "0xA00000000", "--length", "64",
                    ],
                    usb,
                )
                self.assertEqual(code, 2)
                self.assertIn("outside approved address windows", err)
                self.assertNotIn(("claim", 0), usb.calls)

                code, report, _ = _run(["read", "--json", *approved], usb)

                self.assertEqual(code, 0)
                self.assertEqual(report["sha256"], hashlib.sha256(b"\x5A" * 64).hexdigest())
                self.assertEqual((report["length"], report["chunk_count"]), (64, 1))
                self.assertIs(report["atomic_snapshot"], False)
                names = sorted(path.name for path in root.iterdir())
                self.assertEqual(
                    names, ["read-0xa00000000-64-test.bin", "read-0xa00000000-64-test.bin.receipt.json"]
                )
                self.assertEqual((root / names[0]).read_bytes(), b"\x5A" * 64)
                sent = [proto.decode_container(raw) for _, raw in camera.written]
                self.assertTrue(all(c.code in READ_ONLY_WIRE_OPCODES for c in sent))
                self.assertEqual(
                    [c.code for c in sent].count(proto.VENDOR_READ), 2  # the double read
                )

                # A capture is never overwritten, and that check needs no USB
                usb.calls.clear()
                code, _, err = _run(["read", "--json", *approved], usb)
                self.assertEqual(code, 2)
                self.assertIn("capture output exists", err)
                self.assertEqual(usb.calls, [])
            self.assertEqual((camera.claimed, camera.released), (False, 1))

    def test_read_with_one_pass_reads_each_chunk_once_and_records_the_passes(self) -> None:
        memory = bytes(range(256)) * 8
        # The mock changes byte 0 of the data of its second read call. With one pass that is
        # the only read of the second chunk.
        torn = bytearray(memory[:1500])
        torn[1024] ^= 0xFF
        # The mock changes byte 0 of the data of its second read call.
        camera, usb = _camera(memory_regions={0xA00000000: memory})
        camera.camera_mock.tear_on_read_call = 2
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with mock.patch.object(live, "CAPTURES_DIR", root):
                report = live.run_read(
                    usb, window=(0xA00000000, 0xA00001000), address=0xA00000000,
                    length=1500, label="test", passes=1,
                )
                self.assertEqual((report["passes"], report["chunk_count"]), (1, 2))
                captured = root / "read-0xa00000000-1500-test.bin"
                self.assertEqual(captured.read_bytes(), bytes(torn))
                receipt = json.loads((root / (captured.name + ".receipt.json")).read_text())
                self.assertEqual(receipt["passes"], 1)
                sent = [proto.decode_container(raw) for _, raw in camera.written]
                self.assertEqual([c.code for c in sent].count(proto.VENDOR_READ), 2)
                self.assertEqual(sent[-1].code, proto.CLOSE_SESSION)
                self.assertTrue(all(c.code in READ_ONLY_WIRE_OPCODES for c in sent))
                self.assertEqual((camera.claimed, camera.released), (False, 1))

        # The default of two passes still refuses the same memory.
        camera2, usb2 = _camera(memory_regions={0xA00000000: memory})
        camera2.camera_mock.tear_on_read_call = 2
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(live, "CAPTURES_DIR", Path(tmp)):
                with self.assertRaises(proto.ProtocolConsistencyError):
                    live.run_read(usb2, window=(0xA00000000, 0xA00001000), address=0xA00000000,
                                  length=64, label="test")


class ImportInertiaTest(unittest.TestCase):
    def test_import_does_not_load_pyusb(self) -> None:
        script = (
            "import sys; sys.path.insert(0, sys.argv[1]); import tools.zr_usb_live;"
            " assert 'usb' not in sys.modules, 'pyusb loaded at import'"
        )
        result = subprocess.run(
            [sys.executable, "-I", "-c", script, str(REPO_ROOT)],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
