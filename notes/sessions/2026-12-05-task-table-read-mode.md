# 2026-12-05: read mode for the task tables (design F, step 1), and GSD removed for Antigravity

Session note. Executor: ZCode. Camera contact: the session for design F (F1 to F7). Each stage had the approval of the owner. All other work was offline or in the emulator.

The emulator has no model of the sensor, the image processor, or the encoder. A pass proves the software path only.

## What the owner asked

After the report on the emulator test (design L is out) and the removal of GSD from the repository, the owner wrote: "go design F remove ag gsd too". Later: "run emulator dw" and "continue".

That approved 3 things:

1. Step 1 of design F: build and test the read mode for the task tables. Offline. No camera contact.
2. The removal of the GSD definitions for Antigravity at user level of the Mac.
3. Emulator runs for the read mode.

Not approved at that point: a camera command, a push. Later the owner approved stage F1 (Part 3).

## Part 1: the read mode for the task tables

Purpose: read the task tables of the firmware from the frozen camera, to find the context that is stuck at the freeze. Full plan of the camera session: `docs/camera-step3-ram-injector.md`, section 9.

Built:

- `tools/usb_service_protocol.py`: `ServiceModeCollector.open_reads()`. One service session for many short reads. The old method `read_window` opens one session for one span.
- `tools/zr_task_table.py` (new): the read plan, the parser `collect`, and the capture container. Pure code, no USB, no QEMU. The function `dump_task_table` of the emulator tool (`tools/zr_video_record.py`) calls the same parser.
- `tools/zr_usb_live.py`: 2 new modes.
  - `tasks` reads the task tables. It sends reads only. It needs `--approve-tasks`. It has `--wait-for-replug` and `--wait-for-camera` for the cable replug on macOS.
  - `decode-tasks` parses a capture file again. No USB, no camera.

What the read sends, and nothing else:

| Step | Span | Size |
|---|---|---|
| 1 | The first entry of a pointer table at `0xA0592E628` | 8 B |
| 2 | The region of the task tables behind that entry | 61,440 B in 60 reads |
| 3 | The start of the stack of each saved context, from its saved stack pointer up. Spans that overlap make one span. | 4,096 B for each stack in the commands of section 9 |

Rules:

1. Every stack address comes from the region. Every span must be inside the work memory `0xA02808000` to `0xA1A5FFFFF`. The tool checks a span before it sends the span.
2. The plan stops at 3 MiB, when the region is outside the work memory, and when the region has more than 1,024 saved contexts.
3. An error stops the plan. The capture file and the report keep the rows that came before the error.
4. The raw bytes go to `captures/` only. The report holds addresses only.

The model, with its evidence:

1. `0xA0592E628` is the first entry of a pointer table of the task system. In the emulator the entry is `0xA0592CC28`. The region from there holds several tables of the task system.
2. A saved context is a pair of 8-byte words in the region: a saved stack pointer inside the work memory, then an address of continuation inside the code. This is a heuristic.
3. Evidence: the emulator receipts `lv4/r01` and `lv5/r01`. 183 pairs at the start of the UI, 186 from the photo mode on. 151 of them are in one table with a stride of 24 bytes.

Errors and corrections on the same day. I built the read mode on 2 models before this one:

| Model | Result in the emulator | Verdict |
|---|---|---|
| A pointer table with blocks of 72 B, from the emulator tool since commit `a0747b3` | 0 contexts in 17 dumps (`d3`, `b61v2`) | Wrong |
| A stride of 120 B from the entry (`d1`, `d2`, `lv3`) | 30 records | Partial: each fifth record of the table with the stride of 24 B |

- I took each model from the code of the emulator tool. I did not read its receipts. I wrote "not proved" where I had to look.
- I found the first error in a check of the old receipts. I found the second in the raw bytes of the region (LV4). Both came before the first camera read. No camera saw a wrong or partial model.
- The commits are `69c3491` (first model), `c200f12` (second model), `e472182` (diagnostic), `740b39a` (complete model).

Tests: 26 new tests with a fake camera (24 in `tests/test_zr_task_table.py`, 2 in the protocol tests), and 2 for the wrapper of the emulator tool. They show:

- One service session for the complete read. Only the planned reads go out. No write command.
- The emulator tool and the camera read give the same rows on one memory.
- Spans that overlap make one span. A small limit makes 2 spans.
- An error stops the plan and keeps the contexts and the stacks before it.
- The offline decode gives the same rows as the live report.
- The wait mode sends nothing before the cable replug.
- The full suite: 335 passed.

Emulator runs on the word of the owner:

- LV3: the LV1 line plus `--task-dump`, with the second model. The clip passed (1.5 s). 10 dumps up to `rec_started`. Each dump shows the same 30 records.
- LV4: the same line, with the raw bytes of the region. The run stopped at the start of the video live view. The raw bytes gave the complete model.
- LV5: the same line, with the final parser. The run stopped in the menu. 8 dumps. Each dump shows 183 to 186 contexts, 55 stack spans, 317,600 B, and no stop.
- Facts and history: `docs/liveview-freeze-analysis-20261205.md`, section 10.

Not proved:

- That the real camera has the tables of the emulator at the same place. Stage F1 showed it (Part 3).
- The meaning of each table, the name of each task, and the state of a task.
- The limits of a stack. The plan reads a fixed number of bytes from the saved stack pointer up.
- The cause of the stops of LV4 and LV5 in the UI flow. The game of the owner was open in all 3 runs.

## Part 2: GSD definitions of Antigravity at user level

- Found: 2 folders with 3 tool definition files each: `~/.gemini/antigravity/mcp/gsd` and `~/.gemini/antigravity-cli/mcp/gsd`.
- No configuration file of Antigravity had a registration of a GSD server.
- Done: the 2 folders are in the Trash (`~/.Trash/gsd-mcp-definitions-2026-12-05/`). The owner can put them back or empty the Trash.
- Not touched: the old Antigravity worktree of this project (`~/.gemini/antigravity/worktrees/NIKONZR-REA/execute_camera_routes_r1_r3`). It is a checkout of an old commit.

## Part 3: stage F1 on the camera (08:03 UTC)

The owner approved F1 with the exact reply `approve the stock task read`. F1 is a read of the task tables on the healthy camera (photo mode, stock).

Procedure:

1. I started the watcher for `ptpcamerad` and the tool in wait mode. The tool sent nothing while it waited.
2. The owner pulled the cable out and put it in again.
3. The tool claimed the camera and sent its plan. I stopped the watcher at the end.

Result:

| Item | Result |
|---|---|
| Reads, bytes | 337 reads, 317,600 B, 0 writes |
| Sessions | Both closed with acknowledgment |
| Error | None |
| Region of the task tables | `0xA0592CC28`, the same address as in the emulator |
| Saved contexts | 185 (emulator: 183 to 186) |
| Stack spans | 55 (emulator: 55) |

- The 183 context addresses of the first dump of LV5 are all on the camera. The camera has 2 more.
- The read of the high area of the work memory caused no stall.
- The offline decode of the capture gives the same rows as the live report.
- So the model and the read plan hold on the real camera. This capture is the stock baseline for the read on the frozen camera (F7).
- The Mac saw the camera on USB after the stage. Full text: `docs/camera-step3-ram-injector.md`, section 9.9.

## What is open

1. The camera session for design F is complete (section 9 of the camera package, section 9.9). Each stage had the approval of the owner and a cable replug.

| Stage | Time (UTC) | Sends | Result |
|---|---|---|---|
| F1 `tasks`, photo mode, stock | 08:03 | 337 reads | Pass. 185 saved contexts |
| F2 `preconditions` | 08:11 | 5 reads | Pass |
| F3 `inert` | 08:17 | 1,626 write packets, 513 reads | Pass |
| F4 `trigger` | 08:20 | 256 reads, 2 writes of 9 B | Pass. The hooks are live |
| F5 `post` | 08:24 | 21 reads | Pass. The plan is complete |
| F6 The owner turns the mode dial to video | about 08:28 | Nothing | No freeze at the switch and none in the menu. The camera froze when the owner left the menu |
| F7 `tasks`, frozen camera | 08:31 | 337 reads | No error. 186 saved contexts |
| F8 The owner powers the camera off and on | after F7 | Nothing | The camera is stock again |
| A `tasks`, stock video mode after one menu open and close | 09:08 | 337 reads, one connection, no replug | Pass. 184 saved contexts |

- F7 against F1: all 185 common contexts have the same stack pointer and the same address of continuation. One context is new (mode change). The stacks changed in 36 of 56 spans, so the tasks ran and waited at their usual points.
- F7 against F1 shows no stuck task. The stock read in video mode (stage A) shows the difference: 16 contexts differ between healthy video mode and the frozen state, and the frozen state has the photo-mode arrangement of them.
- One task runs a recursive state machine (function `0x40F28DE8`). It has depth 3 in photo mode and at the freeze, and depth 4 in healthy video mode. So the video state there was not entered at the freeze, or it was left. This is the first target of design D.
- Full text: `docs/camera-step3-ram-injector.md`, sections 9.9 and 9.10.
2. The meaning of the tables, the names and the states of the tasks, and the limits of a stack are not known.
3. Decision of the owner after the report (about 09:00 UTC): direction A (a stock read in video mode) and direction B (design D). The owner asks for as few cable replugs as possible.
4. The local commits are not pushed. The owner did not ask for a push.

## Part 4. Correction after stage B1 (2026-12-05, 09:20 to 09:52 UTC)

The owner asked: "can you run subagents to make it faster? or native?" So I ran 3 subagents in parallel (light jobs) and Ghidra natively in headless mode (the only heavy job).

| Work | Result |
|---|---|
| Ghidra headless on a slice of the image (`0x40DEF464` to `0x412C0000`, ELF with 14,978 function seeds) | 18,927 functions in 59 s. Pseudocode of about 120 functions in `runs/ghidra/out/` (local) |
| Subagent 1 (static analysis of the pipeline creators) | Report open at the time of this note |
| Subagent 2 (raw bytes of the 3 captures) | Each capture has 4 pipelines. Photo and frozen agree in all records. The "depth 3 against 4" was the content of pipeline objects in the heap |
| Subagent 3 (Z 8 patch cards, design D) | The Z 8 patch writes one 3:2 size into all tables and adds fix hooks for AF, display and playback after a live-view freeze on its camera. 3 variants of design D |

- `0x40F28DE8` is a constructor of a pipeline: 11 stages, 2 event objects `FA` and `PA`. The 4 pipelines are `CVPLV`, `CVPST`, `BACKEL` and `BACKES`.
- The firmware has an object layer above the kernel (`0x40F4069C` makes an event object: kernel ID at `+0`, handler at `+8`, name at `+0x14`).
- The "saved contexts" of the read mode are, for the records that I could check, a pointer to an event object and its handler function. So the model of design F is wrong. The read cannot show a stuck thread. Design F has no result for the cause of the freeze. This is the third wrong model of the same day.
- My statement to the owner of 09:25 UTC ("3 pipelines in photo mode, 4 in video mode, the video pipeline is missing at the freeze") was wrong too. Subagent 2 found the 4th pair. I corrected it at 09:40 UTC.
- Full text: `docs/camera-step3-ram-injector.md` section 9.11 and `docs/liveview-freeze-analysis-20261205.md` sections 10.8 and 10.9.

Lesson: a heuristic model without code evidence is a guess. Here the proof was cheap (one Ghidra run of 59 seconds) and came 3 models too late. Read the code that makes the structure before a read mode is built on it.

**What is open (new).**

1. The kernel thread table: state, wait object and stack of each thread. Candidate code `0x4016xxxx` to `0x4019xxxx` and `0x41386BDC`.
2. An emulator comparison of the mode change: stock against 3:2 hooks, call by call, up to the hardware interface.
3. The report of subagent 1.

## Part 5. The thread table of the kernel (2026-12-05, 10:00 to 11:30 UTC)

Owner input in this part: "can you run subagents to make it faster? or native?" Answer: yes to both. 3 subagents ran in parallel on offline work. Ghidra ran natively in headless mode. The cost of the subagents is in the lesson below.

| Time (UTC) | Work | Result |
|---|---|---|
| 10:00 to 10:12 | Ghidra headless on the kernel slice `0x40160000` to `0x401A0000`. Decoder `tools/zr_thread_table.py`, USB mode `threads`, emulator flag `--thread-dump`. | Model v1 from the code. 350 tests passed. |
| 10:13 to 10:20 | Emulator TH1. | The stock flow passed. The receipt had no thread dumps. Cause: my error in the receipt of the success path. |
| 10:23 | Emulator TH2, first start. | The wrapper stopped with rc 141. Cause: `sort \| head` under `pipefail` in `runs/zr_vm_run.sh`. Fixed. |
| 10:27 to 10:30 | Emulator TH2. | Layout confirmed: names, registry, states. The flow failed at the Photo Menu exit (host load from the game). |
| 10:40 to 10:55 | Kernel code: dispatcher, ready lists, free list, 8 object classes, registry entry. Decoder v2. | 6 corrections of my model. |
| 10:49 to 10:52 | Emulator TH3 (2 short flows). | 513 slots. 270 of 288 wait objects have a name. Dumps in photo mode and in video live view. |
| 10:58 to 11:00 | Emulator TH4. | No stack reads. A new limit check caught a wrong task block layout. |
| 11:04 to 11:09 | Emulator TH5. | All threads have a stack and a function. 262 of 284 wait objects have a name. |
| 11:10 to 11:30 | Documents. | Camera package 9.12, analysis 10.10, handoff item 000zj, memory card `zr-thread-table`. |

**Result.** The thread table of the kernel is at `0xA0590D000` with 513 slots. The mode `threads` reads the state, the wait object (with its name), the owner of a mutex, the function and the stack of each thread. The emulator shows the mode change in the threads: 62 of 306 threads change between photo mode and video live view. The mode was not run on a camera.

**My errors in this part.**

1. 7 errors in my model of the kernel (list in camera package 9.12). Each emulator run found one. Two runs did not find the wrong layout of the task block, because a wrong check passed by accident.
2. The first start of TH2 failed through my wrapper script.
3. In my report of TH2 (about 10:33 UTC) I told the owner that 79 threads "wait for a mutex". They wait for a memory block of a pool. I corrected it in my report of TH3 (about 10:52 UTC).

**Lessons.**

- Validate each decoded field in the emulator before a camera read. Add a limit check to each field that the plan uses for an address or a length. One check found an error that 2 runs had hidden.
- A check that passes by accident is worse than a check that fails. Ask why a check passes.
- Use short flows in the emulator when the host is loaded. `--stop-after ui` with the `upstream` flow reaches photo mode. `--flow b5 --no-selector-half --stop-after liveview` reaches the video live view. Both were reliable in 3 runs with the game of the owner.
- The cost of subagents: the heavy subagent used 21 million tokens for a result that Ghidra gave in 59 seconds. Do reverse engineering with Ghidra headless. Give a subagent a narrow data question.

**What is open.**

1. A session tool that keeps the cable for several approved steps. Each separate tool call costs one cable replug. **Done in Part 6.**
2. One camera session in one connection: stock photo read, stock video read, `inert`, `trigger`, freeze, read of the frozen camera. **The plan is in camera package 9.13.**
3. The emulator comparison of the mode change (item 2 of section 10.9 of the analysis).

## Part 6. The session tool: one cable connection (2026-12-05, 11:30 to 11:55 UTC)

Owner input in this part: none. The work follows the wish of the owner for few cable replugs.

| Time (UTC) | Work | Result |
|---|---|---|
| 11:30 to 11:45 | `tools/zr_usb_session.py`, a `transport` parameter in `_run_table_read`, 24 tests | Suite: 376 passed |
| 11:44 | Dry run with the real plan `build/ram-injector` | Plan hash `16fe...017`. Each step with its file and its phrase |
| 11:45 | Local commit `496510e` | No push |
| 11:45 to 11:50 | Documents | Camera package 9.13, handoff item 000zk, 2 memory cards. Local commit `edd6b25` |
| 11:51 to 11:55 | The cable check lists by vendor only. One test more | 25 tests. Suite: 377 passed |

**Result.** One tool keeps the cable for a chain of approved steps. The test `test_the_planned_session_passes_end_to_end_on_the_fakes` runs read, read, write, write, read on the cable transport classes, with one claim and one release. The approvals come one by one from the helper of the tool.

**What the owner must know.** In the plan, `inert` and `trigger` run in video mode. On the camera they ran in photo mode only. The cable stays claimed for about 15 to 25 minutes with no PTP session open between the steps. That is new too.

**My errors in this part.**

1. I wrote a test file with an invalid import before I had the tests. I made the same mistake with the tool file before. I rewrote the file.
2. My first tests put all approval files into the gate folder before the start. The tool refuses that by design. I changed the tests: the approvals come during the session.
3. Four small errors in the tests: a wrong module name, a data container without parameters in a count, a device script that ended too early, and a time limit of 0 that stopped the approval wait first.

**Lessons.**

- Decide the approval model before the tests. Here: approvals come during the session only.
- One fake that answers read commands and write commands (`CableCamera` in the test file) makes a test of the complete chain possible without hardware.

**What is open.**

1. The camera session of camera package 9.13, on the word of the owner. Each command needs its exact approval reply. **Started, see Part 7.**
2. A comparison of the camera reads with the emulator. The helper `runs/eg-analysis/threads_report.py` reads emulator receipts and decode reports of captures. I checked that offline on 2026-12-05 with a capture of a fake session (`decode-threads`, then the helper).
3. The emulator comparison of the mode change (item 2 of section 10.9 of the analysis).

## Part 7. Camera session with the session tool (2026-12-05, 11:58 to 12:08 UTC)

Owner input: "ready" (11:58 UTC). "cable out" (11:59 UTC, a status). "approve the stock photo thread read and I am going to be afk" (about 12:02 UTC). I read the first 6 words as the approval of step 1 only. The owner was then away from the camera.

| Time (UTC) | Event | Result |
|---|---|---|
| 11:58 | Pre-flight: no tool process, memory free 69 percent, camera on USB | OK |
| 11:59 | The owner pulls the cable out. Passive list: 0 Nikon devices. New gate folder. Dry run with 6 steps | OK |
| 11:59 | Watcher loop on. Session tool in wait mode | It sends nothing |
| 12:00:48 | The owner puts the cable in. The tool claims the camera | One connection, no replug |
| 12:02:32 | The helper releases step 1 | The read runs |
| 12:02:37 | Step 1 `threads:stock-photo` | Pass. 2,252 reads, 395,720 B, 0 writes, no error |
| 12:02:37 | The tool waits for the approval of step 2 | The owner is away |
| 13:02:37 | No approval of step 2 came. The tool stops by its time limit (3600 s) | Nothing sent for step 2. The cable is released |
| 13:04 | I make the stop file. The watcher ends | The camera is on USB, stock, nothing written |

**Result.** Full text: camera package 9.14. The model of the kernel thread table holds on the real camera. The read takes about 4 seconds on the cable.

**My errors in this part.**

1. The exact phrase of step 6 is "approve the after menu thread read". The tool turns each hyphen of a label into a space. In my proposal to the owner and in the documents I wrote "approve the after-menu thread read". I saw it in the dry run before the session and corrected the documents. I did not tell the owner before step 1. I will give the exact line at step 6.
2. My estimate of the read time was 35 seconds. The read took about 4 seconds.

**What is open.**

1. Steps 2 to 6, when the owner is back. Each needs its exact approval reply. That needs a new session: cable out, watcher on, tool in wait mode with a new gate folder, cable in.

2. An improvement of the tool: watch USB also during the wait for an approval. A camera that leaves USB in that time comes back with a dead handle.

**A new fact.** The camera stayed on USB for 60 minutes with the cable claimed and no PTP session open. It did not leave USB. The state of the display is not known.

## Part 8. Emulator runs with the 3:2 hooks active (2026-12-05, 13:07 to 14:40 UTC)

The owner was away. I made 2 emulator sessions. No camera command. The emulator has no model of the sensor, the image processor, or the encoder. A pass proves the software path only.

| Run (UTC) | Configuration | Result |
|---|---|---|
| TH6 run 01 (13:09 to 13:24) | Plan and chain from the start of the boot. Short video flow (b5) to the video live view. Thread dump | Stop before the visible UI. Time limit. 923 s |
| TH7 run 01 (13:38 to 13:43) | The configuration of the camera: deferred chain, thus hooks active from the visible UI in photo mode. Selector 3:2, video menu, video live view. Thread dump at each phase | **The video live view did not restart after the menu.** Time limit 150 s. 314 s |
| TH7 run 02 (13:43 to 13:58) | Repeat of TH6 run 01 | Stop before the visible UI. Time limit. 923 s |

Run lists: `runs/th6.runlist`, `runs/th7.runlist`. Receipts: `build/zr-qemu/runs/th6/`, `build/zr-qemu/runs/th7/`. None of these files is in git.

### TH6 and TH7 run 02: the chain from the start of the boot

Facts:

- Error: "Timed out before shooting UI became visibly ready". 0 phases, 0 screenshots.
- The firmware sent 0 serial frame to the UI controller and received 0. Stock runs of the same flow send 37 to 40 and receive 67 (TH3, TH4, TH5 run 02).
- The chain ran in 0.21 s. The tool took CPU 1 at `0x40189A94` (the idle position) to run the chain.
- All 11 hook counters are 0. No fault, no tripwire.
- Thread table at the stop, the same in both runs: 14 `READY`, 6 `DELAY`, 4 `SLEEP`, 3 `WRECV`, 156 `WRECVT`, 119 `WPOOL`, 4 `NONE`, 207 free. `READY`: thread 1 (no name), `GENADC`, `TFTDIR`, `HDMIOBS`, `WTDG`, `EXPRTSND`, `EXPRTRCV`, `APPCTIM`, `SYSCTL`, `CARDDTC`, `LIGHTCOM`, `CECPRTS`, `CECSRV`, `APP_OBS`.
- CPU 1 sleeps in the idle loop. Its word for the thread that runs and its word for the next thread hold one thread of the `READY` list of priority 7 (`SYSCTL` in TH6, `WTDG` in TH7 run 02). The same thread is also at the head of that `READY` list. That is not a consistent state of the scheduler.
- The VM process used 117 to 122 percent CPU on the host. A healthy boot uses 100 to 128 percent (TH5). So the firmware does not run in a loop.

Reading: the stop comes from the start procedure of the emulator tool (2 of 2), not from a hook. No hook has run. The camera does not use this procedure. The camera gets its plan through USB writes after the boot. I must not use "chain from the start" for a comparison with the camera.

Not proved: the cause in the tool. Candidates: the restore of the registers of CPU 1 after the chain, or a lost wake-up for CPU 1.

### TH7 run 01 and TH8 run 02: the stop after the menu

Facts from the receipts. The 2 runs have the same thread table (0 threads of 305 differ) and the same hook counters.

| Phase | Wall seconds | Raw frames | Video frames | Engine `0x150C` active | `app_state` | `ui_key_locked` | Hook counters `t5`, `cc`, `plan`, `ce` |
|---|---|---|---|---|---|---|---|
| `ui_visible` | 4 | 0 | 0 | 6 | 4 | 0 | 0, 0, 0, 0 |
| `photo_ready` | 34 | 29 | 0 | 16223 | 4 | 0 | 0, 0, 0, 0 |
| `after_selector57_settle` | 56 | 38 | 6 | 65375 | 4 | 0 | 0, 0, 0, 0 |
| `menu_configured` | 104 | 39 | 7 | 0 | 4 | 0 | 1, 0, 0, 0 |
| `liveview_streaming_timeout` | 291 | 39 | 7 | 0 | 8 | 1 | 5, 14, 16, 26 |

Wall seconds and frames are those of TH7 run 01.

- The photo live view ran with the hooks (29 raw frames). The 4 hook counters stayed at 0 in photo mode.
- The video live view ran after the selector (6 to 7 video frames). The menu was configured.
- **The first press of the MENU key had no effect.** The screen of the menu did not change: tab 1, the same screen hash for 33 seconds (TH8 run 02) and for 52 seconds (LV4). In that time: `app_state` 4, `ui_key_locked` 0, `ui_key_ready` 1. The tool has a fallback: after 30 seconds it sends a half press of the shutter. That closed the menu.
- After that: no new frame in 150 seconds. `raw_frames` 39 and `raw_video_frames` 7 did not change from 0.26 seconds to 149 seconds of the wait. The display engine `0x150C` is idle.
- Error: "Video liveview did not start streaming within 150s". LV4 (hooks, task dump at each phase, 2026-12-05) stopped with the same error and the same sequence: the first press of the MENU key had no effect, then the half press.
- Hook counters at the stop: `t5` 5, `cc` 14, `plan` 16, `ce` 26. A complete start of the live view calls `cc` 22, `plan` 22, `ce` 35 (LV1 run 01).

Thread tables:

- In the menu (`menu_configured`): stock (TH5 run 02) and hooks are the same. 1 thread is different (`EXPRTSND`).
- Hooks, from the menu to the stop: only 2 threads changed. `APPIDLE`: wait object `GuiIdEv1`, then `GuiWcEv1`. `APPMENU`: wait object `GuiWcEv1`, then `GuiMeEv1`. The other 303 threads are in the same wait as in the menu.
- At the stop: `APPLV` waits on `GuiLvEv1`. `APP_OBS` waits on `GuiObEv1`. `BLKOUT` and `CAPSVC` wait on their own queues. 0 threads are `READY`.
- Stock at `liveview_streaming`: `APPLV`, `APP_OBS`, `BLKOUT` and `CAPSVC` are `READY`. `CAPSVC` and `BLKOUT` run on a CPU.

### TH8: without a pause the live view streams (2026-12-05, 14:02 to 14:18 UTC)

| Run | Configuration | Result |
|---|---|---|
| 01 | Hooks, thread dump at each phase | Stop in the navigation of the menu ("Failed reaching Tab 1"). The run did not reach the restart |
| 02 | Hooks, thread dump at each phase | Stop after the menu, as TH7 run 01. The same table, the same hook counters |
| 03 | Hooks, no pause, dump only at an error | **The live view streams.** 8 video frames, engine active, `app_state` 4, `ui_key_locked` 0. Hook counters `t5` 3, `cc` 22, `plan` 22, `ce` 35 |
| 04 | Hooks, no pause | **The live view streams.** 8 video frames, engine active, `app_state` 4, `ui_key_locked` 0. Hook counters at the snapshot 3, 16, 16, 26 |

Run list: `runs/th8.runlist`. Runs 03 and 04 use the new flag `--thread-dump-on-error`.

### TH9: the controls (2026-12-05, 14:19 to 14:33 UTC)

| Run | Configuration | Result |
|---|---|---|
| 01 | Stock firmware, thread dump at each phase | **Streams.** The MENU key closed the menu at once (0 entries in `exit_poll_trace`). `app_state` 4, `ui_key_locked` 0 |
| 02 | Hooks inactive up to the live view (`--late-enable-hooks`), thread dump at each phase | Stop in the navigation of the menu. No result for the question |
| 03 | Stock firmware, thread dump at each phase | Stop in the navigation of the menu. No result for the question |

Run list: `runs/th9.runlist`.

**A healthy start after the menu, for comparison (TH9 run 01: stock firmware, the same flow, the same pauses).** When the menu closes, 15 threads change:

- `APPMENU`: wait object `GuiWcEv1`, then `GuiMeEv1`. The menu is closed.
- `APPLV`: wait object `GuiLvEv1`, then `GuiWcEv1`. The live view thread gets the window.
- `CAPTG`: `CAPTG`, then `CSENEV01`. `FRONTEND`: `FRONTEND`, then `FRNTEEVT`.
- `IMPFRCTL`, `IMPMIPU1`, `IMPRSZ1`, `PPCMAIN`, `VMAP`: own pool (`WPOOL`), then a receive (`WRECVT`).
- `LVMVCALC`: own pool, then `BACKELCV`. `LVREG`: own pool, then `BACKELCF`. `LVNTFY`, `LVMVCLC2`, `LVREG2`, `LVREG3`: own pool, then `BACKELPL`.

In the stop with the hooks, only `APPMENU` and `APPIDLE` change. `APPLV` stays on `GuiLvEv1`. `APPIDLE` gets the window (`GuiIdEv1`, then `GuiWcEv1`). The 11 threads of the pipeline stay on their own pool. So with the hooks the menu closed, but the live view did not start.


All runs with the hooks that reached the start of the live view after the menu:

| Configuration | Runs | Result there |
|---|---|---|
| Hooks, no pause at each phase (IA2, IA3, IA5, IA5b, IA5c, LV1 run 01, TH8 runs 03 and 04) | 14 | 14 stream up to the clip |
| Hooks, a dump at each phase (LV3, LV4, TH7 run 01, TH8 run 02) | 4 | 1 streams (LV3), 3 stops |

Controls:

| Configuration | Runs that reached the start after the menu | Result there |
|---|---|---|
| Stock, thread dump at each phase, long flow (TH9 run 01) | 1 | 1 stream |
| Stock, thread dump at each phase, short flow b5 (TH3, TH4, TH5 run 02) | 3 | 3 stream |
| Hooks inactive up to the live view, thread dump at each phase (TH9 run 02) | 0 | No result |

Other runs of these sessions stopped earlier, in the navigation of the menu, and did not reach the start: 12 runs with hooks (IA5, IA5b, IA5c, LV2, LV5, TH8 run 01) and 2 stock runs (TH2 run 01, TH9 run 03). 3 runs with a late enable of the hooks (design L) are known to fail and are not counted.

**Reading (not proved).** The stop needs the hooks and a pause. With the hooks, the start of the video live view after the menu failed in the emulator (3 of 4 with a pause): the menu closed, but `APPLV` got no start event, and the window went to `APPIDLE`. `app_state` 8 with `shutter_block_mask` `0x2` was seen only in these stops. A passing run shows `app_state` 3 with `shutter_block_mask` `0x2` once at the start of the live view (`ia5c2/r02`). So state 8 is probably "the start of the live view failed". The camera froze after a normal close of the menu, without a pause. So the stop of the emulator and the freeze of the camera can have one cause: a start of the 3:2 live view that does not complete. The emulator needs the extra trigger of the pause for it. The thread table of the stop is a candidate for the comparison with step 6 of the camera session. It is not a model of the frozen camera.

**My first reading was wrong.** I wrote "the camera froze at the same point, so the emulator can show this stop". I had not looked at `exit_poll_trace` of the receipt. That field shows the ignored MENU key. TH8 showed that the stop needs a pause. I corrected the documents before a commit.

### TH10: the healthy live view with the hooks (2026-12-05, 14:34 to 14:39 UTC)

A thread table only at `liveview_streaming` (`--thread-dump-phases liveview_streaming`). So there is no pause before the live view. Run list: `runs/th10.runlist`.

| Run | Configuration | Result |
|---|---|---|
| 01 | Hooks (deferred chain) | **Streams.** 7 video frames, engine active, `app_state` 4, `ui_key_locked` 0. Hook counters at the snapshot `t5` 3, `cc` 18, `plan` 22, `ce` 34. 1 thread table |
| 02 | Stock firmware | **Streams.** 7 video frames, engine active, `app_state` 4, `ui_key_locked` 0. 1 thread table |

The 2 tables differ in 7 threads of 305, all at a wait point of a moment: `APPLV` (stock: `READY` on a CPU. Hooks: waits on `GraphEH0`). `CVSTLV01`, `CVSTLV11`, `CVSTLV31` (stock: `CVLVPEF0`. Hooks: own pool). `EXPRTSND`. `GRAPHIC` (stock: own pool. Hooks: `READY` on a CPU). `LVREG` (stock: `BACKELPL`. Hooks: `BACKELCF`). Against stock with a dump at each phase (TH9 run 01), the table with hooks differs in 3 threads. So the running live view with the hooks has the structure of the stock live view. The 2 tables are the reference for step 5 of the camera session. Receipts: `build/zr-qemu/runs/th10/`.

### New facts about the kernel (pseudocode and disassembly)

- `0xA058F1DE8` is a table of 4 pointers. Each points to the struct of a CPU: `0xA058F1DC0`, `0xA058F1E08`, `0xA058F2E88`, `0xA058F3F08`. Word 0 is the thread that runs. Word 1 is the next thread.
- CPU struct: thread that runs `+0x00`, next thread `+0x08`, flag "reschedule" `+0x10`, a second flag `+0x14`, id of a held lock of the kernel `+0x18`, flag "idle" `+0x50`, stack of the idle loop `+0x58`, previous thread `+0x78`.
- Idle loop `0x40189A20`: the thread that runs becomes the next thread. The next thread is not 0: the CPU runs it (stack from `+0x28`, address from `+0x30` of its control block). The next thread is 0: flag "idle" = 1 and `wfi` at `0x40189A90`. After the `wfi`: IRQs open for a moment. Then the flag at `+0x10`: 0 means `wfi` again. A healthy idle CPU has the program counter `0x40189A94`.
- Preemption (exit of an interrupt, `0x40189B54`): the flag at `+0x10` is set and the two threads are different. The kernel saves all registers of the interrupted thread. It writes `0x40189C18` as the resume address (`+0x30`) and goes to the head of the idle loop.
- So the resume address `+0x30` has 2 meanings. `0x401898CC`: the thread blocked itself (function `0x40189840`). `0x40189C18`: an interrupt preempted the thread.
- A thread that runs: state `READY`, flag "running" set, and its control block is word 0 of a CPU struct. The camera shows this for `PTPCMAIN` on CPU 2 (read of step 1).
- Scheduler `0x4018297C`: it refuses to run on an idle CPU (flag `+0x50` set) or with IRQs open. It takes the lock `0xA05AECBB0`. Function `0x4018498C` moves the first thread of a `READY` list to the word for the next thread. Then `0x40189840` makes the switch.
- `0x40182060` (exit of an interrupt) releases the lock of the kernel that the CPU held (`+0x18`).
- `0x40189AD8` starts a thread: IRQs open, return address `0x40189D00`, branch to the function of the thread.

### The application state machine (static look after TH10, 14:50 to 15:10 UTC)

Ghidra and the disassembler on the image only. No emulator run and no camera command. Evidence: `runs/ghidra/out_app*/` (local, not in git).

- `app_state` (`0xA0282FC78`) is `app->state` at `+0x2D0` of the application object `0xA0282F9A8`. `app->previous` is at `+0x2D4`. `app->current`, the object of the state, is at `+0x2C8`.
- Function `0x40F6B838(app, new, a, b)` makes a transition. If `new` differs from the old state, it takes the object of the new state from the table `0x42BC0108` (9 pointers). It stores previous, state and current. Then it calls the function at `object + 8` with `(object, a, b)`. Before and after, it calls a trace function (`0x40F42A60(3, old, new, 0)` and `0x40F42AB0(3, 0, 0, 0)`). The trace function does nothing when the byte at `0x0A03503B38` is 0.
- The 9 state objects are consecutive in RAM. Each is `0x250` to `0x2A0` bytes. State 6: `0xA02830148`. State 8: `0xA02830398`. State 3: `0xA02830638`. State 7: `0xA02830890`. State 1: `0xA02830AF0`. State 4: `0xA02830D48` (the video actor). State 5: `0xA02830FB8`. State 0: `0xA02831208`. State 2: `0xA02831490`.
- Function `0x40F6B4B8(app, 2)` is the start of the application. It stores the app pointer at `+0` of the 9 objects. 8 calls go to one-instruction thunks, and 1 goes to `0x40F74A28` (video actor). All end in `0x40F70CD4` (`str x1, [x0]`, `ret`). Then it sets state 0.
- Call sites of `0x40F6B838` (`bl` and `b` only):
  - state 0 at `0x40F6B66C` (start of the application);
  - event dispatcher `0x40F6C2F0(app, event 1 to 15, a, b)`, jump table `0x42BBF740`, called from `0x40F6965C`:
    - event 5: state 8, argument `a` of the event (`0x40F6C3AC`);
    - events 13 and 14: state 8, argument 1 (`0x40F6C734`);
    - event 9: back to `app->previous`, with (7, 9) (`0x40F6C5D0`);
    - event 15: state 3 (`0x40F6C478`);
    - event 10 with `a` = 2: state 6 if the old state is 7, else state 2;
    - event 10 with `a` = 3: state 3 if the old state is 4, else state 5.
- So state 3 is a state that the application enters from state 4 (the video actor). It is not "the live view starts". My earlier guess in the analysis document is now improbable.
- For the stop: `app_state` 8 means that the application got event 5, 13 or 14 of its dispatcher. Then the function of state 8 ran.
- I did not find the code that sets the function at `+8` of each state object. The objects have no name at an offset that I could find. So the names of the states are not known. A read of 9 times 16 bytes at the 9 addresses in the emulator gives the 9 functions.
- I did not search for a direct write to `app + 0x2D0` (a store in a method of a state object). No call site above sets state 1, 4 or 7. Stock firmware shows `app_state` 4 at the live view. So a direct write exists, or another path calls `0x40F6B838` through a pointer.

**A rule for a literal address search.** `hookctx.py site VA` does not search for references to an address. For a RAM address it prints a meaningless function. A correct search: MOVZ (`hw` 0) then MOVK (`hw` 1), with the two low 16-bit groups of the address. The addresses of this firmware have 36 bits. Example: `0x0A02830398` = `0xA` << 32, `0x0283` << 16, `0x0398`. The firmware does not use ADRP for these RAM pages.

Local helpers (not in git): `runs/eg-analysis/threads_cmp.py A.json PHASE_A B.json PHASE_B [--stacks] [--name N]`. Each side is an emulator receipt with a phase name, or a decode report of a capture. It prints the threads with another state or wait object. `runs/eg-analysis/th_summary.py RECEIPT...`: one summary per receipt. `runs/eg-analysis/fetch_receipt.sh RUN NN`: copies a receipt from the VM while a session is active.

**My errors in this part.**

1. I planned TH6 with the chain from the start of the boot. I called that configuration proven. No run of a UI flow in the receipts used it. IA1 (2026-11-30) proved only the chain and the remap with a standalone tool. Every run of a UI flow with the plan used the deferred chain.
2. I wrote in my own notes that LV4 and LV5 ran with stock firmware. Both run lists have the plan. Both ran with the hooks.
3. My first reading of TH7 run 01 was "the emulator shows the freeze of the camera". I had not read `exit_poll_trace` of the receipt. That field shows the ignored first press of the MENU key. TH8 and TH9 gave the corrected reading: the stop needs the hooks and a pause.
4. Two outputs of mine were too long. The receipts hold long lists. A summary script must limit each field.
5. In the static look I used a wrong page number in 2 searches. I read `0xA02830000` as a 32-bit page. And I used `hookctx.py site` as a reference search. It is not one. The correct search is in the subsection above.

**A test that was not isolated.** The full suite had 1 failed test after the camera session: `test_dry_run_lists_each_step_with_its_approval_file_and_phrase`. The test used the real folder `captures/` and the label `stock-photo`. The capture of step 1 exists there now, and the tool refuses a file that exists (by design). The fixture `captures` in `tests/test_zr_usb_session.py` is autouse now (commit `89b2587`, with the 2 new flags of the emulator tool). Each test of the session tool gets its own folder. Suite: 377 passed.

**What is open.**

1. The cause of the failed start of the live view after the menu with the hooks. Static facts about `app_state` are in the subsection above. Next: read the 9 function pointers of the state objects in the emulator (9 times 16 bytes at the live view). Then Ghidra on the function of state 8, and on the code that sends the event `GuiLvEv1`.
2. Why a pause triggers the stop in the emulator. Stock firmware streams with the pause.
3. The thread table of the camera live view with the hooks (step 5 of the session). Reference: TH10 run 01.
4. The thread table of the camera after the menu (step 6 of the session). It shows whether the camera is in the state of the emulator stop.

## Part 9. Camera session for steps 2 to 6: the trigger in video mode stops the camera (2026-12-05, 17:27 to 17:49 UTC)

The owner came back at 17:27 UTC and wrote `cable out`. The plan was section 9.13 of the camera package: one connection, steps 2 to 6. The VM was stopped. The words of the owner are in quotes.

**Approvals.** I asked for each step in one line, with its exact reply. After 7 such round trips the owner wrote: "approve all dude stop aksing me step by step just debug" (about 17:40 UTC, as the reply to my request for the stock video read). My reading: this is the approval of the owner for all 5 steps of that session (the stock video read, `inert`, `trigger`, and the 2 later reads). I released the steps with their exact phrases on that approval. This reading is mine. It holds for session 1738 only.

**Session 1728 (17:29:58 to 17:37:27 UTC). No write.**

- 17:27 `cable out`. The passive list shows 0 Nikon devices. New gate folder `runs/usb/session-20261205-1728/gate`. The dry run is clean. The watcher is on. The tool waits.
- 17:29:58 the cable is claimed. The owner: `ready`.
- 17:30:35 the owner: "approve the stock video thread read". 17:30:39 pass: `threads:stock-video`, 513 slots, 2,252 reads, 395,720 B, error none. The table equals the stock photo table of 12:02 UTC (0 of 306 threads differ in state or wait object).
- I ask whether the dial is on video. The owner: `video`. I offer 2 ways: continue without the stock video table (no replug), or `baseline` (one replug).
- The owner, in 2 lines: `baseline` and the full phrase of the `inert` approval. I read line 1 as the decision. I do not use line 2. I stop the tool with `kill -INT` at 17:37:27. The log says "the cable is released".
- 17:38 `cable out`. New session `runs/usb/session-20261205-1738`: steps `threads:stock-video2`, `inert`, `trigger`, `threads:hooks-video`, `threads:after-menu`. A new label, because the capture `captures/threads-stock-video.bin` exists.

**Session 1738 (17:39:23 to 17:42:41 UTC). The writes are on the words of the owner above.**

| Time (UTC) | Step | Sends | Result |
|---|---|---|---|
| 17:40:45 to 17:40:50 | `threads:stock-video2` | 2,252 reads, 0 writes | Pass. 513 slots, 307 threads, 305 names, all stacks read, error none |
| 17:41:19 to 17:41:25 | `inert` | 1,626 write packets, 1,659,760 B, 513 reads | Pass. `steps_done` 2139, plan `16fe...017` |
| 17:42:22 to 17:42:24 | `trigger` | 2 write packets, 9 B, 256 reads | Pass. `steps_done` 258 |
| 17:42:36 to 17:42:41 | `threads:hooks-video` | 0 reads | STOP. `TransportError: USB bulk-in failed: [Errno 60] Operation timed out`. The service session was not opened |

**Retry (session 1743, 17:43:58 to 17:44:19 UTC).** A new tool run claims the cable at 17:43:58 with no replug. Steps `threads:hooks-video2` and `threads:after-menu`. STOP at 17:44:19: `TransportError: USB bulk-out failed: [Errno 60] Operation timed out`. 0 reads.

About 17:45 the owner writes: "ah its frozen btw". I stop the watcher (17:45:03) and ask for the power off. About 17:48 the owner writes: "ok done restarted everything wrtking".

**Results.**

1. In video mode, the trigger stopped the camera in 12 to 17 seconds. No menu action came, and no command from my side in that window. The trigger passed at 17:42:24. The tool waited for an approval file until 17:42:36. The first command of the next read got no answer until 17:42:41.
2. In this stop the USB service of the camera was dead. It gave no answer to the open of the service session. Later it took no bulk-out packet. The camera stayed on USB (passive list at 17:43:18: the device is there). In the first session (F6, F7) the frozen camera answered the reads.
3. `inert` in video mode passed. 6 seconds later the 256 precondition reads of `trigger` passed. So `inert` did not stop the camera in that time.
4. No thread table exists of the live view with the hooks or of the stopped state. The steps `hooks-video` and `after-menu` have no result.
5. The stock video table of the camera equals the stock photo table. Three captures (12:02, 17:30, 17:40): 0 of 306 threads differ in state or wait object. The owner confirmed the mode `video` before the read at 17:30 and again before 17:40. For the read at 12:02 the mode was photo. So the thread table does not show the mode. Or the dial was on photo all 3 times. I cannot exclude that.
6. That table: `APPLV` waits on `GuiLvEv1`. `APPIDLE` waits on `GuiWcEv1`. `APPMENU` waits on `GuiMeEv1`. The 11 pipeline threads (`IMPFRCTL`, `IMPMIPU1`, `IMPRSZ1`, `PPCMAIN`, `VMAP`, `LVMVCALC`, `LVREG`, `LVNTFY`, `LVMVCLC2`, `LVREG2`, `LVREG3`) are `WPOOL` on their own pool. Against the emulator stop (TH7 run 01): 6 threads of 305 differ (`AFSVC`, `CAPTG`, `EXPRTSND`, `NMS_MAIN`, `PTPCMAIN`, `SBCMDSVC`). All 6 are at a wait point of a moment.
7. So the "fingerprint of the emulator stop" of Part 8 is the table of a healthy camera at rest. It does not show a failed start. This corrects Part 8.
8. Camera against the emulator: 9 threads of 305 differ from the emulator at boot in photo mode (TH5 run 01), and 21 from the emulator in video mode after a menu cycle (TH10 run 02). The emulator after the menu cycle has 14 pipeline threads on `WRECVT` (`BACKELPL`, `BACKELCF`, `BACKELCV`, `CVLVPEF0`, `FRNTEEVT`). The camera at rest has them on their own pool. No camera table exists after a menu cycle.

**Reading (not proved).**

- The hooks, active in a running video live view, stop the camera in seconds. No restart of the live view is necessary for that.
- The first session had the trigger in photo mode. The camera stayed alive, also after the switch to video mode. It stopped at the exit of the menu. So the stop there needed the restart of the video live view, and the stop here came from the running video live view. These can be 2 different failures, or one failure that a restart and the running pipeline both cause.
- The thread table at rest is the same in photo mode and video mode on the camera. A table after a menu cycle can show more.

**What is open. Next.**

1. A table of the stopped camera. The USB service is dead in this stop. A read must come in the first seconds after the trigger. Method: release the read step before the trigger, so that the tool reads at once (a read takes about 5 seconds). If the stop is at once, that gives nothing.
2. The path of the first session with a read at each point: trigger in photo mode, read. The owner switches to video, read. The owner opens the menu, read. The owner closes the menu, read of the stop (the first stop left the USB alive).
3. A plan with one hook group at a time (a bisect), to find the function that stops the camera.
4. A camera table after a menu cycle in stock video mode, as the reference for the emulator after the menu.

**My errors in this part.**

1. I did not make sure of the mode before the read of 17:30. That cost one read, one replug, and 10 minutes.
2. My "fingerprint of the emulator stop" (Part 8) was wrong. It is the table of a healthy camera.
3. I put a decision (`baseline`) and an approval request in one message. The owner answered both in one message. Lesson: one thing per message.

Files (not in git): `runs/usb/session-20261205-1728/`, `runs/usb/session-20261205-1738/`, `runs/usb/session-20261205-1743/`. Captures (not in git): `captures/threads-stock-video.bin` (17:30, mode not confirmed, equals the photo table), `captures/threads-stock-video2.bin` (17:40, stock video), `captures/threads-hooks-video.bin` (117 B, header only).

The emulator has no model of the sensor, the image processor, or the encoder. A pass proves the software path only.

## Part 10. Emulator TH11: the hooks in a running video live view (2026-12-05, 18:04 to 18:22 UTC)

The owner wrote: "approve all steps photo doo all by yourself im not going to be at pc, do not ask for my approvel". Session 1805 (the path of the first session with a thread read at each point) did not run. Steps 5 to 7 need the hands of the owner at the camera (switch to video, open the menu, close the menu). I stopped that session at 18:07:00 UTC. It sent nothing. The camera is stock, and the cable is out.

**New option of the emulator tool.** `--hold-after-liveview SECONDS` (with `--stop-after liveview`). The running video live view stays on for that many host seconds after the phase `liveview_streaming`. Then the tool records the phase `liveview_held` and the list `liveview_hold_trace` (frames each 2 seconds). Suite: 377 passed.

**TH11 (18:10 to 18:16 UTC). Run list `runs/th11.runlist`.** Line 1: the plan with the deferred chain, `--late-enable-hooks` (the hooks are inert up to the phase `liveview_streaming`), hold 30 seconds, thread table only at `liveview_held`. Line 2: stock firmware, the same hold.

| | Run 01 (hooks, enabled late) | Run 02 (stock) |
|---|---|---|
| Hold | 17.63 s virtual, 30.2 s host | 15.87 s virtual, 30.1 s host |
| Video frames in the hold | 7 to 241 | 8 to 218 |
| Hook calls in the hold | `cc` 1,440, `plan` 1,502, `ce` 2,235, `t5` 0 | None |
| Calls per virtual second | `cc` 82, `plan` 85, `ce` 127 | None |
| Thread table at `liveview_held` | WPOOL 110, WRECVT 175 | WPOOL 110, WRECVT 175 |
| Fault, tripwire | None | None |

**Facts.**

1. With the hooks enabled in a running video live view, the emulator streams on. 5,177 hook calls in 17.6 seconds, no fault. The 2 thread tables (hooks and stock) differ in 2 threads of 305.
2. The hooks run continuously in the running video live view: about 82 (`cc`), 85 (`plan`) and 127 (`ce`) calls per virtual second. `t5` does not run there.
3. Hook counters per phase with the hooks active from the start (TH10 run 01): photo mode 0 (all phases up to `after_selector57_settle`). Video mode after the selector switch: 0. In the menu: `t5` 1. At the start of the live view after the menu: `t5` 3, `cc` 18, `plan` 22, `ce` 34.
4. So the firmware calls the hooks only in video mode, and there in 2 cases. Case A: the start of the live view after a menu (with `t5`). Case B: the running live view (`cc`, `plan`, `ce`).

**Reading (not proved).** The 2 stops of the camera match these 2 cases. First session: the trigger in photo mode did nothing (the hooks do not run in photo mode). The switch to video did nothing (the hooks did not run there in the emulator). The exit of the menu started the live view with `t5`, `cc`, `plan` and `ce`: stop. Session 1738: the running video live view called `cc`, `plan` and `ce` about 300 times per second after the trigger: stop in 12 to 17 seconds. In the emulator the same calls cause no fault. So the stop is in a part that the emulator does not model: the hardware or its drivers.

**Next.**

1. Static look at the callers of `cc`, `plan` and `ce`. Which caller brings the 3:2 values to the hardware? I stopped this look at about 18:22 UTC with no new fact. The chain of `ce` (`0x423F0658`, `0x42E707B4`, `0x42E4CA08`) consists of parts of larger functions. Ghidra and my disassembler do not give them in a bounded time. The hooks give new values to code that runs about 300 times per second in the running live view. The emulator has no fault there.
2. A bisect on the camera needs one hook group at a time. The control block has no mask for that. A mask in the control block, or subset plans, is a tool change.
3. The camera session with a thread read at each point, when the owner is back (3 actions at the camera).

Files (not in git): `build/zr-qemu/runs/th11/`, `runs/th11.runlist`, `runs/eg-analysis/th11_summary.py`.

## Part 11. Camera session 1829: the stop came after the switch to video mode (2026-12-05, 18:29 to 18:37 UTC)

The owner came back and wrote `session`. The plan was the path of the first session with a thread read at each point (7 steps). The approval of the owner was the blanket approval of Part 10 ("approve all steps photo doo all by yourself im not going to be at pc, do not ask for my approvel"). I asked for no approval again. The words of the owner are in quotes.

**Steps.** One connection, the cable claimed at 18:33:10 UTC. I released steps 1 to 4 at 18:33:26. The mode was photo (the owner: `photo`).

| Step | Time (UTC) | Sends | Result |
|---|---|---|---|
| `threads:stock-photo2` | 18:33:26 to 18:33:30 | 2,252 reads, 0 writes | Pass. 307 threads, error none |
| `inert` | to 18:33:36 | 1,626 write packets, 1,659,760 B, 513 reads | Pass |
| `trigger` (photo mode) | to 18:33:37 | 2 write packets, 9 B, 256 reads | Pass |
| `threads:after-trigger` | to 18:33:41 | 2,252 reads, 0 writes | Pass. Error none |
| `threads:after-video` | 18:34:53 to 18:34:58 | 0 reads | STOP. `TransportError: USB bulk-in failed: [Errno 60] Operation timed out`. The service session was not opened |

Between step 4 and step 5 the owner switched the camera to video mode ("done"). I asked whether the video live view showed after the switch, before the freeze. The owner: "yes".

**Retry (session 1835).** A new tool run claimed the cable at 18:35:25 UTC with no replug. `threads:after-video2`: STOP at 18:35:38 UTC. `TransportError: USB bulk-out failed: [Errno 60] Operation timed out`. 0 reads. I stopped the watcher at 18:35:59 UTC. The passive list at 18:37:12 UTC shows 0 devices: the camera is off USB (powered off).

**Results.**

1. The trigger in photo mode is harmless in the first seconds: the read 4 seconds after it passed. The thread table with the hooks active in photo mode equals the stock table: 1 of 306 threads differ from the stock read of the same boot, 0 of 306 from the stock read of 12:02 UTC.
2. With the hooks active, the switch to video mode stopped the camera. The video live view showed first. The first command after the switch got no answer at 18:34:58 UTC. The USB service was dead (the retry got no bulk-out). The stop came between the switch and 18:34:53 UTC. My round trip was about 70 seconds.
3. The path of the first session did not reproduce. The owner reported then: no stop at the switch, no stop in the menu, stop at the exit of the menu. Today: stop after the switch, with no menu action.
4. No thread table exists of video mode with the hooks, of the menu, or of the stop. The steps `after-video`, `menu-open` and `after-menu` have no result again.

**Reading (not proved).** The stop today is case B of Part 10: the running video live view with the hooks (`cc`, `plan`, `ce`, about 300 calls per second). In the first session the owner maybe opened the menu within a few seconds. In the menu the hooks do not run (emulator: `t5` 1). Then the exit of the menu restarted the live view: case A. Today the camera stayed in the running live view. So both cases stop the camera, and the stop of today is not a new one.

**Lesson for the next session.** A read in video mode with the hooks must come in the first seconds after the switch. The session tool runs a step as soon as its approval file exists. It has no step that waits for an action of the owner. So a read "right after the switch" needs a tool change, or a timed action of the owner. The stop comes in 12 to 17 seconds (session 1738).

**Next.**

1. A bisect on the camera with one hook group at a time. That needs a mask in the control block or subset plans (a tool change, a new plan hash, and a new approval).
2. Or a new kind of step in the session tool: a read that starts when a RAM word changes (the switch of the mode).

Files (not in git): `runs/usb/session-20261205-1829/`, `runs/usb/session-20261205-1835/`. Captures (not in git): `captures/threads-stock-photo2.bin`, `captures/threads-after-trigger.bin`, `captures/threads-after-video.bin` and `captures/threads-after-video2.bin` (header only).

The emulator has no model of the sensor, the image processor, or the encoder. A pass proves the software path only.

## Part 12. The hook mask: one gate bit for each hook site (2026-12-05, 18:47 to 19:59 UTC)

My recommendation after Part 11 was a bisect with one hook group at a time. The owner wrote "merge and push everything first".

**Merge and push (18:43 to 18:47 UTC).**

| What | Result |
|---|---|
| Merge | `research/recovery-mode-r1-static` (`106cc67`) into `main`, with `--no-ff`. Commit `cb21580` at 18:43:59 UTC. 10 files: the documents of the static gate R1 of the recovery research and the repo memory card. One conflict, in `.claude/memory/MEMORY.md` on the line of the handoff. I kept the newer line of `main` and the index line of the recovery card |
| Checks | `tools/ip_guard.py --all-tracked` clean. 157 files in `origin/main..main`. No path of `keys/`, `captures/`, `firmware/`, `refs/`, `runs/` or `build/` |
| Push | `main` from `3a41276` to `cb21580` (58 commits) at 18:46:46 UTC. Then 3 new branches on the remote at 18:46:59 UTC: `execute_camera_routes_r1_r3` (`daee08d`), `research/recovery-mode` (`e79e5a9`), `research/recovery-mode-r1-static` (`106cc67`) |
| State | `main` is 0 ahead and 0 behind `origin/main`. Every local branch is on the remote |

The camera was stock and off. I sent no command. This push is one request of the owner. The rule does not change.

**Why a mask.** The control block had one gate for all 13 hook sites: `safe_mode`. So a session could test all sites or no site. A bisect needs a subset.

**Design.**

1. A new word in the control block: `hook_enable` at `OG_CTRL + 0x44` (`0xA065CF044`). Bit n = 1 lets hook site n act. Bit n = 0 gives the stock result at that site. The path is the path of `safe_mode`, for that site only. The index n is the index of the site in `HOOK_SPECS` of `tools/zr_opengate_patch.py`: 0 `t5`; 1, 2, 3 the three Cluster C sites `select`, `374`, `fallback`; 4 `inner`; 5 `plan`; 6 `ce`; 7 `cd`; 8 `nrmt`; 9 `crop`; 10 `nctg`; 11 `proxy_main`; 12 `cap`. A group is one hit counter. `cc` is the three Cluster C sites.
2. The word is the last word of the P6 write of the plan. The control block is now 72 bytes (68 before). The padding passes come after P6. So they bring the word to memory with the magic and `safe_mode`, before the trigger. This is the path that is proved on the camera (the hooks act after the trigger). A write of the word at run time is not built. The cores that run the hooks must see that write, and that is not proved for the camera.
3. One plan for each mask. Each mask has its own plan hash. So each mask is one approval.
4. The three Cluster C sites had two entries in the cave. Sites `select` and `374` went to the same entry. Each site has its own entry now (`og_cluster_c_hook_a`, `og_cluster_c_hook_c`, `og_cluster_c_hook_b`), so that each site has its own bit. The builder refuses a bundle where two sites share one entry.
5. A mask text names groups and sites: `all`, `none`, a hex value, `cc,plan,ce`, or `all,!t5`. The functions `parse_hook_mask` and `format_hook_mask` are in `tools/zr_opengate_patch.py`.

**Code.**

| File | Change |
|---|---|
| `patches/c200_opengate/og_hooks.S` | The map of the new word. Two macros: `CHECK_HOOK_ENABLED` (2 instructions: `ldr` of the word, `tbz` on the bit) and `CHECK_HOOK_ACTIVE` (the `safe_mode` gate and the site gate). Each of the 13 sites has its site gate after the `safe_mode` gate. The cave is 1,432 bytes (1,208 before) |
| `tools/zr_opengate_patch.py` | `CTRL_HOOK_ENABLE_OFF`, `HOOK_GROUPS`, `HOOK_SITE_BITS`, `ALL_HOOK_MASK`, the parser and the formatter. Site `cluster_c_374` goes to `og_cluster_c_hook_c`. The bundle has `ctrl_hook_enable_off`, `all_hook_mask`, `hook_mask_bits`, `hook_groups`, and `mask_bit` for each hook |
| `tools/zr_ram_injector.py` | Parameter `hook_mask` of `build_plan` and the option `--hook-mask`. P6 writes 18 words. `CTRL_HOOK_ENABLE_OFF = 0x44`, `CTRL_BLOCK_LEN = 0x48`. `layout.hook_enable` has the value, the text, the sites on and the sites off |
| `tools/zr_b5_live_hooks.py` | The B5 route writes the word with all sites on. `_read_ctrl_block` returns `hook_enable` |
| `tools/zr_usb_send_plan.py` | `hook_mask_of_plan`. The dry run of `inert` and `trigger` prints `hooks_after_trigger`: the word from the P6 payload and the names of the sites. So a dry run shows the mask that the bytes carry |
| `runs/zr_vm_run.sh` (not in git) | Stages each folder `build/ram-injector-mask-NAME` |

**Tests (19:15:29 to 19:15:58 UTC: 380 passed, 28.78 s; before: 377).**

1. `test_hook_mask_text`: the parser and the formatter. 8,192 masks go there and back.
2. `test_hook_mask_selects_each_site_in_unicorn`: the firmware functions with the hooks, in Unicorn. For each of the 13 sites: the site alone on counts hits in its own counter only. The site alone off gives the stock result for each call that goes through it. Each hit of a call comes from one site. A call with no hit gives the stock result. With no site on, every call gives the stock result. Bits above the 13 sites have no meaning.
3. `test_hook_mask_is_the_last_word_of_the_control_block_and_changes_the_plan_hash`: 3 masks give 3 plan hashes. Only the last word of the control block differs. P6 is before the padding and before the trigger. A value outside the 13 sites is refused.

**Plans (19:10:44 to 19:11:26 UTC).** New bundle: cave SHA-256 `7e58c97a...`. The remap stub binary is the same as before.

| Mask | Value | Plan SHA-256 | Folder in `build/` |
|---|---|---|---|
| all | `0x1fff` | `70fffd673c3ff7a5fc46e8e670758e8d52d67bcecfb4df4a176ed3dc55de9baa` | `ram-injector` |
| `cc` | `0xe` | `f3f353bbdc4e2bc88ff5354aa16c59ae38bbe69042cf8c1a4c2d27f0a1928a9e` | `ram-injector-mask-cc` |
| `cc,plan,ce` | `0x6e` | `1ae1a4c81be26259d909a6447dd18fd1b2f74a3dc48f913f23d6558424159fc0` | `ram-injector-mask-cc-plan-ce` |
| `plan,ce` | `0x60` | `e60eb21cc7c50fe837c6c6ea7d8a079bee717463041f31815fcf71ef570e5e0f` | `ram-injector-mask-plan-ce` |
| `t5` | `0x1` | `3914fa51326100d85f3d8d40ebb97085974d656e2a3c4aa32ca0439788926032` | `ram-injector-mask-t5` |
| `all,!t5` | `0x1ffe` | `e08aba8671e1922be7a83e6dd9ebd60b69ef9b35d5af83c260f9bcb9450eb61c` | `ram-injector-mask-no-t5` |
| `all,!t5,!cc` | `0x1ff0` | `80f956ddbcc8cbf12aaaec9de624fdaebafa17274c2551bb18476a3c413ceba5` | `ram-injector-mask-no-t5-no-cc` |
| `all,!cc,!plan,!ce` | `0x1f91` | `338c0bbdb5f0f9ee5f713bcbe2d83a31f41ce717393623c5ee491dded05915d4` | `ram-injector-mask-others` |
| `none` | `0x0` | `d1bb0e0a9fb71e111a3d74b36944adc57ab8a80a787a27ef9c79dbc31227c5f2` | `ram-injector-mask-none` |

Plan `16fe19a8...017` (before the word) is in `build/ram-injector-nomask-backup`. Its bundle is in `build/og-bundle-nomask-backup`. That plan is retired (Part 11).

**Emulator TH12 (19:18 to 19:31 UTC): the mask in a running video live view.** The flow of TH11: the hooks inert (`safe_mode` = 1) to the phase `liveview_streaming`, then 30 host seconds on, the thread table at `liveview_held`. One plan per line. Run list: `runs/th12.runlist`. Receipts: `build/zr-qemu/runs/th12/`. The last line ended at 19:31:35 UTC. The emulator has no model of the sensor, the image processor, or the encoder. A pass proves the software path only.

| Line | Mask | `hook_enable` read back | Hit counters at `liveview_held` | Video frames from `liveview_streaming` to `liveview_held` | Fault |
|---|---|---|---|---|---|
| r01 | `cc` | `0xe` | `cc` 1,378 | 225 | none |
| r02 | `plan,ce` | `0x60` | `plan` 1,436, `ce` 2,137 | 225 | none |
| r03 | `all` | `0x1fff` | `cc` 1,373, `plan` 1,436, `ce` 2,136 | 223 | none |
| r04 | `none` | `0x0` | none | 235 | none |

Facts from the receipts.

1. The mask selects the sites. With `cc` only `cc` counts. With `plan,ce` only those two count. With `none` no counter moves.
2. Each subset alone runs in the running video live view. From the phase `liveview_streaming` to the phase `liveview_held`: r01 `cc` 1,378 calls in 16.93 virtual seconds (81 per second). r02: `plan` 1,436 and `ce` 2,137 calls in 16.94 virtual seconds (85 and 126 per second). r03 (all sites): 82, 85 and 127 per second in 16.81 virtual seconds. TH11 with all sites: 82, 85 and 127 per second in 17.63 virtual seconds.
3. The live view streams in the 4 lines: 223 to 235 video frames in the hold.
4. In each phase before the late enable the counters are 0, also for the sites of the mask. The word is there from the start (`0xe`, `0x60`, `0x1fff`, `0x0`). The `safe_mode` gate comes before the site gate.
5. The 4 thread tables at `liveview_held` have the state counts of TH11 (`DELAY` 6, `FREE` 207, `NONE` 4, `SLEEP` 8, `WPOOL` 110, `WRECV` 3, `WRECVT` 175). r03 shows 2 threads `READY` and 173 `WRECVT` at its moment.

**Emulator TH13 (19:32 to 19:49 UTC): the mask against the stop after the menu.** The line of TH7 run 01 and TH8 run 02: hooks on the deferred chain (active from the visible UI), selector 3:2, video menu, video live view, a thread dump at each phase. That pause is the condition of the 3 stops with all sites (LV4, TH7 run 01, TH8 run 02). One plan per line. Run list: `runs/th13.runlist`. Receipts: `build/zr-qemu/runs/th13/`. The wrapper started at 19:32:19 UTC. The last line ended at 19:49:16 UTC. The emulator has no model of the sensor, the image processor, or the encoder. A pass proves the software path only.

| Line | Mask | Result | Hit counters at the end | `WPOOL` / `WRECVT` threads |
|---|---|---|---|---|
| r01 | `t5` | No result. The tool stopped in the menu: "Failed reaching Tab 1" | none | 121 / 164 at the error |
| r02 | `cc` | **Stop.** "Video liveview did not start streaming within 150s" | `cc` 14 | 121 / 164 at the timeout |
| r03 | `plan,ce` | The live view streams | `plan` 28, `ce` 43 | 110 / 175 at `liveview_streaming` |
| r04 | `none` | The live view streams | none | 106 / 178 at `liveview_streaming` |

Facts from the receipts.

1. With Cluster C alone (the 3 sites, mask `0xe`) the start of the video live view after the menu fails. The error and the `cc` count are those of the 3 stops with all sites: "Video liveview did not start streaming within 150s" and `cc` 14 (all sites: `t5` 5, `cc` 14, `plan` 16, `ce` 26).
2. With `plan,ce` alone the live view starts and streams. At the phase `liveview_streaming` `plan` has 28 calls and `ce` 43. So the start passes the point of the stop when Cluster C gives the stock values.
3. With `none` the live view streams. That is the stock flow.
4. In r02 the state counts of the thread table at the stop equal those at `menu_configured`. No thread of the pipeline moved from its pool to the receive wait. In r03 11 threads moved, in r04 14. So in r02 the start did not reach the pipeline.
5. In r02 the frame counters stand still from the close of the menu to the timeout: raw frames 41, video frames 7. `app_state` is 8.
6. The `t5` line stopped in the navigation of the menu ("Failed reaching Tab 1": 4 keys, one screen). That stop also comes with stock and with hooks (Part 8). So `t5` has no result.
7. The mask word reads back `0x1`, `0xe`, `0x60`, `0x0`. No fault and no tripwire in the 4 lines.
8. Limits: one line per mask. The stop with all sites came in 3 of 4 runs. So one streaming line does not prove that its mask is innocent.

Reading.

- TH12: the site gate works in the emulator, in the running live view, with the plan path of the camera (the word in P6). On the camera the word is not proved.
- TH13: Cluster C is the lead for the stop after the menu in the emulator (case A of analysis section 13). The camera stopped in that case in the first session (the menu exit). The camera also stops in the running live view (case B, Part 9). In the emulator `cc` runs 81 times per second in the running live view with no fault (TH12 r01). So case B of the camera has no model in the emulator. The emulator stop also needs the pause of the tool. CORRECTION (Part 13): TH14 shows that this stop is not tied to Cluster C. The lead is void.
- The plans of the camera bisect are in the camera package, section 9.18. Each round tests one group alone. A stop with `cc,plan,ce` and no stop with `plan,ce` does not prove that `cc` alone stops the camera. So `cc` alone is round 1.

Next.

1. TH14 (running since 19:53 UTC): `cc` 2 more times, `plan,ce` 1 more time, the 3 Cluster C sites alone, `all` as the control, `t5` again. The 3 plans of one site (built 19:52 UTC): `cluster_c_select` `0x2` `769d95f3e2a4c4b052af96180b5c27774980377a9bae1c8e236f52b67861f142`; `cluster_c_374` `0x4` `c46079dd7c9f512addf915c7e7e00321a5103d6eeec692ef42a8897bb66691a3`; `cluster_c_fallback` `0x8` `7fb8ea90807e383014aed8fa6bb398e626a76252f0d1bb5e540c950cef8a4e50`. Folders `build/ram-injector-mask-cc-select`, `-cc-374`, `-cc-fallback`.
2. The thread table of the stop with `cc` against a start that streams.
3. The camera bisect (camera package 9.18). It waits for the approval of the owner.

**My errors.**

1. The assembler refused `tbz 13, #0, ...` ("invalid operand for instruction"). The macro gave the register as a bare number. Correct: `tbz w13, #0, ...`.
2. An `.equ` for the offset of the word put an absolute symbol (value 68) into the `symbols` map of the bundle. I removed the `.equ`. The macro uses the literal `#0x44`.
3. I defined `HOOK_SITE_BITS` before `HOOK_SPECS`. It is after `HOOK_SPECS` now.
4. The first Unicorn mask test passed keyword-only arguments to its helper functions (`TypeError`). Each call has its own function now.
5. The first law of the mask test ("the other counters stay at 0") was wrong for a call that goes through 2 Cluster C sites. The law is now: each hit comes from one site, and `solo + rest == all`.
6. The first draft of the plan test had dead helper code and no import of `hashlib`. A replace script failed on the text of a decorator. I wrote the test again with line numbers.
7. 8 tests failed with `struct.error` (a buffer of 68 bytes). The fake plans had a control block of `0x44` bytes. `hook_mask_of_plan` accepts a short block now, and the fake plans use `CTRL_BLOCK_LEN`.
8. I computed 2 call rates from a wrong time span (88, 92, 136) and wrote them into 2 documents. Correct from the phase snapshots: 81, 85 and 126 (82 and 127 with all sites).
9. I wrote a guessed end time into the heading of this Part (19:35 UTC). The heading has the time of the commit now.
10. For the 3 plans of one Cluster C site I printed the SHA-256 of the file bytes of `plan.json` as the plan hash. That is not the plan hash. The plan hash is the field `plan_sha256` of the tool. I corrected the 3 values before this text and in the comments of `runs/th14.runlist`. The other 9 plan hashes in this Part are the `plan_sha256` of the tool (checked again at 19:53 UTC).
11. The Edit tool refused 2 edits ("File has been modified since read") after appends with a shell script. I insert at anchors with Python for those files.

**Files.** `runs/th12.runlist`, `runs/th13.runlist`, `runs/th14.runlist` and the helper `runs/eg-analysis/th12_summary.py` are local and not in git. Receipts: `build/zr-qemu/runs/th12/`, `build/zr-qemu/runs/th13/`, `build/zr-qemu/runs/th14/`.

## Part 13. The stop after the menu in the emulator: the firmware stops the live view that it started. The stop is not tied to a hook (2026-12-05, 19:49 to 20:25 UTC)

After TH13 (Part 12) I compared the line that stopped (r02, mask `cc`) with the line that streamed (r03, mask `plan,ce`). Sources: the receipts `build/zr-qemu/runs/th13/r02-receipt.json` and `r03-receipt.json`, and the device logs `r02-stderr.log` and `r03-stderr.log` of the same folder. The helpers were `runs/eg-analysis/threads_cmp.py` and `runs/eg-analysis/hookctx.py`. No camera command. The emulator has no model of the sensor, the image processor, or the encoder. A pass proves the software path only.

**The thread table.** The table at the stop (r02, phase `liveview_streaming_timeout`) against the table of r02 at `menu_configured`: 2 threads of 305 differ. `APPMENU` waits again on `GuiMeEv1` and `APPIDLE` on `GuiWcEv1`. So the menu closed and nothing else moved. Against r03 at `liveview_streaming`: 15 threads differ. At the stop `APPLV` waits on `GuiLvEv1`, `APPIDLE` on `GuiWcEv1`, `CAPTG` on `CAPTG`, `FRONTEND` on `FRONTEND`, and 11 threads of the pipeline are on their pool (`IMPFRCTL`, `IMPMIPU1`, `IMPRSZ1`, `LVMVCALC`, `LVMVCLC2`, `LVNTFY`, `LVREG`, `LVREG2`, `LVREG3`, `PPCMAIN`, `VMAP`). In r03 `APPLV` waits on `GuiWcEv1` and the 11 threads are in `WRECVT`. No thread is `READY` in the stop.

**The device states at the end of each line.**

| State | r02 (`cc`, stop) | r03 (`plan,ce`, streams) |
|---|---|---|
| `app_state` | 8 | 4 |
| `ui_key_locked`, `shutter_block_mask` | 1, `0x2` | 0, `0x0` |
| Engine `0x150C`: `configured`, `active` | 16414, 0 | 65375, 65375 |
| Engine `0x150C` `d52_config` height | 4040 | 3432 |
| Raw transport: descriptor valid, submitted height, clock | no, 0, no | yes, 3432, yes |
| Secondary sensor gates (clock, descriptor, source) | all off | all on |
| Rejects and unknown writes | 0 | 0 |

**The device log: the order of the hardware writes.**

1. Both lines: after the menu close the firmware prepares the readout input and starts it (`D980 front`, clock on). Then 9,426 periodic ticks (r02) and 8,942 (r03) pass before the engine `0x150C` is fully active (`0xFF5F`). The two thread dumps of the tool (36 s and 50 s of host time) are in that window. So the late activation is the same in both lines. It is not the cause.
2. r03 after the activation: `PRIMARY19D` and `PRIMARY194` submits 58, MVD frame 33, then submits 59, 60, 61 with MVD frames 34, 35. The frames flow.
3. r02 before the activation: a first input start at virtual 84.25 s, a cancel at 84.44 s, a restart at 84.46 to 84.49 s. r03 has no cancel there.
4. r02 after the activation: submits 64 and MVD frame 34. Then the firmware stops the live view: `0x1508` group 0 stop (pc `0x40E2BF18`), a new `0x1508` configuration for channels 0 and 3, the `0x1500` units off one by one (pc `0x40E249FC`, active `0xFC` to 0), the `0x150C` engines off (`0x10`, `0x100`, `0x200`, `0x400`, `0x800`; pc `0x40E202D0` on CPU 1), clock gates off (`0xAA02`), the input cancel at virtual 157.94 s (pc `0x40E20278`), 8 resets of `0x154C`. After that: no write that starts anything. The application stays in state 8.

**The engine configuration.** The `0x1508` configuration words differ between the two lines.

| Channel | r02 (`cc`) | r03 (`plan,ce`) |
|---|---|---|
| 0 and 3, word 1 | `0xEBD` (3773), then `0xBB9` (3001), then `0xBBB` | `0x2ED` (749) |
| 13, word 0 (two 16-bit values) | `0xB5E`, `0xAFC` (2910, 2812) | `0x3AC`, `0x2BE` (940, 702) |
| 13, word 1 | `0x431` (1073), then `0x355` (853) | `0x355` (853) |
| 13, words 5 and 6 | `0x201`, `0x201` (513), then `0x125`, `0x125` (293) | `0x200`, `0x200` (512) |
| Engine `d52` height | 4040 | 3432 |

So Cluster C alone changes the geometry of the engine to 3:2. `plan` and `ce` alone leave the engine at the stock 16:9 size (6064 x 3432).

**The code (static, `hookctx.py`).** The input cancel is in `0x40E20244`. Its caller is `0x40EB9154`, and that is called by `0x412ADE18`: a function of 35 instructions that locks, calls 3 stop functions and unlocks. `0x412ADE18` has 6 callers. Each caller is the start of a function: `0x4116D0B0`, `0x4115B338`, `0x41178DE4`, `0x4116C5E0`, `0x41178654`, `0x4117982C`. Two small wrappers near `0x41178DD4` call `0x41178DE4` and `0x4116C5E0` with the argument 8. The direct stop `0x40E202CC` has 17 caller functions in `0x40EB5C2C` to `0x40EBBB8C`. Not known: which of the 6 callers ran, and why.

**Limits.**

1. One line per mask. TH14 repeats the lines and tests the 3 Cluster C sites alone.
2. The lifecycle observers of the emulator tool (for example `native_video_start_failure_cleanup`, `native_video_core_stop_branch`, `app_state_change`) are on pages that the RAM plan remaps (L2 blocks 3, 5, 7, 8, 9). A breakpoint there hangs this QEMU build. So the tool skips them on the route of the RAM plan. The receipts show no hit of them. A trace of the stop needs another route or an instrument in the cave.
3. The device log has a time stamp only for some lines (the input events). The other steps are in order, not in time.

**Emulator TH14 (19:53 to 20:22 UTC): the repeats and the 3 Cluster C sites alone.** Run list: `runs/th14.runlist`. The same line as TH13. Receipts: `build/zr-qemu/runs/th14/`. The wrapper started at 19:53:21 UTC. The last line ended at 20:22:23 UTC. The emulator has no model of the sensor, the image processor, or the encoder. A pass proves the software path only.

| Line | Mask | Result | Hit counters at the end | Engine height (`d52`) |
|---|---|---|---|---|
| r01 | `cc` | **Stop** after the menu. "Video liveview did not start streaming within 150s" | `cc` 14 | 4040 |
| r02 | `plan,ce` | Navigation stop in the menu ("Failed reaching Tab 1", step 41). No result | none | |
| r03 | `cluster_c_select` | **Stop** after the menu. The same error | none: all 11 counters are 0 | 3432 |
| r04 | `cluster_c_374` | Navigation stop (step 16). No result | none | |
| r05 | `cluster_c_fallback` | Navigation stop (step 16). No result | none | |
| r06 | `all` | The live view streams (raw 44, video 9 at `liveview_streaming`) | `t5` 3, `cc` 27, `plan` 34, `ce` 48 | 4040. Readout 6064 x 4040 |
| r07 | `t5` | Navigation stop (step 16). No result | none | |
| r08 | `cc` | Navigation stop (step 40). No result | none | |

Facts from the receipts.

1. `cc` alone stopped again (r01), with `cc` 14 and the engine height 4040. Two lines with `cc` reached the start of the live view (TH13 r02, TH14 r01). Both stopped.
2. `all` streamed (r06). The 3:2 live view ran with 6064 x 4040. So the stop is not stable with all sites: 3 stops of 5 lines (LV3 pass, LV4 stop, TH7 r01 stop, TH8 r02 stop, TH14 r06 pass).
3. `cluster_c_select` alone stopped (r03). All 11 hit counters are 0, and the engine height is the stock 3432. So no hook changed a value in that line. The end state is that of the `cc` stop: the same error, `app_state` 8, engine `configured` 16414 and `active` 0, no descriptor, the last input cancel at virtual 160.37 s (`cc`: 157.84 s in TH14 r01).
4. 5 lines of 8 stopped in the navigation of the menu. That stop also comes with stock. They have no result.
5. No fault and no tripwire in the 8 lines.

**Correction of Part 12 and of analysis section 15.2.** The stop after the menu in the emulator is not tied to Cluster C, and not to the value of a hook. It came in a line in which no hook acted (TH14 r03). The reading "Cluster C is the lead for the stop after the menu" is void. The stop is a stop that comes sometimes in the emulator flow "start after the menu with a pause of the tool at each phase".

All lines that reached the start of the live view with that flow:

| Hooks | Lines | Stops |
|---|---|---|
| Stock | 2 (TH9 r01, r03) | 0 |
| Hook pages live, no site acts (`none` TH13 r04; `cluster_c_select` TH14 r03) | 2 | 1 |
| `cc` | 2 | 2 |
| `plan,ce` | 1 | 0 |
| `all` | 5 | 3 |

The numbers are small. They do not show that the value of a hook changes the rate of the stop.

**What stays true.**

1. The mask selects the sites (TH12 and the Unicorn test).
2. Cluster C alone changes the geometry of the engine to 3:2 (height 4040). `plan` and `ce` alone leave the engine at 3432 (TH13 r02 against r03, TH14 r01 against r03).
3. In the emulator stop the firmware stops the live view that it started late, and does not restart it (this Part, above).
4. The camera stops in 2 cases (Part 9 and Part 11). The emulator has no model of the stop in the running live view (case B). The stop after the menu (case A) does not come in a way that depends on the hooks.

Reading. The emulator cannot find the site that stops the camera. The camera bisect is the way (camera package 9.18). Round 1 is `cc` because Cluster C alone changes the geometry of the engine. It is not round 1 because of TH13.

Next.

**The counter read step (20:28 to 20:33 UTC).** The session tool has a new read step: `counters:LABEL`. The sender has a new read-only stage `counters`: one read of 72 bytes at `OG_CTRL_ADDR`. The rule `og-ctrl` decodes the block: `magic_ok`, `safe_mode`, the 11 hit counters with their names, `stub_done`, `stub_calls`, `stub_fails` and `hook_enable`. The report holds values and counts only. The step passes only when the magic is there (a power off clears the plan). The names of the counters and the 2 magic words are constants of the sender. One test checks them against `tools/zr_opengate_patch.py`. A label can be the same for a thread read and a counter read. The phrase is `approve the LABEL counter read`. Tests (6 new): 386 passed in 27.30 s. A dry run of a round with `inert`, `trigger`, `threads:after-r1` and `counters:after-r1` shows 0 commands sent.

Next.

1. The camera bisect, with the approval of the owner. Each round reads the thread table and the hit counters.
2. The navigation stop of the menu cost 5 lines of 8 in TH14. A next emulator session needs more lines for one answer, or a navigation that is more stable.
