# Design M on the camera: all rounds stop. The sensor-mode records and the class function (2026-12-06)

Date: 2026-12-06. Camera rounds 07:16 to 07:48 UTC (the owner at the camera, RAM only, approval `approve the design m camera rounds`). Offline analysis 07:48 to 08:12 UTC. Executor: ZCode.
Sources: `design-m-build-20261206.md` (design M, the emulator), `zr-geometry-source-20261206.md` (the selector), `z63patch-open-gate-roles-20261206.md` (the model). Session logs in `runs/usb/session-20261206-07*` (local, gitignored).
Helpers (local, gitignored): `/tmp/zreview-scripts/recdiff.py` (all records, a diff of two records), `recwords.py` (word columns and groups), `clsfind*.py` (search for the class function). They print decoded numbers only.

## Result in one paragraph

Design M does not work. On the camera, the full-height photo live view record in place of the 6K movie record stops the video live view with or without the 13 old sites: `mode` is 209 at the stop in both cases. So the record alone sets the stop. The offline work after the rounds gives two new facts. (1) The sensor-mode records have two families. The movie family always scans 4126 lines, also when the active window has only 1080 rows. So a full-height window fits in the stock movie frame time. (2) The ZR has a **class function** `0x4125CDA0`, the analog of the classifier that the Z6III patch changes. It maps a sensor-mode index to a class; the indices 13 to 18 give class 10. With class 10 the mode function sends no extra sensor command. Design M changed the record and left the class at 10. The Z6III patch changes the class (10 to 8) and changes no sensor timing. So the class is the missing part.

## 1. The camera rounds

Case A: `inert` and `trigger` in photo mode, then the dial to video mode.

| Round | Plan (mask) | Settings | Trigger (UTC) | Result (owner) | Counters at the stop |
| --- | --- | --- | --- | --- | --- |
| M1 | `m-all` (0xFFFF) | photo image area 1:1, a creative color profile | 07:20:40 | a frozen live view; the menu worked | not read |
| M1b | `m-all` (0xFFFF) | stock photo settings | 07:28:09 | black screen, frozen | `mode` 209, `ce` 161, `plan` 78, `plan_block` 78, `t5` 18, `cc` 17, all others 0 (read 07:34:04) |
| M3 | `m-mode` (0x6000) | stock photo settings | 07:36:17 | black screen; the menu worked for about 2 minutes, then not; the camera powers off by itself | not readable in the stopped state |
| M3b | `m-mode` (0x6000) | stock photo settings | 07:43:26 | the same stop | `mode` 209, all others 0 (read 07:46:35) |

Right after each trigger the counters were: `t5` 6 with `m-all`; all 0 with `m-mode`.

M2 (`m-noblock`) was not run. It has the same record change as M3.

The first try of M3 (07:31:40) wrote 0 bytes: the plan precondition `control-block-magic-is-absent` refused the write, because the block of M1b was still in RAM. That is correct behavior of the tool.

## 2. Camera facts (new)

1. **A restart after the self power off can keep the RAM.** After the black screen the camera powers off by itself after about 30 to 50 seconds. A press on the MENU button wakes it. That wake kept the control block of M1b and of M3b, so the counters of the stop were readable.
2. **A power off with the power switch clears the RAM.** After a switch power off of 10 seconds the block was absent (07:35 and 07:40:32).
3. **In the stopped state the USB service does not answer.** The counter read at 07:37:55 gave `USB bulk-in failed: [Errno 60] Operation timed out`, 0 reads. That is the same as in rounds C1 and C2.
4. **The thread read after the wake was refused once**: `TransportError: the link is tainted: refusing to transmit` (07:46:36), after a good counter read in the same session.
5. **A thread read before the trigger matched photo mode** twice (07:34:09 and 07:42:59): 513 threads, states DELAY 7, FREE 206, NONE 4, READY 1, SLEEP 7, WPOOL 121, WRECV 3, WRECVT 164. This is a hint: I have no stock video table of the camera for a comparison.
6. **The owner changes settings between rounds and reports a result only when asked.** Ask for the result and for changed settings in one line after each round.
7. `mode` 209 against 21 in the emulator. Reading: the camera made about 10 start attempts with about 21 selector calls each, then it stopped. Not proved.

## 3. The 28 sensor-mode records

A record is 376 B (188 words of 16 bits) from `P-8`: id, a second id word, N, 0, then from `P`: width, margin, rows, first row, 2 flags, 567, 601, 167, then 175 words of the table from `P+0x12`. The grid starts at `0xA029CB710` with a step of `0x178`.

| P | id | N | Window | First row | Margin | Line period (2 words) | Lines |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `0xA029CB710` | 130 | 3 | 3984 x 2656 | 692 | 1040 | 132 | 5150 |
| `0xA029CB888` | 197 | 3 | 4032 x 4032 (1:1) | 4 | 1016 | 200 | 5140 |
| `0xA029CBA00` | 130 | 3 | 6048 x 3400 | 320 | 8 | 212 | 4126 |
| `0xA029CBB78` | 154 | 3 | 6048 x 3400 | 320 | 8 | 212 | 4126 |
| `0xA029CBCF0` | 154 | 3 | 3984 x 2240 | 900 | 1040 | 140 | 4126 |
| `0xA029CBE68` | 234 | 3 | **6048 x 4032** | 4 | 8 | 200 | 5150 |
| `0xA029CBFE0` | 130 | 3 | 6048 x 1134 | 2 | 8 | 70 | 4126 |
| `0xA029CC158` | 232 | 3 | 3984 x 2240 | 8 | 8 | 140 | 4126 |
| `0xA029CC2D0` | 234 | 2 | 6048 x 1080 | 4 | 8 | 66 | 4126 |
| `0xA029CC448` | 242 | 3 | **6048 x 3402 (6K movie)** | 14 | 8 | 144 | 4126 |
| `0xA029CC5C0` | 154 | 3 | 3984 x 2240 | 8 | 8 | 140 | 4126 |
| `0xA029CC738` | 234 | 2 | 6048 x 3402 | 14 | 8 | 144 | 4126 |
| `0xA029CC8B0` | 154 | 3 | 3984 x 2240 | 8 | 8 | 140 | 4126 |
| `0xA029CCA28` | 234 | 2 | 3984 x 2656 | 4 | 8 | 132 | 5150 |
| `0xA029CCBA0` | 197 | 2 | **6048 x 4032** | 4 | 8 | 200 | 5150 |
| `0xA029CCD18` | 130 | 3 | 3984 x 2656 | 4 | 8 | 132 | 5150 |
| `0xA029CCE90` | 197 | 2 | **6048 x 4032** | 4 | 8 | 200 | 5150 |
| `0xA029CD008` | 130 | 3 | 3984 x 2656 | 4 | 8 | 132 | 5150 |
| `0xA029CD180` | 197 | 2 | 2020 x 168 | 0 | 0 | 14 | 3102 |
| `0xA029CD2F8` | 1560 | 3 | 2020 x 168 | 0 | 0 | 8 | 5150 |
| `0xA029CD470` | 1560 | 3 | 1328 x 108 | 30 | 346 | 6 | 4638 |
| `0xA029CD5E8` | 2520 | 3 | 2016 x 1340 | 2 | 2 | 66 | 5150 |
| `0xA029CD760` | 196 | 3 | 1296 x 884 | 230 | 362 | 44 | 5150 |
| `0xA029CD8D8` | 297 | 3 | 1340 x 1340 (1:1) | 2 | 340 | 66 | 5140 |
| `0xA029CDA50` | 196 | 3 | 2016 x 1134 | 106 | 2 | 70 | 4126 |
| `0xA029CDBC8` | 232 | 3 | 1296 x 730 | 308 | 362 | 44 | 4126 |
| `0xA029CDD40` | 360 | 3 | 2016 x 668 | 2 | 2 | 32 | 5150 |
| `0xA029CDEB8` | 394 | 3 | 1340 x 668 | 2 | 340 | 32 | 5140 |

Four records have the full sensor height. Three of them are 6048 x 4032 from row 4: the photo live view record (id 234, N 3; type 19) and two equal records with id 197, N 2. The fourth is the 1:1 record 4032 x 4032 (id 197, N 3). The selector reaches it through the pointer table `0xA02D272C0` of type 0 with area 8, a photo type. No movie type (5, 6, 8, 9, 10 to 13) has a record with more than 3402 rows.

Line period = the two equal words at `P+0x18` and `P+0x1C`. Lines = the word at `P+0x1E` (the same value is at `P+0x84`, and its double is at `P+0x8E`, `P+0x98`, `P+0xA2`).

## 4. Two families, and what changes with the window

**Family A scans 4126 lines** (also 3102 and 4638 for two special records). **Family B scans 5150 lines** (5140 for the 1:1 records). The line count is a property of the family, not of the active rows: the 6K movie record (3402 rows) and the 6048 x 1080 record (1080 rows) both scan 4126 lines.

The sensor has 4032 rows. With margin it fits in 4126 lines. So the movie family already scans the full sensor height in the stock 6K movie mode; the active window is only 3402 rows of it.

Three record pairs show which words depend on what:

- **Same rows, other line period and first row**: `0xA029CBA00` (6048 x 3400 from 320, period 212) against `0xA029CC738` (6048 x 3402 from 14, period 144). Only 10 words differ: id, N, rows, first row, the words `P+0x14`, `P+0x22`, `P+0xA4`, `P+0xA8`, and the period pair. All other 178 words are equal. So the period is 2 words, and the window words do not follow the period.
- **Same width, other rows**: `0xA029CC2D0` (6048 x 1080) against `0xA029CC738` (6048 x 3402). 28 words differ. 6 of them are mode or period words that also differ in the pair above or in the design M pair: `P+0x14`, `P+0x18`, `P+0x1C`, `P+0x20`, `P+0x22`, and rows with the first row. The other 21 follow the window: `P+0x5C`; `P+0x64`, `P+0x68`, `P+0x6C`, `P+0x70`, `P+0x74`, `P+0x78`; `P+0x7E`; `P+0x82`; `P+0x88`, `P+0x8C`; `P+0x92`, `P+0x96`; `P+0x9C`, `P+0xA0`; `P+0x106`; `P+0x11A`; `P+0x12E`; `P+0x142`; `P+0x156`; `P+0x166`.
- **Full height in family B against the 6K movie record**: 40 words differ (`recdiff.py`). Among them are the window words and the family words (lines, `P+0x10E`, `P+0x136`, `P+0x15E`, `P+0x138`).

The three full-width full-height records differ in only 6 words of the table: `P+0xA4`, `P+0xC0`, `P+0x118`, `P+0x11A`, `P+0x120`, `P+0x122`. The photo live view record has 0 there where the id 197 records have 257, 3, 536, 537, 720, 480. Design M used the record with the zeros.

Line period against rows: in family B the period is about rows / 20 for all records (4032 gives 200, 2656 gives 132, 1340 gives 66, 884 gives 44, 668 gives 32). In family A it is about rows / 16 (3400 gives 212, 2240 gives 140, 1134 gives 70, 730 gives 44), with 2 exceptions: the two 6048 x 3402 records use 144 (rows / 16 would be 212) and the 2020 x 168 record uses 14. So the 6K movie records read faster than the rule of their family.

## 5. The class function `0x4125CDA0`

`0x4125CDA0(w0 = index)` returns a class for an index from 1 to 20. A jump table at `0xA02D24C50` has 20 entries:

| Index | Class |
| --- | --- |
| 1, 3, 4 | a byte at `0xA0498DF0` |
| 2, 12, 20 | 5 |
| 5 | 1 or the path at `0x4125CE3C` |
| 6 | 2 |
| 7 | 3 |
| 8 | 8 (the index) |
| 9 | 9 (the index) |
| 10 | 4 |
| 11 | 6 |
| **13 to 18** | **10** (`mov w0, #0xa` at `0x4125CE2C`) |
| 19 | 7 |
| more than 20 | 10 |

6 call sites: `bl` at `0x4125CB3C`, `0x4125D0D8`, `0x4125D184`, `0x4125D218`, `0x4125D2AC`, `0x4125D528`. The two functions `0x4125D0A0(index, ptr)` and `0x4125D150(index)` take the index as their argument.

`0x4125D0A0` shows what the class does: it locks `0xA0498DE0`, calls the class function, reads a word per class from `0xA02D263F0` (class 0 gives 7, 1 gives 8, 2 gives 8, 3 gives 8, 4 gives 7, 5 gives 8, 6 gives 7, 7 gives 8, 8 gives 9, 9 gives 9, 10 gives 0), and then: **if the class is not 10, it sends one command per index step** (a loop `i < index` over `0x4125CE60(i)` and `0x40EBC00`). With class 10 it sends nothing.

Open: the index of the 6K movie mode (one of 13 to 18), the meaning of the commands, and what the other 5 call sites do with the class.

## 6. The Z6III reference: the class change

Facts from the reference clone (read only, `native/arm_time/groups/open_gate_geom.c`, comments of part 2.4; no code copied):

- The classifier `0x41175E5C` takes the spec. A jump table sends type 5 to a block that returns 10 exactly when `(area - 4) >= 3` unsigned. It has 17 `BL` call sites.
- The patch makes that result 8 for open gate (movie type, areas 4 to 6).
- The patch changes no sensor driver, no timing code and no readout-window code. Its documentation says: "Open gate reuses the sensor's full-height readout, which the camera already has for stills".
- The patch changes the plan rows, the coded rows, the active rows (3402 to 4032), the active top (14 to 4), 10 data words of the readout and the front-end block, all as one set.

The ZR has the same structure with another signature: the class function takes an index, not the spec.

**The reference is not a proof.** A read-only research subagent checked the public sources on 2026-12-06 (08:05 to 08:09 UTC):

- The Nikon Z6III has no official open gate mode in any firmware (newest firmware C 2.01). The Z6III patch is an emulator-only project: "Emulator-only, DO_NOT_FLASH", "This has never been installed on a real camera". Its open gate is 6048 x 4032 N-RAW at 24, 25 and 30p only; 50p and 60p "isn't built yet". Source: https://github.com/RdWing/z63patch (community project).
- Nikon says that the ZR and the Z6III share the same 24.5 MP partially stacked sensor and EXPEED 7. Source: https://www.nikon-asia.com/articles/nikon-zr-vs-z6iii (manufacturer).
- Nikon plans open gate recording and a desqueeze display for the ZR in a firmware of 2027. Source: https://www.nikonusa.com/press-room/da-zr-firmware-2-0 (manufacturer, 2026-09-08).
- CineD measured the rolling shutter of the ZR: 9.4 ms in full-frame R3D NE, 6.3 ms in DX, and the same value for the Z6III. Source: https://www.cined.com/nikon-zr-lab-test-rolling-shutter-dynamic-range-and-exposure-latitude/ (review measurement). No value exists for a 3:2 open gate.
- So the Z6III MAIN has no open-gate record to copy. The "map transfer" idea gives no record values. It can still show the code structure, which is the same in the ZR.

The 9.4 ms give a scale. 3402 rows in 9.4 ms is 2.76 µs per row. The 4126 lines of the movie family at that row time are 11.4 ms. So the stock movie scan has time for the full height.

**Correction of 2026-12-06 (after the decrypt of the Z6III MAIN).** The sentence above is wrong. The ZR has the same function with the same signature at `0x4136DC00` (twin finder; 17 callers, as the Z6III). The Z6III site `0x41175F48` is `0x4136DCE4` in the ZR. The function `0x4125CDA0(index)` of section 5 is another function. Type 5 with area 4, 5 and 6 gives class 11, 12 and 13 there; so the 6K movie is not on the path of that instruction. The sensor-mode grid has 30 records, not 28. Details: `z6iii-main-first-facts-20261206.md`.

## 7. Reading (not proved)

- A sensor-mode record is a set of sensor register values. The stock driver starts the sensor with the values of the record and with the commands of the class. Design M gave the driver a record of another mode (zeros at 6 words) and left the class at 10. The start failed at a fixed point.
- The ZR classifier analog is `0x4125CDA0`. Design M did not change it.
- Two ways can bring the full height into the movie path: (O) the class change as the Z6III patch does it; (N) a record in RAM with the movie timing and the full-height window. The movie family scans 4126 lines, so the full-height window needs no change of the frame time. The row time at 144 for 4032 rows is the open hardware question.
- No stock record shows a full-height window with the movie line period. The 3 full-width full-height records all use period 200 and 5150 lines. So design N must guess the window words for a window that stock does not have, or take them from the Z6III.

## 8. Design N: the movie record with the window of the full frame

**Correction of 09:08 UTC.** The table below came from the difference of 2 records only (6048 x 1080 against 6048 x 3402). A test over all 28 records gives 25 words, not 20. This table misses 6 words (14, 144, 159, 160, 164, 179). It has 2 wrong values: word 69 stays 106 (it does not follow the period of the 6K movie record), and word 175 is 1008 (0 only in photo records). The complete table is in `design-n-build-20261206.md`, section 2. That note also has the build, the tests and emulator TH22 of design N.

A record in RAM: the 6K movie record `0xA029CC448` with only the active window changed. The period (144), the lines (4126), the id and the mode words stay. The 20 new values are the window words of the full-width full-height records. They are the words of section 4 that follow the window.

| Word | Offset | 6K movie record | Design N | Where the value comes from |
| --- | --- | --- | --- | --- |
| rows | `P+0x04` | 3402 | 4032 | header of the full-height records |
| first row | `P+0x06` | 14 | 4 | header of the full-height records |
| 50 | `P+0x5C` | 1582 | 1677 | all 3 full-height records |
| 54, 58, 62 | `P+0x64`, `P+0x6C`, `P+0x74` | 806 | 838 | all 3 |
| 67 | `P+0x7E` | 0 | 8 | all 3 |
| 69 | `P+0x82` | 106 | 100 | all 3 |
| 72, 77, 82 | `P+0x88`, `P+0x92`, `P+0x9C` | 16 | 8 | all 3 |
| 74, 79, 84 | `P+0x8C`, `P+0x96`, `P+0xA0` | 52 | 50 | all 3 |
| 135 | `P+0x106` | 2170 | 2186 | all 3 |
| 145 | `P+0x11A` | 452 | 537 | the 2 records with id 197 (the photo live view record has 0 there with its 3 zero words) |
| 155 | `P+0x12E` | 1005 | 1008 | all 3 |
| 165 | `P+0x142` | 848 | 1008 | all 3 |
| 175 | `P+0x156` | 1005 | 0 | all 3 |
| 183 | `P+0x166` | 1696 | 2016 | all 3 |

Open before the build: the pixel rate. The full-height window at the stock 6K frame time has 1.18 times the pixels per second of the stock 6K movie mode. That mode already has the highest rate of all records (34.6 on a scale where the other records are at most 24.1). No stock record shows that the sensor and the image pipeline accept it. For 30p modes the load is lower.

## Limits

- The sensor register words have no names. I know only which words follow the window, the period and the family.
- The index of the 6K movie mode is not known. No emulator run has logged the argument of `0x4125CDA0`.
- The ZR MAIN and the Z6III MAIN are not compared address by address. The Z6III MAIN is not decrypted (it needs `go decrypt` from the owner).
- No thread table exists of a camera stopped with design M. The one after the M3b wake was refused.

## Next

1. Design N first: a record in RAM (section 8). The `mode` hook gives the RAM copy in place of the stock record. **Done on 2026-12-06, 08:18 to 09:05 UTC** (`design-n-build-20261206.md`): built, 395 tests pass, emulator TH22 has no proof (the firmware gets further than with design M). Open: a NEW approval of the owner for a camera round.
2. Design O second: the class change. Offline first: log the argument of `0x4125CDA0` in the emulator at the video start (the index of the 6K movie mode), read the 6 call sites, and find the ZR words of the readout.
3. The Z6III MAIN is useful for the code structure only. It is not a source of open-gate values.
4. For each camera round that can stop: say the exact sequence that keeps the counters readable (wait for the self power off, then the MENU button; no power switch).
