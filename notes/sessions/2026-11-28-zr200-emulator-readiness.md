# 2026-11-28-zr200-emulator-readiness: Assess and prepare zr-qemu for Nikon ZR firmware C 2.00 (firmware-free scope only)

> Converted to a normal note on 2026-12-05. Origin: `.planning/quick/20261128-zr200-emulator-readiness/`. The original text follows without changes. The metadata of the original file is at the end.

| | |
|---|---|
| Direction of the owner | Owner directed on 2026-11-28: fix zr-qemu for C 2.00. Firmware-free prep only; Phase 3 owner-approval gate unchanged. |
| Date | 2026-11-28 |
| Status | complete |
| Commits | 0 |

## Part 1: the task (former `PLAN.md`)

## Quick Task 2026-11-28: zr-qemu C 2.00 readiness prep (firmware-free)

Goal: give Phase 3 planning everything it needs to adapt the pinned zr-qemu C 1.11
profile to C 2.00, without any decrypt, repack, patch, or camera command.

### Deliverables

1. **`tools/zr_pkg_diff.py`** - pure-stdlib CLI modeled on `tools/zr_container.py`
   (same repo-root bootstrap, `--json`, exit 0/1/2, ip_guard-clean). Segments the XOR
   of two package ciphertexts into changed/unchanged runs (runs >= 64 bytes,
   ciphertext-relative offsets, adjacent equal-class bytes merged) plus merged changed
   regions with real densities; writes the full run map JSON under `runs/`; prints a
   top-level summary. Never commits.
2. **`runs/zr200-diff/runmap.json` + `runs/zr200-diff/ANALYSIS.md`** (gitignored,
   local-only) - differential map of `ZR__0111.bin` vs `ZR__0200.bin`: changed bytes,
   largest regions, hypotheses (UI resources, movie pipeline, version strings),
   honestly labeled.
3. **C 2.00 profile requirements study** - `.claude/memory/zr-qemu-c200-gap.md` +
   `MEMORY.md` index line: every registration point, pinned address/hash, resource
   descriptor check and MAIN size constant a C 2.00 native profile must replace, with
   `refs/zr-qemu` file paths, and the minimal change set.
4. **`drafts/issue-zr-qemu-1-comment.md`** - ready-to-post comment for zr-qemu issue #1:
   who we are (one ZR body, C 2.00), verified outer facts (sizes, headers, shared
   keystream), differential numbers, what we cannot share, and two questions. Draft
   only; nothing published.
5. **Draft updates** - `drafts/wonderlantern-discord-message.md`: add (f) C 2.00
   service-mode memory read question and the firmware-free build-proof sentence;
   `drafts/nikon-service-message.md`: one-line header note (owner rejected this route
   on 2026-11-28).

### Hard rules

- No decrypt, repack, or patch of any firmware package (`AGENTS.md` Rule 2).
  Reading ciphertext bytes and computing XOR statistics is approved inspection-class work.
- No camera commands. No publishing (no `gh issue comment`, no Discord, no push). Drafts only.
- Never commit, push, or stage anything. Never run or import code from `refs/`.
- Firmware reads are read-only; derived output goes only under gitignored `runs/`.
- All Python via `.venv/bin/python -I`; new tool code is pure Python 3.12 stdlib with
  zero `refs/` substrings and must pass `tools/ip_guard.py`.

### Verification

- `.venv/bin/python -I tools/zr_pkg_diff.py firmware/ZR__0111.bin firmware/ZR__0200.bin
  --json --out runs/zr200-diff/runmap.json` exits 0 and writes the run map.
- `tools/ip_guard.py --all-tracked --paths tools/zr_pkg_diff.py`: 0 violations.
- `grep -c "refs/" tools/zr_pkg_diff.py` == 0.
- `.venv/bin/python -I -m pytest -q tests/` still passes (66 tests).
- `git status`: no staged changes; new files only in expected paths.
- Run-map cross-checks: equal bytes 45,432,943 (38.78%), zero runs >= 8 = 130,002,
  >= 4096 = 82, longest equal run 10,092,663 at file offset 34,340,809.

## Part 2: the result (former `SUMMARY.md`)

## Quick Task Summary: zr-qemu C 2.00 readiness prep (2026-11-28)

**Status: complete.** All five deliverables produced, all verification green, zero
git commands run (no stage, no commit, no push).

### Verification evidence

| Check | Result |
|---|---|
| `.venv/bin/python -I tools/zr_pkg_diff.py firmware/ZR__0111.bin firmware/ZR__0200.bin --json --out runs/zr200-diff/runmap.json` | exit 0, run map written (24,495,611 bytes, 171,482 runs >= 64 B, 83 regions), 6.5 s wall |
| Cross-check vs verified 2026-11-26 facts | exact: equal bytes 45,432,943 (38.7788%); zero runs >= 8 = 130,002; >= 4096 = 82; longest equal run 10,092,663 at file offset 34,340,809 (ciphertext-relative 34,340,169); H0/unknown block equal, key envelope differs; uncompared 2.00 tail 909,872 |
| `.venv/bin/python -I tools/ip_guard.py --all-tracked --paths tools/zr_pkg_diff.py` | `ip_guard: clean (0 violations)` |
| `.venv/bin/python -I tools/ip_guard.py --all-tracked` (whole repo) | `ip_guard: clean (0 violations)` |
| `grep -c "refs/" tools/zr_pkg_diff.py` | 0 |
| `.venv/bin/python -I -m pytest -q tests/` | 66 passed, 0 skipped |
| `git status --short` | no staged changes; 4 modified + 3 new paths, all expected |
| Tool self-checks | RunCollector identical across single/7-byte/1-byte chunkings; synthetic package CLI smoke test passes with exit 0/1/2 (0 ok, 1 structural-check failure, 2 missing file) |

### Run-map headline numbers (local-only, runs/zr200-diff/)

- Changed bytes: **71,726,401 of 117,159,344 = 61.22%** (equal 45,432,943 = 38.78%).
- Top 5 changed regions carry 87.76% of all changed bytes
  (ciphertext-relative offset / length / density):
  1. 86,999,260 / 30,160,084 / 0.959
  2. 70,669,616 / 12,558,598 / 0.845
  3. 45,180,008 / 9,067,450 / 0.928
  4. 2,219,056 / 8,297,640 / 0.919
  5. 54,254,856 / 15,097,400 / 0.487
- Structure: first 88 ciphertext bytes equal; 76-byte low-density region at offset 88
  (hypothesis: component directory size/offset fields); 45 sparse regions (< 0.10
  density, 37,656 bytes total) scattered at ~0.8M-2.2M and ~14.0M-14.4M; one 30.16 MB
  tail region (0.96) running to the compared end; longest fully-dense changed run
  39,539 bytes at ciphertext offset 71,662,821.
- Estimated split (assumption-labeled in ANALYSIS.md): ~61% of changed bytes inside
  the estimated C 1.11 MAIN span, ~39% after it.
- All interpretations are hypotheses; no decryption was performed.

### Files

Created:
- `tools/zr_pkg_diff.py` (420 lines, pure stdlib, ip_guard-clean, exit 0/1/2)
- `runs/zr200-diff/runmap.json` (24.5 MB, gitignored), `runs/zr200-diff/ANALYSIS.md`,
  `runs/zr200-diff/diff-run-log.txt`
- `.claude/memory/zr-qemu-c200-gap.md` (fact card, indexed in `MEMORY.md`)
- `drafts/issue-zr-qemu-1-comment.md`
- `.planning/quick/20261128-zr200-emulator-readiness/{PLAN.md,SUMMARY.md}`

Modified:
- `drafts/wonderlantern-discord-message.md` - added differential summary item 3, the
  firmware-free build-proof paragraph, and question (f) C 2.00 service-mode read
- `drafts/nikon-service-message.md` - header note: owner rejected this route on 2026-11-28
- `.claude/memory/MEMORY.md` - index line for the new fact card
- `.claude/memory/handoff.md` - owner direction, quick-task completion, unlock routes

### C 2.00 gap list (short form; full detail in .claude/memory/zr-qemu-c200-gap.md)

A working C 2.00 native profile needs, in order:
1. Decrypted C 2.00 MAIN (owner-gated) - everything depends on it.
2. Boot re-verification: entry `0x40160000` + first `0x1600` bytes vs the shared EXPEED7
   boot code (`refs/zr-qemu/qemu/nikon-zr-lab.c`).
3. New `PROFILES` row (MAIN SHA + getter address + getter code SHA) in
   `refs/zr-qemu/tools/zr/zr_data_registry.py`; MAIN size/SHA pins in
   `refs/zr-qemu/tools/zr/probe.py` and `tools/zr/probe_zr_boot.py`.
4. Per-version address re-derivation: UI language tables (`tools/zr/zr_ui_language_input.py`
   has the 1.10-delta pattern), GPIO (`tools/zr/capture_zr_gpio.py`), recording baseline
   (`tools/recording_files.py`).
5. Static resource descriptor re-derivation inside C 2.00 MAIN: header parse at MAIN
   offset `0x8000` (`+0xd0`/`+0xd8`/`+0x148`), item/group tables
   (`0xa029414a8`/`0xa02942798` step-verified in `tools/zr/zr_resource*_input.py`).
6. Fresh C 2.00 resource captures or proven cross-version equivalence - upstream
   explicitly does not grant it (`docs/zr-inputs.md`: "not a proof of cross-version
   calibration").
7. New profile JSONs with fresh acceptance evidence (`mode_ready_ppm_sha256` rendered-
   screen hashes differ per version).

The QEMU machine layer (`nikon-zr-lab`, parent `nikon-z9-lab`) is version-agnostic;
no firmware size pin lives in the C code.

### Deviations from the task

- **No new test module added.** The task's verification expects the existing suite at
  66 passing tests and lists no test deliverable. Tool correctness is instead
  established by: (a) chunking-invariance self-checks, (b) a synthetic-package CLI
  smoke test, and (c) exact reproduction of all five previously verified differential
  facts. Noted for the record.
- **Two runs of the diff tool.** The first run used `--json` (as specified) but its
  `tee` target directory did not exist yet; a second text-mode run wrote
  `diff-run-log.txt` and confirmed exit 0 idempotence. Both runs wrote the same run map.
- Minor tool fixes during bring-up (Rule 1 bugs, caught by self-checks before any real
  run): missing `import json`, a coordinate-frame bug in the final changed-span
  endpoint (`position + interior_end` -> `base + interior_end`), and an invalid synthetic
  ciphertext length (264, not a multiple of 16) in the smoke test fixture.

### Next steps (Phase 3 planning input)

1. Phase 3 gate unchanged: C 2.00 plaintext `MAIN` + `0xa0_`/`0xe16c_` resource
   captures need explicit per-action owner approval (`AGENTS.md` Rules 2-3).
2. Two unlock routes now documented, both owner-approval-gated:
   (a) upstream key material via goodwill (issue #1 comment draft + Discord draft ready
   for owner review); (b) C 2.00 service-mode memory read (question (f) added to the
   Discord draft; C 1.11-only per current knowledge, C 2.00 behavior UNVERIFIED).
3. `zr_pkg_diff.py` can re-run any time for regression-free differential evidence;
   outputs stay under `runs/`.
4. If the owner later approves a decrypt, the run map gives the first-target shortlist
   (component directory at ciphertext offset ~88; the dense bands) before Ghidra work.

### Self-Check: PASSED

- All deliverable files exist (verified via `ls`/`wc`): tool 420 lines; run map 24,495,611
  bytes; fact card, both drafts, PLAN/SUMMARY present.
- All verification commands exit 0 (tool run, ip_guard, pytest, grep).
- No commit, no stage, no push at any point; `git status --short` shows only the
  expected 4 modified + 3 new paths.

## Original metadata (GSD front matter, kept for reference)

### Part 1: the task (former `PLAN.md`)

```yaml
date: 2026-11-28
type: quick-task
title: "Assess and prepare zr-qemu for Nikon ZR firmware C 2.00 (firmware-free scope only)"
owner_direction: "Owner directed on 2026-11-28: fix zr-qemu for C 2.00. Firmware-free prep only; Phase 3 owner-approval gate unchanged."
autonomous: true
commit: false
requirements: []
```

### Part 2: the result (former `SUMMARY.md`)

```yaml
date: 2026-11-28
type: quick-task
title: "zr-qemu C 2.00 readiness prep complete (firmware-free)"
status: complete
plan: 20261128-zr200-emulator-readiness
tasks: 5
commits: 0
commit: uncommitted by design (AGENTS.md: owner commits; task forbids staging)
```
