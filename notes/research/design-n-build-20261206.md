# Design N: the 6K movie record with the window of the full frame, in RAM; build, tests and emulator TH22 (2026-12-06)

Date: 2026-12-06. Word analysis 08:18 to 08:30 UTC; build and tests 08:30 to 08:43 UTC; plans 08:44 to 08:46 UTC; emulator session TH22 08:47 to 09:05 UTC (guest start 08:47:22, last run ended 09:05:30). Executor: ZCode. Offline: code, tests and one VM session. No camera command.
Code: `patches/c200_opengate/og_hooks.S`, `tools/zr_opengate_patch.py`, `tools/zr_ram_injector.py`, `tests/test_zr_opengate_patch.py`, `tests/test_zr_ram_injector.py`, `tests/test_zr_page_walk.py`.
Sources: `design-m-camera-and-sensor-mode-20261206.md` (the camera rounds of design M, the 28 records), `design-m-build-20261206.md` (the 3 hook sites, emulator TH21).

Question: design M is a stop on the camera in all 4 rounds. It puts the record of the photo live view into the movie path. That record has the words and the timing of photo mode (5150 lines, line period 200). Is a record that keeps each movie word and changes only the words of the window accepted by the video start?

## Result in one paragraph

Design N is built, unit-tested (395 tests pass) and has 4 plans. **The emulator gives no proof for design N, but the firmware gets further than with design M.** The control `n-old13` (the 13 sites of 2026-12-05, the new cave and the record write) passes as before: 6060 x 4040, 40 jobs, 0 rejects, an R3D clip of 135806464 bytes. The 3 runs with the RAM record do not pass. With design M, the firmware stopped after 21 record calls at the sensor start register (`Z9_UNKNOWN`, write `0x1D802108`). With design N, it makes 62 or 63 record calls, it reaches the phase `liveview_streaming`, and then it waits for the video start callback (timeout after 180 s; `n-mode` and `n-noblock`), or one code path reads the register `0x15080030` that the emulator does not model (`n-all`). The emulator has no real sensor. Only the camera can tell if design N starts the 3:2 video live view.

## 1. What design N is

- The record: the stock 6K movie record `0xA029CC448` (id 242, N 3, 6048 x 3402 from row 14, 4126 lines, line period 144) with **25 words** of the full-height window (6048 x 4032 from row 4). The id, N, the line period, the line count and the other words stay stock.
- The record lives in RAM at `OG_CTRL + 0x80` (`0xA065CF080`, 376 B), on the page of the control block. The plan writes it in P6, after the control block.
- The group `mode` (bits 13 and 14, the 2 exits of the selector `0x41260060`) gives that record in place of the stock 6K movie record. In design M the same 2 sites gave the photo live view record `0xA029CBE68`.
- `plan_block` (bit 15) and the bits 0 to 12 are the same as in design M and before.

## 2. How the 25 words were found

Method: for each of the 188 words of a record, a test over all 28 stock records. Is the word a function of the row count alone, of (row count, first row), of the line period, or of the line count? A word is a function of a parameter when each pair of records with the same parameter value has the same word. The words with no such function were then read by hand in all 28 records. Scripts: local (`recclass.py`, `recclass2.py`), decoded numbers only.

A word index counts 16-bit words from the start of the record (`P-8`). The offset from `P` is `2 x index - 8`.

| Class | Words | Count |
| --- | --- | --- |
| A. Function of (row count, first row) or of the row count in all 28 records | 6, 7, 54, 58, 62, 72, 74, 77, 79, 82, 84, 155, 159, 160, 165, 179, 183 | 17 |
| B. No one-parameter function. The 3 full-width full-height records agree, and the word changes inside the family with 4126 lines | 14, 50, 67, 135, 144, 145, 164 | 7 |
| C. As B, with one more fact: the word equals word 155 in each stock record where its block is on | 175 | 1 |
| D. Function of the line period, of the line count, or of the record family. The word stays stock | 16, 18 (period), 19, 70, 75, 80, 85 (line count), 69, 139, 148, 174 | 11 |

| Word | Offset from `P` | 6K movie record | Design N | Class |
| --- | --- | --- | --- | --- |
| 6 | `+0x04` (rows) | 3402 | 4032 | A |
| 7 | `+0x06` (first row) | 14 | 4 | A |
| 14 | `+0x14` | 548 | 16 | B |
| 50 | `+0x5C` | 1582 | 1677 | B |
| 54, 58, 62 | `+0x64`, `+0x6C`, `+0x74` | 806 | 838 | A |
| 67 | `+0x7E` | 0 | 8 | B |
| 72, 77, 82 | `+0x88`, `+0x92`, `+0x9C` | 16 | 8 | A |
| 74, 79, 84 | `+0x8C`, `+0x96`, `+0xA0` | 52 | 50 | A |
| 135 | `+0x106` | 2170 | 2186 | B |
| 144 | `+0x118` | 452 | 536 | B |
| 145 | `+0x11A` | 452 | 537 | B |
| 155 | `+0x12E` | 1005 | 1008 | A |
| 159 | `+0x136` | 216 | 256 | A |
| 160 | `+0x138` | 116 | 0 | A |
| 164 | `+0x140` | 848 | 1005 | B |
| 165 | `+0x142` | 848 | 1008 | A |
| 175 | `+0x156` | 1005 | 1008 | C |
| 179 | `+0x15E` | 216 | 256 | A |
| 183 | `+0x166` | 1696 | 2016 | A |

Facts behind the classes:

- Words 159 and 179 are 216 in each record with less than 4032 rows and 256 in each record with 4032 rows (also the 1:1 record).
- Word 14 is 548 only in the 2 records with 6048 x 3402 from row 14. The 4 full-height records have 16. The records with 3400 rows from row 320 have 4. So 548 looks like 4 plus 2 flag bits for the row-14 window.
- Words 144 and 145 follow the row count: 452 for 3402 rows, 537 for 4032 rows in the 3 full-height records that are not the photo live view record.
- Word 69 is the line period for the fast records and half of it for the slow records. But the 2 records with period 144 keep 106, the value of the records with period 212. So word 69 does not follow the period of the 6K movie record. It stays 106.
- Words 174 and 175 are on in the records of the movie family and 0 in most photo records. So they stay on for a movie record.

**Correction to the note of the analysis of design M.** Section 8 of `design-m-camera-and-sensor-mode-20261206.md` has a table of 20 words. That table came from the difference of 2 records only (6048 x 1080 against 6048 x 3402). It missed 6 words (14, 144, 159, 160, 164, 179). It had 2 wrong values (word 69 as 100; word 175 as 0). The 25 words above replace it. The table there has a note now.

### What the firmware reads from the record (new, static)

The selector `0x41260060` has 9 call sites: 8 `bl` and 1 `b` at the end of a function, from `0x4125B694` to `0x4125BE38`. The firmware uses many table words itself. So a wrong word can give a wrong structure or a wrong timing, and not only a wrong sensor register.

- `0x4125B7D8(x0, x1, w2, x3)`: it fills a structure of 0x28 B at `x3`. From the record it takes the 2 bytes of the line count (`P+0x1E`, `P+0x1F`), the byte at `P+0xD`, the 2 bytes of the margin (`P+8`, `P+9`) and the words at `P+0x12`, `P+0x14`, `P+0x16`, `P+0x18`, `P+0x1A`, `P+0x1C`. The other fields of the structure come from a second structure that `0x4125B69C` builds from `x0` and `x1`.
- `0x4125B8CC`: the bytes at `P+0x84` and `P+0x85`, word 50 at `P+0x5C`, and the word at `P+0x60`.
- `0x4125B950`: it fills 3 structures at the pointers `[x19]`, `[x19+8]` and `[x19+0x10]`. Structure 1: the halfwords at `P+0x86`, `P+0x8A`, `P+0x88`, `P+0x8C`, the bytes at `P+0x8E` and `P+0x8F`, the words at `P+0x40` and `P+0x68`, the halfword at `P+0x64` and the byte at `P+0x3C`. Structure 2: the bytes at `P+0x98` and `P+0x99`, the halfword at `P+0x6C` and the word at `P+0x70`. Structure 3: the halfwords at `P+0x9A`, `P+0x9E`, `P+0x9C`, `P+0xA0`, the bytes at `P+0xA2` and `P+0xA3`, the words at `P+0x58` and `P+0x78`, the halfword at `P+0x74` and the byte at `P+0x54`.
- 5 functions (`0x4125BAD0`, `0x4125BBF0`, `0x4125BCB0`, `0x4125BD70`, `0x4125BE30`): each one calls the plan function `0x4125D8F0` and reads 4 words of 1 block. The 5 blocks have 0x14 B each and start at `P+0xFC`, `P+0x110`, `P+0x124`, `P+0x138`, `P+0x14C`.

**Correction of 09:23 UTC.** My first text for `0x4125B7D8` named other record offsets (the rows, the first row, the second id, and more). My text for `0x4125B950` spoke of 3 equal groups; the 3 structures read different offsets. Cause: my local helper script printed no `add` instruction with a small immediate value, so pointer additions were not in my listing. The helper is fixed, and I read the 3 functions again with it. The text for `0x4125B8CC` was right.


## 3. The build

- `tools/zr_opengate_patch.py`: the constants `MODE_RECORD_VA`, `MODE_RECORD_WORDS` (188), `MODE_RECORD_FILE_OFFSET`, `MODE_RECORD_SHA256`, `RAM_RECORD_CTRL_OFF` (0x80) and `DESIGN_N_WORDS` (the 25 words with the stock value and the new value). The function `build_ram_mode_record()` reads the stock record from the firmware image, applies the 25 words and gives 376 B. It refuses an image whose record has another digest. The bundle has the key `ram_record` (address, length, digest, the bytes, the 25 changed words). Without a firmware image the key is `None`.
- `patches/c200_opengate/og_hooks.S`: `.Lmode_body` gives `OG_CTRL + 0x80`. The cave is 1720 B (the same size as in design M), sha256 `183cbb4be50b416046aa890130b7680c09068b65edc98e2520a5e652c581a96a`.
- `tools/zr_ram_injector.py`: P6 has a second write `og-mode-record` (376 B at `0xA065CF080`), after the write of the control block. The plan builder refuses a bundle without `ram_record`: without the record the 2 sites of the group `mode` would give zeros. The layout of the plan has `ram_record`.
- **The bytes of the record are in no file of the repository.** Each build reads them from the local firmware image. The bundle and the plans are local (gitignored). The stock record has the sha256 `ad6475574ca057a730d5691e2ea41f16d6cbf6d0ad774440e6cfb2ec252723b1`; the record of design N has `6809dad318532dc70fe2a8c1918a1dbb95dc583c19b9807db1a2473135f92778`.
- The bundle of design M is in `build/og-bundle-design-m-20261206`. `build/og-bundle` is the bundle of design N.

### Tests (test first)

5 new tests. 2 hook tests with Unicorn: the 8 specs that give the 6K movie record get the RAM record from the exit that each one takes; the record has 4032 rows from row 4 and the period 144; the other specs give their stock record. 1 test for the builder of the record: exactly the 25 words change, and the builder refuses another image. 1 test for the key `ram_record` of the bundle. 2 plan tests: the write of the record is in P6 after the control block, and the plan builder refuses a bundle without the record. Result: **395 passed**. `pyflakes` is clean for the 5 changed files. `tools/ip_guard.py --all-tracked`: 0 violations.

One old test had a stale input: `tests/test_zr_page_walk.py` read the plan folder `build/ram-injector` (the 13 sites of 2026-12-05) and compared it with the live bundle (16 sites). It built its plan from the live bundle now. This failure was there since the build of design M.

## 4. Plans

Folder `build/ram-injector-mask-` + name. The hash is the field `plan_sha256` of `plan.json`. Each plan has 31 writes, 1601 packets and 1631485 bytes (design M: 30 writes, 1600 packets, 1631109 bytes). The dry run of `tools/zr_usb_send_plan.py --stage all` passes for the 4 plans. The `inert` stage writes the record with a read-back and verifies it again after the padding.

| Plan | Mask text | Mask | SHA-256 | Role |
| --- | --- | --- | --- | --- |
| `n-all` | `all` | `0xFFFF` | `8cfd61d5131defbc1a0bee3a44f5da6ebd473672ea300b15e4ed619ffff989b4` | N1: the full design N |
| `n-noblock` | `all,!plan_block` | `0x7FFF` | `096fe2bba561fae36749544a6f3a675e9237d4b4c464e7b5c77cdf3950db3424` | N3: without the photo block |
| `n-mode` | `mode` | `0x6000` | `2ea446c8cc37b019db5576c517468ef373e8b4ccf6f161370e9ebc80f0424cfe` | N2: the record alone |
| `n-old13` | `0x1fff` | `0x1FFF` | `9ace02a11dcbe0bb473638112596445635a56f464f74cde4106acbf9f7f7d2c3` | control for the emulator |

The remap stub is the same as in the plans of design M (sha256 of the stub `ff4960da41e0d5fa...`).

## 5. Emulator TH22

One VM session (`runs/zr_vm_run.sh th22 runs/th22.runlist`), 4 lines, hooks active from the start as in TH20 and TH21 (deferred chain, photo mode, selector 3:2, video menu, video live view, record 1.5 s). Receipts in `build/zr-qemu/runs/th22/` (local, gitignored). Memory before the start: 70 % free, no other VM.

| Run | Plan (mask) | Passed | Host seconds | Error | RAW frames / video frames | Receiver (submitted) | Jobs / rejects | Counters at the end |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| r01 | `n-old13` (`0x1FFF`) | **yes** | 191 | none | 220 / 189 | 6060 x 4040 (6064 x 4040) | 40 / 0 | t5 6, cc 1193, inner 78, plan 1303, ce 1922, nrmt 31, crop 31, nctg 1, proxy_main 1, cap 1, mode 0, plan_block 0 |
| r02 | `n-mode` (`0x6000`) | no | 381 | `TimeoutError('Timed out (180s) waiting for app_video_started_callback (0x40F74660)')` | 43 / 9 | 6064 x 1140 (6064 x 3432) | 8 / 0 | **mode 62**, all others 0 |
| r03 | `n-all` (`0xFFFF`) | no | 169 | `RuntimeError('Z9_UNKNOWN encountered in MCU peer loop')`: `Z9_UNKNOWN cpu=2 pc=0x40e07cb8 read addr=0x15080030 size=4 value=0x0` | 42 / 9 | 6064 x 1140 (6064 x 4040) | 8 / 0 | t5 3, cc 22, plan 22, ce 35, **mode 62**, plan_block 22 |
| r04 | `n-noblock` (`0x7FFF`) | no | 346 | the same timeout as r02 | 43 / 9 | 6064 x 1140 (6064 x 4040) | 8 / 0 | t5 3, cc 22, plan 22, ce 35, **mode 63**, plan_block 0 |

The difference to TH21 (design M):

- TH21: `mode` 21 hits, the phases stopped at `menu_configured`, and the stop was `Z9_UNKNOWN` at the write of the sensor start register `0x1D802108` (`pc 0x40E2ECE0`, 172 to 175 host seconds).
- TH22: `mode` 62 or 63 hits, the phase `liveview_streaming` is reached, and there is no stop at `0x1D802108`.
- In r02 the sensor input of the pipeline stops: `video_secondary_sensor_state` consumed 2 frames (r01: 183), `ready` is false, and engine `0x150C` has 4 and 64 inputs without an acknowledge (r01: all acknowledged). The plan of engine `0x150C` is 6064 x 3432 (the `mode` group alone does not change the plan).
- In r03 one code path reads a list of hardware registers (`ldr w10, [x1, x8]` at `0x40E07CB8`, with `x1 = 0x15080030`). The emulator has no model for that address. CPU 2 is at `pc 0x40E07CBC`.

## 6. Reading (not proved)

- With design N the stock driver no longer starts the sensor unit by the path that design M took in the emulator. The firmware asks for the record 3 times more often and goes on to the pipeline set-up. So the driver accepts the words of the record at the first check. That is a reading from 2 different error points, and not a proof.
- The wait in r02 and r04 can be a limit of the emulator: its sensor model knows the stock register values and can stay without frames with the 25 new values. The read of `0x15080030` in r03 is surely a limit of the emulator (no model for the address). So a "no" from TH22 is not a "no" from the camera.
- On the camera, design M and the emulator stopped at the same step (the video start). Design N stops at another step in the emulator. That the camera also goes further is a hope and not a result.

## Limits

- The meaning of most record words is unknown. The classes come from the table of the 28 records. A word of class B or C can depend on the record family too.
- The pixel rate of the full-height window at the stock 6K frame time is 1.18 times that of the stock 6K movie mode. The emulator cannot show if the sensor and the pipeline accept it.
- No clip with design N: the emulator stops before the video live view.
- The stop in r03 (the read of `0x15080030`) was not traced back to its cause. The function that contains `0x40E07CB8` was not disassembled as a whole.

## Next

1. Camera rounds in case A with ONE approval of the owner, as for design M: **N1 `n-all`**; only if N1 stops: **N2 `n-mode`** (is the record accepted without the other sites?), then **N3 `n-noblock`**. For each round: the owner reports the result and changed settings in one line; after a black screen the owner waits for the self power off and presses MENU (no power switch), so that the counters stay readable.
2. If N2 stays alive with a 16:9 live view: the sensor accepts the record. Then the stop of N1 comes from the 13 sites with a full-height sensor, and the next design goes there.
3. Design O stays the second way: the class change at `0x4125CE2C` (10 to 8). First log the argument of `0x4125CDA0` in the emulator at the video start.
4. Static work if the owner wants it: the function around `0x40E07CB8`, and the sensor model of the emulator for the 25 new values.

## Addendum of 09:54 UTC: the grid has 30 records, and the Z6III has the same records

After the decrypt of the Z6III MAIN (`z6iii-main-first-facts-20261206.md`):

- The record grid has 30 records, not 28. The first (k 0, id 1600, N 4095, 6048 x 4032 from row 4, 5150 lines) and the last (k 29, id 394) were not in my count.
- The record k 0 agrees with design N on all 25 design N words. The records k 15 and k 17 agree on 24 (word 175 is 0 there). So the value 1008 of word 175 in design N has a second stock record on its side.
- Design N differs from the records k 0, k 15 and k 17 in 14 words only: the id, N, the line period (words 16, 18), the line count and its copies (19, 70, 75, 80, 85, 88), and the words 69, 139, 148. Words 85 and 88 are 2 x the line count (8252 = 2 x 4126).
- The Z6III firmware has the same 30 records. Each pair has 186 of 188 equal words.
