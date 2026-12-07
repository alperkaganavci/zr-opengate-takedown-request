# Nikon ZR C 2.00 — RAM-Only Injector Design (Step 2)

- **Date:** 2026-11-30
- **Scope:** Design and offline plan builder for a RAM-only open-gate injection over the service write command `F033`. No camera command, no USB transfer, no firmware file changed.
- **Inputs:** live camera page tables read in Step 1 (`runs/usb/2026-11-30-step1-mmu-verify.json`, read only), decrypted C 2.00 application `eg2210_0200i0.b`, patch bundle `build/og-bundle/patch_bundle.json`.
- **State 2026-12-05:** this document describes plan schema 2, the design as built. A review on 2026-12-04 found 9 defects in the first plan (`docs/ram-injector-review-20261205.md`). Sections 3 to 7 show the corrected design. The camera procedure is in `docs/camera-step3-ram-injector.md`.

---

## 1. Result of Step 1 (facts from the owner's camera)

| Fact | Value |
|---|---|
| Global `TTBR0` | `0xA0650C000` |
| `mmu_ctx` | `0xA05AD53A0`, `pool_base = 0xA06510000`, `total_pool_pages = 192`, `used_pages = 17` |
| Page 191 (`0xA065CF000`) | free, unallocated, cold-boot `0xFF` fill |
| `L1[1]` (`0x40000000..0x7FFFFFFF`) | table at `0xA06511000` |
| `L1[2]` (`0x80000000..0xBFFFFFFF`) | **zero, unmapped, 1 GiB of free virtual space** |
| `L1[40]` (`0xA00000000..`) | table at `0xA06513000` |
| Copy1 code blocks | `0x40200000..0x41800000` -> `0xA16C00000..`, `AP = 3` (EL1 RO), `PXN = 0`, WB |
| Free RAM block | `0xA07000000`, 2 MiB, `AP = 1` (EL1 RW), `PXN = 1`, WB |
| Pool L3 pages | `0xA0650C000..0xA065CFFFF`, all `AP = 1` (EL1 RW), `PXN = 1`, WB, 0 anomalies |

## 2. Why a direct write to the hook pages is impossible

`F033` calls the same gate as `F032` (`VA 0x4085CD74`). The gate compares **address values**, not mappings:

1. Deny `[0x40000000 .. 0x47FFFFFF]` (primary Flash image and IO window).
2. Deny `[0x46480000 .. 0x4649FFFF]` (Flash sub-window).
3. Deny `[0xA02D49000 .. 0xA02D4C000]` (`.data` tail).
4. Deny `[0xA16C00000 .. 0xA1822B000]` (RAM copy of Flash `.text`, `copy1`).
5. Deny region 9 (`0xA037A0C00`, `0x1FFFC`).

Consequence: **no write reaches `0x40AA7D00`** (hook cave) or `0xA174A7D00` (`copy1` PA), whatever the page table says. A remap of the hook VA does not help the write. The write must go to an address the gate allows.

A second guard limits a write. The range selector `0x413852C4` (`docs/service-command-table.md`, section 6) permits a copy only for a "normal" address: record flags 0 and address below `0xC40000000`. For another address the command answers `0x2001`, but the bytes do not arrive at the address. A write must use an address that both guards permit.

Reachable windows for `F033` (all `0xa0_`, all below `0xC40000000`):

- Page tables `[0xA0650C000 .. 0xA065D0000)`: `AP = 1` EL1 RW.
- `.bss` `[0xA02D97000 .. 0xA06509000)`: EL1 RW.
- Free RAM `[0xA07000000 .. 0xA07C00000)`: EL1 RW.
- `.data` below `0xA02D49000`: EL1 RW.

## 3. The bootstrap problem (two caches and one TLB)

To make a patched instruction live, three things must agree:

1. **Translation.** The CPU must use the new page table entry. Every hook VA is currently in the TLB as a 2 MiB block.
2. **Data cache.** The patched bytes are written by `memcpy` and can stay dirty in the D-cache.
3. **Instruction cache.** The old instructions can stay in the I-cache.

Points 1 to 3 need `tlbi`, `dc` and `ic` instructions, thus code that runs on the camera at EL1. This is the "one-shot remapper stub".

The stub cannot repair its own start. It starts from a page that has no stale translation, no stale instruction, and no dirty cache line. The only such page is a page that was **never mapped and never executed**. `L1[2]` is zero on the owner's camera, so `0x80000000` is exactly that.

**Attribute index (corrected 2026-12-05).** The first draft mapped the stub page with `AttrIndx = 4`. The guest prefetch-aborted on the first fetch at `0x80000000` (vector entry `0x40168800`, fault handler `0x40E033F0`). An earlier note here said that the application image has no `msr mair` instruction. That was wrong. The image has three sites: `0x401605E0`, `0x401609B8` and `0x40160B6C`. The cause of the abort at index 4 is not known. Inference: the last value written makes index 4 a Device type. The plan maps the stub alias with `AttrIndx = 3`, the index of every live Step 1 descriptor.

Consequence for the real camera: the stub page is Write-Back memory. The `F033` copies can leave bytes dirty in the L1 data cache of the service core. The page-table walker and the other cores read memory. The plan therefore ends with 8 padding passes over 49 reserved pages, as its last writes before the trigger (review finding R9). The emulator has no cache model. Only a camera can show the real behavior.

## 4. Chosen layout (schema 2)

| Purpose | Address of the `F033` write | Pool page | Fetch VA | Attributes |
|---|---|---|---|---|
| Reserve | `mmu_ctx` `0xA05AD53B0` (limit) and `0xA05AD53C4` (bitmap) | pages 128 to 191 | none | existing `.bss` |
| New L2 table for `0x80000000..` | `0xA06590000` | 128 | none | WB |
| New L3 table | `0xA06591000` | 129 | none | WB |
| Stub page (code, then request table at `+0x400`) | `0xA06592000` | 130 | `0x80001000` | WB, `AP = 3` (EL1 read-only), `PXN = 0`, `UXN = 1` |
| Staging pages (patched copies) | `0xA06593000 + n*0x1000` | 131 to 141 | `0x80002000 + n*0x1000` | WB, `AP = 1`, `PXN = 1` |
| Padding pages | `0xA0659E000` to `0xA065CE000` | 142 to 190 | none | WB |
| `OG_CTRL` block | `0xA065CF000` | 191 | none | existing pool page |

Every `F033` target is an identity pool VA (`0xA0659xxxx` to `0xA065CF000`) or a field of `mmu_ctx`. Both guards permit each of them. The new L3 table has two valid entries: entry 0 is invalid, and entry 1 is the read-only alias of the stub page. `L1[2]` at `0xA0650C010` points to the new L2 table. No writable alias of the stub page exists.

The hook VA entries in the new L3 tables of the firmware point to the staging PAs and keep the **block attributes** of the original descriptor (`AP = 3` EL1 RO, `PXN = 0`, WB). The code stays read-only and executable, exactly as the stock `copy1` block.

The firmware makes its 5 new L3 tables from pool pages 17 up. The limit of 128 keeps these allocations below the pages of the plan.

## 5. Ordered write plan

| Phase | Writes | Target | Packets |
|---|---|---|---|
| `P0` | `total_pool_pages` = 192 to 128, then bitmap bytes 16 to 23 = `0xFF` | `0xA05AD53B0` (4 B), `0xA05AD53C4` (8 B) | 2 |
| `P1` | New L2 table, 4 KiB | `0xA06590000` | 4 |
| `P2` | New L3 table, 4 KiB | `0xA06591000` | 4 |
| `P3` | `L1[2]` = table descriptor to `0xA06590000` | `0xA0650C010` | 1 |
| `P4` | Stub (512 B), then 11 patched pages | `0xA06592000`, `0xA06593000+` | 45 |
| `P5` | Request table: `count`, magic, 11 `(va, pa)` pairs, chain fields | `0xA06592400` | 1 |
| `P6` | `OG_CTRL` block: magic, `magic_inv`, `safe_mode`, counters | `0xA065CF000` | 1 |
| `PD` | Cache padding: 8 passes over 49 pages | `0xA0659E000..0xA065CE000` | 1,568 |
| `P7` | Trigger: record `+0x30` = `0x80001000` | `0xA029DE4F8`, one 8-byte write | 1 |
| `P8` | Arming write: one zero byte | `0xA0659E000` | 1 |

Rules of the order:

1. `P0` comes first. From then on no allocator can take a page of the plan.
2. `P3` runs after `P1` and `P2`: the new tables must exist before `L1[2]` points to them.
3. `P6` runs before `P7`: the stub does nothing unless the control block magic is valid.
4. `PD` is the last write before the trigger. Its purpose is the data cache (R9).
5. `P7` and `P8` are two commands. The dispatcher loads the slot before the response phase, so `P7` cannot fire the plan on its own command. `P8` is the next `0x94FE` command, and it fires the plan.

### 5.1 Measured plan

`tools/zr_ram_injector.py` builds the plan from the live descriptors and the verified bundle:

| Item | Value |
|---|---|
| Schema | `c200-ram-injector-plan/2` |
| Plan SHA-256 | `16fe19a8a2b874a21476748f350eab79f96a23fa8db95993af38aa88ad753017` |
| L2 blocks to split | `3` (`0x40600000`), `5` (`0x40A00000`), `7` (`0x40E00000`), `8` (`0x41000000`), `9` (`0x41200000`) |
| Patched staging pages | `11` (`9` hook pages plus `2` cave pages) |
| Writes | `29` |
| `F033` packets | `1,628` (each `<= 1024` B) |
| Total bytes | `1,659,769` (`54,137` without the padding) |
| Preconditions | `5` reads |
| Post-trigger checks | `21` reads |
| Stub binary | `508` B of code, `patches/c200_opengate/og_remap_stub.S` |
| Trigger | `0xA029DE4F8` (record `+0x30`), verified against the `0x94FE` record bytes |
| Blockers | none; the emitted plan at `build/ram-injector/plan.json` is `runnable: true` |

The cave at `0x40AA7D00` is `1,208` B, so it crosses the page boundary at `0x40AA8000`. The builder splits every edit at a page boundary and checks the stock bytes of each hook site against `stock_hex` before it accepts the patch.

`tools/zr_page_walk.py` replays the plan onto the live Step 1 tables (`tests/test_zr_page_walk.py`, 6 tests): every hook page resolves to its staged copy with the block attributes, untouched pages inside the five touched blocks keep their stock bytes, and `0x80001000` resolves to the stub.

## 6. Trigger (resolved)

The `0x94FE` record sits at `RAM 0xA029DE4C8`; its `+0x30` field is the response handler
`0x4085A670` (verified against the record bytes at file offset `0x51394C8`). The dispatcher
does `ldr x2, [record, #0x30]; br x2` at the start of the response phase, so one 8-byte `F033`
write to `0xA029DE4F8` redirects the response phase of the **next** `0x94FE` command.
Consequences:

1. The stub runs before the `memcpy` of the command that fires it. The stub restores the slot and tail-calls `0x4085A670`, so the command then completes normally.
2. The trigger is two commands: `P7` puts the stub in the slot, and `P8` fires it (`P8` is an `F033` write of one zero byte into the padding pages).
3. The slot is `.data` below the deny rule `0xA02D49000`, inside the proven writable window.
4. `.data` is rebuilt at each cold boot, so the trigger disappears on its own.
5. A read (`0x94FF` / `F032`) does not go through this slot. A read cannot fire the plan.
6. Before any camera session, the `preconditions` stage reads the slot and four more values. Each read needs the approval of the owner (`safety-rules.md` rule 8).

## 6.1 Stub body (option B, proven)

The stub calls the firmware remap path, which the Unicorn probe `tools/zr_split_probe.py` proved
on the live Step 1 descriptors with a `0x1000` request:

```
0x413867D8(va, pa, 0x1000)
  -> 0x4016EB68 -> 0x40172B88   splits the 2 MiB block: allocates one pool page
                                 (used_pages 17 -> 18), fills 512 page descriptors,
                                 installs the staging PA at the hook L3 entry, w0 = 0
  -> 0x4016F178                 dsb; tlbi vae1is; dsb; isb per 4 KiB page
  -> 0x4016F27C                 ic ialluis / ic ivau; dsb; isb
```

| Option | Stub body | Host writes | State |
|---|---|---|---|
| `A` (hand-rolled) | own `dc`/`tlbi`/`ic`, host writes 5 L3 tables plus the L2 entries | 73,840 B | not used: the host would flip a live 2 MiB block to a table descriptor with no break-before-make, and the cross-core D-cache clean would still be missing |
| `B` (firmware remap) | `dc civac` over the staging VAs, the remap loop, a read-back of the tables, restore the trigger, chain | 54,137 B plus 1,605,632 B of padding | **chosen**: the firmware does the split, the pool allocation, and the TLB/I-cache maintenance; the Unicorn probe covers the split |

The one gap in the firmware path is the D-cache: `F033` copies with plain `memcpy`
(`0x4085D15C -> 0x414888C0`), so the staged bytes can sit dirty in the D-cache of the core
that runs the command, and the instruction fetch after `ic ialluis` reads from PoU. The stub
therefore runs `dc civac` over every staging VA first, with a stride taken from
`CTR_EL0.DminLine` (64 B on the probe). The stub and the copies run in the service task, so
they use the same core (assumption, see the review section 4).

The remap function returns no status. After the loop the stub reads the live tables back for
each pair (`L1[1]`, then the L2 entry, then the L3 entry) and counts a pair that does not map
its staging page at `OG_CTRL + 0x40`.

## 6.2 Stub body and start protocol

The stub page holds three parts:

| Offset | Content |
|---|---|
| `+0x000` | stub code, `508` B |
| `+0x400` | `u32 count`, `u32 magic = 0x524D5031` |
| `+0x408` | `count` pairs of `u64 hook_va`, `u64 staging_pa` |
| `+0x500` | `u64 original_target = 0x4085A670` |
| `+0x508` | `u64 trigger_slot = 0xA029DE4F8` |
| `+0x510` | `u64 staging_va_base = 0x80002000` |

Entry and exit contract (`tests/test_zr_remap_stub.py`, 9 Unicorn tests):

1. Entered with `x0 = x1 = record` where the dispatcher would have called `0x4085A670`.
2. Saves `x0..x7`, `x19..x28`, `x30` on a `0xB0`-byte frame.
3. Validates the table magic. Invalid: restores everything and `ret`s (no branch through
   garbage).
4. Validates `OG_CTRL` magic and the one-shot flag. Not armed or already done: chains
   without doing work, so later dispatches behave as stock.
5. Cleans the staging pages to PoC, runs the remap loop, reads the tables back, restores the
   trigger slot to `0x4085A670`, sets the done flag and the call counter.
6. Restores every register and tail-calls the original target with `br x16`, so the service
   command returns its normal `0x2001` response.

## 7. What `zr-qemu` can and cannot prove

Proved in the emulator on plan schema 2 (runs `ia5`, `ia5b` and `ia5c`. The pass and the stop of each line are in `docs/ram-injector-review-20261205.md` section 5):

1. The plan applies with the reserve intact, and the firmware takes its new L3 tables below the limit.
2. The stub chain works: the stub restores the slot, the arguments and the stack, and chains to `0x4085A670`.
3. Every hook page maps its staging page, and the untouched pages read the stock bytes.
4. The remapped pipeline writes an R3D file of 135,806,464 B with `6060x4040` and the active size `6048x4032`.
5. The safe-mode plan writes the stock geometry (`6060x3410`, `6048x3402`), and a zeroed control block gives the stock geometry with no fault.

Not explained: with the final tools (proof after the UI flow), the safe-mode line and the padding line stopped in 4 of 4 attempts in the menu navigation of the harness, before any recording. Both lines passed with the tools before on the same plan files. The cause is not confirmed (`docs/ram-injector-review-20261205.md` section 5).

Proved offline (no VM, no camera):

1. The firmware remap routine splits a live 2 MiB block for a `0x1000` request: Unicorn probe `tools/zr_split_probe.py` on the real Step 1 descriptors shows pool page `17` allocated, the hook L3 entry pointing at the staging PA, and `w0 = 0`.
2. The stub chain preserves the service command: 9 Unicorn tests (`tests/test_zr_remap_stub.py`) cover the remap loop, the fail counter, the one-shot flag, the unarmed and absent-table exits, and register and stack restoration.
3. The plan geometry resolves as intended: 6 walk tests (`tests/test_zr_page_walk.py`).
4. The gates of the builder, the layout, the reserve and the plan hash: 32 tests (`tests/test_zr_ram_injector.py`).
5. The sender: 21 tests against a fake transport (`tests/test_zr_usb_send_plan.py`).

The emulator has no model of the sensor, the image processor, or the encoder. A pass proves the software path only.

Cannot prove:

1. USB delivery of `F033` (no service endpoint in the emulator). Nobody tested `F033` on a ZR.
2. Cache and TLB effects: QEMU keeps no stale I-cache and no stale TLB across a PTE change, so the maintenance sequence is checked by code review and the Unicorn no-op run, not by the emulator.
3. The physical D-cache clean and the cross-CPU IPI timing on the real SoC.

## 8. Gates and stop conditions

1. `tools/zr_ram_injector.py` refuses a span that overlaps a deny rule, and refuses a write outside the normal range of the selector.
2. The builder never writes a file outside its `--out-dir` (`build/ram-injector/`, gitignored).
3. `tools/zr_usb_send_plan.py` is a dry-run by default. A live run needs the plan hash and, for each write stage, its own approval phrase.
4. A camera session that sends `0x94FE` needs a new, explicit approval of the owner for that step (`safety-rules.md` rule 8).
5. The stop condition of this step is a green `zr-qemu` run plus a signed plan. It is not a camera command.
