# 2026-11-29-d2-2-power-status: Quick Task Plan: D2.2 Channel-1 Power-Status Frame Delivery

> Converted to a normal note on 2026-12-05. Origin: `.planning/quick/20261129-d2-2-power-status/`. The original text follows without changes. The metadata of the original file is at the end.

## Part 1: the task (former `PLAN.md`)

## Quick Task Plan: D2.2 Channel-1 Power-Status Frame Delivery

- **Date:** 2026-11-29
- **Rules:** `AGENTS.md` Rules 1–6. Zero camera/USB access, zero pushes after `777d734`.
- **Tasks:**
  1. Write clean-room `tools/zr_mcu_deliver.py` implementing the 7-step EXPEED7 Channel-1 PIO handshake with C 2.00 pins (`0x40E16758`, `0x40E9A9B4`, `0x40E14FC8`, `0x40E14FF4`, `0x40E15478`, `0x40E15038`, `0x40E9AAC8`, `0x40F7E264`).
  2. Boot C 2.00 + `12` ROMs in `zr-noble`, settle `20 s` host time, deliver `power_status_frame({0x1C: 2})`, verify `power_event_consumer X0 == 0x05020101`, `0` faults, `0` `Z9_UNKNOWN`, save `build/zr-qemu/d2_2_power_status_receipt.json`, stop `zr-noble`.
  3. Run `pytest` + `ip_guard.py --all-tracked` and commit locally.

## Part 2: the result (former `SUMMARY.md`)

## Summary: D2.2 Channel-1 Power-Status Frame Delivery

- **Date:** 2026-11-29
- **Status:** Complete (`passed: true` on Attempt 1, `serial8_peer_enabled: false`).
- **Receipt:** `build/zr-qemu/d2_2_power_status_receipt.json`
- **Limits:** The emulator has no model of the sensor, the image processor, or the encoder. A pass proves the software path only.

### Results (Fact)
- **Host / Virtual time:** `20.6435 s` host, `0.498279 s` virtual (`498,278,843 ns`).
- **7-Step PIO Handshake (Channel 1):**
  - `gpio_rx_isr` (`0x40E16758`), `rx_request` (`0x40E9A9B4`, `tx_ptr=0xa031221e0`, `rx_ptr=0xa031222e0`), `serial_before_enable` (`0x40E14FC8`), `serial_prefill` (`0x40E14FF4`, `pio_active=true, tx_queued=64, rx_queued=0`), `serial_rx_isr` (`0x40E15478`), `serial_drain` (`0x40E15038`, `read=64, tx_queued=64, rx_queued=0`), `rx_accepted` (`0x40E9AAC8`, `rx_matches_frame=true`).
- **Consumer Verification:** `power_event_consumer` (`0x40F7E264`) hit on `cpu 0` with **`X00 = 0x5020101`** (`expected_x00_matched: true`), `0` CPU faults, `0` `Z9_UNKNOWN` lines.
- **VM:** `zr-noble` stopped cleanly (`Stopped`).
