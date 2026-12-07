# The Z6III open-gate patch as a model: the roles of its records (2026-12-06)

Date: 2026-12-06, 05:28 to 05:40 UTC. Executor: ZCode, with one read-only research helper. Offline: no camera command, no plan build, no firmware change.
Source: z63patch (RdWing, Nikon Z6III firmware C2.01, commit `a9a5c1e`), read as reference material. Nobody ran its code. Nothing of it is copied into this repository. The owner states that the ZR and the Z6III have the same sensor (6048 x 4032) and the same processor family.
Status of that patch: it never ran on a real camera (`README.md` line 26).

Question: the bisect on our camera shows that each group of our 13 hooks alone stops the start of video. What does a patch for the same sensor change for open gate, and what is missing in our set?

## Result in one paragraph

The Z6III patch changes software records only, and it changes them as ONE set: the rows of the plan record, the coded rows, the active rows, 10 data words of the readout window, the sensor-mode class, the front-end block of photo mode on the movie path, the recording tags, the AF geometry and the playback class. Its geometry set is all-or-none. Our 13 hooks have the roles of its row values and its recording tags. We have no hook for the sensor-mode class, the front-end block and the readout words. That fits our result on the camera.

## 1. Counts

The helper counted the records in the sources: geometry 50 (the docstring of the module says 52), AF 49, playback 23 and 1 shared site, i-menu entries 13, menu entries 10, recording 7, replan 1. Total 153.

## 2. The 10 data words of the readout (verified in `native/arm_time/groups/open_gate.c` lines 209 to 218)

| RAM address (Z6III) | Role (comment of the source) | Stock | Open gate | When |
|---|---|---|---|---|
| `0xA02BC7944` | RAW stream source rows, area 3 | 3432 | 4040 | each open-gate kind |
| `0xA02BC7970` | readout rows, area 3 | 3432 | 4040 | each open-gate kind |
| `0xA0298EEBE` | 4K reduction record: input rows | 3432 | 4038 | 4K |
| `0xA0298F05A` | 4K vertical block input rows | 3432 | 4038 | 4K |
| `0xA0298F0B0` | 4K vertical block output rows | 2288 | 2692 | 4K |
| `0xA02BC820E` | size function rectangle rows | 3432 | 4040 | each open-gate kind |
| `0xA02BC80F2` | 6K active rows | 3402 | 4032 | 6K |
| `0xA02BC80FA` | 6K active top | 14 | 4 | 6K |
| `0xA02BC8112` | 4K active rows | 2268 | 2688 | 4K |
| `0xA02BC811A` | 4K active top | 10 | 2 | 4K |

Reading of the numbers (mine): the stock 6K movie reads a window of 3432 rows. The active part has 3402 rows and starts 14 rows below the top. Open gate reads 4040 rows with 4032 active rows from row 4. So the stock movie mode does NOT read the full height of the sensor.

## 3. The plan function and the front-end block (verified in `native/arm_time/groups/open_gate_geom.c` lines 128 to 150)

- Stock plan function `0x4105D07C(w0, w1, x2 = plan spec)`. A jump table on the spec type sends the types 5, 10, 12, 6 and 9 with area 4 to one part: there it writes the 6K record (6064 x 3432) and copies a front-end block `0xA02BC8090` into the record at offset `0x202`.
- The patch changes three value sites: 3432 to 4040, and the block `0xA02BC8090` to `0xA02BC8070` (the block of the photo path). The 4K record gets the block only.
- The patch does this at the 2 call sites of the plan function (after the stock call), and also at the 5 callers of the dims query `0x4105B32C` (rows 3432 to 4040) and at the record copy in the sensor setup (call of the copy function `0x4163B5C0` at `0x410AD7AC`).
- Other value sites: 2288 to 2692 (4K reduced rows), 3402 to 4032 (active rows, 12 sites), coded rows 2276 to 2692 (4K) and 3410 to 4040 (6K).
- Coded 6K plan of the patch: 6060 x 4040. That is the same target as our hooks.

## 4. The sensor-mode classifier (verified in the same file, lines 419 to 430)

- Stock function `0x41175E5C`. A jump table sends type 5 (movie) to a part that returns 10 when `([x0+4] - 4) >= 3` unsigned. The stock instruction is `mov w0,#0xa` at `0x41175F48`.
- The patch makes that result 8 for open gate, at the 17 call sites of the classifier.
- Reading of the numbers (mine): class 10 is the 16:9 movie sensor mode. Class 8 is another sensor mode, probably a full-height mode.
- **Correction of 2026-12-06 (after the decrypt of the Z6III MAIN).** The reading above is wrong. The ZR counterpart of the function is `0x4136DC00` (17 callers). The class is an index into tables of 17 or 19 rows; it does not select the sensor-mode record. Type 5 (movie) with area 4, 5 and 6 gives class 11, 12 and 13; class 10 is for the other areas. Class 8 is type 8 with area 1. By my reading, the hook of the patch cannot change a result: it needs the stock result 10 and area 4 to 6 together, and the stock function gives 10 only for the other areas. The patch leaves the sensor-mode record stock. See `z6iii-main-first-facts-20261206.md`.

## 5. AF, recording, playback, replan (reported by the helper)

- AF (49 records): all are changes of branch words in stock code. Producers and consumers of two AF transforms (forward `0x4104E4A8`, inverse `0x4104F124`), the coordinate family, the AF grid (13 sites), the AF class, the zoom area and bounds, the display size and the lit points. Stated reason: "AF areas and touch focus cover the 3:2 frame". The helper found no statement about phase-detect pixels or a lockup.
- Recording (7 records): the N-RAW header (coded rows 3410 to 4040; active rows 3402 to 4032), three data words of the live NCTG descriptor (height, proxy main size, crop tag = 11, 6064, 4040, 6064, 4040, 0, 0), and the proxy SPS (27:32). These are the roles of our hooks `nrmt`, `crop`, `nctg` and `proxy_main`.
- Rate row: 6K record dims 6060 x 3410 to 6060 x 4040. That is the role of our hook `t5`. The patch sets High quality to 2.5 bit per pixel at 6060 x 4040, because the ring slot has 7,763,456 B.
- Playback (23 records): the aspect class of the playback composer (16:9 to 3:2) for an open-gate clip.
- Replan (1 record): a hook at the call of the live-view plan (site `0x40F681FC`, stock call `0x40F6F014`). The geometry goes live when the firmware plans again. The patch hooks that call and not each reader.

## 6. Sensor readout

The patch changes no sensor driver, no timing code and no readout-window code. Its documentation says (`docs/features/open-gate.md`): line 44 "Open gate reuses the sensor's full-height readout, which the camera already has for stills, and feeds it into the normal N-RAW recording path". Line 61: "Whether the real sensor and the RAW encoder accept full-height readout at video frame rates. This is the biggest open question, and only a camera can answer it."

So on the Z6III the hardware question is open too.

## 7. Real camera

The helper found no report of a real camera: no change log, and the author writes that the patch never ran on a camera. The Z 8 patch is the reference for real-camera behavior: its lockup had the cause "AF area still 16:9".

## 8. What this means for the ZR

1. Two public patches (Z 8: about 106 sites; Z6III: 153 records) change the sensor mode class, the front-end block and the plan together with the rows. Our plan `plan` changes one value in the plan record. The sensor mode class and the front-end block stay at the stock 16:9 values.
2. So the stop of plan `plan` alone has a probable cause: the plan record asks for 4040 rows, and the sensor setup gets the class and the block of the 3432-row window. This is not proved.
3. The ZR sites to find: the sensor-mode classifier (shape: a jump table on the type, `mov w0,#0xa` after a compare with 3 or more), the front-end block pointer in the plan function (ZR plan function `0x4125D8F0`, hook site `0x4125D984`), the 10 readout words (value patterns of section 2), and the record copy in the sensor setup.
4. Address shift (mine, from 1 pair): Z6III plan function `0x4105D07C` and ZR plan function `0x4125D8F0` differ by `0x200874`. The Z6III geometry leaves `0x4105EB40` to `0x4105EE00` with the same shift give `0x4125F3B4` to `0x4125F674`. Our Cluster C functions are at `0x4125F36C` to `0x4125F9A8`. So the shift is a lead for that module only, with an error of about 0x40 bytes. The shift of the other modules is not known: the NCTG getter is at `0x40706FA8` (Z6III) and `0x40707E44` (ZR).

## Limits

- The helper read the sources; I verified the quotes of sections 2, 3 and 4 and the two lines of the documentation. The other facts are reported by the helper.
- The Z6III patch never ran on a camera. Its design is a model, not a proof that the method works on hardware.
- The functions of the ZR that have these roles are not found at this point.

## Next

- Offline: find the ZR sites of section 8.3 by shape and by value pattern.
- Then one plan with the rows, the sensor-mode class, the front-end block and the readout words, an emulator check, and a new approval of the owner for a camera round.
