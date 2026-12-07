# Camera Step 3 package: RAM-only open-gate injection (for approval)

- **Date:** 2026-12-05
- **Status:** Session of 2026-12-05 complete. With the approval of the owner, the stages `preconditions`, `probe`, `inert`, `trigger` and `post` all passed on the camera. The test froze the camera at the switch to video mode. A power off cleared the plan. Results and conclusions: section 8. A second session for design F is in progress (section 9). Its read mode is built and tested in the emulator. The session for design F ran on 2026-12-05 (08:03 to 08:31 UTC). Each stage had the approval of the owner. The camera froze on menu exit. The read of the frozen camera is in section 9.9. The power off of the owner (F8) clears the plan. A stock read in video mode (stage A) followed at 09:08 UTC with one connection and no replug (section 9.10). It shows the difference between healthy video mode and the frozen state. **Correction of 2026-12-05 (section 9.11):** the model behind this read mode was wrong. The region holds object tables of the firmware, not the states of threads. So design F gives no result for the cause of the freeze. **Update 2026-12-05, 11:50 UTC (section 9.13):** the session tool keeps the cable for all steps of a session. The plan of the next camera session, with one connection, is there. It was not run on a camera. **Update 2026-12-05, 12:05 UTC (section 9.14): step 1 of the session passed on the camera. The kernel thread table is at the addresses of the emulator, with the same limits and names. Steps 2 to 6 did not run: the owner was away, and the tool stopped by its time limit at 13:02 UTC. The camera stayed on USB for 60 minutes with the cable claimed. A new session for steps 2 to 6 needs the owner. **Update 2026-12-05, 14:40 UTC (section 9.15):** emulator runs with the hooks while the owner was away. With the hooks and a pause of the emulator tool, the start of the video live view after the menu fails (3 of 4 runs). Without a pause it streams (14 of 14). Stock streams with the pause. The camera froze after a normal close of the menu. One cause is possible and is not proved. The plan of the next camera session does not change. Update 2026-12-05, 17:50 UTC: the session for steps 2 to 6 ran (section 9.16). The trigger in video mode stopped the camera in 12 to 17 seconds. No thread table of the hooks or of the stop came. A power off cleared the plan. Update 2026-12-05, 18:40 UTC: a second session for steps 2 to 6 ran in photo mode first (section 9.17). The trigger in photo mode is harmless. The switch to video mode with the hooks active stopped the camera, with the USB service dead. No thread table of the stop. Update 2026-12-05, 19:40 UTC (section 9.18): the hook mask is built. Each of the 13 hook sites has one gate bit, and each mask is its own plan. The emulator shows that the mask selects the sites in a running video live view (TH12). The stop after the menu in the emulator is not tied to a hook (TH13, TH14). The emulator cannot find the site. The bisect on the camera did not run. It waits for the approval of the owner. Update 2026-12-05, 20:33 UTC (section 9.18): the session tool has a read step for the hook counters (`counters:LABEL`). 386 tests pass. Update 2026-12-06, 01:10 UTC (section 9.18): the bisect ran on the camera with the approval of the owner. The control `none` is alive. `cc` alone and `plan,ce` alone each stop the camera in the running video live view. Section 9.19 has the rounds with the trigger in photo mode (case A). The owner approved them. Update 2026-12-06, 01:55 UTC (sections 9.19 and 9.20): with all 13 hooks active before the video live view starts, the owner saw a taller live view, then the camera froze. In the running video live view, `t5` alone is safe, the 7 recording hooks do not run, and `cluster_c_374` alone or `cluster_c_fallback` alone stops the camera within 1 second. `cc` stops in N-RAW in the same way as in R3D NE.
- **Update 2026-12-05:** the probe is built (section 2.1). Its address changed from the free RAM block `0xA07000000` to `0xA065CFF00`, pool page 191. Results on the camera: section 8.
- **Author:** ZCode (executor)
- **Plan:** schema 2, with the hook mask word since the update of 19:10 UTC (section 3.1). Plan of the first session: `16fe19a8a2b874a21476748f350eab79f96a23fa8db95993af38aa88ad753017` (retired, do not run it again). Plan with all 13 sites: `70fffd673c3ff7a5fc46e8e670758e8d52d67bcecfb4df4a176ed3dc55de9baa` (do not run it in video mode, section 9.17). The plans of the bisect: section 9.18.
- **Rule base:** `AGENTS.md` and `safety-rules.md`. A RAM write is a write. Each write stage needs a new, explicit approval of the owner for that stage. A memory read in service mode is also a command and also needs an approval.

The emulator has no model of the sensor, the image processor, or the encoder. A pass proves the software path only.

## 1. What this step does

The sender `tools/zr_usb_send_plan.py` puts the open-gate plan into the RAM of the camera over the USB service write command `F033`. The plan changes RAM only. It does not write Flash, NVM or the settings region. A power off clears the complete plan.

Nobody tested `F033` on the ZR before 2026-12-05. The wire form was on paper (`docs/service-dispatcher.md`). The stage `probe` was the first test of `F033` on a ZR. It passed (section 8).

## 2. Stages

Each stage is one command. Each command opens and closes its own service session. The owner approves each stage on its own.

| Stage | Sends to the camera | Count | Approval that it needs |
|---|---|---|---|
| `preconditions` | Identify, then 5 reads (`F032`) | 5 reads | Approval for these reads |
| `probe` | The 5 preconditions, then the original 4 bytes, a 4-byte pattern, its read-back, the original 4 bytes back, their read-back | 8 reads, 2 writes (8 B) | "approve ram write probe" for the plan hash |
| `inert` | The 5 preconditions, then P0 to P6 and the 8 padding passes with a read-back for each write, then reads of all 27 inert spans | 1,626 writes (1,659,760 B), 513 reads | "approve ram write inert" for the plan hash |
| `trigger` | 256 reads of the inert state, then P7, a read-back, then P8 | 256 reads, 2 writes (9 B) | "approve ram write trigger" for the plan hash |
| `post` | 21 reads: slot, `DONE`, `FAILS`, pool limit, 5 L2 entries, 11 hook pages | 21 reads | Approval for these reads |
| `recover` | Control block to zero, then the stock handler in the slot | 2 writes (76 B), 2 reads | Only in the case of section 5.3 |

The `preconditions` are:

1. The trigger slot `0xA029DE4F8` holds `0x4085A670` (stock).
2. `L1[2]` at `0xA0650C010` is zero.
3. The pool limit at `0xA05AD53B0` is 192 (stock).
4. The reserved pool bits at `0xA05AD53C4` are zero (stock).
5. The control block magic at `0xA065CF000` is absent.

### 2.1 The probe

**Address:** `0xA065CFF00`. This is pool page 191 (`0xA065CF000`) at offset `0xF00`. **Length:** 4 bytes. **Pattern:** the 4 bytes `PROB` (`50 52 4F 42`).

Why this address:

- Step 1 on the camera (2026-11-30) showed page 191 as a page of 4 KiB with EL1 read and write permission, not allocated by the page-table pool of the firmware. The firmware used pool pages 0 to 16. It allocates from page 0 up, so it does not reach page 191 soon.
- The page has the same page type as the pages of the plan (pages 128 to 190). Thus the probe tests the memory class of the plan.
- The plan writes only the first 68 bytes of the page (the control block, P6 and `recover`). No stage reads or writes offset `0xF00`.
- The 4 bytes sit on one 64-byte cache line.
- The earlier candidate `0xA07000000` (the free RAM block) is not safe. The plan builder records that the display and capture start-up of the firmware allocate buffers from `0xA07000000` up. A write there can hit a live buffer.

Why the original bytes go back: the probe reads the 4 bytes before the write. After the test it writes these 4 bytes back. The report prints no memory content. It prints hash values and comparison results.

Order of the stage:

1. The 5 preconditions. The camera must be in the stock state. An armed trigger slot would fire the plan on the first write.
2. Read the original 4 bytes. The stage stops when they already equal the pattern.
3. Write `PROB` with `F033`.
4. Read back. The bytes must be `PROB`. When they are not, the stage stops and sends no restore.
5. Write the original 4 bytes back with `F033`.
6. Read back. The bytes must be the original 4 bytes.

A pass shows: the camera accepts `0x94FE` with `0xF033`. The reply has the form of the analysis. 4 bytes reach the address for the core that answers the service commands. A second write reaches the same address. The camera stays alive through 2 writes.

A pass does not show: that the other cores see the bytes (cache behavior). That longer writes work. That a write to `mmu_ctx` or to the trigger slot works. The trigger.

The write command has the same 32-byte form as the read command that works on this camera. Two bytes differ: the opcode (`0x94FF` to `0x94FE`) and the subcommand (`0xF032` to `0xF033`). The data container holds the 4 bytes.

## 3. Commands

Run all commands from the repository root. The camera must be on, with the USB cable at the Mac. Each command opens and closes the service mode by itself.

On macOS, the photo-import agent of the system takes the camera. Do the procedure in `docs/zr-service-mode-read-procedure.md`, section 3, item 4. In short: pull the cable out, keep the agent away for the session, start the sender with `--wait-for-camera SECONDS`, then plug the cable in. The sender option `--product-id 0x0458` selects the camera.

The agent comes back again and again. After each stage of this tool, a new instance of the agent opens a session on the camera within about 10 seconds. That session stays open. The next stage then gets the answer `0x201E` at its session request and stops (measured 2026-12-05, 03:23 UTC). Thus each stage needs a fresh cable connection on macOS. For each stage after the first:

1. Start the command with `--wait-for-replug --wait-for-camera 1800` in place of `--wait-for-camera`. The tool then polls the bus until the camera is absent. It sends nothing and claims nothing while it waits.
2. Pull the cable out of the camera. Put it in again.
3. The tool claims the camera and runs the stage.

### 3.1 Before the session (no camera)

```bash
.venv/bin/python -m pytest -q -c pyproject.toml tests
```

Expected: all tests pass.

```bash
.venv/bin/python tools/zr_ram_injector.py \
  --receipt runs/usb/2026-11-30-step1-mmu-verify.json \
  --bundle build/og-bundle/patch_bundle.json \
  --firmware payloads/official-2.00/eg2210_0200i0.b \
  --build-stub build/ram-injector/og_remap_stub.bin \
  --out-dir build/ram-injector
```

Expected: `plan_sha256` is `16fe19a8a2b874a21476748f350eab79f96a23fa8db95993af38aa88ad753017`.

**Update of 2026-12-05, 19:10 UTC.** The hook sources have the site gate word of section 9.18 since that time. The same command now gives `70fffd673c3ff7a5fc46e8e670758e8d52d67bcecfb4df4a176ed3dc55de9baa` (all 13 hook sites on). Plan `16fe...017` is the plan from before that word. Do not run it again (section 9.17).

```bash
.venv/bin/python tools/zr_usb_send_plan.py --plan-dir build/ram-injector --stage all
```

This is a dry-run. It sends nothing. Check `camera_commands_sent: 0`. The dry-run lists 6 stages. The stage `probe` shows 2 write packets of 4 bytes to `0xa065cff00`.

### 3.2 Live stages (each needs its approval before it runs)

```bash
# 1. Reads only
.venv/bin/python tools/zr_usb_send_plan.py --plan-dir build/ram-injector --live \
  --approve-plan-sha256 16fe19a8a2b874a21476748f350eab79f96a23fa8db95993af38aa88ad753017 \
  --stage preconditions

# 2. The first F033 write on a ZR: the probe (4 bytes, then the original 4 bytes back)
.venv/bin/python tools/zr_usb_send_plan.py --plan-dir build/ram-injector --live \
  --approve-plan-sha256 16fe19a8a2b874a21476748f350eab79f96a23fa8db95993af38aa88ad753017 \
  --stage probe \
  --approve-ram-write "approve ram write probe 16fe19a8a2b874a21476748f350eab79f96a23fa8db95993af38aa88ad753017"

# 3. The inert plan
.venv/bin/python tools/zr_usb_send_plan.py --plan-dir build/ram-injector --live \
  --approve-plan-sha256 16fe19a8a2b874a21476748f350eab79f96a23fa8db95993af38aa88ad753017 \
  --stage inert \
  --approve-ram-write "approve ram write inert 16fe19a8a2b874a21476748f350eab79f96a23fa8db95993af38aa88ad753017"

# 4. Trigger and arming write
.venv/bin/python tools/zr_usb_send_plan.py --plan-dir build/ram-injector --live \
  --approve-plan-sha256 16fe19a8a2b874a21476748f350eab79f96a23fa8db95993af38aa88ad753017 \
  --stage trigger \
  --approve-ram-write "approve ram write trigger 16fe19a8a2b874a21476748f350eab79f96a23fa8db95993af38aa88ad753017"

# 5. Reads only: the result
.venv/bin/python tools/zr_usb_send_plan.py --plan-dir build/ram-injector --live \
  --approve-plan-sha256 16fe19a8a2b874a21476748f350eab79f96a23fa8db95993af38aa88ad753017 \
  --stage post
```

The tool prints one JSON report. It prints no memory content. Exit code 0 is a pass. Exit code 1 is a failed check or a refused reply. Exit code 2 is a refusal before the first command.

## 4. Procedure

1. Charge the battery or use the AC adapter.
2. Set the standby timer to its maximum value. The camera must not sleep in the session.
3. Camera on, in the photo mode. USB cable to the Mac. Each command enters the service mode by itself. Do not open the Firmware update menu. Do not select "Update (from memory card)".
4. Run stage `preconditions`. Stop when one read does not match.
5. Wait for the approval of the owner. Run stage `probe`.
6. Read the report. Continue only with `"result": "pass"`, `write_packets_sent: 2` and `probe.pattern_may_be_in_ram: false`. For each other report, see section 5.7.
7. Wait for the approval of the owner. Start the command of stage `inert` with `--wait-for-replug --wait-for-camera 1800` (section 3). Pull the cable out and put it in again. The tool reads the 5 stock-state values again. Then it sends the writes.
8. Read the report. Continue only with `"result": "pass"`, `write_packets_sent: 1626` and `pre_padding_wait_done: true`.
9. Wait for the approval of the owner. Run stage `trigger` as in item 7. The plan stays in the RAM of the camera during the cable replug. The stage reads the complete inert state first.
10. Run stage `post` as in item 7.
11. Success is: `post` passes. That means `DONE` is set, `FAILS` is 0, the slot is stock, the pool limit is 128 and every hook page maps its staging page.
12. Test: select the movie frame size 6K (`6060x3410`), 30p or below, with file type N-RAW or R3D (NE). Record one short clip. (Inference: the open gate is then active.) The owner decides if this test is made.
13. Power the camera off at the end. The plan then disappears.

The inert stage has 1,626 write commands and 513 read commands. My estimate of its duration is 1 to 3 minutes. That is an estimate, not a measurement. The camera must stay on for that time, with the cable in.

## 5. Stop rules

### 5.1 A read fails, or the camera gives an unexpected reply

The tool stops the stage. It sends no more writes. Do not send another command. Power the camera off. Save the JSON report.

### 5.2 Failure in `inert`

The trigger slot is still stock. The plan is in RAM, but nothing points to it. Power the camera off. Do not continue with `trigger`.

### 5.3 `post` shows `DONE` set and `FAILS` above 0

Some hook pages are live, some are stock. Two ways:

- Power the camera off. This is the simple way.
- Run `recover` with the approval of the owner. `recover` zeros the control block first. From that write on, every hook takes the stock path. Then it puts the stock handler back into the slot.

```bash
.venv/bin/python tools/zr_usb_send_plan.py --plan-dir build/ram-injector --live \
  --approve-plan-sha256 16fe19a8a2b874a21476748f350eab79f96a23fa8db95993af38aa88ad753017 \
  --stage recover \
  --approve-ram-write "approve ram write recover 16fe19a8a2b874a21476748f350eab79f96a23fa8db95993af38aa88ad753017"
```

### 5.4 Failure in `trigger` after P7

The camera is armed: the next `F033` write (`0x94FE`) fires the plan. A read (`0x94FF`) does not fire it. Do not send another write stage. The `trigger` stage refuses to run again, because it reads the slot first. Two ways:

- Power the camera off. This is the simple way.
- Run `recover` with the approval of the owner. Its first write fires the plan. Its two writes then make every hook inert and put the stock handler back.

### 5.5 The camera hangs or shows an error

Power the camera off. Start it again. A RAM-only change does not survive a power cycle. Tell ZCode the report and what the camera showed.

### 5.6 The camera does not react to keys after the trigger

Send no command. Power the camera off. Start it again. Tell ZCode at which step the camera stopped to react.

### 5.7 The probe does not pass

Send no other write stage. Power the camera off. Tell ZCode the report. The cases:

- The camera refused the write. The report says `refused the write (0x201D)`, or it shows another reply code. Then `F033` does not work on this camera in this state. The plan cannot go into the camera over USB.
- The report says `the pattern did not land`. The camera answered OK, but the 4 bytes did not change. The tool sent no restore.
- The report says `unknown reply params`. The write packet went out. The reply had a different form than the analysis.
- `probe.pattern_may_be_in_ram` is `true`. The 4 bytes `PROB` stay at `0xA065CFF00` until the power off. No firmware structure reads this span.
- The report says `the bytes already equal the pattern`. A probe run before put the pattern there. Power the camera off and on before a new probe.

## 6. Decisions for the owner

1. Approve the 5 precondition reads. (Approved and passed on 2026-12-05.)
2. Approve the `inert` stage. This is the first big `F033` write on a ZR.
3. Approve the `trigger` stage.
4. Approve the 21 `post` reads.
5. Approve a test clip, or stop after `post`.
6. Approve the probe write (section 2.1), before item 2. (Approved and passed on 2026-12-05, 03:31:28 UTC.) It was the first `F033` on a ZR: 4 bytes to `0xA065CFF00`, then the original 4 bytes back. The address is not the free RAM block `0xA07000000` of the first version of this document (section 2.1).

My recommendation: the probe is done. The next step is the `inert` stage (item 2).

## 7. What the emulator proved and what not

Proved (`docs/ram-injector-review-20261205.md`, section 5):

- The plan applies, the stub chains, the remap is correct, the open-gate clip has the size `6048x4032`.
- The safe-mode plan gives the stock geometry.
- A zeroed control block gives the stock geometry, with no fault.

Not proved:

- USB delivery of the complete `inert` stage on a ZR: 1,626 packets of up to 1,024 bytes. The probe proved one span of 4 bytes in one pool page (section 8). The emulator cannot help here: it puts the plan into memory with QTest and GDB writes, not over USB.
- Cache behavior on the real SoC.
- The sensor, the image processor and the encoder with a 3:2 movie frame.
- Why the menu navigation of the emulator harness stops with the final tools for the safe-mode line and the padding line (`docs/ram-injector-review-20261205.md` section 5). Both lines passed with the tools before.

## 8. Results on the camera (2026-12-05)

Camera: Nikon `ZR`, `V2.00`, USB product ID `0x0458`. Each line had the approval of the owner. The reports are in `runs/usb/` (local only).

| Time (UTC) | Stage | Result |
|---|---|---|
| 03:20:41 | `preconditions` | Pass. 5 reads, 0 writes. All 5 values are stock. Both session closes were acknowledged. |
| 03:23:30 | `probe`, attempt 1 | Stop at the session request. The camera answered `0x201E`: a session of the macOS photo agent was open. 0 reads, 0 writes. |
| 03:31:28 | `probe`, attempt 2, after a cable replug | **Pass.** The original 4 bytes at `0xA065CFF00` were `FF FF FF FF`. The pattern `PROB` landed. The original 4 bytes went back. 8 reads, 2 writes of 4 bytes. Both session closes were acknowledged. |
| 03:38:01 | `inert`, after a cable replug | **Pass.** 1,626 write packets (1,659,760 B), 513 reads, 2,139 steps. Every read-back was equal to the plan bytes. The 5 stock-state values were correct before the first write. Both session closes were acknowledged. The stage took under 30 seconds with the cable wait. The plan is in the RAM of the camera, dormant. |
| 03:41:37 | `trigger`, attempt 1, no cable replug | Stop before the first command. The USB write timed out (5 seconds). 0 reads, 0 writes. The camera stayed on the bus and showed the normal shooting screen. Inference: a short-lived instance of the macOS agent began an exchange with the camera and died in the middle. |
| 03:44:35 | `trigger`, attempt 2, after a cable replug | **Pass.** 256 reads first: the plan was complete and the trigger slot was stock. Then 2 writes (9 B): the trigger slot, then the arming write. The camera answered the arming write in the form of the analysis. Both session closes were acknowledged. Thus the stub ran and handed control back to the stock handler. |
| 04:15:40 | `post`, after a cable replug | **Pass.** 21 reads, 0 writes. `DONE` is set, `FAILS` is 0, the trigger slot is stock, the pool limit is 128, the 5 code blocks of 2 MiB are split into tables, and all 11 hook pages map their staging pages. Both session closes were acknowledged. **The open-gate plan is live and complete on the camera.** |
| about 04:19 | Test, step 2 of section 4: the owner turns the mode dial to video | **Freeze.** Black screen. The camera did not react. No menu change, no recording. ZCode sent no command. |
| 04:22:46 | Diagnostic read: 68 B at `0xA065CF000` (the control block), 1 read, with the choice of the owner | The frozen camera answered the complete sequence in 0.4 s. The hook counters are not zero: `t5` 38, `cc` 17, `plan` 86, `ce` 280. The counters of the recording path are 0 (`inner`, `cd`, `nrmt`, `crop`, `nctg`, `proxy_main`, `cap`). `DONE` is set, `CALLS` 1, `FAILS` 0. |
| about 04:25 | The owner powers the camera off (battery out) and on | The camera starts and works. The report of the owner: "everything is working". The plan is gone, as expected for a RAM-only change. |

### 8.1 Conclusions of the session

Proved on the owner's camera (C 2.00), each step with the approval of the owner:

1. `F033` works on the ZR over USB: the probe and all 1,626 packets of the plan.
2. The one-shot stub ran on the real SoC. The remap is complete: 11 of 11 hook pages, `FAILS` 0. The stock handler went back into the trigger slot.
3. The hooks execute on the real camera: 441 counted calls of 4 hooks during the switch to video mode.
4. A power off clears everything. The camera works as stock after the power cycle.

Not reached: a 3:2 clip. The camera froze at the switch to video mode, before any recording.

Cause (inference with strong evidence): the 4 hooks `t5`, `cc`, `plan` and `ce` change the frame size values for every caller. The video live view is a caller. It received the 3:2 values and the camera froze. The live view is not adapted to 3:2. This is the known gap of section 8 of the review (z63patch has 48 records for AF area, zoom, display and live view). The emulator has no real live view, so it could not show this.

Direction of the next work (not built): the hooks must return the stock values in the live view and the 3:2 values only in the record path. That needs an analysis of the callers of these 4 functions and of the state that marks an active recording. Then a build, emulator tests, and a new camera session.

**Update of 2026-12-05, later.** That direction does not work. The emulator test shows it (design L in `docs/liveview-freeze-analysis-20261205.md`, section 9). Hooks that give 3:2 values only from the REC key break a recording. The hooks must be active when the movie live view starts. That is the state that froze the camera. The next step is now the read of the task table (section 9).

One deviation from the stop rules 5.5 and 5.6, with the choice of the owner: one diagnostic read of 68 bytes from the frozen camera. It gave the cause direction. The frozen camera answered normally.

The probe is the first `F033` write on a ZR. It shows: the camera accepts `0x94FE` with `0xF033`. The reply has the form of the analysis. 4 bytes reach the address for the core that reads them back. A second write reaches the same address.

The probe does not show: that the other cores see the bytes (cache behavior). That long packets work. That a write to `mmu_ctx` or to the trigger slot works.

The `inert` stage shows: all 1,626 packets reached their address for the reading core, and every read-back was equal to the plan.

The `trigger` stage shows: the stub ran on the real camera without a crash of the USB service, and the stock handler completed the arming write.

## 9. Session for design F: read of the task tables (plan of 2026-12-05. F1 to F7 are done. Result: section 9.9)

### 9.1 Purpose

The camera froze at the switch to video mode with active hooks (section 8). The emulator cannot show the cause. It has no model of the sensor, the image processor, or the encoder. The frozen camera answered a read of the service mode in 0.4 s. So a read can get data from the frozen camera.

Design F reads the task tables of the firmware from the camera. A saved context shows a saved stack pointer, the address where the code continues, and the return addresses on its stack. The comparison of 2 reads shows which context stopped at the freeze, and where it waits. That address tells which part of the firmware waits for which hardware. Then design D has a target.

### 9.2 The tool

`tools/zr_usb_live.py` has 2 new modes. They are built and tested with a fake camera. 26 tests are new. No camera saw them until now.

- `tasks` reads the task tables in one service session. It sends reads only (`0x94FF` with `0xF032`). It needs `--approve-tasks`.
- `decode-tasks` parses a capture file again. It needs no USB and no camera.

The model, with its evidence (`docs/liveview-freeze-analysis-20261205.md`, section 10):

1. `0xA0592E628` is the first entry of a pointer table of the task system. In the emulator the entry is `0xA0592CC28`. The region from there (61,440 B) holds several tables of the task system.
2. A saved context is a pair of 8-byte words in the region: a saved stack pointer inside the work memory, then an address of continuation inside the code. This is a heuristic.
3. Evidence: the emulator shows 183 such pairs at the start of the UI, and 186 from the photo mode on. The pairs are the same in each dump.

**Errors of 2026-12-05, corrected the same day.** Two earlier models were wrong or partial:

| Model | Result in the emulator | Verdict |
|---|---|---|
| A pointer table with blocks of 72 B (in the emulator tool from commit `a0747b3` on) | 0 contexts in 17 dumps (`d3`, `b61v2`) | Wrong |
| A stride of 120 B from the entry (`d1`, `d2`, `lv3`) | 30 records | Partial: each fifth record of a table with a stride of 24 B |

I built the read mode on the first model (`69c3491`), then on the second (`c200f12`). I took each from the code of the emulator tool and did not read its receipts. I found the first error in a check of the receipts and the second in the raw bytes of LV4. Both came before the first camera read. Now one parser (`collect` in `tools/zr_task_table.py`) serves the emulator tool and the camera read (`740b39a`).

The read plan of `tasks` sends these spans, and no other span:

| Step | What it reads | Size |
|---|---|---|
| 1 | The pointer table entry at `0xA0592E628` | 8 B |
| 2 | The region of the task tables | 61,440 B in 60 reads |
| 3 | The start of the stack of each saved context, from its saved stack pointer up. Spans that overlap make one span. | 4,096 B for each stack in the commands below |

Rules of the tool:

1. Every stack address comes from the region. Every span must be inside the work memory `0xA02808000` to `0xA1A5FFFFF`. The tool checks a span before it sends the span. The read gate of the camera also stays active.
2. The plan stops at 3 MiB. It also stops when the region is outside the work memory, and when the region has more than 1,024 saved contexts. The emulator shows 186 contexts. They give about 340 reads and about 318 KB. That is a calculation for the data of the emulator, not a measurement of the camera.
3. An error stops the plan. The capture file and the report keep the rows that came before the error.
4. The raw bytes go to `captures/tasks-<label>.bin`. That folder is local and is not in git. The report holds addresses only. The tool prints no memory bytes.
5. The default is 1 pass for each read. The stacks of a camera change while the read runs. With 2 passes, the first change stops the plan.

Emulator runs of 2026-12-05, on the word of the owner ("run emulator dw"): LV3, LV4 and LV5. Facts and history: `docs/liveview-freeze-analysis-20261205.md`, section 10. LV5 uses the final parser.

Not proved before the first camera read: (1) that the real camera has the tables of the emulator at the same place. The emulator runs the same firmware C 2.00. Stage F1 shows it. (2) The meaning of each table, the name of each task, and the state of a task. (3) The limits of a stack.

### 9.3 Stages

Each stage needs the approval of the owner. On macOS, each stage also needs a cable replug and the watcher loop for `ptpcamerad` (`.claude/memory/macos-ptp-agent.md`). Stop the watcher at the end of the session.

| Stage | Sends to the camera | Count | Approval that it needs |
|---|---|---|---|
| F1 `tasks`, camera healthy, photo mode | Identify, service enter, the reads of the plan, service leave | About 340 reads, 0 writes | "approve the stock task read" |
| F2 `preconditions` | As in section 2 | 5 reads | "approve the 5 precondition reads" |
| F3 `inert` | As in section 2 | 1,626 writes, 513 reads | "approve the inert stage" |
| F4 `trigger` | As in section 2 | 256 reads, 2 writes (9 B) | "approve the trigger" |
| F5 `post` | As in section 2 | 21 reads | "approve the post reads" |
| F6 Action of the owner: mode dial to video | Nothing | 0 | The owner does this step. Expected: the freeze, as on 2026-12-05. |
| F7 `tasks`, camera frozen | Identify, service enter, the reads of the plan, service leave | About 340 reads, 0 writes | "approve the frozen task read" |
| F8 Action of the owner: power off (battery out) and on | Nothing | 0 | The camera is stock again. |

The stage `probe` is not in this session. `F033` is proved (section 8). The owner can approve F1 alone and stop there.

### 9.4 Commands

```bash
# F1: reads only. Camera on, in photo mode, stock. Start the command, then pull the cable
# out and put it in again. The tool waits for the replug. It sends nothing while it waits.
.venv/bin/python -I tools/zr_usb_live.py tasks --json --approve-tasks --stack-bytes 4096 \
  --label stock-photo --wait-for-replug --wait-for-camera 1800 > runs/usb/tasks-stock-photo.json

# F7: reads only. Camera frozen after the switch to video mode. Same procedure.
.venv/bin/python -I tools/zr_usb_live.py tasks --json --approve-tasks --stack-bytes 4096 \
  --label frozen-video --wait-for-replug --wait-for-camera 1800 > runs/usb/tasks-frozen-video.json

# Offline, at any time: parse a capture again. No camera.
.venv/bin/python -I tools/zr_usb_live.py decode-tasks --json \
  --capture captures/tasks-frozen-video.bin
```

F2 to F5 use the commands of section 3.2. The capture of each `tasks` stage is `captures/tasks-<label>.bin`. Its receipt is `captures/tasks-<label>.bin.receipt.json`.

### 9.5 Stop rules

1. F1 shows an error, 0 saved contexts, a count of saved contexts far from 186, or a session that does not close. Send no other command. (F1 of 2026-12-05 showed none of these, see 9.9.) The capture has the raw bytes. ZCode compares the capture with the emulator run LV5 and with the image first.
2. The USB link freezes in F1. Power the camera off and on. The camera is stock. No plan is in its RAM at this point.
3. F2 to F5: the stop rules of section 5.
4. F6: the camera does not freeze. Send no command. Tell ZCode. The hooks are then live in a running live view.
5. F7: an error stops the plan. The capture keeps the rows before the error. Power the camera off in all cases.
6. F7: the camera does not answer. Power the camera off. The result is lost. The camera is stock again.

### 9.6 Risks

- F1 is a read on a healthy camera. Its class is the class of the reads of 2026-11-28 and 2026-11-29: more than 700 reads of the work memory, no freeze. F1 sends about 340 reads (about 318 KB). The `inert` stage of 2026-12-05 sent 513 reads. One span of the emulator is in a high area of the work memory (`0xA182D1AF8` up). No camera read went there before. A read of an address that is not mapped can stall the USB link. Then the camera needs a power cycle. The worst known case is such a USB freeze. Nobody can promise that there is no other case.
- F3 and F4 are RAM writes. They passed on 2026-12-05. A power off clears them.
- F6 is the freeze of 2026-12-05 again, on purpose. The owner gets the camera back with a power off (battery out).
- F7 is a read on a frozen camera. One read of 68 bytes worked on 2026-12-05. F7 sends about 340 reads. A failed read changes nothing there. The power off follows.

### 9.7 What the result gives

1. The contexts of F7 against the contexts of F1: the saved contexts that are new, that are gone, or that continue at another address at the freeze.
2. The address of continuation and the return addresses of a stuck context lead to the function and to its callers. ZCode finds them with a static analysis of the application image. That needs no camera command.
3. With that, design D gets a target: the table or the constant that this part reads. Then a build, emulator tests, and a new camera session.
4. When F7 shows nothing clear, the cause can be below the task tables: a hardware block, or an interrupt that does not come. Then the emulator and the task tables cannot help. ZCode reports that honestly.

### 9.8 Decisions for the owner

1. Approve F1. It is a read only, on the healthy camera.
2. Approve F2 to F5 one by one, do F6, then approve F7.
3. Or approve F1 only, and stop there.

My recommendation: approve F1. It is safe in the class of the earlier reads, and it shows if the tool works on the real camera before the freeze. The owner approved F1. See 9.9 for the result.

### 9.9 Result of stage F1 (2026-12-05, 08:03 UTC)

The owner approved F1 with the exact reply. The watcher for `ptpcamerad` ran for the stage. The owner pulled the cable out and put it in again. The tool claimed the camera and sent its plan. It ended in under 2 minutes with the replug.

| Item | Result |
|---|---|
| Reads, bytes | 337 reads, 317,600 B. 0 writes. |
| Sessions | Service session and standard session closed with acknowledgment. |
| Error | None. The tool ended with rc 0. |
| Region of the task tables | `0xA0592CC28`. The emulator has the same address. |
| Saved contexts | 185. The emulator shows 183 to 186. |
| Saved stack pointers | 180 different ones. |
| Stack spans | 55, as in the emulator. |
| Code words on the stacks | 2,130. The emulator shows 1,980 to 2,036. |
| Lowest saved stack pointer | `0xA02824458`. The same in the emulator. |
| Highest span | Ends at `0xA182D4950`. The read of that high area caused no stall. |

Comparison with the emulator run LV5. The report holds addresses only.

1. The 183 context addresses of the first dump of LV5 are all on the camera. The camera has 2 more (`0xA0592E230`, `0xA0592E250`). The emulator has them too from the photo mode on.
2. The last dump of LV5 has 186 contexts. 185 are on the camera. One (`0xA0592E270`) is not.
3. Of 183 common contexts, 166 have the same saved stack pointer and the same address of continuation. 17 have another one. A task changes its state while the camera runs.
4. 53 of the 55 stack spans are the same.
5. 150 contexts are in the table with the stride of 24 B, 34 are before the pointer table, and 1 is after the table.

So the model and the read plan hold on the real camera. The tables are at the same address, and the read caused no stall. The capture is `captures/tasks-stock-photo.bin`. The report is `runs/usb/tasks-stock-photo.json`. Both are local and not in git. An offline decode of the capture (`decode-tasks`) gives the same rows as the live report. The Mac saw the camera on USB after the stage.

This capture is the stock baseline for F7.

**Stage F2 (`preconditions`) passed at 08:11 UTC.** The owner approved it with the exact reply. Result: `pass`, 5 reads, 0 writes, no error, both sessions closed with acknowledgment. The report is `runs/usb/2026-12-05-f2-preconditions.json`. The procedure was the same as in F1.

**Stage F3 (`inert`) passed at 08:17 UTC.** The owner approved it with the exact reply. Result: `pass`, 1,626 write packets (1,659,760 B), 513 reads, `pre_padding_wait_done` true, no error, both sessions closed with acknowledgment. The numbers are the same as on 2026-12-05. The plan is now in the RAM of the camera. Nothing points to it, so the camera behaves as stock. A power off clears it. The report is `runs/usb/2026-12-05-f3-inert.json`. The procedure was the same as in F1.

**Stage F4 (`trigger`) passed at 08:20 UTC.** The owner approved it with the exact reply. Result: `pass`, 256 reads, 2 write packets (9 B), no error, both sessions closed with acknowledgment. The numbers are the same as on 2026-12-05. The hooks are live in the RAM of the camera from here on.

**Stage F5 (`post`) passed at 08:24 UTC.** The owner approved it with the exact reply. Result: `pass`, 21 reads, 0 writes, no error, both sessions closed with acknowledgment. The open-gate plan is live and complete in the RAM of the camera, as on 2026-12-05. The report is `runs/usb/2026-12-05-f5-post.json`.

**Stage F6 (the owner, about 08:28 UTC).** Report of the owner: "it didn't freeze when I changed to video mode but rather I went into menus to see if the opengate option is there and it didn't freeze in menu either but it froze when leaving out of the menu". So the camera froze at another point than on 2026-12-05. On 2026-12-05 it froze at the switch to video mode. The owner did not read the instruction fully, so the menu came in between. The camera is frozen now, and the Mac still lists it on USB.

**Stage F7 (`tasks` on the frozen camera) done at 08:31 UTC.** The owner approved it with the exact reply. The owner pulled the cable out and put it in again. The frozen camera came back on USB 3 seconds later. Result: 337 reads, 317,600 B, 0 writes, no error, tool rc 0, about 5 seconds. The close of the service session got no acknowledgment (`maintenance_session: unknown`). The report is `runs/usb/tasks-frozen-video.json`. The capture is `captures/tasks-frozen-video.bin`. The offline decode gives the same rows as the live report.

Result against the stock read of F1:

| Item | Stock photo mode (F1) | Frozen video mode (F7) |
|---|---|---|
| Saved contexts | 185 | 186 |
| Same address, stack pointer and continuation address | | 185 of 185 |
| Changed context (same address, other values) | | 0 |
| New context | | 1: `0xA0592E270`, continuation `0x412B67A8` |
| Gone context | | 0 |
| Stack spans | 55 | 55, the same addresses and lengths |
| Changed words in the 61,440 B of the task region | | 157 of 7,680 |
| Changed words in the stacks | | 2,335 in 36 of 56 spans |

1. The new context is the context that the emulator also shows after the turn of the mode dial. It belongs to the mode change. It is not the cause.
2. 180 of the 185 common contexts have the same return addresses on the stack. The other 5 share one stack (`0xA034E6A58`). In the frozen read, that stack has one more return address (`0x40F3D590`).
3. The task region changed in 157 words. They are time stamps in ms (they advanced by the 28 minutes between F1 and F7), 9 small fields in the table of 64 entries, and a time-ordered list after the table of 24 B. The 151 records of the table of 24 B did not change.
4. The stacks changed in 36 of 56 spans. So these tasks ran between the two reads. At the moment of the frozen read, each of them waited at its usual wait point.
5. No context has a frame in a function that holds an open-gate hook. That is the same in F1.

**Conclusion of design F.** The frozen camera answers reads and keeps USB after a cable replug. But the read of the task tables shows no stuck task. All 186 contexts wait at their usual points. So the cause of the freeze is not in this table. It is one of these: (1) a task whose context is stored outside this table (the read covers 61,440 B, and the region holds pointers to objects outside it), (2) a task that runs and is not switched out, so that its saved context stays old, or (3) a hardware block or an interrupt that does not come, as section 9.7 item 4 says. A new read of this table gives no new information.

The second freeze point is new. On 2026-12-05 (first session) the camera froze at the switch to video mode. In this session it froze when the owner left the menu. The owner does not report what the display showed in video mode before the menu.

**Stage F8.** The owner powers the camera off (battery out) and on after F7. The plan is in RAM only, so the camera is stock again after that.

### 9.10 Stock read in video mode (stage A, 2026-12-05, 09:08 UTC)

**Correction of 2026-12-05, section 9.11.** The numbers of this section are correct. The explanation is wrong from "The 6 contexts are one task in a recursive state machine" on. The 6 records are the event objects of 3 pipelines, not a state machine of a task. Read section 9.11 first.

Purpose: learn what a healthy video mode looks like in the task tables. The frozen read alone had only the stock photo mode for comparison.

The owner approved A with the exact reply. The camera was stock and healthy, in video mode, after one menu open and close. One connection, no replug: cable out, watcher on, the tool in wait mode, then the owner plugged the cable in. Result: 337 reads, 317,600 B, 0 writes, no error, both sessions closed. The report is `runs/usb/tasks-stock-video.json`. The capture is `captures/tasks-stock-video.bin`.

| Comparison | Same address, stack pointer and continuation | Same address, other values | New | Gone |
|---|---|---|---|---|
| Healthy video against stock photo | 168 | 16 | 0 | 1 |
| Healthy video against frozen video | 168 | 16 | 2 (frozen) | 0 |
| Frozen video against stock photo | 185 | 0 | 1 (frozen) | 0 |

So the frozen state has the photo-mode arrangement of these 16 contexts. The 16 contexts are:

1. The list of 32-byte slots `0xA0592E110` to `0xA0592E270`. The same 9 contexts `a` to `j` are in the 3 reads. The difference is the number of entries X (stack pointer `0xA056A3E60`, continuation `0x412B67A8`). Stock photo has X, `a` to `j`, X. Healthy video has `a` to `j`, X. Frozen has X, `a` to `j`, X, X. The meaning of the list is not known.
2. 6 contexts on the stack that starts at `0xA182D2E28`: 3 pairs. Each pair has the continuation addresses `0x40F28F68` and `0x40F28F74`, both in function `0x40F28DE8`. In healthy video mode the stack pointers are 0x1E0 lower than in photo mode and in the frozen state.

The 6 contexts are one task in a recursive state machine. Function `0x40F28DE8` waits twice (tail calls to `0x40E00348` with the arguments 1 and `0x4000000`). It is called through the dispatcher `0x40E002B0` from `0x40ED4268` and `0x4108E94C`. The return addresses on the stack show the depth:

- Photo mode: depth 3. Frozen: depth 3. Healthy video: depth 4.

So this task stands one level higher at the freeze than in healthy video mode. The video state there was not entered, or it was left. Of 168 contexts with the same values, 151 also have the same return addresses. The other 17 have small differences in old frames.

**Conclusion.** The freeze leaves a trace in the task tables after all. Against stock photo mode the frozen state looks unchanged. Against healthy video mode it shows that the video part of one task is one state higher. This is the target for design D: find the event or the call that makes this state machine go one level deeper in healthy video mode. Then find whether the open-gate values stop it.

**Limits.** Each read is one moment. The frozen read came after a menu exit with active hooks. The healthy read came after a menu exit on a fresh boot without hooks. The functions have no names here. The emulator cannot show the freeze. The emulator has no model of the sensor, the image processor, or the encoder. A pass proves the software path only.

My script (local): `runs/eg-analysis/tasks_video_vs_frozen.py`.

The `post` stage shows: the remap is complete on the real camera. `DONE` is set and `FAILS` is 0. All 11 hook pages map their staging pages. The stub put the stock handler back into the trigger slot.

Not shown on the camera up to here: that the sensor, the image processor and the encoder make a correct 3:2 clip. That is the test clip (item 12 of the procedure). The owner decides if this test is made.

### 9.11 Correction: the region holds object tables, not thread states (2026-12-05, 09:52 UTC)

Method: Ghidra 12.2 in headless mode on a slice of the image (`0x40DEF464` to `0x412C0000`, 4.8 MB, as an ELF with one function symbol for each of 14,978 `BL` targets). Ghidra found 18,927 functions in 59 seconds. The pseudocode of about 120 functions is in `runs/ghidra/out/` (local, not in Git). A second agent read the raw bytes of the 3 captures again with the same model.

**Facts from the code.**

1. `0x40F28DE8` is a constructor of a pipeline object. It allocates 0x578 bytes with the name `PIPLN_00`. It makes 11 stage objects at `+0x490` (names `<name>00` to `<name>10`) and 2 event objects at `+0x518` and `+0x540` (names `<name>FA` and `<name>PA`). Then `0x40E002B0` starts its message loop: a queue at `+0x38`, the handler `0x40F28F80` at `+0x48`, the mask `0x077FF7FF` at `+0x50`, and a task with the entry `0x40E00308`.
2. Two functions call the constructor. `0x40ED3C34` makes the pipelines of type A from 2 descriptor records: `CVPLV` (record at `0x42BACC78`, 4 by 3 stages) and `CVPST` (record at `0x42BACCC8`, 3 by 2 stages). `0x4108E604` makes the pipelines of type B: `BACKEL` and `BACKES`. So the firmware has 4 pipelines of these 2 types.
3. The firmware has an object layer above the kernel. `0x40F4069C` makes an event object: a kernel ID at `+0`, the handler function at `+8`, the name at `+0x14`. `0x40F423E4` makes a task: a kernel ID at `+0`, the entry function at `+8`. `0x40F40B10` makes a queue. `0x40F40C88` receives, and `0x40F40BE0` posts. The kernel calls are at `0x40177094`, `0x4018507C`, `0x4017B254`, `0x4017BB8C` and `0x4016DF80`.
4. The pairs that the read mode reports as "saved context" are, for the records of this day, a pointer to an event object and the handler function of that object. Proof: the 3 pairs with the continuation `0x40F28F68` and `0x40F28F74` hold the 2 event objects of 3 pipeline objects. The word at `+0x570` of each pipeline is `0x40ED43E8` or `0x4108EA98`, exactly as the code sets it. Entry X (object `0xA056A3E60`, handler `0x412B67A8`) is an event object too. Its handler calls a callback with the event `0x4170000B`.

**Facts from the raw bytes (second read).**

| Pipeline | Pointer of the FA event object: photo | Frozen | Healthy video | Type |
|---|---|---|---|---|
| P1 | `0xA1822D078` | same | same | A |
| P2 | `0xA182D2E28` | same | `0xA182D2C48` | A |
| P3 | `0xA182D33A8` | same | `0xA182D31C8` | B |
| P4 | `0xA182D3928` | same | `0xA182D3748` | B |

- Each capture has 4 pipelines, so 4 pairs. The "depth 3 against 4" of section 9.10 is wrong. The "chain" was the content of 3 pipeline objects in the heap, with a stride of `0x580`.
- In healthy video mode 3 pipeline objects sit `0x1E0` lower in the heap. So the firmware made them again for video mode, or the heap has another order. In healthy video mode only, the object of P4 has a second set of the same 3 words at `+0x170`. Not explained.
- The list of 32-byte slots holds the same 10 entries in the 3 reads. Only the position of X changes: first in photo mode and at the freeze, last in healthy video mode. At the freeze, 1 entry X more is at the end (`0xA0592E270`).

**Consequence.**

1. The model of section 9.1 and of the memory card `zr-task-table-read` is wrong. The 151 records with a stride of 24 B are not saved thread contexts. They are records of the object layer: a pointer to an object and its function. The "stacks" of these records are heap objects.
2. The read cannot show a stuck thread. Design F gives no result for the cause of the freeze. This is the third wrong model of the same day (analysis document, section 10.2).
3. These statements are void: "one task in a recursive state machine", "depth 3", "the video state was not entered" (section 9.10, analysis section 10.7, handoff item 000zh).
4. What stays: at the freeze, all 185 common records are equal to stock photo mode. Healthy video mode differs in 16 records. The firmware has the same 4 pipelines in the 3 states.

**Not proved.** (1) That all 185 records are object records. Some can be real thread contexts. (2) The meaning of the list of 32-byte slots. Inference: a time-ordered list of the object layer. (3) Which pipeline is `CVPLV` and which is `CVPST` (P1 or P2). (4) The kernel tables of the threads: state, wait object, stack. They are not in this model.

**Next.** (1) Find the thread table of the kernel. The code is at `0x4016xxxx` to `0x4019xxxx`, and `0x41386BDC` sets the region. It must give the state, the wait object and the stack of each thread. That gives a correct model for a read after a freeze. (2) In the emulator: compare a stock mode change with a mode change under 3:2 hooks, call by call, up to the hardware interface. The first call with other arguments is a candidate.

### 9.12 The thread table of the kernel: the read mode `threads` (2026-12-05, 11:20 UTC)

Status: the tool is built. It passes the unit tests and 5 runs in the emulator. **It was not run on a camera.** Each camera read needs the approval of the owner.

**Method.** Ghidra 12.2 in headless mode on the kernel slice of the image (`0x40160000` to `0x401A0000`, 581 functions) and on the object layer (16 functions more). Then 5 runs in the emulator (TH1 to TH5). Each run corrected one point of my model. The list is at the end.

**Facts from the code. Confirmed in the emulator where stated.**

1. `0xA0590D000` is the pointer table of the tasks of the kernel. The word at `0xA02D369D8` gives the number of slots: 513 in the emulator. Entry `id - 1` points to the control block of the thread `id`. The control blocks are 120 bytes apart, starting at `0xA058F4F88`.
2. A control block has `0x78` bytes. Its fields:

| Offset | Content |
|---|---|
| `+0x00`, `+0x08` | next and prev link. A thread that waits is a link in the wait list of its object. |
| `+0x10` | pointer of the task block |
| `+0x18` | state, one byte |
| `+0x19`, `+0x1A` | base priority, current priority |
| `+0x1B`, `+0x1C` | flags, one word |
| `+0x20` | 3 bytes. The meaning is not confirmed. |
| `+0x28`, `+0x30` | saved stack pointer, resume address |
| `+0x3C` | result of the wait |
| `+0x48`, `+0x50` | wake function, timer link |
| `+0x58` | pointer of the object that the thread waits on |
| `+0x60`, `+0x64`, `+0x68` | data of the wait |

3. The state byte, by the kernel function that writes each value:

| Value | Name in the report | Meaning | Function |
|---|---|---|---|
| `0x01` | `READY` | in a ready list | `0x40184238` |
| `0x02` | `SLEEP` | sleep | `0x40187B18` |
| `0x0A` | `DELAY` | delay with a time limit | `0x40186DC4` |
| `0x12` | `WRECV` | receive from a data queue | `0x4017A1A8` |
| `0x22` | `WSEM` | wait on a semaphore | `0x401815E4` |
| `0x2A` | `WRECVT` | receive from a data queue, with a time limit | `0x4017BB8C` |
| `0x42` | `WPOOL` | wait for a memory block of a pool | `0x4017CF00` |
| `0x4A` | `WTYPE7` | wait on an object of class 7 | `0x4017E254` |
| `0x52` | `WMUTEX` | wait for a mutex | `0x4017FD24` |
| `0x00` | `FREE` or `NONE` | no saved stack pointer: the slot is free. With a saved stack pointer: `NONE`. | `0x40183F48`, `0x40184210` |

4. A task block has `0x48` bytes: the attributes at `+0`, the pointer of the object of the object layer at `+8`, the entry at `+0x10`, the priority at `+0x18`, the size of the stack at `+0x20`, and the start of the stack at `+0x28`. Evidence: the function `0x40184238` makes the first stack pointer as the sum of the words at `+0x28` and `+0x20`.
5. The object layer of the firmware has a registry at `0xA034E94C0`. The entry of `id` in class `type` is at `base + type * 0x3010 + id * 16`. Word 0 is the id. Word 1 is the pointer of the object. The id is the id of the kernel object. The object of a task keeps the entry function at `+8` and its name as 8 bytes at `+0x1D`. Confirmed: 305 of the 306 threads that are not free have a name.
6. The kernel has 8 classes of objects. Each class has a pointer table and a limit word in the block at `0xA02D369D8`. The decoder reads these limits. In the emulator: tasks 513, semaphores 768, data queues 640, pools 256, mutexes 768, class 5: 64, class 6: 160, class 7: 20.
7. The decoder finds the block of a wait object in the tables of the kernel. Then it reads the name in the registry. A mutex block holds the control block of its owner at `+0x18`. Confirmed: thread `FRONTEND` waits for the mutex `PPCCNTLM`, and thread `CAPSVC` owns it.
8. `0xA058F1DE8` is the table of the CPU structs. Word 0 of a CPU struct is the thread that runs on that CPU. The emulator runs 1 CPU.

**The tool.**

- `tools/zr_thread_table.py` makes the plan and decodes. It reads through a `read(address, length)` function. Each span is inside the work window `0xA02808000` to `0xA1A600000` and is a multiple of 8 bytes. The report has addresses and decoded fields. It has no memory bytes.
- `tools/zr_usb_live.py threads` is the mode for the cable. It needs `--approve-threads`. It sends read opcodes only. `decode-threads` parses a capture without a camera.
- `tools/zr_video_record.py --thread-dump` makes one dump at each phase in the emulator.
- Tests: `tests/test_zr_thread_table.py` (16 tests). The suite has 352 tests.

**Result in the emulator (TH5, stock firmware, no hooks).**

| Phase | Threads that are not free | `WRECVT` | `WPOOL` | `WRECV` | `SLEEP` | `DELAY` | `READY` | `WMUTEX` |
|---|---|---|---|---|---|---|---|---|
| photo mode, UI visible | 306 | 164 | 120 | 3 | 7 | 6 | 2 | 0 |
| video live view | 306 | 171 | 110 | 3 | 8 | 6 | 4 | 0 |

- The other 4 threads of each row have the state `NONE`. 207 slots are free.
- In video live view, 284 threads wait on an object. 262 of these objects have a name. 16 have a name that is empty. 3 have no id in a table of the kernel.
- Photo mode against video live view: 244 of the 306 threads have the same state, the same wait object and the same code addresses. 62 threads change. 10 threads go from their own pool to a queue. The live view threads wait for their own pool in photo mode: `LVMVCALC`, `LVMVCLC2`, `LVNTFY`, `LVREG`, `LVREG2` and `LVREG3`. In video mode they wait for a message of the queues `BACKELCV`, `BACKELCG` and `BACKELPL`. Thread `FRONTEND` waits for `FRONTEND` in photo mode and for `FRNTEEVT` in video mode.
- The read has about 395 KB in about 2,200 pieces.

**Plan of the read on a camera.** The same plan as in the emulator. The read takes about 35 seconds on the cable (estimate: 2,200 reads, and the 337 reads of stage F7 took about 5 seconds).

**Risks.** (1) The same opcodes and the same window as the `tasks` mode, which ran 8 times on the camera. (2) The addresses come from live tables of the camera. A pointer to an empty address can stop the USB link. The window check refuses a pointer outside the work memory. It cannot refuse an empty address inside it. The stacks and the objects are allocated memory, so the risk is low. (3) The read is one moment. The tables change while the read runs. (4) An error stops the plan. The capture and the report keep what came before the error. If the USB link stops: power the camera off and on. The plan is in RAM only, so nothing stays.

**Corrections during the work.** My first model had these errors. The code or the emulator corrected each one:

1. The size of a control block: `0x1E0` in my first model. It is `0x78`.
2. The layout of the task block. I had the size of the stack and the start of the stack in the wrong order from TH2 to TH4. The stack reads of TH2 and TH3 passed by accident. A limit check that I added for TH4 stopped the stack reads, and that showed the error. TH5 has the correct layout.
3. State `0x12`: "event flag" in my first model. It is a receive from a data queue.
4. State `0x42`: "mutex" in my first model. It is a wait for a memory block.
5. The word at `+0x20`: "CPU struct" in my first model. It is not a pointer.
6. The size of the table: 256 in my first model. It is 513.
7. The trace code of the kernel divides by 120, 40 and 72. I read 3 factors wrong before I used the data of the emulator.

**Not proved.** (1) The meaning of state `0x00` with a saved stack pointer. The emulator has 4 such threads (`STSQNOR`, `STSQNAND`, `STSQ_C1`, `STSQ_C2`). (2) The word at `+0x20`. (3) The 3 queues without an id at `0xA0591F408` to `0xA0591F478`, of the threads `SCALL1` to `SCALL3`. (4) The states `WSEM` and `WTYPE7`. The emulator shows none. (5) The thread that runs, on a camera with more CPUs. (6) That the camera has the same tables at the same addresses. The firmware is the same, and stage F1 showed the same task-table address. The kernel tables were not read on a camera.

**Next.** One camera session with one connection. The plan is in section 9.13. Then compare the video reads. A read of the frozen camera shows which thread waits, on which object, and at which code address. The emulator cannot show the freeze. So this read is the only way to see the cause.

The emulator has no model of the sensor, the image processor, or the encoder. A pass proves the software path only.

### 9.13 The session tool: one cable connection for all steps (2026-12-05, 11:50 UTC)

Status: the tool is built. It passes 25 unit tests with the two fake cameras. **It was not run on a camera.** Each step needs the approval of the owner for that command.

**Why a session tool.** Each separate tool call releases the cable. Then the photo-import agent of macOS takes the camera and leaves a PTP session open on it. Only a cable replug clears that session (`.claude/memory/macos-ptp-agent.md`). The owner asks for as few replugs as possible. The session tool claims the interface one time and keeps the claim for all the steps. Each step opens and closes its own service session, as the single tools do.

**What the tool does.** `tools/zr_usb_session.py`.

- It makes a dry run by default. A dry run sends nothing and prints the steps with their approval files and their phrases.
- Steps: `threads:LABEL` (the read mode of section 9.12), `inert` and `trigger` (the two write stages of the sender). A write step needs `--plan-dir` and `--approve-plan-sha256`, the plan hash that the owner approved.
- The gate. Before each step N, the tool waits for the file `DIR/N-KIND[-LABEL].approval`. The file must hold the exact approval phrase of that step, on one line. Without the file, the tool sends nothing for that step and prints that it waits.
- ZCode makes that file with the helper of the tool: `--gate-dir DIR --release N --reply "..."`. The helper writes the file only when the reply is the exact phrase of step N. ZCode gives the helper the reply of the owner, word for word.
- A file with other content does not release the step. The tool reports it and keeps the cable. So a part of a file, or a typo, costs no replug.
- A failed step stops the chain. The later steps do not run, also when their approval files are there. The tool releases the interface at the end in each case.
- The tool refuses a gate folder that holds approval files or `steps.json`. So each session needs a new empty folder.
- Before each step, the tool lists the Nikon devices on USB, by vendor. That sends nothing. If the camera left USB (standby), the tool waits for its return, to the time limit (`--session-timeout`, 3600 seconds by default). Then it releases the dead handle and claims the camera again. A failed list keeps the claim. A camera that is on USB is never "absent", also when its PTP interface does not show for a moment. A false "absent" would end a healthy session.
- The read guard of the cable transport stays active between the steps. A command that is not an allowlisted read goes out only when it is the one approved write of the current write step (test `test_between_the_steps_the_cable_refuses_each_write`).
- The report of each step goes to `DIR/N-KIND[-LABEL].report.json` when the step ends. The capture of each thread read is `captures/threads-LABEL.bin`.
- Exit codes: 0 all steps passed, 1 the session stopped, 2 refused before the cable.

**Plan of the camera session: one connection, one replug.** The plan hash is in the commands below.

| Step | Command of the tool | Sends to the camera | Exact reply that releases the step | Action of the owner |
|---|---|---|---|---|
| 0 | The tool in wait mode | Nothing | None | Cable out. Camera on, in photo mode, stock. Standby timer at its maximum value. USB mode MTP/PTP. Then put the cable in. |
| 1 | `threads:stock-photo` | About 2,200 reads, 0 writes | approve the stock photo thread read | None |
| 2 | `threads:stock-video` | About 2,200 reads, 0 writes | approve the stock video thread read | Before the reply: turn the mode dial to video |
| 3 | `inert` | 1,626 writes, 513 reads | approve ram write inert 16fe...017 | None |
| 4 | `trigger` | 256 reads, 2 writes (9 B) | approve ram write trigger 16fe...017 | None. The hooks are live after this step |
| 5 | `threads:hooks-video` | About 2,200 reads, 0 writes | approve the hooks video thread read | None |
| 6 | `threads:after-menu` | About 2,200 reads, 0 writes | approve the after menu thread read | Before the reply: open the menu, then close it. Expected: the freeze, as in F6 |
| 7 | Power off and on | Nothing | None | Take the battery out when the camera is frozen. The camera is stock again |

- The owner can stop after each step. ZCode then ends the tool, and the owner powers the camera off.
- The owner can approve steps 1 and 2 only. The camera is then stock, and no freeze comes.
- If the camera freezes before step 6, step 5 or step 6 reads the frozen state. Then ZCode asks for no menu action. The session ends with the power off.
- If the camera does not freeze in step 6, the read shows the state with hooks after one menu cycle. ZCode reports it as that.

**Commands.**

```bash
# 0. A new empty gate folder. Then the watcher loop for ptpcamerad (section 9.3).
G=runs/usb/session-YYYYMMDD-HHMM/gate
mkdir -p "$G"

# The tool in wait mode, in the background. It claims the camera when the cable goes in.
# It sends nothing before the approval of step 1.
.venv/bin/python -I tools/zr_usb_session.py --live --gate-dir "$G" \
  --step threads:stock-photo --step threads:stock-video --step inert --step trigger \
  --step threads:hooks-video --step threads:after-menu \
  --plan-dir build/ram-injector \
  --approve-plan-sha256 16fe19a8a2b874a21476748f350eab79f96a23fa8db95993af38aa88ad753017 \
  --wait-for-camera 1800 > runs/usb/session-YYYYMMDD-HHMM/session.json \
  2> runs/usb/session-YYYYMMDD-HHMM/session.err &

# After each exact reply of the owner, for step N:
.venv/bin/python -I tools/zr_usb_session.py --gate-dir "$G" --release 2 \
  --reply "approve the stock video thread read"

# At any time, with no camera: read the report of a step and decode a capture.
cat "$G/2-threads-stock-video.report.json"
.venv/bin/python -I tools/zr_usb_live.py decode-threads --json \
  --capture captures/threads-stock-video.bin
```

**Stop rules.**

1. Step 1 or step 2 shows an error, a count of threads far from 306, or a thread without a stack. The tool stops the chain. Send no other command. ZCode compares the capture with run TH5 first. The owner powers the camera off.
2. A failure in step 3 or step 4: the stop rules of section 5 apply. After a failure in `inert` the trigger slot is stock.
3. The claim fails, or the camera answers `0x201E`: the agent won the race. The tool stops before its first service command and sends no `0x1003`. Pull the cable out. Start the tool again with a new gate folder and the steps that remain.
4. The camera freezes before step 6: read the frozen state (step 5 or step 6). Then the power off. No menu action.
5. The USB link stops in a read: power the camera off and on. A power off clears the plan.

**Risks.**

- Steps 1, 2, 5 and 6 are reads of the work memory, about 400 KB each, with addresses from the live tables of the camera. The risks are those of section 9.12. The `threads` plan ran in the emulator only. The `tasks` plan ran 8 times on the camera.
- Steps 3 and 4 are RAM writes. They passed on the camera on 2026-12-05. **New here: they run in video mode.** On 2026-12-05 they ran in photo mode. The sender reads the stock state before `inert`, and the complete inert state before `trigger`. A failure sends no write. A power off clears all.
- The freeze is on purpose. It is the only way to see its cause: the emulator cannot show the freeze.
- The cable stays claimed for about 15 to 25 minutes (estimate), with no PTP session open between the steps. Measured on 2026-12-05 (section 9.14): the camera stayed on USB for 60 minutes with the cable claimed and no session. A mode change of the camera with a claimed cable was not made before. If the display turns off and the camera leaves USB, the tool waits for its return. Half-press the shutter to wake the camera. If the tool then gets `0x201E`: one replug and a new session with the steps that remain.
- A crash of the tool or of the Mac ends the claim. The plan then stays in the RAM of the camera until the power off.

**Not proved.** (1) `inert` and `trigger` in video mode. (2) A mode change of the camera with the cable claimed. (3) The new claim after a standby. Step 1 on 2026-12-05 showed (section 9.14): the tool on a real cable (the wait mode, one claim, no command before the approval, one read, the stop by the time limit), and the kernel tables of the camera at the addresses of the emulator.

**Decisions for the owner.**

1. Approve the session, one reply for each step at run time.
2. Or approve steps 1 and 2 only, and stop before `inert`.
3. Or do no camera session now.

My recommendation: option 1. The session needs one replug. The reads are in the class of the earlier reads. The two write stages passed on the camera. The freeze is the known freeze, and a power off clears all. The thread read of the frozen camera is the only way to see the cause.

The emulator has no model of the sensor, the image processor, or the encoder. A pass proves the software path only.

### 9.14 Result of step 1: the thread table of the kernel on the camera (2026-12-05, 12:02 UTC)

The owner approved step 1 with the reply "approve the stock photo thread read and I am going to be afk" (about 12:02 UTC). The first 6 words are the exact phrase. The owner was then away from the camera. Steps 2 to 6 were not approved and did not run.

**Procedure.** 11:59 UTC: the camera left USB on the word of the owner ("cable out"). The watcher loop was on. The tool was in wait mode. 12:00:48 UTC: the owner put the cable in. The tool claimed the camera. 12:02:32 UTC: the helper released step 1. So the tool held the cable for 1 minute and 44 seconds with no command.

| Item | Result |
|---|---|
| Reads | 2,252 reads, 395,720 B, 0 writes, in about 4 seconds |
| Sessions | Both closed with acknowledgment |
| Error | None |
| Slots | 513. 206 are free. 307 threads are not free |
| Names | 305 names that are different. `PIPECVLV` is there 2 times. Thread 1 has no name |
| Stack | All 307 threads that are not free have a stack read |
| Limits | tasks 513, semaphores 768, data queues 640, pools 256, mutexes 768, class 5: 64, class 6: 160, class 7: 20. The same as in the emulator |
| Pointer table, registry | `0xA0590D000` and `0xA034E94C0`. The same as in the emulator |

**States.**

| `WRECVT` | `WPOOL` | `DELAY` | `SLEEP` | `NONE` | `WRECV` | `READY` |
|---|---|---|---|---|---|---|
| 164 | 121 | 7 | 7 | 4 | 3 | 1 |

- The emulator (TH5, photo mode) shows `WRECVT` 164, `WPOOL` 120, `SLEEP` 7, `DELAY` 6, `READY` 2, `WRECV` 3, `NONE` 4.
- No thread waits on a semaphore, on an object of class 7 or on a mutex.
- 288 threads wait on an object of the kernel. 273 of these objects have a name. 9 have a name that is empty. 6 have no name.
- The 4 threads `STSQNOR`, `STSQNAND`, `STSQ_C1` and `STSQ_C2` have the state `NONE` with a saved stack, as in the emulator. The meaning is still not known.
- Resume addresses: `0x401898CC` (305 threads) and `0x40189C18` (2 threads: `STSQ_C1` and `PTPCMAIN`).
- Wake functions: `0x40188548` (7 threads, sleep) and `0x40188310` (6 threads, delay).
- Entry functions of the threads: `0x40E00264` (108), `0x40E00C34` (65), `0x40E00B70` (47), `0x40E00308` (7). The same counts as in the emulator.

**The camera against the emulator (TH5 `r01`, photo mode).**

- 304 names are in both. 300 of them have the same state. 4 have another state: `APPLV` (`WRECVT` on the camera, `READY` in the emulator), `NMS_MAIN` (`WRECVT`, `READY`), `PPCMAIN` (`WPOOL`, `WRECVT`) and `PTPCMAIN` (`READY`, `WRECVT`).
- 269 of the 304 have the same wait object. All 304 have the same entry function and the same stack size.
- `LinuxR4` is not free on the camera (state `DELAY`). In the emulator it is free. 8 free slots have a name on the camera: `POSTLOG`, `IAP2LL`, `BTSMAIN`, `BTSTIMER`, `BTSUSEND`, `BTSURECV`, `BTSIAPP` and `BTSIAP2`.

**The CPUs on the camera.** The CPU table `0xA058F1DE8` on the camera: CPU 0 has the current thread `0xA058EBDC0` (the idle thread, as in the emulator). CPU 2 has the current thread `0xA058F9DD0`. That is the control block of thread 168, `PTPCMAIN`. It is `READY`, and the report marks it as the thread that runs. It serves the USB session of the tool. CPU 1 and CPU 3 have no current thread. So the table of the CPUs works on the camera. It shows the thread that runs on a second CPU.

**Conclusions.**

1. The model of section 9.12 holds on the real camera: the same addresses, the same limits, the same names, the same layout.
2. The read plan works on the cable: about 4 seconds for 2,252 reads. My estimate was 35 seconds.
3. The session tool works on the real cable: one claim, no command before the approval, the read, then the wait for the next approval.

**Not proved by step 1.** The thread table in video mode on the camera. The thread table with hooks. The thread table of a frozen camera. `inert` and `trigger` in video mode. A mode change of the camera with the cable claimed.

**The session after step 1.** The tool waited for the approval of step 2 from 12:02:37 UTC. No approval came, because the owner was away. At 13:02:37 UTC the tool stopped by its time limit (3600 seconds for one approval). It sent nothing for step 2, and it released the cable. ZCode stopped the watcher at 13:04 UTC. So 1 step of 6 ran.

**A new fact.** The camera stayed on USB from 12:00:48 to 13:02:53 UTC, and longer, with the cable claimed. For 60 minutes of that time no PTP session was open. So the camera did not leave USB in that time. The state of its display is not known, because the owner was away.

**Next session.** Steps 2 to 6 need a new session: cable out, watcher on, tool in wait mode with a new gate folder and the 5 steps, cable in. Each step needs its exact approval reply.

### 9.15 Emulator runs with the hooks: the start of the live view after the menu can fail (2026-12-05, 13:38 to 14:40 UTC)

Offline work, while the owner was away. No camera command. All numbers: `notes/sessions/2026-12-05-task-table-read-mode.md`, Part 8.

**Why these runs.** The camera froze when the owner left the video menu with the hooks active (section 8). I looked for the same point in the emulator.

**What happened.** With the hooks, the start of the video live view after the menu stopped in 3 runs of 4 with a pause for a dump at each phase. It streams in 14 runs of 14 without a pause. Stock firmware streams with the same pauses.

| Configuration | Runs that reached the start after the menu | Result |
|---|---|---|
| Hooks, no pause (TH8 runs 03 and 04, and 12 earlier runs) | 14 | 14 stream |
| Hooks, a dump at each phase (TH7 run 01, TH8 run 02, LV4, LV3) | 4 | 3 stops, 1 stream |
| Stock, a thread dump at each phase (TH9 run 01, and the b5 runs TH3, TH4, TH5 run 02) | 4 | 4 stream. TH9 run 03 stopped in the navigation of the menu |
| Hooks inactive up to the live view, a dump at each phase (TH9 run 02) | 0. The run stopped in the navigation of the menu | No result |

**The stop.** TH7 run 01 and TH8 run 02 have identical thread tables.

- In the menu: stock and hooks are the same (1 thread of 304 differs).
- Stock, when the menu closes: 15 threads change. The live view thread `APPLV` gets the window. The 11 threads of the video pipeline leave their idle position.
- Hooks, when the menu closes: the menu thread changes as in stock. But `APPLV` gets no start event and stays on `GuiLvEv1`. The window goes to `APPIDLE`. The 11 pipeline threads stay in their idle position. 0 threads are `READY`.
- In the stop, the first press of the MENU key did not close the menu for 33 to 52 seconds. A half press of the shutter (the fallback of the tool) closed it. Then no new frame in 150 seconds. The display engine `0x150C` is idle. `app_state` 8, `shutter_block_mask` `0x2`, `ui_key_locked` 1.
- Hook counters at the stop: `t5` 5, `cc` 14, `plan` 16, `ce` 26. A complete start of the live view calls `t5` 3, `cc` 22, `plan` 22, `ce` 35.
- `app_state` 8 with `shutter_block_mask` `0x2` was seen only in these stops. A passing run shows `app_state` 3 with `shutter_block_mask` `0x2` at the start of the live view. So state 8 is probably "the start of the live view failed". That is not proved.
- Static look at the application state machine (15:10 UTC): `app_state` 8 means that the application got event 5, 13 or 14 of its event dispatcher (`0x40F6C2F0`). What the function of state 8 does is not known. Facts: `docs/liveview-freeze-analysis-20261205.md`, section 11.

**Reading (not proved).** With the hooks, the start of the video live view after the menu failed in the emulator. The pauses of the tool make it fail (3 of 4). Without a pause it passes (14 of 14). The camera froze after a normal close of the menu. So the stop of the emulator and the freeze of the camera can have one cause: a start of the 3:2 live view that does not complete. The emulator then needs an extra trigger (the pause). The emulator has no model of the sensor, the image processor, or the encoder.

**For the camera session.** The plan of section 9.13 does not change. Step 5 and step 6 give the table of the camera. Step 6 answers this: does `APPLV` wait on `GuiLvEv1`, `APPIDLE` on `GuiWcEv1`, `APPMENU` on `GuiMeEv1`? Do the 11 pipeline threads wait for their own pool? If yes, the camera is in the state of the emulator stop.

**A second result, not for the camera.** A chain from the start of the boot stops the firmware in the emulator before the visible UI (TH6 and TH7 run 02, 2 of 2). No hook has run there. The stop comes from the start procedure of the emulator tool. Every run of a UI flow with the plan uses the deferred chain.

**The healthy live view with the hooks (TH10).** A thread table only at the live view, so no pause before it. Hooks and stock firmware both stream. The 2 tables differ in 7 threads of 305, all at a wait point of a moment. So the running live view with the hooks has the structure of the stock live view. These 2 tables are the reference for step 5 of the camera session.

**New flags of the emulator tool.** `tools/zr_video_record.py`: `--thread-dump-on-error` (a thread table only when the flow stops with an error, so no pause at the phases) and `--thread-dump-phases LIST` (a pause and a thread table only at the named phases).

**Not proved.** The cause of the failed start. Why a pause triggers it in the emulator. That the camera is in the same state.

### 9.16 Result of the session for steps 2 to 6: the trigger in video mode stops the camera (2026-12-05, 17:29 to 17:44 UTC)

Full text with the times and the words of the owner: `notes/sessions/2026-12-05-task-table-read-mode.md`, Part 9.

**Approvals.** After 7 round trips with one approval each, the owner wrote "approve all dude stop aksing me step by step just debug" (about 17:40 UTC). My reading: this is the approval of all 5 steps of that session. I released the steps with their exact phrases on it. This reading is mine, and it holds for that session only.

**Steps of session 1738 (one connection, the cable claimed at 17:39:23 UTC).**

| Step | Time (UTC) | Sends | Result |
|---|---|---|---|
| `threads:stock-video2` | 17:40:45 to 17:40:50 | 2,252 reads, 0 writes | Pass. 307 threads, 305 names, error none |
| `inert` | 17:41:19 to 17:41:25 | 1,626 write packets, 1,659,760 B, 513 reads | Pass. Plan `16fe...017` |
| `trigger` | 17:42:22 to 17:42:24 | 2 write packets, 9 B, 256 reads | Pass |
| `threads:hooks-video` | 17:42:36 to 17:42:41 | 0 reads | STOP. `TransportError: USB bulk-in failed: [Errno 60] Operation timed out`. The service session was not opened |

A second tool run (17:44:13) got `USB bulk-out failed: [Errno 60] Operation timed out` with 0 reads. The owner saw the freeze and powered the camera off and on. The camera works and is stock.

**Result.**

1. In video mode, the active hooks stop the camera in 12 to 17 seconds, with no menu action and no command from the tool in that window. In the first session (photo mode at the trigger) the camera stopped only at the exit of the menu.
2. The USB service of the camera is dead in this stop. So no thread table of the hooks live view or of the stop came. Steps `hooks-video` and `after-menu` have no result.
3. `inert` and `trigger` passed in video mode. That was open in section 9.13 ("Not proved" item 1) for the stages themselves. The stop comes after the trigger.
4. The stock video table of the camera equals the stock photo table (3 captures, 0 of 306 threads differ). The table of a healthy camera at rest is nearly the table of the emulator stop of section 9.15 (6 of 305 differ). So that "fingerprint" is void. The thread table cannot show a failed start.
5. A new tool run can claim the cable again with no replug (17:43:58).

**Consequence for the plan of section 9.13.** Do not apply `trigger` in video mode again, unless the goal is the stop itself. For the path of the first session (trigger in photo mode, then the switch to video), release each read step before the action of the owner.

**Next (for a decision of the owner).**

1. The path of the first session with a thread read at each point: trigger in photo mode, read, switch to video, read, menu open, read, menu close, read of the stop. The first stop left the USB alive.
2. A read at once after a trigger in video mode (the read step is released before the trigger).
3. A plan with one hook group at a time, to find the function that stops the camera. That needs new plans and new approvals.

### 9.17 Result of session 1829: the switch to video mode with the hooks active stops the camera (2026-12-05, 18:33 to 18:35 UTC)

Full text: `notes/sessions/2026-12-05-task-table-read-mode.md`, Part 11.

| Step | Time (UTC) | Sends | Result |
|---|---|---|---|
| `threads:stock-photo2` (photo mode) | 18:33:26 to 18:33:30 | 2,252 reads, 0 writes | Pass |
| `inert` | to 18:33:36 | 1,626 write packets, 1,659,760 B, 513 reads | Pass |
| `trigger` (photo mode) | to 18:33:37 | 2 write packets, 9 B, 256 reads | Pass |
| `threads:after-trigger` | to 18:33:41 | 2,252 reads, 0 writes | Pass. The table equals the stock table |
| `threads:after-video` | 18:34:53 to 18:34:58 | 0 reads | STOP. `USB bulk-in failed: Operation timed out`. The service session was not opened |

The owner switched to video mode between step 4 and step 5. The video live view showed, then the camera stopped. A second tool run (18:35:38 UTC) got `USB bulk-out failed: Operation timed out`. The owner powered the camera off.

**Result.**
1. `trigger` in photo mode is harmless in the first seconds (section 9.13, "Not proved" item 1 is now proved for photo mode and for the first seconds).
2. With the hooks active, the switch to video mode stops the camera. The USB service is dead. So the plan of section 9.13 ("the owner turns the mode dial to video" after the trigger) does not work with these hooks. The path of the first session did not reproduce.
3. No thread table of video mode with the hooks, of the menu, or of the stop came. The hook counters of the stop are not readable.

**Consequence.** The 13 hooks in their current form stop the camera in video mode, with or without a menu. The emulator has no fault in the same cases (analysis section 13). The next step is not another session with this plan. It is a bisect with one hook group at a time, or a different observer.

The emulator has no model of the sensor, the image processor, or the encoder. A pass proves the software path only.

### 9.18 The bisect of the stop in video mode: one plan for each hook mask (2026-12-05, for a decision of the owner)

Full text: `notes/sessions/2026-12-05-task-table-read-mode.md`, Part 12 and Part 13. Analysis: `docs/liveview-freeze-analysis-20261205.md`, section 15.

**Purpose.** Find the hook site, or the group of sites, that stops the camera in video mode. The stop came in 3 sessions with all 13 sites (section 8, section 9.16, section 9.17). The emulator has no fault in the same case (analysis section 13). So the camera must show it.

**What is new.**

1. Each hook site has a gate bit. The word `hook_enable` is at `0xA065CF044`. Bit n = 1 lets hook site n act. Bit n = 0 gives the stock result at that site. The path is the path of `safe_mode`, for that site only.

| Bit | Site | Group (hit counter) |
|---|---|---|
| 0 | `table5_nraw_r3d` | `t5` |
| 1, 2, 3 | `cluster_c_select`, `cluster_c_374`, `cluster_c_fallback` | `cc` |
| 4 | `inner_6060x3410` | `inner` |
| 5 | `plan_6064x3432` | `plan` |
| 6 | `cluster_e_6064x3432` | `ce` |
| 7 | `cluster_d_ret` | `cd` |
| 8 | `nrmt_6060x3410` | `nrmt` |
| 9 | `crop_6048x3402` | `crop` |
| 10 | `nctg_height_3402` | `nctg` |
| 11 | `proxy_main_6048x3402` | `proxy_main` |
| 12 | `engine152c_cap_clamp` | `cap` |

2. The plan builder takes a mask: `--hook-mask "cc,plan,ce"`. Other forms: `all`, `none`, a hex value, or `all,!t5`. The mask is the last word of the control block. The control block is 72 bytes now (68 before). The padding passes come after the P6 write. So they bring the word to the memory of the camera with the magic and `safe_mode`, before the trigger. That is the path that sections 8 and 9 prove on the camera.
3. Each mask is one plan with its own hash. So each plan of this bisect is one RAM write that needs the approval of the owner.
4. A write of the mask word at run time is not built. The cores that run the hooks must see that write. That is not proved for the camera.
5. The dry run of the session tool prints `hooks_after_trigger` for `inert` and for `trigger`. It holds the word from the bytes of the plan and the names of the sites. Read it before each round.
6. The session tool has a read step for the counters: `counters:LABEL`. It reads the control block (72 bytes) and sends no write. The report holds the 11 hit counters, the mask word and the 3 words of the remap stub. So a round in which the camera stays alive shows which hook groups ran on the camera.

**Plans of the bisect.**

| Mask | Value | Plan SHA-256 | Folder |
|---|---|---|---|
| `cc` | `0xe` | `f3f353bbdc4e2bc88ff5354aa16c59ae38bbe69042cf8c1a4c2d27f0a1928a9e` | `build/ram-injector-mask-cc` |
| `plan,ce` | `0x60` | `e60eb21cc7c50fe837c6c6ea7d8a079bee717463041f31815fcf71ef570e5e0f` | `build/ram-injector-mask-plan-ce` |
| `cc,plan,ce` | `0x6e` | `1ae1a4c81be26259d909a6447dd18fd1b2f74a3dc48f913f23d6558424159fc0` | `build/ram-injector-mask-cc-plan-ce` |
| `cluster_c_select` | `0x2` | `769d95f3e2a4c4b052af96180b5c27774980377a9bae1c8e236f52b67861f142` | `build/ram-injector-mask-cc-select` |
| `cluster_c_374` | `0x4` | `c46079dd7c9f512addf915c7e7e00321a5103d6eeec692ef42a8897bb66691a3` | `build/ram-injector-mask-cc-374` |
| `cluster_c_fallback` | `0x8` | `7fb8ea90807e383014aed8fa6bb398e626a76252f0d1bb5e540c950cef8a4e50` | `build/ram-injector-mask-cc-fallback` |
| `all,!cc,!plan,!ce` | `0x1f91` | `338c0bbdb5f0f9ee5f713bcbe2d83a31f41ce717393623c5ee491dded05915d4` | `build/ram-injector-mask-others` |
| `t5` | `0x1` | `3914fa51326100d85f3d8d40ebb97085974d656e2a3c4aa32ca0439788926032` | `build/ram-injector-mask-t5` |
| `none` (the control) | `0x0` | `d1bb0e0a9fb71e111a3d74b36944adc57ab8a80a787a27ef9c79dbc31227c5f2` | `build/ram-injector-mask-none` |

**Other plans.** `all` (`0x1fff`, `70fffd673c3ff7a5fc46e8e670758e8d52d67bcecfb4df4a176ed3dc55de9baa`, `build/ram-injector`) has all 13 sites. Do not run it in video mode: it stops the camera (section 9.17). It is the plan of the emulator runs. Two plans of the first draft of the order below exist and are not in the order: `all,!t5` (`e08aba86...`) and `all,!t5,!cc` (`80f956dd...`). They need a new approval.

The old plan `16fe19a8...017` is retired. It has no mask word. Do not run it again.

**What the emulator shows (TH12, 19:18 to 19:31 UTC).** The flow of analysis section 13, one plan per line. The hooks were inert to the phase `liveview_streaming`, then 30 host seconds on.

| Mask | Hit counters at the end of the hold | Calls per virtual second | Video frames in the hold |
|---|---|---|---|
| `cc` | `cc` 1,378 | 81 | 225 |
| `plan,ce` | `plan` 1,436, `ce` 2,137 | 85, 126 | 225 |
| `all` | `cc` 1,373, `plan` 1,436, `ce` 2,136 | 82, 85, 127 | 223 |
| `none` | none | 0 | 235 |

So the mask selects the sites on the plan path of the camera. Each subset alone runs in the running live view of the emulator. The emulator has no model of the sensor, the image processor, or the encoder. A pass proves the software path only. The emulator cannot show which site stops the camera.

**What the emulator shows against the stop after the menu (TH13 and TH14, 19:32 to 20:22 UTC).** The line with a thread dump at each phase (the pause that gave the 3 stops with all sites, analysis section 11). One plan per line.

| Mask | Lines that reached the live view | Stops | Hit counters of a stop |
|---|---|---|---|
| `cc` | 2 | 2 | `cc` 14 |
| `cluster_c_select` | 1 | 1 | none: all 11 counters are 0 |
| `plan,ce` | 1 | 0 | `plan` 28, `ce` 43 |
| `none` | 1 | 0 | none |
| `all` | 1 (5 with the earlier sessions) | 0 (3) | `t5` 3, `cc` 27, `plan` 34, `ce` 48 |

The stop after the menu in the emulator is not tied to a mask. It came in a line in which no hook acted (`cluster_c_select`, TH14 r03). So the emulator cannot find the site that stops the camera. One fact of the emulator stays: Cluster C alone changes the geometry of the engine to 3:2 (height 4040). `plan` and `ce` alone leave the engine at 3432. 5 lines of TH14 stopped in the menu and have no result. The emulator has no model of the sensor, the image processor, or the encoder. A pass proves the software path only.

**One round.** The camera is in video mode from the mode dial, with the stock live view running. That is the case of section 9.16. The stop came there in 12 to 17 seconds.

1. The owner: power the camera on (after a stop: power it off first; take the battery out if it does not react). Turn the mode dial to video. Put the cable in. Reply `ready`.
2. The tool: `inert` and `trigger` of the plan of the round, on one connection.
3. A wait of 30 seconds. The tool sends nothing.
4. One thread read, `threads:after-rN`. A pass means: the camera is alive. No answer means: the camera stopped.
5. If the camera is alive: one counter read, `counters:after-rN`. It shows which hook groups ran on the camera in these 30 seconds. A counter that did not move means: the firmware did not call that site in the running live view. Then the result "alive" says nothing about that site.
6. The owner tells in one word what the display shows.

**Order of the rounds.** Each round starts in the running stock live view of video mode (case B of analysis section 13). Each round tests one group alone. A stop with a plan of 2 groups and no stop with one of them does not prove that the other group alone stops the camera. So a combination comes after its single groups.

1. Round 1: `cc` (`f3f353bb...`), Cluster C alone. In the emulator Cluster C alone changes the geometry of the engine to 3:2. The other groups do not (TH13).
   - The camera stops. Cluster C alone stops the camera in the running live view. Then the 3 sites alone: `cluster_c_select` (`769d95f3...`), `cluster_c_374` (`c46079dd...`), `cluster_c_fallback` (`7fb8ea90...`).
   - The camera is alive. Go to round 2.
2. Round 2: `plan,ce` (`e60eb21c...`).
   - The camera stops. The site is in `plan` or `ce`. Then 2 plans to build: `plan` alone and `ce` alone.
   - The camera is alive. Go to round 3.
3. Round 3: `cc,plan,ce` (`1ae1a4c8...`), the 3 groups together.
   - The camera stops. The stop needs Cluster C together with `plan` or `ce`. Then 2 plans to build: `cc,plan` and `cc,ce`.
   - The camera is alive. These 3 groups do not stop the camera in the running live view, alone or together. The owner tells what the display shows. Go to round 4.
4. Round 4: the other 10 sites, Table 5 and the 7 groups of the recording path: `all,!cc,!plan,!ce` (`338c0bbd...`).
   - The camera stops. The site is there. Then `t5` alone (`3914fa51...`), then the 7 groups.
   - The camera is alive. Neither half stops the camera alone, but all 13 sites together do (section 9.16). Then the stop needs sites from both halves. Keep `cc,plan,ce` and add half of the other sites each time (plans to build).
5. The control: `none` (`d1bb0e0a...`). Run it when each plan of a round stops the camera. The hook pages are live and no site acts. A stop there means: the cause is not a hook site. It is the live hook page, or the call of a hook.

The approval covers the plans of the table "Plans of the bisect", the thread reads and the counter reads of the rounds. A plan that is not in the table needs a new approval.

**Stop rules.** The rules of section 5 hold. More rules for this bisect:

1. A stop is an expected result of a round. A power off clears the plan (section 8). The camera is stock after the power cycle.
2. Never use the plan `all` or the old plan `16fe19a8...017` in video mode. Both stop the camera (section 9.17).
3. If a round does not stop the camera, the hooks of that mask stay active. The next round needs a power off. Then the plan is gone.
4. The owner does not open the menu and does not press REC in a round that did not stop the camera. The first step after a live round is the thread read of the tool.

**What the result proves and what not.** A round proves: the mask of that round does, or does not, stop the camera in the running stock live view within about 30 seconds. It does not prove: that the same mask is safe at the start of the live view (case A of analysis section 13), in a recording, or for a longer time. The emulator has no model of the sensor, the image processor, or the encoder. A pass proves the software path only.

**Commands of a round (no camera).** The plan folder is the folder of the mask of the round. `DIR` is a new gate folder (section 9.13).

```bash
# 1. The dry run. It sends nothing.
.venv/bin/python -I tools/zr_usb_session.py --plan-dir build/ram-injector-mask-cc \
  --step inert --step trigger --step threads:after-r1 --step counters:after-r1

# 2. Read the dry run: camera_commands_sent is 0. hooks_after_trigger holds the mask
#    of the round. The two write phrases hold the plan hash of the round.
# 3. The watcher loop of section 9.3. Then the tool in wait mode, in the background.
# 4. After `ready` of the owner: release steps 1 and 2 with their exact phrases.
# 5. After 30 seconds: release step 3. Then release step 4 (step 3 passed).
#    ( sleep 30; .venv/bin/python -I tools/zr_usb_session.py --gate-dir DIR --release 3 \
#        --reply "approve the after r1 thread read"; sleep 5; \
#      .venv/bin/python -I tools/zr_usb_session.py --gate-dir DIR --release 4 \
#        --reply "approve the after r1 counter read" ) &
# 6. At the end of the session: touch /tmp/zreview-scripts/stop-watcher
```

**Decision for the owner.** The bisect is a group of RAM writes on the camera. Each plan of the table "Plans of the bisect" has its own hash. One reply covers the `inert` and `trigger` steps of these plans, the thread reads and the counter reads of the rounds: `approve the hook bisect`. The owner must be at the camera for each round (power, mode dial, cable). A stop in a round is an expected result. A power off clears it.

**Result on the camera (2026-12-06, 00:48 to 01:07 UTC, with the approval `approve the hook bisect`).** Each round ran in the running stock live view of video mode. The thread read came 35 seconds after the trigger. Times and reports: `notes/sessions/2026-12-06-hook-bisect-camera.md`.

| Round | Mask | Plan | Result |
|---|---|---|---|
| 1 | `cc` (0xe) | `f3f353bb...` | STOP. USB bulk-in time-out, 0 reads. The owner saw a frozen display |
| 2 | `plan,ce` (0x60) | `e60eb21c...` | STOP. Same error. The owner saw a frozen display |
| 3 | `none` (0x0), control | `d1bb0e0a...` | ALIVE at 35 s, 58 s, 128 s and 146 s. All 11 hit counters 0, mask word `0x0` |

Reading: the common part of the plan is safe in the running video live view. Each of the 2 tested groups alone stops the camera. So a hook that changes a value in a running video live view stops the camera. The trigger in a running video live view (case B) is not a path to open gate. New fact from the owner: after the 2 stops of today the power button works. After the all-sites stops of 2026-12-05 the battery had to come out. Not tested: `t5` alone and the 7 other sites alone.

### 9.19 Rounds with the trigger in photo mode (case A) (2026-12-06, approval `approve the case a rounds`)

**Why.** Section 9.18 shows that a value change in a running video live view stops the camera. The hooks must be active before the video live view starts. The trigger in photo mode is harmless (section 9.17). The owner said that on 2026-12-05 the camera did not freeze at the switch to video. It froze when leaving the menu.

**Round A1.** The plan with all 13 sites: `70fffd673c3ff7a5fc46e8e670758e8d52d67bcecfb4df4a176ed3dc55de9baa` (`build/ram-injector`). Trigger in PHOTO mode only. Never trigger this plan in video mode.

1. The owner: power off and on, photo mode, live view, cable in, reply `ready`.
2. The tool: `threads:before-a1`, `inert`, `trigger`, `threads:after-trigger-a1`, `counters:after-trigger-a1`.
3. The owner: turn the dial to video. Do not open the menu. Reply with one word on the display.
4. The tool: `threads:video-a1`, `counters:video-a1`, then 2 late pairs.

The reads of step 4 must come in the first seconds after the switch (lesson of section 9.17).

**Rules.** (1) A stop is an expected result. A power off clears the plan. (2) The owner does not open the menu and does not press REC in round A1. A menu test is its own round. (3) No trigger in video mode.

**Result of round A1 (2026-12-06, 01:13 to 01:18 UTC).** In photo mode each step passed. The counter read 20 seconds after the trigger shows `t5` 12 and all other sites 0. After the switch to video, the owner saw a live view that was "a little bit taller", with small black bars at the left and right. Then the camera froze, with no menu action. The thread read at 01:17:22 UTC got no answer. The power button worked after the stop.

### 9.20 Single hook sites in the running video live view (2026-12-06, 01:30 to 01:55 UTC)

**Method.** The session tool holds 24 steps: `inert`, `trigger`, then 22 read steps (a counters read, a thread table, 2 counters reads, and so on). A local driver releases each read step when the report of the step before it is there. So the counters come about 1.5 seconds apart. Camera mode of the owner: 6K 25p, R3D NE. Times and reports: `notes/sessions/2026-12-06-hook-bisect-camera.md`.

| Hooks active | Result on the camera |
|---|---|
| `none` | Alive (section 9.18) |
| `t5` | Alive for 61 s. `t5` runs 2 times per second (126 calls) |
| `t5` plus `inner`, `cd`, `nrmt`, `crop`, `nctg`, `proxy_main`, `cap` | Alive for 61 s. The 7 other sites do not run in the live view (0 calls) |
| `cluster_c_select` | Alive for 61 s. The site does not run in the live view (0 calls) |
| `cluster_c_374` | Stop within 1 second |
| `cluster_c_fallback` | Stop within 1 second |
| `cc` (3 sites) | Stop within 1 second |
| `cc` in N-RAW 6K 25p | Stop within 1 second |
| `plan,ce` | Stop (section 9.18) |
| all 13, active before the video live view starts | A taller live view, then a stop (section 9.19) |

**Reading.** (1) The base of the plan is safe. `t5` is safe. (2) The smallest case that stops the camera is one site with one value: `cluster_c_374` alone or `cluster_c_fallback` alone. Each changes one height from 3402 to 4032 on each frame. (3) The codec does not matter. (4) The stop is immediate. No thread table of a stop exists. (5) Lead, not proved: the buffers of video mode hold 3402 rows. The first taller frame writes past a buffer. The Z 8 reference patch changes the readout height, the sensor driver class and the buffer sizes together (`notes/research/z8-reference-audit-20261206.md`).

**What nobody tested.** `plan` alone. `ce` alone. The values of the 7 recording hooks and of `cluster_c_select` on the camera.

**Next.** (1) Offline: the consumer of the value of site 0x4125F398. (2) Offline: an emulator diff of stock photo mode against stock video mode. (3) Camera, with a new plan and a new approval: the same site with a small height change.
