# Nikon ZR Service-Mode Read Procedure (Read-Only, Bounded Memory Reads)

**Document status:** Offline procedure document (`20261128-selfresearch-path`, quick task). Zero camera contact was used to write it.
**Update 2026-11-28 (after the camera session):** the status board below now shows the measured results. The current work is in `docs/handoff-antigravity-camera-reads.md` (route R1, R2, R3). Sections 7.1 to 7.3 keep the state of 2026-11-28 before the session as a record.
**Correction 2026-12-05:** the USB product ID of the camera is `0x0458` (decimal 1112). Earlier versions of this document said `0x045A`. That was a conversion error in the notes. The receipts `runs/usb/2026-11-28-step1-identify.json` and `runs/usb/2026-12-05-step3-identify.json` show 1112. Section 3 item 4 now has the measured behavior of the macOS photo-import agent.
**Protocol model:** `tools/usb_service_protocol.py` (pure Python 3.12 standard library, zero USB imports).
**Live cable tool:** `tools/zr_usb_live.py` (loads `pyusb` only when a mode runs).
**Update 2026-12-05:** the tool has 2 more modes. `tasks` reads the task tables of the firmware in one service session: the region of the task tables, and the start of the stack of each saved context (reads only, needs `--approve-tasks`). `decode-tasks` parses a capture file without a camera. The plan and the risks of the session that uses them are in `docs/camera-step3-ram-injector.md`, section 9. **Correction:** that region holds object tables of the firmware, not thread states (camera package, section 9.11).
**Update 2026-12-05, later:** the tool has 2 more modes for the real thread table of the kernel. `threads` reads the pointer table of the kernel, one control block and one task block for each thread, its name, the object that it waits on, and the start of its stack (reads only, needs `--approve-threads`). `decode-threads` parses a capture file without a camera. The model is in `docs/camera-step3-ram-injector.md`, section 9.12. The mode was tested in the emulator only. It was not run on a camera.

**Update 2026-12-05, 11:50 UTC:** `tools/zr_usb_session.py` runs several approved commands of a session on one cable connection: thread reads, and the stages `inert` and `trigger` of the sender. Each step waits for an approval file that holds the exact phrase. A dry run is the default. The plan of the next camera session is in `docs/camera-step3-ram-injector.md`, section 9.13. The tool was not run on a camera.
**Wire reference:** `docs/zr-usb-service-mode-spec.md` (12-byte PTP containers, opcode allowlist, state machine).
**Sources:** the public `Fenestra` issue #16 survey, `tools/usb_service_protocol.py`, and the live measurements of 2026-11-28 recorded in `.claude/memory/owner-zr-camera.md`.

---

## 1. Approval Rule (Read First)

Every step below is a camera command or prepares one. `AGENTS.md` Rule 3 says: do not send a command to the camera without the approval of the owner for that command. A memory read in service mode is also a command.

- The owner approves **each step separately**. One approval never carries over.
- The owner approves each **address window** separately for `read` steps.
- This document was written with **zero camera contact**. No step in it was executed by the task that wrote it.
- Steps 1, 2 and 3 were later executed on the owner's C 2.00 camera on 2026-11-28, each with the explicit approval of the owner. This document records those results as **VERIFIED (measured)**. Everything else about C 2.00 stays **UNVERIFIED**.
- Captures stay in gitignored `captures/`. Never commit, push, or upload captured camera memory.

---

## 2. Verification Status Board

| Step | Command | C 1.11 (survey) | C 2.00 (owner camera, 2026-11-28) |
|---|---|---|---|
| 1 | `GetDeviceInfo` (`0x1001`) | documented | **VERIFIED (measured)**: model `ZR`, device version `V2.00`, USB product ID `0x0458` (1112), 127 operations, the three service opcodes absent from the list |
| 2 | Service enter/leave (`0x94FD` with `0xF001`, then `0xF002`) | documented | **VERIFIED (measured)**: both answered `0x2001` OK, session closed cleanly |
| 3 | Bounded memory read (`0x94FF` with `0xF032`) at one `0xa0_` address | documented, works | **VERIFIED (measured)**: 1024 bytes at `0xa02941000`, two identical reads, 1.22 s total |
| 4 | Read at the inferred `MAIN` start `0xe01600000` | works through the `0xe_` aperture on C 1.11 | **VERIFIED (measured)**: reads work — 262,144 bytes at `0xe01600000` in 256 chunks, about 0.8 ms per 1024-byte read. **But the area holds tables, not the program.** The address-rule inference was wrong on C 2.00. See 7.1. |
| 5 | Locate the program image in camera memory | `0xe_` decodes as AArch64 on C 1.11 | **MEASURED (steps 5-6, reads A-E)**: component C0 is at bus `0xe16c00000` (from its offset `0x15fc60`), with two never-written gaps. The application is in the flash window at `0x40000000`, and the read gate denies that window. |
| 6 | Bulk reads | survey reports partial work, not complete | **MEASURED**: 24 MiB in 96 sessions of 256 KiB in 145 s, no hole, no freeze. The full work-memory dump (read R3) is not done. |
| 7 | `0xa0_` aperture bounds on C 2.00 | `0xa00000000..0xa16bff000` | **MEASURED (reads C and E)**: `0xa0_` and `0xe_` are the same work memory. Memory below bus `0xe16c00000` was never written. Normal memory is `0xa01800000` to `0xa19b2b000`, and from `0xa2a874400` up. |
| 8 | Error behavior of out-of-range reads | timeout ~8 s or USB stall; power cycle recovers | **PARTLY MEASURED** on C 2.00: a read of never-written memory returns a fixed `0xff` pattern with no error (read E, the 24 MiB read). The peripheral range below 1 GiB was not read. Do not read it. |

---

## 3. Pre-Flight Host Checks (No Camera Command)

Run these before connecting the camera. They touch only the host.

1. Check free memory before any long job: `memory_pressure | tail -1`, `sysctl vm.swapusage`. The Mac has 24 GB of RAM; run one heavy job at a time.
2. Confirm `pyusb` is in `.venv`: `.venv/bin/python -I -c "import usb"`.
3. List USB devices with **no PTP command**: `.venv/bin/python -I tools/zr_usb_live.py list --json`. This mode sends nothing to the camera.
4. On macOS, the photo-import agent `ptpcamerad` (`/usr/libexec/ptpcamerad`, launchd job `com.apple.ptpcamerad`) can hold the camera. It claims the interface and keeps a PTP session open. Then the tool cannot claim the interface ("Access denied"), or the camera answers `0x201E` to OpenSession. Measured on 2026-12-05:
   - `pgrep -fl PTPCamera` finds nothing, because the process name is lower case. Use `pgrep -fl ptpcamerad`.
   - The agent ignores SIGTERM. Thus `--stop-ptp-agent`, which sends SIGTERM only, does not free the camera.
   - launchd starts the agent again about 2 seconds after a SIGKILL. It starts `icdd` again about 8 seconds after a SIGKILL. A stopped agent does not stay stopped.
   - A killed agent leaves its PTP session open on the camera. Only a cable replug clears that session. On `0x201E`, abort and send no `0x1003`.
   - Procedure for a session, with the approval of the owner for each part: (1) pull the USB cable out of the camera. (2) Keep the agent away for the session: a loop sends SIGKILL to `ptpcamerad` every 0.5 seconds, and stops at the end of the session. (3) Start the tool in wait mode before the cable goes in. `tools/zr_usb_send_plan.py --wait-for-camera SECONDS` retries the interface claim and sends nothing while it waits. (4) Plug the cable in. The tool claims the camera when it appears. Measured on 2026-12-05 (03:20 UTC): the sender with `--wait-for-camera 3600` claimed the camera at the replug, sent 5 reads, and both sessions closed with acknowledgment.
5. Prepare the capture directory: `mkdir -p captures` (gitignored). Pick a label that matches `^[A-Za-z0-9_-]+$`; the tool rejects other labels.

---

## 4. Step 1 — Identify (VERIFIED on C 2.00, 2026-11-28)

Purpose: confirm the camera identity and read the operation list. Sends one standard PTP command (`0x1001`) with `transaction_id = 0`. Opens no session.

```
.venv/bin/python -I tools/zr_usb_live.py identify --product-id 0x0458 --json \
  > runs/usb/identify.json
```

Expected result (measured on the owner's C 2.00 camera):

- Model `ZR`, device version `V2.00`, manufacturer `Nikon Corporation`.
- USB product ID `0x0458` (1112), device release `0x0200`, product name `NIKON DSC ZR`.
- One Still Image interface `6/1/1` with three endpoints.
- 127 operations: 18 standard, 109 Nikon. `0x94FD`, `0x94FE`, `0x94FF` are **not** in the list. The highest Nikon opcode is `0x9535`.

Interpretation: C 2.00 hides the service opcodes from `DeviceInfo` but keeps them (step 2 proves this). Do not treat a missing opcode as an absence.

Evidence of the measured run: `runs/usb/2026-11-28-step1-identify.json` (local only).

---

## 5. Step 2 — Probe Service Mode (VERIFIED on C 2.00, 2026-11-28)

Purpose: prove that C 2.00 accepts the maintenance enter and leave. Sends `0x94FD` with `0xF001`, then `0x94FD` with `0xF002`. Sends no memory read. Needs `--approve-probe`.

```
.venv/bin/python -I tools/zr_usb_live.py probe --product-id 0x0458 \
  --approve-probe --json > runs/usb/probe.json
```

Expected result (measured): both commands answer outer `0x2001` with five response parameters `[0x2001, 0, 0, 0, 0]`; the standard session closes cleanly; the link stays usable.

Rules that the protocol model enforces (see `tools/usb_service_protocol.py`, section 4 of the wire spec):

- If `0x1002(1)` answers `0x201E` (`Session_Already_Open`), another client owns the session. Abort. Send no `0x1003`.
- If `0xF001` answers parameters `[0x201E, ...]`, a foreign maintenance session is open. Abort. Send no `0xF002`, so the tool never closes a session it does not own.
- Any transport error sets the taint flag; cleanup then sends zero further containers.

Evidence of the measured run: `runs/usb/2026-11-28-step2-probe.json` (local only).

---

## 6. Step 3 — First Bounded Memory Read (VERIFIED on C 2.00, 2026-11-28)

Purpose: prove `0xF032` reads on C 2.00 and sample one known-live address. Needs `--approve-read`, one approved window, one address, one length.

```
.venv/bin/python -I tools/zr_usb_live.py read --product-id 0x0458 \
  --approve-read --window 0xa02941000 0xa02942000 \
  --address 0xa02941000 --length 1024 --label a02941000 --json
```

Mechanics (all enforced by `tools/usb_service_protocol.py` before any wire byte):

- The address span must sit fully inside the approved `--window`. The check fails closed.
- Length is 1..1024 bytes per chunk. The tool rejects `length` outside that range and any reserved fourth parameter.
- The tool opens the standard session, enters service mode, runs **two** back-to-back `0xF032` reads of the chunk, and requires identical SHA-256 digests. A mismatch raises `ProtocolConsistencyError` with zero retries.
- Writes go to `captures/<label>-<length>-first-read.bin` with an exclusive `xb` open, plus a `.receipt.json` (address, length, chunk count, SHA-256, `atomic_snapshot: false`).

Expected result (measured at `0xa02941000`): 1024 bytes, two identical reads, 1.22 s for the complete session. The page holds a live firmware table: 96-byte records with 64-bit pointers into `0xa0_` (for example `0xa028cee38`) and sequential IDs (`0x073e0005`, `0x073f0005`, ...). The C 1.11 item-table address `0xa029414a8` is **not** at that address on C 2.00 (that part of the page is zero). The work memory is mapped, and its layout changed in 2.00.

Evidence of the measured run: `captures/read-0xa02941000-1024-first-read.bin` (local only, ignored by Git).

---

## 7. Step 4 and Beyond — Locate the Program, Then Bulk Reads

**Items 5 and 6 of the status board are UNVERIFIED on firmware C 2.00.** Each needs the separate approval of the owner before anyone runs them.

### 7.1 Measured Memory Model (Step 4, 2026-11-28) and the Failed Inference

**Correction after steps 5-6:** the inference below was wrong. The program is not at `0xe01600000`. Component C0 is at bus `0xe16c00000`. The application is in the flash window. See `.claude/memory/zr-c0-in-camera-memory.md` and `.claude/memory/zr-application-in-flash-window.md`.

The address rules in the reference tools (`refs/zr-qemu/tools/zr/capture_dsp_job_inputs.py`, `capture_lcd_direct_candidate.py`; read-only study) suggested: a code address `v` in `0x40000000` maps to `0xa00000000 + (v - 0x40000000)`, so `MAIN` (entry `0x40160000`) was expected at `0xa01600000` / `0xe01600000`. **The measurement disproved this on C 2.00.** The read at `0xe01600000` succeeds (262,144 bytes in 256 chunks, about 0.8 ms per 1024-byte read, so a full 89 MB read takes about 2 to 3 minutes) — but the area holds a table area, not the program image.

The measured model: the camera work memory starts at `0xa00000000` (1 GiB, per the emulator model), and the `0xe_` range is a hardware bus view of the same memory. The position of the program image inside that memory is **not known**. Finding it is the current frontier: candidate method — read one page through the `0xa0_` view and through the `0xe_` view and compare, to confirm the aliasing; then scan for the AArch64 boot-code signature (the first `0x1600` bytes of `MAIN` are pinned as shared EXPEED 7 boot code). Every read needs the approval of the owner.

### 7.2 What a Successful `MAIN` Read Chain Delivers

- The decrypted C 2.00 `MAIN` payload (expected 89,067,221 bytes per the directory attack of 2026-11-28, see `runs/zr200-diff/dir-attack/ANALYSIS.md`).
- The keystream positions that the package differential cannot see (the E0/E1 component names in the encrypted directory).
- The C 2.00 addresses that the `zr-qemu` native profile needs (`runs/zr200-diff/` and `.claude/memory/zr-qemu-c200-gap.md`).

### 7.3 Procedure Sketch (Build the Resumable Reader First)

1. Build a resumable reader on top of `tools/usb_service_protocol.py` before any bulk step. At the measured 0.8 ms per 1024-byte read, a full `MAIN` takes about 2 to 3 minutes of wire time. The reader must persist a chunk index and the SHA-256 of each chunk, and resume without re-reading completed chunks.
2. Keep each session short. Re-enter service mode per batch; exit cleanly at the end of each batch (`0xF002`, then `0x1003`).
3. Sample first: locate the program (7.1), then verify the AArch64 boot-code signature against the C 1.11 `MAIN` head. Only then plan the bulk chain.
4. Re-read a random sample of chunks at the end and compare digests. Chunked reads are non-atomic (`atomic_snapshot = false`); the camera RTOS keeps running.

### 7.4 Known Hazards During Bulk Reads

- An unmapped address inside an allowed aperture hangs the USB link. The camera recovered after a power cycle in all reported cases. Start each batch from a known-live address.
- An address at a region base (for example `0xa00000000`) has no data behind it and can time out (~8 s) or stall the link.
- `0xF033` (memory write) answers `0x201D` on C 1.11 and is hard-banned by the protocol model. `0xF02E` and `0xF030` are write/save commands of older bodies with unknown ZR state. Never send them.
- Subcommands `0xF1xx`/`0xF2xx` can drive body hardware and can leave the camera in a bad state that needs a battery pull (`Fenestra` issue #5). They are hard-banned.
- The `0xF032` range-gating is per aperture, not flat. A clean reject answers code `0x2001`, status `0x201D`, and zero bytes; it does not time out.

---

## 8. Session Teardown and Failure Handling

1. Normal end: leave service mode (`0xF002`), close the standard session (`0x1003`), release the interface.
2. On `0x201E` at any level: abort, close only the sessions this tool owns, release the interface.
3. On any transport error or timeout: set the taint state and send **zero** further containers. Release the interface only.
4. If the link stays dead after a failed read: power-cycle the camera (all reported cases recovered), then start again at step 1.
5. Log every step to `runs/usb/` and every capture to `captures/`. Both directories are gitignored.

---

## 9. Data Handling

- Captures contain proprietary camera memory. Keep them local. Do not commit, push, or upload them.
- The `.receipt.json` files contain addresses, lengths and digests only — no memory bytes — but they also stay in gitignored folders.
- Any public statement about service-mode behavior quotes only opcode behavior and timing, never captured content. The owner approves any publication separately.

---

## 10. Current Work (2026-11-28, after the camera session)

The owner chose the route of three more camera reads (R1, R2, R3) and does the route in Antigravity. The commands, the tools and the analysis steps are in `docs/handoff-antigravity-camera-reads.md`. Tracked tools: `tools/zr_segment_reader.py` (piece reader), `tools/zr_capture_assemble.py` (assembly), `tools/zr_keysearch.py` (search for the key material in a dump).
