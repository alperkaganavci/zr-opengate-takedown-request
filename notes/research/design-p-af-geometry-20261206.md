# Design P: the AF geometry of the 3:2 image for the 6K N-RAW movie; 5 sites, tests and 3 plans (2026-12-06)

Date: 2026-12-06. Static read of the AF module from 09:56 UTC (clock reads 10:18:33 and 10:49:15). Tests first, then the build: the hook test file was green at the latest at 11:17:36 UTC. Full suite 396 passed at 11:22:42 UTC. Bundle and plans 11:25:07 to 11:25:08 UTC. Full suite with the new bundle 396 passed at 11:29:37 UTC. Local commit `b46932b` at 11:42 UTC. Emulator sessions TH23 (start after the clock read 11:47:46 UTC, end 11:54:47 UTC) and TH23b (12:02 UTC). Executor: ZCode. Offline: code, tests, plans and 2 VM sessions. No camera command.
Code: `patches/c200_opengate/og_hooks.S`, `tools/zr_opengate_patch.py`, `tools/zr_ram_injector.py`, `tools/zr_usb_send_plan.py`, `tools/zr_b5_live_hooks.py`, `tools/zr_usb_session.py`, `tests/test_zr_opengate_patch.py`, `tests/test_zr_ram_injector.py`, `tests/test_zr_usb_send_plan.py`, `tests/test_zr_usb_session.py`.
Sources: `design-n-build-20261206.md` (design N, the record in RAM), `z6iii-main-first-facts-20261206.md` (the Z6III MAIN of C 2.01, decrypted with the approval of the owner). The AF code of z63patch was read in the local clone only (read only; AGPL; no code copied; each fact of it is "reported by z63patch").

Question: the Z 8 patch and the Z6III patch (z63patch) change the AF module in open gate. Design N gives the 6K movie the window of the full frame. Does the AF module then still use the geometry of a 16:9 image? Which sites change that on the ZR?

## Result in one paragraph

Design P is built, unit-tested (399 tests pass) and has 3 plans. The AF module of the ZR has 2 transforms. Each one reads its sizes from the size function and gets 4 planes of 1920 x 1080 for the 6K N-RAW movie. The forward transform then cuts a 16:9 window from the full frame 6048 x 4032, and the inverse transform puts the 1080 rows into the middle of a 1280-row frame. With an image of 6048 x 4032 that is the geometry of a 16:9 image. **5 new sites (the group `af`, bits 16 to 20) give the geometry of the 3:2 image when the plan has type 10 or 12 and area 4.** The real firmware code in Unicorn shows the 4 planes at 1920 x 1280, no crop in the 2 transforms, and family 0. Every other plan gives the stock result. The emulator has no lens data for the AF. In the emulator (TH23 r01) the 13 old sites and the 5 AF sites stream with no fault, and the AF sites run 7605 times. **Only the camera can show if design N needs design P, and if the AF works with it.**

## 1. The AF module of the ZR (static facts and Unicorn)

- **2 transforms**: forward `0x4124EB58` (frame 0x1D0) and inverse `0x4124F8B0` (frame 0x1E0). The arguments of the forward transform: x0 = point {i32 x, i32 y, in 1/256 px}, x1 = its frame {u16 w, i16 h}, x2 = out point, x3 = out size {u16, u16}, x4 = plan {u32 type, u32 area, u32 at +8, +0x10, +0x18, byte at +0x20}. The plan is x21 in the forward transform and x22 in the inverse transform. The x0 input of the inverse transform is dead code: it makes its point from the descriptor words 36 to 47 through the float lens helper `0x4124EE88`.
- **Size function** `0x4125DE50` (spec {type, area, +8, 0}; out: a descriptor of 54 words of 16 bits at sp + 0x100). The existing site `ce` is in it.
- **Family function** `0x4125DC20(w0 type, w1 area, w2 field)`. It has 9 callers: `0x4124ED44` (forward), `0x4124F9BC` (inverse), `0x4124FD54`, `0x41250D10`, `0x41250EA4`, `0x412510B0`, `0x4125145C`, `0x412514B0`, `0x412515A0`. The size function has 8 callers: `0x4124EBDC`, `0x4124F938`, `0x4124FCD0`, `0x41250228`, `0x41250E88`, `0x41251068`, `0x41251090`, `0x41251594`.
- **Static frame**: `0x4125AF14(0,0)` reads `*(0xA029C9688)` = `0xA02D23704` = (6048, 4032). The forward transform scales its point to this frame.
- **Stock values of the family function by type** (jump table `0xA02D264E0`, index = type − 1, 23 targets; decoded again 11:53 UTC): 1 → 6. 2, 3, 4, 8 → area 5: 3; area 4 with field < 2: 5; area 4 with field ≥ 2: 4; else 0. 5 → 2. 6, 9, 11, 13 → area 5: 3; area 4: 2; else 0. 7 → 0. **10, 12 → 2.** 14 → 0. 15, 16, 17 → area 1: 1; else 0. 18, 19, 20 → 0. 21, 22 → 8. 23 → 7. Type 0 or type > 23 → 0. Correction of the first text: type 8 is with the types 2, 3 and 4, not with 6, 9, 11 and 13.
- **2 tables, one record per family** (static, 11:53 UTC). Table B at `0xA02D26814`, 2 × i16: f 0 to 3 → (1, 1); f 4, 5 → (1, 3); f 6 → (3, 3); f 7 → (3, 6); f 8 → (3, 24). Table A at `0xA02D267F0`, 2 × u16: f 0 → (0, 0); f 1 → (1032, 688); f 2 → (0, 304); f 3 → (1032, 892); f 4 → (0, 314); f 5 → (0, 386); f 6 → (4, 2); f 7 → (4, 10); f 8 → (4, 46). `0x4125DCC4(f)` and `0x4125DCDC(f)` give the address of the record of the family in table A and in table B. `0x4125DCF4(spec, f, out)` computes, for each of the 2 words of the spec, out = spec x B[f] + A[f] (in the unit of the spec; the unit is not read).
- **What family 0 does in the 9 callers** (static, 11:53 UTC). 6 callers read table B only: the 2 transforms, `0x4124FD54`, `0x4125145C`, `0x412514B0` and `0x412515A0`. For them family 0 and family 2 are the same. 3 callers read table A too: `0x41250D10` and `0x412510B0` through `0x4125DCF4`, and `0x41250EA4` through `0x4125DCC4`. The functions start at `0x41250CE8`, `0x41251014` and `0x41250E30`. Family 2 adds 304 to the second word of the spec there, and family 0 adds 0. So the family site changes the result of these 3 functions for type 10 or 12 in area 4. z63patch makes the same change at its 7 family callers (reported by z63patch: "family 0 for open gate, area 4, plan 10/12 or 11/13").

The stock descriptor of the size function for a plan of type 10 or 12 (6K N-RAW; areas 1, 4 and 5 give the same words):

| Word | Value | Word | Value |
| --- | --- | --- | --- |
| F[0], F[1] | 1920, 1080 | F[18..21] | 1920, 1080, 1920, 1080 |
| F[6], F[7] | 6048, 3402 | F[36..39] | 6064, 3432, 6064, 3432 |
| F[8], F[9] | 1920, 1080 | F[50], F[51] | 6064, 3432 |
| F[10], F[11] | 8, 14 | the other words | 0 |

Other types: 11 and 13 (4K movie) have F[6..7] = 4032 x 2268, F[10..11] = 4, 10, F[38..39] = 4040, 2288. Type 5 has planes of 5376 x 3024. Types 6 and 9 have planes of 3840 x 2160. So types 5, 6 and 9 are not the 6K N-RAW movie. Photo (type 0) has F[0..1] = 6048 x 4032, F[6..7] = 6064 x 4040, F[50..51] = 6064 x 4040.

The stock geometry for types 10 and 12 in the areas 4 to 7:

- **Forward**: the point goes to the full frame 6048 x 4032. Then a 16:9 window: height 4032 − 9 x 6048 / 16 = 3402 rows, so the code subtracts 630 / 2 = 315 rows from y. Area 8 gives 1:1 and area 2 gives 5:4. Then the merge `0x4124ECD0`.
- **Inverse**: the code computes 2W/3 − H (W = F[0] = 1920, H = F[1] = 1080, so 200 rows) and adds half of it (100 rows) to y. The height becomes 2W/3 = 1280 rows: the 1080 rows are in the middle of a 1280-row frame. Then the merge `0x4124FB04`.

## 2. The 5 sites

| Bit | Name | Site | Stock word | Replaced instruction | The hook does, for type 10 or 12 in area 4 |
| --- | --- | --- | --- | --- | --- |
| 16 | `af_crop_fwd` | `0x4124EC54` | `62010054` | `b.hs 0x4124EC80` | a branch to the merge `0x4124ECD0`, with no crop |
| 17 | `af_crop_inv` | `0x4124FA98` | `e2010054` | `b.hs 0x4124FAD4` | a branch to the merge `0x4124FB04`, with no crop |
| 18 | `af_family` | `0x4125DC20` | `e803002a` | `mov w8, w0` | w0 = 0, then `ret` |
| 19 | `af_plane_fwd` | `0x4124EBE0` | `ec024079` | `ldrh w12, [x23]` | the 4 heights of the planes at sp + 0x100 become 1280 |
| 20 | `af_plane_inv` | `0x4124F93C` | `e8bbc279` | `ldrsh w8, [sp, #0x15c]` | the same |

- The 2 plane sites are the instructions after the 2 calls of the size function (`bl 0x4124EBDC` and `bl 0x4124F938`). The descriptor is at sp + 0x100.
- The stock path of each site: the hook runs the replaced instruction, then branches to `0x4124EC58` or `0x4124EC80` (forward crop), `0x4124FA9C` or `0x4124FAD4` (inverse crop), `0x4125DC24`, `0x4124EBE4`, `0x4124F940`. The builder has 13 post-site guards for the words around these targets (31 guards in all).
- The gate is the same as for the other sites: the bit in `hook_enable` at `OG_CTRL + 0x44`, `safe_mode` = 0, the 2 magic words. A site that is off, or a plan that is not type 10 or 12 in area 4, gives the stock instruction.
- The plane sites check the shape of the descriptor before a store: 1920 at +0x00; 1080 at +0x02, +0x12, +0x26, +0x2A; and 4032 or 3402 at +0x0E. Then the 4 words 1080 become 1280.
- The 2 crop sites have live flags. The hook saves NZCV in x18 and puts it back on the stock path. Only x16, x17 and x18 are dead there.
- A conditional branch reaches ±1 MiB. The cave (`0x40AA7D00`) is 8 MiB from the AF targets. So the flags select a local label, and an unconditional `b` goes to the target.

## 3. The rule, and what is not in the rule

- **The rule**: plan type ∈ {10, 12} and area == 4. The same rule is in the 2 crop sites, the 2 plane sites and the family function.
- **The site `ce` is not part of design P.** `ce` (`0x4125E0A8`, the `b 0x4125E6A4` of the types 10 and 12 block of the size function) was already the twin of the size value site of z63patch (reported by z63patch: `g10_t_d78c`, w20 from 0xD68 to 0xFC8, so 3432 to 4040). The ZR hook also sets w15 from 3402 to 4032. With `ce` on: F[7] = 4032, F[11] = 4, F[34..39] = (0, 0, 6064, 4040, 6064, 4040), F[50..51] = 6064, 4040. `ce` acts for the types 10 and 12 in **every** area (it has no area check).
- **Difference Z6III C 2.01 against ZR C 2.00**: the size presets of the Z6III have `mov w13, #0xfc0` (4032 active rows for 6K). The ZR sets `mov w15, #0xd4a` (3402) and `mov w14, #0x17a0` (6048).
- **The family site acts on all 9 callers**: each caller of the family function gets 0 for type 10 or 12 in area 4. 6 callers read table B only and do not change. 3 callers read table A too: with family 2 they add 304 to the second word of the spec, with family 0 they add 0 (section 1). What the 3 functions do with that result is not read.
- **The 6 other callers of the size function** get the stock descriptor, with the change of `ce` only.

## 4. The Z6III twins (reported by z63patch)

| Z6III | ZR |
| --- | --- |
| size consumers `0x4104E528`, `0x4104F1A8` | `bl 0x4124EBDC`, `bl 0x4124F938` (the ZR hooks are at the next instruction) |
| crop `0x4104E5A4`, `0x4104F2E0` | `0x4124EC54`, `0x4124FA98` |
| family entry `0x4105D31C` | `0x4125DC20` |
| family calls in the transforms `0x4104E67C`, `0x4104F220` | `0x4124ED44`, `0x4124F9BC` |
| `0x4105D2E0` | `0x4125DBE4` |

The AF set of z63patch has 49 records in 10 groups. Its rule: area 4 and types 10, 12 at 6K or 11, 13 at 4K, only when open gate is live.

| Group | Records | In the ZR |
| --- | --- | --- |
| consumers in the transforms (2 size, 2 family, 2 of `0x4105D2E0`) | 6 | the 2 size consumers = the plane sites; the family calls = the family entry site; the 2 other calls are stock |
| producers (the 10 calls of the 2 transforms: a plan copy with the sentinel area 0x80000004 skips the crop) | 10 | not used: the ZR hooks are at the 2 crop sites |
| family callers | 7 | covered by the entry site (not read one by one) |
| AF local area | 2 | no ZR twin found |
| AF grid | 13 | no ZR twin found |
| AF class | 2 | no ZR twin found |
| zoom area getter | 5 | no ZR twin found |
| zoom display bounds | 2 | no ZR twin found |
| display size | 1 | partial twins `0x4125B284`, `0x4125B30C` only |
| lit AF points | 1 | no ZR twin found |

So 26 sites of 7 groups are not in a ZR design, and the 23 playback records of z63patch are not mapped.

## 5. The build

- `og_hooks.S`: the macros `AF_GATE`, `AF_PLAN_6K`, `AF_PLANES` and the 5 hooks. The Design P block is after `.Lmode_done: ret` of the mode hooks, before the data.
- `tools/zr_opengate_patch.py`: 5 `HookSpec`s, the group `af`, 9 resume symbols, 13 post-site guards, the counter `hit_counter_af` at +0x50. `CTRL_BLOCK_LEN = 0x54` (21 words). `ALL_HOOK_MASK = 0x1FFFFF`.
- `tools/zr_ram_injector.py`: the control block of 84 B. The 2 pages `0x4124E000` and `0x4124F000` come into the staging automatically from the hook addresses: 14 remap page pairs, 46 padding pages, 8 passes of 188416 B.
- `tools/zr_usb_send_plan.py` and `tools/zr_b5_live_hooks.py`: the counter `af` at word 20. A new test compares the 3 lists (builder, sender, emulator tool).
- `tools/zr_usb_session.py`: the text of the counter read (84 B).
- `tools/zr_ram_injector_apply.py` and `tools/zr_video_record.py` (after TH23 r02): the emulator refuses a plan that does not remap every page of the bundle, before the VM starts (`bundle_pages`, `plan_pages_missing`).

The counter is one for the group: `hit_counter_af` at `OG_CTRL + 0x50` (byte 80), word 20. Order of the counters: t5, cc, inner, plan, ce, cd, nrmt, crop, nctg, proxy_main, cap, mode, plan_block, af.

### Tests (test first)

`tests/test_zr_opengate_patch.py` has 12 tests. 3 tests more came after TH23 (2 for the plan and bundle guard, 1 that the emulator tool refuses). The new test `test_design_p_af_geometry_in_unicorn` runs the real firmware code of the 2 transforms with the cave in Unicorn:

1. Stock values, at the crop site and at the merge.
2. The 5 sites on, and only them: the state at the merge is the state at the site. The run to the site counts 3 hits (the 2 plane sites and the family site); the run to the merge counts 5 (and the 2 crop sites). The planes are 1920 x 1280. The family is 0.
3. Each site alone acts, and only on its own part.
4. With `ce` on: the window is 6048 x 4032 and the readout is 6064 x 4040. The planes are 1280.
5. The other plans keep the stock geometry and count no hit of the group.
6. `safe_mode`, a block that is off, and a wrong magic give the stock geometry.
7. The whole transforms: with all sites on, the 6K N-RAW plan gives another result than stock; the other plans give the stock result.

The other tests that changed: the per-site mask test (21 bits, 5 new calls), the adversarial control page test (it runs the AF calls too), the mask text test (0x1FFFFF, the offset 0x50, the group `af`, "0x200000" is refused), the bundle test, the injector tests (0x54, 0x1FFFFF), the sender tests, the session tests.

### Defects that the tests found

1. `AF_GATE` put the magic constant into x16, its base register. The next read was at `0x4F473336`. The macro loads the base again after the compare.
2. The plan rule tested the whole register after the shift, not bit 0. So type 11 matched also. The macro tests bit 0 now.
3. 2 words in the builder were not the words of the firmware (a guard and a site word). The builder refused the bundle. A script that compares every site word and every guard with the firmware file shows all OK.
4. The Design P block was between `.Lmode_body` and `.Lmode_done: ret`. So the body of the mode hooks fell into the AF code. The test on the camera-path selector stopped at an invalid read. The block is after the `ret` now.
5. The full suite found 2 lists with no `af` entry: the sender and the emulator tool. The emulator tool also packed 20 words into the format of 21, so its next VM run had failed at the write of the control block.
6. With the new bundle as the live bundle, one injector test had a fixed input (`limit_page=160`) that leaves only 14 padding pages for 14 staged pages. The builder refuses that for a correct reason. The test computes the limit from the number of the staged pages now.
7. In the run list of TH23 I paired a plan of design N with the bundle of design P (section 8). The final proof of the emulator tool saw it after the flow. The tool refuses that pair before the VM starts now.
8. The note said that type 8 has the family of the types 6, 9, 11 and 13. The jump table puts type 8 with the types 2, 3 and 4. The test table of the family has the rows for the types 3, 4, 8, 9, 14 to 22 now, and the firmware code in Unicorn confirms each value.

### Lessons

- **Unicorn 2**: `emu_start(begin, until)` does not always stop at `until` when a later run on the same machine names an address before the one of an earlier run. An address-range code hook that is deleted and added again at the same address does not fire again. The robust pattern: one persistent range hook for each stop address, installed when the machine is built, armed by a set; and an assertion that the PC is at the stop address.
- **Assembly**: a macro must not use its base register as a temporary. Code inserted before a label that a fall-through path uses breaks that path.
- **A listing with a filter drops instructions**: for "what does it read", print every instruction and cross-check each copied word with a script.

## 6. The numbers in Unicorn

Point (3024, 2016) px in a frame of 6048 x 4032, plan fields 0, type 10 in area 4. The values of the firmware are in 1/256 px; the table shows px. The forward transform gets its point (it is the input). The inverse transform makes its point with the lens helper `0x4124EE88`, which the test does not model. So the test compares the state at the crop site with the state at the merge for the inverse transform.

| Transform | Where | Size | Point (x, y) | Note |
| --- | --- | --- | --- | --- |
| forward | crop site: stock and design P | 6048 x 4032 | 3024, 2016 | the full frame |
| forward | merge, stock | 6048 x 3402 | 3024, 1701 | the 16:9 window: y − 315 |
| forward | merge, design P | 6048 x 4032 | 3024, 2016 | no crop |
| inverse | crop site, stock | 1920 x 1080 | 957.12, 635.15 | the plane |
| inverse | merge, stock | 1920 x 1280 | 957.12, 735.15 | y + 100 rows |
| inverse | site = merge, design P | 1920 x 1280 | 957.12, 635.34 | no crop |

- The words of the firmware: forward at the merge with design P: (0xFC000, 0x17A000, 0x7E000, 0xBD000) = size y, size x, y, x. Forward at the merge in stock: (0xD4A00, 0x17A000, 0x6A500, 0xBD000). Inverse at the site = at the merge with design P: (0x27B56, 0x50000, 0x3BD1E, 0x78000) = y, height, x, width. Inverse at the site in stock: (0x27B27, 0x43800, 0x3BD1E, 0x78000); at the merge in stock: (0x2DF27, 0x50000, 0x3BD1E, 0x78000).
- With `ce` on also, the inverse point is y = 0x27E63 (638.39) at the site and at the merge. The lens helper reads the descriptor, and `ce` changes the words 36 to 39 and 50 to 51 of it. The forward point does not change: it is the input.
- Check script: local `afnotecheck.py`, decoded numbers only (run before 11:35:11 UTC).

## 7. Plans

Folder `build/ram-injector-mask-` + name. Each plan has 33 writes, 1545 packets and 1574145 bytes (design N: 31 writes, 1601 packets, 1631485 bytes). The dry run of `tools/zr_usb_send_plan.py --stage all` passes for the 3 plans.

| Plan | Mask | Sites | `plan_sha256` |
| --- | --- | --- | --- |
| `p-all` | 0x1FFFFF | the 21 sites = `n-all` + `af` | `49f4371d0fc1614d2eb688c8bb63068e67c7cc5580a547ff7df153788623bc87` |
| `p-noblock-af` | 0x1F7FFF | 20 sites = `n-noblock` + `af` | `0229590dd457d8b696e45812c6d6bd883828eeefdc5d5fca91d003bc8b631df7` |
| `p-mode-af` | 0x1F6000 | 7 sites = `n-mode` + `af` | `75f45e58ae662c741600312c131333c6c48b286f25ea5f3046fb3dd3fd7cad92` |

- 2 plans more are for the emulator only (no camera round is planned with them): `p-old13-af` (0x1F1FFF, the 13 old sites and `af`) `e29417f0ac0138dca0b10d606d28a7b7e434161cc9a3d4642fd4e21856fa3729` and `p-old13` (0x1FFF, the 13 old sites in the new cave) `3729b68d5e330947de2aa01c5e428edd7d5b6eb8ceda1f18eecf753e27a01ffd`.
- The bundle of design P is `build/og-bundle` (cave 2712 B, sha256 `5552970755790808b8a4df03484dacc5bb79815af97c3b39ba8d0553c878a689`). The design N record in it has the same digest as in design N: `6809dad318532dc70fe2a8c1918a1dbb95dc583c19b9807db1a2473135f92778`.
- The bundle of design N is in `build/og-bundle-design-n-20261206`. The 4 folders `n-all`, `n-noblock`, `n-mode` and `n-old13` are not rebuilt. Their hashes are those of `design-n-build-20261206.md`.
- The remap request table has a fixed layout: it starts at stub + 0x400 and the chain fields start at stub + 0x500. So it has 256 B: a head of 8 B and up to **15 page pairs** of 16 B. Design P uses 14. **One page is free.** A design with 2 or more new pages (the 26 other AF sites are in other pages) needs a change of the table layout of the stub first.

## 8. Emulator TH23 and TH23b

`runs/th23.runlist`, 2 lines. Start after the clock read 11:47:46 UTC. Line 1 ended 11:51:28 UTC, line 2 ended 11:54:46 UTC. Hooks active from the start (deferred chain, as TH20 to TH22). The bundle is `build/og-bundle` (design P).

| Line | Plan | Mask | Result |
| --- | --- | --- | --- |
| r01 | `p-old13-af` (for the emulator only) | 0x1F1FFF | **pass**: 6060 x 4040, 40 jobs, 0 rejects, R3D NE clip 135806464 B, 1.5 s. `af` **7605** hits; `t5` 6, `cc` 1177, `inner` 78, `plan` 1287, `ce` 1896, `nrmt` 31, `crop` 31, `nctg` 1, `proxy_main` 1, `cap` 1, `mode` 0, `plan_block` 0 |
| r02 | `n-old13` | 0x1FFF | **not valid**: a plan of design N with the bundle of design P. The flow ran (34 jobs, 0 rejects), then the final virtual fetch proof failed: `hook 0x4124ec54 (af_crop_fwd) reads 62010054, not the patch` |

- The control TH22 r01 (`n-old13` with the bundle of design N): 6060 x 4040, 40 jobs, 0 rejects, R3D clip 135806464 B; `cc` 1193, `plan` 1303, `ce` 1922. The line with the 5 AF sites gives the same clip and the same jobs. The AF sites run in the video flow of the emulator: 7605 hits.
- Cause of r02: my run list paired a plan with another bundle. A plan holds its own page copies, and the plan of design N has no copy of the pages `0x4124E000` and `0x4124F000`. The tool saw it at its final proof. **The emulator tool refuses such a pair before the VM starts now**: `plan_pages_missing` in `tools/zr_ram_injector_apply.py`, called by `tools/zr_video_record.py`, with 3 tests. For the camera there is no such pair: the sender reads the plan folder only. With the design N plans in the emulator, the bundle `build/og-bundle` must be the design N bundle.
- TH23b (`runs/th23b.runlist`, 1 line; start after the clock read 12:01:56 UTC, end 12:05:40 UTC): the control with the right pair. `p-old13` (0x1FFF, the 13 old sites in the new cave, built from the new bundle; for the emulator only, `3729b68d...`): **pass**. 6060 x 4040, 41 jobs, 0 rejects, R3D clip 135806464 B; `af` 0; `cc` 1187, `plan` 1297, `ce` 1913. So the old path in the new cave gives the same result as TH22 r01, and the 5 AF sites change no job and no clip size.

A pass says: in software the AF sites act 7605 times in the video flow, and the stream has no fault. The emulator has no real sensor and no lens data for the AF. It says nothing about the camera.

## 9. Reading (not proved by a camera run)

- Design N addresses the sensor window (the image is 6048 x 4032). Design P addresses the AF geometry (the AF module sees a 6048 x 4032 frame with planes of 1920 x 1280 and no crop).
- A camera fact fits. On 2026-12-06 (case A, round C2, 04:45 to 05:05 UTC) `ce` alone gave a wide live view for 1 to 2 seconds. Then the live view stopped at the first focus attempt (`notes/sessions/2026-12-06-hook-bisect-camera.md`). `ce` changes the descriptor of the size function for the types 10 and 12, and the lens helper of the inverse transform reads that descriptor. So the AF path is a candidate for the stop. This is a reading, not a proof.
- The camera rounds of design M stopped at the start of the video live view. The emulator has no lens data for the AF. So only the camera can show if design N, design P, or both stop that freeze.

## Limits

- No camera run. The emulator shows the AF sites in a stream that has a stock sensor input (TH23 r01): no fault, 7605 hits. It does not show the geometry on the sensor image.
- 26 AF sites of z63patch (local area, grid, class, zoom area, zoom bounds, display size, lit AF points) have no ZR design. The 23 playback records are not mapped.
- The 3 functions `0x41250CE8`, `0x41251014` and `0x41250E30` get family 0 for type 10 or 12 in area 4. Their result changes (no added 304). Direct callers (static, 11:54 UTC): `0x41250CE8` has 4 call sites in `0x41250D50..0x41250E30`; `0x41251014` has 7 (2 in `0x40FC2738` and `0x40FC274C`, 1 at `0x410C7BFC`, 4 in `0x41251140..0x4125117C`); `0x41250E30` has 9 (4 in `0x40FCEFD8..0x40FCF1C0`, 4 in `0x41250F6C..0x41250FA8`, 1 at `0x412510F0`). What these callers do with the result is not read.
- The lens helper `0x4124EE88` is not modelled. The value 0x27B56 is a recorded value of the firmware with the planes at 1280, not a computed value.
- The remap table of the stub takes 15 page pairs. Design P uses 14. The plans of the next sites need a wider table, or fewer pages.

## Next

1. The camera rounds of design N need the approval of the owner: `approve the design n camera rounds` (N1 `n-all`; only if N1 stops: N2 `n-mode`, then N3 `n-noblock`).
2. The camera rounds of design P need their own line: `approve the design p camera rounds`. P1 `p-all` if `n-all` is alive and the AF area is 16:9. `p-mode-af` or `p-noblock-af` if only `n-mode` or `n-noblock` is alive.
3. Read the 3 functions `0x41250CE8`, `0x41251014` and `0x41250E30`: their callers are known (section 1), their use of the result is not. What does the added 304 mean? Then map the 26 other AF sites and the playback records.
