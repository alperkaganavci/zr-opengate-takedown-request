# 2026-11-29-d2-4-shooting-ui: Quick Task 20261129-d2-4-shooting-ui: Plan

> Converted to a normal note on 2026-12-05. Origin: `.planning/quick/20261129-d2-4-shooting-ui/`. The original text follows without changes. The metadata of the original file is at the end.

## Part 1: the task (former `PLAN.md`)

## Quick Task 20261129-d2-4-shooting-ui: Plan

**Goal:** Bring Nikon ZR firmware C 2.00 (`eg2210_0200i0.b`) up to active shooting UI (`ui_view_activate` + `dsi_display_on` + active 1280x800 scanout) in `zr-qemu` using clean-room host MCU/write peers and stock item `0x09` (`byte[0x124] = 0`).

**Steps:**
1. Re-frame `build/c200-roms/` without `--video-capability` so stock `item 0x09[0x124] == 0` enables the LCD route (`VA 0x403953A4` -> `0`, `VA 0x403A3C44` LCD enabled).
2. Add `ZR_UI_EXTRA_FIXTURES` to `tools/zr_qemu_session.py` and `StatusPulseDriver` (mask-gated 10 ms QOM status pulses) plus receipt metadata summaries to `tools/zr_mcu_peer.py`.
3. Boot `zr-noble`, execute `tools/zr_mcu_peer.py --mode shooting-ui`, copy receipt and screendumps, clean `/tmp`, and stop `zr-noble`.
4. Verify receipt (`ui_view_activate_hit`, `dsi_display_on_hit`, `engine1548_scanout.active`, `0` faults, `0` `Z9_UNKNOWN`, non-empty `1280x800` PPM), record SUMMARY and handoff, run `pytest` + `ip_guard`, and commit locally.

## Part 2: the result (former `SUMMARY.md`)

## Quick Task 20261129-d2-4-shooting-ui: Summary

**Result:** PASS (`passed: true`; visible `1280x800` shooting UI verified with the 8-ROM `ui` subset).

### Key Facts Observed

- **Attempt 1 diagnosis (`passed: false`):** Framing `item 0x09` with `--video-capability` (`byte[0x124] = 1`) caused `VA 0x403953A4` to return `2` (external display route), making `VA 0x403A3C44` disable the LCD path and leaving `dsi_display_on` (`0x402E4108`) unhit.
- **12-ROM vs 8-ROM finding:** Removing `--video-capability` (`item 0x09[0x124] == 0`) enabled `dsi_display_on` (`0x402E4108`), `ui_view_activate` (`0x4047C104`), and `1280x800` scanout, **but** loading all 12 ROMs (specifically `item 0x0c` without the full capture-pipeline fixtures) stalled `capture_controller` (`ready_bitmap` group5/8 bit 0 remained `1`), leaving `app_state = 2` and `0` nonzero pixel bytes (`10,869` graphics words). Selecting the 8-ROM `ui` subset (`0x9, 0x13, 0x43, 0x50, 0x56, 0x5a, 0x62, 0x64`) unblocked `capture_controller`, reached `app_state = 4`, cleared `ready_bitmap` groups 5/8, and drew the visible C 2.00 shooting UI (`build/zr-qemu/d2_4_screens/screen-006-final.png`).
- **Receipt:** `build/zr-qemu/d2_4_ui_receipt.json`
  - **Host seconds:** `39.2054 s` (`ui_ready_elapsed`: `2.8092 s`)
  - **Virtual time:** `11.978066 s` (`11,978,066,070 ns`)
  - **Breakpoints hit:**
    - `power_event_consumer` (`0x40F7E264`, `X00 = 0x5020101`)
    - `battery_callback` (`0x40ED1380`, `X00 = 0x430e0001`)
    - `mode_reply_consumer` (`0x4137B918`, `mode = 9, kind = 14, matched = true` at `1.256992 s`)
    - `dsi_display_on` (`0x402E4108`, `X00 = 0xa07c25ed8` at `1.421261 s`)
    - `ui_view_activate` (`0x4047C104`, `X00 = 0x1` at `1.442591 s`)
    - `ui_collection_select` (`0x40439840`, `X00 = 0x0` at `8.985283 s`)
    - `ui_popup_request` (`0x40406348` at `9.006563 s`)
  - **Scanout / Display QOM:** `engine1548_scanout.active = true`, `width = 1280`, `height = 800`, `frames = 315`, `ticks = 318`, `zr_dsi_state.display_on = true`, `zr_dsi_state.sleep_out = true`, `zr_lcd_control_state.writes = 17`, `graphics_state = {words: 57575, packets: 14161, fault: false, ring.fault: false, secondary.fault: false, image.jobs: 72, path.jobs: 118, clear.jobs: 50}`.
  - **MCU / Serial traffic:** `tx_count = 21`, `rx_count = 6`, `battery_query_replies = 1`, Channel 8 write peer `253` batches (`1,563` words), Channel 9 `0` batches.
  - **Screen file:** `screen-006-final.ppm` (`3,072,016` bytes, `sha256: a7740166a4f043cadd8dab66399da22d7e952eb32f52c6f7d49fe9bc82b80c4c`, `nonzero_bytes = 328,655`, `bright_edge_pixels = 13,457`, `dark_edge_pixels = 237,342`, `visible_ui_ready = true`; visual check `build/zr-qemu/d2_4_screens/screen-006-final.png`).
  - **Faults / Unknowns:** `fault_hit = null`, `unknown_count = 0`.
  - **VM State:** `zr-noble` `Stopped`.
- **Limits:** The emulator has no model of the sensor, the image processor, or the encoder. A pass proves the software path only.
