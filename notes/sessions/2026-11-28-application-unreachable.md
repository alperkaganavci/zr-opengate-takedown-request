# 2026-11-28-application-unreachable: Candidate read F withdrawn; the application is in the flash window and no memory read reaches it; the package key is the only technical route

> Converted to a normal note on 2026-12-05. Origin: `.planning/quick/20261128-application-unreachable/`. The original text follows without changes. The metadata of the original file is at the end.

| | |
|---|---|
| Direction of the owner | Owner on 2026-11-28 after the context compaction: 'continue'. No approval for a camera command. |
| Date | 2026-11-28 |
| Status | complete |
| Commits | see section 6 |

## Part 1: the task (former `PLAN.md`)

## Quick Task 2026-11-28: application unreachable by camera reads

### Objective

Check candidate read F before the owner approves it, and find the next route to the plaintext application.

### Tasks

1. Check the mapping of read F against the captures and the public emulator model.
2. Decode the remaining parts of the read command and the memory class functions of C0.
3. Search C0 and the security window for crypto code and key material.
4. Test a method that needs no key and no camera (zero fill of one version against code of another).
5. Save the state: local report, fact cards, handoff, this summary, STATE.md.

### Result

See `SUMMARY.md` in this directory.

## Part 2: the result (former `SUMMARY.md`)

## Quick Task Summary: application unreachable by camera reads (2026-11-28, after the context compaction)

**Status: complete.** This is the resume file. Read `.claude/memory/handoff.md` first, then this file, then `.planning/quick/20261128-camera-read-session/SUMMARY.md` for the camera session.

### 1. Instruction of the owner

The owner wrote "continue" after the context compaction. That was not an approval for a camera command. The agent sent **zero** commands to the camera in this session. The agent saw that the camera is on USB from the device list of the Mac only.

### 2. Results that stand

1. **Candidate read F is withdrawn.** The first 1,440,864 bytes of C0 are not in the work memory. Read E of the last session showed never-written memory below bus `0xe16c00000` (pattern of `0xff` with fixed one-bit drops). The read was useless. It was not dangerous: it is the same memory as read E. Do not propose it again.
2. **The read command has two send paths, and both are processor copies.** Producer at C0 2.00 offset `0x7bcac4`. For an address in the work memory, a stream sender copies from the address into the PTP data buffer. For all other addresses, the producer copies into a 4 KiB stack buffer. The earlier offsets in the local report were wrong and are corrected.
3. **The C0 image in the work memory has two gaps.** File `0x8a8000` to `0xc00000` and file `0x133f000` to `0x1400000` of the step 6 read are never written. In the packages, 1.10, 1.11 and 2.00 are byte-identical exactly there. Inference: these version-independent blocks run from the flash window. The decoded C0 files are valid code only outside these ranges.
4. **The application runs from the flash window.** The public machine model of the emulator project (`refs/zr-qemu/qemu/nikon-z9-lab.c`) has a 128 MiB image memory at `0x40000000` and the CPU reset vector at `0x40160000`. The read gate denies `0x40000000` to `0x47FFFFFF` (Rule 3 up to `0x48000000`, Rule 4 end `>= 0x46480000`): the 128 MiB flash window. **No memory read reaches the application code.**
5. **No crypto in the readable part of C0.** No AES, SHA, SM3, PMULL or CRC32 instruction; no AES, MD5, SHA or CRC32 table; three versions; the test with a planted positive passes.
6. **No key in the security window.** Read D has an entropy of 4.9 to 5.9 bits per 256-byte block, no probable-prime window at an aligned offset, and no random-looking block.
7. **The zero-fill method gives little.** The XOR of two packages is the XOR of the plaintexts. Where one version has zero fill and another has code, the XOR is the code. Result: about 25 KiB of application code at file `0x537ab70` to `0x5abd870`. It is either code new in 2.00 or code removed in 2.00.
8. **Consequence:** the 48-byte key material is the only technical route to the plaintext application. The other route is the community.

### 3. Errors of the agent, corrected in this session

- The local report had two wrong offsets for the read command (producer and predicate). Corrected.
- The agent told the owner in the middle of the session that the `0xe_` path lets the USB unit take the bytes without the processor. That was wrong. Both paths are processor copies. The agent corrected it in the same session.
- A first count of "54 KiB of code of 1.11" was a false result on 16-bit data tables. Corrected within minutes to about 25 KiB.
- The statement "C0 and the application hold the same bytes" is now limited to what is proven: the two files change at the same places, and two functions are byte-identical.

### 4. Where things are

- On GitHub (branch `main`, private repository): planning, memory cards, a new fact card `zr-application-in-flash-window`.
- Local only, ignored by Git: `runs/usb/c0-analysis/` with the updated `REPORT.md` and the new scripts `disasm.py`, `findconst.py`, `memviews.py`, `memgaps.py`, `samemap.py`, `cryptoscan.py`, `cryptolike.py`, `zerofill.py`, `zerofill_verify.py`, `zerofill_calibrate.py` and the result `zerofill-runs.json`.
- Nothing new in `captures/` (862 files, unchanged). Nothing new in `payloads/` or `keys/`.
- Camera: on USB at the end of the session; no command was sent.

### 5. Open items and next steps

Each command to the camera needs the explicit approval of the owner for that command.

1. **Community route (the main route).** The maintainers of `Fenestra` and `zr-qemu` have the 48-byte key material or decrypted `MAIN` files. The issue comment is posted; the Discord draft is ready in `drafts/wonderlantern-discord-message.md`; the owner sends it.
2. **Optional camera reads** (low probability of success; commands in the local report):
   - R1: sparse scan of the work memory above bus `0xe2a874400` (344 samples of 1 KiB). Nobody scanned this part.
   - R2: run-time region 9 through `0xe_` (32 segments of 4 KiB). The settings block. Sensitive data stays local.
   - R3: full work-memory dump (688 segments of 256 KiB, about 23 minutes, 657 MB) for a search of the 48-byte key material.
3. **Phase 3 (GSD) is blocked.** Phase 3 needs the plaintext C 2.00 `MAIN`. A camera read cannot get it. Re-plan Phase 3 around the key.
4. **Hardware read of the flash chip.** Possible in theory. Out of scope until the owner asks for it.

### 6. Commit list of this save

See `git log` from `740e20e` on.

## Original metadata (GSD front matter, kept for reference)

### Part 1: the task (former `PLAN.md`)

```yaml
date: 2026-11-28
type: quick-task
title: "Candidate read F withdrawn; the application is in the flash window and no memory read reaches it; the package key is the only technical route"
owner_direction: "Owner on 2026-11-28 after the context compaction: 'continue'. No approval for a camera command."
autonomous: true
commit: true
requirements: []
```

### Part 2: the result (former `SUMMARY.md`)

```yaml
date: 2026-11-28
type: quick-task
title: "Read F withdrawn; the application is in the flash window and no memory read reaches it; the package key is the only technical route"
status: complete
plan: 20261128-application-unreachable
tasks: 1
commits: see section 6
```
