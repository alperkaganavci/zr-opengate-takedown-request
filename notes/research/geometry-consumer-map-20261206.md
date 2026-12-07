# Map of the movie geometry readers in the ZR firmware (subagent report of 2026-12-06, 01:31 UTC)

Executor: a read-only research subagent (ZCode dispatched it on the word of the owner "can you drop some subagents"). Sources: the documents and the code of this repository only. No Ghidra, no emulator, no camera. The line numbers are the lines of 2026-12-06. ZCode did not verify each line a second time. Short names of the sources: plan = `docs/open-gate-c200-plan.md`, tables = `docs/open-gate-tables.md`, freeze = `docs/liveview-freeze-analysis-20261205.md`, review = `docs/ram-injector-review-20261205.md`, b6 = `docs/b6-stock-video-baseline.md`, py = `tools/zr_opengate_patch.py`, S = `patches/c200_opengate/og_hooks.S`, obs = `tools/zr_video_record.py`, feat = `notes/research/FEATURES.md`.

## A. The 13 hooks

Common gates at each site (S:52-93): `OG_CTRL 0xA065CF000`, `+0x00` magic `0x4F473332`, `+0x04` `~magic`, `+0x08` `safe_mode` = 0, `+0x44` `hook_enable` bit = index of the site. Only `t5` tests the frame rate (S:133). No hook body tests the file type.

| Index | Site | Address | Stock instruction | Writes when active | Extra gates | Source |
|---|---|---|---|---|---|---|
| 0 | t5 | 0x40F30B88 | `str x8,[x19,#0x10]` | Record height 3410 to 4040. Record size times 4032/3402 | w = 6060, h = 3410, rate 30p or less. N-RAW and R3D change together | S:118-157, plan:58 |
| 1 | cluster_c_select | 0x4125F36C | `strh w8,[x1]` | After the stock store: height to 4032 (for 6048x3402), 4040 (for 6064x3432), 4168 (for 6132x3560) | Exact pair match | S:96-100, 159-205 |
| 2 | cluster_c_374 | 0x4125F398 | `strh w8,[x1]` | Same | Same | S:164-166 |
| 3 | cluster_c_fallback | 0x4125F418 | `strh w8,[x1]` | Same | Same | S:168-169 |
| 4 | inner | 0x4125F490 | `strh w9,[x1,#2]` | Height 3410 to 4040 | w = 6060 | S:207-225 |
| 5 | plan | 0x4125D984 | `movz w9,#3432` | w9 = 4040 | None | S:227-235 |
| 6 | ce | 0x4125E0A8 | `b 0x4125E6A4` | x0 = (0, 0, 6064, 4040), x4 = (8, 4), w20 = 4040, w15 = 4032 | None | S:237-249, 323-327 |
| 7 | cd | 0x4125FF84 | `mov x0,x19` | x0 = pointer to a 3:2 structure (S:328-330) | x19 = 0xA02D26E28 | S:251-264 |
| 8 | nrmt | 0x412A0738 | `b +8` | w1 = 4040 | None | S:266-273 |
| 9 | crop | 0x412A1548 | `b +0x10` | w20 = 4032, w1 = 4040 | None | S:275-283 |
| 10 | nctg | 0x40707E44 | `b -0x68` | w8 = 4032 | None | S:285-292 |
| 11 | proxy_main | 0x40708440 | `movz w9,#3402` | w9 = 4032 | None | S:294-302 |
| 12 | cap | 0x410770A4 | `csel w10,w10,w9,eq` | w10 = 0x8A0000 | w23 = 6060, w24 = 4040, w10 above 0x8A0000 | S:304-321 |

## B. Consumers of the movie geometry

| Consumer | Address | Source of its geometry | Covered by a hook | Source |
|---|---|---|---|---|
| Table 5a reader (N-RAW, R3D) | 0x40F30B4C | Flash 0x42BB8B80 | Yes: `t5` | plan:29 |
| Table 5a, second reader | 0x40F30C60 | Same table | No | tables:53 |
| Table 5b readers (ProRes 422) | 0x40F30CD0, 0x40F30E4C | 0x42BB9010 | No (by design) | tables:54, plan:58 |
| Table 5c readers (ProRes RAW) | 0x40F30D90, 0x40F30E90 | 0x42BB9130 | No (hook removed) | tables:55, plan:58 |
| Cluster C readers | 0x4125F330 to 0x4125F41C | RAM 0xA02D26B60, 0xA02D26B8C, 0xA02D26BB8. Active: 0xA02D26BF0 | Yes: the 3 Cluster C sites | plan:30, freeze:23-25 |
| Inner function | 0x4125F420 | Constants | Yes: `inner` | freeze:26 |
| Plan function | 0x4125D8F0 | Constants | Yes: `plan` | freeze:27 |
| Cluster E pipeline setup | 0x4125DFC0 | Constants | Yes: `ce` | freeze:28 |
| Cluster E reader range | 0x4125DE80 to 0x4125DF60 | RAM 0xA02D27510. Active: 0xA02D27554 | **No** | plan:32 |
| Cluster D function | 0x4125FC98 (readers 0x4125FCA0 to 0x4125FD80) | RAM 0xA02D26E00. Active: 0xA02D26E28 | Yes: `cd` (return site only. Counter 0 in all emulator runs) | plan:31, freeze:38, b6:63 |
| Cluster A viewport and display | Reader 0x412603CC to 0x412603E8 | RAM 0xA029CE3A0 | No | tables:56 |
| Cluster B crop and aspect | Reader 0x4125B36C | RAM 0xA02D23AA0 | No | tables:57 |
| Menu Table 1 readers | 0x405918AC, 0x40595EA4, 0x40598E58 | Flash 0x42C2DC80 | No | plan:26 |
| Frame size, file type, choose-area pages | RAM 0xA028DD270, 0xA028DD1D0, 0xA028DD360 | RAM and flash | No | tables:50-52 |
| NRMT margins (R3D container) | Function at 0x412A0730 | Constants | Yes: `nrmt` | b6:58, review:173 |
| CropArea tag | Function at 0x412A1538 | Constants | Yes: `crop` | b6:59 |
| NCTG track height | Function at 0x40707E40 | Constants | Yes: `nctg` | b6:60 |
| Proxy main dimensions | Function at 0x4070843C | Constants | Yes: `proxy_main` | b6:61 |
| Engine 0x152C (width, height, capacity) | Not pinned | Through plan and t5 | Partly: only the capacity clamp | review:172 |
| Raw transport admission (submitted 6064x3432, receiver 6060x3410) | Record start code, through function pointers | Plan function and t5 | Yes: `plan`, `t5` | freeze:38, 47 |
| Readout timing table | 0xA02838DD8 | `.data` | No | tables:68 |
| Photo width list | 0x418800A0 | Flash | No | tables:68 |
| RAW buffer pool (Resource 80, 1,086,873,600 B) | C 2.00 offsets unknown | Pool descriptor | No | feat:17, 101 |
| Display engine 0x150C | Not pinned | Engine state | No | freeze:318 |
| Observer sites without a hit | 0x4125F774, 0x4125E040, 0x40EBC70C, 0x40F09508, 0x40F0C9B0, 0x40F15A58, 0x40F05D88 | Unknown | No | obs:87-107, b6:63 |

## C. Consumers without a hook, most likely on the live view path first

1. Cluster E reader range 0x4125DE80 to 0x4125DF60. It reads the active geometry that `ce`, `cc` and `plan` also serve. `ce` runs about 127 times per second in the running live view of the emulator (freeze:384).
2. Cluster A, viewport and display, 0x412603CC to 0x412603E8 (tables:56).
3. Cluster B, crop and aspect, 0x4125B36C (tables:57).
4. Readout timing table 0xA02838DD8. The hardware part without a model is the suspected stop (freeze:388).
5. RAW buffer pool descriptors. 3:2 grows `raw_unit_bytes` by about 18 percent (feat:101).
6. Engine 0x152C, the sites that are not the clamp (review:172).
7. Table 5b and 5c readers: record path only.
8. Menu pages and Table 1: menu path.
9. Photo width list, playback, display engine 0x150C.

## D. Open points that the sources name

- Step B6 "buffer, readout, LV, header" hooks: named, never specified or built (plan:66).
- Gaps against z63patch: frame-size menu page entries, i-menu, AF area, zoom, display, live-view post (48 records), playback, bitrate for the taller frame (review:174-179).
- The writer of the record-start source size 6064x3432 is unknown (freeze:108).
- The cause of the failed live view start. The function of `app_state` 8 (freeze:344-346).
- Which caller carries the 3:2 values to the hardware (freeze:390, 406).

## E. The size function 0x4125F658

Not in the sources of the repository. An analysis of 2026-12-06 (another session, harness memory only) named 13 call sites. Nearest facts in the repository: 7 shared size functions with 25 direct call sites (freeze:21-37), and an observer at 0x4125F774 `diag_size_6048x3402` with 0 hits in the stock run (obs:92, b6:63).

## F. Not determined

- Which sub-table (5a, 5b, 5c) each of 0x40F30CD0, 0x40F30D90, 0x40F30E4C, 0x40F30E90 reads. Inferred from the MOVZ and MOVK addresses inside them (tables:54-55).
- Whether `cd` covers each function in 0x4125FCA0 to 0x4125FD80, or only the function 0x4125FC98 (freeze:38).
