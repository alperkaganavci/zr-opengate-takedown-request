# The Z 8 reference patch against our 13 ZR hooks (subagent report of 2026-12-06, 01:33 UTC)

Executor: a read-only research subagent (ZCode dispatched it on the word of the owner). Sources: the read-only clone `refs/NikonFirmwarePatch` and the cards of this repository. No firmware image, no Ghidra, no emulator, no camera. ZCode verified the quotes of section C and the header of `menu_repair_hooks.S` a second time. The other lines are not verified a second time.

## A. Z 8 sites and our counterparts

| Z 8 site | Hook | What it changes | ZR counterpart |
|---|---|---|---|
| 0x40F7938C | `configuration_hook` | Live view snapshot: writes the readout height into the readout geometry 0xA02A979EE, the video route 0xA02A97CDA, the RAW stream (D980) 0xA02A979C2, the active output and the standby tables. Sets the open-gate state | NONE |
| 0x4117185C | `driver_hook` | Sensor driver class: 2 = full height, continuous (record). 14 = idle | NONE |
| 0x41062100 | `plan_height_hook` | Plan height 4688 to 5520 | `plan_6064x3432` (partial) |
| 0x41062268 | `frontend_block_hook` | Front-end block 0x7450 to 0x7490 | NONE |
| 0x410658D0 | `size_hook` | Inner 5520, crop offset 8 and 438 | `cluster_e_6064x3432` (partial) |
| 0x41066A98 | `inner_hook` | Coded height 4652 to 5512 | `inner_6060x3410` |
| 0x40E8DBAC | `rate_hook` | Quality tier and bit budget | `table5_nraw_r3d` (partial) |
| 0x40D1E664 | `record_hook` | Record request coded height to 5512 | NONE |
| 0x410A590C | `nrmt_hook` | N-RAW metadata height to 5512 | `nrmt_6060x3410` |
| 0x410A6D0C | `crop_hook` | CropArea active 5504 | `crop_6048x3402` |
| 0x406D2C9C, 0x406D3824 | `nctg_height_hook`, `nctg_crop_hook` | NCTG height 5504. CropHiSpeed full frame, code 11 | `nctg_height_3402`, NONE |
| 0x406D3150 | `proxy_main_height_hook` | Proxy track height 4644 to 5504 | `proxy_main_6048x3402` |
| 0x40CED8EC and 0x40CED9D0 | `proxy_sps_hook` | Rewrites the AVC SPS for 3:2 | NONE |
| 0x40CEEF10 | `writer_close_hook` | Frees the writer slot | NONE |
| 0x40F7A08C | `view_commit_hook` | Publishes the view kind. Computes the live view rectangle again | NONE |
| 5 sites (0x40F32E34 and others) | `display_class`, `display_place`, `display_size_hook` | Live view display class, placement, 1024x680 | NONE |
| 3 sites (0x41062070 and others) | `half_plan`, `half_size`, `half_extent_hook` | 4.1K 3:2 standby | NONE |
| 8 sites and fixes | `af_forward`, `af_inverse`, `coordinate_family`, `af_class`, `af_geometry` | AF transforms ignore the 16:9 crop. 3:2 plane geometry | NONE |
| Zoom and navigation sites | `zoom_area`, `nav_class`, `nav_aspect` | Magnify and navigation rectangles | NONE |
| 3 sites (0x4071131C and others) | `playback_begin`, `playback_capture`, `playback_fit` | Playback tag and fit | NONE |
| 0x41184DE8 | `boot_reset_hook` | Clears the open-gate state at boot | NONE |
| EXTRA 19 sites | Menu, summary, bank and apply hooks | List bounds, summary, flag in bank item 0x120B, remaining-time table | NONE |
| e1 NEW_SITES 40 | File-type page, i-menu, icons, `lv_diff_hook`, readout and route for 4.1K | Menu layer, readout, route, coordinates | NONE |
| D7 to D9 | `og_apply_hook`, `og_compare_exit_hook`, `og_leave_display_hook`, `ds_session_end_hook` | Live view compare and applier | NONE |

## B. The 8 missing pieces that can stop a ZR live view

1. Live view state compare and applier (confidence high). The stock compare sees kind, readout, size and rate, but not the flag. If only the geometry changes, "the sensor mode is never set up again" (`src/d8_hooks.S` 8 to 16).
2. AF 3:2 conversion (high). The only freeze of a real camera that the reference documents: the focus rectangle falls outside its coordinate range. Lockup in about 10 seconds, battery out (`CHANGELOG.md` line 24, issue 57). The fix is the `af_geometry` unit (`fixes/hooks.S` 73 to 123).
3. Front-end block select 0x7450 to 0x7490 (high). A taller readout on the 16:9 front-end block is a mismatch of the pipeline. It agrees with the freeze with only `plan` and `ce` (`src/menu_repair_hooks.S` 181 to 197).
4. Driver class select (high). Driver 2, full height, continuous, must be selected for the record plan. The plan height alone does not retime the sensor (`src/menu_repair_hooks.S` 136 to 159).
5. Readout geometry broadcast, with the RAW stream height (high). "full-03/O3 left it at 4688 while Tenc read 5520 rows" (`src/menu_repair_hooks.S` 1 to 4, 66 to 117).
6. View commit and the rectangle of the live view (high). A stale display object gives "one correct frame and then the 16:9 picture stretched" (`src/menu_repair_hooks.S` 880 to 958, `src/d9_hooks.S` 16 to 24).
7. The dirty flag of the live view difference (medium) (`src/e1_hooks.S` 23, 603).
8. Proxy SPS and the writer slot bookkeeping (medium for the live view, high for a corrupt proxy).

## C. History: symptom and fix (verified by ZCode in `refs/NikonFirmwarePatch/CHANGELOG.md`)

- v0.5.1 (released 2026-11-23): "4.1K 3:2 live view no longer freezes before recording (issue #57). With N-RAW 3:2 at 4.1K, live view could lock up within about ten seconds even without recording, the power switch had no effect and the battery had to be removed ... The AF area was still converted as 16:9, so the focus rectangle fell outside its coordinate range. 4.1K 3:2 now converts the AF area as 3:2."
- Playback in the viewfinder: "Each frame was 240 KiB larger than one slot of the stock playback buffer." The slots now hold a 1280x848 3:2 frame (issue 34).
- Commit 25fefa1: "Release v0.5.1: fix the N-RAW 4.1K 3:2 live-view freeze, touch AF during recording, viewfinder playback and 3:2 AF boxes".
- Each layer D3 to D10 and E1 to E4 came after a test on a camera. "The faults were not known before that test" (`.claude/memory/z8-patch-model.md` 40 to 45).

## D. Dependencies between the hooks

- Each leaf hook keys on the marker that `configuration_hook` wrote: the readout height at a RAM address, through the macro `require_full` (`src/menu_repair_hooks.S` 223 to 231, verified). Without the snapshot, `size`, `inner`, `rate`, `record`, `nrmt`, `crop`, `nctg` and `proxy_main` do not fire. The order of the Z 8 is: snapshot, then driver, plan and front-end, then the leaf heights.
- The header of `menu_repair_hooks.S` (verified): "The native frame snapshot selects one geometry state. Leaf queries (including rate=0) consume that state rather than infer fps. The existing readout-4 height is both actual geometry and the state marker."
- Idle and record paths are paired (`src/menu_repair_hooks.S` 99 to 147).
- `proxy_sps_hook` records slots that only `writer_close_hook` frees (`src/menu_repair_hooks.S` 523 to 524, 640).

## E. Not determined

- The ZR addresses of the live view compare and applier, the AF conversion, the front-end block, the driver selector and the readout geometry tables.
- Whether `engine152c_cap_clamp` is enough, or whether other ZR buffers must grow.
- The per-layer commit history: the clone has a depth of 1.
