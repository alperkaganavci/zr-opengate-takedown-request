# Handoff: RAM-Only Injector, Plan Schema 2 (IA5)

- **Date:** 2026-12-05
- **Status:** Plan schema 2 is built and reviewed. Emulator lines 1, 2, 4 and 6 pass with the final tools. Lines 3 and 5 pass with the same plan files and the tools before. With the final tools, they stopped in 4 of 4 attempts in the menu navigation of the harness. The cause is not confirmed (see below). The camera step is NOT approved and NOT started. The package for the owner is `docs/camera-step3-ram-injector.md`.
- **Safety:** no camera command was sent. No USB cable was opened. No firmware file changed. Nothing is flashed, ever. Each camera read and each RAM write stage needs its own explicit approval of the owner (`safety-rules.md` rules 7 and 8).

The emulator has no model of the sensor, the image processor, or the encoder. A pass proves the software path only.

## Read this first

1. `docs/ram-injector-review-20261205.md`: the review (findings R1 to R9), the tool defects, the residual risk, and the role checklist against z63patch.
2. `docs/camera-step3-ram-injector.md`: the stages, the commands, the stop rules, and the decisions for the owner.
3. `docs/ram-injector-c200-plan.md`: the design as built.

## What is proven (emulator, plan schema 2, plan SHA-256 `16fe19a8...017`)

| Line | Test | Result | Run | Key values |
|---|---|---|---|---|
| 1 | Standalone route: apply, chain, padding, remap proof | pass | `ia5b`, `ia5c` | proof complete, pool limit 128 |
| 2 | IA2: open-gate clip, deferred chain | pass | `ia5`, `ia5c` | `135,806,464` B, `6060x4040`, active `6048x4032` |
| 3 | IA3: safe-mode plan | pass, tools before | `ia5`, `ia5b` | all hook counters 0, stock clip |
| 4 | IA4: Firmware version page | pass | `ia5b`, `ia5c` | page image equal to D4, update tripwires 0 hits |
| 5 | Open-gate plan with the first padding pass | pass, tools before | `ia5`, `ia5b` | `135,806,464` B, `6060x4040`, active `6048x4032` |
| 6 | Control block zeroed after the chain | pass | `ia5`, `ia5b`, `ia5c` | stock clip, no fault |

**Open emulator item.** Lines 3 and 5 do not pass with the final tools. 4 of 4 attempts stopped in the menu navigation of the harness, before any recording (`ia5c`, `ia5c2`, `ia5c3`, `ia5c4`). In `ia5c4` the load records show no other heavy process. The two lines passed with the tools before (`ia5`, `ia5b`) on the same plan files. The outcome depends on the timing of the harness flow, not on the plan bytes. The cause is not confirmed (review section 5). Next emulator task: compare the QTest traces of `ia5b/r03` (pass) and `ia5c4/r01` (stop).

Every passed line has the remap proof (`verify_remap_live`: the standalone route after the chain, the deferred flows after the UI flow): 5 split blocks with their L3 tables at pool pages `0xA06521000` to `0xA06525000`, 11 hook pages that map their staging page, 20 checks through a walk of the live tables, `DONE` set, `FAILS = 0`, the reserve intact, the stock value in the trigger slot.

## Design as built (schema 2)

1. **Every write uses an identity pool VA.** `F033` copies only for a "normal" address (selector `0x413852C4`: flags 0 and address below `0xC40000000`). The `0x8000_` window is not normal. Schema 1 wrote through that window and would have failed on a camera (R1).
2. **Pool pages 128 to 191 are reserved first** (P0: limit 128, bitmap bytes 16 to 23 = `0xFF`). The firmware takes its new L3 tables from page 17 up, below the limit (R2, R3).
3. **Order:** reserve, tables, `L1[2]`, stub, staging, request table, control block, padding, trigger, arming write (R4).
4. **The stub is written through its pool VA and fetched through the read-only alias `0x80001000`.** New L3 entry 0 is invalid. Writable pages are execute-never at EL1 in a two-range regime, so no writable alias of the stub exists.
5. **The trigger is two commands.** The dispatcher loads the slot before the response phase. P7 puts the stub in the slot. P8 (one zero byte into the padding pages) fires it (R5).
6. **Reads do not fire the plan.** A read uses `0x94FF`, control uses `0x94FD`. Only a write uses `0x94FE`.
7. **The stub masks IRQs**, saves `x0..x7`, `x19..x30`, DAIF on a `0xB0` frame, and counts failed remap pairs at `OG_CTRL + 0x40` after a read-back of the live tables (R8).
8. **Padding passes** (8 over 49 reserved pages) are the last writes before the trigger. Pool pages are Write-Back memory (R9). The cache argument is an inference. The emulator has no cache model.
9. **`AttrIndx = 3` for the stub alias.** The image has three `msr mair_el1` sites (`0x401605E0`, `0x401609B8`, `0x40160B6C`). The old note "no `msr mair` in the image" was wrong (R7). Index 4 prefetch-aborted in QEMU. The cause is not known.

## The sender tool

`tools/zr_usb_send_plan.py`, dry-run by default, 21 tests against a fake transport. Stages: `preconditions` (5 reads), `inert` (1,626 writes, 508 reads, a 2 s wait before the padding), `trigger` (256 reads, 2 writes), `post` (21 reads), `recover` (control block to zero first, then the stock handler in the slot). A live run needs `--approve-plan-sha256` and the phrase `approve ram write <stage> <sha>` for each write stage. `tools/usb_service_protocol.py` stays default-deny.

## Emulator facts (each cost one session)

- QEMU 10.2.4 stops the VM when a gdb client attaches (`gdbstub/system.c`, `CHR_EVENT_OPENED` calls `vm_stop`).
- A gdb read of a remapped code page gets no answer while the VM runs (`gdb rsp timeout`).
- A new gdb connection after the chain breaks the MCU peer of the UI flows: the keys no longer reach the menu.
- So the remap proof uses no gdb and does not stop the VM. It walks the tables with physical (QTest) reads.
- The deferred flows now run the proof too, after the UI flow (before, `remap` stayed `{"deferred": true}`).
- `tools/zr_mcu_peer.py` checks the schema 2 reserve through `reserve_problem(ctx, limit_page)`.
- Code that only the emulator runs must have a fake-session unit test. Run `uvx pyflakes tools/*.py` before a VM start. A stale name cost one full run.
- The UI flows of the harness stop before any recording in some tool layouts: "Failed reaching Tab 1", "MENU did not open", recording start timeout. The chain was correct each time, and the plan bytes were the same. The outcome was the same inside each layout (review section 5). The cause is not confirmed. Heavy jobs of other apps were on the Mac in `ia5c2` (`ffmpeg` with 6 to 7 cores, a file search with 5 cores). I did not start these jobs and did not stop them.
- `runs/zr_vm_run.sh` (local, gitignored) refuses a start when one process on the Mac has more than 150 percent CPU. Before a run, look at `ps -Ao pcpu=,comm= | sort -rn | head -3`, not only at memory. The wrapper and the guest script write a load record every 10 s. Read the records before a stop is called a tool defect.
- Do not edit `runs/zr_vm_run.sh` or `runs/zr_guest_run.sh` while a run is active. Bash reads a script piece by piece. One run (`ia5c3`) ended with rc 127 after the guest run, because of such an edit.

## Lessons that stay true (from IA1 to IA4)

- Breakpoint inserts on remapped pages hang this QEMU build. Filter them (`RAM_INJECTOR_TOUCHED_L2`). The `OG_CTRL` hit counters replace those observers. Never patch `peer.arm` wholesale.
- Hijack an idle CPU (`0x40189A94`), never single-step an idle CPU (a masked `wfi` never completes), and leave boot observers disarmed after the chain.
- The chain timing rule is mandatory: apply the inert plan early, arm the trigger last at a visible idle UI. This is also the camera order (stage `inert`, then stage `trigger`).
- GDB RSP `P`/`p` register values are raw little-endian bytes. x0..x30 = 0..30, SP = 31, PC = 32.

## Suggested order when resuming

1. Wait for the owner. The decisions are in section 6 of `docs/camera-step3-ram-injector.md` (5 precondition reads, the probe write, the `inert` write, the `trigger` write, the `post` reads, a test clip).
2. Do not send any command before the approval of the owner for that stage.
3. My recommendation to the owner: make the probe first. It separates "does `F033` work on the ZR" from "does the plan work". **Update 2026-12-05:** the probe is built as stage `probe` of the sender (section 2.1 of the camera package). It writes 4 bytes to `0xA065CFF00` (pool page 191) and puts the original 4 bytes back. 9 tests against the false camera model. The owner approved the build. The probe write itself needs its own approval.
4. Emulator task for later: find the cause of the navigation stops with the final tools (review section 5). In my opinion it does not block the decisions in item 1: the plan bytes are the same, and every behavior has a pass. The owner decides.
5. Open roles for later: menu entries, i-menu, AF and zoom aliasing, playback, bit rate (review section 8). A function map from the Z6III needs the Z6III image, a download and a "go decrypt" of the owner.

## Commit state

- Earlier work is pushed through `3a41276`. The schema 2 work, the sender and the documents are local commits on `main` (`bb39790`, `738e47d`, `c9d7471`, `2726c45`, `cf83dfb`, and the documents commit after it). No push was made.
- Receipts and plans are gitignored (`build/`, `runs/`). The plan is rebuilt with the command in `docs/camera-step3-ram-injector.md` section 3.1. The result must be the plan hash above.

## History (schema 1, 2026-11-30 to 2026-12-01, superseded)

IA1 to IA4 passed on plan schema 1 (20 writes, 59 packets, stub 404 B, reserve of page 191 only). The review on 2026-12-04 found the defects R1 to R9 in that plan. Its receipts stay in `build/zr-qemu/runs/ia1`, `ia2`, `ia3`, `ia4`. Two facts from that time remain valid: the conditional `RIGHT`/`LEFT` rail-focus recovery for the stale video-menu tab highlight, and the exact-image proof for the Firmware version page (SHA-256 `6b50b047f749b3f8af6ef66e87f01f19eb4f9b435df302ef0ba1af2d535f84c4`).
