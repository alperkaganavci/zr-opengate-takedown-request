# 2026-11-29-option-a-step3-boot: Quick Task 20261129-option-a-step3-boot: Plan

> Converted to a normal note on 2026-12-05. Origin: `.planning/quick/20261129-option-a-step3-boot/`. The original text follows without changes. The metadata of the original file is at the end.

## Part 1: the task (former `PLAN.md`)

## Quick Task 20261129-option-a-step3-boot: Plan

- **Date:** 2026-11-29
- **Goal:** Execute Option A Step 3 (`docs/handoff-antigravity-next-steps.md` Section 6.1): boot `eg2210_0200i0.b` plus `zr-item09-default-rom.bin` inside `zr-qemu`, record how far it boots and where it stops, with zero camera commands and a verified local save point.

### Tasks
1. Add opt-in `--max-swap-used-mib` (`tools/zr_vm.py` + `tests/test_zr_vm.py`) while keeping the `1024.0 MiB` free-swap floor as default.
2. Write clean-room QEMU boot probe `runs/eg-analysis/a3_boot_c200.py` (local), copy inputs to `zr-noble` guest `ext4`, verify guest build state (`a188b372...`, QEMU `10.2.4`, `ZERO_HOST_MOUNTS`), run boot probe, export `build/zr-qemu/c200_boot_receipt.json`, and stop `zr-noble` cleanly (`0` VM RSS).
3. Disassemble stopping PC and resource status in `eg2210_0200i0.b`, record findings in `runs/eg-analysis/REPORT-A.md`, `docs/zr-qemu-c200-boot.md`, `.claude/memory/zr-qemu-c200-boot.md`, `MEMORY.md`, `handoff.md`, and `.planning/STATE.md`.
4. Verify `pytest` and `ip_guard.py --all-tracked`, then commit locally without pushing.

## Part 2: the result (former `SUMMARY.md`)

## Quick Task 20261129-option-a-step3-boot: Summary

### Step 3 Save Point (2026-11-29, Zero Camera Commands)

- **Swap gate (`tools/zr_vm.py`, `tests/test_zr_vm.py`):** Added opt-in `--max-swap-used-mib` (`31/31` unit tests pass); default `1024.0 MiB` free-swap floor unchanged.
- **Guest check & VM lifecycle:** `zr-noble` started with `--max-swap-used-mib 8192`, confirmed `zr-qemu-src` at `a188b372...`, QEMU `10.2.4` (`2a575f28...`), and `ZERO_HOST_MOUNTS`, then stopped cleanly (`status: Stopped`, `0` VM RSS).
- **Boot distance (`build/zr-qemu/c200_boot_receipt.json`, `4.047703307s` virtual, `5.029s` wall):**
  - `0` CPU exceptions (`fault_cpu_exception_context` `0x40e033f0` never fired).
  - Multi-core RTOS init (`APPIDLE` `0xa02835b08`, `APPLV` `0xa02835c38`, GPIO ptr `0xa02d98ff0 -> 0x44d56b5c`).
  - Resource integrity (`0x40f86e20` at `0.1138s`): item `0x09` (`zr-item09-default-rom.bin`) **passed** (`X0 = 1`); missing `0x13`/`0x56`/`0x64`/`0x62`/`0x5a`/`0x50` returned `0` (`res_status_return` `X0 = 0xd`).
  - `ui_lang_init` (`0x403fdc14`), `ui_lang_setter` (`0x4033a168`), `graphics-state` (`9,051` words / `1,959` packets), `zr-lcd-control-state` (`12` writes), and `display_parameter_source` (`0x402e1764` at `1.0916s`) ran cleanly.
- **Stop point (`4.047703307s`):**
  - `Z9_UNKNOWN cpu=1 pc=0x40e17438 write addr=0xe005c08 size=4 value=0x68` (orientation I2C3 RX read at `pointer = 0x77` after `bank=0 reg=0x76 payload=00`), pausing QEMU before Stage 2 MCU power/battery delivery.
- **Verification:** Pending final full `pytest` and `ip_guard.py --all-tracked` before local commit.
