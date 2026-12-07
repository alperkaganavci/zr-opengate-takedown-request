# 2026-11-29-d2-5-firmware-version-page: Quick Task 20261129-d2-5-firmware-version-page: Summary

> Converted to a normal note on 2026-12-05. Origin: `.planning/quick/20261129-d2-5-firmware-version-page/`. The original text follows without changes. The metadata of the original file is at the end.

## Part 2: the result (former `SUMMARY.md`)

## Quick Task 20261129-d2-5-firmware-version-page: Summary

**Result:** PASS (`passed: true`; C 2.00 `"Firmware version"` page reached at `VA 0x405CE554` with `C 2.00` rendered on LCD and zero tripwire/fault hits).

### Key Facts Observed

- **Fix applied (`tools/zr_mcu_peer.py`):** Settled the shooting HUD (`1.5 s`) before sending keys, retried `"menu"` (up to 6 presses) until either `active_tab` or `active_row` turned yellow, sent `"left"` to focus the left tab rail (`active_tab: 0`), preserved `nav_trace` on error via `nav_trace_out`, and fixed the manifest filename (`c200-roms-manifest.json`).
- **Receipt:** `build/zr-qemu/d2_5_update_page_receipt.json`
  - **Host seconds:** `54.303 s` (`ui_ready_elapsed`: `3.0261 s`)
  - **Virtual time:** `19.847845 s` (`19,847,844,569 ns`; visible HUD at `9.190463 s`)
  - **ROM profile:** `ui` (`0x9, 0x13, 0x43, 0x50, 0x56, 0x5a, 0x62, 0x64`)
  - **Auto-navigation trace (12 key steps):** `menu x 4` (`active_row: 0`) -> `left` (`active_tab: 0`) -> `down x 4` (`active_tab: 4`, Setup Menu) -> `right` (`active_row: 0`) -> `up` (`active_row: 5`, Setup Menu bottom row `"ファームウェアバージョン"`) -> `right` (`page_hit: true`).
  - **Target pin hit (`page_pin_hit`):** `VA 0x405ce554` (`cpu = 0`, `lr = 0x403be274`, `x00 = 0xa02928800`, `virtual_ns = 19,172,553,636`).
  - **Tripwires / Faults / Unknowns:** `tripwire_hit = null` (`0x405CEF0C` and `0x405CF500` stayed armed), `fault_hit = null`, `unknown_count = 0`.
  - **MCU / Scanout / GPU:** `tx_count = 22`, `rx_count = 30`, `engine1548_scanout` `{active: true, width: 1280, height: 800, frames: 550, ticks: 553}`, `graphics_state` `{words: 243014, packets: 66284, fault: false, ring.fault: false, secondary.fault: false, ring.completed: 4757, image.jobs: 222, path.jobs: 1068, clear.jobs: 56}`.
  - **Screen files:** `screen-019-firmware_version_final.ppm` (`3,072,016` bytes, `sha256: 6b50b047f749b3f8af6ef66e87f01f19eb4f9b435df302ef0ba1af2d535f84c4`, `nonzero_bytes = 1,201,234`, `bright_edge_pixels = 9,408`, `dark_edge_pixels = 241,435`, `visible_ui_ready = true`). Visual check of `screen-019-firmware_version_final.png` confirms `"ファームウェアバージョン"`, `"C 2.00"`, `"確認終了"` (Done, yellow), and `"自動バージョンアップ"` (Update, disabled with `zr-sd-empty-fixture=on`).
  - **VM State:** `zr-noble` `Stopped`.
- **Limits:** The emulator has no model of the sensor, the image processor, or the encoder. A pass proves the software path only.
