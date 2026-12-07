# 2026-11-29-owner-decisions-single-pass: Decisions of the owner (never flash, RAM write later, do it ourselves), one-pass read mode, reads R4 and R6 and the key capture plan in the camera handoff

> Converted to a normal note on 2026-12-05. Origin: `.planning/quick/20261129-owner-decisions-single-pass/`. The original text follows without changes. The metadata of the original file is at the end.

| | |
|---|---|
| Direction of the owner | Owner on 2026-11-29: 'we will never flash a firmware ... But we will try the same type of exploits people are using on Sony cameras, such as writing to ram'; 'for now yes, but we will find a way to decrypt the whole firmware'; 'with everything we got lets try to do everything ourselves ok? What do you need' |
| Date | 2026-11-29 |
| Status | complete |
| Commits | 3bebc70 (+ the commit that adds this list) |

## Part 1: the task (former `PLAN.md`)

## Quick Task 2026-11-29: owner decisions, one-pass read, next reads

### Objective

Record the two decisions of the owner. Build the tool mode that the key capture needs. Put the reads R4 and R6 and the key capture plan into the camera handoff. Answer the question of the owner: what is needed from the owner.

### Constraints

- Zero camera commands in this task.
- No RAM write and no firmware flash. Each read needs the approval of the owner for that command.

### Tasks

1. Record the decisions in the memory cards.
2. Build `--passes 1` (one read per byte) with tests: protocol module, live tool, piece reader.
3. Check Nikon's kernel source for service-command code and allocator code (none found).
4. Addendum in `docs/handoff-antigravity-camera-reads.md`: reads R4, R6a, R6b, R6c, the one-pass mode, the key capture R5.

### Result

See `SUMMARY.md` in this directory.

## Part 2: the result (former `SUMMARY.md`)

## Quick Task Summary: owner decisions and one-pass read (2026-11-29)

**Status: complete. This is the resume file.** Read `.claude/memory/handoff.md` first, then this file, then `docs/handoff-antigravity-camera-reads.md` (addendum at the end).

### 1. Decisions of the owner (2026-11-29)

- No firmware flash at any time.
- A RAM write is a direction for later, as the Sony projects do it. It is not an approval of a step.
- For now: reads only. Each read needs the approval of the owner for that command.
- The owner wants to do everything without the community. The community route goes to the back.
- The owner asked: "What do you need".

### 2. What the agent did (zero camera commands)

- Checked the captures: Antigravity ran no camera read. No capture is newer than read E.
- Checked decoded C0 for text strings: no Linux strings. C0 is a bare system image. The Linux part is another component.
- Scanned Nikon's kernel source in memory (not extracted to disk): no service-command code, no allocator for the shared area. The open source gives the memory map and the mailbox driver.
- Built `--passes 1`: the protocol module, the live tool and the piece reader read each byte once. Tests: 136 passed. The IP guard is clean. A deliberate break of the new branch makes 2 tests fail.
- Wrote the addendum in `docs/handoff-antigravity-camera-reads.md`: reads R4, R6a, R6b, R6c, the one-pass mode, the key capture R5 with the exact procedure.
- Verified the official file: `firmware/ZR__0200.bin`, 118,069,856 bytes, SHA-256 `3a0fc6a5d1de5db10075e12e9754a83717fb63457897d5c6d1f9a74db4612c50`.

### 3. What the agent needs from the owner

1. The camera on USB in MTP mode, switched on. Then the words "go R4" and "go R6". Two approvals for reads of about 2 minutes in total.
2. For R5 later: a spare card formatted in the camera, with the official file in its root. A card reader on the Mac, or any other computer that can copy one file.
3. For R5: the battery charged, and about 10 minutes for the procedure in section A.5 of the handoff.

### 3a. Read R4 (2026-11-29, owner: "Connected, go")

- Done: 32 KiB at `0xe1ae40000`, 8 of 8 pieces, 9.1 seconds, no error, no freeze.
- Result: **the prediction was wrong**. No service command table at that address (99.8% zero). The table has the virtual address `0x44443f50`. Its physical address is unknown. Read B found no table either.
- The table can be found by a pattern search in R3c, or by a page-table walk from the page at `0xe02800000` (candidate read R7).

### 3b. Reads R6a, R6b and R7 (2026-11-29, owner: "Go")

- 48 pieces, about 55 seconds, no error, no freeze. Both passes of each chunk agree.
- **The production ZR uses the `pt1` memory map.** At bus `0xe08800000` lies the header of the arm64 Linux kernel Image (plain text in RAM).
- At bus `0xe15c00000` lies the control block of the reserved shared area: 16 pages for 32 IPC channels, with allocation records of 16 bytes.
- At bus `0xe02800000` lies the boot data of the real-time system with a table of memory regions. No page-table root found there yet.
- Detail: the last section of `runs/usb/c0-analysis/REPORT.md` (local).

### 3c. Reads R8 and R9 (2026-11-29, owner: "go R8")

- R8: 16 MiB at `0xe15c00000`, 8 pieces of 2 MiB, one pass, 33.7 s, no error. R9: 64 KiB at `0xe08e28000`, 16 pieces, no error.
- The shared area holds the **Linux kernel log** of the camera. It gives the layout of the Linux side: kernel 4.14.313 built 2024-11-27; initial RAM file system at bus `0xe08e56000` (21,261,203 bytes, kept in RAM); linear mapping; a TPM 2.0 on SPI. Card `zr-linux-kernel-log`.
- Layout: control block at `+0x0`; kernel log at `+0x10041`; a fully used pool of 2 MiB at `+0x40000`; 98% unused above.
- Key search on the baseline: **0 hits in five passes**, self-test PASS.
- R9 shows plain PEM certificate text after the kernel image.

### 4. The next reads

| Step | Address | Size | Question |
|---|---|---|---|
| R4 | `0xe1ae40000` | 32 KiB | All service commands of 2.00. Is there a RAM write? |
| R6a | `0xe15c00000` | 64 KiB | The 256 allocation records of the shared area |
| R6b | `0xe08800000` | 64 KiB | The start of the Linux RAM |
| R6c | `0xe0f002000` | 64 KiB | Fallback for the `pt0` board file |
| R1, R2, R3a, R3b, R3c | as in the handoff | | |
| R5 | `0xe15c00000` | 16 MiB, one pass | The key during a decryption by the camera |

### 5. Limits

- The `pt1` layout is an inference of the agent. R6 tests it.
- The key capture is the report of one author on one other model.
- The one-pass read was tested with a fake camera only.

### 6. Commits of this save

- `3bebc70`: one-pass read mode with tests, handoff addendum, memory cards, quick task, STATE.md.
- The commit after `3bebc70` adds this list.

## Original metadata (GSD front matter, kept for reference)

### Part 1: the task (former `PLAN.md`)

```yaml
date: 2026-11-29
type: quick-task
title: "Decisions of the owner (never flash, RAM write later, do it ourselves), one-pass read mode, reads R4 and R6 and the key capture plan in the camera handoff"
owner_direction: "Owner on 2026-11-29: 'we will never flash a firmware ... But we will try the same type of exploits people are using on Sony cameras, such as writing to ram'; 'for now yes, but we will find a way to decrypt the whole firmware'; 'with everything we got lets try to do everything ourselves ok? What do you need'"
autonomous: true
commit: true
requirements: []
```

### Part 2: the result (former `SUMMARY.md`)

```yaml
date: 2026-11-29
type: quick-task
title: "Decisions of the owner (never flash, RAM write later, do it ourselves), one-pass read mode, reads R4 and R6 and the key capture plan"
status: complete
plan: 20261129-owner-decisions-single-pass
tasks: 1
commits: 3bebc70 (+ the commit that adds this list)
```
