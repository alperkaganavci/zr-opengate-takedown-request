# The geometry source of the ZR: the sensor-mode record, the plan record and the sensor setup (2026-12-06)

Date: 2026-12-06, 05:40 to 06:00 UTC; correction of 06:30 UTC. Executor: ZCode. Offline static work with capstone on `payloads/official-2.00/eg2210_0200i0.b`. No camera command, no plan build, no firmware change.
Model: the Z6III open-gate patch (`z63patch-open-gate-roles-20261206.md`).

Question: where does the movie height of 3432 rows come from, and where are the ZR parts that the Z6III patch changes (plan record, front-end block, sensor-mode class, readout words)?

## Correction of 06:30 UTC

My helper scripts read the data of RAM with a wrong constant: `0x9BD744FF0` in place of `0x9BD745000`. So each table, record and block was 16 bytes off. The firmware header gives the true mapping: `eg` offset `0x4F63000` goes to RAM `0xA02808000` (`docs/zr-qemu-c200-inputs.md`). The code addresses and the pointer values did not change. The first version of this note had these wrong items, and this version corrects them:

- the spec type numbers: they were 2 too low. **The type numbers of the ZR and of the Z6III are the same.**
- the offsets of the fields in a record;
- the content of the front-end blocks;
- the role of the 8 callers of the selector: they build timing blocks. They do not read the size.

Helper (local, gitignored): `/tmp/zreview-scripts/recdump.py` decodes records with the true mapping.

## Result in one paragraph

The ZR has the same chain as the Z6III. A **selector** (`0x41260060`) gives one **sensor-mode record** for each spec (type and image area). The record holds the readout window, a mode id and the timing. The 6K movie record says: width 6048, rows 3402, start at row 14. A full-height record for the same sensor exists in stock: width 6048, rows 4032, start at row 4. It is the record of the photo live view, with the timing of the photo live view. The 8 functions that ask the selector build the timing blocks from this record. The **plan function** (`0x4125D8F0`) then writes the plan record: 6064 x 3432 with a movie front-end block. The photo path of the same function writes 6064 x 4040 with the photo front-end block. Our hook `plan` changes the rows only. So our 13 hooks change the clusters and one plan value. The sensor-mode record, the timing and the block stay at the 16:9 movie values.

## 1. The sensor-mode records (RAM, data init of the image)

28 records of `0x178` B on a grid from `0xA029CB710` to `0xA029CDEB8`. I decoded 27 of them. The selector hands out the pointer `P` of a record.

| Offset from P | Field |
|---|---|
| `-0x8` | mode id |
| `-0x4` | N (3 or 2) |
| `+0x0` | width |
| `+0x2` | horizontal margin (8 for FX, 1040 for DX) |
| `+0x4` | rows |
| `+0x6` | first row |
| `+0x8`, `+0xA` | 2 flags |
| `+0xC`, `+0xE` | 567, 601 in all records |
| `+0x10` | 167 |
| `+0x12` and the following | timing |

Records that the selector returns (decoded numbers). "Field" is `[spec+0xC]` of the spec.

| P | id, N | Readout window | Used by (type, image area) |
|---|---|---|---|
| `0xA029CC448` | 242, 3 | 6048 x 3402 from row 14 | the 6K movie: types 5, 6 and 9 with area 4; types 10 to 13 with area 4 and field 6 or 7 |
| `0xA029CC738` | 234, 2 | 6048 x 3402 from row 14 | types 10 to 13 with area 4 and field 5 |
| `0xA029CC5C0` | 154, 3 | 3984 x 2240 from row 8 | types 6 and 9 with area 5; types 11 and 13 with area 5 and field 6 or 7 |
| `0xA029CC8B0` | 154, 3 | 3984 x 2240 from row 8 | types 11 and 13 with area 5 and field 5 |
| `0xA029CC158` | 232, 3 | 3984 x 2240 from row 8 | types 3, 4 and 8 with area 5 |
| `0xA029CC2D0` | 234, 2 | 6048 x 1080 from row 4 | types 4 and 8 with area 4 and `[spec+8]` below 2 |
| `0xA029CBFE0` | 130, 3 | 6048 x 1134 from row 2 | type 2 with area 4; types 3, 4 and 8 with area 4 |
| `0xA029CBB78` | 154, 3 | 6048 x 3400 from row 320 | type 20 with area 4 |
| `0xA029CBCF0` | 154, 3 | 3984 x 2240 from row 900 | type 20 with area 5 |
| `0xA029CCD18` | 130, 3 | 3984 x 2656 from row 4 | type 16 with area 1 |
| `0xA029CCA28` | 234, 2 | 3984 x 2656 from row 4 | type 17 with area 1 |
| `0xA029CCE90`, `0xA029CCBA0` | 197, 2 | 6048 x 4032 from row 4 | types 15 and 16 with area 0 |
| `0xA029CBE68` | 234, 3 | 6048 x 4032 from row 4 | type 19 (the photo live view with area FX) |

The first 7 timing words of the two FX records differ. 6K movie (id 242): `12, 548, 100, 144, 100, 144, 4126`. Full height (id 234): `12, 16, 100, 200, 100, 200, 5150`. The record `0xA029CC738` has the window of the 6K movie with the id and N of the full-height record, and the timing of the 6K movie.

Reading (mine): the stock 6K movie reads a window of 3402 rows with its own timing. So the sensor does NOT read the full height in the stock movie mode. The full-height readout exists in stock for the photo live view. Its timing has more lines (5150 against 4126) and a longer line (200 against 144). So the full-height record in a movie mode can give a lower frame rate. Only a camera can answer this.

These are the Z6III words "6K active rows 3402, active top 14" (its patch changes them to 4032 and 4). In the ZR, the clusters also hold these two numbers: the Cluster E table `0xA02D27510` has `6064, 3432` then `8, 14`.

## 2. The selector `0x41260060`

- Input: the spec in x0 (`[x0]` type, `[x0+4]` image area, `[x0+8]`, `[x0+0xC]`). Output: the record pointer `P` in x0, or 0.
- A type table at RAM `0xA02D27140` with 24 types sends each type to one of 18 targets:

| Type | Block | Result |
|---|---|---|
| 0, 1 | `0x41260138`, `0x4126015C` | pointer tables by area: `0xA02D272C0`, `0xA02D273A0` |
| 2 | `0x41260180` | area 4 gives `0xA029CBFE0` |
| 3 | `0x412601A0` | area 5 gives `0xA029CC158`; area 4 gives `0xA029CBFE0` |
| 4, 8 | `0x41260088` | area 5 gives `0xA029CC158`; area 4 gives `0xA029CC2D0` or `0xA029CBFE0` |
| 5 | `0x412601C8` | area 4 gives `0xA029CC448` |
| 6, 9 | `0x412600CC` | area 5 gives `0xA029CC5C0`; area 4 gives `0xA029CC448` |
| 10, 12 | `0x412600F4` | area 4 gives the table `0xA02D27310[[x0+0xC]-5]` |
| 11, 13 | `0x412600FC` | area 5 gives the table `0xA02D27330[...]`; area 4 as the types 10 and 12 |
| 15, 16, 17, 19 | `0x412601E4`, `0x4126020C`, `0x41260240`, `0x41260260` | the photo records of the table above |
| 20, 21, 22, 23 | `0x41260274`, `0x412602FC`, `0x412602AC`, `0x412602D0` | special windows |
| 7, 14, 18 | `0x41260350` | 0 |

- The two tables of the types 10 to 13: `0xA02D27310` = `0xA029CC738, 0xA029CC448, 0xA029CC448` (area 4); `0xA02D27330` = `0xA029CC8B0, 0xA029CC5C0, 0xA029CC5C0` (area 5).
- The selector has 8 `ret` instructions. Two exits can give the 6K movie record: `0x41260134` (`ret` after the table load of area 4) and `0x41260350` with `0x41260354` (the common exit: `mov x0, x8`, `ret`). The record `0xA029CC448` has exactly 3 names: `0x412600D4`, `0x412601CC` and the table `0xA02D27310`. No other code names it.
- 8 call sites of the selector, in 8 functions from `0x4125B7DC` to `0x4125BE24`. I read 7. Each builds timing blocks from the timing fields of the record (from `P+0x12` to `P+0x14A`) and from the output of the plan function. The function `0x4125BB8C` calls the plan function only. I did not find a reader of the width, the rows and the first row of the record.
- The Z6III type 5 (movie) is the ZR type 5. The Z6III types 5, 6, 9, 10 and 12 are the ZR types 5, 6, 9, 10 and 12. This selector is the counterpart of the "sensor-mode classifier" of the Z6III patch. That patch makes the classifier return another class for open gate.

Helpers (local, gitignored): `/tmp/zreview-scripts/ramref.py LO [HI]` lists the absolute references (movz and movk) of one 64 KiB block of RAM; `/tmp/zreview-scripts/jtscan.py` lists the type tables.

## 3. The plan function `0x4125D8F0`

- Input: `w0` flag, `x1` spec, `x2` output record. Type table at RAM `0xA02D26420` with 24 types. The adapter `0x4125B658` sets the flag for the types 15, 16 and 17. The 6 functions from `0x4125BAD0` to `0x4125BE24` that call the plan function set the same flag in the same way.
- Types 5, 10 and 12 with area 4: 6064 x 3432, block `0xA029CA488`. Types 6 and 9: area 5 gives 4000 x 2256 with block `0xA029CA6B4`; area 4 gives the same 6K record. **The hook site `plan` (`0x4125D984`) is the rows of this 6K record.** The block pointer is the instruction at `0x4125D988` (`mov x10,#0xa488`), 4 bytes after the hook site.
- Types 11 and 13 with area 4 copy the record `0xA029CA498` (3432 source rows, 4040 and 2288 output rows) and add the movie block.
- Type 0, and the types 7 and 14 to 22 with the flag: area 1 gives 4000 x 2664; area 0 gives **6064 x 4040 with the photo block `0xA029CA468`**. These are the photo values.
- The Z6III patch changes 3432 to 4040 AND the block to the photo block on the area-4 movie path. We have the first change only.
- The two blocks (16 B each): movie `0xA029CA488` = `781, 257, 517, 12, 12, 12, 5, 0`; photo `0xA029CA468` = `781, 512, 1792, 12, 12, 12, 153, 0`.

## 4. The sensor record and the sensor setup

- `0x4125DB30` calls the plan function and copies the result into the sensor record at RAM `0xA029CA6F4`: the first 8 bytes to offset 0, three words to `+0x19E`, `+0x1A2`, `+0x1F4`, and 16 bytes of the block to `+0x202` (call of the copy function `0x414888C0` at `0x4125DBAC`). The Z6III patch writes its block into the same offset `+0x202`.
- The sensor setup is `0x412ADE9C`. At `0x412AE228` (flag bit 8 of `w1`) it builds the spec from the movie configuration: type from `0x4125C3BC`, area from `+0x388`, two more fields from `+0x390` and `+0x39C` of the configuration object. Then it calls `0x4125B658` (plan) and copies the record into a latch: 28 bytes to `0xA0568FBB8` and 120 bytes from `+0x19C` to `0xA0568FBD4` (two calls of `0x414888C0` at `0x412AE2BC` and `0x412AE2CC`). Then it starts with `0x412B20D0`.
- The Z6III patch has its third record at these two copies.

## 5. Reading (not proved)

1. The stop of plan `plan` alone has a probable cause. The plan record asks for 4040 rows, and the sensor-mode timing and the front-end block stay at the stock movie values.
2. A consistent set for the ZR is: the selector gives the full-height record for the 6K movie spec; the plan function writes 4040 rows and the photo block; the hooks of the clusters (`t5`, `cc`, `inner`, `ce`, `cd`) and of the file format (`nrmt`, `crop`, `nctg`, `proxy_main`, `cap`) stay. The three Cluster C hooks can stay: the tables of the clusters still hold the stock numbers.
3. The sensor timing of the full-height record is the timing of the photo live view. Nobody knows if the encoder accepts it at 25 frames per second.

## Limits

- Static reading only. The meaning of the timing fields and of N is a guess.
- I read 7 of the 8 callers of the selector. I did not read the blocks of the selector after `0x41260354`.
- I did not find the reader of the width, the rows and the first row of a record.
- The AF geometry (49 records in the Z6III patch) and the playback class are not searched.

## Next

- Design M: one plan with (1) the selector change for the 6K movie spec at its two exits, (2) the photo block in the plan function, (3) the existing hooks. Emulator check first. Then a new approval of the owner for a camera round.
