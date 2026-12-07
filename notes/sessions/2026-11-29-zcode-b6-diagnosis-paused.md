# 2026-11-29-zcode-b6-diagnosis-paused: Quick Task Plan: ZCode executor, B6.1 diagnosis (paused)

> Converted to a normal note on 2026-12-05. Origin: `.planning/quick/20261129-zcode-b6-diagnosis-paused/`. The original text follows without changes. The metadata of the original file is at the end.

## Part 1: the task (former `PLAN.md`)

## Quick Task Plan: ZCode executor, B6.1 diagnosis (paused)

- **Date:** 2026-11-29
- **Rules:** `AGENTS.md` 1 to 6. Zero camera commands, zero USB, no firmware file edit, no flash discussion. `refs/` is read-only. One VM at a time. The VM stops and `/tmp/zr-b6-1` is cleaned by a trap.
- **Tasks:**
  1. Review the uncommitted B6.0 and B6.1 files (done).
  2. Diagnose the post-selector57 stall statically before the VM (done; facts in `SUMMARY.md`).
  3. Add diagnosis options to the B6.1 runner and map the video lifecycle points to C 2.00 (done; unit tests `tests/test_zr_video_diag.py`).
  4. Session D1 in `zr-qemu`: upstream flow with trace, b5 flow, upstream recipe (started; see `SUMMARY.md`).
  5. Fix the stall. Record the stock 6K R3D NE clip. Run `pytest` and `ip_guard`. Commit.
  6. B6.2 (remaining hooks, Unicorn tests), B6.3 (3:2 open-gate clip), D4 (safe mode, Firmware version page, Pre-Camera Readiness Report).

## Part 2: the result (former `SUMMARY.md`)

## Summary: ZCode executor, B6.1 diagnosis (paused)

- **Date:** 2026-11-29
- **Status:** Paused by the owner (weekly usage low). No stage is accepted. Zero camera or USB contact.

### Done
1. **Review.** The B6.0 allocator bounds agree with the disassembly (`0x401725A8`, initializer `0x401720D0`).
2. **Static diagnosis, facts:**
   - The key consumer `0x40F39BA4` stores each key frame and posts an event. The pause byte `0xA034E64F8` was 0 in Run 3. The MENU keys arrive. The loss is downstream, in the frozen UI.
   - Channel 2 reads return 0 or the retained value. This equals the neutral model of the upstream recipe.
   - Channel 2 register writes continue (about 46 per second) after the stall. The audio task is alive.
   - B6.1 enables 4 models that the upstream recording recipe does not use.
   - ROM `0x0D` is not in the upstream input set.
3. **Tool additions (uncommitted before this save):**
   - `tools/zr_mcu_peer.py`: `ObservedMcuPeer`, `boot_to_mcu_peer(peer_class=)`.
   - `tools/zr_video_fixtures.py`: `build_video_extra_props(recipe=)`.
   - `tools/zr_video_record.py`: `--flow`, `--stop-after`, `--recipe`, `--lens-status-reply`, `--lifecycle`, `--lifecycle-hot`, `--rom-set`, `--task-dump`; phase trace, task table dump, `tx_frames`, `rx_frames`.
   - Tests: `tests/test_zr_video_diag.py`.
4. **Local helpers (ignored):** `runs/eg-analysis/egx.py`, `runs/eg-analysis/lifecycle_map.py`, `build/zr-qemu/c200_lifecycle_points.json` (53 of 62 points mapped), `runs/zr_vm_run.sh`, `runs/zr_guest_run.sh`, `runs/d1.runlist`.
5. **C 2.00 task table:** pointer `0xA0592E628`, stride `0x78`, thread wrapper `0x40F424F8`, idle resume PC `0x40189A94`.
6. **Session D1:** `runs/zr_vm_run.sh d1 runs/d1.runlist 2400`. All 3 runs ended `rc=1` after about 73 s each with `RuntimeError('dictionary changed size during iteration')`. Cause: a fault in the new persistent observer (a dictionary changed during a loop). The fault is fixed in `ObservedMcuPeer.handle_stop` and is covered by `tests/test_zr_video_diag.py`. The D1 receipts hold no data about the stall. D1 must run again. `zr-noble` is `Stopped`. Receipts (local, ignored): `build/zr-qemu/runs/d1/`. Log: `build/zr-qemu/runs/d1-host.log`.

### Next
1. Read the D1 receipts: `phases`, `task_dumps`, `tx_frames`, `observer_hit_counts`.
2. Fix the stall after the selector switch.
3. B6.1, then B6.2, B6.3, D4.

### Limits
The emulator has no model of the sensor, the image processor, or the encoder. A pass proves the software path only.
