# 2026-11-29-zcode-review-fixes-ab: Quick Task: ZCode Review Fixes (Parts A, B1–B4)

> Converted to a normal note on 2026-12-05. Origin: `.planning/quick/20261129-zcode-review-fixes-ab/`. The original text follows without changes. The metadata of the original file is at the end.

## Part 1: the task (former `PLAN.md`)

## Quick Task: ZCode Review Fixes (Parts A, B1–B4)

- **Date:** 2026-11-29
- **Trigger:** ZCode review of Option B, Option A Steps 4–6, `og_hooks.S`, `zr_opengate_patch.py`, and `zr_c200_resources.py`.

### Plan
1. Fix `tools/zr_c200_resources.py` and `tests/test_zr_c200_resources.py`: real `runs/usb/read_image.py` commands, Span A (`0x540000`, `0x40000`), Span B (`0x300000`, `0x100000`, includes `0x0D`), `0x0A`/`0x0B`/`0x0D` specs, registry parser & drift refusal, real `VA 0x4085CD74` + Rule 3 + Region 9 deny checks, self-test, keep per-command owner approval.
2. Probe `OG_CTRL_ADDR` in live `zr-qemu` (`runs/eg-analysis/b1_ctrl_addr_probe.py`) across `0xA07004000`, `.bss` gap, MMU pool tail `0xA065CF000`, and `.data` tail `0xA02D48F00` out to `10.0 s`.
3. Update `patches/c200_opengate/og_hooks.S`, `tools/zr_opengate_patch.py`, and `tests/test_zr_opengate_patch.py`: proven `OG_CTRL_ADDR = 0xA065CF000`, `<= 30p` Table 5 rate guard, remove ProRes RAW hook, check 3 epilogue words + Cluster C `RET`, and test complete stock `eg2210_0200i0.b` functions in Unicorn.
4. Update docs/memory/planning, run `pytest` + `ip_guard`, commit locally, and perform non-command Part C pre-check (`tools/zr_usb_live.py list`, check `captures/` labels). Stop for owner `"go"` on C1.

## Part 2: the result (former `SUMMARY.md`)

## Summary: ZCode Review Fixes (Parts A & B1–B4)

- **Date:** 2026-11-29
- **Status:** Complete offline + live QEMU PTE verification; ready at Part C pre-check (zero camera commands run).

### Results
1. **Part A (`tools/zr_c200_resources.py`, `tests/test_zr_c200_resources.py`, `4/4` passed):**
   - Added items `0x0A` (`0x465A0000`, `0xA1D4E3D78`), `0x0B` (`0x465C0000`, `0xA1D4C3D78`), and `0x0D` (`0x46840000`, `0xA2559DC00`, `0x24DC6` B, generation-framed).
   - Fixed spans & `runs/usb/read_image.py` commands: `reg-registry-now` (`0xA02942208`, `0x1400`, `0x400`), `c200-pack-a` (`0xA1D08DD80`, `0x540000`, `0x40000`), `c200-seq-0c` (`0xA2533DC00`, `0x300000`, `0x100000`).
   - Added `0x30`-byte registry parser & drift verifier (`verify_registry_matches_plan`), verified against `captures/read-0xa02942208-5120-reg-registry.bin` (`11` live items = `7,057,086` B, `0` diffs), and refuses spans if any address or size differs.
   - Enforced `VA 0x4085CD74` + Region 9 (`0xA037A0C00`, `0x1FFFC`) + conservative Rule 3 in the Python planner alongside `check_firmware_gate_exact` (exact `VA 0x4085CD74`: Rule 3 `lsr #27 <= 8` up to `0x48000000` and Rule 4 `lsr #19 > 0x8c8` from `0x46480000`, denying `0x40000000..0x47FFFFFF` in `eg2210_0200i0.b`).
2. **Part B1 (`runs/eg-analysis/b1_ctrl_addr_probe.py` -> `build/zr-qemu/b1_ctrl_addr_receipt.json`):**
   - Proved `.bss` gap `0xA06509000..0xA0650B000` is **Unmapped** (`L3 0x0`).
   - Selected **`OG_CTRL_ADDR = 0xA065CF000`** inside static `mmu_size` region (`0xA06510000..0xA065D0000`): L3 4 KiB page (`PA 0xA06518E78`, `desc = 0x60000A065CF74F`, `AttrIndx=3` WB Normal Cacheable, `AP=1` EL1 RW, `SH=3`), HMP read/write verified (`0xDEADBEEF`), `0` static refs in `eg2210_0200i0.b`, and all-zero out to `10.0 s`.
3. **Parts B2–B4 (`patches/c200_opengate/og_hooks.S`, `tools/zr_opengate_patch.py`, `tests/test_zr_opengate_patch.py`, `3/3` passed):**
   - Removed ProRes RAW hook; added `<= 30p` (`num <= 30 * den`) rate guard in Table 5 (shared by N-RAW and R3D NE); `232` B XIP cave at `VA 0x40AA7D00` (`--dry-run` passed).
   - Added 3-word epilogue guards at both Table 5 sites + `RET` guards after both Cluster C sites.
   - Executed complete stock functions (`0x40F30B4C`, `0x4125F330`, `0x4125F3A0`) directly from `eg2210_0200i0.b` in Unicorn across all 46 Table 5 modes and all 44+ Cluster C calls.
