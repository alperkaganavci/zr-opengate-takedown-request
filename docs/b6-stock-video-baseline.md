# Stock Nikon ZR C 2.00 Video Baseline (`B6.0` and `B6.1`)

- **Date:** 2026-11-29
- **Scope:** Stock firmware C 2.00 (`eg2210_0200i0.b`) inside `zr-qemu`. Zero camera commands, zero USB access, and zero firmware edits on disk.
- **Safety fixtures active:** `zr-sd-empty-fixture=on`, `pcie-empty-fixture=on`, zero firmware files on the virtual NVMe card, and tripwires `0x405CEF0C` and `0x405CF500` armed.

## 1. B6.0 Summary (`MMU` Page-Table Allocator Reserve)

- Proof in [mmu-allocator-proof.md](mmu-allocator-proof.md) and [test_mmu_allocator_proof.py](../tests/test_mmu_allocator_proof.py) establishes the control-block reserve at `OG_CTRL_ADDR = 0xA065CF000` (pool page `191`).
- Setting `mmu_ctx.total_pool_pages = 191` (`0xA05AD53A0 + 0x10`) and bitmap bit `191` (`0xA05AD53CB |= 0x80`) keeps every C 2.00 ascending pool allocator below page `191`.
- Headroom during boot and video bring-up is `174` free pages out of `191`.

## 2. Root Causes Fixed for Stock Video Bring-Up (`B6.1`)

1. **Virtual-clock hardware status pulses:** `StatusPulseDriver` previously paced `bank1`, `aux0`, `aux1`, `global0_bit26`, and `global0_bit10` on host wall clock time. Under QEMU TCG slowdown, it emitted multiple pulses inside one `33.3 ms` frame and pulsed while QEMU was stopped. Adding `virtual_clock=True` against `runtime-clock-state` (`virtual_ns`, `running`) restored `100 Hz` virtual pacing with zero catch-up bursts.
2. **Channel 2 audio serial drain and settle timing:** Switching to Video mode transfers thousands of Channel 2 PIO words (`3,207` register writes, `8,681` program words across `39` bursts). Skipping redundant scanout QOM reads and file scans during active bursts and waiting for Channel 2 idle plus supplier setup prevented premature `stop_stream` calls (`0x41093294`).
3. **Clean-room read-only `exFAT` audit:** [zr_video_fixtures.py](../tools/zr_video_fixtures.py) audits the virtual NVMe card with `losetup --read-only`, `fsck.exfat -n`, and a pure-Python read-only `exFAT` / `ISOBMFF` parser with zero root mounts.
4. **Safe `zr_vm.py` swap cap flag:** Fixed `argparse` inheritance in [zr_vm.py](../tools/zr_vm.py) so `--max-swap-used-mib 8192` before the subcommand is preserved.

## 3. Verified B6.1 Run Receipt (`b61v3`)

- **Runner command line:** `--flow upstream --selector-half --lifecycle @WORK@/c200_lifecycle_points.json`
- **Overall verdict:** `passed = True`, `fault_hit = None`, `tripwire_hit = None`, `unknown_count = 0` (`zr-noble` stopped cleanly after exit).
- **Execution time:** `300.4643 s` host, `156.8773 s` virtual.
- **Workflow phases (fact):**
  - `ui_visible`: `18.876 s` virtual (`parsed_selector57 = 2`).
  - `photo_ready`: `37.601 s` virtual (`raw_frames = 29`).
  - `after_selector57_settle`: `51.479 s` virtual (`parsed_selector57 = 1`, `audio_reg_writes = 1097`).
  - `menu_configured`: `83.253 s` virtual (`M`, `R3D NE 12-bit`, `6.0K 29.97p`).
  - `liveview_streaming`: `141.881 s` virtual (`raw_frames = 34`, `raw_video_frames = 4`, `audio_reg_writes = 3183`).
  - `rec_started`: `145.475 s` virtual (`raw_frames = 82`, `raw_video_frames = 52`).
- **Callbacks (fact):**
  - `app_video_started_callback` (`0x40F74660`): `result = 0`, `actor_state = 5`, `actor_selector = 0` at `143.5521 s` virtual.
  - `app_video_stopped_callback` (`0x40F746B4`): `result = 0`, `actor_state = 7`, `actor_selector = 1` at `155.8604 s` virtual.
  - Recorded virtual duration: `12.3083 s`.
- **Pipeline, audio, and `Wave5` counters (fact):**
  - `raw_pipeline_state`: `frames = 200`, `video_frames = 170`, `bytes = 1,207,016,550`, `rejects = 0`.
  - `audio_serial_peer`: `batches = 6,916`, `words = 30,551`, `register_writes = 3,207`, `register_reads = 61`, `program_writes = 8,681`, `fault = ""`.
  - `serial5` PCM: `198` blocks (`14,598,144` bytes), `stale_retries = 0`.
  - `wave5_vpu_state`: `commands = 66`, `completions = 66`, `rejects = 0`, `input_bytes = 84,602,880`, `output_bytes = 61,903`.
- **Card and container audit (fact):**
  - `fsck.exfat -n`: exit `0` (`/dev/loop0: clean. directories 5, files 4`).
  - `DCIM/100NIKON/DSC_0001.R3D`: `116,391,424` bytes, `ISOBMFF` (`ftyp`, `moov`, `free`, `mdat`), `tkhd` `6060x3410`, sample entry `NR3D` `6060x3410`.
  - `DCIM/100NIKON/DSC_0001.MP4`: `131,088` bytes (`ftyp`, `moov`, `free`, `mdat`).
  - `DCIM/100NIKON/NC_FLLST.DAT`: `122,880` bytes. `NIKON001.DSC`: `512` bytes.

## 4. Recording Pipeline Observer Hits (`B6.2` Map Inputs)

Every geometry observer hit in `b61v3` executed once on stock C 2.00 (`0xA03...` addresses omitted where not needed):

- `0x4125DE80` (`diag_cluster_e_entry`, `lr = 0x41251598`)
- `0x4125FCA0` (`diag_cluster_d_entry`, `lr = 0x4125CB08`)
- `0x4125F3A0` (`diag_cluster_c_fallback`, `lr = 0x4125508C`)
- `0x40F30B4C` (`diag_table5_entry`, `lr = 0x40F30ACC`)
- `0x4125E098` (`diag_cluster_e_3432_b`, `lr = 0x41251598`)
- `0x4125D980` (`diag_plan_height_6064x3432`, `lr = 0x4125DB70`)
- `0x4125F484` (`diag_inner_6060x3410`, `lr = 0x41255CD8`)
- `0x412A0730` (`diag_nrmt_6060x3410`, `lr = 0x4129F9AC`)
- `0x412A1538` (`diag_crop_6048x3402`, `lr = 0x412A0C68`)
- `0x40707E40` (`diag_nctg_height_3402`, `lr = 0x4070757C`)
- `0x4070843C` (`diag_proxy_main_6048x3402`, `lr = 0x4070757C`)

Observers in `RECORD_PIPELINE_OBSERVERS` that did not hit (`0` hits) in this run: `diag_cluster_c_primary`, `diag_size_6048x3402`, `diag_cluster_e_3432_a`, `diag_raw_dim_ebc70c`, `diag_raw_dim_f09508`, `diag_raw_dim_f0c9b0`, `diag_raw_dim_f15a58`, and `diag_pool_slot_151800`.

## 5. Offline Verification

- `.venv/bin/python -I -m pytest -q tests/`: `210 passed`.
- `.venv/bin/python -I tools/ip_guard.py --all-tracked`: `0` violations.

## Limits

The emulator has no model of the sensor, the image processor, or the encoder. A pass proves the software path only.
