# Nikon ZR C 2.00 — Open-Gate Mapping & Emulator Qualification Plan (Option A Steps 4–6)

- **Date:** 2026-11-29
- **Scope:** Completes Section 6.1 (Steps 4–6) of [handoff-antigravity-next-steps.md](file://<repo>/docs/handoff-antigravity-next-steps.md) on decrypted C 2.00 `MAIN` (`eg2210_0200i0.b`) and `zr-qemu`. Zero firmware files modified, zero USB/camera commands.

---

## Step 4: Orientation `0x77` Stop Root Cause (`4.0477 s` in Step 3)

- **Observed stop:** `Z9_UNKNOWN cpu=1 pc=0x40e17438 write addr=0xe005c08 size=4 value=0x68` (`lr = 0x40e17410`, `x19 = 0xA0280CBD0`, `x20 = 0xE005C00`) right after `14` I2C writes on channel `3` ending with `bank=0, reg=0x76, payload=0x00` (`pointer = 119 = 0x77`).
- **Firmware trace (`eg2210_0200i0.b`):**
  - `VA 0x40E17360` drives SoC I2C ch 3 MMIO (`0xE005C00`). Its two static callers are `VA 0x40EB10E4` (`0x40EB1034`) and `VA 0x40F21BF4` (`0x40F21B70`).
  - `VA 0x40F21B70` retries up to 10 times (`0x40F21C4C: cmp w22, #9`) on I2C failure and is called by `0x40F1FE84` (`0x40F1FEE8` TX `0x4E`, `0x40F1FF04` RX `0x20` bytes after loading `VA 0x42BB8420`).
- **QEMU model gap (`refs/zr-qemu/qemu/nikon-z9-lab.c`):**
  - `zr_orientation_transfer()` only models bank-switch writes (`0x76`) and reads from `(bank=0, 0x1F..0x24)` or previously written offsets.
  - Because `0x77` is outside `(bank=0, 0x1F..0x24)`, `zr_orientation_transfer()` returns false, causing `Z9_UNKNOWN` + `qemu_system_debug_request()` to halt QEMU instead of returning NACK for firmware retry handling.
- **Implication:** Firmware C 2.00 runs `3.5 s`–`4.0477 s` with zero exceptions until hitting QEMU's unmodeled `0x77` orientation read before Stage 2 MCU and UI activation.

---

## Step 5: Complete C 2.00 3:2 Open-Gate Specification (Modeled on Z 8)

### Verified Reader & Pipeline Functions
| Table / Cluster | Storage | Verified Readers (VA) | Role |
|---|---|---|---|
| `Table 1` (`109 x 24 B`) | Flash `0x42C2DC80` (`eg 0x2ACDC80`) | `0x405918AC`, `0x40595EA4`, `0x40598E58` | Movie menu population, binary search (`w1=0x6D`, `w2=0x18`), mode summary |
| `Table 2` (`109 x 44 B`) | Flash `0x43ECEC04` (`eg 0x3D6EC04`) | Via `Table 4` `RAM 0xA028DD280` | String IDs (`lid 2634..2636`, `2130..2131` `[FX] 6048×3402`) |
| `Table 3` (`109 x 8 B`) | Flash `0x43ECFEC0` (`eg 0x3D6FEC0`) | Via `Table 4` `RAM 0xA028DD288` | Menu event IDs (`0x43F137D0` for FX R3D NE) |
| `Table 5` (`46 x 24 B` + PR422/PRRAW) | Flash `0x42BB8B80` (`eg 0x2A58B80`), `0x42BB9010`, `0x42BB9130` | `0x40F30B4C`, `0x40F30C60`, `0x40F30CD0`, `0x40F30D90`, `0x40F30E4C`, `0x40F30E90` | Coded sensor geometry (`6060x3410`) and bitrate (`bps`) records |
| `Cluster C` (`w,h` u16 pairs) | `.data` `RAM 0xA02D26B60` / `0xA02D26BB8` (`eg 0x5481BB8`) | `0x4125F330..0x4125F41C` | Active movie geometry (`6048x3402` at `RAM 0xA02D26BF0`, `eg 0x5481BF0`) |
| `Cluster D` (`w,h` u16 pairs) | `.data` `RAM 0xA02D26E00` (`eg 0x5481E00`) | `0x4125FCA0..0x4125FD80` (`0xA02D26D40` jump tbl) | Crop/scaler pipeline (`6048x3402` at `RAM 0xA02D26E28`, `eg 0x5481E28`) |
| `Cluster E` (`w,h` + params) | `.data` `RAM 0xA02D27510` (`eg 0x5482510`) | `0x4125DE80..0x4125DF60` (`0xA02D26598` jump tbl) | Pipeline setup (`6048x3402` at `RAM 0xA02D27554`; preloads `w14=6064, w15=4040, w16=6048, w17=4032`) |

### Complete C 2.00 3:2 Open-Gate Change Spec (Zero Edits Written to `eg2210_0200i0.b`)
1. **Menu / Mode Definitions (`.rodata` `Table 1` & `Table 2` + `Table 4`):**
   - Repurpose or add FX RAW/R3D `size=7` entries (`Table 1 idx 62..66` N-RAW `0x42C2E250`, `idx 79..81` ProRes RAW HQ `0x42C2E3E8`, `idx 92..96` R3D NE `0x42C2E520`) and corresponding `Table 2` labels (`lid 2634..2636`, `2130..2131`) for `[FX] 6048×4032` (`3:2`).
2. **Bitrate & Coded Geometry (`Table 5`):**
   - Update FX `row[0..4]` (High) and `row[23..27]` (Normal) in `VA 0x42BB8B80` (plus `0x42BB9130` `row[0..4]` ProRes RAW HQ) from `6060x3410` to `6060x4040` and scale `bps` by `4032/3402` (`1.1852x`), or hook `0x40F30B4C`/`0x40F30C60` to substitute open-gate records when Open-Gate is active.
3. **RW `.data` Geometry (`Clusters C, D, E`):**
   - Update FX `6048x3402` (`0x0D4A17A0`) -> `6048x4032` (`0x0FC017A0`) at `RAM 0xA02D26BF0` (`Cluster C`), `RAM 0xA02D26E28` (`Cluster D`), and `RAM 0xA02D27554` (`Cluster E`).
4. **RX Code-Cave Space for Hooks (`copy1`-cached `.text`):**
   - Verified contiguous zero-filled RX `.text` caves inside `copy1`-mapped executable space:
     - `VA 0x40AA7C08 .. 0x40E00000` (`3,507,192` B, `eg 0x947C08`)
     - `VA 0x4153E7B8 .. 0x41800000` (`2,889,800` B, `eg 0x13DE7B8`)

---

## Step 6: Live QEMU Runtime RAM Write Proof & Next Gates

- **Live QEMU test (`build/zr-qemu/ab_live_proof_receipt.json`, `0.5 s` -> `3.5 s`):**
  - Read `Table 4` count at `RAM 0xA028DD290` (`0x6D = 109`).
  - Wrote `0x0FC017A0` (`6048x4032`) to `Cluster C` (`RAM 0xA02D26BF0`) and `Cluster D` (`RAM 0xA02D26E28`), executed RTOS `0.5 s -> 3.5 s` with hardware breakpoints on all 12 reader sites plus exception vector `0x40E033F0`.
  - **Result:** `0` CPU exceptions, `written_ok = true`, `persisted_over_3s_rtos_exec = true`, originals restored cleanly; `0` reader breakpoint hits before `3.5 s` because boot halts at `4.0477 s` before menu/recording activation.
- **Remaining gap to full QEMU movie-record qualification:**
  - **Resolved in-VM (`2026-11-29`):** Patched `zr_orientation_transfer()` inside `zr-noble` (`qemu-10.2.4`) to log and service unrecognized config writes/unwritten reads; C 2.00 booted past `4.0477 s` to `11.51 s` virtual time (`5,975` orientation writes, `5,948` stationary reads/samples, `0` CPU exceptions) and accepted live volatile-RAM injection of the compiled XIP cave (`og_cave.bin` at `VA 0x40AA7D00` / `PA 0xA174A7D00`).
  - **ZCode Review Fixes (`2026-11-29`, Parts A & B1–B4 + follow-up points 1–3):**
    - **Proven control block (`B1`):** Live `zr-qemu` `TTBR0` probe ([b1_ctrl_addr_receipt.json](file://<repo>/build/zr-qemu/b1_ctrl_addr_receipt.json)) proved `.bss` gap `0xA06509000..0xA0650B000` is unmapped (`L3 0x0`). Moved `OG_CTRL_ADDR` to **`RAM 0xA065CF000`** (last page of the firmware page-table pool `0xA06510000`, size `0xC0000`), verified L3 4 KiB page (`PA 0xA06518E78`, `desc = 0x60000A065CF74F`, `AttrIndx=3` WB Normal Cacheable, `AP=1` EL1 RW, `SH=3`), HMP read/write echo (`0xDEADBEEF`), `0` static xrefs in `eg2210_0200i0.b`, and all-zero persistence to `10.0 s`. Hooks require `+0x00 == 0x4F473332` (`"OG32"`), `+0x04 == ~(+0x00)` (`0xB0B8CCCD`), and `+0x08 == 0` (`safe_mode`); any other page content falls back to byte-exact stock behavior. **Valid for QEMU. Before any use on the camera: find the page-table allocator and prove that it never reaches this page, or move the block.**
    - **Scope & rate guard (`B2`):** `Table 5` (`VA 0x40F30B4C`) is shared by **N-RAW (`typ=6`)** and **R3D NE (`typ=7`)**, so **both N-RAW and R3D NE change together** when the `Table 5` hook activates. Hook is gated strictly to frame rates `<= 30p` (`num <= 30 * den`, i.e., `29.97p`, `25p`, `23.976p`; `50p`/`59.94p` remain unchanged). The **ProRes RAW (`0x40F30DCC`) hook is removed for now** (`288`-byte XIP cave, `3` active hooks).
    - **Guards & full-function Unicorn verification (`B3`–`B4`):** [zr_opengate_patch.py](file://<repo>/tools/zr_opengate_patch.py) verifies all `3` epilogue words (`f37b41a9ff830091c0035fd6`) at both Table 5 sites plus `RET` (`c0035fd6`) after both Cluster C sites. [test_zr_opengate_patch.py](file://<repo>/tests/test_zr_opengate_patch.py) executes complete stock functions (`0x40F30B4C`, `0x4125F330`, `0x4125F3A0`) directly from `eg2210_0200i0.b` and verifies `73` random/adversarial control-page fills match stock byte for byte.
    - **Deny-list & resource planner (`A1`–`A7`):** [zr_c200_resources.py](file://<repo>/tools/zr_c200_resources.py) includes items `0x0A`, `0x0B`, and `0x0D` (`11` live items = `7,057,086` B), checks drift against `0x30`-byte registry records (refusing spans on any mismatch), and keeps the conservative Rule 3 guard alongside `check_firmware_gate_exact` and Region 9 (`0xA037A0C00`, `0x1FFFC`) — exact `eg2210_0200i0.b` `VA 0x4085CD74` Rule 3 checks `start < 0x48000000 && end >= 0x40000000` (`lsr x8, x20, #27; cmp x8, #8`) and Rule 4 checks `start <= 0x4649FFFF && (end >> 19) > 0x8C8` (`end >= 0x46480000`), denying the `0x40000000..0x47FFFFFF` flash window.
- **Decision Gates Before Full UI / Recording / Flashing:**
  1. **Sequential read-only C 2.00 captures (each requires explicit owner approval `"go"`):**
     - `C1`: `.venv/bin/python -I runs/usb/read_image.py --start 0xa02942208 --length 0x1400 --segment 0x400 --min-length 0x400 --label reg-registry-now --approve-read` (`5,120` B; 5 pieces; verify against plan before spans).
     - `C2`: `.venv/bin/python -I runs/usb/read_image.py --start 0xa1d08dd80 --length 0x540000 --segment 0x40000 --label c200-pack-a --approve-read` (`5,505,024` B).
     - `C3`: `.venv/bin/python -I runs/usb/read_image.py --start 0xa2533dc00 --length 0x300000 --segment 0x100000 --label c200-seq-0c --approve-read` (`3,145,728` B).
  2. **QEMU full UI, Firmware Update menu, & hook execution (`D1`–`D4`):** Frame items, unblock remaining `zr-qemu` hardware fixtures until C 2.00 opens shooting UI & Firmware Update (`Safety Rule 4`), then execute hooks `B5` (`Clusters C/D/E`) and `B6` (buffer/readout/LV/header) and test recording in QEMU (noting QEMU has no physical sensor/ISP/encoder model). Zero camera RAM writes and zero flash (`Part E`).
