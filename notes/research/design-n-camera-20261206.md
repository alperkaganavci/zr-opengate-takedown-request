# Design N on the camera: 3 rounds, 3 stops (2026-12-06, 22:21 to 22:46 UTC)

Approval: `approve the design n camera rounds` (owner, read 18:27:58 UTC). Scope: N1 `n-all`, only if N1 stops N2 `n-mode`, then N3 `n-noblock`; their `inert`, `trigger`, counter and thread reads; case A. Case A = trigger in photo mode, cable out, dial to video.

Camera settings in each round: N-RAW 6K 25p N-Log, MF (owner, 22:20 UTC).

## Result

**All 3 plans of design N stop the camera at the start of the video live view.**

| Round | Plan (mask) | Clock of the trigger | What the owner saw | Counters at the stop |
| --- | --- | --- | --- | --- |
| N1 | `n-all` (0xffff, `8cfd61d5...`) | 22:22:09 | run 1: black screen; run 2 (`n1b`): frozen screen | not readable |
| N2 | `n-mode` (0x6000, `2ea446c8...`) | 22:42:30 | frozen screen | not readable |
| N3 | `n-noblock` (0x7fff, `096fe2bb...`) | 22:45:53 | black screen | not readable |

In photo mode before each trigger the counters were clean: with `n-all` and `n-noblock` `t5` 6 and all other sites 0; with `n-mode` all 14 counters 0. The mask word was right in each read (0xffff, 0x6000, 0x7fff).

## The reads at the stop

1. **The frozen state takes no USB data.** With `n-mode` and with `n-noblock` I plugged the cable in during the freeze and released the counter read within seconds (22:44:07 and 22:46:32). Both reads failed with `USB bulk-in failed: [Errno 60]`, 0 reads. The USB service is dead in the frozen state. This is now confirmed for 4 plans (case A rounds C1, C2, M3 and now N2, N3).
2. **The MENU wake fails with design N plans: 0 of 4.** After the self power off (30 to 50 s), a press on MENU did not light the display in N1 run 1, in N1b (MENU and the shutter-release half-press), in N2 and in N3. With design M the same wake worked 2 of 4 times and gave the counters (`mode` 209). **No counters of a design N stop exist.**
3. **A power off with the power switch clears the RAM** (confirmed again: the read of 22:27:01 after the power switch start of N1 run 1 found the magic absent, the words garbage).
4. In N1b the read tool claimed the cable in the frozen state (22:30:49), then the camera switched itself off before I released a step. No command was sent.

## Reading (not proved)

- `n-mode` alone (bits 13 and 14: the movie record with the 25 full-height window words in RAM; no old 13 sites, no front-end block) stops the video start. Design M (`m-mode`: the photo live view record) stops too. The common factor of both is the **full-height sensor window in the movie path**. The timing words do not save it: design N kept the movie line period 144 and the 4126 lines, and still stopped.
- The stop of design N is harder than the stop of design M: the MENU wake kept the RAM of M1b and M3b, and fails with every design N round. One cause can be a different failure point in the sensor driver, another one a watchdog with a deeper stop.
- Design N does not answer hypothesis H1 ("the RAM record fixes the video start"): the video start fails earlier, with the record alone.

## What this does not prove

- Why the full-height window breaks the start (sensor driver, register writes, a validation, the video pipeline).
- Whether the design P AF sites change the outcome (design P was never on the camera; its plans include the `mode` sites, so the same stop is likely).
- The counters at the design N stop. The USB service is dead in the frozen state, and the MENU wake fails, so with the current tools there is no way to read them.

## Session facts

Session folders in `runs/usb/`: `session-20261206-2215-n1` (N1 run 1), `session-20261206-2222-n1-read` (the read after the power switch start: magic absent), `session-20261206-2228-n1b` (N1 run 2), `session-20261206-2229-n1b-read` (claim in the frozen state, no step released), `session-20261206-2233-n2` (N2), `session-20261206-2242-n2-read` (Errno 60), `session-20261206-2245-n3` (N3), `session-20261206-2245-n3-read` (Errno 60). Watcher stopped 22:47:46 UTC. The camera wrappers are in `runs/session-tools/` (persistent, gitignored). The wrapper `sess-after-unplug.sh` waits for the cable-out and then claims the return of the camera; a stale wrapper is stopped by killing its process group.

Tool fix of this session: the release helper counts a counters step as passed only when the control block magic is present (`magic_ok is True`), the same rule as the session tool (22:28 UTC).

## Next

- Camera: no more design N rounds. The 3 approved plans are used up. A new plan needs a new approval.
- Offline first: read the path from the sensor-mode selector `0x41260060` to the sensor register writes. Question: what does the firmware do with a full-height window at the movie line period (a validation, a second consumer, a driver step that hangs)? The emulator cannot answer this (no sensor model).
- Design P: its plans include the `mode` sites, so they likely stop the same way. The AF geometry is for the time after the tall window works.
