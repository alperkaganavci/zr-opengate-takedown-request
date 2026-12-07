# Nikon ZR Firmware C 2.00 Emulator Input Set (Option A, Steps 1 and 2)

- **Date:** 2026-11-29
- **Scope:** Offline VM check (Step 1) and C 2.00 pin derivation and input inventory (Step 2), per Section 6.1 of [handoff-antigravity-next-steps.md](file://<repo>/docs/handoff-antigravity-next-steps.md). Zero camera commands.
- **Coordinate rule:** Every address states its coordinate base (`VA` = runtime/flash address `eg_offset + 0x40160000`, `eg` = file offset inside `eg2210_0200i0.b`, `RAM` = work-memory address `0xA0_`).

---

## 1. Step 1 Summary: VM and QEMU Build State

- **Facts:**
  - `limactl list` shows `zr-noble` (`vmType: vz`, `arch: aarch64`, `cpus: 6`, `memory: 10GiB`, `disk: 64GiB`, status `Stopped`).
  - `tools/zr_vm.py validate` exits `0` on [zr-noble.yaml](file://<repo>/lima/zr-noble.yaml). The instance config keeps `mounts: null` (zero host mounts).
  - Local qualification receipts in `build/zr-qemu/` record QEMU `10.2.4` at pinned commit `a188b3726b91eab6ae7ea217d0550f62887d10cf` with all 9 EMU-02 checks and all 10 EMU-01 checks passed (`2026-11-27`).
  - At check time, host `memory_pressure` reported `53%` free and `sysctl vm.swapusage` reported `507.00M` free swap (`2565.00M` used of `3072.00M`).
  - `.venv/bin/python -I tools/zr_vm.py start --json` exited `2` with `error: host free swap 507.0 MiB is below required 1024.0 MiB (24 GB Mac VM start gate)`. The gate was not bypassed.
  - Because the VM start gate refused, live in-guest verification inside `zr-noble` did not run.
- **Inference:** Freeing at least `517 MiB` of host swap by closing heavy desktop apps allows `tools/zr_vm.py start` to run Step 3.

---

## 2. Step 2 Method and Verification

- Clean-room Python script (`runs/eg-analysis/a2_c200_inputs.py`, Capstone 5.0.7 + stdlib) normalizes PC-relative branches (`B`/`BL`), `ADR`/`ADRP`, and 64-bit `MOVZ`/`MOVK` address immediates across `0x40160000..0x41860000` (`VA`).
- **Self-test on C 1.11 (`eg2210_011100.b`):** `PASS` — every matcher and wide-address extractor uniquely recovered the documented C 1.11 pin before running on C 2.00.
- **Live RAM cross-check:** `captures/read-0xa02942208-5120-reg-registry.bin` (read-only 5,120-byte camera capture of RAM `0xa02942208..0xa02943608`) matched `4,719/5,120` bytes of C 2.00 `.data` initializer at `0xa02942208`. The remaining bytes hold live heap pointers for initialized resources.

---

## 3. Verified C 2.00 `MAIN` Identity and Header

| Field | Coordinate Base | C 1.11 (`eg2210_011100.b`) | C 2.00 (`eg2210_0200i0.b`) |
|---|---|---|---|
| Payload bytes | file length | `88,157,349` | `89,067,221` |
| SHA-256 | full image | `9ac53c082e1d7cc841c458465c08bb49223b36cf9d381b8206076751d7b42c8f` | `3816aedfb282d43a789621a7ace741ef3c2696ea318c35a29f2fdac214682978` |
| Entry vector | `VA` | `0x40160000` | `0x40160000` |
| First `0x1600` B SHA-256 | `eg 0x0..0x1600` | `080554e8870783e5c5431da2c5306cc3cc10d18c68d44930cd7f161cfa2bf74c` | Identical (`True`) |
| Header `ram_size` (`+0xD0`) | `eg 0x8000` | `0x472000` | `0x544000` |
| Header `ram_base` (`+0xD8`) | `RAM` | `0xa02808000` | `0xa02808000` |
| Header `file_base` (`+0x148`) | `eg` | `0x4f57000` | `0x4f63000` |

- **Fact:** The first `0x1600` boot bytes in `eg2210_0200i0.b` match C 1.11 (`nikon-zr-lab.c` boot assumption holds).

---

## 4. Verified C 2.00 Registry, Language, GPIO, and MCU Pins

### Data Registry and UI Language

| Pin | Coordinate Base | C 1.11 | C 2.00 |
|---|---|---|---|
| Registry getter | `VA` | `0x41205a4c` | `0x41207d40` |
| Getter `0xDC`-B code SHA-256 | `VA +0..0xDC` | `5fd0487d...` | `bb843bb0735331f3a062ebdbf2809b1bf99e7566bbd70e70331e95976ba7c73f` |
| Groups table | `VA` | `0x4430a868` | `0x44316140` |
| Descriptors table | `VA` | `0x442e7948` | `0x442f3208` |
| Methods jump table | `RAM` / `eg` | `0xa02c54bd0` | `0xa02d275f0` / `eg 0x54825f0` |
| `eDSID_` table (`1001` entries) | `VA` | — | names `0x452abcb8`, ids `0x452adc00` |
| UI language group `0x1D` `(start, count)` | table index | `(2086, 228)` | `(2086, 228)` |
| UI language `CACHE` | `RAM` | `0xa03fd1768` | `0xa040a3ca8` |
| UI language ROM default (`04000000`) | `VA` | `0x4431a34c` | `0x44325c20` |
| UI language `INIT` / return | `VA` | `0x403fd95c` / `0x403fd96c` | `0x403fdc14` / `0x403fdc24` |
| UI language `SETTER` / stored | `VA` | `0x4033a034` / `0x4033a080` | `0x4033a168` / `0x4033a1b4` |
| UI language `LOCALE` | `RAM` | `0xa030faed8` | `0xa031cced8` |
| UI language mapping (`4 -> 1`) | `VA` | `0x42bddd24` | `0x42bddde4` |

- **Fact:** The C 2.00 ROM factory default at `VA 0x44325c20` is already `4` (`04000000` LE, English, mapping to locale `1`). Notice that in C 1.11 the `zr-qemu` runtime baseline `1d000000` (`29`) came from a captured runtime cache, not from the ROM default (`4` in 1.10, 1.11, and 2.00).

### GPIO, MCU Bindings, and Startup Points

| Pin | Coordinate Base | C 1.11 | C 2.00 |
|---|---|---|---|
| `shutter_callback` | `VA` | `0x411c6e8c` | `0x411c9180` |
| `gpio_logical_table_pointer` | `RAM` | `0xa02cc6ff0` | `0xa02d98ff0` |
| `gpio_object_table` | `RAM` | `0xa02cc6000` | `0xa02d98000` |
| `gpio_input_register_table` | `RAM` | `0xa02e611c0` | `0xa02f331c0` |
| `gpio_tx_isr` / `gpio_rx_isr` | `VA` | `0x40e16740` / `0x40e16758` | `0x40e16740` / `0x40e16758` |
| `gpio_irq0_isr` / `gpio_irq1_isr` | `VA` | `0x40e16770` / `0x40e16788` | `0x40e16770` / `0x40e16788` |
| `rx_request` / `rx_accepted` / `rx_after_flag_clear` | `VA` | `0x40e9aa50` / `0x40e9ab64` / `0x40e9aba4` | `0x40e9a9b4` / `0x40e9aac8` / `0x40e9ab08` |
| `serial_before_enable` / `prefill` / `drain` | `VA` | `0x40e14fc8` / `0x40e14ff4` / `0x40e15038` | `0x40e14fc8` / `0x40e14ff4` / `0x40e15038` |
| `serial_rx_isr` | `VA` | `0x40e15478` | `0x40e15478` |
| `tx_request` / `tx_return` | `VA` | `0x40e9a688` / `0x40e9a68c` | `0x40e9a5ec` / `0x40e9a5f0` |
| `tx_ack_read` / `tx_finished` | `VA` | `0x40e9a774` / `0x40e9a7dc` | `0x40e9a6d8` / `0x40e9a740` |
| `power_event_consumer` | `VA` | `0x40f7cb30` | `0x40f7e264` |
| `mode_reply_consumer` | `VA` | `0x41378de0` | `0x4137b918` |
| `lens_status_consumer` | `VA` | `0x4137d340` | `0x4137fe78` |
| `config_reply_consumer` | `VA` | `0x41378d9c` | `0x4137b8d4` |
| `serial_objects` | `RAM` | `0xa02808780` | `0xa02808780` |
| `tx_state` / `tx_wait_flag` | `RAM` | `0xa0304f718` / `0xa0304f720` | `0xa03121718` / `0xa03121720` |
| `config_callback` | `RAM` | `0xa057b7658` | `0xa058e2358` |
| `battery_callback` | `VA` | `0x40ed141c` | `0x40ed1380` |
| `fault_cpu_exception_context` | `VA` | `0x40e033f0` | `0x40e033f0` |
| `generic_worker_app` / `ui` | `RAM` | `0xa02835600` / `0xa02835730` | `0xa02835b08` / `0xa02835c38` |
| `display_parameter_source` | `VA` | `0x402e1764` | `0x402e1764` |

- **Fact:** `display_parameter_source` (`VA 0x402e1764..0x402e2184`) matches C 1.11 in 647 of 648 instructions, changing only the `memset` branch target (`VA 0x402e1784`: `bl 0x41488b00` in C 2.00 vs `0x41485f80` in C 1.11).

---

## 5. Static Resource Tables and External Capture Gap

### Resource Table Locations

| Symbol | Coordinate Base | C 1.11 | C 2.00 |
|---|---|---|---|
| `resource_item_table` | `RAM` | `0xa029414a8` | `0xa02942208` (`+0xd60`) |
| `resource_group_table` | `RAM` | `0xa02942798` | `0xa029434f8` (`+0xd60`) |
| `device_param_pointer` | `RAM` | `0xa057b0340` | `0xa058db040` |
| Item `0x09` default copy routine | `VA` | `0x40f87890` | `0x40f88fc4` |
| Item `0x09` ROM source (`0x1FFFC` B) | `VA` | `0x442b81aa` | `0x442c399a` |
| Item `0x09` RAM destination | `RAM` | `0xa036ce728` | `0xa037a0c00` |

- **Fact:** All 9 inspected resource groups (`0x09`, `0x0C`, `0x13`, `0x14`, `0x18`, `0x1E`, `0x22`, `0x2A`, `0x2C`) keep identical Flash addresses (`primary_addr`, `secondary_addr`, `size`, and `bank_len`) and item lengths across C 1.11 and C 2.00.

### Local Input Inventory vs Missing External Captures

- **Present locally (gitignored):**
  - `payloads/official-2.00/eg2210_0200i0.b` (`89,067,221` B plaintext C 2.00 `MAIN`).
  - `runs/eg-analysis/c200-input-set/zr-item09-default-rom.bin` (`131,072` B = `0x1FFFC` B extracted from `VA 0x442c399a` + synthetic `ENDM`, target Flash `0x46580000`, `content_sha256` `e1878cf1cb5e0ea95b6057c2e9208864c23efb72e05c46df620eeb226cc3f726`).
  - `runs/eg-analysis/c200-input-set/c200-pins.json` (full machine-readable pin table).
  - `captures/read-0xa02942208-5120-reg-registry.bin` (5,120 B live metadata slice).
- **Missing external captures (not on disk, zero camera reads performed):**
  - Resource `0x64` (`device_parameters`, `0x135000` B, Flash `0x47e80000`, live camera ptr `0xa1d08dd80`).
  - Resource `0x0C` (`sequence_resource0c`, `0x200000` B, Flash `0x465e0000`, secondary `0x469c0000`).
  - Resource group `0x13` (`0x1FFFC` B, Flash `0x46de0000`, includes `0x18` and `0x22`).
  - Resource `0x43` (`orientation_resource_0x43`, `0x100` B, Flash `0x46e00000`, live camera ptr `0xa1d423e7c`).
  - Integrity items `0x50`, `0x56`, `0x5A`, `0x62` (Flash `0x46f20000`, `0x47040000`, `0x472a0000`, `0x47c80000`; live camera ptrs `0xa1d3eed80`, `0xa1d509f78`, `0xa1d327d80`, `0xa1d1c2d80`).
  - Display parameter object (`0x700` partial bytes, Flash `0x46dea800` in 1.11).

---

## 6. Readiness for Step 3

- **Fact:** The QEMU C board model (`nikon-zr-lab`) contains zero hardcoded firmware addresses. Only the Python runners and harness profiles bind C 1.11 addresses and hashes.
- **Inference:** Step 3 can boot `eg2210_0200i0.b` in `zr-qemu` with `zr-item09-default-rom.bin` and the verified C 2.00 `zr_mcu_bindings` / GPIO / startup pins to trace early boot, RTOS startup, MCU handshake, and GDB breakpoints — and measure which Flash reads fail first without the missing runtime resource captures.

---

## 7. Verified C 2.00 UI, Display, and Update-Page Pins (D2.4 / D2.5)

| Pin | Coordinate Base | C 2.00 | Derivation / Notes |
|---|---|---|---|
| `ui_view_activate` | `VA` | `0x4047c104` | Matches C 1.11 `0x4047b8f4` (`bl #0x404c1188; tbz w0, #0`) |
| `dsi_display_on` | `VA` | `0x402e4108` | Same VA in C 1.11 and C 2.00 (`bl #0x402e4374; tbz w0, #0`) |
| `firmware_version_page` | `VA` | `0x405ce554` | Vtable `RAM 0xA0290D4F8` `+0x00`, view `0x328` at `RAM 0xA02928828`, renders `str_id 0x385` (`"Firmware version"`) |
| `firmware_version_refresh` | `VA` | `0x405cf598` | Vtable `RAM 0xA0290D4F8` `+0x28` |
| `tripwire_update_from_card` | `VA` | `0x405cef0c` | `"Update (from memory card)"` selection handler leading to confirmation view `0x32A` (`0x405cf0c0`) |
| `tripwire_update_confirm` | `VA` | `0x405cf500` | `"Yes"` confirmation handler starting update |

- **Menu layout derivation (`eg2210_0200i0.b`):**
  - Top-level menu tab table at `VA 0x43d39090` (stride `0x2C`): tab `4` is `SETUP MENU` (`str_id 0x284`).
  - Setup menu item table at `VA 0x43f56e6c` (stride `0x2C`): row `50` (`0x43f57704`) is `Firmware version` (`str_id 0x385`) out of `52` entries (`0..51`).
  - Display route check at `VA 0x403953a4`: reads `item 0x09[0x124]`. Stock value `0` selects the built-in LCD (`RAM 0xA0350FCA0 = 0`, `VA 0x403a3c44` enables LCD and calls `0x42070002`). Synthetic value `1` selects external display (`VA 0x403a3c44` skips LCD).
