# Pre-Camera Readiness Report (`C 2.00` 6K 3:2 Open-Gate)

## 1. Result and Scope

- **Result:** All emulator qualification stages (`B6.0`, `B6.1`, `B6.2`, `B6.3`, `D4`, pure RAM-only `IA1`–`IA4` on plan schema 1, and `IA5` on plan schema 2) passed on Nikon ZR firmware `C 2.00` inside `zr-qemu`. For `IA5`, 4 of 6 lines pass with the final tools. The other 2 pass with the same plan files and the tools before. With the final tools they stopped in 4 of 4 attempts in the menu navigation of the harness. The cause is not confirmed (`IA5` section). Plan schema 2 is the design as built (review 2026-12-04, `docs/ram-injector-review-20261205.md`). Schema 1 is superseded: it wrote through `0x8000_` aliases, and `F033` makes no copy for them.
- **Test boundaries:** Zero commands went to the physical camera. Zero USB transfers ran. No firmware package on disk changed.
- **Safety stop:** This report stops before container repack and before any camera action.

> The emulator has no model of the sensor, the image processor, or the encoder. A pass proves the software path only.

## 2. Stage Evidence Summary (Facts)

### `B6.0` — Static `MMU` Page-Table Pool Reserve

- Proof files: [mmu-allocator-proof.md](mmu-allocator-proof.md) and [test_mmu_allocator_proof.py](../tests/test_mmu_allocator_proof.py).
- The `C 2.00` page-table allocator (`0x40172B88`) reads `mmu_ctx` at `0xA05AD53A0`.
- Schema 2 (as built) reserves pool pages 128 to 191: `mmu_ctx.total_pool_pages = 128` and bitmap bytes 16 to 23 = `0xFF`. Page 191 holds `OG_CTRL_ADDR = 0xA065CF000`. Pages 128 to 190 hold the injector plan.
- All `B6.3` and `D4` runs verified `mmu_ctx.total_pool_pages == 191`, `used_pages == 17`, and `page_191_allocated == True`.

### `B6.1` — Stock `C 2.00` 6K `R3D NE` Baseline (`b61v3`)

- Report and receipt: [b6-stock-video-baseline.md](b6-stock-video-baseline.md) and `build/zr-qemu/runs/b61v3/r01-receipt.json`.
- Verdict: `passed = True`, `fault_hit = None`, `tripwire_hit = None`, `unknown_count = 0` (`300.4643 s` host, `156.8773 s` virtual).
- Callbacks: `app_video_started_callback` (`0x40F74660`) `result = 0`, `app_video_stopped_callback` (`0x40F746B4`) `result = 0`, `recorded_virtual_seconds = 12.3083`.
- Card audit: `fsck.exfat -n` clean, `DSC_0001.R3D` `116,391,424` bytes, `tkhd` `6060x3410`, `NR3D` `6060x3410`, `DSC_0001.MP4` `131,088` bytes.

### `B6.2` — Open-Gate Hook Map and Unit Verification

- Implementation: [og_hooks.S](../patches/c200_opengate/og_hooks.S), [zr_opengate_patch.py](../tools/zr_opengate_patch.py), and [test_zr_opengate_patch.py](../tests/test_zr_opengate_patch.py).
- All `13` ARM64 `XIP` hooks sit in a verified zero-filled `RX` cave (`1,208` bytes at `VA 0x40AA7D00`).
- Runtime control block (`OG_CTRL_ADDR = 0xA065CF000`, `68` bytes in schema 2) holds `magic = 0x4F473332`, `magic_inv = 0xB0B8CCCD`, `safe_mode`, and `11` hook counters.
- Hook targets: `table5_nraw_r3d` (`<= 30p`, `4032/3402` bitrate scaling), `cluster_c_select`, `cluster_c_374`, `cluster_c_fallback`, `inner_6060x3410`, `plan_6064x3432`, `cluster_e_6064x3432`, `cluster_d_ret`, `nrmt_6060x3410`, `crop_6048x3402`, `nctg_height_3402`, `proxy_main_6048x3402`, and `engine152c_cap_clamp` (`<= 0x8A0000`).
- Unicorn tests verify every hook function in both active mode and safe mode, including `73` random or corrupted control-page fills matching stock output byte for byte.

### `B6.3` — Patched 3:2 Open-Gate 6K `R3D NE` Recording (`b63`)

- Receipt: `build/zr-qemu/runs/b63/r01-receipt.json` (hooks injected in emulator RAM only).
- Verdict: `passed = True`, `injection_verified = True` (`13` hooks), `fault_hit = None`, `tripwire_hit = None`, `unknown_count = 0` (`205.7295 s` host, `126.0705 s` virtual).
- Control block (`ctrl_after`): `safe_mode = 0`, `hit_counter_t5 = 6`, `hit_counter_cc = 1163`, `hit_counter_inner = 78`, `hit_counter_plan = 1275`, `hit_counter_ce = 1877`, `hit_counter_cd = 0`, `hit_counter_nrmt = 31`, `hit_counter_crop = 31`, `hit_counter_nctg = 1`, `hit_counter_proxy_main = 1`, `hit_counter_cap = 1`.
- Callbacks: `app_video_started_callback` `result = 0`, `app_video_stopped_callback` `result = 0`, `recorded_virtual_seconds = 12.4392`.
- Pipeline: `engine152c` `6060x4040` (`capacity = 9043968`, `jobs = 41`, `acks = 41`, `rejects = 0`), `video_raw_transport` `submitted = 6064x4040`, `crop = (2, 0)`, `receiver = 6060x4040`, `encoder_rejects = 0`, `decoder_rejects = 0`, `wave5` `66/66` completions (`rejects = 0`).
- Card audit: `fsck.exfat -n` clean (`0` firmware files), `DSC_0001.R3D` `135,806,464` bytes, `tkhd` `6060x4040`, `NR3D` `6060x4040`, `nrmt_crop_area` `{left: 6, top: 4, width: 6048, height: 4032}`, `active_dimensions` `6048x4032`, `NCTG` `9783` bytes.

### `D4` Part A — Safe-Mode Stock Fallback (`d4v5`)

- Receipt: `build/zr-qemu/runs/d4v5/r01-receipt.json` (13-hook bundle injected with `safe_mode = 1`).
- Verdict: `passed = True`, `injection_verified = True` (`13` hooks), `fault_hit = None`, `tripwire_hit = None`, `unknown_count = 0` (`200.8373 s` host, `122.3049 s` virtual).
- Control block (`ctrl_after`): `magic = 0x4f473332`, `magic_inv = 0xb0b8cccd`, `safe_mode = 1`, and all `11` hook counters `== 0`.
- Callbacks: `app_video_started_callback` `result = 0`, `app_video_stopped_callback` `result = 0`, `recorded_virtual_seconds = 13.0992`.
- Pipeline: `engine152c` `6060x3410` (`capacity = 7749632`, `jobs = 40`, `acks = 40`, `rejects = 0`), `video_raw_transport` `submitted = 6064x3432`, `crop = (2, 10)`, `receiver = 6060x3410`, `encoder_rejects = 0`, `decoder_rejects = 0`, `wave5` `84/84` completions (`rejects = 0`).
- Card audit: `fsck.exfat -n` clean (`0` firmware files), `DSC_0001.R3D` `116,391,424` bytes, `tkhd` `6060x3410`, `NR3D` `6060x3410`, `nrmt_margins` `{left: 6, top: 4, right: 6, bottom: 4}`, `nrmt_crop_area` `{left: 6, top: 4, width: 6048, height: 3402}`, `active_dimensions` `6048x3402`, `NCTG` `9783` bytes.

### `D4` Part B — Firmware Version Page (`d4v2/r02`)

- Receipt: `build/zr-qemu/runs/d4v2/r02-receipt.json` (active 13-hook bundle injected with `safe_mode = 0`).
- Verdict: `passed = True`, `injection_verified = True` (`13` hooks), `fault_hit = None`, `tripwire_hit = None`, `unknown_count = 0` (`109.0487 s` host, `44.4519 s` virtual).
- Navigation: `15` key steps reached Setup Tab `4`, Row `50`, and hit `page_pin_hit` at `VA 0x405CE554` (`cpu = 0`, `lr = 0x403be274`, `virtual_ns = 43.8602 s`).
- Visual screen capture (`screen-022-firmware_version_final.ppm`) shows the Firmware version menu (`C 2.00`) with the update button disabled (`zr-sd-empty-fixture=on`).
- Update tripwires `0x405CEF0C` and `0x405CF500` stayed armed with `0` hits.

### `IA1` — RAM-Only Plan Apply and Stub Chain

- Receipt: `build/zr-qemu/runs/ia1/r01-receipt.json`.
- Verdict: `passed = True`. All 20 P1–P7 writes read back byte-exact through the live MMU.
- The 404-byte stub chained to `0x4085A670` in about `0.2 s`. All 11 hook VAs fetched patched bytes. Untouched pages stayed stock. The trigger slot restored and the firmware continued.

### `IA2` — RAM-Only 3:2 Open-Gate Recording (`ia2/r01`)

- Receipt: `build/zr-qemu/runs/ia2/r01-receipt.json`, `injection.mode = ram-injector`. Review found and removed an accidental bundle pre-injection from the earlier runner.
- Verdict: `passed = True`, `fault_hit = None`, `tripwire_hit = None`, `Z9_UNKNOWN = 0`.
- The pure route used QTest apply and the mandatory deferred order: P1–P6 early, P7 and the chain after the visible idle UI.
- Callbacks: the stock zero-result start path committed actor state `6`; the zero-result stop path committed state `0`. Recording lasted `10.9417` virtual seconds. These read-only actor-state receipts replace unsafe breakpoints on remapped pages.
- Pipeline: `engine152c` `6060x4040` (`capacity = 9043968`, `jobs = 41`, `acks = 41`, `rejects = 0`), `video_raw_transport` `6060x4040`, zero encoder/decoder rejects, `wave5` `66/66` completions.
- Card audit: clean exFAT, `DSC_0001.R3D` `135,806,464` bytes, `tkhd`/`NR3D` `6060x4040`, `nrmt_crop_area` `{left: 6, top: 4, width: 6048, height: 4032}`.
- `cap_clamp` fired once at the expected capacity. The earlier REC-start timeout was a callback-measurement error, not a pipeline failure.

### `IA3` — RAM-Only Safe-Mode Stock Fallback (`ia3/r01`)

- Receipt: `build/zr-qemu/runs/ia3/r01-receipt.json`, `injection.mode = ram-injector`.
- Verdict: `passed = True`, `safe_mode = 1`, all 11 hook counters `== 0`, `fault_hit = None`, `tripwire_hit = None`, `Z9_UNKNOWN = 0`.
- Callbacks: committed actor states `6` (start) and `0` (stop), `10.9795` virtual seconds.
- Pipeline: `engine152c` `6060x3410` (`capacity = 7749632`, `jobs = 42`, `acks = 42`, `rejects = 0`), submitted `6064x3432`, crop `(2, 10)`, zero encoder/decoder rejects, `wave5` `66/66` completions.
- Card audit: clean exFAT, `DSC_0001.R3D` `116,391,424` bytes, `tkhd`/`NR3D` `6060x3410`, `nrmt_crop_area` `{left: 6, top: 4, width: 6048, height: 3402}`.
- Two menu-navigation attempts failed before recording. A conditional `RIGHT`/`LEFT` rail-focus recovery fixed the harness. It runs only after a tab key produces no tab change.

### `IA4` — RAM-Only Firmware Version Page (`ia4/r01`)

- Receipt: `build/zr-qemu/runs/ia4/r01-receipt.json`.
- Verdict: `passed = True`, `injection.mode = ram-injector`, `ram_injector.passed = True`, `fault_hit = None`, `tripwire_hit = None`, `unknown_count = 0` (`56.5978 s` host, `23.5062 s` virtual).
- The deferred chain returned to `0x4085A670`. Navigation reached the real Firmware version page at step 11 with the active plan installed.
- The page shows `C 2.00` and a disabled update entry. The page SHA-256 is `6b50b047f749b3f8af6ef66e87f01f19eb4f9b435df302ef0ba1af2d535f84c4`, byte-identical to the D4-qualified page.
- The page breakpoint did not fire after the chain. The RAM route accepts only this byte-exact D4 image as visual fallback proof. Tripwire and fault checks remain mandatory.

### `IA5` — Plan Schema 2, the Design as Built (2026-12-05)

- Plan SHA-256 `16fe19a8a2b874a21476748f350eab79f96a23fa8db95993af38aa88ad753017`. Receipts: `build/zr-qemu/runs/ia5/`, `ia5b/` and `ia5c/` (gitignored). The stopped reruns are `ia5c2/`, `ia5c3/` and `ia5c4/`. Review: `docs/ram-injector-review-20261205.md` (9 findings, 7 tool defects, residual risk, role checklist against z63patch).
- With the final tools (`ia5c`): the standalone route, the open-gate clip, the Firmware version page and the zeroed-control-block fail-safe passed.
- Same plan files, runs `ia5` and `ia5b` (tools before): the safe-mode clip and the open-gate clip with the first padding pass passed. With the final tools, these two lines stopped in 4 of 4 attempts (`ia5c`, `ia5c2`, `ia5c3`, `ia5c4`) in the menu navigation of the emulator harness, before any recording. The chain was correct each time, and the plan bytes were the same. The cause is not confirmed. Heavy jobs of other apps were on the Mac in `ia5c2`. In `ia5c4` the load records show no other heavy process.
- Every passed line has the remap proof: 5 split blocks with their L3 tables at pool pages `0xA06521000` to `0xA06525000` (below the limit 128), 11 hook pages that map their staging page, 20 checks through a walk of the live tables, `DONE` set, `CALLS = 1`, `FAILS = 0`, pool limit `128` with `22` used pages below the limit, reserve intact, trigger slot `0x4085A670`.
- Standalone route: baseline preconditions match (slot stock, `L1[2]` zero, limit 192, reserve bits zero, control block absent). Stub at pool PA `0xA06592000`, at the pool VA and at the fetch alias `0x80001000`. Chain to `0x4085A670` with arguments, stack and callee registers restored. The firmware continues.
- Open-gate clip: `DSC_0001.R3D` `135,806,464` bytes, `tkhd` and `NR3D` `6060x4040`, active `6048x4032`, `engine152c` capacity `9,043,968`, zero rejects.
- Safe-mode plan: all 11 hook counters zero, stock clip (`116,391,424` bytes, `6060x3410`, active `6048x3402`).
- Firmware version page: page SHA-256 `6b50b047f749b3f8af6ef66e87f01f19eb4f9b435df302ef0ba1af2d535f84c4`, equal to the D4 image. Zero tripwire hits.
- Control block zeroed after the chain: stock clip, zero faults.
- Zero faults, zero tripwire hits, zero `Z9_UNKNOWN`, and a clean exFAT check in every passed line.

## 3. Stock vs Open-Gate vs Safe-Mode Comparison

| Metric | Stock (`b61v3/r01`) | Open-Gate (`b63/r01`) | Safe-Mode (`d4v5/r01`) |
|---|---|---|---|
| Control mode | No hooks | `safe_mode = 0` (`13` hooks) | `safe_mode = 1` (`13` hooks) |
| Coded dimensions (`tkhd` / `NR3D`) | `6060x3410` | `6060x4040` | `6060x3410` |
| Active dimensions (`nrmt_crop_area`) | `6048x3402` | `6048x4032` | `6048x3402` |
| `engine152c` capacity | `7,749,632` B | `9,043,968` B | `7,749,632` B |
| `video_raw_transport` submitted | `6064x3432` | `6064x4040` | `6064x3432` |
| `video_raw_transport` crop | `(2, 10)` | `(2, 0)` | `(2, 10)` |
| `video_raw_transport` receiver | `6060x3410` | `6060x4040` | `6060x3410` |
| `DSC_0001.R3D` size | `116,391,424` B | `135,806,464` B | `116,391,424` B |
| Hook hit counters nonzero | N/A | `10` of `11` (`cd = 0`) | `0` of `11` |
| `fsck.exfat -n` clean | `True` | `True` | `True` |
| Faults / tripwires / `Z9_UNKNOWN` | `0 / 0 / 0` | `0 / 0 / 0` | `0 / 0 / 0` |

### RAM-only route comparison

| Metric | Open-Gate (`ia2/r01`) | Safe-Mode (`ia3/r01`) |
|---|---|---|
| Apply route | P1–P7 RAM plan, no `copy1` bundle injection | P1–P7 RAM plan, no `copy1` bundle injection |
| Control mode | `safe_mode = 0` | `safe_mode = 1` |
| Coded dimensions | `6060x4040` | `6060x3410` |
| Active dimensions | `6048x4032` | `6048x3402` |
| `engine152c` capacity | `9,043,968` B | `7,749,632` B |
| Encoder jobs / acks / rejects | `41 / 41 / 0` | `42 / 42 / 0` |
| `DSC_0001.R3D` size | `135,806,464` B | `116,391,424` B |
| exFAT / faults / tripwires / `Z9_UNKNOWN` | clean / `0 / 0 / 0` | clean / `0 / 0 / 0` |

## 4. Fact vs Inference and Unmodeled Hardware Risks

### Proven Facts (Software Path in Emulator)

- The `13` hooks in [og_hooks.S](../patches/c200_opengate/og_hooks.S) modify `6K` `R3D NE` (`<= 30p`) software geometry from `6060x3410` (`6048x3402` active) to `6060x4040` (`6048x4032` active) with zero pipeline rejections and clean `ISOBMFF`/`exFAT` container output.
- Setting `safe_mode = 1` or writing invalid magic at `OG_CTRL_ADDR = 0xA065CF000` reverts the software pipeline byte for byte to stock `6060x3410` (`6048x3402` active).
- Active hooks (`safe_mode = 0`) do not disrupt UI navigation to the Firmware version page (`VA 0x405CE554`) or trigger the update-from-card tripwires (`0x405CEF0C`, `0x405CF500`).
- Pure P1–P7 operation without bundle injection produces the open-gate clip in IA2. The trigger must be armed last, after the visible idle UI.
- During side-by-side diagnosis (`d4diag`), QEMU completed post-menu liveview frames at `15 Hz` (`66.7 ms`) while stock `C 2.00` allocated pool `0x11` (`ImgInfo`, `20` slots) at `30 Hz` (`33.3 ms`). Starting `rec_start` `>= 0.9 s` virtual after post-menu liveview begins drains pool `0x11` identically in stock and safe-mode firmware because stock `0x4115D000 -> 0x41241FE0` dereferences a `NULL` allocation. Starting `rec_start` immediately when liveview streams avoids this emulator cadence mismatch.

### Inferences and Unmodeled Hardware Risks

- **Sensor readout:** Physical full-sensor `6064x4040` timing, black-pixel clamping, and readout stability at `23.976p`, `25p`, and `29.97p` are unmodeled in QEMU.
- **Image processor and `RAW` encoder:** Physical `EXPEED 7` `ISP` bandwidth, pool `0x66` (`0x8A3400`-byte slot stride) hardware headroom under `6060x4040`, thermal load, and DMA bus limits are not proved by QEMU.
- **External container decoding:** Physical `R3D NE` and `N-RAW` pixel decoding in RED or DaVinci Resolve tools is not tested here.
- **Untraversed code paths:** `hit_counter_cd` stayed `0` in `b63` (the Cluster `D` hook is verified by Unicorn unit tests, not executed on the `6K 30p R3D NE` path). `ProRes RAW`, `N-RAW`, and frame rates above `30p` were not run in `B6.3`.

## 5. Safety Gates (`AGENTS.md` Rules 1–6) and Hard Stop

| Rule | Status |
|---|---|
| 1. No flash on Nikon ZR | Satisfied (`0` flashes, all runs in `zr-qemu`) |
| 2. No firmware decrypt, repack, or patch on disk without owner approval | Satisfied (`build/og-bundle/` used in RAM only, disk packages untouched) |
| 3. No camera command or USB contact without owner approval | Satisfied (`0` USB access, camera disconnected) |
| 4. Emulator boot and reach Firmware Update page (`VA 0x405CE554`) | Satisfied (`d4v2/r02` and pure RAM-only `ia4/r01`, tripwires armed, `0` hits) |
| 5. Do not plan a downgrade | Satisfied (targets `C 2.00` only) |
| 6. Reset all movie and photo settings to stock before returning to stock firmware | Recorded as mandatory pre-stock procedure |

**Hard stop:** Emulator qualification ends here. No container repack, camera command, or firmware load occurred. The camera package `docs/camera-step3-ram-injector.md` is NOT approved. Its first stage is 5 reads (`preconditions`). Each read needs the owner's explicit approval. Each RAM write stage (`inert`, `trigger`, `recover`) needs a separate explicit approval. Nobody tested `F033` on a ZR.
