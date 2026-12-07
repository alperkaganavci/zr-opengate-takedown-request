# 2026-11-29-c200-opengate-toolchain: Quick Task: C 2.00 Open-Gate ARM64 Hooks, Unicorn Suite, Resource Framer & Live QEMU Unblock

> Converted to a normal note on 2026-12-05. Origin: `.planning/quick/20261129-c200-opengate-toolchain/`. The original text follows without changes. The metadata of the original file is at the end.

## Part 1: the task (former `PLAN.md`)

## Quick Task: C 2.00 Open-Gate ARM64 Hooks, Unicorn Suite, Resource Framer & Live QEMU Unblock

- **Date:** 2026-11-29
- **Trigger:** Owner instruction ("Fix all finish all continue until it works and we have fully working stuff") following commit `5f957b9`.

### Plan
1. Create bare-metal AArch64 open-gate trampoline hooks (`patches/c200_opengate/og_hooks.S`), patch builder (`tools/zr_opengate_patch.py`), and Unicorn ARM64 test suite (`tests/test_zr_opengate_patch.py`); verify `--dry-run` against `eg2210_0200i0.b` read-only.
2. Create C 2.00 resource capture planner and Flash ROM framer (`tools/zr_c200_resources.py`, `tests/test_zr_c200_resources.py`) encoding the exact 8 missing RAM spans and `VA 0x4085CD74` deny-list checks.
3. Patch `zr_orientation_transfer()` inside `zr-noble` (`qemu-10.2.4`), rebuild `qemu-system-aarch64`, boot C 2.00 past `4.0477 s`, inject compiled cave + branch hooks into live volatile QEMU RAM, and capture receipt `build/zr-qemu/c200_opengate_live_receipt.json`.
4. Update docs/memory/planning, verify full `pytest` + `ip_guard.py`, and commit locally without pushing.

## Part 2: the result (former `SUMMARY.md`)

## Summary: C 2.00 Open-Gate Toolchain, Unicorn Tests & 11.51 s Unblocked QEMU Boot

- **Date:** 2026-11-29
- **Status:** Complete offline toolchain + Unicorn verification + live `zr-qemu` unblock and volatile-RAM hook injection (zero camera contact, zero firmware files modified).

### Deliverables & Measured Results
1. **ARM64 Hooks & Patch Builder (`patches/c200_opengate/og_hooks.S`, `tools/zr_opengate_patch.py`):**
   - Compiled to a `208`-byte zero-writable-section XIP binary (`og_cave.bin`) targeting `VA 0x40AA7D00` (`copy1 PA 0xA174A7D00`) controlled by `OG_CTRL_ADDR = 0xA07004000` (`og_enable` + `safe_mode` + hit counters).
   - `--dry-run` verified read-only against `eg2210_0200i0.b`: `208`-byte cave is 100% zero-filled and all `4` hook VAs (`0x40F30B88`, `0x40F30DCC`, `0x4125F36C`, `0x4125F418`) match stock bytes.
   - Unicorn ARM64 suite (`tests/test_zr_opengate_patch.py`): `3/3` passed (`og_enable=0`, `og_enable=1` FX `6060x3410 -> 6060x4040` + `6048x3402 -> 6048x4032`, DX passthrough, `safe_mode=1` bypass, callee-saved register preservation).
2. **C 2.00 Resource Planner & Flash Framer (`tools/zr_c200_resources.py`, `tests/test_zr_c200_resources.py`):**
   - `3/3` tests passed; validated `6,643,960` B across 2 contiguous deny-list-clean spans (`0xA1D08DD80+0x53C200` and `0xA2533DC00+0x200000`) for future owner-approved shooting UI bring-up.
3. **Live `zr-qemu` Orientation Unblock & Hook Injection (`build/zr-qemu/c200_opengate_live_receipt.json`):**
   - Rebuilt `qemu-system-aarch64` inside `zr-noble` cleanly with `zr_orientation_transfer()` unblocked.
   - C 2.00 booted past `4.0477 s` to `10.0058 s`, running `5,975` orientation writes and `5,948` stationary sample reads with `0` CPU exceptions.
   - Injected `og_cave.bin` (`PA 0xA174A7D00`) + all `4` `B` hooks into live QEMU `copy1` RAM (`flash_pa_untouched: true` on all `4`), ran `+1.5 s` to `11.5101 s` with `0` exceptions, and stopped `zr-noble` (`0` VM RSS).
