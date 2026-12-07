# 2026-11-29-option-a-b-complete: Quick Task: Complete Option B (MMU Study) & Option A Steps 4–6

> Converted to a normal note on 2026-12-05. Origin: `.planning/quick/20261129-option-a-b-complete/`. The original text follows without changes. The metadata of the original file is at the end.

## Part 1: the task (former `PLAN.md`)

## Quick Task: Complete Option B (MMU Study) & Option A Steps 4–6

- **Date:** 2026-11-29
- **Trigger:** Owner instruction ("ye ye go all finish all report me in the end") continuing from commit `6f0cca0`.

### Plan
1. Harden `runs/eg-analysis/ab_qemu_live_proof.py` (L1/L2/L3 split support, zero-RAM scan `0xA07000000..0xA08000000`, FX `6048x3402` Cluster C/D test writes) and execute live proof inside `zr-noble` against `eg2210_0200i0.b` + `zr-item09-default-rom.bin`.
2. Finalize Option B static + live findings (Q1–Q7, DMA `0x40EB4A80` vs MMU remap `0x413867D8`, `dc cisw` `0x40F40880`, deny-list `0x4085CD74`, writable `.data`/`.bss` hooks, live PTE split proof) in `runs/eg-analysis/REPORT-B.md` and `docs/mmu-feasibility.md`.
3. Finalize Option A Steps 4–6 (orientation `0x77` diagnosis, Table 1/Table 5/Cluster C–D–E readers, C 2.00 3:2 open-gate spec, RX caves, live QEMU RAM write persistence proof) in `runs/eg-analysis/REPORT-A.md` and `docs/open-gate-c200-plan.md`.
4. Update `.claude/memory/` (`zr-mmu-feasibility.md`, `zr-open-gate-c200-plan.md`, `MEMORY.md`, `handoff.md`) and `.planning/STATE.md`.
5. Run `pytest` and `ip_guard.py --all-tracked`, commit locally (do NOT push), and report to owner.

## Part 2: the result (former `SUMMARY.md`)

## Summary: Option B (MMU Study) & Option A Steps 4–6 Complete

- **Date:** 2026-11-29
- **Status:** Completed offline static analysis, live `zr-qemu` MMU/RAM proof, documentation, and local save point (zero physical camera contact, zero firmware edits).

### Key Results
1. **Option B (`docs/mmu-feasibility.md`, `runs/eg-analysis/REPORT-B.md`):**
   - Verdict: **Conditional YES** with strict cache/TLB coherency and emulator-qualification gating.
   - Corrected handoff assumption: `VA 0x40EB4A80` is DMA copy (`0xA02814D48`) and `VA 0x40F40880` is cross-core `dc cisw` (`0x40170D44`), whereas `VA 0x413867D8` performs actual runtime MMU PTE updates (`0x4016EB68` -> `0x40172B88` at `mmu_ctx 0xA05AD53A0`), `tlbi vae1is` (`0x4016F178`), and `ic` invalidation (`0x4016F27C` -> `0x40170588`).
   - Verified `0x4085CD74` deny-list leaves `[0xA0650C000..0xA065D0000)` page tables (`AP=1` EL1 RW), `.data < 0xA02D49000` (`3,491` function pointers), and `.bss` reachable.
   - Live `zr-qemu` receipt (`build/zr-qemu/ab_live_proof_receipt.json`): split `VA 0x42C2DC80`'s 2 MiB L2 block (`PA 0xA065110B0`) into L3 RAM (`0xA07001000` -> `0xA07002000`), verifying `gva2gpa` moved from `0x42C2DC80` to `0xA07002C80` (`HMP 0xCAFE3200`) with Flash untouched, then restored cleanly.
2. **Option A Steps 4–6 (`docs/open-gate-c200-plan.md`, `runs/eg-analysis/REPORT-A.md`):**
   - Diagnosed `4.0477 s` stop (`0x40E17438` inside `0x40E17360` <- `0x40EB1034`/`0x40F21B70`): QEMU's `zr_orientation_transfer()` rejects read of reg `0x77` after `bank=0, reg=0x76` auto-increment.
   - Mapped Table 1 (`0x405918AC`, `0x40595EA4`, `0x40598E58`), Table 5 (`0x40F30B4C..0x40F30E90`), Clusters C/D/E (`0x4125F330`, `0x4125FCA0`, `0x4125DE80`), exact `6048x3402` -> `6048x4032` targets (`RAM 0xA02D26BF0`, `0xA02D26E28`, `0xA02D27554`), and zero-filled `.text` RX caves (`0x40AA7C08`, `0x4153E7B8`).
   - Verified live QEMU `.data` write persistence (`0x0FC017A0` at `0xA02D26BF0` & `0xA02D26E28`) across `0.5 s -> 3.5 s` with `0` exceptions and `zr-noble` cleanly stopped (`0` VM RSS).
