# 2026-12-05-ram-injector-schema2: Summary: RAM-only injector, plan schema 2, sender, camera package at the approval gate

> Converted to a normal note on 2026-12-05. Origin: `.planning/quick/20261205-ram-injector-schema2/`. The original text follows without changes. The metadata of the original file is at the end.

## Part 2: the result (former `SUMMARY.md`)

## Summary: RAM-only injector, plan schema 2, sender, camera package at the approval gate

- **Date:** 2026-12-05
- **Status:** Plan schema 2 is built and tested in the emulator. The sender is built. The camera step is NOT approved and NOT started. Zero camera or USB contact at all times. No firmware file modified. No push.
- **Companion documents:** `docs/ram-injector-review-20261205.md` (review and evidence), `docs/camera-step3-ram-injector.md` (camera package), `docs/ram-injector-c200-plan.md` (design as built), `docs/handoff-ram-injector-qualification.md`.

The emulator has no model of the sensor, the image processor, or the encoder. A pass proves the software path only.

### Done and verified

1. **Review of Step 2, plan schema 1: 9 findings, R1 to R9** (`docs/ram-injector-review-20261205.md` section 2). R1 made schema 1 certain to fail on a camera. Schema 1 wrote through `0x8000_` aliases. `F033` makes no copy for an address that the range selector `0x413852C4` does not call "normal". R7 corrected an old note: the application image has three `msr mair_el1` sites (`0x401605E0`, `0x401609B8`, `0x40160B6C`).
2. **Plan schema 2 (`c200-ram-injector-plan/2`).** 29 writes, 1,628 `F033` packets, 1,659,769 B. Plan SHA-256 `16fe19a8a2b874a21476748f350eab79f96a23fa8db95993af38aa88ad753017`. Every write goes to an identity pool VA. Phase P0 reserves pool pages 128 to 191 first. The 8 padding passes over 49 pages are the last writes. The trigger is two commands: P7 puts the stub into the slot, P8 arms it. The plan carries 5 precondition reads and 21 post-trigger checks. The stub (508 B) counts failed remap pairs at `OG_CTRL + 0x40`.
3. **Sender `tools/zr_usb_send_plan.py`.** Dry-run by default. Stages `preconditions`, `inert`, `trigger`, `post`, `recover`. A live run needs the plan hash and, for a write stage, the phrase `approve ram write <stage> <sha>`. `recover` zeros the control block first. 21 tests against a fake transport.
4. **Remap proof without gdb.** `verify_remap_live` walks the live tables with physical reads. The unit tests execute it against a fake session. `uvx pyflakes` runs before each VM start.
5. **Emulator evidence, 6 lines, all on the same plan files (`ia5` to `ia5c4`).** Every line has a pass:

| Line | Test | Pass in | Key values |
|---|---|---|---|
| 1 | Standalone route: apply, chain, padding, proof | `ia5b`, `ia5c` | proof complete, pool limit 128 |
| 2 | Open-gate clip, deferred chain | `ia5`, `ia5c` | `135,806,464` B, `6060x4040`, active `6048x4032` |
| 3 | Safe-mode plan | `ia5`, `ia5b` | all hook counters 0, stock clip `116,391,424` B |
| 4 | Firmware version page | `ia5b`, `ia5c` | page SHA-256 `6b50b047...f84c4`, equal to D4 |
| 5 | Open-gate plan with the first padding pass | `ia5`, `ia5b` | `135,806,464` B, `6060x4040` |
| 6 | Control block zeroed after the chain | `ia5`, `ia5b`, `ia5c` | stock clip, no fault |

6. **z63patch role checklist** (review section 8). Our 13 hooks cover the record path for a 3:2 clip. Not built: frame-size menu entries, i-menu, AF area and zoom aliasing, live-view framing, playback aspect, and the bit rate for the taller frame.

### Open

1. **Emulator item, cause not confirmed.** With the final tools (proof after the UI flow), lines 3 and 5 stopped in 4 of 4 attempts (`ia5c`, `ia5c2`, `ia5c3`, `ia5c4`) in the menu navigation of the harness, before any recording. The chain was correct each time. The recorded write lists are the same as in the passed runs. The outcome was the same inside each tool layout and changed with the layout (review section 5). In `ia5c4` the load records show no other heavy process on the host and none in the guest. Next emulator task: compare the QTest traces of `ia5b/r03` (pass) and `ia5c4/r01` (stop).
2. **Owner decisions** (section 6 of the camera package): the 5 precondition reads, the `inert` write stage (the first big `F033` on a ZR), the `trigger` write stage, the 21 `post` reads, a test clip, and a 4-byte probe write (recommended first). **Update 2026-12-05:** the owner approved the 5 reads and the probe build. The probe is built as stage `probe`: 4 bytes to `0xA065CFF00` (pool page 191, offset `0xF00`), then the original 4 bytes back, 9 tests. The address is not the free RAM block, because the plan builder records display and capture buffers there.

### Lessons for the emulator runs

- QEMU 10.2.4 stops the VM when a gdb client attaches. A gdb read of a remapped page gets no answer while the VM runs. A new gdb connection breaks the MCU peer. So the proof uses no gdb.
- Code that only the emulator runs needs a fake-session unit test, and `uvx pyflakes` before a VM start. A stale name cost one full session.
- The guest script returns rc 0 even when a line fails. Read each `rNN-receipt.json`.
- `runs/zr_vm_run.sh` (gitignored) refuses a start when one process on the Mac has more than 150 percent CPU. The wrapper and the guest script write a load record every 10 s.
- Do not edit a script while a run is active. Bash reads a script piece by piece.

### Resume order

1. Wait for the owner. Send no command before the approval of the owner for that stage.
2. The probe is built (stage `probe`, see "Open" item 2). Its write needs the approval of the owner. Then each later write stage needs its own approval.
3. Emulator task for later: the cause of the navigation stops with the final tools (review section 5).

### Verification at save time

- Full suite: **285 passed**. `pyflakes`: no undefined name. `ip_guard`: **0** violations on each commit (the pre-commit hook ran). `git diff --check`: clean.
- Earlier work is pushed through `3a41276`. All work of 2026-12-04 and 2026-12-05 is local on `main`: `bb39790`, `738e47d`, `c9d7471`, `2726c45`, `cf83dfb`, and the documents commit after it. Push only when the owner asks.
