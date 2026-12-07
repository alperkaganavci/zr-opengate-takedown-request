# 2026-11-29-eg-open-gate-tables: Offline open-gate table and runtime memory map analysis of eg2210_0200i0.b (T1, T2, T3)

> Converted to a normal note on 2026-12-05. Origin: `.planning/quick/20261129-eg-open-gate-tables/`. The original text follows without changes. The metadata of the original file is at the end.

| | |
|---|---|
| Date | 2026-11-29 |
| Status | complete |

## Part 1: the task (former `PLAN.md`)

## Plan: Offline Open-Gate Table Analysis (`T1`, `T2`, `T3`)

Execute Section 5 of `docs/handoff-antigravity-open-gate-analysis.md` offline on `payloads/official-2.00/eg2210_0200i0.b` and `payloads/official-1.11/eg2210_011100.b`.

### Tasks
1. **T1:** Map every byte range of `eg2210_0200i0.b` to flash-only vs RAM copy (`0xA0_`), verified against loader routines and existing captures.
2. **T2:** Locate the movie image-area and frame-size tables (Tables 1–5, Video File Type page, Choose Image Area page, and `.data` geometry tables) in 2.00 and 1.11, and account for Section 5.2 leads.
3. **T3:** Scan literal pointers, `MOVZ/MOVK`, and `ADRP` xrefs to classify each table as Flash only, RAM copy, or Built at run time, and determine whether a RAM-only edit via `F033` can enable open gate.
4. Save findings to `runs/eg-analysis/REPORT.md` (local) and `docs/open-gate-tables.md` (tracked), update memory/state, run `pytest` and `ip_guard.py`, and commit locally.

## Part 2: the result (former `SUMMARY.md`)

## Summary: Offline Open-Gate Table Analysis (`T1`, `T2`, `T3`)

### Result
- **T1 complete:** Accounted for all `89,067,221` bytes (`0x54F0ED5`) of `eg2210_0200i0.b`. `.rodata` (`59,228,160` B, `VA 0x41847000..0x450C3000`) is flash only. `.text` has a partial RAM copy (`0xA16C00000..0xA18225140`, denied by `F032`/`F033` gate). `.data` + `.data2` (`0xA02808000..0xA02D95EC8`) are copied to RAM (`0xA02D49000..0xA02D4C000` denied by gate; remainder allowed).
- **T2 complete:** Found all Z 8-model tables in ZR 2.00 and 1.11: `109`-row Table 1 (`VA 0x42C2DC80`), Table 2 (`VA 0x43ECEC04`), Table 3 (`VA 0x43ECFEC0`), Table 4 (`RAM 0xA028DD270`), Video File Type page (`RAM 0xA028DD1D0`), Choose Image Area page (`RAM 0xA028DD360`), Table 5 (`VA 0x42BB8B80` N-RAW/R3D NE `46` rows with coded `6060×3410`, `4040×2276`, `3996×2248`, `3852×2168`; `0x42BB9010` ProRes 422 HQ; `0x42BB9130` ProRes RAW HQ), and five `.data` active-area geometry clusters. Table 1 and Table 5 have identical structure/content between 1.11 and 2.00 (control IDs shift by `+9`).
- **T3 complete:** Table 1 and Table 5 are **flash only** (`.rodata`), read directly via hardcoded `MOVZ/MOVK` immediates in `.text` (which also hardcodes row count `109` and lies in the gate-denied `.text` RAM copy). Table 4, `FT_PAGE`, `Area_page`, and the five geometry clusters are **RAM copies** allowed by the `F033` gate.
- **Verdict:** A pure RAM-table edit through `F033` **cannot** enable 3:2 open gate on the Nikon ZR.

### Files Written
- Local scripts & report (untracked): `runs/eg-analysis/t1_memmap.py`, `runs/eg-analysis/t2_tables.py`, `runs/eg-analysis/t3_xrefs.py`, `runs/eg-analysis/REPORT.md`.
- Tracked doc: `docs/open-gate-tables.md`.
- Memory & planning: `.claude/memory/zr-open-gate-tables.md`, `.claude/memory/MEMORY.md`, `.claude/memory/handoff.md`, `.planning/STATE.md`, `.planning/quick/20261129-eg-open-gate-tables/{PLAN,SUMMARY}.md`.

### Verification
- `runs/eg-analysis/t1_memmap.py`, `t2_tables.py`, `t3_xrefs.py` ran cleanly via `.venv/bin/python -I` (including positive self-tests on `0x44443F50` and `ADRP`, plus live-capture `.data` verification).
- `.venv/bin/python -I -m pytest -q tests/` and `.venv/bin/python -I tools/ip_guard.py --all-tracked` verified before commit.

## Original metadata (GSD front matter, kept for reference)

### Part 1: the task (former `PLAN.md`)

```yaml
date: 2026-11-29
type: quick-task
title: "Offline open-gate table and runtime memory map analysis of eg2210_0200i0.b (T1, T2, T3)"
status: complete
plan: 20261129-eg-open-gate-tables
```

### Part 2: the result (former `SUMMARY.md`)

```yaml
date: 2026-11-29
type: quick-task
title: "Offline open-gate table and runtime memory map analysis of eg2210_0200i0.b (T1, T2, T3)"
status: complete
plan: 20261129-eg-open-gate-tables
tasks: 4
```
