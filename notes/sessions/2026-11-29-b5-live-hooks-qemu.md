# 2026-11-29-b5-live-hooks-qemu: B5 Live Open-Gate Hook Execution in `zr-qemu`

> Converted to a normal note on 2026-12-05. Origin: `.planning/quick/20261129-b5-live-hooks-qemu/`. The original text follows without changes. The metadata of the original file is at the end.

## Part 2: the result (former `SUMMARY.md`)

## B5 Live Open-Gate Hook Execution in `zr-qemu`

- **Date:** 2026-11-29
- **Status:** PASS (`passed: true`, `B5_RC=0`)
- **Receipt:** `build/zr-qemu/b5_live_hooks_receipt.json`
- **Host / Virtual Time:** `81.788 s` host, `54294928834` ns (`54.294929 s`) virtual
- **VM State:** `zr-noble` `Stopped`, `/tmp/zr-b5` deleted, zero camera/USB contact

### Configuration & Fixtures

- **ROM Subset (`VIDEO_ROM_IDS`):** 9 framed C 2.00 ROMs (including `0x0C`) via `tools/zr_video_fixtures.py`
- **CMOS & Storage Fixtures:** Synthetic `6064x4040` 14-bit `NZ9RAW1` CMOS and empty `8192 MiB` sparse MBR+exFAT NVMe card (`fsck.exfat -n` OK, zero firmware files, `zr-sd-empty-fixture=on`, `pcie-empty-fixture=on`)
- **MCU / Timing:** `StatusPulseDriver(shared_timing=True)` with `event1508-timing-model=on` and channel-8 clock peer

### Live Hook Injection & Execution Results

- **MMU Context (`0xa05ad53a0`):**
  - Before: `ttbr0_ptr=0xa0650c000`, `pool_base=0xa06510000`, `total_pool_pages=192`, `used_pages=17`, `page_191_free=true`
  - Reserved bit 191 (`0xA065CF000`): `used_pages=18`, `page_191_allocated=true` (unchanged in `mmu_ctx_after`)
- **Injection Verification (`injection_verified: true`):**
  - Cave (`288` B at `VA 0x40aa7d00`, `PA 0xa174a7d00`) and 3 branch hooks verified across PA and HMP VA (`0x40f30b88: 0x17eddc5e`, `0x4125f36c: 0x17e12291`, `0x4125f418: 0x17e12281`)
- **Control Block & Observer Hits:**
  - `ctrl_after.hit_counter_t5 == 1` (Table 5 cave ran on CPU 1 at `41.570030 s` via `0x40f30ac8 -> 0x40f30b4c -> 0x40aa7d00`)
  - Observer breakpoints hit cleanly on CPU 0 / CPU 1: `diag_cluster_e_entry` (`0x4125de80`), `diag_cluster_d_entry` (`0x4125fca0`), `diag_cluster_c_fallback` (`0x4125f3a0`), `diag_og_cluster_c_cave_a` (`0x40aa7db0`), `diag_og_cluster_c_cave_b` (`0x40aa7e1c`), `diag_table5_caller_b`, `diag_table5_entry`, `diag_og_table5_cave`
- **Scanout & Safety Checks:**
  - `engine1548_scanout.last_frame_has_video == true`, `video_frames == 797`, `graphics_state.fault == false`, `ring.completed == 10522`
  - Zero faults, zero `Z9_UNKNOWN`, zero Firmware Update tripwire hits (`0x405CEF0C` / `0x405CF500` armed)
  - Visual screenshots verified: `screen-037-framesize_30p.png` (`[FX] 6048x3402 29.97p` under `R3D NE 12-bit(R3D)`), `screen-038-framesize_after_center.png` (Tab 1 `Shooting mode = M`, `Video file type = R3D NE`, `Frame size = 6.0K 29.97`), zero `"Err"` dialog

### Limits

The emulator has no model of the sensor, the image processor, or the encoder. A pass proves the software path only.

### Next

Proceed to Stage 3 (`B6` remaining C 2.00 hooks: Cluster D, Cluster E, buffer size, sensor readout plan, live view, R3D/N-RAW/proxy file headers, and allocator proof) and Stage 4 (`D4` qualification).
