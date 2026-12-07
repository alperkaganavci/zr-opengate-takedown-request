#!/usr/bin/env python3
"""D2.0 QEMU diagnosis & 12-item guest RAM content proof (no new external inputs).

Clean-room script using `tools/zr_qemu_session.py`. Never prints or stores raw
bytes from captures or ROMs — only SHA-256 digests, offsets, counts, and QOM state.
"""
from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import struct
import sys
import time

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.zr_qemu_session import (  # noqa: E402
    ZR_LIMITS_NOTE,
    QemuSession,
    parse_registers,
)

ENTRY_PC = 0x40160000
FAULT_PC = 0x40E033F0
REGISTRY_RAM_ADDR = 0xA02942208
REGISTRY_SIZE = 0x1400
REGISTRY_RECORD_SIZE = 0x30
REGISTRY_RECORD_STRUCT = struct.Struct("<IIQQQII")


def first_diff_offset(a: bytes, b: bytes) -> int | None:
    """Return index of first differing byte, or None if equal up to min length."""
    limit = min(len(a), len(b))
    for i in range(limit):
        if a[i] != b[i]:
            return i
    if len(a) != len(b):
        return limit
    return None


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="D2.0 diagnosis and 12-item RAM SHA-256 verification")
    ap.add_argument("--qemu", type=Path, required=True)
    ap.add_argument("--firmware", type=Path, required=True)
    ap.add_argument("--roms-dir", type=Path, required=True)
    ap.add_argument("--manifest", type=Path, required=True)
    ap.add_argument("--work-dir", type=Path, required=True)
    ap.add_argument("--receipt", type=Path, required=True)
    ap.add_argument("--run-seconds", type=float, default=20.0)
    ap.add_argument("--sample-count", type=int, default=100)
    ap.add_argument("--sample-interval-sec", type=float, default=0.1)
    args = ap.parse_args(argv)

    manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
    manifest_items: dict[str, dict[str, object]] = manifest["items"]

    receipt: dict[str, object] = {
        "schema": "d2-0-diagnosis/1",
        "limits": ZR_LIMITS_NOTE,
        "rom_count": len(manifest_items),
        "entry_pc": hex(ENTRY_PC),
        "run_seconds_target": args.run_seconds,
    }

    with QemuSession(
        qemu_bin=args.qemu,
        firmware=args.firmware,
        roms_dir=args.roms_dir,
        manifest_path=args.manifest,
        work_dir=args.work_dir,
    ) as sess:
        assert sess.qmp is not None and sess.qt is not None

        # (a) Arm entry 0x40160000 and fault vector 0x40E033F0, confirm entry stop, then run 20s host time
        init_regs = parse_registers(sess.qmp.hmp("info registers", 0))
        cpu, hit_pc, hit_label, entry_regs = sess.wait_for_bp(
            {ENTRY_PC: "entry", FAULT_PC: "fault"}, timeout_sec=10.0, disarm_on_hit=True
        )
        receipt["entry_stop"] = {
            "initial_pc": hex(init_regs.get("PC", 0)),
            "cpu": cpu,
            "pc": hex(hit_pc),
            "label": hit_label,
        }
        if hit_label != "entry":
            raise RuntimeError(f"Expected entry BP at {ENTRY_PC:#x}, got {hit_label} ({hit_pc:#x})")

        sess.arm_bp(FAULT_PC)
        wall_t0 = time.monotonic()
        sess.qmp.cont()
        fault_during_run = False
        while True:
            st = sess.qmp.query_status()
            if not st["running"]:
                regs = parse_registers(sess.qmp.hmp("info registers", 0))
                fault_during_run = True
                receipt["early_stop_regs"] = {k: hex(v) for k, v in regs.items()}
                break
            if time.monotonic() - wall_t0 >= args.run_seconds:
                sess.qmp.stop()
                break
            time.sleep(0.05)
        wall_elapsed = time.monotonic() - wall_t0

        # (b) Read QOM serial-state for channels 0..10
        serial_states = sess.qmp.qom_get_json("/machine", "serial-state")
        receipt["serial_state_after_20s"] = serial_states[:11]
        ch1 = serial_states[1] if len(serial_states) > 1 else {}
        receipt["channel1_expected_check"] = {
            "pio_active": ch1.get("pio_active"),
            "tx_queued": ch1.get("tx_queued"),
            "rx_queued": ch1.get("rx_queued"),
            "matches_expected": bool(
                ch1.get("pio_active") is True
                and ch1.get("tx_queued") == 64
                and ch1.get("rx_queued") == 0
            ),
        }

        # (c) Sample core 0 with `info registers` 100 times at 100 ms
        pc_hist: Counter[str] = Counter()
        lr_hist: Counter[str] = Counter()
        sample_wall0 = time.monotonic()
        if not fault_during_run:
            sess.qmp.cont()
            for _ in range(args.sample_count):
                time.sleep(args.sample_interval_sec)
                regs = parse_registers(sess.qmp.hmp("info registers", 0))
                if "PC" in regs:
                    pc_hist[hex(regs["PC"])] += 1
                if "X30" in regs:
                    lr_hist[hex(regs["X30"])] += 1
            st_end = sess.qmp.query_status()
            if st_end["running"]:
                sess.qmp.stop()
        sample_wall = time.monotonic() - sample_wall0
        total_wall = wall_elapsed + sample_wall

        # (d) Ratio of virtual time to wall time
        vns = sess.virtual_ns()
        vsec = vns / 1_000_000_000.0
        receipt["timing"] = {
            "settle_wall_seconds": round(wall_elapsed, 4),
            "sample_wall_seconds": round(sample_wall, 4),
            "total_host_seconds": round(total_wall, 4),
            "virtual_ns": vns,
            "virtual_seconds": round(vsec, 6),
            "virtual_to_wall_ratio": round(vsec / total_wall, 6) if total_wall > 0 else 0.0,
            "fault_during_run": fault_during_run,
        }
        receipt["core0_sample_count"] = sum(pc_hist.values())
        receipt["core0_pc_histogram"] = dict(pc_hist.most_common())
        receipt["core0_lr_histogram"] = dict(lr_hist.most_common())

        # (e) Content proof for all 12 items (chunked QTest reads vs ROM payload slice)
        reg_raw = sess.qt.read_bytes_chunked(REGISTRY_RAM_ADDR, REGISTRY_SIZE, chunk=0x400)
        by_id: dict[int, tuple[int, int, int]] = {}
        for off in range(0, len(reg_raw) - REGISTRY_RECORD_SIZE + 1, REGISTRY_RECORD_SIZE):
            rec_id, _u4, _u8, base_ptr, size, _u1c, group_id = REGISTRY_RECORD_STRUCT.unpack_from(
                reg_raw, off
            )
            if base_ptr != 0 and (rec_id not in by_id or by_id[rec_id][0] == 0):
                by_id[rec_id] = (base_ptr, size, group_id)

        content_checks: list[dict[str, object]] = []
        matched_count = 0
        for key in sorted(manifest_items.keys(), key=lambda s: int(s, 16)):
            iid = int(key, 16)
            entry = manifest_items[key]
            rom_path = args.roms_dir / str(entry["file"])
            rom_bytes = rom_path.read_bytes()

            off = iid * REGISTRY_RECORD_SIZE
            rec_id, _u4, _u8, base_ptr, size, _u1c, group_id = REGISTRY_RECORD_STRUCT.unpack_from(
                reg_raw, off
            )
            if rec_id != iid and iid in by_id:
                base_ptr, size, group_id = by_id[iid]

            if base_ptr == 0 or size == 0:
                content_checks.append(
                    {
                        "item_id": hex(iid),
                        "group_id": hex(group_id),
                        "base_ptr": hex(base_ptr),
                        "size": size,
                        "registered": False,
                        "sha256_match": False,
                        "ram_sha256": None,
                        "rom_slice_sha256": None,
                        "first_diff_offset": None,
                    }
                )
                continue

            ram_bytes = sess.qt.read_bytes_chunked(base_ptr, size, chunk=0x10000)
            rom_slice = rom_bytes[:size]
            ram_sha = hashlib.sha256(ram_bytes).hexdigest()
            rom_sha = hashlib.sha256(rom_slice).hexdigest()
            eq = ram_sha == rom_sha
            diff_off = None if eq else first_diff_offset(ram_bytes, rom_slice)
            if eq:
                matched_count += 1
            content_checks.append(
                {
                    "item_id": hex(iid),
                    "group_id": hex(group_id),
                    "base_ptr": hex(base_ptr),
                    "size": size,
                    "registered": True,
                    "sha256_match": eq,
                    "ram_sha256": ram_sha,
                    "rom_slice_sha256": rom_sha,
                    "first_diff_offset": diff_off,
                }
            )

        receipt["content_proof"] = {
            "matched_count": matched_count,
            "total_items": len(manifest_items),
            "items": content_checks,
        }
        receipt["unknown_lines"] = sess.stderr_unknown_lines()[:20]
        receipt["unknown_count"] = len(sess.stderr_unknown_lines())

    args.receipt.parent.mkdir(parents=True, exist_ok=True)
    args.receipt.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
