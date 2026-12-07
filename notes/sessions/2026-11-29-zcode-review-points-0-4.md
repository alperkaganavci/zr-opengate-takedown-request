# 2026-11-29-zcode-review-points-0-4: Quick Task Plan: ZCode Follow-Up Points 0–4 (Offline & Pre-Read Gate)

> Converted to a normal note on 2026-12-05. Origin: `.planning/quick/20261129-zcode-review-points-0-4/`. The original text follows without changes. The metadata of the original file is at the end.

## Part 1: the task (former `PLAN.md`)

## Quick Task Plan: ZCode Follow-Up Points 0–4 (Offline & Pre-Read Gate)

- **Date:** 2026-11-29
- **Rules:** `AGENTS.md` Rules 1–6. Zero camera commands, zero camera writes, zero flash.
- **Tasks:**
  1. Push `5f957b9..a9fa7c5` to `origin/main`.
  2. Add `--min-length 0x400` to Command `C1` (`reg-registry-now`) in `tools/zr_c200_resources.py` and `tests/test_zr_c200_resources.py`; verify `--dry-run` plans (`5`, `21`, `3` pieces).
  3. Add 32-bit magic `0x4F473332` (`"OG32"`) + bitwise-complement `0xB0B8CCCD` check to `OG_CTRL_ADDR = 0xA065CF000` in `patches/c200_opengate/og_hooks.S` and `tools/zr_opengate_patch.py`; add random/adversarial control-page tests in `tests/test_zr_opengate_patch.py`; add allocator proof note to docs/cards.
  4. Correct gate bound typos across docs, memory cards, and planning summaries to exact `VA 0x4085CD74` hardware bounds while keeping conservative tool guard.
  5. Run full `pytest` and `ip_guard.py --all-tracked`, commit, push, check `tools/zr_usb_live.py list` and `captures/` labels, and stop before Command `C1`.

## Part 2: the result (former `SUMMARY.md`)

## Summary: ZCode Follow-Up Points 0–4 (Pre-Read Gate)

- **Date:** 2026-11-29
- **Status:** Complete through Step 4 (offline + `--dry-run` + `zr_usb_live.py list`). Stopped before Command `C1`.

### Results
1. **Push (`Point 0`):** Pushed `5f957b9..a9fa7c5` cleanly to `origin/main` before edits.
2. **Command `C1` Fix & Dry-Run Plans (`Point 1`):** Added `--min-length 0x400` to `reg-registry-now` in `tools/zr_c200_resources.py` and `tests/test_zr_c200_resources.py` (`4/4` passed). `--dry-run` plans: `C1` (`5` pieces, `5,120` B), `C2` (`21` pieces, `5,505,024` B), `C3` (`3` pieces, `3,145,728` B).
3. **Control-Page Magic + Complement Guard (`Point 2`):** Updated `patches/c200_opengate/og_hooks.S` (`288` B XIP cave, `sha256: f9c201e3ccee6c5f9e9413634db7987dff0035cdf67a963d0823e8714ddf6e2c`) and `tools/zr_opengate_patch.py` to require `+0x00 == 0x4F473332`, `+0x04 == 0xB0B8CCCD` (`~magic`), and `+0x08 == 0` (`safe_mode`). `tests/test_zr_opengate_patch.py` (`4/4` passed) verifies `73` random/adversarial 4 KiB page fills leave all three hooked functions byte-identical to stock and mutate zero page bytes. Added verbatim note: `"Valid for QEMU. Before any use on the camera: find the page-table allocator and prove that it never reaches this page, or move the block."`
4. **Gate Bound Doc Corrections (`Point 3`):** Replaced every prior gate-bound typo across `docs/`, `.claude/memory/`, and `.planning/` with verified `VA 0x4085CD74` Rule 3 (`< 0x48000000 && >= 0x40000000`) and Rule 4 (`<= 0x4649FFFF && (end >> 19) > 0x8C8`, i.e. `end >= 0x46480000`), while preserving the conservative tool guard in `tools/zr_c200_resources.py`.
