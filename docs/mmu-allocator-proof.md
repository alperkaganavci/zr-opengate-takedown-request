# Nikon ZR C 2.00 MMU Page-Table Pool Allocator Proof (`B6.0`)

- **Date:** 2026-11-29
- **Scope:** Static ARM64 disassembly proof on decrypted C 2.00 `MAIN` (`eg2210_0200i0.b`). Zero firmware files modified. Zero camera or USB commands.
- **Target Control Block:** `OG_CTRL_ADDR = 0xA065CF000` (4 KiB page index `191`, the final page of the MMU page-table pool `0xA06510000..0xA065D0000`).

## 1. MMU Context Layout (`0xA05AD53A0`)

All `28` static `.text` references to `0xA05AD53A0` lie in `0x4016E2A4..0x4016FFA0` and dispatch into `0x40172000..0x40173400`:

| Offset | Width | Field | Observed Runtime Value |
|---|---|---|---|
| `+0x00` | `u64` | `ttbr0_ptr` | `0xA0650C000` |
| `+0x08` | `u64` | `pool_base` | `0xA06510000` |
| `+0x10` | `u32` | `total_pool_pages` | `192` (`0xC0`) |
| `+0x14` | `u8[24]` | `page_bitmap` | `192` bits (`1` = allocated, `0` = free) |

Page index `191` (`0xA06510000 + 191 * 0x1000 = 0xA065CF000`) maps to bitmap byte `191 >> 3 = 23` (`+0x14 + 0x17 = +0x2B`, VA `0xA05AD53CB`), bit `7` (mask `0x80`).

## 2. Complete Pool Initializer and Allocator Inventory (`0x40172000..0x40173400`)

Every instruction in `0x40172000..0x40173400` that reads or writes `[base, #0x10]` (`total_pool_pages`) or `[base, #0x14]` (`page_bitmap`) belongs to the six routines below:

1. **Early-boot initializer (`VA 0x401720D0`):**
   - Computes `total_pool_pages = (pool_end - pool_base) >> 12` and writes it at `0x40172100` (`str w21, [x19, #0x10]`).
   - Clears bits `used_initial .. total_pool_pages - 1` at `0x40172124..0x40172158`.
2. **Generic pool page allocator (`VA 0x401725A8`):**
   - Loads `limit = [x8, #0x10]` at `0x401725AC` (`ldr w9, [x8, #0x10]`).
   - Scans `w0 = 0 .. limit - 1` ascending (`0x401725C4..0x401725E8`).
   - Tests bit `w0` via `0x401725D0` (`ldrb w14, [x12, #0x14]!`) and returns `-0x23` (`-35`) when full.
3. **L2 table allocator (`VA 0x40172720`, callers `0x40172488`, `0x40172888`, `0x40172C88`, `0x401732D4`):**
   - Loads `limit = [x0, #0x10]` at `0x40172754` (`ldr w14, [x0, #0x10]`).
   - Scans `w15 = 0 .. limit - 1` ascending (`0x40172774..0x401727A0`).
   - Tests bit `w15` via `0x40172780` (`ldrb w1, [x17, #0x14]!`) and allocates the first clear bit.
4. **L3 table allocator (`VA 0x40172848` / `0x401728CC`):**
   - Loads `limit = [x19, #0x10]` at `0x401728CC` (`ldr w12, [x19, #0x10]`).
   - Scans `w13 = 0 .. limit - 1` ascending (`0x401728EC..0x40172918`).
   - Tests bit `w13` via `0x401728F8` (`ldrb w17, [x15, #0x14]!`) and allocates the first clear bit.
5. **Deallocators (`VA 0x40172350` -> `0x40172378`, `0x40172A3C`, `0x40172A88`, `0x40172AB4`):**
   - Clear a previously allocated index (`0x40172350` helper) or read a table descriptor already installed in `TTBR0`, compute `bit_idx = (table_pa - pool_base) >> 12`, and clear only that bit (`bic` + `strb ..., [base, #0x14]`).
   - No `TTBR0` descriptor points to `PA 0xA065CF000`, so no deallocator can clear bit `191`.

## 3. Reservation Contract (Defense in Depth)

- **Bitmap bit `191`:** Set `[0xA05AD53A0 + 0x2B] |= 0x80` (`0xA05AD53CB`) so every ascending scan treats page `191` as allocated.
- **Pool page limit `total_pool_pages`:** Set `[0xA05AD53A0 + 0x10] = 191` (`0xBF` instead of `0xC0 = 192`). All three allocators check `idx < [ctx + 0x10]`, so index `191` sits strictly above the loop bound.
- **Headroom:** Observed C 2.00 usage across boot, UI setup, Video menu navigation, and live hooks is `17` of `191` pages (`174` pages free).
- **Firmware-build note:** Before any future persistent firmware build on camera, either patch `0x40172100` to reserve page `191` at boot (`w21 - 1` plus bit `191` set) or retain the `"OG32"` / `~OG32` magic check at every hook. In `zr-qemu`, runtime RAM reservation sets both `total_pool_pages = 191` and bitmap bit `191`.

## Limits

The emulator has no model of the sensor, the image processor, or the encoder. A pass proves the software path only.
