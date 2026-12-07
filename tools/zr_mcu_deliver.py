#!/usr/bin/env python3
"""Clean-room EXPEED7 Channel-1 MCU frame delivery and D2.2/D2.3 verifier.

Executes bounded power-status (D2.2) and battery-status (D2.3) PIO deliveries
against Nikon ZR C 2.00 inside `zr-qemu`, asserting exact driver register,
FIFO, and consumer callback contracts. Zero camera/USB access.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import struct
import sys
import time

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.zr_mcu_frames import battery_status_frame, power_status_frame, verify_frame  # noqa: E402
from tools.zr_qemu_session import (  # noqa: E402
    ZR_LIMITS_NOTE,
    QemuSession,
    parse_registers,
)

ENTRY_PC = 0x40160000
FAULT_PC = 0x40E033F0
GPIO_DIR_STATUS_ADDR = 0x0D15100C
CH8_DESCRIPTOR_ADDR = 0xA02808780 + 8 * 0x68  # 0xA02808AC0

C200_DEFAULT_PINS: dict[str, int] = {
    "gpio_rx_isr": 0x40E16758,
    "rx_request": 0x40E9A9B4,
    "serial_before_enable": 0x40E14FC8,
    "serial_prefill": 0x40E14FF4,
    "serial_drain": 0x40E15038,
    "serial_rx_isr": 0x40E15478,
    "rx_accepted": 0x40E9AAC8,
    "rx_after_flag_clear": 0x40E9AB08,
    "power_event_consumer": 0x40F7E264,
    "battery_callback": 0x40ED1380,
    "serial_objects": 0xA02808780,
    "fault_cpu_exception_context": 0x40E033F0,
}


def find_gic_path(sess: QemuSession) -> str:
    """Locate the unique ARM GICv3 child node and verify `unnamed-gpio-in[26]`."""
    assert sess.qmp is not None
    children = sess.qmp.qom_list("/machine/unattached")
    gics = [c for c in children if c.get("type") == "child<arm-gicv3>"]
    if len(gics) != 1:
        raise RuntimeError(f"Expected unique arm-gicv3 under /machine/unattached, got {gics}")
    gic_path = f"/machine/unattached/{gics[0]['name']}"
    props = {item.get("name") for item in sess.qmp.qom_list(gic_path)}
    if "unnamed-gpio-in[26]" not in props:
        raise RuntimeError(f"Missing unnamed-gpio-in[26] on {gic_path}")
    return gic_path


def inspect_channel8_descriptor(sess: QemuSession, serial_objects: int) -> dict[str, object]:
    """Read Channel 8 serial descriptor metadata from guest RAM."""
    assert sess.qt is not None
    addr = serial_objects + 8 * 0x68
    raw = sess.qt.read_bytes(addr, 0x68)
    channel = struct.unpack_from("<I", raw, 8)[0]
    tx_ptr = struct.unpack_from("<Q", raw, 0x20)[0]
    total = struct.unpack_from("<I", raw, 0x28)[0]
    rx_ptr = struct.unpack_from("<Q", raw, 0x30)[0]
    return {
        "descriptor_addr": hex(addr),
        "channel": channel,
        "tx_ptr": hex(tx_ptr),
        "total_words": total,
        "rx_ptr": hex(rx_ptr),
        "rx_is_zero": rx_ptr == 0,
    }


def settle_host(sess: QemuSession, seconds: float) -> dict[str, object]:
    """Run guest for `seconds` of host wall time while monitoring CPU faults."""
    assert sess.qmp is not None
    sess.arm_bp(FAULT_PC)
    t0 = time.monotonic()
    sess.qmp.cont()
    while True:
        st = sess.qmp.query_status()
        if not st["running"]:
            regs = parse_registers(sess.qmp.hmp("info registers", 0))
            raise RuntimeError(f"Unexpected guest stop during settle: PC={hex(regs.get('PC', 0))}")
        if time.monotonic() - t0 >= seconds:
            sess.qmp.stop()
            break
        time.sleep(0.05)
    sess.disarm_bp(FAULT_PC)
    return {
        "host_seconds": round(time.monotonic() - t0, 4),
        "virtual_ns": sess.virtual_ns(),
    }


def deliver_channel1_frame(
    sess: QemuSession,
    frame: bytes,
    pins: dict[str, int],
    *,
    timeout_sec: float = 20.0,
) -> dict[str, object]:
    """Execute the 7-step EXPEED7 Channel-1 PIO delivery handshake."""
    assert sess.qmp is not None and sess.qt is not None and sess.gdb is not None
    if not verify_frame(frame):
        raise ValueError("Frame must be a checksum-valid 256-byte frame")

    serial_objects = pins["serial_objects"]
    gic_path = find_gic_path(sess)

    # 1. Assert RX-ready GPIO level bit 3 at 0x0d15100c
    old_gpio = sess.qt.read_u32(GPIO_DIR_STATUS_ADDR)
    sess.qt.write_u32(GPIO_DIR_STATUS_ADDR, old_gpio | 8)

    # 2. Pulse unnamed-gpio-in[26] until gpio_rx_isr hits, then clear IRQ line
    sess.qt.set_irq_in(gic_path, "unnamed-gpio-in", 26, 1)
    try:
        cpu_isr, hit_pc, hit_label, _ = sess.wait_for_bp(
            {pins["gpio_rx_isr"]: "gpio_rx_isr", FAULT_PC: "fault"},
            timeout_sec=timeout_sec,
            disarm_on_hit=True,
        )
        if hit_label != "gpio_rx_isr":
            raise RuntimeError(f"Fault before gpio_rx_isr: {hit_pc:#x}")
    finally:
        sess.qt.set_irq_in(gic_path, "unnamed-gpio-in", 26, 0)

    # 3. Stop at rx_request; verify X0 == 1 and read TX/RX descriptor pointers at X1
    cpu_req, hit_pc, hit_label, regs_req = sess.wait_for_bp(
        {pins["rx_request"]: "rx_request", FAULT_PC: "fault"},
        timeout_sec=timeout_sec,
        disarm_on_hit=True,
    )
    if hit_label != "rx_request":
        raise RuntimeError(f"Fault before rx_request: {hit_pc:#x}")
    if regs_req.get("X00") != 1:
        raise RuntimeError(f"rx_request expected X0 == 1, got {regs_req.get('X00')!r}")
    desc_bytes = sess.qt.read_bytes(regs_req["X01"], 0x20)
    tx_ptr, rx_ptr = struct.unpack_from("<QQ", desc_bytes, 0)

    # 4. Channel-1 filtered stops at serial_before_enable and serial_prefill
    cpu_be, regs_be, steps_be = sess.wait_for_channel_bp(
        pins["serial_before_enable"],
        "serial_before_enable",
        channel=1,
        serial_objects_base=serial_objects,
        timeout_sec=timeout_sec,
        fault_pc=FAULT_PC,
    )
    cpu_pre, regs_pre, steps_pre = sess.wait_for_channel_bp(
        pins["serial_prefill"],
        "serial_prefill",
        channel=1,
        serial_objects_base=serial_objects,
        timeout_sec=timeout_sec,
        fault_pc=FAULT_PC,
    )
    ch1_prefill = sess.qmp.qom_get_json("/machine", "serial-state")[1]
    if not (
        ch1_prefill.get("pio_active") is True
        and ch1_prefill.get("tx_queued") == 64
        and ch1_prefill.get("rx_queued") == 0
    ):
        raise RuntimeError(f"Unexpected ch1 prefill state: {ch1_prefill}")

    # 5. Save TX/RX 256-B snapshots, clock first 128 bytes, verify ISR + drain
    tx_before = sess.qt.read_bytes(tx_ptr, 256)
    rx_before = sess.qt.read_bytes(rx_ptr, 256)
    sess.qmp.qom_set("/machine", "serial-clock", "1:" + frame[:128].hex())
    last_tx_1 = bytes.fromhex(str(sess.qmp.qom_get("/machine", "serial-last-tx")))

    cpu_rx_isr, hit_pc, hit_label, _ = sess.wait_for_bp(
        {pins["serial_rx_isr"]: "serial_rx_isr", FAULT_PC: "fault"},
        timeout_sec=timeout_sec,
        disarm_on_hit=True,
    )
    if hit_label != "serial_rx_isr":
        raise RuntimeError(f"Fault before serial_rx_isr: {hit_pc:#x}")

    cpu_drain, regs_drain, steps_drain = sess.wait_for_channel_bp(
        pins["serial_drain"],
        "serial_drain",
        channel=1,
        serial_objects_base=serial_objects,
        timeout_sec=timeout_sec,
        fault_pc=FAULT_PC,
    )
    ch1_drain = sess.qmp.qom_get_json("/machine", "serial-state")[1]
    if not (
        ch1_drain.get("read") == 64
        and ch1_drain.get("tx_queued") == 64
        and ch1_drain.get("rx_queued") == 0
    ):
        raise RuntimeError(f"Unexpected ch1 drain state: {ch1_drain}")
    rx_mid = sess.qt.read_bytes(rx_ptr, 128)
    if rx_mid != frame[:128]:
        raise RuntimeError("First 128 RX bytes did not match delivered frame chunk 0")

    # 6. Clock second 128 bytes
    sess.qmp.qom_set("/machine", "serial-clock", "1:" + frame[128:].hex())
    last_tx_2 = bytes.fromhex(str(sess.qmp.qom_get("/machine", "serial-last-tx")))

    # 7. Restore GPIO bit and wait for rx_accepted; verify complete 256-B RX buffer
    sess.qt.write_u32(GPIO_DIR_STATUS_ADDR, old_gpio)
    cpu_acc, hit_pc, hit_label, regs_acc = sess.wait_for_bp(
        {pins["rx_accepted"]: "rx_accepted", FAULT_PC: "fault"},
        timeout_sec=timeout_sec,
        disarm_on_hit=True,
    )
    if hit_label != "rx_accepted":
        raise RuntimeError(f"Fault before rx_accepted: {hit_pc:#x}")
    rx_after = sess.qt.read_bytes(rx_ptr, 256)
    if rx_after != frame:
        raise RuntimeError("Full 256-B RX buffer at rx_accepted did not match delivered frame")

    return {
        "gic_path": gic_path,
        "gpio_old": hex(old_gpio),
        "tx_ptr": hex(tx_ptr),
        "rx_ptr": hex(rx_ptr),
        "frame_sha256": hashlib.sha256(frame).hexdigest(),
        "tx_before_sha256": hashlib.sha256(tx_before).hexdigest(),
        "rx_before_sha256": hashlib.sha256(rx_before).hexdigest(),
        "tx_wire_sha256": hashlib.sha256(last_tx_1 + last_tx_2).hexdigest(),
        "tx_matches_before": (last_tx_1 + last_tx_2) == tx_before,
        "rx_matches_frame": rx_after == frame,
        "cpus": {
            "gpio_rx_isr": cpu_isr,
            "rx_request": cpu_req,
            "serial_before_enable": cpu_be,
            "serial_prefill": cpu_pre,
            "serial_rx_isr": cpu_rx_isr,
            "serial_drain": cpu_drain,
            "rx_accepted": cpu_acc,
        },
        "other_channel_steps": {
            "serial_before_enable": steps_be,
            "serial_prefill": steps_pre,
            "serial_drain": steps_drain,
        },
        "serial1_prefill": ch1_prefill,
        "serial1_drain": ch1_drain,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="D2.2 power-status and D2.3 battery-status Channel-1 delivery")
    ap.add_argument("--mode", choices=("power", "battery"), required=True)
    ap.add_argument("--qemu", type=Path, required=True)
    ap.add_argument("--firmware", type=Path, required=True)
    ap.add_argument("--roms-dir", type=Path, required=True)
    ap.add_argument("--manifest", type=Path, required=True)
    ap.add_argument("--work-dir", type=Path, required=True)
    ap.add_argument("--receipt", type=Path, required=True)
    ap.add_argument("--settle-seconds", type=float, default=20.0)
    ap.add_argument("--timeout-seconds", type=float, default=20.0)
    ap.add_argument(
        "--serial8-peer",
        action="store_true",
        help="Enable QEMU serial8-write-clock-peer=8:a02808ac0:16384 for Channel 8",
    )
    args = ap.parse_args(argv)

    extra_props = f"serial8-write-clock-peer=8:{CH8_DESCRIPTOR_ADDR:x}:16384" if args.serial8_peer else ""
    receipt: dict[str, object] = {
        "schema": f"d2-{'2-power-status' if args.mode == 'power' else '3-battery'}/1",
        "limits": ZR_LIMITS_NOTE,
        "mode": args.mode,
        "serial8_peer_enabled": args.serial8_peer,
        "settle_seconds": args.settle_seconds,
        "passed": False,
    }
    wall_t0 = time.monotonic()

    try:
        with QemuSession(
            qemu_bin=args.qemu,
            firmware=args.firmware,
            roms_dir=args.roms_dir,
            manifest_path=args.manifest,
            work_dir=args.work_dir,
            extra_machine_props=extra_props,
        ) as sess:
            assert sess.qmp is not None and sess.qt is not None

            # Boot to entry 0x40160000 and settle
            cpu, hit_pc, hit_label, _ = sess.wait_for_bp(
                {ENTRY_PC: "entry", FAULT_PC: "fault"}, timeout_sec=10.0, disarm_on_hit=True
            )
            if hit_label != "entry":
                raise RuntimeError(f"Expected entry BP at {ENTRY_PC:#x}, got {hit_pc:#x}")

            receipt["settle_initial"] = settle_host(sess, args.settle_seconds)
            if args.serial8_peer:
                receipt["channel8_descriptor"] = inspect_channel8_descriptor(
                    sess, C200_DEFAULT_PINS["serial_objects"]
                )

            # Deliver power-status frame (enum2 at body[0x1c] = 2)
            pwr_frame = power_status_frame({0x1C: 2})
            receipt["power_delivery"] = deliver_channel1_frame(
                sess, pwr_frame, C200_DEFAULT_PINS, timeout_sec=args.timeout_seconds
            )
            cpu_pwr, hit_pc, hit_label, regs_pwr = sess.wait_for_bp(
                {C200_DEFAULT_PINS["power_event_consumer"]: "power_event_consumer", FAULT_PC: "fault"},
                timeout_sec=args.timeout_seconds,
                disarm_on_hit=True,
            )
            if hit_label != "power_event_consumer":
                raise RuntimeError(f"Fault waiting for power_event_consumer: {hit_pc:#x}")
            pwr_event_payload = sess.qt.read_bytes(regs_pwr["X01"], 12)
            x0_pwr = regs_pwr.get("X00", 0)
            receipt["power_consumer"] = {
                "cpu": cpu_pwr,
                "pc": hex(hit_pc),
                "x00": hex(x0_pwr),
                "x01": hex(regs_pwr.get("X01", 0)),
                "expected_x00_matched": x0_pwr == 0x05020101,
                "event_sha256": hashlib.sha256(pwr_event_payload).hexdigest(),
            }
            if x0_pwr != 0x05020101:
                raise RuntimeError(f"power_event_consumer X0={x0_pwr:#x}, expected 0x05020101")

            if args.mode == "battery":
                receipt["settle_pre_battery"] = settle_host(sess, 1.0)
                bat_frame = battery_status_frame(0)
                receipt["battery_delivery"] = deliver_channel1_frame(
                    sess, bat_frame, C200_DEFAULT_PINS, timeout_sec=args.timeout_seconds
                )
                cpu_bat, hit_pc, hit_label, regs_bat = sess.wait_for_bp(
                    {C200_DEFAULT_PINS["battery_callback"]: "battery_callback", FAULT_PC: "fault"},
                    timeout_sec=args.timeout_seconds,
                    disarm_on_hit=True,
                )
                if hit_label != "battery_callback":
                    raise RuntimeError(f"Fault waiting for battery_callback: {hit_pc:#x}")
                x0_bat = regs_bat.get("X00", 0)
                bat_payload = sess.qt.read_bytes(regs_bat["X01"], 0x94)
                w0, w1 = struct.unpack_from("<II", bat_payload, 0)
                receipt["battery_consumer"] = {
                    "cpu": cpu_bat,
                    "pc": hex(hit_pc),
                    "x00": hex(x0_bat),
                    "x01": hex(regs_bat.get("X01", 0)),
                    "expected_x00_matched": x0_bat == 0x430E0001,
                    "payload_first_two_u32": [w0, w1],
                    "expected_payload_matched": (w0, w1) == (1, 0),
                    "payload_sha256": hashlib.sha256(bat_payload).hexdigest(),
                }
                if x0_bat != 0x430E0001 or (w0, w1) != (1, 0):
                    raise RuntimeError(f"battery_callback mismatch: X0={x0_bat:#x}, words={(w0, w1)}")

            unknown = sess.stderr_unknown_lines()
            receipt["unknown_count"] = len(unknown)
            receipt["unknown_lines"] = unknown[:20]
            receipt["virtual_ns"] = sess.virtual_ns()
            receipt["passed"] = len(unknown) == 0
    except Exception as exc:
        receipt["error"] = repr(exc)
    receipt["host_seconds"] = round(time.monotonic() - wall_t0, 4)

    args.receipt.parent.mkdir(parents=True, exist_ok=True)
    args.receipt.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    return 0 if receipt.get("passed") else 2


if __name__ == "__main__":
    raise SystemExit(main())
