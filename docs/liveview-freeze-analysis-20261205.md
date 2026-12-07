# Why the camera froze at the switch to video mode: analysis of 2026-12-05

- **Date:** 2026-12-05, after the camera session (section 8 of `camera-step3-ram-injector.md`).
- **Scope:** Offline analysis only. No camera command. No change of a firmware file. Image: `payloads/official-2.00/eg2210_0200i0.b` (C 2.00 application).
- **Method:** Light static method, no Ghidra. One scan of the image for `BL` instructions (index of call sites). A function entry is a `BL` target. The function that contains a site is the highest `BL` target at or below the site. Disassembly of single functions with Capstone. Helper: `runs/eg-analysis/hookctx.py` (local, gitignored).
- **Limits of the method:** A function that is reached only through a function pointer has no `BL` caller. The method finds direct callers only.

The emulator has no model of the sensor, the image processor, or the encoder. A pass proves the software path only.

## 1. Result in short

1. The 4 hooks that ran on the camera (`t5`, `cc`, `plan`, `ce`) are value sites in 7 small functions. These functions give a width and a height to many callers. They have no argument that says "live view" or "recording".
2. The static call graph can not separate the live view from the recording. The record-start code reaches these functions through function pointers.
3. The firmware has a state word for a video recording: `0xA02830F88`. A hook can read it, so a latch is possible in code. But the emulator test says that the latch does not work (section 9). Hooks that give 3:2 values only from the REC key make a recording with two different sizes in it. The hooks must be active when the movie live view starts.
4. Correction of an earlier statement: the emulator stops of lines 3 and 5 are not evidence for the freeze. Line 3 used the safe-mode plan. In that plan the hooks return stock values.
5. The size tables of the 5 geometry clusters are RAM copies. The gate permits writes to them. A change of the tables themselves is a second possible design.

## 2. The 7 functions and their direct callers

| Hook | Site | Function | What the function does | Direct call sites |
|---|---|---|---|---|
| `t5` | `0x40F30B88` | `0x40F30B4C` | Reads one Table 5 record (24 bytes at `0x42BB8B80` + index × 24) and copies it to the destination (`x1`). | 3 |
| `cc` select | `0x4125F36C` | `0x4125F330` | Copies a width and a height from table `0xA02D26B60` or `0xA02D26BB8` (row = context `+4`) to the destination. | 5 |
| `cc` 374 | `0x4125F398` | `0x4125F374` | Same with table `0xA02D26B8C`. | 2 |
| `cc` fallback | `0x4125F418` | `0x4125F3A0` | Returns a constant for one case, else table `0xA02D26BB8`. Writes nothing when context `+0` is not 0. | 5 |
| `inner` | `0x4125F490` | `0x4125F420` | Returns constants (`6060x3410`, `4040x2276`, `3996x2248`), else calls `0x4125F3A0`. | 2 |
| `plan` | `0x4125D984` | `0x4125D8F0` | Builds a plan record for a type (switch with 24 entries) and writes constants. | 7 |
| `ce` | `0x4125E0A8` | `0x4125DFC0` | Large switch on the type (4 or 5). Sets a rectangle and a crop with constants. | 1 |

Direct callers (function that contains the call site, number of call sites):

- `0x40F30B4C` (`t5`): `0x40F2FCAC`, `0x40F30A94`, `0x40F33634`.
- `0x4125F330` and `0x4125F374` and `0x4125F3A0` (`cc`): `0x41254C64`, `0x41255388`, `0x4125597C`, `0x41255C78`, `0x41254FD0`, `0x41256CF0`.
- `0x4125F420` (`inner`): `0x4125597C`, `0x41255C78`.
- `0x4125D8F0` (`plan`): `0x4125BAD0`, `0x4125BBF0`, `0x4125BCAC`, `0x4125BD68`, `0x4125BE24`, and itself.
- `0x4125DFC0` (`ce`): `0x423F0658`, called by `0x42E707B4`, called by `0x42E4CA08`.

The record path reads the sizes through the same functions. The `cd` hook (`cluster_d_ret`) has the chain `0x4125FC98` ← `0x4125CA54` ← `0x41094874` ← `0x4115A6F8` ← `0x4118415C`. The function `0x4118415C` also calls `0x4115B338`, which calls `0x41254C64`, which calls two of the `cc` functions.

## 3. Why the static call graph can not separate the two paths

Roots from `build/zr-qemu/c200_lifecycle_points.json`:

- Record start: `native_video_start_enter` (`0x411A3FB0`), `native_video_core_start_worker` (`0x41167CA8`), `app_video_request_state_write` (`0x40F74A70`). 247 functions are reachable through `BL` calls.
- Mode change: `app_state_change` (`0x40F6B838`), `app_video_request_enter`, `app_shutter_video_event`. 860 functions are reachable through `BL` calls.

None of the 25 direct call sites of the 7 functions is reachable from the record-start roots through `BL` calls. The counters of the emulator show that the hooks run during a recording (`nrmt` 31, `crop` 31). So the record-start code reaches these functions through function pointers. A static `BL` graph is incomplete here.

An emulator run must show which call sites are active in the live view and which are active in a recording.

## 4. The state word for a video recording

The video actor is at `0xA02830D48` (`C200_VIDEO_ACTOR_ADDR`). The function `0x40F74A70` writes a state to `actor + 0x240` = `0xA02830F88` (32 bits). 8 call sites write these values:

| Value | Meaning | Call site |
|---|---|---|
| 0 | Idle. Start failed, or stop complete. | `0x40F740B8`, `0x40F7467C`, `0x40F74704`, `0x40F74C54` |
| 5 | Start requested. | `0x40F74610` |
| 6 | Recording (start success), or stop failed. | `0x40F74694`, `0x40F746E8` |
| 7 | Stop requested. | `0x40F74C28` |

A latch in a hook can read this word. Inference: the latch must be on for the values 5, 6 and 7. The pipeline for the recording is built in state 5. It is removed in state 7.

## 5. Counters: camera at the freeze, emulator in a complete run

Emulator run: `ia5c/r02` (line 2, open-gate clip, passed).

| Hook | Camera at the freeze | Emulator, complete run |
|---|---|---|
| `t5` | 38 | 6 |
| `cc` | 17 | 1,165 |
| `inner` | 0 | 78 |
| `plan` | 86 | 1,277 |
| `ce` | 280 | 1,877 |
| `cd` | 0 | 0 |
| `nrmt` | 0 | 31 |
| `crop` | 0 | 31 |
| `nctg` | 0 | 1 |
| `proxy_main` | 0 | 1 |
| `cap` | 0 | 1 |

- The camera stopped early for `cc`, `plan` and `ce`. The emulator reaches much higher counts.
- `t5` is different: the camera shows 38 calls before the freeze. The emulator shows 6 calls in a complete run. Inference, not confirmed: on the camera a loop or a periodic update calls the Table 5 reader many times.

## 6. Candidate designs

**L. Latch on the state word.** The hooks return stock values in state 0 and 3:2 values in the states 5, 6 and 7.

- Risk L1: the live view continues to run in state 6. The same hooks are then active for the live view. The camera can freeze at the start of the recording.
- Risk L2: it is not known if the real sensor window changes when a recording starts. In stock firmware the live view sets the window. The emulator can not show this.
- **Result in the emulator: fail** (section 9). 2 of 2 runs. The recording does not stop. The receiver of the encoder has the 3:2 size, and the source keeps the stock 16:9 size.

**D. Consistent change of the RAM tables.** The tables of clusters C, D and E are RAM copies (`0xA02D26B60`, `0xA02D26BB8`, `0xA02D26B8C`, `0xA02D26E28`, `0xA02D27510`). A write to the tables changes the sizes for each reader. Hooks stay necessary for the flash-only Table 5 and for constants in code (`ce`, `plan`, `inner`).

- This is the principle of the Z6III patch, as its documents report it: it changes the records and also adapts AF area, zoom, display and live view (48 records).
- Risk D1: more readers get 3:2 values, also in the live view. A reader that can not work with 3:2 freezes the camera.

**F. Find the reader that fails.** The frozen camera answered a read of the service mode. The task tables of the firmware are readable in the same way. `0xA0592E628` is the first entry of a pointer table of the task system. The region behind it holds saved contexts: pairs of a saved stack pointer and an address of continuation. The emulator shows 186 of them (section 10). A read after a freeze can show which context is stuck and at which address. (Correction of 2026-12-05: two earlier texts here named other layouts. Both were wrong or partial. See section 10.2.) (Second correction of 2026-12-05: the read cannot show a stuck context. The region holds object tables. See section 10.8.)

## 7. Proposed next steps

Status of 2026-12-05, after the emulator sessions LV1 and LV2 (section 9):

1. **Done. LV1 line 1:** the open-gate clip on the deferred chain, with the hook counters in each phase snapshot. Result: pass. The live view calls `cc`, `plan` and `ce` at its start. `nrmt` and `crop` run from the REC key (section 9.1).
2. **Done. LV1 line 2 and LV2 line 2:** the same flow with the hooks active right before the REC key. This is the software model of design L. Result: fail, 2 of 2. Design L stops here, without the camera (section 9).
3. **No result. LV2 line 1:** the hooks active from the end of the menu. The run stopped in the menu navigation. A repeat needs a Mac without other heavy jobs.
4. **Proposed. Camera, one session, design F:** deliver the same plan (SHA `16fe19a8...017`), switch to video mode, expected freeze, read the task table, power off and on. Each step needs a new approval of the owner and a cable replug. A new read mode for the task table must be built and tested first. The result shows which task is stuck at the freeze. That task tells which reader or which hardware part fails with 3:2 values.
5. **Optional, emulator:** find the code that sets the source size at a record start (`6064 x 3432` in the late-enable runs). The emulator log does not name the writer.
6. **Later, design D:** with the result of design F, make the size tables and the hooks consistent for each reader, also for the live view.

Built for steps 1 to 3 (commit `56a972d` and the commit after it): `HookSafeModeSwitch` and the field `og_ctrl` in `tools/zr_video_record.py`, 7 unit tests. Options: `--late-enable-hooks` and `--late-enable-at {menu_configured,liveview_streaming}`. Run lists: `runs/lv1.runlist`, `runs/lv2.runlist` (local, gitignored). The wrapper is `runs/zr_vm_run.sh <run> <runlist>`.

The wrapper `runs/zr_vm_run.sh` refuses a start when one process on the Mac has more than 150 percent CPU. The UI flows of the emulator are timing sensitive. On 2026-12-05, 2 runs with stock values or with inert hooks stopped in the menu navigation (`ia5c/r03`, `lv2/r01`). So the stop does not come from 3:2 values. The cause is not confirmed.

## 8. Correction of the emulator statement

In the report of the session I wrote (inference): "the emulator stops of lines 3 and 5 have the same cause as the freeze". That is wrong for line 3. Run `ia5c/r03` used the plan directory `ram-injector-safe`. In the safe plan `safe_mode = 1`, so the hooks return stock values. That run stopped too. So the stop of line 3 does not come from 3:2 values. The cause of the emulator stops is still not confirmed.

## 9. Emulator test of design L: sessions LV1 and LV2 (2026-12-05)

Tool: `--late-enable-hooks [--late-enable-at PHASE]` in `tools/zr_video_record.py`. From the chain to the start of the phase, the hooks are inert (`safe_mode = 1`). From that phase on, they are active. Run lists: `runs/lv1.runlist`, `runs/lv2.runlist`. Receipts: `build/zr-qemu/runs/lv1/`, `build/zr-qemu/runs/lv2/`. All 4 paths are local and not in git.

| Run | Hooks active from | Result |
|---|---|---|
| `lv1/r01` | the chain (as `ia5c/r02`) | Pass. 3:2 clip. |
| `lv1/r02` | `liveview_streaming` (right before the REC key) | Fail. The stopped callback did not come in 180 s. |
| `lv2/r01` | `menu_configured` (end of the menu) | No result. The menu did not open after the selector turn. All hook counters stayed at 0. |
| `lv2/r02` | `liveview_streaming` | Fail. Same error and same counters as `lv1/r02`. |

### 9.1 Counters per step in the passing run (`lv1/r01`)

| Step | `t5` | `cc` | `inner` | `plan` | `ce` | `nrmt` | `crop` | `cap` |
|---|---|---|---|---|---|---|---|---|
| `menu_configured` | 1 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| `liveview_streaming` | 3 | 22 | 0 | 22 | 35 | 0 | 0 | 0 |
| `rec_started` | 5 | 346 | 26 | 403 | 588 | 9 | 9 | 1 |
| End of the run | 6 | 1,187 | 78 | 1,297 | 1,913 | 31 | 31 | 1 |

At the end, `nctg` and `proxy_main` have 1 each, and `cd` has 0.

- The movie live view calls 3 hooks at its start: `cc` 22, `plan` 22, `ce` 35.
- `nrmt` and `crop` run from the REC key on. They run 9 times each up to `rec_started`.

### 9.2 Counters in the 2 failed runs (`lv1/r02`, `lv2/r02`), at `rec_started`

| `t5` | `cc` | `inner` | `plan` | `ce` | `nrmt` | `crop` | `cap` |
|---|---|---|---|---|---|---|---|
| 2 | 256, 264 | 5 | 309, 323 | 446, 463 | 0 | 0 | 1 |

The start callback came (result 0, actor state 6). `nrmt` and `crop` did not run.

### 9.3 State of the pipeline at the end of each run

| Field | Stock, `ia2stock/r01` (pass) | Open gate from the start, `lv1/r01` (pass) | Late enable, `lv1/r02` and `lv2/r02` (fail) |
|---|---|---|---|
| Source given to the raw transport | 6064 x 3432 | 6064 x 4040 | 6064 x 3432 |
| Height of the encoded source | 3432 | 4040 | 1140 |
| Stream receiver (input of the encoder) | 6060 x 3410 | 6060 x 4040 | 6060 x 4040 |
| Jobs of the stream receiver | 28 | 41 | 7, one request open |
| Hardware encoder (VPU) started | no | no | yes |
| Stopped callback | yes | yes, at virtual 129.98 s | no |

- Stock: the source and the receiver are both 16:9.
- Open gate with the hooks active from the start: the source and the receiver are both 3:2.
- Late enable: the receiver has the 3:2 size. The source keeps the stock 16:9 size. The 2 parts do not agree, and the receiver waits.

### 9.4 Conclusions

1. Design L fails in the emulator: 2 of 2 runs. Hooks that give 3:2 values only from the REC key make a recording with 2 different sizes in it.
2. Inference: the size of the sensor scan for a recording is fixed when the movie live view starts. The code at the record start reads the other sizes again through the hooks (`plan`, `ce`, `cc`). The emulator log does not show which code sets the size of the source.
3. So the 4 hooks `t5`, `cc`, `plan` and `ce` must be active when the movie live view starts. Then the live view gets 3:2 values too. That is the state that froze the camera.
4. A design with a stock live view and a 3:2 recording needs a change of the sensor scan at the record start. The stock firmware does not do that in movie mode. The emulator can not tell if the sensor of the camera permits it.
5. The test of the boundary (hooks active from the end of the menu) has no result. One run stopped in the navigation.

Limits: one run for each of the 3 passing or stock cells, 2 runs for the late enable. The emulator has no model of the sensor, the image processor, or the encoder. A pass proves the software path only.

## 10. Task tables of the emulator: sessions LV3, LV4 and LV5 (2026-12-05)

Purpose: a read plan and a baseline for the read of the task tables on the camera (design F, `docs/camera-step3-ram-injector.md` section 9).

### 10.1 The model, with its evidence

1. `0xA0592E628` is the first entry of a pointer table of the task system. In the emulator the entry is `0xA0592CC28`. The region from there (61,440 B) holds several tables of the task system: attribute tables with entries of 72 B, the pointer table with 64 entries, and tables with saved contexts.
2. A saved context is a pair of 8-byte words at one 8-byte offset of the region: a saved stack pointer inside the work memory (a multiple of 8), then an address of continuation inside the code (a multiple of 4). This is a heuristic.
3. Evidence: `lv4/r01`. The region has 183 such pairs at `ui_visible`, and 186 from `photo_ready` on. 151 of them are in one table with a stride of 24 B (from `0xA05931030` to `0xA05931E40`). 35 are in the tables before the pointer table. No pair is clearly not a context. The 183 pairs of the first dump are the same in each later dump.
4. The stacks: 180 different saved stack pointers. With 4,096 B for each, the spans merge to 55 spans with 256,152 B.

Not proved: the meaning of each table, the name of each task, the state of a task, and the limits of a stack. The read plan reads a fixed number of bytes from each saved stack pointer up.

### 10.2 History of 3 models

- A pointer table with blocks of 72 B and a count at `0xA02D36A48` (in the emulator tool from commit `a0747b3` on): 0 contexts in 17 dumps (`d3`, `b61v2`). Wrong.
- A stride of 120 B from the entry (`d1`, `d2`, `lv3`): 30 records. LV4 shows that they are each fifth record of the table with the stride of 24 B. Partial. The "tags" of that model (`AudS`, `CSEQ`, `Disp`) are words on stacks, at offset `+0x14` of the stack pointer of the previous record. They are not proved task names.
- The complete model (`lv4`, `lv5`): all pairs in the region.

I built the camera read mode on the first model (`69c3491`), then on the second (`c200f12`), and wrote "not proved" each time. The raw bytes of LV4 gave the complete model (`740b39a`). No camera saw a wrong or partial model.

Lesson: a model that stands in the code of a tool is not evidence. Read the receipts. When they are not sufficient, read the raw bytes.

### 10.3 The runs

| Run | Line | Result | Dumps | Saved contexts |
|---|---|---|---|---|
| `lv3/r01` | LV1 line 1 plus `--task-dump`, stride of 120 B | `passed: True`, clip 1.5 s, 581 s on the host | 10, `ui_visible` to `rec_started` | 30 of the partial model, the same 30 in each dump |
| `lv4/r01` | the same, with the raw bytes of the region | stopped at the start of the video live view ("Video liveview did not start streaming within 150s"), 376 s | 10, `ui_visible` to `error` | 183, then 186 |
| `lv5/r01` | the same, final parser | stopped in the menu ("Failed reaching Tab 1"), 118 s | 8, `ui_visible` to `error` | 183, then 186 |

Facts from LV3:

1. None of the 30 records changed its address of continuation between 2 dumps. That includes the menu, the live view and the recording.
2. The pair at `0xA05931A98` (saved stack pointer `0xA04200E70`) has `0x4115B6BC` on its stack in each dump. That address is in the function `0x4115B338`, a link of the record path to the `cc` functions (section 2). So the stacks of the region hold the call chains of the video size path.

Facts from LV4: the stop at the live view is the known navigation stop (cause not confirmed, section 9). LV5 stopped in the menu navigation. The game of the owner was open in LV3, LV4 and LV5. LV3 passed with the same load.

### 10.4 LV5: the final parser

1. Each dump reads 317,600 B: the entry (8 B), the region (61,440 B), and 55 stack spans (256,152 B). That is 337 reads of 1,024 B for a dump. Each saved context has its stack. No stop.
2. 183 contexts at `ui_visible`. 2 more at `photo_ready` (`0xA0592E230` and `0xA0592E250`), 1 more at `after_selector57_held` (`0xA0592E270`). So the read shows a change in the state of the tasks.
3. 1,980 to 2,036 code words in each dump (at most 24 for each context in the report).
4. One span is high in the work memory: from `0xA182D1AF8`, 6,952 B.
5. There is no dump of the live view or of a recording with the final parser. The baseline for the comparison on the camera is the read on the healthy camera (stage F1).

Limits: LV4 and LV5 stopped in the UI flow, LV3 is one run. The emulator has no model of the sensor, the image processor, or the encoder. A pass proves the software path only.

### 10.5 Stage F1 on the real camera (2026-12-05, 08:03 UTC)

The read of the task tables on the healthy camera (photo mode, stock) gave 185 saved contexts in the region at `0xA0592CC28`. The emulator has the same region base. The tool sent 337 reads (317,600 B), 0 writes, and no error came. Both sessions closed with acknowledgment.

1. The 183 context addresses of the first dump of LV5 are all on the camera. The camera has 2 more, and the emulator has them too from the photo mode on.
2. 166 of 183 common contexts have the same saved stack pointer and the same address of continuation as the first dump of LV5.
3. The read of the high area of the work memory (`0xA182D1AF8` up) caused no stall.

So the model holds on the real camera. The full table is in `docs/camera-step3-ram-injector.md`, section 9.9. Not proved now: the meaning of each table, the name of each task, the state of a task, and the limits of a stack.

### 10.6 The read on the frozen camera (stage F7, 2026-12-05, 08:31 UTC)

The frozen camera answered the complete read plan after a cable replug: 337 reads, 317,600 B, no error. The close of the service session got no acknowledgment.

1. The frozen camera has 186 saved contexts. The stock camera in photo mode has 185. The 185 common contexts have the same stack pointer and the same address of continuation. One context is new (`0xA0592E270`, continuation `0x412B67A8`). The emulator shows it too after the turn of the mode dial.
2. The stacks changed in 36 of 56 spans between the two reads. So these tasks ran, and at the moment of the frozen read each waited at its usual wait point.
3. No context has a frame in a function that holds an open-gate hook.
4. The second freeze point: this time the camera froze when the owner left the menu. On 2026-12-05 (first session) it froze at the switch to video mode.

**Conclusion.** The table of the task tables shows no stuck task. The cause of the freeze is not in this table. It can be a task outside this table, a task that runs and is not switched out, or a hardware block or an interrupt that does not come. A new read of this table gives no new information. Full table: `docs/camera-step3-ram-injector.md`, section 9.9.

**What is still open.** A stock read in video mode on the healthy camera would show what a healthy video mode looks like in this table. That read needs the approval of the owner. Design D (the live view gets consistent 3:2 values) is the other path. The emulator cannot test the live view.

### 10.7 The stock read in video mode (stage A, 2026-12-05, 09:08 UTC) and the difference to the frozen state

The healthy camera in stock video mode (after one menu open and close) has 184 saved contexts. 168 of them have the same stack pointer and the same address of continuation as in the frozen read. 16 have other values. Frozen and stock photo mode agree in all 185 common contexts. So the frozen state has the photo-mode arrangement.

The important difference is one task with a recursive state machine. Function `0x40F28DE8` waits twice (tail calls to `0x40E00348` with the arguments 1 and `0x4000000`). The dispatcher `0x40E002B0` connects it with `0x40ED4268` and `0x4108E94C`. The return addresses on its stack show the depth: 3 in photo mode, 3 at the freeze, 4 in healthy video mode. The task stands one level higher at the freeze.

So the earlier conclusion gets a correction: the task tables do show the freeze, but only against a healthy video mode. The video state of this task was not entered at the freeze, or it was left. This is the first target of design D. Full text: `docs/camera-step3-ram-injector.md`, section 9.10.

**Correction of 2026-12-05, section 10.8.** The numbers above are correct. The explanation is wrong. The 6 records are the event objects of 3 pipelines, not a state machine of a task. A "depth" does not exist. The conclusions of this section and of section 10.6 are void.

Also open: the list of 32-byte slots `0xA0592E110` to `0xA0592E270`. It has 3 entries of one context in the frozen read, 2 in stock photo mode, and 1 in healthy video mode.

### 10.8 Correction: the model of the task table is wrong (2026-12-05, 09:52 UTC)

Ghidra (headless, on a slice of the image) shows what the region holds. Full text with the facts and the table of the 4 pipelines: `docs/camera-step3-ram-injector.md`, section 9.11.

1. The firmware has an object layer above the kernel. An event object holds a kernel ID at `+0`, its handler function at `+8` and its name at `+0x14`. The function `0x40F4069C` makes it.
2. The "saved contexts" of the model are, for the records that I could check, a pointer to such an event object and the handler function of that object. The 3 pairs with the continuation `0x40F28F68` and `0x40F28F74` are the 2 event objects of 3 pipeline objects (constructor `0x40F28DE8`: 11 stages, 2 events `FA` and `PA`). The names of the 4 pipelines are `CVPLV`, `CVPST`, `BACKEL` and `BACKES`.
3. Each capture has 4 pipelines. The "depth 3 against 4" of section 10.7 is wrong. The "chain" was the content of pipeline objects in the heap.

So the read of this region cannot show a stuck thread. Design F gives no result for the cause of the freeze. The conclusions of sections 10.6 and 10.7 are void. This is the third wrong model of the same day (section 10.2). What stays: at the freeze, all 185 common records are equal to stock photo mode, and healthy video mode differs in 16 records.

Not proved: that all 185 records are object records, and the meaning of the list of 32-byte slots.

### 10.9 Next steps after the correction

1. **Kernel thread table.** Find the table of the kernel that holds the state, the wait object and the stack of each thread. Candidate code: `0x4016xxxx` to `0x4019xxxx`, and `0x41386BDC`, which sets the region. A correct model permits a read after a freeze that shows the blocked threads.
2. **Emulator, mode change.** Compare a stock change from photo mode to video mode with a change under 3:2 hooks, call by call, up to the hardware interface. The first call with other arguments is a candidate for the cause. The emulator does not show the freeze, so the cause sits in a part that the emulator does not model.

### 10.10 The thread table of the kernel (2026-12-05, 11:20 UTC)

Item 1 of section 10.9 is done. The code and the emulator gave the thread table of the kernel, and a new read mode `threads` reads it. The model is in `docs/camera-step3-ram-injector.md`, section 9.12.

**Result in the emulator (TH5, stock firmware, no hooks).** Photo mode against video live view: 244 of 306 threads do not change. 62 threads change. The live view threads `LVMVCALC`, `LVMVCLC2`, `LVNTFY`, `LVREG`, `LVREG2` and `LVREG3` wait for their own pool in photo mode. In video mode they wait for a message of the queues `BACKELCV`, `BACKELCG` and `BACKELPL`. So the table shows the mode change in the threads.

**Limit.** The emulator has no freeze. So the emulator cannot show which thread blocks at the freeze. A read of the frozen camera with this mode can show it. The mode was not run on a camera.

**Next.** One camera session in one connection. It reads the stock photo mode, the stock video mode and the frozen video mode. The comparison of the 2 video reads is the result.

## 11. Emulator: with the hooks and a pause, the start of the live view after the menu fails (2026-12-05, 13:38 to 14:40 UTC)

This section updates the limit of section 10.10. The emulator shows a stop with the hooks at the start of the video live view after the menu. The stop comes only when the tool pauses for a dump at each phase. Full numbers: `notes/sessions/2026-12-05-task-table-read-mode.md`, Part 8. For the owner: `docs/camera-step3-ram-injector.md`, section 9.15.

**Runs.** The line of the camera: hooks on the deferred chain (active from the visible UI in photo mode), selector 3:2, video menu, video live view. `--stop-after liveview`. Stock firmware with the same flow for the comparison.

| Configuration | Runs that reached the start after the menu | Result |
|---|---|---|
| Hooks, no pause (TH8 runs 03 and 04, and 12 earlier runs) | 14 | 14 stream |
| Hooks, a dump at each phase (TH7 run 01, TH8 run 02, LV4, LV3) | 4 | 3 stops, 1 stream |
| Stock, a thread dump at each phase (TH9 run 01, and the b5 runs TH3, TH4, TH5 run 02) | 4 | 4 stream. TH9 run 03 stopped in the navigation of the menu |
| Hooks inactive up to the live view, a dump at each phase (TH9 run 02) | 0 (it stopped in the navigation of the menu) | No result |

**The stop.** TH7 run 01 and TH8 run 02 have identical thread tables (0 threads of 305 differ). The comparison is with stock firmware in the same flow with the same pauses (TH9 run 01).

- In the menu (`menu_configured`): stock and hooks are the same. 1 thread of 304 differs (`EXPRTSND`).
- Stock, when the menu closes: 15 threads change. Hooks, when the menu closes: 2 threads change.

| Thread | Stock: menu closed, live view runs | Hooks: menu closed, stop |
|---|---|---|
| `APPMENU` | `GuiWcEv1`, then `GuiMeEv1` | The same change |
| `APPLV` | `GuiLvEv1`, then `GuiWcEv1` (it has the window) | Stays on `GuiLvEv1` (no start event) |
| `APPIDLE` | Stays on `GuiIdEv1` | `GuiIdEv1`, then `GuiWcEv1` (it has the window) |
| `CAPTG`, `FRONTEND` | Idle position, then `CSENEV01` and `FRNTEEVT` | Stay in the idle position |
| `IMPFRCTL`, `IMPMIPU1`, `IMPRSZ1`, `PPCMAIN`, `VMAP` | Own pool (`WPOOL`), then a receive (`WRECVT`) | Stay `WPOOL` |
| `LVMVCALC` | Own pool, then `BACKELCV` | Stays `WPOOL` |
| `LVNTFY`, `LVMVCLC2`, `LVREG2`, `LVREG3` | Own pool, then `BACKELPL` | Stay `WPOOL` |
| `LVREG` | Own pool, then `BACKELCF` | Stays `WPOOL` |

So with the hooks the menu closes, but the live view does not start. The pipeline threads stay in their position of the menu.

- In the stop, the first press of the MENU key did not close the menu for 33 to 52 seconds (`exit_poll_trace` of the receipts). A half press of the shutter, the fallback of the tool, closed it. Then no new frame in 150 seconds. The display engine `0x150C` is idle. `app_state` 8, `shutter_block_mask` `0x2`, `ui_key_locked` 1. Stock: `app_state` 4, `shutter_block_mask` `0x0`, `ui_key_locked` 0.
- Hook counters at the stop: `t5` 5, `cc` 14, `plan` 16, `ce` 26. A complete start of the live view calls `t5` 3, `cc` 22, `plan` 22, `ce` 35 (section 9.1 and TH8 run 03).
- `app_state` 8 with `shutter_block_mask` `0x2` was seen only in these 2 stops. One passing run shows `app_state` 3 with `shutter_block_mask` `0x2` at the snapshot `liveview_streaming` (`ia5c2/r02`). So I read state 3 as "the live view starts" and state 8 as "the start failed". That was not proved. Correction at 15:10 UTC (see "Facts about the application state machine" below): state 3 is a state that the application enters from state 4. So "state 3 = the live view starts" is improbable. "State 8 = the start failed" stays a guess.

**Reading (not proved).** With the hooks, the start of the video live view after the menu failed in the emulator. The pauses of the tool make it fail (3 of 4). Without a pause it passes (14 of 14). Stock firmware passes with the pauses. The camera froze after a normal close of the menu. So the stop of the emulator and the freeze of the camera can have one cause: a start of the 3:2 live view that does not complete. In the emulator an extra trigger (the pause) is necessary for it. The emulator has no model of the sensor, the image processor, or the encoder. So the trigger of the camera can be a part that the emulator does not model.

**Facts about the kernel that the reading needed.** From the pseudocode (Ghidra) and the disassembly. Evidence: `runs/ghidra/out_k1all/` (local, not in git).

- Resume address of a thread (`+0x30` of its control block): `0x401898CC` means that the thread blocked itself (function `0x40189840`). `0x40189C18` means that an interrupt preempted the thread (exit of the interrupt at `0x40189B54`).
- A thread that runs has the state `READY`, the flag "running", and its control block as word 0 of a CPU struct. `0xA058F1DE8` is the table of the 4 pointers to the CPU structs.
- Idle loop `0x40189A20`. An idle CPU has the program counter `0x40189A94` (after the `wfi`). The loop reads the next thread from `+0x08` of the CPU struct and the flag "reschedule" from `+0x10`.
- The scheduler `0x4018297C` does not run on an idle CPU. It moves the first thread of a `READY` list to the word for the next thread (`0x4018498C`) under the lock `0xA05AECBB0`.

**Facts about the application state machine (static, 14:50 to 15:10 UTC).** Ghidra and the disassembler on the image. Evidence: `runs/ghidra/out_app*/` (local, not in git). Full list: `notes/sessions/2026-12-05-task-table-read-mode.md`, Part 8.

- `app_state` is `app->state` at `+0x2D0` of the application object `0xA0282F9A8`. One function, `0x40F6B838(app, new, a, b)`, makes a transition. It takes the object of the new state from the table `0x42BC0108` (9 objects in RAM, state 4 is the video actor) and calls the function at `object + 8`.
- Call sites with `bl` and `b`: state 0 at the start of the application (`0x40F6B66C`). Event dispatcher `0x40F6C2F0(app, event 1 to 15, a, b)`: event 5, 13 and 14 lead to state 8. Event 9 returns to `app->previous`. Event 10 with `a` = 2 leads to state 6 (from state 7) or state 2. Event 10 with `a` = 3 leads to state 3 (from state 4) or state 5. Event 15 leads to state 3.
- So `app_state` 8 in the stop means that the application got event 5, 13 or 14. What the function of state 8 does is not known. I did not find the code that sets the 9 function pointers. A read of 9 times 16 bytes in the emulator gives them.
- I did not search for a direct write to `app + 0x2D0`. No call site with a constant sets state 1, 4 or 7, but stock firmware shows `app_state` 4.

**A second result, not for the camera.** A chain from the start of the boot stops the firmware before the visible UI (TH6 and TH7 run 02, 2 of 2). No hook has run there. The stop comes from the start procedure of the emulator tool. Every run of a UI flow with the plan uses the deferred chain.

**Correction of my first reading (14:00 UTC).** I wrote "the emulator shows the freeze of the camera", because the stop came at the same point of the flow. I had not read `exit_poll_trace` of the receipts. That field shows the ignored first press of the MENU key. TH8 then showed that the stop needs a pause. The corrected reading is above.

**TH10: the healthy live view.** A thread table only at `liveview_streaming`, so no pause before the live view (`--thread-dump-phases liveview_streaming`). Hooks (run 01) and stock firmware (run 02) both stream. The 2 tables differ in 7 threads of 305, all at a wait point of a moment. So the running live view with the hooks has the structure of the stock live view. The 2 tables are the reference for step 5 of the camera session (`build/zr-qemu/runs/th10/`).

**Next.**

1. The cause of the failed start. Method: read the 9 function pointers of the state objects in the emulator. Then Ghidra on the function of state 8 (the application got event 5, 13 or 14), and on the code that sends to `GuiLvEv1`.
2. Steps 5 and 6 of the camera session. Done on 2026-12-05 at 17:42 UTC, see section 12. No table came: the trigger in video mode stopped the camera, and its USB service was dead. The comparison below is void: that table is also the table of a healthy camera (section 12, fact 6).

## 12. Camera session of 17:29 to 17:44 UTC: the trigger in video mode stops the camera, and the thread table shows neither the mode nor a failed start (2026-12-05)

Full text with the times and the words of the owner: `notes/sessions/2026-12-05-task-table-read-mode.md`, Part 9. Camera package: `docs/camera-step3-ram-injector.md`, section 9.16.

**What ran.** One cable connection. On the approval of the owner ("approve all dude stop aksing me step by step just debug". My reading: all steps of that session): the stock video thread read (pass, 2,252 reads), `inert` (pass, 1,626 write packets), `trigger` (pass, 2 write packets, 9 B), then the read `hooks-video`.

**Facts.**

1. The trigger passed at 17:42:24 UTC. The camera was in video mode with the live view on. No command came from the tool until 17:42:36. The first command of the next read got no answer (timeout at 17:42:41). A second tool run at 17:44:13 got no answer again (it took no bulk-out packet). The owner: "ah its frozen btw". A power off and on cleared all ("ok done restarted everything wrtking").
2. So in video mode the active hooks stop the camera in 12 to 17 seconds, with no menu action. In the first session the trigger came in photo mode. The camera stayed alive through the switch to video mode, and it stopped at the exit of the menu (section 3).
3. In this stop the USB service of the camera was dead. In the stop of the first session the camera answered reads. So no thread table exists of the hooks live view or of this stop.
4. `inert` in video mode passed. 6 seconds later the 256 precondition reads of `trigger` passed.
5. The stock video thread table of the camera equals the stock photo table: 3 captures, 0 of 306 threads differ in state or wait object. The owner confirmed the mode `video` twice. So the thread table does not show the mode, or the dial was on photo each time. I cannot exclude that.
6. That table has `APPLV` on `GuiLvEv1`, `APPIDLE` on `GuiWcEv1`, `APPMENU` on `GuiMeEv1`, and the 11 pipeline threads `WPOOL` on their own pool. Against the emulator stop of section 11 (TH7 run 01), 6 threads of 305 differ, all at a wait point of a moment. **So the "fingerprint" of section 11 is void.** That table is the table of a healthy camera at rest. The thread table cannot show the failed start of section 11.
7. The emulator after a menu cycle in stock video mode (TH10 run 02) has 14 pipeline threads on `WRECVT` (`BACKELPL`, `BACKELCF`, `BACKELCV`, `CVLVPEF0`, `FRNTEEVT`). The camera at rest has them on their own pool. The camera differs from that emulator table in 21 threads of 305, and from the emulator at boot in photo mode (TH5 run 01) in 9. No camera table after a menu cycle exists.

**Reading (not proved).** The hooks, active in a running video live view, stop the camera in seconds. No restart of the live view is necessary for that. In the first session the stop came at a restart of the video live view (the exit of the menu). These can be 2 different failures, or one failure that a restart and the running pipeline both cause. The emulator has no model of the sensor, the image processor, or the encoder. It streamed with the hooks in 14 of 14 runs without a pause. So the part that stops is probably a part that the emulator does not model.

**Next.**

1. A table of the stopped camera. A read must come in the first seconds after the trigger: release the read step before the trigger, so that the tool reads at once.
2. The path of the first session with a read at each point (trigger in photo mode, switch to video, menu open, menu close). The first stop left the USB alive.
3. A plan with one hook group at a time (a bisect), to find the function that stops the camera.
4. A camera table after a menu cycle in stock video mode.

## 13. Emulator TH11: the hooks run continuously in the running video live view, and the emulator has no fault (2026-12-05, 18:10 to 18:16 UTC)

Full text: `notes/sessions/2026-12-05-task-table-read-mode.md`, Part 10. New option of `tools/zr_video_record.py`: `--hold-after-liveview SECONDS`.

| Moment (counters of the control block) | `t5` | `cc` | `plan` | `ce` |
|---|---|---|---|---|
| Photo mode, hooks active from the start (TH10 run 01, up to `after_selector57_settle`) | 0 | 0 | 0 | 0 |
| Video mode after the selector switch (TH10 run 01) | 0 | 0 | 0 | 0 |
| In the menu (TH10 run 01) | 1 | 0 | 0 | 0 |
| Start of the live view after the menu (TH10 run 01) | 3 | 18 | 22 | 34 |
| Running video live view, 17.6 s virtual, hooks enabled late (TH11 run 01) | 0 | 1,440 | 1,502 | 2,235 |

1. The firmware calls the hooks only in video mode, and there in 2 cases. Case A: the start of the live view after a menu. Case B: the running live view, with about 300 calls per second (`cc` 82, `plan` 85, `ce` 127 per virtual second).
2. In case B the emulator streams on: 234 video frames in 17.6 s with the hooks, 210 in 15.9 s with stock firmware. No fault. The thread tables of the 2 runs differ in 2 threads of 305.
3. The 2 stops of the camera match the 2 cases: at the exit of the menu (case A, first session) and 12 to 17 s after the trigger in video mode (case B, session 1738). The same calls cause no fault in the emulator. So the stop is in a part that the emulator does not model: the hardware or its drivers. That is a reading, not proved.

**Next.** (1) Static look at the callers of `cc`, `plan` and `ce`: which caller brings the 3:2 values to the hardware? (2) A bisect on the camera with one hook group at a time needs a mask in the control block or subset plans. (3) The camera session with a thread read at each point.

## 14. Camera session of 18:33 to 18:35 UTC: with the hooks active, the switch to video mode stops the camera (2026-12-05)

Full text: `notes/sessions/2026-12-05-task-table-read-mode.md`, Part 11. Camera package: `docs/camera-step3-ram-injector.md`, section 9.17.

**What ran (on the blanket approval of the owner).** Photo mode, one connection: the stock photo thread read (pass), `inert` (pass), `trigger` (pass at 18:33:37 UTC), the thread read 4 seconds after the trigger (pass). Then the owner switched to video mode. The next read got no answer (18:34:58 UTC). A second tool run got no bulk-out (18:35:38 UTC). The owner: the video live view showed after the switch, before the freeze.

**Facts.**

1. The trigger in photo mode is harmless in the first seconds. The thread table with the hooks active in photo mode equals the stock table (0 to 1 of 306 threads differ).
2. With the hooks active, the switch to video mode stopped the camera. The USB service was dead. The stop came between the switch and 18:34:53 UTC (a round trip of about 70 seconds).
3. The path of the first session (stop only at the exit of the menu) did not reproduce. No thread table of video mode with the hooks, of the menu, or of the stop exists.

**Reading (not proved).** The stop is case B of section 13: the running video live view with the hooks. In the first session the owner maybe opened the menu within a few seconds. In the menu the hooks do not run. Then the exit of the menu restarted the live view (case A). So both cases stop the camera.

**Next.** (1) A bisect on the camera with one hook group at a time: a mask in the control block or subset plans. (2) Or a step in the session tool that reads when a RAM word changes, for a table in the first seconds of video mode.

The emulator has no model of the sensor, the image processor, or the encoder. A pass proves the software path only.

## 15. The hook mask: one gate bit for each hook site (2026-12-05, 18:47 to 20:22 UTC)

Full text: `notes/sessions/2026-12-05-task-table-read-mode.md`, Part 12. Camera package: `docs/camera-step3-ram-injector.md`, section 9.18.

**Why.** The control block had one gate for all 13 hook sites (`safe_mode`). The camera stops in video mode with all sites (sections 12 and 14), and the emulator has no fault (section 13). A bisect on the camera needs a subset of the sites in each session.

**What was built.** The word `hook_enable` at `OG_CTRL + 0x44`. Bit n = 1 lets hook site n act. Bit n = 0 gives the stock result at that site (the path of `safe_mode`, for that site only). The bit of a site is its index in `HOOK_SPECS` of `tools/zr_opengate_patch.py` (0 `t5`; 1, 2, 3 the three Cluster C sites; 4 `inner`; 5 `plan`; 6 `ce`; 7 `cd`; 8 `nrmt`; 9 `crop`; 10 `nctg`; 11 `proxy_main`; 12 `cap`). A group is one hit counter. The plan builder takes a mask (`--hook-mask "cc,plan,ce"`). The mask is the last word of the P6 control block write. So each mask is its own plan hash, and the padding passes bring the word to memory before the trigger. A write of the word at run time is not built. That the cores which run the hooks see such a write is not proved on the camera.

### 15.1 Emulator TH12: the mask in a running video live view (19:18 to 19:31 UTC)

The flow of section 13: the hooks inert to the phase `liveview_streaming`, then 30 host seconds on. One plan per line.

| Line | Mask | Hit counters at `liveview_held` | Calls per virtual second | Video frames in the hold | Fault |
|---|---|---|---|---|---|
| r01 | `cc` | `cc` 1,378 | 81 | 225 | none |
| r02 | `plan,ce` | `plan` 1,436, `ce` 2,137 | 85, 126 | 225 | none |
| r03 | `all` | `cc` 1,373, `plan` 1,436, `ce` 2,136 | 82, 85, 127 | 223 | none |
| r04 | `none` | none | 0 | 235 | none |

**Facts.**

1. The mask selects the sites. With `cc` only `cc` counts. With `plan,ce` only those two count. With `none` no counter moves.
2. Each subset alone runs in the running video live view. The rates are the rates of section 13 with all sites.
3. `none` (the hook pages are live, no site acts) is the stock flow. The live view streams.
4. Before the late enable all counters are 0, also for the sites of the mask. The `safe_mode` gate comes before the site gate.

The emulator has no model of the sensor, the image processor, or the encoder. A pass proves the software path only.

### 15.2 Emulator TH13: the mask against the stop after the menu (19:32 to 19:49 UTC)

The line of section 11 (LV4, TH7 run 01, TH8 run 02): hooks active from the visible UI, selector 3:2, video menu, video live view, a thread dump at each phase. That pause is the condition of the 3 stops with all sites. One plan per line. Run list: `runs/th13.runlist`. Receipts: `build/zr-qemu/runs/th13/`.

| Line | Mask | Result | Hit counters at the end | `WPOOL` / `WRECVT` threads |
|---|---|---|---|---|
| r01 | `t5` | No result. The tool stopped in the menu: "Failed reaching Tab 1" | none | 121 / 164 at the error |
| r02 | `cc` | **Stop.** "Video liveview did not start streaming within 150s" | `cc` 14 | 121 / 164 at the timeout |
| r03 | `plan,ce` | The live view streams | `plan` 28, `ce` 43 | 110 / 175 at `liveview_streaming` |
| r04 | `none` | The live view streams | none | 106 / 178 at `liveview_streaming` |

**Facts.**

1. With Cluster C alone (the 3 sites) the start of the video live view after the menu fails. The error and the `cc` count are those of the 3 stops with all sites: "Video liveview did not start streaming within 150s" and `cc` 14 (all sites: `t5` 5, `cc` 14, `plan` 16, `ce` 26).
2. With `plan,ce` alone the live view starts and streams (`plan` 28, `ce` 43 at the phase `liveview_streaming`). So the start passes the point of the stop when Cluster C gives the stock values.
3. With `none` the live view streams (the stock flow).
4. In r02 the state counts of the thread table at the stop equal those at `menu_configured`: no thread of the pipeline moved from its pool to the receive wait. In r03 11 threads moved, in r04 14. So in r02 the start did not reach the pipeline.
5. The `t5` line stopped in the navigation of the menu. That stop also comes with stock. So `t5` has no result.
6. One line per mask. The stop with all sites came in 3 of 4 runs. So one streaming line does not prove that its mask is innocent.

**Reading.** Cluster C alone gives the stop of section 11 in the emulator. `plan` and `ce` alone do not. So the start fails after the 14th call of Cluster C, or at the step after it, with 3:2 values from Cluster C. This is the case of the first camera session (the stop at the menu exit). It is not a model of the second case of the camera (the stop in the running live view, sections 12 and 14): in the emulator `cc` runs 81 times per second in the running live view with no fault (section 15.1). The emulator stop also needs the pause of the tool. The emulator has no model of the sensor, the image processor, or the encoder. A pass proves the software path only.

**Correction of 15.2 (TH14, section 15.3).** The stop after the menu in the emulator is not tied to Cluster C and not to the value of a hook. The reading above is void.

### 15.3 Emulator TH14: the stop after the menu is not tied to a hook (19:53 to 20:22 UTC)

The same line as 15.2. Receipts: `build/zr-qemu/runs/th14/`.

| Line | Mask | Result | Hit counters at the end | Engine height |
|---|---|---|---|---|
| r01 | `cc` | **Stop** after the menu | `cc` 14 | 4040 |
| r02 | `plan,ce` | Navigation stop in the menu. No result | none | |
| r03 | `cluster_c_select` | **Stop** after the menu | none: all 11 counters are 0 | 3432 |
| r04 | `cluster_c_374` | Navigation stop. No result | none | |
| r05 | `cluster_c_fallback` | Navigation stop. No result | none | |
| r06 | `all` | The live view streams, 6064 x 4040 | `t5` 3, `cc` 27, `plan` 34, `ce` 48 | 4040 |
| r07 | `t5` | Navigation stop. No result | none | |
| r08 | `cc` | Navigation stop. No result | none | |

**Facts.**

1. `cc` alone stopped again. Two lines with `cc` reached the start of the live view. Both stopped.
2. `all` streamed. With all sites the stop came in 3 of 5 lines.
3. `cluster_c_select` alone stopped with all 11 hit counters at 0 and the engine at the stock height 3432. No hook changed a value in that line. The end state is that of the `cc` stop.
4. In the emulator stop the firmware stops the live view that it started late, and does not restart it. With `plan,ce` the late start is the same, and the frames flow (session note Part 13).
5. All lines with that flow: stock 0 stops of 2. Hook pages live and no site acts: 1 stop of 2. `cc` 2 of 2. `plan,ce` 0 of 1. `all` 3 of 5. The numbers are small. They do not show that the value of a hook changes the rate of the stop.

**What stays true.** (1) The mask selects the sites. (2) Cluster C alone changes the geometry of the engine to 3:2. `plan` and `ce` alone leave it at 3432. (3) In the emulator `cc` runs 81 times per second in the running live view with no fault.

**Reading.** The emulator cannot find the site that stops the camera. The stop of the camera in the running live view (sections 12 and 14) has no model in the emulator. The stop after the menu in the emulator does not depend on the hooks. The emulator has no model of the sensor, the image processor, or the encoder. A pass proves the software path only.

**Next.** (1) The camera bisect with one group alone in each round (camera package 9.18), with the approval of the owner. (2) A read of the hit counters in a live round of the camera. (3) The navigation stop of the menu cost 5 lines of 8 in TH14. A next emulator session needs more lines for one answer.
