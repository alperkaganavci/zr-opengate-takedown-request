# Nikon ZR C 2.00 — MMU Remap & Runtime Hook Feasibility (Option B)

- **Date:** 2026-11-29
- **Scope:** Static analysis of decrypted C 2.00 `MAIN` (`eg2210_0200i0.b`) plus live `zr-qemu` verification (`ab_qemu_live_proof.py`). Zero camera commands, zero USB access, zero firmware files modified or redistributed.

## Verdict

- **Technical feasibility:** **Conditional YES**
  - The live `TTBR0_EL1` page-table hierarchy (`0xA0650C000..0xA065D0000`) is mapped Read-Write in EL1 (`AP = 1`) and lies outside the USB service deny-list (`VA 0x4085CD74`).
  - Splitting a Flash `.rodata` 2 MiB L2 block descriptor (`AP = 3` RO, `PXN = 1`, `UXN = 1`) into 4 KiB L3 pages backed by free `.bss`/heap RAM (`0xA07000000+`) was verified live in `zr-qemu` (`VA 0x42C2DC80` -> `PA 0xA07002C80`, Flash untouched).
  - Writable `.data` below `0xA02D49000` (`5.25 MiB`, **3,491** valid `.text` function pointers) and `.bss` (`0xA02D97000..0xA06509000`, `55.4 MiB`) also lie outside the deny-list.
- **Safety boundary ("no brick without a way back"):**
  - Live RAM-only MMU/hook injection carries real risk on a physical camera if any PTE update omits D-cache clean/invalidate (`dc cisw`), TLB invalidation (`tlbi vae1is` / `tlbi vmalle1is`), and I-cache invalidation (`ic ialluis` / `ic ivau`), or leaves a live hook stale across CPUs `0..2`.
  - Under `AGENTS.md` Rules 1–4, any runtime RAM hook or firmware package test must first pass full shooting-menu and Firmware Update menu execution in `zr-qemu` before any physical camera command or flash discussion.

---

## Findings (Q1–Q7)

### Q1. Page Tables and MMU System Registers
- **Header (`VA 0x40168000` / `eg 0x8000`):** `mmu_base (+0x120) = 0xA06510000`, `mmu_size (+0x118) = 0xC0000`.
- **Early setup (`VA 0x401605B0..0x40160618`):**
  - `TTBR0_EL1` pointer stored at `RAM 0xA028001A8` (live `0.5 s` QEMU value: `0xA0650C000`); `TTBR1_EL1 = TTBR0_EL1 + 0x1000`.
  - `TCR_EL1 = 0x280193519` (`T0SZ = 25`, 39-bit VA starting at Level 1, 4 KiB granule `TG0 = 0`, `SH0 = 0b11` Inner Shareable, `IPS = 0b010` 40-bit PA).
  - `MAIR_EL1 = 0x44FFBB0400` (`Attr0 = 0x00`, `Attr1 = 0x04`, `Attr2 = 0xBB` WT, `Attr3 = 0xFF` WB, `Attr4 = 0x44` NC).
  - `SCTLR_EL1` MMU bit `0` enabled at `VA 0x401605F4`; SMPEN bit `6` (`S3_1_C15_C2_1`) set at `VA 0x4016060C`.

### Q2. `0x40EB4A80` (DMA) vs `0x413867D8` (Runtime MMU + Cache Remap)
- `VA 0x40EB4A80` is a **DMA controller copy** using channel/region table `RAM 0xA02814D48`, mutex `RAM 0xA031C27B8`, and helper `VA 0x40E1BAC0` (not an MMU mapper).
- `VA 0x4138653C` (`copy1`) uses `0x40EB4A80` to DMA-copy Flash `[0x40200000..0x4182B000)` to RAM `[0xA16C00000..0xA1822B000)`, flushes D-cache via `0x40F40880`, then calls `VA 0x413865D4`.
- `VA 0x413865D4` invokes the real runtime MMU remap wrapper **`VA 0x413867D8(va, pa, size)`** three times (`0x40168000..0x4018D140`, `0x40E00000..0x41800000`, `0x40200000..0x40E00000`):
  1. `VA 0x4016EB68(va, size, pa, flags=0xF)` -> `0x40172B88(mmu_ctx=0xA05AD53A0, ...)` updates AArch64 PTEs.
  2. `VA 0x4016F178(va, size)` runs `dsb sy; tlbi vae1is, x10; dsb sy; isb` over every 4 KiB page.
  3. `VA 0x4016F27C(va, size)` -> `0x40170588(cache_ctx=0xA05AD52D0, va, size)` runs `ic ialluis` or `ic ivau` + `dsb sy; isb`.

### Q3. Cache and TLB Maintenance Helpers
- `VA 0x40F40880` (`mov w0, #7; b 0x4016F418`) broadcasts `0x4016F458` across CPUs `0..2` via SMP IPI `0x40174108`, calling `0x40170D44` (**`dc cisw`** Set/Way clean+invalidate + `dsb sy; isb`). It performs **no** `tlbi`.
- Cross-core software TLBI IPI wrappers live separately at `VA 0x4016F1E4` (`tlbi vae1is`) and `VA 0x4016F244` (`tlbi vmalle1is`) via `0x40174108`.

### Q4. Service Write/Read Deny-List (`VA 0x4085CD74`)
- Called by `VA 0x4085CD34` and `VA 0x4085D11C` with `X0 = start_addr`, `X1 = start_addr + len - 1` (`W0 = 1` allow, `0` deny with PTP `0x201D`).
- Denied inclusive overlaps:
  1. `[0xA02D49000 .. 0xA02D4C000]`: `.data` tail holding RAM-resident stub code.
  2. `[0xA16C00000 .. 0xA1822B000]`: RAM copy of Flash `.text`.
  3. `[0x40000000 .. 0x48000000]`: Primary Flash image and IO window.
  4. `[0x46480000 .. 0x4649FFFF]`: Flash sub-window check.
  5. Item `9` bounds returned by `0x40F8263C(9, sp)`.
- Reachable outside deny-list: page tables `[0xA0650C000 .. 0xA065D0000)`, `.data < 0xA02D49000`, `.bss` `[0xA02D97000 .. 0xA06509000)`.

### Q5–Q6. Remap & Reachable Hooks
- `.rodata` Flash tables (`0x42BB8B80`, `0x42C2DC80`, `0x43ECEC04`) map as 2 MiB L2 blocks (`AP=3` RO, `PXN=1`, `UXN=1`); splitting an L2 entry in RAM (`0xA06511000+`) redirects any 4 KiB VA slice to writable RAM without modifying Flash.
- `.data` below `0xA02D49000` exposes **3,491** 64-bit function pointers (e.g., `RAM 0xA0280E890 -> 0x40271C0C`, `RAM 0xA02823078 -> 0x40ED1CE0`) plus mutable menu page structs (`FT_PAGE 0xA028DD1D0`, `Table 4 0xA028DD270`, `Area_page 0xA028DD360`).

### Q7. Live `zr-qemu` Page-Table Walk & Remap Proof
- Executed in `zr-noble` (`0.5 s` virtual time, `0` exceptions):
  - `VA 0x40160000` -> L3 `PA 0xA06512B00` = `0x40160703` (`4 KiB`, `AP=0`, exec).
  - `VA 0x40200000` -> L2 `PA 0xA06511008` = `0xA16C007CD` (`2 MiB`, RAM `0xA16C00000`, `AP=3`, exec).
  - `VA 0x42C2DC80` -> L2 `PA 0xA065110B0` = `0x60000042C007CD` (`2 MiB`, Flash `0x42C00000`, `AP=3`, `PXN=1/UXN=1`).
  - `VA 0xA06510000` -> L3 `PA 0xA06518880` = `0x60000A0651074F` (`4 KiB`, **`AP=1` EL1 RW**).
- Splitting `VA 0x42C2DC80`'s L2 block via scratch `0xA07001000`/`0xA07002000` changed `gva2gpa 0x42c2dc80` from `gpa: 0x42c2dc80` (`0x0000322b`) to `gpa: 0xa07002c80` (`0xcafe3200`) while leaving Flash `PA 0x42C2DC80` unchanged, then restored `gpa: 0x42c2dc80`.
