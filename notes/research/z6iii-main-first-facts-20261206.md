# The Z6III MAIN image: decrypt, first facts and the twin finder (2026-12-06)

Date: 2026-12-06. Download and decrypt 09:16 UTC; static reading from 09:23 UTC. Executor: ZCode. Offline: no camera command, no plan build, no firmware change, no repack, no flash.

## 0. Approval and scope

The owner wrote (annotation on my text "of the Z6III MAIN (needs the owner's `go decrypt`)", about 09:13 UTC): "you can do this btw thats ok. Problem is I don't have a Z6III but if you can use that repo or do the decrpytion yourself all ok."

So the owner approved: the download of the Z6III package, its decryption with the ZR key, and the reading of it, also with the reference clone z63patch (read only).

Not approved by that text: a repack or a patch of the Z6III package, any flash, any camera command, and the camera rounds of design N.

One fact for the owner: I took the package from the public link of the Nikon Download Center. The ZR packages of 2026-11-26 needed an "Accept" of the Nikon License Agreement, and the owner did that click. For the Z6III package I did no click on a page. The owner's text above approved the download. If that is not enough for the owner, say so, and I delete the package and its parts.

## 1. Package and decrypt

| Item | Value |
| --- | --- |
| Package | `firmware/z6iii/Z6_3_0201.bin` (Nikon Z6III firmware C 2.01), 117,641,453 B |
| SHA-256 | `2369c01dcc194c1b9517e91ad2ee8bab8ff03cf52635473404ce8553b59ce131` |
| Source | `https://downloadcenter.nikonimglib.com/en/download/fw/574.html`, file from `https://download.nikonimglib.com/archive8/uMr9B00E3VYZ07cuaPh67yYdTQ67/Z6_3_0201.bin` |
| Second fact | The hash equals the published input hash in `RELEASE-HASHES.txt` of the z63patch clone (commit `a9a5c1e`) |
| Container | Same scheme as the ZR. The first block and the unknown block are byte-equal to the ZR package. `tools/zr_container.py` gives 4 matching checks |
| Key | The ZR key (`keys/aes256-key-ctr-from-r5-shm.bin`, not read into my context). The key stream is the same for Zf, ZR, Z6III, Z5II and Z50II (Fenestra issue 5) |
| Result | `ALL CHECKS PASS; files written` at 09:16:57 UTC |

Parts in `payloads/z6iii-2.01/` (gitignored):

| Part | Size |
| --- | --- |
| `ex2010_0200a0.bi` | 524,288 B |
| `_tpj01_0210.bin` | 57,344 B |
| **`eg2010_0201i0.bi` (MAIN)** | 88,830,365 B, SHA-256 `236bbd874e0942fd91fb54a99af456f4ebcc0fd966af930753c43efd1839fe87` |
| `vr2010_010000.bi` | 838,662 B |
| `li2010_0201i0.bi` | 27,389,952 B |

The offsets of the parts are not multiples of 16. The tool prints that as an information line only.

## 2. Mapping of the Z6III MAIN image

From the image header (at `0x8000` in the MAIN part), read as `docs/zr-qemu-c200-inputs.md` describes for the ZR:

| Field | Z6III | ZR |
| --- | --- | --- |
| Code start | `0x40160000` = file offset 0 | same |
| Code end | `0x41847000` | same |
| `ram_base` (`+0xD8`) | `0xA02808000` | same |
| `file_base` (`+0x148`) | `0x5095000` | `0x4F63000` |
| `ram_size` (`+0xD0`) | `0x3D9028` | `0x544000` |

So a Z6III data address `X` is at MAIN offset `0x5095000 + (X - 0xA02808000)`.

## 3. The sensor-mode records are the same in both cameras

The record grid has **30 records** in each image (376 B each, step `0x178`): ZR from `0xA029CB590`, Z6III from `0xA0298FD58`. The card said 28 records; that count left out the first record (id 1600) and the last (id 394).

- Each ZR record k has the Z6III record k with the same 8 head words (id, second id, N, 0, width, margin, rows, first row), the same line count and the same line period.
- Each pair has 186 of 188 equal words. The 2 other words are the same 2 words in all 30 pairs: word 10 (ZR 567, Z6III 548) and word 12 (ZR 167, Z6III 162).
- The ZR 6K movie record (k 10, id 242) is the Z6III record at `0xA02990C08`.
- The ZR photo live view record (k 6, id 234) is the Z6III record at `0xA02990628`.
- No record of the Z6III has a full-height window with the line timing of a movie record. The Z6III firmware has no open-gate record to copy.

The full-width full-height records are 4, not 3: k 0 (id 1600, N 4095), k 6 (id 234), k 15 and k 17 (id 197). All have 5150 lines and the line period 200.

| Record | Lines differ from design N | Words that differ |
| --- | --- | --- |
| k 0, k 15, k 17 | 14 | 0, 2 (id, N); 16, 18 (period); 19, 70, 75, 80, 85, 88 (line count, 2 x line count); 69, 139, 148 |
| k 6 (photo live view) | 18 | the same words, and 86, 88, 100, 149, 174 |
| k 10 (6K movie, stock) | 25 | the 25 design N words |

So design N is a full-height record with the line timing of the movie family. On the 25 words of design N, the record k 0 agrees with design N on 25 of 25 words, k 15 and k 17 on 24 (word 175 is 0 there and 1008 in design N and k 0).

## 4. Each record has one entry function. The hook of design N covers each path.

Static reading of the ZR image, 09:30 UTC:

- The code forms a record address at 15 sites only. All 15 are inside the selector `0x41260060` (`0x412600B0` to `0x41260360`).
- A pointer table at `0xA02D272C0` to `0xA02D273E8` holds 19 record pointers. The code names its rows at 6 sites only, and all 6 are inside the selector (`0x41260128`, `0x4126014C`, `0x41260170`, `0x412602C0`, `0x4126033C`, `0x4126046C`).
- The entry for the other code is the function at `0x4125B694`. It is one instruction, `b 0x41260060`. It has **16 callers**: `bl` at `0x40FB5040`, `0x4107DD74`, `0x4107E874`, `0x4109BDEC`, `0x4109C354`, `0x4109CE8C`, `0x4109EEA4`, `0x4124FFD4`, `0x412503C0`, `0x41250A98`, `0x41250B1C`, `0x41259DFC`, `0x41259ECC`, `0x4125A050`, `0x412B2CD8`, `0x412B3E88`.
- 8 functions call the selector itself and build structures from the record words (`0x4125B7DC` to `0x4125BE24`).

The Z6III has the same shape: the entry `0x4105AE40` (15 callers), the selector `0x4105F830`, and 8 functions from `0x4105AFxx`.

So each reader of the record goes through the 2 exits of the selector, and the `mode` hook sees each reader. No reader goes past the hook. I did not read what the 16 callers do with the record.

Correction of an earlier text: the 5 block readers read 4 halfwords of each block of 20 B, not all 10: the first 2 and the last 2 (block 1: `P+0xFC`, `P+0xFE`, `P+0x10C`, `P+0x10E`). Of the 25 design N words, the 8 functions read these 13: 14, 50, 54, 58, 62, 72, 74, 77, 82, 84, 159, 160, 179. The selector reads words 6 and 7. The other 10 design N words (67, 79, 135, 144, 145, 155, 164, 165, 175, 183) have a reader in the 16 callers of the entry function or in nobody. That is open.

## 5. The twin finder

Local helper `/tmp/zreview-scripts/twin.py` (gitignored): it takes a range of the Z6III code and searches the ZR code for the same instructions. A word is equal after a mask. The mask drops the immediate of `b`, `bl`, `b.cond`, `cbz`, `tbz`, `adr` and literal loads, and the 16-bit immediate of `movz` and `movk`. It prints addresses and counts only.

## 6. The counterpart of the Z6III classifier is `0x4136DC00`, not `0x4125CDA0`

- Z6III `0x41175E5C` has its twin at ZR `0x4136DC00` (shift `0x1F7DA4`). The instructions are the same. Only the form of the jump table differs: the Z6III uses a byte table, the ZR a pointer table at `0xA02D289B8`.
- The ZR function has **17 callers**, as the Z6III function: `bl` at `0x41358F00`, `0x413592E0`, `0x4135F734`, `0x41363F8C`, `0x41364080`, `0x4136418C`, `0x41364608`, `0x4136DB10`, `0x4136DE48`, `0x4136E0AC`, `0x4137025C`, `0x413707AC`, `0x41370980`, `0x41370B54`, `0x41370F98`, `0x413711D8`, `0x413715F8`.
- The Z6III site `0x41175F48` (`mov w0,#0xa`) is the ZR instruction at **`0x4136DCE4`**.

The function takes a spec and returns a class from 0 to 18:

| Type of the spec | Class |
| --- | --- |
| more than 8 | 0 |
| 1, 3 | table `0xA02D366A0[area]`: 6, 7, 14, 14, 14, 14, 14, 14, 15 |
| 2 | 16 |
| 4 | 7 when `[x0+8]` is 2, else 6 |
| **5 (movie)** | **area 4, 5, 6 gives 11, 12, 13** (`area + 7`). Each other area gives **10** |
| 6, 7 | 17, 18 |
| 8 | table `0xA02D36940[area-1]`: 8, 9, 14, 14, 14, 14, 14, 15. So class 8 is type 8 with area 1 |
| 0 | by area and 2 more fields of the spec: 0 to 7 |

Each of the 17 callers stores the class in a structure, compares it, or uses it as an index into a table of 17 or 19 rows (for example `0xA02D36610`, `0xA02D35040`, `0xA02D3555C`, `0xA02D34BE0`). The class is an index of these tables. It does not select the sensor-mode record: none of the 17 callers is a caller of the record entry `0x4125B694`.

## 7. Two corrections

1. My note `design-m-camera-and-sensor-mode-20261206.md` (section 6) says that the ZR class function takes an index and not the spec. That is wrong. The ZR has the same function with the same signature at `0x4136DC00`. The function `0x4125CDA0(index)` is another function.
2. So "design O" as I defined it (return 8 in place of 10 at `0x4125CE2C`) is not the change of the Z6III patch. The Z6III site is `0x4136DCE4` in the ZR.

## 8. Reading of the Z6III patch (not proved by a run)

- Its classifier hook cannot change a result. I read the source (`open_gate_geom.c`, lines 419 to 430) and the Z6III code: the stock function returns 10 when `(area - 4) >= 3`. The hook returns 8 only when the stock result is 10 and `(area - 4) < 3`. The 2 conditions exclude each other.
- The 6K movie has area 4 in the plan function and in the selector (type 5, area 4). So its class is 11, and the stock instruction `mov w0,#0xa` is not on its path in any case.
- The patch changes no sensor driver and no record of the sensor-mode table. It leaves the 6K movie record stock (3402 rows from row 14). Its geometry set is: the plan rows (3432 to 4040), the photo front-end block on the movie path, the data words of the clusters (active rows 3402 to 4032, active top 14 to 4, coded rows), the N-RAW header, the NCTG words, the proxy SPS, the AF geometry (49 records), the playback class (23 records) and a re-plan hook.
- So the nearest form of that patch in our hooks is: `plan`, `plan_block` and the cluster and file hooks, with no record swap, **plus a group for the AF geometry that we do not have**.

## 9. What this means for the ZR (reading)

- Design N stays the test that is built. It changes what the reference patch does not change (the record). The emulator gives no proof for it, and the camera must answer.
- The Z 8 patch ran on a real camera. Its version v0.5.1 has "AF geometry and playback fixes after a live view freeze on the camera" (`z8-patch-model.md`). The card does not give the cause of that freeze. The cause "AF area still 16:9" is a report of a research helper (handoff item 000zy). I did not verify it. Our 13 hooks change no AF geometry. With all 13 sites the camera freezes at the start of the video live view. The emulator records 6060 x 4040 with the same 13 sites, and it has no lens data for the AF. So an AF geometry that is still 16:9 is a candidate cause of the freeze. This is a reading, not a result.

## Limits

- Static reading only. I did not run the Z6III image.
- I did not read the 16 callers of the record entry and the 17 callers of the class function past the first instructions.
- The meaning of the 9 types and of the areas is not known. "Area 4 = 6K movie" comes from the plan function and the selector only.

## Next

1. Map transfer with the twin finder: find the ZR sites of the 49 AF records and of the 23 playback records of the Z6III patch, then compare with the Z 8 patch model.
2. Read what the 16 callers of `0x4125B694` do with the record (the readers of the words 67, 77, 79, 135, 144, 145, 155, 164, 165, 175, 183).
3. Camera rounds of design N after ONE approval line of the owner.
