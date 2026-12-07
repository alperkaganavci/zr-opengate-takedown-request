# Nikon ZR Firmware C 2.00 Boot in `zr-qemu` (Option A, Step 3)

- **Date:** 2026-11-29
- **Scope:** First boot of real C 2.00 firmware (`eg2210_0200i0.b` plus `zr-item09-default-rom.bin`) inside `zr-qemu` (`nikon-zr-lab`), with zero camera commands.
- **Coordinate rule:** Every address states its coordinate base (`VA` = runtime/flash address, `RAM` = work-memory address `0xA0_`, `MMIO` = physical peripheral bus address).

---

## 1. Execution Setup and Guest Verification

- **Host swap gate:** [zr_vm.py](file://<repo>/tools/zr_vm.py) now supports opt-in `--max-swap-used-mib` (`8192` MiB budget approved by the owner), while keeping the default `1024.0` MiB free-swap floor unchanged.
- **In-guest checks inside `zr-noble`:**
  - Source commit: `a188b3726b91eab6ae7ea217d0550f62887d10cf`.
  - Binary: `qemu-system-aarch64` version `10.2.4`, SHA-256 `2a575f28a7b5425e3cce30a4b9c639c822a6c61e906abaaa751a037a13ecdb20`.
  - Host mounts: none (`ZERO_HOST_MOUNTS`).
- **Inputs loaded:** `eg2210_0200i0.b` (`VA 0x40160000`) and `zr-item09-default-rom.bin` (`0x20000` B at `VA 0x46580000`). Missing external captures (`0x64`, `0x0C`, `0x13`, `0x43`, `0x50`..`0x62`, display `0x46DEA800`) were left absent.
- **Receipt:** `build/zr-qemu/c200_boot_receipt.json`. `zr-noble` stopped cleanly after the run (`0` VM RSS).

---

## 2. How Far C 2.00 Booted (Facts)

Boot ran for `4.047703307` virtual seconds (`5.029` s wall time) with **zero CPU exceptions** (`fault_cpu_exception_context` at `VA 0x40e033f0` never fired):

1. **4-core SMP RTOS init (`0.0s`..`0.11s`):** Multi-core scheduler started. Worker objects `APPIDLE` (`RAM 0xa02835b08`) and `APPLV` (`RAM 0xa02835c38`) initialized with task callbacks (`VA 0x40f69c30`, `VA 0x4040fad0`.., `VA 0x40412e50`..). GPIO logical table pointer populated (`RAM 0xa02d98ff0` -> `VA 0x44d56b5c`).
2. **Resource integrity check (`0.1136s`..`0.1138s`, `VA 0x40f86e20`):**
   - Item `0x09` (`zr-item09-default-rom.bin` at `VA 0x46580000`): **`PASS`** at `VA 0x40f86e34` (`X00 = 0x1`). C 2.00 updated RAM item `0x09` (`RAM 0xa029423b8`) to `pointer = RAM 0xa037a0c00`, `length = 0x1fffc`.
   - Missing items (`0x13`, `0x56`, `0x64`, `0x62`, `0x5a`, `0x50`): all returned **`X00 = 0x0` (`FAIL`)** at `VA 0x40f86e24`, `0x40f86e4c`, `0x40f86e60`, `0x40f86e6c`, `0x40f86e7c`, `0x40f86e88`.
   - Combined status at `res_status_return` (`VA 0x40f82624`): `X00 = 0xd`.
3. **UI language init (`0.1281s`):** `ui_lang_init` (`VA 0x403fdc14`) and `ui_lang_setter` (`VA 0x4033a168`) executed (`X00 = 0x0`, `X02 = 0x1d`). `ui_lang_cache` (`RAM 0xa040a3ca8`) read `29` (`0x1d`), `ui_lang_locale` (`RAM 0xa031cced8`) stayed `0`.
4. **Graphics, LCD control, and display constructor (`1.0916s`):**
   - `graphics-state`: `9,051` words, `1,959` packets, `4,704` LUT words.
   - `zr-lcd-control-state`: `12` I2C writes on channel `0` (`0x11`).
   - `display_parameter_source` (`VA 0x402e1764`): called by CPU 0 with `X00 = 0x46dea800` (unpopulated Flash). `dsi_display_on` (`VA 0x402e4108`), `panel_on_flag` (`VA 0x40ecc0b4`), and `ui_view_activate` (`VA 0x4047c104`) did not execute before the stop.
5. **Orientation sensor I2C3 setup:** `zr-orientation-state` accepted `14` writes on channel `3` slave `0x68`, finishing at `bank=0 reg=0x76 payload=00` (`pointer = 119 = 0x77`).

---

## 3. Where and Why It Stopped (Facts)

- **Stop trigger (`4.047703307s`):** QEMU entered `RUN_STATE_DEBUG` on `Z9_UNKNOWN`:
  - `Z9_UNKNOWN cpu=1 pc=0x40e17438 write addr=0xe005c08 size=4 value=0x68` (`lr = VA 0x40e17410`, `x19 = RAM 0xa0280cbd0`, `x20 = MMIO 0xe005c00`).
- **Instruction disassembly (`VA 0x40e17434..0x40e1743c` in `eg2210_0200i0.b`):**
  - `ldrh w8, [x19, #0x42]` -> `str w8, [x20, #8]` (`MMIO 0xe005c08` = I2C channel 3 slave-address register).
- **Exact QEMU refusal cause (`nikon-z9-lab.c`):**
  - At `0xe005c08` write (`value = 0x68`, `r[0]` RX bit set), the orientation model checked `pointer = 0x77` (`119`) for an I2C read.
  - Because register `0x77` is neither the `(bank=0, reg=0x1f, len=6)` sample window nor a register previously written by firmware (`zr_orientation_written`), the model returned `false`, causing `i2c_write` to fail with `Z9_UNKNOWN`.
- **Other cores at pause:** `CPUs 0..2` were halted in the RTOS `wfi` idle loop (`VA 0x40189a90` -> `VA 0x40189a94`, `lr = VA 0x40189a48`). `CPU 3` was sleeping at `0x82013d4` (`service-core-event-model`, `4,154` sleeps).
- **Important absence:** Zero other `Z9_UNKNOWN` MMIO accesses occurred anywhere during the `4.047s` multi-core boot. Stage 2 (MCU `enum2` and battery delivery) did not run because Stage 1 paused at `0xe005c08`.

---

## 4. Inferences and Next Options

- **Inference (early compatibility):** Core EXPEED7 peripherals in `zr-qemu` (GIC, timers, RTOS SMP, graphics, LCD I2C0, item `0x09` integrity check) already work cleanly with C 2.00 `eg2210_0200i0.b`. Only one I2C3 orientation register check (`bank=0 reg=0x77` read after `reg=0x76`) blocked Stage 1 from completing `20s` settle and entering Stage 2 MCU power delivery.
- **Inference (non-invasive diagnostic path):** The missing resource blobs (`0x64`, `0x0C`, `0x13`, `0x43`, `0x50`..`0x62`) did NOT crash Stage 1 boot. However, full UI/LiveView will need those Flash inputs or explicit stubbing, and orientation I2C3 reg `0x77` readback needs investigation in `eg2210_0200i0.b` before Stage 2 MCU handshake can run.
