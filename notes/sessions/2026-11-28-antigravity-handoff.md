# 2026-11-28-antigravity-handoff: Handoff to Antigravity for the camera read route R1-R3: handoff document, tested tools (piece reader, assembler, key search), state saved

> Converted to a normal note on 2026-12-05. Origin: `.planning/quick/20261128-antigravity-handoff/`. The original text follows without changes. The metadata of the original file is at the end.

| | |
|---|---|
| Direction of the owner | Owner on 2026-11-28, as a note on the list of the optional camera reads: 'Lets go this route but I will continue to it in antigravity. So lets save everything, both as for GSD and you also write a handoff so I can continue there.' |
| Date | 2026-11-28 |
| Status | complete |
| Commits | see section 6 |

## Part 1: the task (former `PLAN.md`)

## Quick Task 2026-11-28: handoff to Antigravity (camera reads R1 to R3)

### Objective

Save the complete state after the owner chose the camera read route R1, R2, R3, and write a handoff with which the Antigravity session can do the route without the ZCode session.

### Tasks

1. Write the handoff for Antigravity: `docs/handoff-antigravity-camera-reads.md`.
2. Make the route actionable with tracked, tested tools:
   - a piece reader that splits pieces in which the memory changes and stops cleanly at a time limit;
   - an assembler for pieces of different sizes;
   - a search tool for the 48-byte key material in a dump.
3. Correct the plan of R3 (piece size, time, test piece).
4. Update the read procedure, the handoff card, STATE.md.
5. Commit and push.

### Result

See `SUMMARY.md` in this directory.

## Part 2: the result (former `SUMMARY.md`)

## Quick Task Summary: handoff to Antigravity (2026-11-28)

**Status: complete.** This is the resume file for the camera read route. Read `.claude/memory/handoff.md` first, then this file, then `docs/handoff-antigravity-camera-reads.md`.

### 1. Instruction of the owner

The owner wrote as a note on the list of the three optional camera reads:

> Lets go this route but I will continue to it in antigravity. So lets save everything, both as for GSD and you also write a handoff so I can continue there.

The owner chose the route R1, R2, R3. The Antigravity session does the route. The ZCode session sent **zero** camera commands after that decision. The camera was on USB; the ZCode session did not touch it.

### 2. What was done

#### 2.1 Handoff for Antigravity

`docs/handoff-antigravity-camera-reads.md`. Sections: what the owner said; read-first order; rules in force and the scope of the approval; state in one page; where things are (with the three coordinate bases); the route R1, R2, R3 with exact commands; the analysis after each read; reports; save points; pitfalls; open items; a start text for the Antigravity session.

#### 2.2 Tracked and tested tools for the route

| Tool | Purpose | Verification |
|---|---|---|
| `tools/zr_segment_reader.py` | Reads a block piece by piece. Repeats a piece in which the memory changes, then tries 4 smaller pieces. Stops cleanly at a time limit (`--stop-after`). Continues after an interrupt. | unit tests with a fake camera (static memory, one moving page, memory that moves everywhere, transport error, stale piece, time limit, resume) |
| `tools/zr_capture_assemble.py` | Puts the pieces of one read back into one file, also pieces of different sizes. Lists holes. | unit tests; on the real 96 pieces of step 6 the result equals the image byte for byte |
| `tools/zr_keysearch.py` | Searches a dump for the 48-byte key material (32-byte key and 16-byte counter) against the known keystream. Prints positions only. | self-test with 120 planted cases and 1 negative case; 24 unit tests; 4.1 million candidates per second with 12 processes (synthetic benchmark) |

`runs/usb/read_image.py` is now a thin entry point to the piece reader. The earlier local driver had the same file name; the commands of the handoff use the new one.

#### 2.3 Corrections of the plan of R3

- The first plan had 688 pieces of 256 KiB for 23 minutes. That was wrong: 256 KiB pieces give 2,630 sessions and about one hour, because each session costs about 1.2 s.
- New plan: one test piece of 1 MiB at a known static address (R3b), then 657 pieces of 1 MiB (R3c), 20 to 30 minutes, with a clean stop after 25 minutes (`--stop-after 1500`).
- A sparse scan of the part below the image of C0 (R3a, 340 samples) comes first. It shows how much of the memory changes.
- Memory that changes between the two reads of a chunk made the earlier driver record a hole of the full segment. The new reader splits the piece down to 4 KiB and stops early when a whole piece moves.

### 3. The route in one table

| Step | Command (repository root, with `caffeinate -i` in front) | Size | Time |
|---|---|---|---|
| R1 | `runs/usb/scan.py --start 0xe2a874400 --stop 0xe40000000 --step 0x100000 --length 1024 --label scan-ext --approve-scan` | 344 samples of 1 KiB | 6 to 7 min |
| R2 | `runs/usb/read_image.py --start 0xe037a0c00 --length 0x20000 --segment 0x1000 --label region9 --approve-read` | 128 KiB in 32 pieces | about 1 min |
| R3a | `runs/usb/scan.py --start 0xe01800000 --stop 0xe16c00000 --step 0x100000 --length 1024 --label scan-low --approve-scan` | 340 samples of 1 KiB | 6 to 7 min |
| R3b | `runs/usb/read_image.py --start 0xe16c00000 --length 0x100000 --segment 0x100000 --label test-1m --approve-read` | 1 MiB | about 3 s |
| R3c | `runs/usb/read_image.py --start 0xe01800000 --length 0x29100000 --segment 0x100000 --label ram-full --stop-after 1500 --approve-read` | 657 MiB in 657 pieces | 20 to 30 min, and more with holes |

All five commands passed a dry-run on 2026-11-28 (plan only, no USB).

The probability of success of the route is low. The main route to the application is the key material from the community.

### 4. Errors of the agent, corrected in this task

- The first plan of R3 had a wrong piece count and a wrong time (section 2.3).
- The first key search tool used the camera-session "package offset" as its coordinate. That is a trap: it is 40 blocks away from the body offset. The tool now uses the body offset only, with the correct default `0x15fcf0`.
- Two benchmark runs of the agent were too large or had a wrong setup. The agent stopped the large one. No search process was left behind.

### 5. Open items

1. The route R1, R2, R3 in Antigravity. Each command needs the scope of the approval of the owner as written in the handoff.
2. The community route: the Discord draft in `drafts/wonderlantern-discord-message.md`; the owner sends it. Issue 1 on `zr-qemu` has no answer.
3. Phase 3 (GSD) is blocked until the plaintext C 2.00 `MAIN` exists.
4. `runs/usb/scan.py` exists on disk only (ignored by Git). Do not delete `runs/`.

### 6. Commit list of this save

- `61edca2`: tools and tests (piece reader, assembler, key search).
- `4524046`: handoff document, read procedure, handoff card, GSD state.
- The commit after `4524046` adds this list.

## Original metadata (GSD front matter, kept for reference)

### Part 1: the task (former `PLAN.md`)

```yaml
date: 2026-11-28
type: quick-task
title: "Handoff to Antigravity for the camera read route R1-R3: handoff document, tested tools (piece reader, assembler, key search), state saved"
owner_direction: "Owner on 2026-11-28, as a note on the list of the optional camera reads: 'Lets go this route but I will continue to it in antigravity. So lets save everything, both as for GSD and you also write a handoff so I can continue there.'"
autonomous: true
commit: true
requirements: []
```

### Part 2: the result (former `SUMMARY.md`)

```yaml
date: 2026-11-28
type: quick-task
title: "Handoff to Antigravity for the camera read route R1-R3: handoff document, tested tools, corrected plan of R3"
status: complete
plan: 20261128-antigravity-handoff
tasks: 1
commits: see section 6
```
