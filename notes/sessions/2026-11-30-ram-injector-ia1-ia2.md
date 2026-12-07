# 2026-11-30-ram-injector-ia1-ia2: Summary: RAM-only injector — IA1–IA4 complete

> Converted to a normal note on 2026-12-05. Origin: `.planning/quick/20261130-ram-injector-ia1-ia2/`. The original text follows without changes. The metadata of the original file is at the end.

## Part 2: the result (former `SUMMARY.md`)

## Summary: RAM-only injector — IA1–IA4 complete

- **Date:** 2026-12-01
- **Status:** IA1–IA4 all passed on the pure RAM-only route. Zero camera or USB contact at all times. No firmware file modified.
- **Companion handoff:** `docs/handoff-ram-injector-qualification.md`.

### Done and verified

1. **Step 2 offline artifacts (all committed):**
   - `tools/zr_ram_injector.py`: plan builder — 20 writes, 59 `F033` packets (≤1024 B), phases P1..P7, emit `build/ram-injector/plan.json` and `build/ram-injector-safe/plan.json` (+ per-write payloads).
   - `tools/zr_page_walk.py`: offline page-table walk simulator (5 tests).
   - `tools/zr_split_probe.py`: Unicorn proof that the firmware map core `0x40172B88` splits a live 2 MiB block for a `0x1000` request (pool page 17 → 18, hook L3 entry → staging PA, `w0 = 0`).
   - `tools/zr_ram_injector_apply.py`: the emulator apply+chain runner.
   - `patches/c200_opengate/og_remap_stub.S`: chaining stub (404 B), 7 Unicorn tests.
2. **IA1 passed** (`build/zr-qemu/runs/ia1/r01-receipt.json`): all 20 writes applied through the live MMU and read back byte-exact; the stub chained to `0x4085A670` in ~0.2 s from an idle-CPU hijack; args/SP/callee-saved (incl. `x29`) restored; five touched blocks split into sequential pool L3 pages `0xA06521000..0xA06525000`; 11 hook VAs fetch the patched bytes; untouched pages stay stock; `OG_CTRL` done flag + call counter set; the trigger slot restored to `0x4085A670`; the firmware keeps running.
3. **Regression check:** the B63 route (bundle injection) still brings the UI up and records video; it failed late only on a `skipped_remapped` AttributeError, which is now fixed in the real `ObservedMcuPeer.__init__`.

### Facts the emulator run forced into the design

- Writable pages are **execute-never at EL1 in a two-range regime** (QEMU `get_S1prot`: `xn = pxn || (user_rw & PAGE_WRITE)`): the stub PA needs two aliases, `0x80000000` RW write alias and `0x80001000` RO `PXN=0` fetch alias, same PA.
- **`MAIR_EL1` is bootloader-set**: no `msr mair` exists in the application image; attribute index 4 prefetch-aborted, so the stub page uses `AttrIndx = 3` (WB).
- The stub **masks IRQs** (DAIF saved/restored); a preempted remap is inconsistent, and an emulator preempted hijack never resumed.
- Breakpoint inserts on **remapped pages hang** in this QEMU build: filtered via `RAM_INJECTOR_TOUCHED_L2`; the OG_CTRL hit counters replace those observers.
- Hijack hygiene: hijack the idle CPU (`0x40189A94`), never a masked `wfi`, boot observers stay off after the chain, the peer re-arms its own observers via `peer.points`.
- GDB RSP register values are raw little-endian bytes; the aarch64 layout (x0..x30 = 0..30, SP = 31, PC = 32) is confirmed by a write-then-HMP check.

### IA2 passed (2026-12-01)

`build/zr-qemu/runs/ia2/r01-receipt.json`: `passed = true`, `injection.mode = ram-injector`. Review found and removed an accidental bundle pre-injection. The pure RAM-only rerun recorded and stopped a `135,806,464`-byte `DSC_0001.R3D`: `6060x4040` coded, `6048x4032` active, 41 encoder jobs/acks, zero rejects, clean exFAT, zero faults/tripwires/`Z9_UNKNOWN`. Start and stop committed actor states `6` and `0`.

The earlier REC-start timeout was a **measurement error**, not a recording failure: that run had 40 open-gate encoder jobs and zero rejects. Callback breakpoints on remapped pages did not fire. The RAM route now polls actor states instead. C 2.00 static analysis proves state `5 -> 6` only on zero-result start and `7 -> 0` only on zero-result stop. All post-chain observer re-arms now use the remapped-page call-site filter. `cap_clamp` is cleared: one hit, expected `9,043,968`-byte capacity, zero rejects.

**The chain timing rule:** the 88-graphics-DMA freeze was the trigger armed during boot. `--defer-chain` applies P1–P6 early and arms P7 last at an idle visible UI. This is the real-camera order.

### IA3 passed (2026-12-01)

`build/zr-qemu/runs/ia3/r01-receipt.json`: `passed = true`, `injection.mode = ram-injector`, `safe_mode = 1`, all 11 hook counters zero. Pure RAM-only safe mode recorded `6060x3410` coded / `6048x3402` active, `116,391,424` bytes, 42 encoder jobs/acks, zero rejects, clean exFAT, zero faults/tripwires/`Z9_UNKNOWN`.

Two earlier mixed-route attempts hit a stale menu rail. A conditional `RIGHT`/`LEFT` refocus after a no-op tab key fixed the harness.

### IA4 passed (2026-12-01)

`build/zr-qemu/runs/ia4/r01-receipt.json`: `passed = true`, pure `ram-injector`, deferred chain passed, real Firmware version page reached at step 11, `C 2.00`, update entry disabled, zero tripwires/faults/`Z9_UNKNOWN`. The page image is byte-identical to D4 (`6b50b047...f84c4`). The post-chain page BP did not fire, so the RAM route uses that exact D4 image as visual fallback proof.

### Resume order

1. Emulator qualification and the Pre-Camera Readiness Report are complete.
2. Ask the owner for separate approval of ONE `F032` read of `0xA029DE4F8` to confirm the live stock trigger value `0x4085A670`. Send no write. Every RAM write needs different explicit approval.

### Verification at save time

- Full suite: **243 passed**; `ip_guard`: **0** violations; `git diff --check`: clean.
- Earlier work is pushed through `3a41276`. The IA2–IA4 fixes and documentation are working-tree changes. Commit only when the owner asks.

### Correction (2026-12-05)

- The statement above that the application image has no `msr mair` is wrong. The image has three `msr mair_el1` sites: `0x401605E0`, `0x401609B8`, `0x40160B6C`. The stub alias keeps `AttrIndx = 3`. Source: `docs/ram-injector-review-20261205.md`, finding R7.
- Plan schema 1 is superseded. A review found 9 defects in it. The worst one made it certain to fail on a camera. The design as built is plan schema 2: `20261205-ram-injector-schema2/SUMMARY.md`.
