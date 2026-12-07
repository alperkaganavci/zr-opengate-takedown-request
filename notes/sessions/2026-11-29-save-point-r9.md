# 2026-11-29-save-point-r9: Save point before the compaction: camera reads R4, R6a, R6b, R7, R8, R9 done with no error; baseline clean; R5 (key capture) ready and waiting for the owner

> Converted to a normal note on 2026-12-05. Origin: `.planning/quick/20261129-save-point-r9/`. The original text follows without changes. The metadata of the original file is at the end.

| | |
|---|---|
| Direction of the owner | Owner on 2026-11-29: 'lets compact before we move on btw' |
| Date | 2026-11-29 |
| Status | complete |
| Commits | 796423e (+ the commit that adds this list) |

## Part 1: the task (former `PLAN.md`)

## Quick Task 2026-11-29: save point before the compaction

### Objective

Save the complete state after the first camera session of 2026-11-29, so that a later context can continue without loss. Write the resume file. Give the owner a paste-ready compaction prompt.

### Constraints

- Zero camera commands in this task.
- No firmware flash, no RAM write. Each read needs the approval of the owner for that command.

### Tasks

1. Check that no camera tool runs.
2. Write this resume file with the rules, the state, the reads, the files, the next steps, the numbers and the lessons.
3. Update STATE.md, the handoff card, the harness memory of the agent.

### Result

See `SUMMARY.md` in this directory.

## Part 2: the result (former `SUMMARY.md`)

## Resume file (save point of 2026-11-29, about 00:35 local)

**Read this first.** Then `.claude/memory/handoff.md`. Then the cards named below. All work happens in the main checkout `<repo>` (branch `main`). The ZCode worktree has no data.

### 1. Words of the owner on 2026-11-29, in order

1. Two annotations on the research reply: "That's my point, we will never flash a firmware because that could brick the camera. But we will try the same type of exploits people are using on Sony cameras, such as writing to ram or what ever else you understood" and "for now yes, but we will find a way to decrypt the whole firmware". Message: "OKay so with everything we got lets try to do everything ourselves ok? What do you need".
2. "Connected, go" (read as the approval of R4 only).
3. "I have a card reader dw". And "Go" on "Write go R6 for these three reads" (R6a, R6b, R7).
4. "go R8" (R8 and R9, as requested in one line).
5. "lets compact before we move on btw".

**No approval exists yet for R5 (the key capture), for R10, or for any RAM write.**

### 2. Rules in force (verbatim)

- "Do not flash anything on the Nikon ZR." The owner: never a firmware flash, at any time.
- A RAM write is a direction for later (Sony style). It is not an approval of a step. Now: reads only.
- "Do not send a command to the camera without the approval of the owner for that command. A memory read in service mode is also a command."
- Read the approval narrowly. "Connected, go" approved the next read only. R6c was not run, because the approval named three reads.
- Never send `0x94FE`, `0xF022`, `0xF026`, `0xF02A`, `0xF02E`, `0xF030`, `0xF033`, or `0xF1xx` and up. Never send a data container. Never read below 1 GiB (`0x00000000` to `0x40000000`). Use only `0xe_` addresses.
- One read at a time. Stop at the first error. Never stop a read with Ctrl-C (use `--stop-after`).
- The owner must never confirm an update on the camera (the "Firmware version" dialog).
- "Do not commit, push or upload firmware, keys, captures, decrypted payloads or run output." (`firmware/`, `refs/`, `keys/`, `captures/`, `payloads/`, `build/`, `runs/` are in `.gitignore`.)
- "Do not run code from `refs/`." "Do not redistribute any Nikon file." "The keystream finding is a security weakness in a package format. Do not publish it without the approval of the owner."
- Commits and pushes of code, memory and planning have the standing approval of the owner for this ZCode session. Never run `gh auth switch`.
- Replies to the owner: short sentences, lists, result first (ASD-STE100).
- The Mac has 24 GB of RAM. Check memory before a heavy job. The key search with 8 jobs is fine.

### 3. State in one page

- The Nikon ZR of the owner runs firmware C 2.00 (USB product ID `0x0458`, decimal 1112; corrected 2026-12-05, this line said `0x045A`, "NIKON DSC ZR"). The service mode works: `0x94FD`/`0xF001` (enter), `0x94FF`/`0xF032` (read, 1 to 1024 bytes), `0x94FD`/`0xF002` (leave). The opcodes are hidden from the operation list but accepted.
- The package uses AES-256-CTR. One key set (32-byte key + 16-byte counter) serves ZR, Zf, Z6III, Z5II, Z50II (statement of a public write-up). The key gives the plain text of ZR 1.10, 1.11 and 2.00 offline.
- The key sits in RAM only during a decryption by the camera, in the reserved shared area (write-up for the Z 6 III). Read R8 confirmed: the normal state holds no key (five search passes, 0 hits).
- **The production ZR uses the `pt1` memory map** of Nikon's board files (confirmed by reads):
  - Linux RAM: bus `0xE08800000` to `0xE15C00000` (212 MiB). The Linux kernel Image starts at bus `0xE08800000` (6,455,296 bytes, plain text). The initial RAM file system blob is at bus `0xE08E56000` (21,261,203 bytes, kept in RAM).
  - Reserved shared area: bus `0xE15C00000` to `0xE16BF0000` (16 MiB). Control block of 32 IPC channels at `+0x0`. Kernel log at `+0x10041`. A fully used pool of 2 MiB at `+0x40000`. 98% unused above.
  - Boot data of the real-time system: bus `0xE02800000`.
  - The RAM image of component C0 (the code with the service handler): bus `0xE16C00000` to `0xE18400000` (decoded in earlier sessions).
- Not located: the table of the service commands (virtual `0x44443f50`). Read B (`0xA04443F50`) and read R4 (`0xE1AE40000`, 32 KiB) found no table. The address rule of C0's code does not hold there.
- Open question that decides the Sony-style route: does firmware 2.00 have a memory-write command? A researcher found `0xF033` absent on the ZR with firmware 1.11.
- Zero freezes in all sessions. Total pieces read on 2026-11-29: 8 + 48 + 24 = 80 pieces.

### 4. Reads done on 2026-11-29

| Read | Bus address | Size | Pieces | Result |
|---|---|---|---|---|
| R4 | `0xe1ae40000` | 32 KiB | 8 | Complete, 9.1 s. **No command table** (99.8% zero, 63 single bits). Prediction refuted. |
| R6a | `0xe15c00000` | 64 KiB | 16 | Complete, 18.4 s. Control block: "MASTER", `Ch00` to `Ch31`, "FIFOLOCK", allocation records of 16 bytes `{u64 length, u64 address}`. |
| R6b | `0xe08800000` | 64 KiB | 16 | Complete, 18.3 s. Header of the arm64 Linux kernel Image. |
| R7 | `0xe02800000` | 64 KiB | 16 | Complete, 18.3 s. Memory-region table; image base `0x40160000` (size `0x597000`); code start `0x40168000`; entry candidate `0x401691d0`. No certain page-table root. |
| R8 | `0xe15c00000` | 16 MiB | 8 of 2 MiB, one pass | Complete, 33.7 s. The baseline. Key search: 0 hits in 5 passes. |
| R9 | `0xe08e28000` | 64 KiB | 16 | Complete, 18.4 s. Plain PEM certificate text. |

Captures (local, not in Git): `captures/svc-table.bin`, `captures/shm-pt1.bin`, `captures/linux-pt1.bin`, `captures/rtos-info.bin`, `captures/shm-normal.bin`, `captures/after-kernel.bin`. Predictions with outcomes: `runs/usb/predictions-r4.json`, `runs/usb/predictions-r6.json`, `runs/usb/predictions-r8.json`. Detail: the last sections of `runs/usb/c0-analysis/REPORT.md`.

### 5. Where things are

| What | Where |
|---|---|
| Camera tools | `runs/usb/read_image.py` (thin entry point to `tools/zr_segment_reader.py`), `tools/zr_usb_live.py`, `tools/usb_service_protocol.py`, `tools/zr_capture_assemble.py`, `tools/zr_keysearch.py` |
| One-pass mode | `--passes 1` on the piece reader and on `zr_usb_live.py read` |
| Capture script for R5 | `runs/usb/r5_capture.sh` (local): waits for the camera (Mac IORegistry only), reads 16 MiB at `0xe15c00000` in one pass, retries only when a program of the Mac holds the camera |
| Baseline | `captures/shm-normal.bin` (sha256 `749f7a5c...`) |
| Keystream | `keys/keystream-15fcd0-1800000.bin` |
| Official file | `firmware/ZR__0200.bin`, 118,069,856 bytes, SHA-256 `3a0fc6a5d1de5db10075e12e9754a83717fb63457897d5c6d1f9a74db4612c50` |
| Kernel log of the camera | `runs/usb/kernel-log-from-shm.txt` (identifiers masked) |
| Nikon GPL source | `refs/nikon-oss/` (package, extracted board files, IPC driver) |
| Research | `docs/community-playbooks-and-zr-options.md`; handoff with addendum: `docs/handoff-antigravity-camera-reads.md` |
| Memory cards | `zr-linux-kernel-log`, `zr-linux-oss-source`, `zr-key-capture-route`, `zr-service-command-table`, `zr-c0-service-handler`, `community-playbooks`, `safety-rules`, `arcane-lantern-method`, `arcane-lantern-test-method` |
| Tests | 136 passed. IP guard clean. |

### 6. Next steps (each needs the approval of the owner)

#### R5: the key capture (ready)

Goal: read the package key while the camera decrypts the official file by itself. The owner has a card reader.

1. The owner puts a **spare** card into the reader. The agent copies `firmware/ZR__0200.bin` to the root of the card and checks the SHA-256. The agent formats nothing without asking.
2. The owner puts the card into the camera (camera off for that), then switches the camera on. The USB cable stays unplugged.
3. The agent starts the wait: `caffeinate -i bash runs/usb/r5_capture.sh` (in the background). It sends nothing until the camera appears on USB.
4. The owner opens **Setup menu → Firmware version** and waits until the camera shows the version or a question. **The owner does not press OK or Yes.**
5. The owner plugs the cable in. The script reads at once: 16 MiB, 8 pieces of 2 MiB, one pass, about 34 s (the first 4 MiB, with the control block and the pool, after about 9 s).
6. When the agent writes "done", the owner presses MENU to leave the screen.
7. Offline: assemble (`tools/zr_capture_assemble.py --label shm-capture --start 0xe15c00000 --length 0x1000000 --output captures/shm-capture.bin --allow-holes`). Then five passes of `tools/zr_keysearch.py scan --dump captures/shm-capture.bin --keystream keys/keystream-15fcd0-1800000.bin --jobs 8 --quiet` (default; `--layouts` all 6; `--conventions be64,be32,le64,le32`; `--conventions be128+1,be64+1,be32+1,le64+1,le32+1`; `--counter-base file`). Then compare with `captures/shm-normal.bin`: bytes that are new during the decryption are the first candidates.
8. Open questions for the owner: may the agent stop the photo-import program of the Mac when it holds the camera? Does the camera leave the dialog when the cable comes in?
9. When the first capture holds no key: a second attempt with the Linux RAM also (`--start 0xe08800000 --length 0xd400000 --segment 0x200000 --passes 1`, 106 pieces, about 7.5 minutes).

#### R10: the initial RAM file system

Bus `0xE08E56000`, 21,261,203 bytes (`--length 0x1447113` rounded up to a multiple of the piece size). It holds the Linux programs in plain text, among them the crypto service `LaSecurity`. First a 64 KiB probe for the file type (gzip or plain cpio).

#### Other open items

- The service command table: a pattern search in the full RAM read R3c, or a page-table walk.
- R1, R2, R3a, R3b, R3c as in `docs/handoff-antigravity-camera-reads.md`.
- The extended key search modes (key alone with an assumed counter; an expanded key schedule) are not built.

### 7. Numbers that matter

- One piece of 4 KiB (two passes): about 1.15 s (session 1.2 s included). One piece of 2 MiB (one pass): about 4.2 s.
- Key search on 16 MiB with 8 jobs: 14.5 s (default), 44.6 s (6 layouts), 64.8 s (4 byte orders), 91.1 s (`+1`), 17.0 s (counter base file).
- The kernel log says: `initrd=0xa08e56000,0x1447113`; Linux maps RAM linear as (bus `- 0xa00000000`) + `0xffff800000000000`.
- The camera was on USB at the save point. No camera tool was running.

### 8. Errors and lessons of the agent (2026-11-29)

- R4: the agent predicted the service command table at bus `0xe1ae43f50`. Wrong. The known-answer test, written before the read, showed it at once. Lesson: write the predictions and a known-answer test before every read.
- The agent told the owner that read B used a wrong address. That was not right. Corrected to the owner and in all records.
- A shell loop in zsh passed two words as one argument. The dry-runs did not run. Nothing was sent. Lesson: write the commands out in full.
- `tar --to-command` does not exist on macOS. The scan of the kernel source used Python `tarfile` in stream mode instead.
- The first test of the one-pass mode expected the wrong bytes (the mock changes its second read call, which is the second chunk with one pass).

### 9. Harness memory of the agent

`nikonzr-project-state.md` holds the same state. `owner-rule-read-only-never-write.md` holds the rules of the owner.

### 10. Commits of this save

- `3bebc70`: one-pass read mode with tests; handoff addendum; owner decisions.
- `4f92bee`, `b8a250a`, `b32ecbb`, `493ec45`, `bee9a40`: results of R4, R6, R7, R8, R9.
- `796423e`: this save point (resume file, STATE.md, handoff card).
- The commit after `796423e` adds this list.

## Original metadata (GSD front matter, kept for reference)

### Part 1: the task (former `PLAN.md`)

```yaml
date: 2026-11-29
type: quick-task
title: "Save point before the compaction: camera reads R4, R6a, R6b, R7, R8, R9 done with no error; baseline clean; R5 (key capture) ready and waiting for the owner"
owner_direction: "Owner on 2026-11-29: 'lets compact before we move on btw'"
autonomous: true
commit: true
requirements: []
```

### Part 2: the result (former `SUMMARY.md`)

```yaml
date: 2026-11-29
type: quick-task
title: "Resume file: reads R4, R6a, R6b, R7, R8, R9 done (no error, no freeze); pt1 memory map confirmed; baseline of the shared area clean; R5 key capture ready"
status: complete
plan: 20261129-save-point-r9
tasks: 1
commits: 796423e (+ the commit that adds this list)
```
