# 2026-11-28-camera-read-session: State save after the first live camera session and the analysis of component C0

> Converted to a normal note on 2026-12-05. Origin: `.planning/quick/20261128-camera-read-session/`. The original text follows without changes. The metadata of the original file is at the end.

| | |
|---|---|
| Direction of the owner | Owner on 2026-11-28: 'lets save everything we've done where we are with /gsd-quick' and 'lets compact at some point ... so we don't lose context' |
| Date | 2026-11-28 |
| Status | complete |
| Commits | 24 |

## Part 1: the task (former `PLAN.md`)

## Quick Task 2026-11-28: state save (camera read session and C0 analysis)

### Objective

Save the complete state of the project after the first live session on the owner's camera, so that a context compaction loses nothing.

### Tasks

1. Correct the records for the reads A to E of 2026-11-28 (read E ran at a wrong address).
2. Write the complete summary: `.planning/quick/20261128-camera-read-session/SUMMARY.md`.
3. Update `.planning/STATE.md`: current position, quick tasks table, session continuity.
4. Copy the journal of the ZCode session into `.zcode/journal.md` of the main repository.
5. Commit and push.

### Result

See `SUMMARY.md` in this directory.

## Part 2: the result (former `SUMMARY.md`)

## Quick Task Summary: state save after the first live camera session (2026-11-28)

**Status: complete.** Purpose of this task: save the complete state of the project after the first live session on the owner's camera, so that nothing is lost at a context compaction. Read `.claude/memory/handoff.md` first, then this file.

### 1. Instructions of the owner in this session (in order)

1. Continue the work that Antigravity stopped at the usage limit (Phase 2 was planned, not executed).
2. Note the details, merge and push the worktrees, commit the GSD memory and planning, so that nothing is lost.
3. Nikon service is out of the question. Question about the WonderLantern Discord route.
4. Make `zr-qemu` work with firmware 2.00; do the whole chain by us (self-research).
5. Post the issue comment on the `WonderLantern/zr-qemu` repository with the account the repository account.
6. Find the way to put the ZR in service mode, so that the agent can read from the memory.
7. Approvals for the camera, one step at a time: "go" (step 1), "do" (step 2), "go" (step 3), "Ok" (step 4), "ok go step 5" (scan), "go step 6" (24 MiB read), "continue" (offline analysis), "you have my go all" (reads A to E).
8. Save everything with `/gsd-quick`, and compact the context at some point.

### 2. What was done

#### 2.1 Phase 2 executed and pushed (commits `2a8d68d` to `e04e92e`)

- `02-01`: `tools/container_codec.py`, `--plain` mode in `tools/zr_container.py`, tests.
- `02-02`: `lima/zr-noble.yaml`, `tools/zr_vm.py` with the memory gate, Ghidra mutex. 54 tests.
- `02-03`: `tools/zr_qemu_qualify.py`. QEMU 10.2.4 built in the VM from the pinned `zr-qemu` commit. All 9 checks true. 66 tests.

#### 2.2 Quick tasks

- `20261128-zr200-emulator-readiness`: `tools/zr_pkg_diff.py` (1.11 against 2.00 differential), fact card `zr-qemu-c200-gap`.
- `20261128-selfresearch-path`: firmware 1.10 recovered from a Nikon archive server; `tools/zr_dir_attack.py` recovered the package directory with no key (three components: C0 25,047,648 bytes at package offset 112, C1 3,954,190 bytes, the application `eg2210_*.b` 88,157,349 bytes in 1.10 and 1.11 and 89,067,221 bytes in 2.00 at package offset 29,001,968); `docs/zr-service-mode-read-procedure.md`.
- `20261128-camera-read-session`: this save.

#### 2.3 Public post

Comment posted as the repository account on `WonderLantern/zr-qemu` issue 1: https://github.com/WonderLantern/zr-qemu/issues/1#issuecomment-7230221427 (outer-package measurements and differential statistics only). The Discord draft is ready and not sent.

#### 2.4 Live camera session (each step with the approval of the owner; no freeze in the whole session)

| Step | What | Result |
|---|---|---|
| 1 | `GetDeviceInfo` only | Firmware V2.00, USB product ID 1112 (`0x0458`; corrected 2026-12-05, this table said 0x045A, a conversion error in the notes). The three service opcodes are not in the operation list. |
| 2 | Enter and leave service mode | The camera accepts `0x94FD` with `0xF001` and `0xF002`. |
| 3 | 1 KiB at `0xa02941000` | The memory read `0x94FF`/`0xF032` works on 2.00. |
| 4 | 1 KiB and 256 KiB at `0xe01600000` | Speed: 0.8 ms per KiB. Link open and close: 1.2 s. |
| 5 | Comparison test, then scan of 317 pieces (1 KiB per MiB, `0xe16c00000` to `0xe2a874400`) | `0xe_` is the same work memory as `0xa0_`. Code in the first 20 MiB. |
| 6 | 24 MiB from `0xe16c00000` in 96 segments | Complete in 145 s. This is component C0 from its offset `0x15fc60`. |
| A | Region registry `0xa02942208`, 5,120 B | Complete, 101 records. Region 9 = settings block (131,068 bytes). |
| B | Service records `0xa04443f50`, 4,096 B | All zero. The table is not in the work memory there. |
| C | Range table `0xa058ebbe0`, 2,048 B | Complete, 23 ranges: the memory map. |
| D | Security window `0xe02d49000`, 12,289 B | 9.2 KiB of tables, then zeros. No key. |
| E | `0xe169e0000` to `0xe16c20000`, 2.36 MiB | Wrong address (error of the agent). No useful data below bus `0xe16c00000`. |

### 3. Results that stand

1. **The mask (keystream) works.** C0 is in plain text for firmware 1.10, 1.11 and 2.00 from C0 offset `0x15fc60` to its end. Proof A: the decoded 1.11 and 1.10 bytes are valid ARM64 code at 17 of 17 code points. Proof B (independent): two public code references of the emulator project (for MAIN 1.11 at VA `0x41205a4c` and MAIN 1.10 at VA `0x41205a64`) match C0 byte for byte.
2. **Link base of C0 is `0x400a03a0`.** For the part of C0 in the work memory: bus address = virtual address + `0xdd6a00000`.
3. **The package has three components.** C0 (25 MB, kernel and low-level system, runs from work memory), C1 (3.95 MB, identical in 1.10, 1.11, 2.00), the application C2 (`eg2210_*.b`, 88 or 89 MB).
4. **The read command is a deny list** (gate at C0 2.00 offset `0x7bc9d4`): it denies the flash window `0x40000000` to `0x47FFFFFF` (Rule 3 up to `0x48000000`, Rule 4 end `>= 0x46480000`), the image of C0 in the `0xa0_` view, one window of 12 KiB in `0xa0_`, and run-time region 9. All other addresses are allowed, also all `0xe_` addresses.
5. **The memory map of the camera** (range table): normal memory `0xa01800000` to `0xa19b2b000` and all from `0xa2a874400` up. No second address for the flash.
6. **The `0xe_` view carries data only from bus `0xe16c00000` up.** Below it, reads return `0xff` patterns and do not freeze.
7. **C0 and the application hold the same bytes** at virtual address `0x40160000` to `0x401fffff` with high probability (the package differences 1.11 against 2.00 agree in 99.27% of 640 KiB).

### 4. Negative results and errors of the agent

- **The application C2 is out of reach through the read command.** It runs from the flash (inference), and the gate denies the flash window `0x40000000..0x47FFFFFF` (Rule 3 up to `0x48000000`, Rule 4 end `>= 0x46480000`).
- **The package key is not found**: not in the decoded part of C0 (five methods, each with a planted-key self-test), not in the security window (read D).
- **Error, corrected**: the agent wrote that Lightroom Classic was running. It was an Adobe helper process. Nothing was closed.
- **Error, corrected**: the agent assumed that C0 and the application are slices of one file, built files on it, and deleted them after the test failed.
- **Error, corrected**: read E ran at the wrong address (`0xe169e0000` instead of `0xe16aa03a0`). The agent deleted the invalid files that it built on this read. The read of step 6 is not affected.
- **Methods that did not work for the position search**: zero-byte counts and RET/NOP counts (the two firmware versions are equal over long stretches). The method that works: real ZR code starts its instructions with only 76 to 83 of 256 byte values; test only windows where at least 30% of the bytes differ; confirm with the instruction decoder and require RET or NOP words.
- A background analysis task stopped at the usage limit of the plan and left no report. The agent recovered its findings from its scripts and finished the analysis in the main session.

### 5. Where things are

- On GitHub (branch `main`, private repository): all code, tests, planning and memory cards. 24 commits of this session, from `2a8d68d` to this save.
- Local only, ignored by Git: `firmware/` (1.10, 1.11, 2.00), `payloads/c0-{200,111,110}-from-15fcd0.bin`, `keys/keystream-15fcd0-1800000.bin` (package offsets `0x15fcd0` to `0x195fcd0`), `captures/` (862 files: all pieces that the camera sent), `runs/` (analysis outputs: `runs/usb/c0-analysis/REPORT.md`, scripts, caches).
- Camera-side tools: `tools/zr_usb_live.py` (modes `list`, `identify`, `probe`, `read`), drivers `runs/usb/read_image.py` (segments) and `runs/usb/scan.py`.
- Tests: `.venv/bin/python -I -m pytest -q tests/` passes 82 tests. `tools/ip_guard.py --all-tracked` is clean.

### 6. Open items and next steps

Each command to the camera needs the explicit approval of the owner for that command.

1. **Candidate read F**: the first 1,440,864 bytes of C0 through the `0xa0_` view at `0xa16aa03a0`. The gate allows it. The mapping there is an inference. With it: C0 complete for three versions, the keystream over the first 25 MB of the package body, and probably the first 640 KiB of the application.
2. **The application C2**: find a reader for the flash, or the key. Sources: the service record table (probably in the application in the flash), C0 itself (complete after read F), the first 1.10 and 1.11 and 2.00 code that C0 shares with the application.
3. **The community route**: the issue comment is posted (no answer until now). The Discord draft is ready; the owner sends it.
4. Phase 3 (GSD) is not planned. The re-planning waits for the result of read F and for the answer to the application question.
5. The Lima VM `zr-noble` holds the built `zr-qemu` (QEMU 10.2.4) for the firmware-free tests. It needs a C 2.00 profile and the decoded application before it can boot firmware 2.00.

### 7. Commit list of this session

`2a8d68d`, `b3a0660`, `ee1f792`, `11a058c`, `925ff2e`, `aebf09e`, `865f7af`, `1796bfb`, `e04e92e`, `42cfa2c`, `4b47541`, `d93cbea`, `1c58f72`, `540d3ec`, `a45a12a`, `7b9db35`, `5187803`, `c78f39c`, `364d909`, `33cdaf9`, `e258eb7`, `98810fe`, `ef10d10`, and this save.

## Original metadata (GSD front matter, kept for reference)

### Part 1: the task (former `PLAN.md`)

```yaml
date: 2026-11-28
type: quick-task
title: "State save after the first live camera session and the analysis of component C0"
owner_direction: "Owner on 2026-11-28: 'lets save everything we've done where we are with /gsd-quick' and 'lets compact at some point ... so we don't lose context'"
autonomous: true
commit: true
requirements: []
```

### Part 2: the result (former `SUMMARY.md`)

```yaml
date: 2026-11-28
type: quick-task
title: "State save: first live camera session, component C0 decoded for three firmware versions, read gate and memory map decoded, application still out of reach"
status: complete
plan: 20261128-camera-read-session
tasks: 1
commits: 24
```
