# Where the hooked height goes (Cluster C site `0x4125F398`)

Date: 2026-12-06, 02:01 to 02:18 UTC; correction of 06:30 UTC. Executor: ZCode. Offline work only: no camera command, no plan build.
**Correction of 06:30 UTC.** My helper read the data of RAM with a wrong constant (`0x9BD744FF0`; the true value is `0x9BD745000`). So the kind table in section 3 and the table in section 4 were 16 bytes off. Both are corrected in this version. The code addresses did not change. See `zr-geometry-source-20261206.md`, section "Correction".
Method: Ghidra headless on `zr_slice` (`runs/ghidra/decomp.sh`) and capstone on the MAIN image. Local helper scripts are in `/tmp/zreview-scripts/` (not in the repository): `askel.py LO HI [FULL]` (skeleton of a code range), `getfmt.py table|callers` (kind table and callers of `0x410A89E8`).

Question: who uses the height that hook `cluster_c_374` changes from 3402 to 4032, and does a buffer size or a hardware register come from it?

## Result in one paragraph

The height goes into a 22-byte format record of one image stream. That record is made by `0x412553BC`. The record reaches the movie engine through the function `0x410A89E8`, here named `GetFormat(kind)`. `GetFormat` has 85 kinds. Eight kinds give the record with the hooked height. Thirty-two other kinds give the full, half, quarter and eighth size of the same stream from two getters with no hook (`0x4125F658`, `0x4125F9A8`). With the hook active, one stream object holds formats with two heights: 4032 and 3402. The static trace does not show which reader of these formats stops the camera.

## 1. The format record (`0x412553BC`)

```c
// 0x412553BC(type, flag, state, out22); one direct caller chain; Ghidra name FUN_412553bc
hook_cc_374_fn(&ctx, &wh);            // site 0x4125F398 is in this getter: h 3402 -> 4032 with the hook
out[+0x0A] = wh.w;   out[+0x0C] = wh.h;
out[+0x0E] = wh.w;   out[+0x10] = wh.h;
out[+0x00] = 5;      out[+0x04] = 0;
out[+0x08] = (wh.w * 7 / 4 + 31) & ~31;   // line pitch in bytes, from the width only
out[+0x12] = 0;      out[+0x14] = 0;      // x and y offset
```

| Offset | Size | Content |
|---|---|---|
| 0x00 | u32 | type: 3 = 1.5 bytes per pixel, 4 = 2 bytes, 5 = 1.75 bytes (14-bit packed) |
| 0x04 | u32 | 0 |
| 0x08 | u16 | line pitch in bytes, a multiple of 32 |
| 0x0A | u16 | width |
| 0x0C | u16 | height |
| 0x0E | u16 | width |
| 0x10 | u16 | height |
| 0x12 | u16 | x offset |
| 0x14 | u16 | y offset |

The pitch comes from the width only. A buffer size computed as pitch x height from this record grows from 36,033,984 bytes (3402 rows) to 42,706,944 bytes (4032 rows) at width 6048 (pitch 10592). No code that does this multiplication was found on this path.

## 2. The wrappers and their callers

| Wrapper | Types served | Called from |
|---|---|---|
| `0x412557A8` | 6 to 12 and 19 (the branch with the hooked getter) | `GetFormat` `0x410A89E8`, 8 sites |
| `0x41254318` | types below 21 in mask `0x1C9FD8` | `0x41249824` (callers `0x41248ABC`, `0x41248EE4`), `0x41254084`, and a switch region after `0x412ADE9C` (sites `0x412AE1CC`, `0x412AE354`, `0x412AE928`) |
| `0x41254034` | 3 and 4 only (no hooked getter on this branch) | `0x41253E98` |

The index of the Ghidra export lists `BL` sites only. The wrappers `0x412557A8` and `0x41254318` have no entry there, because some callers reach them with a tail call or from code that Ghidra did not make a function. `runs/eg-analysis/hookctx.py callers VA 2` finds them. The firmware is AArch64: pointers are 8 bytes, and many function pointers are made with `adrp` and `add`, so a search for pointer words in the image finds nothing.

## 3. `GetFormat(kind)` at `0x410A89E8`

Ghidra knows only the first 60 bytes of this function (entry `sub_410a89e8`), because the jump table was not resolved. The function is `0x410A89E8` to `0x410A9D54`.

```c
// 0x410A89E8(kind, geometry_state, fmt_out, rect_out)
lock(0xA03ED1C70);
mode = *(u32 *)0xA03ED1C7C;
kind = map_kind(mode, kind);              // 0x410A9D58
if (!check_kind(mode, kind)) return;      // 0x410A9DB8, function table 0xA02C68B78, modes 0..9
switch (kind) { ... 85 entries ... }      // table 0xA02C688D0, index kind - 1
```

- Kind map `0x410A9D58`: mode 6 changes kinds 18 to 26 to kind + 41. Mode 4 changes kinds 1 to 12 through the table at `0xA02C68DC0`: `[40, 41, 42, 43, 44, 45, 46, 47, 48, 40, 40, 50]` (corrected).
- Kind check: mode 4 accepts kinds 59 to 66 and 87 (`0x410A9E48`). Mode 6 accepts kinds 78 to 87 through the table at `0xA02C68E40` (`0x410A9E88`).
- Output `fmt_out` (22 bytes): `{ u32 type; u32 0; u16 w; u16 h; u16 pitch; u16 0; u16 0 }`. `rect_out` (32 bytes) gets a fixed value.

| Kinds | Source of the size | Hook on this path |
|---|---|---|
| 13, 18, 27, 38, 51, 59, 68, 78 (corrected: the first version had each number 2 too low) | the format record of `0x412553BC` | yes: `cluster_c_374` (height 4032) |
| 6 to 9, 22 to 25, 33 to 36, 45 to 48, 54 to 57, 63 to 66, 73 to 76, 82 to 85 (corrected) | `0x41257B54`, `0x41257CA8`, `0x41257E18`, `0x41257F88`: full, half, quarter, eighth size | no |
| 28, 29, 40, 41 (corrected) | `0x41256310`, `0x41256BB8` | no |

Kinds 1 and 2 have their own cases (`0x410A8A84`, `0x410A8AC8`). I did not read them.

The four size getters apply to types 5 and 7 to 12. They take the size from `0x4125F658` (types 5, 10, 12) or from `0x4125F9A8` (types 7, 8, 9, 11, plus 224 pixels of width when `0x4125ADC0` is true).

Callers of `0x410A89E8` (11 sites): `0x4107D448` (2), `0x4107E4C0` (1), `0x4107E6E8` (1, kind 40), `0x4107F48C` (2), `0x4107FA40` (1), `0x410802BC` (4). All pass the pointer that is stored at offset `0xA58` of their object as the geometry state. `0x410802BC` stores four formats into one object at offsets `0x2E8`, `0x308`, `0x328`, `0x348`, and four rects at `0x368` to `0x3C8`.

## 4. Stock code that uses the full height

The engine module `0x4107D448` to `0x410A9EB4` and `0x41249824` to `0x4125FBC4` has stock code with the full sensor height in these places:

| Address | Stock full-height use |
|---|---|
| `0x4125F9A8` | gives 6048 x 4032 when the word at offset 4 of the stream state is not 0; 9 callers |
| `0x4125F498` | sizes 6048 x 4032, 3984 x 2656, 2016 x 1340, 1328 x 884 for stream kind 0 |
| `0x41250CE8` | output 6064 x 4040 (padded) |
| `0x4125DE50` | Cluster E reader: 6064 x 4040 and 6048 x 4032 |
| table `0xA02D26B8C` (index from the base, 4 B per entry; corrected) | index 0 and 1 = 6064 x 4040, index 2 = 4000 x 2664, index 3 = 6064 x 3432, index 11 and 12 = 6064 x 4040, index 13 = 4000 x 2664, index 14 = 6064 x 3432, index 25 = 6048 x 3402 |

The text "open gate" (ASCII and UTF-16, with a space, an underscore or a hyphen) occurs 0 times in the 6 files of `payloads/official-2.00/`. So the firmware has no stock open-gate mode by name.

Address rule for data tables: RAM address = file address + `0x9BD745000` (corrected; the first version had `0x9BD744FF0`). Source of the true value: the header of the firmware, `eg` offset `0x4F63000` goes to RAM `0xA02808000` (`docs/zr-qemu-c200-inputs.md`).

## Reading (not proved)

1. With `cluster_c_374` active, the raw format of a stream says 4032 rows and its full, half, quarter and eighth formats say 3402 rows. A reader that needs both (a scaler, a display path, a check) sees two heights.
2. The sensor readout is not changed by the 13 hooks. A reader that waits for 4032 lines from a 3402-line frame can stop the pipeline. This agrees with the stop within 1 second, with the result that the codec does not matter, and with the harmless photo mode (the site does not run there).
3. Case A (round A1: all hooks before the video live view starts) gave a taller live view and a later freeze. So some hooks also change the start of the live view. The two cases can have two different causes.
4. The stock full-height code of section 4 is probably the photo live view path, because the sizes 6048 x 4032, 3984 x 2656 and 2016 x 1340 have the ratio 3:2 and appear for stream kind 0. The same engine module then serves the photo live view and the movie live view, and only its input values differ.

## Not known

- Which reader of the formats stops the camera. The static tree cannot rank the readers.
- UPDATE 2026-12-06, 03:00 UTC: the emulator shows that `GetFormat` (`0x410A89E8`) has no hit in the running video live view. The per-frame paths are `0x41254FD0` (fallback getter, 74 or more calls per virtual second) and `0x41254084` (15 calls per virtual second). See `emulator-live-callers-20261206.md`.
- Which kinds the running video live view asks for, and which caller asks per frame.
- The meaning of the mode word at `0xA03ED1C7C` (movie mode is probably 4 or 6).
- What sets the word at offset 4 of the stream state.

## Next

- Emulator: a breakpoint at `0x4125F398` in a running video live view, with a backtrace at each hit, gives the live callers and the kinds. This needs the emulator tooling (gdb stub or a hit context record in the stub).
- Camera, with a new approval of the owner: a bisect in case A (trigger in photo mode, then the dial to video) with the existing plans `t5`, `plan-ce`, `cc`, to find the set that gives a tall live view and the set that keeps it alive.
