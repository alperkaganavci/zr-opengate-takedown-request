# Hook bisect on the camera: rounds 1 to 3, and the turn to case A (2026-12-06, 00:41 to 01:10 UTC)

Executor: ZCode. The owner was at the camera. All work is RAM only. A power off clears each plan.
Approvals of the owner: `approve the hook bisect` (about 00:48 UTC) for the rounds of camera package 9.18, then `approve the case a rounds` (about 01:09 UTC) for the rounds with the trigger in photo mode.
Times come from the session logs in `runs/usb/session-20261206-0047`, `-0057` and `-0103` (gitignored). Each folder holds `session.err` (log), `session.json` (report) and `gate/` (approval files and one report file for each step).

## Start

- About 00:41 UTC the owner wrote `ready`. That is a status, not the approval for a RAM write. I sent nothing. The tool claimed the cable at 00:47:24 UTC and waited.
- 00:48 UTC: the owner wrote `approve the hook bisect`.

## Timeline

| Time (UTC) | Event |
|---|---|
| 00:48:42 to 00:48:48 | Round 1 (`cc`), `inert`: pass. 1,626 write packets, 1,659,764 B, 513 reads |
| 00:49:09 to 00:49:10 | Round 1, `trigger`: pass. 2 write packets, 9 B, 256 reads |
| 00:49:45 to 00:49:50 | Round 1, `threads:after-r1` (35 s after the trigger): STOP. USB bulk-in time-out, 0 reads. The standard session opened, the service session did not |
| about 00:52 | Owner, on the display: `frozen` |
| about 00:55 | Owner: the power button worked. Power off and on with no battery out |
| 00:57:44 | Round 2 tool claims the cable (the camera was back on USB) |
| 00:58:33 to 00:58:39 | Round 2 (`plan,ce`), `inert`: pass. Same counts |
| 00:59:05 to 00:59:06 | Round 2, `trigger`: pass. 2 write packets, 9 B, 256 reads |
| 00:59:41 to 00:59:46 | Round 2, `threads:after-r2` (35 s after the trigger): STOP. Same error, 0 reads |
| about 01:01 | Owner, on the display: `frozen` |
| about 01:02 | Owner: `button`. The power button worked after this stop also |
| 01:03:23 | Round 3 tool claims the cable |
| 01:03:34 to 01:03:38 | Round 3 (`none`), `threads:before-r3`: pass. 513 threads, 2,254 reads, 395,944 B |
| 01:04:14 to 01:04:20 | Round 3, `inert`: pass |
| 01:04:39 to 01:04:41 | Round 3, `trigger`: pass |
| 01:05:16 to 01:05:20 | Round 3, `threads:after-r3` (35 s after the trigger): pass. 513 threads, 2,252 reads, 395,720 B |
| 01:05:37 to 01:05:39 | Round 3, `counters:after-r3`: pass. Magic ok, `safe_mode` 0, all 11 hit counters 0, mask word `0x0`, stub DONE 1380798513, CALLS 1, FAILS 0 |
| 01:06:45 to 01:06:49 | Round 3, `threads:late-r3` (128 s after the trigger): pass. Same table |
| 01:07:05 to 01:07:07 | Round 3, `counters:late-r3`: pass. Same values. The cable is released |
| about 01:09 | Owner: `approve the case a rounds` |

## Results

Each round ran in the running stock live view of video mode (case B). The thread read came 35 seconds after the trigger.

| Round | Mask | Plan hash | Result on the camera |
|---|---|---|---|
| 1 | `cc` (0xe, 3 sites) | `f3f353bb...` | STOP. Display frozen (owner). Power button works |
| 2 | `plan,ce` (0x60, 2 sites) | `e60eb21c...` | STOP. Display frozen (owner). Power button works |
| 3 | `none` (0x0, control) | `d1bb0e0a...` | ALIVE at 35 s, 58 s, 128 s and 146 s. All 11 hit counters 0 |

For comparison, 2026-12-05: all 13 sites, trigger in video mode: stop in 12 to 17 s. After those stops the battery had to come out (report of the owner).

Thread tables: the summary of round 3 (before: DELAY 7, FREE 206, NONE 4, READY 1, SLEEP 6, WPOOL 121, WRECV 3, WRECVT 165) equals the stock video table of 2026-12-05 (17:40:50 UTC) within one thread. The stock photo table of 2026-12-05 has the same summary. So the summary of the thread table does not show the mode.

## Reading

1. The common part of the plan is safe in the running video live view: the page remap, the 13 installed hooks with all gate bits off, and the trigger write. The control round shows this for 146 seconds.
2. `cc` alone stops the camera. `plan,ce` alone stops the camera. Each stop came in the 35 seconds after the trigger.
3. So a hook that changes a value in a running video live view stops the camera. The trigger in a running video live view (case B) is not a path to open gate. A per-site split of case B has no value for the goal.
4. Lead (one fact, not proved): after the `cc` stop and the `plan,ce` stop the power button works. After the all-sites stops of 2026-12-05 it did not. The all-sites stop can be a different, deeper stop. The sites `t5`, `inner`, `cd`, `nrmt`, `crop`, `nctg`, `proxy_main` and `cap` were not active in the two stops of today.

## What the result does not prove

- That `t5` alone or the 7 other sites alone stop the camera. Nobody tested them.
- The exact time of a stop. It is between the trigger and the read 35 seconds later.
- That the frozen display and the silent USB service have one cause. The two signs agreed in the 2 stops and in the 1 pass.

## Next: case A rounds (approval `approve the case a rounds`)

The hooks are active before the video live view starts. The trigger is in photo mode (harmless on 2026-12-05, item 000zp of the handoff). Then the owner turns the dial to video. The owner said on 2026-12-05 that the camera did not freeze at that switch, but when leaving the menu.

Round A1 uses the plan with all 13 sites (`70fffd67...`, `build/ram-injector`). Never trigger it in video mode. Steps: `threads:before-a1`, `inert`, `trigger`, `threads:after-trigger-a1`, `counters:after-trigger-a1` (photo mode). Then the owner turns the dial to video and replies. Then `threads:video-a1`, `counters:video-a1`, and two late pairs. The owner tells what the display shows and does not open the menu.

Open questions for these rounds: does the video live view show open gate with the hooks active from its start? Which sites act in that live view (hit counters)? Does the camera stay alive without a menu action? What happens at a menu action?

## My deviations and errors

- Round 2: the owner powered the camera off and on before I started the tool. I started the tool with the camera already back on USB. No replug was necessary.
- Round 3: the owner replied `button` only. I took it as the status after a passive USB list (camera on USB, no `ptpcamerad`), and I added a thread read before the writes.
- I told the owner at about 01:08 UTC that "a hook that changes a value in a running video live view stops the camera". That sentence is a reading of 2 groups of 4, with the control. The session note has the limits.

## Round A1: the trigger in photo mode, then the dial to video (01:13 to 01:18 UTC)

Approval: `approve the case a rounds` (owner, about 01:09 UTC). Plan with all 13 sites `70fffd67...`. Session `runs/usb/session-20261206-0114`.

| Time (UTC) | Event |
|---|---|
| 01:13:59 | The tool claims the cable |
| 01:14:16 | `threads:before-a1`: pass. 513 threads |
| 01:14:40 | `inert`: pass |
| 01:15:05 | `trigger`: pass, in photo mode |
| 01:15:16 | `threads:after-trigger-a1`: pass. Same table |
| 01:15:25 | `counters:after-trigger-a1`: `t5` 12, all other sites 0, mask word `0x1fff` |
| about 01:16 | The owner turned the dial to video (time not known) |
| 01:17:22 to 01:17:27 | `threads:video-a1`: STOP. USB bulk-in time-out, 0 reads |

The owner: the live view was "a little bit taller" with "tiny amount of black bars on left and right". Then it froze. The owner noticed no run time before the freeze. The power button worked (reply `button`). Steps 7 to 11 did not run.

## The watch rounds (trigger in the running video live view, reads back to back, 01:30 to 01:55 UTC)

Method. The session tool has 24 steps: `inert`, `trigger`, then 22 read steps (`counters:0`, `threads:0`, `counters:1`, `counters:2`, `threads:1`, and so on to `threads:late`). A local driver script releases each read step when the report of the step before it is there (`/tmp/zreview-scripts/watch_driver.py`, not in the repository). So a counters read comes about 1.5 seconds after the one before it, with a thread table between each pair. The tool refuses a label whose capture file exists, so each round has its own label prefix.

Camera mode of the owner: video mode, 6K 25p, R3D NE. Round N1: N-RAW.

| Round | Mask | Session | Trigger (UTC) | Result |
|---|---|---|---|---|
| W1 | `cc` (0xe) | `0131` | 01:30:35 | STOP. The first counters read began at 01:30:36 and got no answer (01:30:41). The stop came within 1 second |
| S1 | `t5` (0x1) | `0136` | 01:36:49 | ALIVE. 24 steps pass to 01:37:50. `t5`: 6 at +2 s, 18 at +8 s, 24 at +10 s, 36 at +16 s, 126 at +56 s (about 2 per second). All other counters 0. Thread tables equal the stock table |
| O1 | `others` (0x1f91: `t5`, `inner`, `cd`, `nrmt`, `crop`, `nctg`, `proxy_main`, `cap`) | `0142` | 01:43:16 | ALIVE. 24 steps pass to 01:44:17. `t5` 126. The 7 other sites: 0 hits. Thread tables equal the stock table |
| C1 | `cluster_c_select` (0x2) | `0145` | 01:45:47 | ALIVE. 24 steps pass to 01:46:48. `cc` 0: the site did not run |
| U1 | `cluster_c_374` (0x4) | `0147` | 01:49:42 | STOP within 1 second (the first read began at 01:49:42, no answer at 01:49:47) |
| F1 | `cluster_c_fallback` (0x8) | `0152` | 01:51:44 | STOP within 1 second (no answer at 01:51:49) |
| N1 | `cc` (0xe), N-RAW 6K 25p | `0154` | 01:54:25 | STOP within 1 second (no answer at 01:54:31) |

An armed session `0121` (the first attempt of W1) claimed the cable at 01:22:55 and ran no step. I stopped it at 01:28 UTC.

## Decisions and statements of the owner (01:23 to 01:54 UTC)

- "maybe we should go lower with our ram injections? ... can you drop some subagents to investigate another approach". So three research subagents ran.
- Camera mode: "6k 25fps mode with R3D NE RAW mode". The lead "the frame rate is too high" is void.
- On hardware ports: "cant do tht". Dropped.
- On the plan to build two tool steps first: "as you said this takes long so instead of lets try it on cam". So the rounds went on with the plans that exist.
- "What if we try in h265 first?". My answer: the ZR has 6K only in the raw formats. Our hooks match the 6K raw size. The Z 8 patch restricts 3:2 to RAW. A test in N-RAW is the useful codec test. The owner set N-RAW for round N1.

## Subagents (01:26 to 01:33 UTC)

Three read-only research subagents. Reports: `notes/research/z8-reference-audit-20261206.md`, `notes/research/open-gate-public-sources-20261206.md`, `notes/research/geometry-consumer-map-20261206.md`. I verified the quotes of the Z 8 change log and the header of `menu_repair_hooks.S` a second time. Token use: 1.0 M, 0.2 M and 1.7 M.

## Reading

1. The common part of the plan is safe in the running video live view. The hook `t5` is safe there (2 calls per second).
2. The 7 recording hooks do not run in the running live view. `cluster_c_select` does not run there. Nobody tested their values on the camera.
3. Each of the 2 Cluster C sites that run in the live view stops the camera alone, within 1 second: `cluster_c_374` and `cluster_c_fallback`. Each changes one height from 3402 to 4032 at one store site. This is the smallest case that stops the camera: one site, one value.
4. The codec does not matter. `cc` stops in R3D NE and in N-RAW in the same way.
5. With all hooks active before the video live view starts, the live view comes up with a taller frame, then stops. So the hooks reach the real pipeline.
6. The stop is immediate. No thread table of a stop is possible over USB. After a stop the PTP session opens, the service session does not.
7. Comparison with the reference (Z 8): its leaf hooks wait for a snapshot. The snapshot also switches the sensor driver class and the front-end block, and writes the readout height into each geometry table, with the buffer sizes. Our hooks change one output value at one site. Lead, not proved: the buffers of video mode hold 3402 rows, and the first taller frame writes past a buffer.
8. The power button worked after each stop of today, also after round A1 with all 13 sites. The statement of 2026-12-05 "the all-sites stop needs the battery out" did not repeat.

## What the result does not prove

- Why the camera stops. No read of the memory after a stop exists.
- That `plan` alone or `ce` alone stops the camera. Only the pair was tested.
- The values of the 7 recording hooks and of `cluster_c_select` on the camera.

## Next

1. Offline: the consumer of the value of site 0x4125F398 (function 0x4125F374 and its callers), and the function 0x4125F658 (a lead of another session). Ghidra.
2. Offline: an emulator diff of stock photo mode against stock video mode (register writes). It shows where the firmware selects the full-height readout.
3. Camera, with a new plan and a new approval: the same site with a small height change (for example 3404). It shows if each change stops the camera, or only the large one.
4. Later: the run-time mask write, the hit budget, the strict emulator, snapshots.

## Offline after the session (02:01 to 02:20 UTC)

The owner left after the status report of 01:58 UTC. I worked alone with Ghidra and capstone. No camera command, no plan build.

- Result: the height of hook `cluster_c_374` goes into a format record of one image stream. The function `GetFormat(kind)` at `0x410A89E8` gives that record for 8 of its 85 kinds. For 32 other kinds it gives the full, half, quarter and eighth size from getters with no hook. So one stream object holds the height 4032 and the height 3402 with the hook active.
- The stock firmware has the full height in the photo path (`0x4125F9A8`, `0x4125F498`, `0x41250CE8`). The text "open gate" occurs 0 times in the firmware files.
- Details: `notes/research/cc374-consumer-trace-20261206.md`, handoff item 000zt.
- Error: three status lines to the owner carried times that I did not read from the clock (02:09, 02:14, 02:22; the real time was 02:12 UTC). I corrected this in the next message.
- Emulator (02:30 to 03:00 UTC, 5 runs): new option `--diag-points` of the emulator tool (read-only points in the live view hold window). TH15, TH16 and TH17 failed: a debugger point that goes into a running VM gets no answer. TH18 and TH19 passed with the VM stopped for the insert. Result: the running stock video live view asks for the format record through `0x41254FD0` (74 or more calls per virtual second, stream type 10, four callers) and through `0x41254084` (15 calls per virtual second, 19 stream state objects). `GetFormat` has no hit. Details: `notes/research/emulator-live-callers-20261206.md`.
- The emulator feeds a full-height frame and has no model of the sensor. It cannot show the camera stop.
- Proposal to the owner (03:00 UTC): record test R1 with plan `others` (alive in the live view for 61 s): trigger in the running live view, then a recording of 5 seconds. The clip shows whether the sensor gives the full 4032 rows in movie mode. It waits for the reply `approve the record test`.
- Later, with a new approval: a case A bisect on the camera with the existing plans.

## Record test R1 and R1b (03:05 to 03:38 UTC)

Approval: `approve the record test` (owner, about 03:05 UTC). Plan `others` (`338c0bbd...`): trigger in the running video live view (N-RAW 6K 25p), then a recording. Sessions `runs/usb/session-20261206-0316`, `-0326`, `-0327`, `-0328-read`, `-0332-read`.

| Time (UTC) | Event |
|---|---|
| 03:16:13 | R1 tool claims the cable, 8 steps. The owner: `ready`, and the question `in nraw?`. My answer: N-RAW 6K 25p. The owner: `go` |
| 03:19:43 to 03:19:49 | `inert`: pass. 1,626 write packets, 1,659,764 B, 513 reads |
| 03:19:57 to 03:19:59 | `trigger`: pass |
| 03:20:00 | `counters:r0`: `t5` 6, all other sites 0, mask `0x1f91` |
| about 03:21 to 03:23 | Owner: no recording starts. The camera does not see the SD card, also after a new insertion of the card |
| 03:22:40 to 03:22:42 | `counters:r1`: `t5` 30, all other sites 0. The camera answers |
| 03:23:39 to 03:23:40 | `threads:r1`: STOP. USB bulk-out failed, Errno 19 (the device went away). 0 reads |
| about 03:24 | Owner: the camera does not let a recording start with the USB cable in (setting "upload priority"). The USB device was gone since 03:23:40, and the plan was gone at 03:26:05, so the camera had a restart in this time |
| 03:25:55 to 03:26:05 | Read session, `counters:rc0`: magic ABSENT. The plan was gone |

Then the owner wrote: "We need to inject the ram and I need to unplug the usb otherwise it doesnt let me record". I took that as the instruction to inject the same plan for the same test. The plan hash did not change.

| Time (UTC) | Event |
|---|---|
| 03:26:54 | R1b tool claims the cable, 3 steps |
| 03:27:03 to 03:27:09 | `inert`: pass |
| 03:27:09 to 03:27:11 | `trigger`: pass |
| 03:27:13 | `counters:ri0`: `t5` 6, all other sites 0, mask `0x1f91` |
| 03:28:07 | The camera is gone from USB (cable out) |
| about 03:28:10 to 03:28:28 | Owner: recording with the cable out. "no errors, no freezes" |
| 03:28:30 | Read session claims the cable (cable in again) |
| 03:28:58 | `counters:ri1`: `t5` 17, `inner` 213, `nrmt` 205, `crop` 205, `nctg` 1, `proxy_main` 1; `cc`, `plan`, `ce`, `cd`, `cap` 0 |
| 03:29:03 | `threads:ri1`: pass. 513 threads, 2,252 reads |
| 03:29:04 | `counters:ri2`: `t5` 29, the other counters the same |
| 03:29:09 | `threads:rilate`: pass. Same table |
| about 03:30 | Owner on the playback: `wide`. The owner changed the USB setting from "upload priority" to "shooting priority" |
| 03:32:45 | `counters:ri3`: `t5` 47, the other counters the same. The plan was still in RAM |
| about 03:33 | Owner: no recording with the cable in also in "shooting priority" |
| 03:35:21 | I stopped the tool and the watcher |
| about 03:37 | Owner: stock clip after a power cycle, both clips copied to `captures/clips-r1/` |
| 03:42 to 03:49 | File analysis on the Mac: `notes/research/record-test-nraw-file-20261206.md` |

Result: the clip with hooks is 6060 x 4040 (195 frames), and the camera stayed alive. The frames are almost empty. The details are in the research note.

## Case A record rounds R2 (03:50 to 04:00 UTC)

Approval: `approve the case a record rounds` (owner, about 03:52 UTC). Plan: I inject in photo mode. Then the owner unplugs the cable, turns the dial to video and records at once. So the hooks are active from the start of the video pipeline.

New plan `no-cc` (`all,!cc`, built 03:50 UTC with the mask option of the builder): 10 sites (`t5`, `inner`, `plan`, `ce`, `cd`, `nrmt`, `crop`, `nctg`, `proxy_main`, `cap`), mask `0x1ff1`, hash `b34e0552...`, folder `build/ram-injector-mask-no-cc`. The dry run was correct.

R2-a, session `runs/usb/session-20261206-0353-r2a`:

| Time (UTC) | Event |
|---|---|
| 03:53:30 | The tool claims the cable. The owner: photo mode, `ready` |
| 03:54:23 to 03:54:30 | `inert`: pass |
| 03:54:30 to 03:54:32 | `trigger`: pass, in photo mode |
| 03:54:33 | `counters:n0`: `t5` 6, all other sites 0, mask `0x1ff1` |
| about 03:54:40 to 03:55:20 | Owner: cable out, dial to video: black screen, freeze at once |
| 03:55:30 | The read session of my wrapper claims the cable: the camera was back on USB in the frozen state. No step ran. I stopped that session at about 03:56 UTC. So I have no read of this frozen state |

R2-b, plan with all 13 sites (`70fffd67...`, mask `0x1fff`), sessions `runs/usb/session-20261206-0356-r2b` and `-0357-r2b`:

| Time (UTC) | Event |
|---|---|
| 03:56:09 | The first tool claims the cable |
| 03:56:48 | `inert`: STOP at the first packet. USB bulk-out failed, Errno 19. 0 write packets, 0 reads: the device went away between 03:56:09 and 03:56:48. Nothing went to the camera |
| 03:57:12 | The second tool claims the cable |
| 03:57:22 to 03:57:28 | `inert`: pass |
| 03:57:30 | `trigger`: pass, in photo mode |
| 03:57:32 | `counters:a0`: `t5` 6, all other sites 0, mask `0x1fff` |
| 03:57:57 | The camera is gone from USB (cable out) |
| about 03:58 | Owner: dial to video: "Live view worked but it instantly froze". The recording had no chance |
| about 04:00 | Owner: the power button did not work. The battery came out |
| 04:02 | I stopped the tools. The camera work of this session ends here |

The owner on the taller live view: "I think i saw taller view. Same as the photo mode basically, nothing special". That is an impression of a moment, not a proof. It says that the sensor gave a full picture in the taller view for that moment.

Results of R2:

1. Without the three Cluster C sites, the change to video gives a black screen and a freeze. The tall live view needs the Cluster C sites (they give the geometry to the display).
2. With all 13 sites, the change to video gives the tall live view and then an instant freeze. In round A1 the owner saw a run time of the live view (not measured). This time the power button did not work after the stop.
3. No recording was possible in the two rounds. The question of R1 (does the sensor give the full height in movie mode) is open, with one impression that says yes.
4. The three ways to start the video pipeline with the tall plan (`plan`, `ce`) stop the camera: trigger in a running live view (round 2, stop in 35 s), trigger in photo mode without Cluster C (R2-a, at once), trigger in photo mode with all sites (R2-b, at once).

## Case A bisect rounds C1 to C3 (04:45 to 05:05 UTC)

Approval: `approve the case a bisect rounds` (owner, before the start of C1). The approval covers four case A rounds with the trigger in photo mode: `only-plan` (C1), `only-ce` (C2), `cc` (C3) and `cc-plan-ce` (C4), with counter and thread reads. Question: which site stops the video start in case A, and does a smaller set than all 13 sites stay alive with a tall live view?

Two tool facts of these rounds:

- **Stale USB handle (3 times: R2-b, C2, C3).** When the tool claims the cable during the boot of the camera, the first `inert` stops at the first packet. The error is Errno 19. 0 write packets and 0 reads went out. Start the tool only when the camera is fully up (`ready` plus some seconds), or retry in a new session folder.
- **No read in the two dead states.** A read on the frozen camera (C1) and in the stalled-stream state (C2) gives `USB bulk-in failed: [Errno 60] Operation timed out` with 0 reads. The report says `standard_session: owned` and `maintenance_session: not_opened`. So no thread table of a stop in case A exists.

C1, plan `only-plan` (`b19d9deb...`, mask `0x20`, one site: `plan`), session `runs/usb/session-20261206-0445-c1`, read session `-0448-c1-read`:

| Time (UTC) | Event |
|---|---|
| 04:47:54 | The tool claims the cable. Photo mode, `ready` |
| 04:48:08 to 04:48:14 | `inert`: pass |
| 04:48:15 to 04:48:16 | `trigger`: pass, in photo mode |
| 04:48:18 | `counters:c10`: all 11 hit counters 0, mask `0x20` |
| 04:48:42 | The camera is gone from USB (cable out) |
| 04:48 to 04:49 | Owner: dial to video: "it looks wide and froze immeditaly" |
| 04:49:02 | The read session claims the cable (owner: `in`) |
| 04:49:37 to 04:49:42 | `counters:c11`: STOP. Errno 60 on bulk-in. 0 reads |
| | Owner: "Power button worked, ready" |

C2, plan `only-ce` (`6bb8788d...`, mask `0x40`, one site: `ce`), sessions `-0450-c2` and `-0450-c2b`, read session `-0451-c2-read`:

| Time (UTC) | Event |
|---|---|
| 04:49:51 | The first tool claims the cable |
| 04:50:34 | `inert`: STOP at the first packet. Errno 19. 0 write packets, 0 reads |
| 04:50:46 | The second tool claims the cable |
| 04:50:56 to 04:51:03 | `inert`: pass |
| 04:51:03 to 04:51:04 | `trigger`: pass, in photo mode |
| 04:51:06 | `counters:c20`: all 11 hit counters 0, mask `0x40` |
| 04:51:57 | The camera is gone from USB (cable out) |
| 04:52 | Owner: dial to video: "It's wide, the view was live 1-2 seconds and froze afterwards when I tried to focus, now everything in the hud (like voice recording bar is workig) but live view does not. Also I can switch between photo and video without camera being frozen" |
| 04:52:16 | The read session claims the cable (owner: `plugged in`) |
| 04:53:38 to 04:53:43 | `counters:c21`: STOP. Errno 60 on bulk-in. 0 reads |
| | Owner, after the change back to photo mode: `now its frozen` |

C3, plan `cc` (`f3f353bb...`, mask `0xe`, three sites: Cluster C), sessions `-0455-c3` and `-0455-c3b`:

| Time (UTC) | Event |
|---|---|
| 04:54:37 | The first tool claims the cable |
| 04:55:13 | `inert`: STOP at the first packet. Errno 19. 0 write packets, 0 reads |
| 04:55:25 | The second tool claims the cable |
| 04:55:36 to 04:55:42 | `inert`: pass |
| 04:55:42 to 04:55:43 | `trigger`: pass, in photo mode |
| 04:55:45 | `counters:c30`: all 11 hit counters 0, mask `0xe` |
| 04:56:22 | The camera is gone from USB (cable out) |
| 04:57 | The owner asks for a compaction. The session stops here |
| 05:00 | State at the save: the result of C3 is not known. The read session `-0455-c3-read` (steps `counters:c31`, `threads:c31`, `counters:c32`, `threads:c3late`) waits for the return of the camera. No step ran. The plan `cc` is in RAM until a power off |
| 05:03 to 05:05 | Owner: `btw it was stuck in a black screen, frozen and the camera turned off itself after 30-50 secs`. The camera went off by itself. So the plan is gone and no read of C3 exists |
| 05:05 | I stop the read session `-0455-c3-read`. No step ran |

Results of C1 to C3:

1. In case A one site is enough for a stop. `plan` alone stops the camera at the change to video, with the stock wide live view (C1).
2. `ce` alone gives a third state (C2). The wide live view runs 1 to 2 seconds. Then the live view stops at the first focus attempt. The HUD and the mode switch stay alive for a time. The USB service mode gives no answer. Then the camera freezes.
3. The stop of case A comes with a wide live view when the Cluster C sites are off (`plan` alone, `no-cc`). A tall live view came only with the Cluster C sites on (A1, R2-b).
4. `cc` alone (C3) gives a black screen, a freeze, and a power off by itself after 30 to 50 seconds (an estimate of the owner). The self power-off is new. The earlier stops (A1, R2-a, R2-b, C1, C2) stayed frozen until the owner used the power button or the battery.
5. So each of the three groups alone stops the camera at the video start in case A: `plan` at once with the wide view, `ce` after 1 to 2 seconds with the wide view, `cc` with a black screen. A tall live view at the start came only with all 13 sites on (A1, R2-b).
6. C4 (`cc,plan,ce`) is in the next section.

## Case A bisect round C4 (05:16 to 05:24 UTC)

Plan `cc-plan-ce` (`1ae1a4c8...`, mask `0x6e`, 5 sites: the three Cluster C sites, `plan`, `ce`). Same approval, the last of the four rounds. Session `runs/usb/session-20261206-0516-c4`, read session `-0516-c4-read`:

| Time (UTC) | Event |
|---|---|
| after 05:07 | Owner: `ready plugged in`. Fresh boot, photo mode, cable in |
| 05:16:52 | The tool claims the cable. The camera was fully up |
| 05:17:07 to 05:17:13 | `inert`: pass |
| 05:17:14 to 05:17:15 | `trigger`: pass, in photo mode |
| 05:17:17 | `counters:c40`: all 11 hit counters 0, mask `0x6e` |
| 05:17 to 05:22 | Owner: cable out, dial to video: `it immeditaly froze and what happens is basically photo mode's liveview gets stuck when I change the modes. Frozen` |
| 05:22:26 | The read session claims the cable (owner: cable in, camera frozen). No approval file, so nothing went out |
| 05:24:27 | I stop the read session and the watcher. 0 packets, 0 reads |

Results of C4:

1. With `cc,plan,ce` the video live view does not start. The photo live view stays on the display as a fixed picture, and the camera freezes at once.
2. So a tall video live view at the start needs the three Cluster C sites AND the 8 sites of `others`: `cc,plan,ce` without `others` sticks on the photo picture, `no-cc` (`others` with `plan`, `ce`) gives a black screen, `all` gives the tall live view.

## Result of the case A bisect (C1 to C4, with A1, R2-a, R2-b)

| Plan in case A (trigger in photo mode, then the dial to video) | Sites | Result at the change to video |
|---|---|---|
| `only-plan` (C1) | 1 | wide live view, freeze at once |
| `only-ce` (C2) | 1 | wide live view 1 to 2 s, live view dead at the focus, later frozen |
| `cc` (C3) | 3 | black screen, freeze, power off by itself after 30 to 50 s |
| `cc-plan-ce` (C4) | 5 | photo picture stays, freeze at once |
| `no-cc` (R2-a) | 10 | black screen, freeze at once |
| `all` (A1, R2-b) | 13 | tall live view, then a freeze |

Reading of the bisect (not proved):

1. Each group alone stops the video start. So no single site is "the error". The 13 hooks are an incomplete set: they change readers of the geometry, and the parts that the hooks do not change (the sensor readout, the buffers, the display and AF geometry) do not follow.
2. The tall live view needs all three groups. Then a later consumer stops the camera.
3. The bisect on the camera cannot go deeper: the USB service dies with each stop, so no thread table of a stop exists. The emulator cannot show these stops (no model of the sensor, the image processor and the encoder).
4. The Z6III patch for the same sensor (reported by z63patch) changes 153 records for open gate: 50 geometry records, 1 replan, 48 AF alias records, and more. It sets the sensor record rows and the size classes. That is a different method from ours: it changes the source records, not the readers.

Next: no camera round without a new approval. Offline work first: find the source of the movie height in the ZR firmware (the records behind the unhooked getters), with the Z 8 and Z6III patches as the model.

## Settings round S1: plan `all` with MF and Electronic VR off (05:30 to 05:35 UTC)

Approval: `approve the case a settings round` (owner, after 05:28 UTC). It covers the `inert` and `trigger` RAM writes of plan `all` (`70fffd67...`, mask `0x1fff`) in photo mode, and the counter and thread reads of this round. The owner set two settings of the video mode before the round: focus mode MF, Electronic VR OFF (owner: "camera was in manual focus mode in video and vibraton reduction was off for both modes"). Session `runs/usb/session-20261206-0531-s1`, read session `-0531-s1-read`:

| Time (UTC) | Event |
|---|---|
| after 05:30 | Owner: `ready done plugged in`. Fresh boot, photo mode, cable in |
| 05:32:04 | The tool claims the cable. The camera was fully up |
| 05:32:13 to 05:32:19 | `inert`: pass |
| 05:32:20 to 05:32:21 | `trigger`: pass, in photo mode |
| 05:32:22 | `counters:s10`: `t5` 6, all other sites 0, mask `0x1fff` |
| 05:32:37 | The camera is gone from USB (cable out) |
| 05:33 to 05:34 | Owner: `black screen frozen` |
| 05:34:49 | I stop the read session and the watcher. No approval file, so nothing went out |

Results of S1:

1. With MF and Electronic VR off, plan `all` gives a black screen and a freeze. The two settings do not prevent the stop.
2. This time plan `all` gave no tall live view (A1 and R2-b gave one for a moment). The settings change the path of the video start, and each path stops.
3. The lead "the stop is in the AF path or the VR path" is void for these two settings. The AF geometry can still be a part of the cause (the firmware runs its coordinate conversion also in MF).

## The Z6III patch as a model (research helper, 05:28 to 05:34 UTC)

A read-only research helper read the sources of the Z6III open-gate patch (z63patch, reported for Z6III C2.01; never run on a camera). The full report is in `notes/research/z63patch-open-gate-roles-20261206.md`. Facts that change our plan:

1. That patch changes software records only: the plan record rows (3432 to 4040), the coded rows (3410 to 4040), the active rows (3402 to 4032), the 4K pairs, 10 RAM data words of the readout (source rows, readout rows, active rows, active top), the sensor-mode classifier (movie type 5 gives class 10 in stock and 8 for open gate), the front-end block of photo mode on the movie path, the recording tags, the AF geometry (49 sites) and the playback class (23 sites).
2. Its geometry set is all-or-none: "a partly installed geometry would be the half-switched state the design warns about".
3. It hooks the call of the live-view plan, not each reader.
4. Its author marks the hardware question open: nobody knows if the sensor and the encoder accept full-height readout at a video frame rate.
5. Our 13 hooks have the roles of its recording tags and its row values. We have no hook for the sensor-mode class, the front-end block and the readout words.

Reading (not proved): our camera stops because the plan asks for 4040 rows and the sensor mode class and the readout words stay at the stock 16:9 values. That fits "each group alone stops the start of video".

Next: offline. Find the ZR sites of the sensor-mode classifier, the readout words, the front-end block and the plan call. Then one plan with all of them, an emulator check, and a new approval for a camera round.

Reading (not proved): in the emulator `plan` and `ce` alone pass, because they change the buffer plan only and the emulator has no model of the sensor and the encoder. On the camera the buffer plan of 4040 rows meets a source that the firmware starts in another way. With `plan` alone the stop is at once. With `ce` alone the first frames pass and the stop comes with the focus. That is the shape of the lockup of the Z 8 patch (the AF area with a 16:9 geometry), but nobody proved that here. With `cc` alone the screen is black: the hooked height comes into the geometry of the streams, and a part that the hooks do not change (the readout, the buffers, the display path) does not follow. The self power-off after 30 to 50 seconds can be a watchdog or the power-off timer of the camera. Nobody knows.

Next: round C4, the next section.

## Design M offline: the geometry source, the correction, the build and emulator TH21 (05:35 to 07:12 UTC)

No camera command in this block. The camera was free. Details: `notes/research/zr-geometry-source-20261206.md`, `notes/research/design-m-build-20261206.md` and handoff items 000zz, 00100 and 00101.

1. **05:35 to 06:08 UTC, the geometry source.** A selector (`0x41260060`) gives one sensor-mode record for each spec. The 6K movie record `0xA029CC448` has the window 6048 x 3402 from row 14 and the readout timing of 4126 lines. A full-height record exists in stock: `0xA029CBE68`, 6048 x 4032 from row 4, 5150 lines. It is the record of the photo live view. The plan function `0x4125D8F0` loads a front-end block: `0xA029CA488` on the movie path, `0xA029CA468` on the photo path. Commit `8d83ded`.
2. **My error, corrected at 06:30 UTC.** My helper scripts read the data of RAM with a constant that was 16 B wrong (`0x9BD744FF0` in place of `0x9BD745000`), from 02:01 UTC on. Two notes got type numbers that were 2 too low. The ZR and the Z6III use the same spec type numbers. I corrected the notes, the handoff and the helpers (commit `126c636`). The hook set and the camera plans were not affected.
3. **06:08 to 06:52 UTC, design M.** 3 new hook sites: the 2 exits of the selector that can give the 6K record (they give the full-height record) and the block load of the plan function (it gives the photo block). The control block is 80 B with 2 new counters. 390 tests pass. The Unicorn tests found one fault in my first version (the resume address of the old `plan` hook); I corrected it before the emulator run. Plans `m-all`, `m-noblock`, `m-mode` and `m-old13`. Commit `084ab93`.
4. **06:48 to 07:00 UTC, emulator TH21.** The 3 plans with the `mode` group do not start the video live view in the emulator. The firmware writes the start register of a hardware unit (`0x1D802108`), and the emulator has no model for it. The counter `mode` shows 21 hits, so the new sites run. The control `m-old13` passes (6060 x 4040, 40 jobs, 0 rejects). The emulator gives no result for design M.

Next: ONE approval of the owner for the camera rounds M1 to M3 in case A.

## Design M on the camera: rounds M1, M1b, M3 and M3b (07:16 to 07:48 UTC)

The owner approved with `approve the design m camera rounds` (about 07:16 UTC). Case A. All four rounds stop the video live view. Details: `notes/research/design-m-camera-and-sensor-mode-20261206.md`.

| Round | Plan | Result (owner) | Counters at the stop |
| --- | --- | --- | --- |
| M1 | `m-all`, photo image area 1:1 and a creative color profile on | a frozen live view, the menu worked | not read |
| M1b | `m-all`, stock photo settings | black screen, frozen | `mode` 209, `ce` 161, `plan` 78, `plan_block` 78, `t5` 18, `cc` 17, all others 0 |
| M3 | `m-mode` alone | black screen; the menu worked for about 2 minutes; then a self power off | not readable |
| M3b | `m-mode` alone again | the same stop | `mode` 209, all others 0 |

M2 (`m-noblock`) was not run. Design M does not work: the full-height photo live view record in place of the 6K movie record stops the video start, with or without the 13 old sites.

New camera facts:

1. After the black screen the camera powers off by itself. The MENU button wakes it, and that wake keeps the RAM. So the counters of the stop are readable then.
2. A power off with the power switch clears the RAM.
3. With a control block in RAM, the plan precondition `control-block-magic-is-absent` refuses a new write. That is correct.
4. In the stopped state the USB service does not answer.

Next (offline): design N = a record in RAM with the movie timing and the full-height window. Then design O = the sensor-mode class. Each camera round needs a new approval.

## Design N: the words of the window, the build and emulator TH22 (08:18 to 09:05 UTC)

After the 4-point answer to the owner (08:17 UTC) I built design N offline. No camera command. The owner can redirect at any time; no approval is in force for a camera round.

- 08:18 to 08:30 UTC: the words of design N. My table of 20 words (from 2 records) was not complete. A test over all 28 records gives 25 words: 17 are a function of (row count, first row) or of the row count; 8 have no one-parameter function and take the value of the full-height records. 11 words of the period, the line count and the family stay stock. New static fact: the firmware reads many table words itself (9 call sites of the selector).
- 08:30 to 08:43 UTC: the build, test first. The hook builder makes the record from the local firmware image (`build_ram_mode_record`, `DESIGN_N_WORDS`); the bundle has `ram_record`; the plan writes it at `OG_CTRL + 0x80` (a second P6 write); the `mode` hook gives that address. 5 new tests, 395 pass. One old test had a stale input (`tests/test_zr_page_walk.py` read the plan folder of the 13 sites); it builds its plan from the live bundle now.
- 08:44 to 08:46 UTC: the 4 plans `n-all` (`8cfd61d5...`), `n-noblock` (`096fe2bb...`), `n-mode` (`2ea446c8...`) and `n-old13` (`9ace02a1...`). The dry run of the sender passes.
- 08:47 to 09:05 UTC: emulator TH22 (4 lines, 18 minutes). `n-old13` passes (6060 x 4040, 40 jobs, R3D clip 135806464 B). The 3 runs with the RAM record do not pass, but at another point than design M: 62 record calls (design M: 21), the phase `liveview_streaming` is reached, then a timeout on the video start callback (`n-mode`, `n-noblock`) or a read of `0x15080030`, a register with no emulator model (`n-all`).

Results and limits: `notes/research/design-n-build-20261206.md`. Next: ONE approval line of the owner for the camera rounds N1 `n-all`, then N2 `n-mode` and N3 `n-noblock` only if N1 stops.

## The Z6III MAIN: decrypt, records and twins (09:13 to 09:54 UTC)

The owner annotated my text "of the Z6III MAIN (needs the owner's `go decrypt`)" (about 09:13 UTC): "you can do this btw thats ok. Problem is I don't have a Z6III but if you can use that repo or do the decrpytion yourself all ok." So the owner approved the download, the decrypt and the reading. No camera command, no repack, no flash.

- 09:16 UTC: download of `Z6_3_0201.bin` (its hash equals the published input hash of z63patch) and decrypt with the ZR key (all checks pass).
- 09:23 UTC: correction of the design N note (the readers of the record). Cause: my helper printed no `add` with a small immediate in FULL mode.
- 09:30 UTC: each path to a record goes through the selector. The entry function `0x4125B694` has 16 callers.
- 09:36 to 09:39 UTC: the ZR and the Z6III have the same 30 sensor-mode records.
- 09:41 UTC: the twin finder. The ZR counterpart of the Z6III classifier is `0x4136DC00` (17 callers), site `0x4136DCE4`.
- 09:48 UTC: design N differs from the record k 0 in 14 words (id, N, the period and the line-count family).

Results: `notes/research/z6iii-main-first-facts-20261206.md`. Two corrections: `0x4125CDA0` is not the counterpart; "design O" is withdrawn. Reading: the classifier hook of z63patch cannot fire; that patch leaves the sensor-mode record stock. One point is open for the owner: I took the package from the public link of the Download Center and did no click on "Accept" for it.

## Design P: the AF geometry of the 3:2 image (09:56 to 12:08 UTC)

Offline, after the message to the owner of 09:56 UTC. No camera command. No approval is in force. The clock reads of this part: 10:18:33, 10:49:15, 11:17:36, 11:18:12, 11:21:34, 11:22:42, 11:25:07, 11:25:08, 11:27:34, 11:29:37, 11:35:11, 11:36:20, 11:42:20, 11:45:08, 11:46:10, 11:47:08, 11:47:46, 11:53:08, 11:54:14, 11:54:54, 12:01:13, 12:01:36, 12:01:56, 12:06:19 and 12:08:19 UTC. Two VM sessions (TH23 and TH23b) are in this part. No camera command.

- Before 10:18:33 UTC: correction of the Z 8 quote in `z6iii-main-first-facts-20261206.md`, in handoff item 00104 and in my session state. The Z 8 patch v0.5.1 has "AF geometry and playback fixes after a live view freeze on the camera". "AF area still 16:9" is a report of a research helper. I did not verify it.
- 09:56 to 10:18:33 UTC: static read of the AF module of the ZR and of the AF code of z63patch (the clone, read only). 2 transforms (forward `0x4124EB58`, inverse `0x4124F8B0`), the size function `0x4125DE50`, the family function `0x4125DC20`. For the types 10 and 12 the planes are 1920 x 1080, and the 2 transforms cut a 16:9 window from the full frame. The ZR twins of the z63patch sites are found with the decrypted Z6III image.
- 10:18:33 to 10:49:15 UTC: probes in Unicorn (local `afprobe.py`, `afmerge.py`, `afuntil.py`, `afstop2.py`, `afmap.py`). The design grows from 3 sites to 5: the 2 sites after the call of the size function set the planes to 1920 x 1280, as the 2 size consumers of z63patch do.
- 10:49:15 to 11:17:36 UTC: tests first, then the hooks. `tests/test_zr_opengate_patch.py` has a new test with the real firmware code of the 2 transforms. The tests found 4 defects in the hook code and the builder (the base register of a macro, the bit test of the type rule, 2 wrong words, the position of the code block). Result: 12 tests pass.
- 11:17:36 to 11:22:42 UTC: pyflakes and the IP guard are clean. The full suite finds 1 failure: the sender has its own list of the counters. Then a second list in the emulator tool, and its control block had 20 words for a format of 21. A test ties the 3 lists to the builder now. Result: 396 pass.
- 11:25:07 to 11:25:08 UTC: the bundle of design P (cave 2712 B) and the 3 plans `p-all` (`49f4371d...`), `p-noblock-af` (`0229590d...`) and `p-mode-af` (`75f45e58...`). The bundle of design N is saved as `build/og-bundle-design-n-20261206`. The dry run of the sender passes for the 3 plans.
- 11:27:34 to 11:29:37 UTC: the full suite with the new bundle as the live bundle finds 1 failure. An injector test had a fixed limit page for 12 staged pages. The builder refuses that page for 14 staged pages, for a correct reason. The test computes the limit now. Result: 396 pass.
- 11:35:11 UTC: I check the number table of the new note against the firmware code. One row was wrong and is corrected. New fact: the remap request table of the stub takes 15 page pairs. Design P uses 14.
- 11:36 to 11:42 UTC: the note `design-p-af-geometry-20261206.md`, 2 new cards (`zr-af-geometry`, `zr-remap-table-limit`), handoff item 00105, my session state. Local commit `b46932b` (11:42 UTC, not pushed).
- 11:47:46 to 11:54:47 UTC: emulator TH23 (2 lines). r01 `p-old13-af` (0x1F1FFF, the 13 old sites and the 5 AF sites; for the emulator only) passes: 6060 x 4040, 40 jobs, 0 rejects, R3D clip 135806464 B, `af` 7605 hits. r02 is not valid: I paired the plan `n-old13` (design N) with the bundle of design P. The flow ran, then the final hook proof failed (`hook 0x4124ec54 (af_crop_fwd) reads 62010054, not the patch`).
- 11:53 to 11:54 UTC: static read of the family function while the VM ran. Each family has 2 records: table B `0xA02D26814` and table A `0xA02D267F0`. `0x4125DCF4` computes spec x B[f] + A[f]. 6 of the 9 callers read table B only, so family 0 changes nothing for them. 3 callers (`0x41250D10`, `0x412510B0`, `0x41250EA4`) read table A too: family 2 adds 304 to the second word of the spec, family 0 adds 0. Correction: the stock family of type 8 is that of the types 2, 3 and 4.
- 11:55 to 12:01 UTC: the guard, test first. The emulator tool refuses a plan that does not remap every page of the bundle before the VM starts (`plan_pages_missing`). 3 tests.
- 12:01:56 to 12:05:40 UTC: emulator TH23b (1 line), the control with the right pair. `p-old13` (0x1FFF, the 13 old sites in the new cave; for the emulator only) passes: 6060 x 4040, 41 jobs, 0 rejects, R3D clip 135806464 B, `af` 0.
- 12:08:19 UTC: the full suite passes (399 tests).

Results and limits: `notes/research/design-p-af-geometry-20261206.md`. Next: the approval lines of the owner. `approve the design n camera rounds` for N1 to N3. `approve the design p camera rounds` for the plans `p-all`, `p-noblock-af` and `p-mode-af`.

## Design N on the camera: the approval and the arming of N1 (18:27 to 22:16 UTC)

The owner writes `approve the design n camera rounds` (clock read 18:27:58 UTC). This approval is in force for the design N rounds only: N1 with the plan `n-all`; only if N1 stops, N2 `n-mode`, then N3 `n-noblock`. The owner did not write the line for design P, so the plans `p-*` are not approved. The clock reads of this part: 18:27:58, 22:08:37, 22:13:23, 22:14:35, 22:14:45, 22:15:07, 22:15:44 and 22:15:48 UTC. No camera command in this part.

- 18:27 to 18:30 UTC: I read the approval. I start a first tool in `runs/usb/session-20261206-1830-n1-unused` as a background task of the harness. I stop it in the same minute: a task of the harness can have a time limit, and a camera round needs processes that live longer. The camera was not on USB. No command went out.
- 18:31 UTC: I arm N1 in `runs/usb/session-20261206-1831-n1`: the watcher (it keeps `ptpcamerad` away) and the session tool, each in its own session. Steps: 1 `inert`, 2 `trigger`, 3 `counters n1-t`. The tool waits for the cable. I send the owner one physical action (photo mode, let the camera start fully, wait 10 seconds, cable in).
- 19:37:41 UTC: the Mac starts again (`sysctl kern.boottime`). The 2 processes are gone with it. The camera did not come on USB for the tool: the folder has only `gate/steps.json`, and `session.json` and `session.err` are 0 bytes. So no step ran and no command went to the camera. `/tmp` is empty after the start. My local helper scripts in `/tmp/zreview-scripts/` (the 3 session wrappers, the release helper and the analysis scripts of the notes) and the clone of z63patch are gone. The tracked tools are not affected.
- About 22:08 UTC: the owner writes `compress and we continue`. Clock read 22:08:37 UTC: no process of mine runs, the camera is not on USB, the VM `zr-noble` is Stopped, `main` is clean at `d91e89b`.
- 22:13 to 22:14 UTC: I write the 5 camera wrappers again, in `runs/session-tools/` (in the repository folder; `runs/` is gitignored, so they stay after a start of the Mac and stay out of Git): `detach.py`, `watch-loop.sh`, `sess.sh`, `sess-after-unplug.sh`, `release.py`. pyflakes is clean. The release helper prints the reports of the round M3b correctly (it releases nothing there, because the reports exist). A dry run of the session tool with `n-all` passes (0 commands sent; `inert` 1599 write packets, 1631476 B). The hashes of the plans `n-all`, `n-mode` and `n-noblock` are the hashes of the design N build.
- 22:15:44 UTC: memory is free (87 percent, no swap). I arm N1 again in `runs/usb/session-20261206-2215-n1`: watcher pid 7132, session tool pid 7134. The same 3 steps and the same plan hash `8cfd61d5...`. The tool waits up to 30 minutes for the cable and up to 40 minutes for each approval file.

Result: N1 is armed and not run at 22:16 UTC. Next: the owner brings the camera on USB (photo mode, started fully), then the 3 steps one at a time, then the read after the cable is out and the dial is on video.

## Design N on the camera: rounds N1, N1b, N2 and N3 (22:20 to 22:47 UTC)

The owner brought the camera on USB at 22:20 UTC (photo mode; format N-RAW 6K 25p N-Log, MF; the `ready` line came without the format, the owner answered it on my question). The approval `approve the design n camera rounds` covered all steps. Details: `notes/research/design-n-camera-20261206.md`.

- 22:21:56 to 22:22:10 UTC: N1 (`n-all`, mask 0xffff), 3 steps pass. `inert` 1599 packets, 1631476 B; `trigger` 2 packets, 9 B; `counters n1-t`: `t5` 6, all other sites 0, `af` 0xFFFEFFFE (not valid with an `n-*` plan), mask 0xffff. Cable released.
- 22:23:20 UTC: the wrapper saw the cable-out. The owner turned the dial to video: **black screen**. Self power off. MENU did not wake the camera; the owner used the power switch.
- 22:25:57 to 22:27:01 UTC: the read tool claimed the cable after the new start; the counter read ran: magic ABSENT, the words garbage. The power switch cleared the RAM. Session STOP (correct).
- 22:28:40 to 22:29:02 UTC: N1b, the repeat of N1 with the same plan and a new folder. 3 steps pass, the same counters as run 1.
- 22:30:33 UTC: cable-out seen. The dial to video: **frozen screen**. The owner plugged the cable in during the freeze; the tool claimed it (22:30:49). The camera switched itself off before I released a step. No command went out. MENU and the shutter half-press did not wake it. I stopped the stale wrapper (22:33:44, process group).
- 22:42:22 to 22:42:31 UTC: N2 (`n-mode`, mask 0x6000), 3 steps pass. All 14 counters 0 in photo mode (`t5` 0 because bit 0 is off). Cable released.
- 22:43:47 UTC: cable-out seen. The dial to video: **frozen screen**. Cable in; claim 22:43:58; counter read released 22:44:07: `Errno 60`, 0 reads. The frozen state takes no USB data. Self power off, MENU: **stayed dark** (22:44:49).
- 22:45:45 to 22:45:55 UTC: N3 (`n-noblock`, mask 0x7fff), 3 steps pass. `t5` 6, the other sites 0.
- 22:46:12 UTC: cable-out seen. The dial to video: **black screen**. Cable in; claim 22:46:24; counter read released 22:46:32: `Errno 60`, 0 reads. Self power off, MENU: **stayed dark**.
- 22:47:46 UTC: watcher stopped. No camera process remains.

Result: **all 3 plans of design N stop the camera at the start of the video live view.** The counters at the stop do not exist: the USB service is dead in the frozen state and the MENU wake fails with design N (0 of 4, against 2 of 4 with design M). Reading: the full-height sensor window in the movie path is enough to stop the video start, with the photo record (design M) and with the modified movie record (design N). Tool fix: the release helper counts a counters step as passed only with the magic present (22:28 UTC).

## Offline after the design N rounds: the Z 8 patch names the freeze cause (22:54 to 23:12 UTC)

The owner approves the offline steps and the use of z63patch ("ok also you can use the z6iii patch as much as you would like maybe we need more hooks and such. Go all offline steps and if we need a camera read as a blocker you tell me cya"). No camera command in this part. Clock reads: 22:54:15, 22:57:29, 22:58:05, 22:59:46, 23:00:10, 23:00:37, 23:01:39, 23:04:03, 23:06:00, 23:08:59 and 23:12:08 UTC.

- 22:54 UTC: clone of `refs/z63patch` (commit `a9a5c1e`, read only). Read of the open-gate group: **z63patch never changes the sensor-mode record.** Stock picks the stock record; the patch post-fixes the plan rows, the dims query, the sensor-setup record copies, the og_sync tables, the size function, the leaves, the classifier, the applier, the NRAW header, the NCTG descriptors, the proxy SPS, the AF (49 records) and the playback (23 records). Our designs M and N changed the record — that path fails on the camera.
- 22:55 to 23:00 UTC: `tools/zr_twin_finder.py` written (tracked tool; masked instruction match, Z6III to ZR; the code base of both images is `0x40160000`). It finds the twins of functions with equal prologues: the selector entry `0x4125B694` (unique), the family function `0x4125DC20`, the D2E0 twin `0x4125DBE4`, the zoom getter `0x403FB798`, the playback functions, the leaves. It cannot find twins whose prologues differ (the transforms, the plan function, the classifier). The known classifier twin `0x4136DC00` is in its candidate list (20 candidates).
- 23:01 to 23:09 UTC: the Ghidra project `zr_slice` (slice `0x40DEF464..0x412C0000`) still works. New script `runs/ghidra/scripts/DecompSites.java`: it decompiles the containing function of each call site. The 16 BL callers of the selector wrapper `0x4125B694` are found by byte search and decompiled; one caller (`0x41259da8`) reads the record window words `+0x15c/+0x15e` into a rectangle. The REA MCP path is too slow for this image (the client times out at 30 s per call during the first analysis).
- 23:10 UTC: read of the Z 8 patch (`refs/NikonFirmwarePatch`, v0.5.1). Its `driver_hook` replaces one `mov w9, #7` — the video default sensor driver — with 2, the full-height continuous driver, on the 3:2 path; plus a plan height hook and a frontend block hook. **The changelog of v0.5.1, issue #57: "4.1K 3:2 live view no longer freezes before recording. … live view could lock up within about ten seconds even without recording, the power switch had no effect … the cause: the AF area was still converted with the 16:9 geometry, and the computed focus rectangle went out of the coordinate range."**
- 23:12 UTC: the reading. OUR camera freeze has the same cause. With the 13 old sites the live view is tall, but the AF keeps the 16:9 geometry, so the focus rectangle goes out of range (C2: `ce` alone stopped at the first focus attempt; A1: tall live view, instant freeze, power button dead; the design N record stops are harder because the sensor register values change too). Design P gives the 3:2 AF geometry. The next camera candidate is the existing plan `p-old13-af` (0x1F1FFF = the 13 old sites + the 5 AF sites, no `mode`, no `plan_block`, hash `e29417f0...`).

Result: the reading is in the repo (handoff item 00108). Next: the owner decides on the camera round of `p-old13-af`; offline continues with the AF site twins and the playback records.

## My errors in the record rounds

- My release helper went on after a failed step: in R1 and in the first R2-b session it wrote the approval files of the next steps after the session had ended. No command went out (the session tool was gone). The helper now must stop at the first failed step.
- R2-a: the wrapper started the read session while the camera was frozen (03:55:30). I stopped it and tried no read. A read of the frozen state was possible for about 30 seconds and is now lost.
- I wrote to the owner that the camera takes no card with the cable in because of "upload priority". The setting change of the owner showed that the cause is another one. The cause is not known.
- The first `inert` of R2-b failed with a stale USB handle (the camera came on USB again between the claim and the first packet). The retry passed.

## My errors
- My camera wrappers were in `/tmp`. The start of the Mac at 19:37:41 UTC removed them, and the first arming of N1 died with it. No command went out. The wrappers are in `runs/session-tools/` now. Lesson: a script that a camera round needs lives in the repository folder, not in `/tmp`. A detached process does not live through a start of the Mac: after a start, arm again and use a new folder.
- The run list of TH23 paired the plan `n-old13` with the bundle of design P. So the control line is not valid. For the emulator, the plan and the bundle must come from the same build. The emulator tool checks that before the VM starts now. TH23b is the valid control.
- The design P note had a wrong family value for type 8. I wrote it from my context. A new decode of the jump table, and 16 new rows in the test table, corrected it (the firmware code in Unicorn confirms each value).
- The first text left the 7 other callers of the family function as an open point. The static read took about 1 minute. Lesson: do the cheap static read before a note names a point as open.
- The number table of the design P note had a wrong row. I wrote that the stock inverse transform keeps 1080 rows at the merge. The firmware code gives 1280 rows there (the stock crop of the inverse transform). A check script found it (11:35 UTC). Lesson: check each number of a note against the code before the note goes into a commit.
- I wrote that the remap request table takes 17 page pairs. Its room is 256 B, so the maximum is 15 pairs. A line of code gave the correct number (11:35 UTC).
- A new test assertion compared byte offsets with word offsets. I corrected the test line.
- The counter `af` was missing in 2 tools (the sender and the emulator tool). The full suite found the first. A search for the older counter names in `tools/` found the second. From now on: a new field of the control block goes into each list, and one test compares the lists.
- My disassembly helper printed no `add` instruction with a small immediate value in its FULL mode. So my first text on the readers of the record named wrong offsets (corrected 09:23 UTC). The FULL mode prints every instruction now.
- I named `0x4125CDA0(index)` the counterpart of the Z6III classifier without the Z6III image. The twin finder with the decrypted image gives `0x4136DC00`. "Design O" is withdrawn.
- I counted 28 sensor-mode records. The grid has 30.


- I called the group `others` "the 7 small hooks". It has 8 hooks: `t5` plus 7. Corrected in the next message.
- A second round with the labels of the first was refused by the tool (the capture file exists). That is correct behavior. Labels have a prefix for each round since then.
- The driver call with absolute paths failed in the shell wrapper ("permission denied"). A wrapper script fixed it. No command went to the camera.
