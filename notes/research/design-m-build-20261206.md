# Design M: the sensor-mode record and the plan block as hook sites; build, tests and emulator TH21 (2026-12-06)

Date: 2026-12-06. Build and tests 06:08 to 06:52 UTC; emulator session TH21 06:48:28 to 07:00:29 UTC; results read 07:00 to 07:10 UTC. Executor: ZCode. Offline: code, tests and one VM session. No camera command.
Code: `patches/c200_opengate/og_hooks.S`, `tools/zr_opengate_patch.py`, `tools/zr_ram_injector.py`, `tools/zr_usb_send_plan.py`, `tools/zr_b5_live_hooks.py`, `tools/zr_usb_session.py` (commit `084ab93`).
Sources: `zr-geometry-source-20261206.md` (the selector, the records, the plan function), `z63patch-open-gate-roles-20261206.md` (the model).

Question: the camera freezes at the switch to video mode with all 13 hook sites, and each group alone stops the video start (`emulator-mask-matrix-20261206.md`, camera rounds C1 to C4). The clusters and the plan then say 4040 rows, but the sensor-mode record still has the readout of 3402 rows. Does a full-height sensor-mode record and the photo front-end block make the 3:2 video live view start?

## Result in one paragraph

Design M is built, unit-tested (390 tests pass) and has 4 plans. **The emulator gives no result for design M.** With the new group `mode` on, the firmware of the emulator does not start the video live view. It calls a stock function that starts a hardware unit, and that function writes the start register `0x1D802108`. The emulator has no model for this register, so it stops with `Z9_UNKNOWN`. The 3 new sites do run: the counter `mode` shows 21 hits in each run with the group on. The control run `m-old13` (the 13 sites of 2026-12-05 in the new cave) passes as before: 6060 x 4040, 40 jobs, 0 rejects, an R3D clip of 135806464 bytes. So the new cave and the 80 B control block do not break the 13 sites, and the stop comes with the `mode` group. Only the camera can tell if design M starts the 3:2 video live view.

## 1. What design M is

The 13 hook sites of 2026-12-05 stay on bits 0..12. Three sites come on bits 13..15:

| Bit | Name | Address | Stock instruction | Change when the bit is set |
| --- | --- | --- | --- | --- |
| 13 | `mode_exit_table` | `0x41260134` | `ret` | The result of the selector `0x41260060` changes from the 6K movie record `0xA029CC448` (6048 x 3402 from row 14, 4126 lines) to the full-height record `0xA029CBE68` (6048 x 4032 from row 4, 5150 lines). |
| 14 | `mode_exit_common` | `0x41260350` | `mov x0, x8` | The same, at the common exit of the selector. |
| 15 | `plan_block_photo` | `0x4125D988` | `mov x10, #0xa488` | The 6K path of the plan function `0x4125D8F0` loads the photo front-end block `0xA029CA468` in place of the movie block `0xA029CA488`. |

Only 2 exits of the selector can give the 6K movie record (`zr-geometry-source-20261206.md`, section 2). The hook compares the record pointer at each exit, so all other records stay stock.

Groups of the mask text: `mode` = bits 13 and 14 (one hit counter). `plan_block` = bit 15.

## 2. The control block is 80 B now

| Offset | Content |
| --- | --- |
| `+0x00`, `+0x04` | magic `0x4F473332` and its inverse |
| `+0x08` | `safe_mode` |
| `+0x0C` to `+0x34` | the 11 hit counters of the 13 sites (as before) |
| `+0x38`, `+0x3C`, `+0x40` | DONE, CALLS, FAILS of the remap stub |
| `+0x44` | `hook_enable`, 16 bits (`0xFFFF` = all sites) |
| `+0x48` | `hit_counter_mode` (new) |
| `+0x4C` | `hit_counter_plan_block` (new) |

The single source of the layout is `CTRL_COUNTERS` in `tools/zr_opengate_patch.py`. The sender decodes a short block (72 B or less) and reports `None` for the 2 new counters. The cave is 1720 B. `build/og-bundle` is the new bundle; the bundle of the 13 sites is in `build/og-bundle-13sites-20261205`.

## 3. The fault that the Unicorn tests found

My first version moved the resume address of the old `plan` hook from `0x4125D988` to `0x4125D98C`, because the new block hook sits at `0x4125D988`. With the mask at 0, the `plan` hook then skipped the stock instruction `mov x10, #0xa488`. The plan output had the wrong block pointer (`0xA02997140` in place of `0xA029CA488`). Correction: the `plan` hook keeps its resume address `0x4125D988`. The block hook does the stock instruction and resumes at `0x4125D98C`. The per-site mask test over 16 sites and the stock-layout assertion cover this now.

## 4. Plans

Folder `build/ram-injector-mask-` + name. The hash is the field `plan_sha256` of `plan.json`.

| Plan | Mask text | Mask | SHA-256 | Role |
| --- | --- | --- | --- | --- |
| `m-all` | `all` | `0xFFFF` | `9000c0a570fda7fbab3a08fcabd9298b6fb81a657370710e057f47a505a400f3` | M1: the full design M |
| `m-noblock` | `all,!plan_block` | `0x7FFF` | `637c81ccfdf71465460449c05db51b957edaefe162862e1836d46a96193deacb` | M2: without the photo block |
| `m-mode` | `mode` | `0x6000` | `f0c7f0a9e9b6f0e76adcf1edf5038fa2520735d81b91adf67f8073f8103a0e65` | M3: the record alone |
| `m-old13` | `0x1fff` | `0x1FFF` | `c2ef6019e41c9e6fe50dd91d98029f98f83c40a5a67281231c4b309e07f69e72` | control for the emulator |

Builder: `tools/zr_ram_injector.py --hook-mask "..."` with the receipt of 2026-11-30, the new bundle and the remap stub. The dry run of `tools/zr_usb_send_plan.py --stage all` passes for the 4 plans. Each plan stages 13 page copies, with the page `0x41260000` of the selector.

## 5. Emulator TH21

One VM session (`runs/zr_vm_run.sh th21 runs/th21.runlist`), 4 lines, hooks active from the start as in TH20 (deferred chain, photo mode, selector 3:2, video menu, video live view, record 1.5 s). Receipts in `build/zr-qemu/runs/th21/` (local, gitignored).

| Run | Plan (mask) | Passed | Last phase | Stream receiver | RAW transport (source) | Encoder jobs / rejects | Counters at the end |
| --- | --- | --- | --- | --- | --- | --- | --- |
| r01 | `m-all` (`0xFFFF`) | no | `menu_configured` | 6064 x 1140, 7 jobs, 0 rejects | 6064 x 1140 (6064 x 4040 submitted) | 7 / 0 | t5 3, cc 13, plan 10, ce 17, **mode 21, plan_block 10** |
| r02 | `m-mode` (`0x6000`) | no | `menu_configured` | 6064 x 1140, 7 jobs, 0 rejects | 6064 x 1140 (6064 x 3432 submitted) | 7 / 0 | **mode 21**, all others 0 |
| r03 | `m-noblock` (`0x7FFF`) | no | `menu_configured` | 6064 x 1140, 7 jobs, 0 rejects | 6064 x 1140 (6064 x 4040 submitted) | 7 / 0 | t5 3, cc 13, plan 10, ce 17, **mode 21**, plan_block 0 |
| r04 | `m-old13` (`0x1FFF`) | **yes** | `rec_started` | 6060 x 4040, 40 jobs, 0 rejects | 6060 x 4040 (6064 x 4040, crop x 2) | 40 / 0 | t5 6, cc 1198, inner 78, plan 1311, ce 1931, nrmt 31, crop 31, nctg 1, proxy_main 1, cap 1, mode 0, plan_block 0 |

The 3 failing runs:

- Error: `RuntimeError('Z9_UNKNOWN encountered in MCU peer loop')` after 172 to 175 host seconds. The reject line is `Z9_UNKNOWN cpu=2 pc=0x40e2ece0 write addr=0x1d802108 size=4 value=0x1`.
- All hits of `mode` come after the phase `menu_configured`. So the firmware asks for the sensor-mode record 21 times when it starts the video live view.
- The live view frames stop at once: the RAW frame count stays at 38 (r01), 36 (r02) and 39 (r03) during the wait of about 30 seconds. The observer point `video_started_cb` has no hit. The passing run has 1 hit.
- CPU 2 stops at `pc 0x40E2ECE4` with `lr 0x40E0AC84`.

The 2 `ZR_DSI_UNDERFLOW` lines also occur in the passing run.

### The stop path in the stock code

- `0x40E2ECC0` (leaf function): it writes `1` to `table[obj[4]] + obj[8] * 0x80 + 0x108`, with `table = 0xA02F34990` (RAM, made at run time) and `obj = unit[0x38]`. The write goes to `0x1D802108`. The shape is the start register of a register-sequence unit.
- `0x40E0AC28(unit, block)` calls it last (call at `0x40E0AC80`). Before that it calls `0x40E2EA48`, `0x40E2EBA0`, `0x40E2EB78`, `0x40E2EC40` and `0x40F40C1C`. After that it calls `0x40F40CB8` with the arguments 1, 0 and 3000 (`0xBB8`). My reading, not proved: the 5 calls set the unit up and give it a write list, and the last call waits.
- `0x40E9911C` calls `0x40E0AC28` with the unit at `+0x990` of its object. Before that it calls `0x40E0AA2C` with a block of 5 words: the constant 4, one word of its second structure, two double values of that structure changed to float, and one more word of it. The code before the call has a switch shape: many small functions (`0x40E99184`, `0x40E99138`) with branches between them.
- The callers of `0x40E0AC28`: `bl` at `0x40E9911C` only. The function `0x40E2ECC0` has 3 call sites: `0x40E0AC80`, `0x40E2E590`, `0x40EA3728`.

The passing run r04 has no line with this address. So stock video mode does not come to this call in the emulator, or it comes with a unit that the emulator knows.

## 6. Reading (not proved)

- The sensor-mode record gives the readout timing. The full-height record has 5150 lines and a longer line period (200 against 144, same field of the record). The product is 1.73 times that of the movie record. So design M can give a lower frame rate in movie mode, or a live view that does not reach the rate of the movie format.
- The start register shows that the stock driver starts the sensor unit by a different path with the full-height record (another case of the switch, or a start in place of an update). The emulator has no model for that path. This is a limit of the emulator and not a fault of the design: all values come from stock records and stock code.
- `plan_block` changes the plan output before the video start (10 hits in r01). Without it (r03) the stop is the same. So the photo block is not the cause of the emulator stop.

## Limits

- The emulator has no model for the register `0x1D802108`. It cannot show a full-height sensor readout (`zr-liveview-freeze-analysis`). A "no" from the emulator is not a "no" from the camera.
- I did not trace the switch before `0x40E9911C`. The identity of the unit and the meaning of the 2 double values are open.
- The record test in the emulator stops before the video live view with the `mode` group on. So there is no clip with design M.

## Next

1. Camera rounds in case A with ONE approval of the owner: M1 `m-all`; only if M1 stops: M2 `m-noblock`, then M3 `m-mode`. A record test only with a plan that stays alive.
2. If the camera stays alive with a wrong frame rate: design N, a record in RAM with the window of the full-height record and the line timing of the movie record.
3. Static work in parallel if the owner wants it: the switch before `0x40E9911C`, the unit at `+0x990`, and the table `0xA02F34990`.

## Addendum of 08:12 UTC: the camera rounds

Design M is a stop on the camera in all 4 rounds (M1, M1b, M3, M3b; 07:16 to 07:48 UTC). `mode` is 209 at the stop, with and without the 13 old sites. The record change alone stops the video start. The next note is `design-m-camera-and-sensor-mode-20261206.md`: the 28 sensor-mode records, the class function `0x4125CDA0`, and design N.
