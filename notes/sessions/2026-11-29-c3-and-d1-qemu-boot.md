# 2026-11-29-c3-and-d1-qemu-boot: Quick Task Plan: Part C3 Capture & Section D1 Full-Resource QEMU Boot

> Converted to a normal note on 2026-12-05. Origin: `.planning/quick/20261129-c3-and-d1-qemu-boot/`. The original text follows without changes. The metadata of the original file is at the end.

## Part 1: the task (former `PLAN.md`)

## Quick Task Plan: Part C3 Capture & Section D1 Full-Resource QEMU Boot

- **Date:** 2026-11-29
- **Rules:** `AGENTS.md` Rules 1–6. Owner approved Command C3 (`"go for all reads no worries"`). Zero camera commands after C3. Zero writes to camera RAM or Flash.
- **Tasks:**
  1. Run Command C3 (`c200-seq-0c`, `0xA2533DC00`, `0x300000` B, segment `0x100000`, 2 passes) and assemble `captures/c200-seq-0c.bin` without `--allow-holes`.
  2. Frame all `12` C 2.00 Flash ROMs (`0x09`, `0x0A`, `0x0B`, `0x0C`, `0x0D`, `0x13`, `0x43`, `0x50`, `0x56`, `0x5A`, `0x62`, `0x64`) into `build/c200-roms/` with `tools/zr_c200_resources.py frame --video-capability`.
  3. Boot C 2.00 with all `12` framed Flash ROMs in `zr-qemu` (`zr-noble`) via `runs/eg-analysis/d1_boot_c200_full.py` (`15 s` virtual target, `60 s` wall limit), record receipt `build/zr-qemu/d1_c200_full_boot_receipt.json`, clean `/tmp/zr-d1`, and stop `zr-noble`.
  4. Record save point (`PLAN.md`, `SUMMARY.md`, `handoff.md` entry `000i`), run `pytest` and `ip_guard.py --all-tracked`, and commit tracked files locally (no push).

## Part 2: the result (former `SUMMARY.md`)

## Summary: Part C3 Capture, 12-Item Flash Framing & D1 QEMU Boot

- **Date:** 2026-11-29
- **Status:** Complete (all 3 Part C camera captures verified, all 12 Flash ROMs framed and loaded in `zr-qemu`, `zr-noble` stopped).

### Results
1. **Command C3 (`c200-seq-0c`):**
   - `3` of `3` pieces (`0x100000` each), `2` passes, `0` holes (`0` hole bytes), `3` attempts, `13.3 s`.
   - Assembled [c200-seq-0c.bin](file://<repo>/captures/c200-seq-0c.bin): `3,145,728` bytes (`0x300000`), `sha256: d59d33c0bdb09f5d8c67a19a92c0461ebce4afd0d9ad711e247eb415fb711ef2`.
   - Zero camera commands sent after C3.
2. **12-Item Flash ROM Framing (`build/c200-roms/`):**
   - `tools/zr_c200_resources.py frame --video-capability` passed registry verification against `captures/reg-registry-now.bin` (`0` diffs) and built all `12` non-overlapping ROMs (`0x09` through `0x64`) listed in `build/c200-roms/c200-roms-manifest.json`.
3. **D1 Full-Resource Boot in `zr-qemu` (`build/zr-qemu/d1_c200_full_boot_receipt.json`):**
   - Guest RAM registry (`0xA02942208`): **`12` of `12` items registered (pointer and size)** (`nonzero_records: 88`; every base pointer and size matches C 2.00 plan; byte-for-byte RAM SHA-256 content proof deferred to D2.0).
   - CPU exceptions (`0x40E033F0`): **`0` hits**. Unknown MMIO (`Z9_UNKNOWN`): **`0` lines** (`27` `ZR_ORIENTATION` log lines; `zr-orientation-state` `reads=3, writes=30, samples=3`).
   - Early progress vs prior 1-ROM boot: `display_parameter_source` (`0x402E1764`) hit at **`0.103 s`** virtual time (`X0=0xa1d40e580`); `graphics-state` recorded `9,051` words / `1,959` packets; `zr-lcd-control-state` recorded `12` writes.
   - Stop condition: reached `3.2137 s` virtual time at the `60.0 s` wall limit (`boot_status: "wall_timeout"`, `all_cpus_idle: true`, `cpu0 PC=0x40e15958` in `0x0e700000` serial register path, `cpu1`/`cpu2` at `0x40189a94`, `cpu3` waiting with `3,326` event sleeps, `engine1548-scanout-state.active: false`, `rx_request`/`ui_view_activate` not yet hit).
   - `zr-noble` status: **`Stopped`** (`0` host VM RSS).
4. **Verification Limits (Fact):**
   - `zr-qemu` proves ROM loading into the live registry (`12/12`), absence of CPU faults or `Z9_UNKNOWN` stops up to `3.21 s`, graphics packet generation, and early orientation/LCD sequencing.
   - `zr-qemu` does **not** model physical CMOS sensor, ISP, or video encoder hardware, and D1 did not yet inject external Stage 2 MCU/button stimuli or extend wall timeout past `3.21 s` (`D2`).
