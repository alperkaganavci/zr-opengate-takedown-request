# RAM injector review and plan schema 2 (Step 2)

- **Date:** 2026-12-05. The emulator runs were made on 2026-12-04 and 2026-12-05 UTC.
- **Author:** ZCode (executor).
- **Scope:** static review of the Step 2 RAM-only injector, the fixes, and the emulator proof. No camera command. No USB access. No firmware file changed.
- **Result:** the review found 9 defects in the plan, the stub and the documents. All 9 are fixed. In the emulator, lines 1, 2, 4 and 6 pass with the final tools. Lines 3 and 5 pass with the same plan files and the tools before. With the final tools, lines 3 and 5 stopped in 4 of 4 attempts in the menu navigation of the harness, before any recording. The cause is not confirmed (section 5). The camera step is not approved and not started.

The emulator has no model of the sensor, the image processor, or the encoder. A pass proves the software path only.

## 1. Why the plan changed

The first plan (schema 1, 2026-11-30) had one defect that made it certain to fail on a camera. It wrote the stub, the request table and the 11 staging pages through the new `0x80000000` window. The response function of `F033` copies bytes only for an address that the range selector `0x413852C4` calls "normal" (record flags 0 and address below `0xC40000000`, `docs/service-command-table.md` section 6). An address in the `0x8000_` window is not normal. The camera would answer `0x2001`, but no byte would arrive. The trigger would then jump to a page with cold-boot fill.

Schema 2 changes the layout. Every write goes to the identity VA of a reserved pool page. The `0x80000000` window has one job: the CPU fetches the stub from a page that no code used before.

## 2. Findings

| ID | Severity | Defect | Fix |
|---|---|---|---|
| R1 | High | Schema 1 wrote 13 spans through `0x8000_` aliases. `F033` makes no copy for them. | Every write uses an identity pool VA (`0xA0659xxxx`). The builder refuses a write outside the normal range. |
| R2 | High | Only pool page 191 was reserved. The three firmware allocators give the first clear page from page 0 up to the limit (`docs/mmu-allocator-proof.md`). A later allocation could take a page of the plan. | The plan reserves pages 128 to 191 before all other writes. |
| R3 | Medium | The reserve set one bit with a 1-byte write. Byte 23 holds bits 184 to 191. The write clears the other 7 bits. | The reserve writes whole bytes, and only inside the reserved range. |
| R4 | Medium | The write order left the last writes next to the trigger. Their bytes could be dirty in the data cache. | Order: reserve, tables, L1 entry, stub, staging, request table, control block. The padding passes are the last writes. |
| R5 | Medium | The plan assumed that the trigger acts on the command that carries it. The dispatcher loads the slot before the response phase. The trigger acts on the next `0x94FE` command. | Phase P7 puts the stub in the slot. Phase P8 is a separate arming write: one zero byte into the padding pages. |
| R6 | Medium | No read checked the state of the camera before the first write. | The plan carries 5 `preconditions`. The sender stops when one fails. |
| R7 | Low | The plan document said: the application image has no `msr mair`. That is wrong. The image has three sites: `0x401605E0`, `0x401609B8`, `0x40160B6C`. | Document corrected. The stub alias keeps `AttrIndx = 3`. |
| R8 | Low | The stub ignored a failed remap. The firmware remap function `0x413867D8` returns no status. | The stub reads the live tables back for each pair (L1[1], L2, L3). It counts a pair that does not map its staging page at `OG_CTRL + 0x40` (`FAILS`). |
| R9 | Medium | Pool pages are Write-Back memory. An `F033` copy leaves dirty lines in the L1 data cache of the service core. The page-table walker and the other cores read memory. | 8 padding passes over 49 reserved pages, then reads of every inert span. |

## 3. Plan schema 2 as built

| Item | Value |
|---|---|
| Schema | `c200-ram-injector-plan/2` |
| Plan SHA-256 | `16fe19a8a2b874a21476748f350eab79f96a23fa8db95993af38aa88ad753017` |
| Safe-mode plan SHA-256 | `6e653a3155fc9b393571918df291a3379fa0fce5b0542751dda6920bb36d98e6` |
| Writes | 29 |
| `F033` packets | 1,628 (1,024 B maximum each) |
| Total bytes | 1,659,769 |
| Stub | 508 B of code (`patches/c200_opengate/og_remap_stub.S`) |
| Rebuild | The committed sources build the same plan JSON byte for byte |

The hash is the SHA-256 of the canonical JSON of `packets`, `preconditions` and `post_trigger_checks`. An approval binds to one plan hash.

| Phase | Purpose | Address | Writes | Packets | Bytes |
|---|---|---|---|---|---|
| P0 | `mmu-ctx-total-pages` = 128 | `0xA05AD53B0` | 1 | 1 | 4 |
| P0 | `mmu-ctx-reserved-bits` = `0xFF` x 8 | `0xA05AD53C4` | 1 | 1 | 8 |
| P1 | New L2 table for `0x80000000..` | `0xA06590000` | 1 | 4 | 4,096 |
| P2 | New L3 table (entry 0 invalid, entry 1 = stub alias) | `0xA06591000` | 1 | 4 | 4,096 |
| P3 | `L1[2]` points to the new L2 table | `0xA0650C010` | 1 | 1 | 8 |
| P4 | Stub | `0xA06592000` | 1 | 1 | 512 |
| P4 | 11 patched pages | `0xA06593000..0xA0659D000` | 11 | 44 | 45,056 |
| P5 | Request table | `0xA06592400` | 1 | 1 | 280 |
| P6 | Control block | `0xA065CF000` | 1 | 1 | 68 |
| PD | Cache padding, 8 passes over 49 pages | `0xA0659E000..0xA065CE000` | 8 | 1,568 | 1,605,632 |
| P7 | Trigger slot = `0x80001000` | `0xA029DE4F8` | 1 | 1 | 8 |
| P8 | Arming write | `0xA0659E000` | 1 | 1 | 1 |

Pool pages 128 to 191 are reserved. Pages 128 to 190 hold the plan. Page 191 holds the control block. The 5 new L3 tables of the firmware come from pages 17 up, below the limit.

## 4. Cache and trigger model

Facts:

1. The live leaf descriptors use `AttrIndx = 3` (Write-Back), for example `0x60000A065CF74F`.
2. `F033` copies with `memcpy` (`0x4085D15C` calls `0x414888C0`). The copy runs on the core of the service task.
3. The dispatcher path for `0x94FE` is: State 1, data receive, check phase, then the response phase through the slot at record `+0x30`. The slot is loaded when the response phase starts. The stub runs before the `memcpy` of the command that fires it. The stub chains to the stock handler, and the `memcpy` then completes.
4. The stub cleans the staging pages to the point of coherency before the remap. The firmware does the TLB and instruction-cache maintenance.

Consequences:

- The stub page, the two tables and the L1 entry get no clean from the stub. They must be in memory before the trigger. The padding passes cause that (R4, R9).
- A trigger and an arming write are two commands (R5).
- Every `0x94FE` command goes through the slot. In the armed state (P7 written, P8 not sent) the next `0x94FE` command fires the plan.
- A read goes through `0x94FF` (`F032`), not through `0x94FE`. A read does not fire the plan. The control commands go through `0x94FD`. So reads are safe in the armed state, and `post` shows the true state of the slot.
- The `trigger` stage reads the slot first. In the armed state it refuses to write, because the slot is not stock.

The padding argument (my inference, not a measurement): one pass writes 200,704 B of new lines. That is more than three times a 64 KiB 4-way L1 data cache. With a random replacement policy, an old line has a probability of about 0.03 to survive one pass and about `6e-13` to survive 8 passes. The cache geometry of the SoC is not known.

Assumptions that stay open:

1. The service task does not move to another core between the padding and the trigger. If it moved earlier, the old core holds the dirty lines. The sender waits 2 seconds before the first padding pass, so that the other cores get time to evict lines.
2. The emulator has no cache model. Only a camera can show the real behavior.

## 5. Emulator evidence

Lab: `zr-noble` (Lima, 6 CPU, 10 GiB), QEMU 10.2.4. Receipts are in `build/zr-qemu/runs/` (gitignored).

| Line | Test | Result | Run | Key values |
|---|---|---|---|---|
| 1 | Standalone route: apply, chain, first padding pass, remap proof | pass | `ia5c` | chain to `0x4085A670`, arguments and stack restored, proof complete |
| 2 | IA2: open-gate clip on the deferred chain | pass | `ia5`, `ia5c` | `135,806,464` B, `6060x4040`, active `6048x4032` |
| 3 | IA3: safe-mode plan | pass, tools before | `ia5`, `ia5b` | all hook counters 0, stock clip `116,391,424` B, `6060x3410`, active `6048x3402` |
| 4 | IA4: Firmware version page | pass | `ia5b`, `ia5c` | page SHA-256 `6b50b047f749b3f8af6ef66e87f01f19eb4f9b435df302ef0ba1af2d535f84c4`, equal to the D4 image |
| 5 | Open-gate plan with the first padding pass | pass, tools before | `ia5`, `ia5b` | `135,806,464` B, `6060x4040`, active `6048x4032` |
| 6 | Control block zeroed after the chain | pass | `ia5`, `ia5b`, `ia5c` | stock clip, control block all zero, no fault |

Zero faults, zero tripwire hits, zero `Z9_UNKNOWN`, and a clean exFAT check in every passed line.

**State of the evidence.** Lines 1, 2, 4 and 6 passed with the final tools (`ia5c`). Lines 3 and 5 passed in `ia5` and in `ia5b`. The plan JSON did not change after `ia5`, so every run uses the same plan. With the final tools, lines 3 and 5 stopped 4 times each (`ia5c`, `ia5c2`, `ia5c3`, `ia5c4`), before any recording: "Failed reaching Tab 1" at the video-menu tab rail after the switch to movie mode, "MENU did not open", or a timeout at the recording start. In each attempt the chain was correct (0.2 s, return to `0x4085A670`, registers restored), the pool limit was 128 and no fault occurred.

| Tool layout | Runs | Line 2 | Line 3 | Line 5 | Line 6 |
|---|---|---|---|---|---|
| No proof in the deferred flows | `ia5` | pass | pass | pass | pass |
| Proof right after the chain | `ia5b`, `ia5b2` | stop 2 of 2 | pass | pass | pass |
| Proof after the UI flow (final) | `ia5c`, `ia5c2`, `ia5c3`, `ia5c4` | pass | stop 4 of 4 | stop 4 of 4 | pass |

**What the comparison shows.** For line 3, the recorded write lists of the three layouts are identical (same baseline, same 20 writes, same trigger write), and the plan files are the same. The virtual time per host second was in the same range (0.5 to 0.65) in passed and in stopped runs. The outcome was the same inside each layout, and it changed with the layout. So the outcome depends on the timing of the harness flow, not on the plan bytes. The cause is not confirmed. Heavy jobs of other apps were on the Mac during `ia5c2` (`ffmpeg` with 6 to 7 cores, a file search with 5 cores). In `ia5c4`, the load records (one every 10 s) show no other heavy process on the host and none in the guest. So host load alone is not the cause. A burst between two samples is not excluded. A stale video-menu tab highlight was seen before, on plan schema 1.

**Next emulator task.** Find the cause. Compare the QTest traces of `ia5b/r03` (pass) and `ia5c4/r01` (stop) for line 3, from the trigger to the first menu key after the switch to movie mode.

`runs/zr_vm_run.sh` (local, gitignored) refuses a start when one process on the Mac has more than 150 percent CPU. The wrapper and `runs/zr_guest_run.sh` write a load record every 10 s: `build/zr-qemu/runs/<run>-hostcpu.log` on the host and `<run>/guest-load.log` in the guest. Do not edit a script while a run is active. Bash reads a script piece by piece.

The remap proof in every passed line reads: 5 split blocks with their L3 tables at pool pages `0xA06521000` to `0xA06525000` (below the limit 128), 11 of 11 hook pages that map their staging page, 20 of 20 checks through a walk of the live tables (13 hooks, the cave, 6 stock pages), `DONE` set, `CALLS = 1`, `FAILS = 0`, pool limit 128, 22 used pages below the limit, reserve `0xFF` in all 8 bytes, trigger slot `0x4085A670`.

The open-gate clip equals the IA2 result on schema 1 and the B6.3 result with bundle injection. In the open-gate runs the hook counters increase: `t5` 6, `cc` about 1,100 to 1,200, `inner` about 70 to 80, `plan` about 1,200 to 1,300, `ce` about 1,800 to 1,900, `nrmt` about 30, `crop` about 30, `nctg` 1, `proxy_main` 1, `cap` 1. `cluster_d` stays at 0 in the emulator (it was also 0 in the earlier runs).

The run list (local file `runs/ia5.runlist`, `runs/` is gitignored):

```
@RAM_INJECT@ --plan-dir @WORK@/ram-injector --bundle @WORK@/og-bundle/patch_bundle.json --rom-profile ui --settle-seconds 20 --apply-padding
--ram-injector-plan @WORK@/ram-injector --bundle @WORK@/og-bundle/patch_bundle.json --apply-via-qtest --defer-chain --flow upstream --selector-half --lifecycle @WORK@/c200_lifecycle_points.json
--ram-injector-plan @WORK@/ram-injector-safe --bundle @WORK@/og-bundle/patch_bundle.json --apply-via-qtest --defer-chain --flow upstream --selector-half --lifecycle @WORK@/c200_lifecycle_points.json
@MCU_PEER@ --mode firmware-version --rom-profile ui --keys auto --ram-injector-plan @WORK@/ram-injector --bundle @WORK@/og-bundle/patch_bundle.json --apply-via-qtest --defer-chain --virtual-pulse-clock --max-peer-seconds 240
--ram-injector-plan @WORK@/ram-injector --bundle @WORK@/og-bundle/patch_bundle.json --apply-via-qtest --apply-padding --defer-chain --flow upstream --selector-half --lifecycle @WORK@/c200_lifecycle_points.json
--ram-injector-plan @WORK@/ram-injector --bundle @WORK@/og-bundle/patch_bundle.json --apply-via-qtest --defer-chain --drop-ctrl-after-chain --flow upstream --selector-half --lifecycle @WORK@/c200_lifecycle_points.json
```

The emulator has no model of the sensor, the image processor, or the encoder. A pass proves the software path only.

## 6. Tool defects found by the runs

| ID | Symptom | Cause | Fix |
|---|---|---|---|
| D1 | "firmware is not progressing after the stub chain". VM status `paused`, virtual clock frozen. | QEMU 10.2.4 stops the VM when a gdb client attaches (`gdbstub/system.c`, `CHR_EVENT_OPENED` calls `vm_stop`). The standalone route attached a new client and nothing resumed the VM. | The remap proof uses no gdb. |
| D2 | `gdb rsp timeout on 'm40f30b88,4'`. | A gdb read of a remapped code page gets no answer while the VM runs. | Same fix. The proof walks the tables with physical reads. |
| D3 | The deferred flows (IA2 to IA4) ended with `remap: {"deferred": true}`. No proof after the chain. | The code returned before the proof. | Both deferred flows call `verify_remap_live` after the UI flow. |
| D4 | `RAM-injector P6 reserve missing` on the IA4 line. | `tools/zr_mcu_peer.py` checked the schema 1 reserve (limit 191). | `reserve_problem(ctx, limit_page)`, shared with the proof. |
| D5 | `NameError` in the proof. Four lines failed. | My refactor left a stale name. The unit tests did not execute the proof. | The unit tests now execute the proof against a fake session (6 tests). `uvx pyflakes` runs before each VM start. |
| D6 | "Could not restore menu tab focus". The keys did not reach the menu after the chain. | My proof opened a new gdb connection. The MCU peer of the UI flows holds the old connection. | The proof uses no gdb and does not stop the VM. |
| D7 | UI flow stops before any recording: "Failed reaching Tab 1", "MENU did not open", recording start timeout. A correct chain each time. | Not confirmed. The outcome is the same inside one tool layout and changes with the layout (section 5). Heavy jobs of other apps were on the Mac in `ia5c2`, but not in the load records of `ia5c4`. | Cause open. Load records in the wrapper and in the guest script. Start gate at 150 percent CPU on one process. |

My errors were D5 and D6. Each cost one emulator session of about 17 minutes.

## 7. Residual risk for the camera

1. Nobody tested `F033` on the ZR. The wire form is on paper (`docs/service-dispatcher.md`). The first write is a step into the unknown.
2. The cache model is an inference (section 4).
3. The remap function returns no status. `FAILS` can show a partial state: some pages remapped, some not. The pages that did not remap stay stock. `recover` makes every hook inert.
4. The reserve leaves the firmware 106 free pool pages in place of 175. A power off clears the reserve.
5. The session has 1,628 write packets and about 790 read commands. The duration on the real USB link is not known.
6. Standby and wake in the session are not tested. Rule: no standby during the session. Power the camera off at the end.
7. The sensor, the image processor and the encoder are unknown on the real camera.
8. In the emulator, the safe-mode line and the padding line stopped in 8 of 8 attempts with the final tools, at the switch to movie mode or at the next menu open (section 5). The cause is not confirmed. If the camera does not react to keys after the trigger: send no command. Power the camera off. A RAM-only change does not survive a power cycle.

**State after the camera session of 2026-12-05** (`docs/camera-step3-ram-injector.md`, section 8):

- Item 1 is closed: `F033` works on the ZR (probe and 1,626 packets of the plan).
- Item 2 is closed for the trigger: the stub ran on the real SoC and the remap was complete.
- Item 5 is measured: the `inert` stage took under 30 seconds.
- Item 8 became real on the camera, in a stronger form: the camera froze with a black screen at the switch to video mode. The hooks `t5`, `cc`, `plan` and `ce` ran 441 times before the freeze. The recording-path hooks did not run. New finding D8: the hooks change the frame size for the live view too, and the live view is not adapted to 3:2. The emulator has no real live view.
- Items 3, 6 and 7 stay open.

## 8. Role checklist against z63patch

Source for the Z6III column: RdWing/z63patch, commit `a9a5c1eae5505d683328362c68f82bf718238efa`, as reported by its source and documents. I did not run its code. Nothing of it is copied into this repository (AGPL-3.0).

| Role (z63patch part) | z63patch on the Z6III | Ours on the ZR C 2.00 | State |
|---|---|---|---|
| Geometry records, size-function value sites, classifier call sites (10a) | 50 records: sensor record rows and size classes | `table5_nraw_r3d`, `cluster_c_select`, `cluster_c_374`, `cluster_c_fallback`, `inner_6060x3410`, `plan_6064x3432`, `cluster_e_6064x3432`, `cluster_d_ret` | Covered for R3D NE and N-RAW at 30p and below. |
| Budget cap and rate row (10a) | sites `nraw_budget`, `nraw_copy` | `engine152c_cap_clamp` (one clamp site) | Partly covered. |
| Container sites, NCTG and proxy descriptors, crop tag, proxy SPS (10b) | 7 records | `nrmt_6060x3410`, `crop_6048x3402`, `nctg_height_3402`, `proxy_main_6048x3402` | Covered for the R3D and proxy files of the emulator. |
| Frame-size page entries `[FX 3:2]` (ENT) | 10 records: page, list, selection, save | none | Gap. Our mode is on when the plan is armed. The menu shows the stock frame size. |
| i-menu (10) | 13 records | none | Gap. |
| AF area alias, AF area, zoom, display, live-view post (10c) | 48 records | none | Gap. AF area, zoom display and live-view framing are not adapted to 3:2. |
| Playback (10d) | 24 records | none | Gap (inference: playback can show a wrong frame for a 3:2 clip). |
| N-RAW High quality 2.5 bits per pixel in 6K open gate | yes | none | Gap. We use the stock rate for a frame that is 18 percent taller. |
| Plan latch ("THE RULE"): readers decide from the plan latch | yes | Our hooks match values (`6060x3410` to `6060x4040`) and test the control block magic | Different design. Not a gap for the emulator. |

Conclusion: our 13 hooks cover the record path that makes a 3:2 clip. The owner-visible roles (menu, i-menu, AF, zoom, playback, bit rate) are not built. A Z6III-to-ZR function map needs the Z6III C 2.01 MAIN image. That needs a download and a separate "go decrypt" of the owner.

## 9. Next step

The camera step waits for the approval of the owner. The package is in `docs/camera-step3-ram-injector.md`.
