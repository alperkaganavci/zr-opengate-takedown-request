# Movie Image-Area Tables and Runtime Map of the Nikon ZR (`eg`, Firmware 2.00 and 1.11)

Date: 2026-11-29. Source: offline static analysis of the decrypted applications `eg2210_0200i0.b` (`89,067,221` bytes) and `eg2210_011100.b` (`88,157,349` bytes). No camera command, no USB access, no modified firmware. Local detail: `runs/eg-analysis/REPORT.md`.

## 1. Verdict

- **A pure RAM-table edit through `F033` cannot turn on 3:2 open gate on the Nikon ZR.**
- Table 1 (frame-size menu table) and Table 5 (rate and bitrate records) live in **flash only** (`.rodata`). Code reads them through hardcoded `MOVZ`/`MOVK` addresses in `.text`, and hardcodes the row count `109`.
- The `.text` RAM copy (`0xA16C00000..0xA18225140`) holds those instructions and the pipeline hooks, and the `F032`/`F033` gate (`0x4085CD74`) **denies** that entire range.
- Table 4 (the frame-size page struct), the Video File Type page, the Choose Image Area page, and five active-area geometry tables live in `.data` RAM copies **allowed** by the gate. Table 2, Table 3, and the file-type/area row arrays are in flash, but their only pointers live inside those gate-allowed RAM page structs.
- Note (fact, not an exploit design): `.data` (`0xA02808000..0xA02D49000`) and the MMU translation tables (`0xA06510000`, `0xC0000` bytes) sit outside the `F033` deny ranges.

## 2. Coordinate Bases

- `eg` offset: byte offset inside `eg2210_0200i0.b` (`0x54F0ED5` bytes).
- Flash VA: `eg_offset + 0x40160000`.
- `.data` RAM VA (2.00): `0xA02808000 + (eg_offset - 0x4F63000)` for `eg` in `[0x4F63000, 0x54A7000)`.
- `.data` RAM VA (1.11): `0xA02808000 + (eg_offset - 0x4F57000)` for `eg` in `[0x4F57000, 0x53C9000)`.
- `.data2` RAM VA (2.00): `0xA02D4C000 + (eg_offset - 0x54A7000)` for `eg` in `[0x54A7000, 0x54F0ED5)`.
- Bus alias: `Bus = RAM_VA + 0x400000000`.
- `F032`/`F033` deny gate (`0x4085CD74`): denies `0x40000000..0x47FFFFFF` (Rule 3: `start < 0x48000000` and `end >= 0x40000000`; Rule 4: `start <= 0x4649FFFF` and `(end >> 19) > 0x8C8`, i.e. `end >= 0x46480000`), `0xA02D49000..0xA02D4C000`, `0xA16C00000..0xA1822B000`, and runtime region 9 (`0xA037A0C00` on 2026-11-28). Selector `0x413852C4` permits writes only to normal memory in `0xA0_` form below `0xC40000000`.

## 3. T1: Runtime Memory Map (`eg2210_0200i0.b`)

Boot header at `eg 0x8000` (flash VA `0x40168000`, copied to `RAM 0xA02800048` by loader `0x40161144`) defines every region. Component `ex2210_010100.b` (`524,288` bytes) is sub-MCU firmware (`ZR Firmware Ex Copyright Nikon Corp.`), not the ARM64 loader.

| `eg` Range | Size (B) | Flash VA | Runtime Location | `F032`/`F033` Gate |
|---|---|---|---|---|
| `[0x0000000, 0x0008000)` | `32,768` | `0x40160000..0x40168000` | Flash only (boot stub, loader) | Denied (flash) |
| `[0x0008000, 0x002D140)` | `151,872` | `0x40168000..0x4018D140` | RAM copy at `0xA18200000..0xA18225140` (`0x4138681C`) | Denied |
| `[0x002D140, 0x00A0000)` | `470,720` | `0x4018D140..0x40200000` | Flash only (unremapped `.text` gap) | Denied (flash) |
| `[0x00A0000, 0x16A0000)` | `23,068,672` | `0x40200000..0x41800000` | RAM copy at `0xA16C00000..0xA18200000` (`0x4138653C`) | Denied |
| `[0x16A0000, 0x16E7000)` | `290,816` | `0x41800000..0x41847000` | Flash only (`.text` tail) | Denied (flash) |
| `[0x16E7000, 0x4F63000)` | `59,228,160` | `0x41847000..0x450C3000` | Flash only (`.rodata`, never copied) | Denied (flash) |
| `[0x4F63000, 0x54A4000)` | `5,509,120` | `0x450C3000..0x45604000` | RAM copy at `0xA02808000..0xA02D49000` (`0x4016138C`) | Allowed (except region 9) |
| `[0x54A4000, 0x54A7000)` | `12,288` | `0x45604000..0x45607000` | RAM copy at `0xA02D49000..0xA02D4C000` | Denied (12 KiB window) |
| `[0x54A7000, 0x54F0ED5)` | `302,805` | `0x45607000..0x45650ED5` | RAM copy at `0xA02D4C000..0xA02D95ED5` (`0x40F81FE0`) | Allowed |

Runtime RAM-only regions: `.bss` at `0xA02D97000..0xA06509000` (`0x3772000` bytes), MMU tables at `0xA06510000..0xA065D0000` (`0xC0000` bytes), and region 9 (`0xA037A0C00`, size `0x1FFFC` on 2026-11-28, denied by gate).

## 4. T2 & T3: Movie Image-Area Tables (2.00 vs 1.11)

| Table / Struct | Row Format & Count | 2.00 Location | 1.11 Location | T3 Classification & Gate |
|---|---|---|---|---|
| String pool (UTF-16LE) | `3,491` strings/lang (2.00), `3,479` (1.11) | `VA 0x434C5EF0` / `0x43C820F0` | `VA 0x434C3FD8` / `0x43C78788` | **Flash only** (denied) |
| Table 1: Frame-size menu | `109 × 24 B` (`<6I`: `ident, type, rate, size, flag, text`) | `VA 0x42C2DC80` | `VA 0x42C2DA70` | **Flash only**; `MOVZ/MOVK` at `0x405918AC`, `0x40595EA4`, `0x40598E58` (denied) |
| Type map | `(ident, type)` pairs (`0x31E1->6`, `0x32AD->7`) | `VA 0x42C2E8EC` | — | **Flash only**; `MOVZ/MOVK` at `0x405924C8`, `0x40592EF8` (denied) |
| Table 2: Frame-size rows | `109 × 44 B` (`<11I`: `word0=label_id`, `word6=ident`) | `VA 0x43ECEC04` | `VA 0x43EC392C` | **Flash only**; 1 ptr at `RAM 0xA028DD280` (RAM ptr allowed) |
| Table 3: Frame-size events | `109 × 8 B` (`<Q` event pointer) | `VA 0x43ECFEC0` | `VA 0x43EC4BE8` | **Flash only**; 1 ptr at `RAM 0xA028DD288` (RAM ptr allowed) |
| Table 4: Frame-size page | `+0x10=rows_ptr, +0x18=ev_ptr, +0x20=u16(109)` | `RAM 0xA028DD270` | `RAM 0xA028DCBD0` | **RAM copy**; ptr at `RAM 0xA0291C430` (**allowed**) |
| Video file type page | `7 × 44 B` rows, `7 × 8 B` events | Page `RAM 0xA028DD1D0`; rows `VA 0x43ECE558` | Page `RAM 0xA028DCB30`; rows `VA 0x43EC32B8` | Page **RAM copy (allowed)**; rows/ev in flash |
| Choose image area page | `2 × 44 B` rows (`FX` `0x30C8`, `DX` `0x2F53`) | Page `RAM 0xA028DD360`; rows `VA 0x43ED066C` | Page `RAM 0xA028DCCC0`; rows `VA 0x43EC5394` | Page **RAM copy (allowed)**; rows/ev in flash |
| Table 5a: N-RAW & R3D NE | `46 × 24 B` (`<HHIIIQ`: 23 High + 23 Normal) | `VA 0x42BB8B80` | `VA 0x42BB8B70` | **Flash only**; `MOVZ/MOVK` at `0x40F30B68`, `0x40F30C7C` (denied) |
| Table 5b: ProRes 422 HQ | `12 × 24 B` (`<HHIIIQ`) | `VA 0x42BB9010` | `VA 0x42BB9000` | **Flash only**; `MOVZ/MOVK` at `0x40F30CEC`, `0x40F30E68` (denied) |
| Table 5c: ProRes RAW HQ | `15 × 24 B` (`<HHIIIQ`) + 0-sentinel | `VA 0x42BB9130` | `VA 0x42BB9120` | **Flash only**; `MOVZ/MOVK` at `0x40F30DAC`, `0x40F30EAC` (denied) |
| Geometry cluster A | `<HH` viewport/display table | `RAM 0xA029CE3A0..500` | `RAM 0xA029CD674` | **RAM copy** (`0x412603CC..568`, **allowed**) |
| Geometry cluster B | `<HH` crop/aspect table | `RAM 0xA02D23AA0..B40` | `RAM 0xA02C510CC` | **RAM copy** (`0x4125B36C`, **allowed**) |
| Geometry cluster C | `<HH` sensor/readout table 1 | `RAM 0xA02D26B80..C40` | `RAM 0xA02C541D0` | **RAM copy** (`0x4125F340..980`, **allowed**) |
| Geometry cluster D | `<HH` 3:2 + 16:9 readout/ISP table | `RAM 0xA02D26E00..EA0` | `RAM 0xA02C54408` | **RAM copy** (`0x4125FCCC..D98`, **allowed**) |
| Geometry cluster E | `<HH` readout mode table | `RAM 0xA02D27510..5B0` | `RAM 0xA02C54B34` | **RAM copy** (`0x4125DEA0..348`, **allowed**; code also embeds immediates) |

## 5. Key Table Differences from the Z 8

- **Row count:** `109` rows (Z 8 uses `80`).
- **Table 1 `type` column:** `1` H.264 8-bit (`8`), `2` H.265 8-bit (`21`), `3` H.265 10-bit (`21`), `4` ProRes 422 HQ (`12`), `5` ProRes RAW HQ (`13`), `6` N-RAW (`17`, IDs `0x323C..0x324C`), `7` R3D NE (`17`, IDs `0x32AE..0x32BE`).
- **Table 5 coded dimensions:** ZR stores coded sensor sizes (`6060×3410`, `4040×2276`, `3996×2248`, `3852×2168`) in `<HHIIIQ` records for N-RAW and R3D NE. For 6K `6060×3410` High: `59.94p` `3,786` Mbps, `50p` `3,166` Mbps, `29.97p` `1,898` Mbps, `25p` `1,588` Mbps, `23.976p` `1,518` Mbps. Normal halves those rates (`1,926` down to `778` Mbps).
- **1.11 vs 2.00 parity:** Table 1 has `0` differences across all `109` rows outside the `+9` control-ID shift; Table 5 is byte-identical.
- **Handoff leads:** `eg 0x04C23230` and `0x04C233C0` are string-ID lookup pairs `(8255..8281, str_ptr)` (false positive). `eg 0x04F93DD8` (`RAM 0xA02838DD8`) is a readout timing/pixel table in `.data` (RAM, allowed). `eg 0x017200A0` (`VA 0x418800A0`) is a photo width list in `.rodata` (flash only).
