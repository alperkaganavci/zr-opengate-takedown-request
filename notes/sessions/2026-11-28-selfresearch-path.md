# 2026-11-28-selfresearch-path: Self-research path: firmware archaeology, known-plaintext directory attack, service-mode read procedure

> Converted to a normal note on 2026-12-05. Origin: `.planning/quick/20261128-selfresearch-path/`. The original text follows without changes. The metadata of the original file is at the end.

| | |
|---|---|
| Direction of the owner | Owner directed on 2026-11-28 (night): self-research the whole chain from 0 to end; use any tool, download everything, attempt local decryption and reverse engineering. Local decrypt ATTEMPTS are owner-approved (AGENTS.md Rule 2 satisfied for local analysis). Camera commands still need per-command approval (Rule 3). Nothing published; firmware/keys/captures/runs stay gitignored and uncommitted. |
| Date | 2026-11-28 |
| Status | complete |
| Commits | 0 |

## Part 1: the task (former `PLAN.md`)

## Quick Task 2026-11-28: self-research path (archaeology + directory attack + procedure)

Goal: open the self-research route with three deliverables - locate every hosted ZR
firmware package, recover the encrypted inner component directory of the packages
without any key via keystream-segment consistency, and write the read-only
service-mode read procedure for C 2.00.

### Deliverable 1 - Firmware archaeology (best effort)

Locate Nikon ZR firmware packages for versions other than 1.11/2.00 (1.01 and
1.10). Sources: the Download Center pages (`fw/611`, `fw/584`), regional mirrors,
web archives. The owner accepted the Nikon download agreement for 2.00 on
2026-11-26 and directed "download everything" on 2026-11-28; that is the
acceptance for these downloads. If a package is found: download into gitignored
`firmware/`, record size + SHA-256, extend the differential with
`tools/zr_pkg_diff.py` pairwise. If not found: record exactly where the search
looked and what failed. Search artifacts stay under `runs/`.

### Deliverable 2 - Known-plaintext structural attack on the component directory

Goal: recover the encrypted inner component directory of the packages (names,
offsets, sizes) without any key, via keystream-segment consistency between
packages. Build `tools/zr_dir_attack.py` (pure stdlib, modeled on
`tools/zr_pkg_diff.py`: `--json`, exit 0/1/2, ip_guard-clean, zero `refs/`
substrings, repo-root bootstrap):

a) Enumerate candidates over the public container grammar (count 1..8,
   header_bytes = 48 + 32 * count, entries `(name16, offset, size, 0, 0)` per
   the verified Fenestra grammar - note: 32-byte entries, `size = payload + 2`;
   the task brief's "24 bytes" was an internal inconsistency).
b) For each candidate, build the first-package directory plaintext, compute the
   keystream segment, decrypt the same span of the second package, and accept
   only a candidate that validates BOTH packages (count, ASCII names, offsets,
   alignments, sizes summing to the container length).
c) Report all validating candidates and the recovered component tables; keep the
   keystream segment in `runs/`, never committed.
d) If no candidate validates, relax assumptions and record the tried space.
e) Write the tool plus `runs/zr200-diff/dir-attack/` output (JSON + ANALYSIS.md);
   per-candidate work stays O(directory bytes).

### Deliverable 3 - C 2.00 service-mode read procedure (read-only doc)

Write `docs/zr-service-mode-read-procedure.md` (ASD-STE100 flavored, following
`docs/zr-usb-service-mode-spec.md` conventions): the step-by-step read-only
procedure to enter service mode over USB and perform bounded memory reads, built
from `tools/usb_service_protocol.py` and the reference sources. Mark every
C 2.00-specific step with its true verification status. State clearly: executing
ANY step is a camera command requiring per-command owner approval (AGENTS.md
Rule 3); no step is executed by this task.

### Deliverable 4 - Roadmap/handoff update

- `.claude/memory/handoff.md`: owner pivot statement, the feasibility verdict,
  quick-task results.
- New fact card `.claude/memory/keystream-recovery-route.md` (+ `MEMORY.md`
  index): the attack chain, what one memory read yields, the walls, and the
  open unknown.
- `.planning/STATE.md` Current Position note.
- `.planning/quick/20261128-selfresearch-path/PLAN.md` + `SUMMARY.md`
  (frontmatter `status: complete`).

### Verification

`pytest -q tests/` green; ip_guard clean on the new tool; zero `refs/` substrings
in it; `git status` shows only expected paths; firmware files stay in gitignored
`firmware/` and never appear in `git status`.

### Boundaries

No camera command is sent by this task. No decrypt of a full payload, no repack,
no patch. Nothing published. All run output stays under gitignored `runs/`.

## Part 2: the result (former `SUMMARY.md`)

## Quick Task Summary: self-research path (2026-11-28)

**Status: complete.** Four deliverables produced, all verification green, zero
git commands run (no stage, no commit, no push). Zero camera contact from this
task; the service-mode steps 1-4 recorded here were executed by the concurrent
owner-approved camera session, not by this task.

### Deliverable 1 - Firmware archaeology: C 1.10 recovered, C 1.01 never hosted

- **C 1.10 found and downloaded.** The live Download Center hosts only `fw/584`
  (1.11) and `fw/611` (2.00); `fw/570..612` were fetched live one by one and
  none is a ZR page besides those. The Wayback CDX index exposed `fw/582`,
  captured 2026-01-27, titled "ZR Firmware", naming `ZR__0110.bin` with two
  `crossgate.nikonimglib.com/dsd_redirect` codes. Both codes still resolve live
  (HTTP 302 to `download.nikonimglib.com/archive8/.../ZR__0110.bin`, 200,
  `Content-Length: 117159984`). Downloaded to `firmware/ZR__0110.bin`:
  117,159,984 bytes, SHA-256
  `43bf4f5f1278fa6b0a551ceb6fa4ee749dc74bbc8a5ef4fba19b30062184e546` - an exact
  match to the public Fenestra `zr-c110` profile pin. Authentic.
- **C 1.01 concluded never hosted.** The ZR product-page capture of 2026-01-09
  has no firmware link yet; the oldest ZR firmware page in the Wayback index
  (`fw/582`, 2026-01-27) already serves 1.10; no capture anywhere names a
  `ZR__0101.bin`/`ZR__0100.bin`; the 1.10 page changelog starts at
  "1.01 to 1.10" and its supported-camera list says "C firmware version 1.00",
  so a 1.00 camera installs 1.10 directly.
- **Pairwise differentials extended** (`tools/zr_pkg_diff.py`): 1.10 vs 1.11 -
  30,789,591 changed bytes (26.28%), longest equal run 27,377,639 at ct
  89,781,673; 1.10 vs 2.00 - 72,506,042 changed (61.89%), longest equal run
  10,092,663 at ct 34,340,169 (identical to the 1.11-vs-2.00 longest run).
  H0 and the unknown block equal across all three packages; the key envelope
  differs in every pair. The ~38-39% equal fractions confirm one keystream
  across 1.10, 1.11 and 2.00.
- Analysis: `runs/zr-archaeology/ANALYSIS.md` (local-only).

### Deliverable 2 - Directory attack: the encrypted directory of all three versions, no key

Tool: `tools/zr_dir_attack.py` (pure stdlib, exit 0/1/2, repo-root bootstrap,
ip_guard-clean, zero `refs/` substrings).

- **Result: count = 3, header_bytes = 144.** Components: E0 at container offset
  144 (25,047,650 bytes_with_crc), E1 at 25,047,808 (3,954,192-pad1;
  byte-identical across all three versions), E2 = application at 29,002,000.
  Application names exact through the C 1.10 anchor: `eg2210_0110k0.b` (1.10),
  `eg2210_011100.b` (1.11), `eg2210_0200i0.b` (2.00; two independent
  derivations agree). Application payloads: 88,157,349 (1.10, 1.11) and
  **89,067,221 (2.00)** - a new constant; the 909,872-byte package growth is
  exactly the application growth (16-aligned, so every padding is unchanged;
  pre-trailer padding 9 in all versions).
- **Method:** enumerate count 1..8 with the application pinned to the public
  payload size and the last-entry position; close BOTH container-length
  equations; binary-search the zero differential stretch ending at the
  application head; the trailing two-byte CRC-16 XOR pair sizes the predecessor
  component; the next offset follows from alignment; the candidate survives
  only when the whole following component span is byte-identical between the
  packages. Keystream segment recovered over ciphertext [0,112); gaps only at
  the E0/E1 name bytes ([16,32) and [48,64)) - equal unknown values in every
  pair, so no package XOR reveals them.
- **Honest negatives:** the equal-length pair (1.10, 1.11) cannot size the
  predecessors (all eight counts close trivially; C0's CRC XOR is zero for that
  pair - algebraically forced, because both cross-pairs XOR the pair to
  `a4 03`, which forces `crc110 = crc111`); the tool exits 1 there and reports
  the candidate counts (2, 3, 5) instead of guessing. Application-not-last
  hypotheses (counts 4..8) stay open families (~1,024 offset candidates, free
  trailing sizes) and are documented. Component CRC-16s are not stored in the
  directory and remain unreachable without the key.
- Reports: `runs/zr200-diff/dir-attack/dir-attack.json` +
  `runs/zr200-diff/dir-attack/ANALYSIS.md`;
  `runs/zr-archaeology/dir-attack-110-111/`, `dir-attack-110-200/` (local-only).

### Deliverable 3 - `docs/zr-service-mode-read-procedure.md`

Nine-section ASD-STE100 read-only procedure: approval rule (per-command owner
approval, `AGENTS.md` Rule 3; no step executed by this task), a verification
status board synced to the measured steps 1-4 of the concurrent camera session,
pre-flight host checks, the identify/probe/first-read steps with exact commands
and measured results, the locate-then-bulk-read plan for `MAIN` (the
`0xe01600000` inference was disproved - the area holds tables; the program
position in camera memory is unknown and is the current frontier), session
teardown and failure handling, and data handling. Every still-unverified
C 2.00 item is marked UNVERIFIED.

### Deliverable 4 - Memory, state, and plan records

- `.claude/memory/keystream-recovery-route.md` (new fact card) + `MEMORY.md`
  index entries (new card; service-mode and container-layout lines updated).
- `.claude/memory/handoff.md`: quick-task completion bullet with the
  feasibility verdict update.
- `.claude/memory/zr-service-mode-usb.md`: stale "not tested" lines synced to
  the measured steps 3-4.
- `.claude/memory/zr-firmware-files.md`: C 1.10 marked recovered with its
  provenance.
- `.planning/STATE.md`: Current Position pivot note (Phase 3 re-plans around
  keystream recovery; camera contact under per-command approval).
- This directory: `PLAN.md` + `SUMMARY.md`.

### Verification evidence

| Check | Result |
|---|---|
| `.venv/bin/python -I tools/zr_dir_attack.py firmware/ZR__0111.bin firmware/ZR__0200.bin --json` | exit 0; accepted count 3, app offset 29,002,000, growth 909,872; names `eg2210_011100.b` / `eg2210_0200i0.b`; both validations `geometry_ok: true`, padding 9; 3.5 s wall |
| Same tool on 1.10 vs 2.00 (`--app-name-anchor eg2210_0110k0.b`) | exit 0; names `eg2210_0110k0.b` / `eg2210_0200i0.b` - the 2.00 name confirmed by two independent anchor derivations |
| Same tool on 1.10 vs 1.11 | exit 1 by design: equal container lengths leave counts 2, 3, 5 open; the tool reports them with derived names instead of guessing |
| `shasum -a 256 firmware/ZR__0110.bin` | `43bf4f5f...e546` = the Fenestra `zr-c110` pin |
| `.venv/bin/python -I tools/zr_pkg_diff.py` on both new pairs | exit 0, run maps written (`runmap-110-111.json` 10.0 MB, `runmap-110-200.json` 24.6 MB) |
| `tools/ip_guard.py --all-tracked --paths tools/zr_dir_attack.py` | `ip_guard: clean (0 violations)` |
| `grep -c "refs/" tools/zr_dir_attack.py` | 0 |
| `.venv/bin/python -I -m pytest -q tests/` | 82 passed (suite grew from 66 with the live-tool tests; 0 failures, 0 skipped) |
| `git status --short` | only the expected new files (`tools/zr_dir_attack.py`, `docs/zr-service-mode-read-procedure.md`, `.planning/quick/20261128-selfresearch-path/`, memory edits); firmware files NOT listed (gitignored) |

### Feasibility verdict

Confirmed and strengthened. The keystream route no longer rests on an untested
assumption: the camera-side reads work on C 2.00 (owner-approved steps 1-4:
identity, service enter/leave, `0xF032` reads at `0xa02941000` and 262 KiB at
`0xe01600000`, about 0.8 ms per 1024-byte read - a full application image is
about 2 to 3 minutes of wire time). The RSA envelope is irrelevant for
decryption. The package-side directory is now fully known before any decrypt,
including the C 2.00 application payload size. The one remaining unknown is
**where the program image sits in camera memory** (the address-rule inference
was disproved on the camera). See `.claude/memory/keystream-recovery-route.md`.

## Original metadata (GSD front matter, kept for reference)

### Part 1: the task (former `PLAN.md`)

```yaml
date: 2026-11-28
type: quick-task
title: "Self-research path: firmware archaeology, known-plaintext directory attack, service-mode read procedure"
owner_direction: "Owner directed on 2026-11-28 (night): self-research the whole chain from 0 to end; use any tool, download everything, attempt local decryption and reverse engineering. Local decrypt ATTEMPTS are owner-approved (AGENTS.md Rule 2 satisfied for local analysis). Camera commands still need per-command approval (Rule 3). Nothing published; firmware/keys/captures/runs stay gitignored and uncommitted."
autonomous: true
commit: false
requirements: []
```

### Part 2: the result (former `SUMMARY.md`)

```yaml
date: 2026-11-28
type: quick-task
title: "Self-research path complete: C 1.10 recovered, directory attack closed, procedure written"
status: complete
plan: 20261128-selfresearch-path
tasks: 4
commits: 0
commit: uncommitted by design (AGENTS.md: owner commits; task forbids staging)
```
