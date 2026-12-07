# 2026-11-29-option-a-step1-step2: Quick Task 20261129-option-a-step1-step2: Plan

> Converted to a normal note on 2026-12-05. Origin: `.planning/quick/20261129-option-a-step1-step2/`. The original text follows without changes. The metadata of the original file is at the end.

## Part 1: the task (former `PLAN.md`)

## Quick Task 20261129-option-a-step1-step2: Plan

- **Date:** 2026-11-29
- **Goal:** Execute Option A (`docs/handoff-antigravity-next-steps.md` Section 6.1) Steps 1 and 2 offline (zero camera commands), creating verified save points after each step.

### Tasks
1. Push approved Option C commits (`99c8aff`, `7d01b9c`) to `origin/main`.
2. **Step 1 (Save Point 1):** Check Lima VM `zr-noble` and the QEMU `10.2.4` build (`tools/zr_vm.py`, `limactl list`, `build/zr-qemu/` receipts); attempt gated `tools/zr_vm.py start` without bypassing the `1024.0 MiB` free-swap floor. Record results in `runs/eg-analysis/REPORT-A.md`, update planning/memory state, run `pytest` + `ip_guard.py`, and commit locally.
3. **Step 2 (Save Point 2):** Build `runs/eg-analysis/a2_c200_inputs.py` to self-test against `eg2210_011100.b` and derive/verify all C 2.00 `zr-qemu` pins from `payloads/official-2.00/eg2210_0200i0.b` and safe `captures/`. Stage local C 2.00 input metadata + item `9` ROM default under `runs/eg-analysis/c200-input-set/`. Document findings in `docs/zr-qemu-c200-inputs.md` and `.claude/memory/zr-qemu-c200-inputs.md`, verify `pytest` + `ip_guard.py`, and commit locally without pushing.

## Part 2: the result (former `SUMMARY.md`)

## Quick Task 20261129-option-a-step1-step2: Summary

### Step 1 Save Point (2026-11-29, commit `1cde79d`)

- **Pushed approved commits:** `99c8aff` and `7d01b9c` pushed cleanly to `origin/main` (`7d01b9c`).
- **Host probes:** `System-wide memory free percentage: 53%`, `vm.swapusage: total = 3072.00M, used = 2565.00M, free = 507.00M`.
- **VM config and receipts:**
  - `tools/zr_vm.py status`: `Stopped`; `tools/zr_vm.py validate`: `returncode 0`.
  - `limactl list`: `zr-noble`, `vz`, `aarch64`, `6` CPUs, `10GiB` RAM, `64GiB` disk, `mounts: null` in `~/.lima/zr-noble/lima.yaml`.
  - `build/zr-qemu/build-manifest.json` & `emu02_qualification_receipt.json`: QEMU `10.2.4`, binary SHA-256 `2a575f28...`, `zr-qemu` commit `a188b372...`, all 9 EMU-02 and 10 EMU-01 checks `true`.
- **Gated VM start:** Refused cleanly (`exit 2`) by `tools/zr_vm.py` (`507.0 MiB < 1024.0 MiB` swap free floor). Live guest execution did not run and the gate was not bypassed.

### Step 2 Save Point (2026-11-29)

- **Script:** `runs/eg-analysis/a2_c200_inputs.py` (self-tests all normalized AArch64 matchers and Capstone extractors against `eg2210_011100.b` `PASS` before extracting C 2.00).
- **Verified C 2.00 pins (`eg2210_0200i0.b`, `89,067,221` B, SHA-256 `3816aedf...`):**
  - First `0x1600` boot bytes identical to C 1.11 (`080554e8...`); `.data` header `ram_base = 0xa02808000`, `ram_size = 0x544000`, `file_base = 0x4f63000`.
  - Registry getter `0x41207d40`, `groups = 0x44316140`, `descriptors = 0x442f3208`, `methods = 0xa02d275f0`, `eDSID_` count `1001`.
  - UI language `CACHE = 0xa040a3ca8`, default `0x44325c20` (`4` = English), `INIT = 0x403fdc14`, `SETTER = 0x4033a168`, `LOCALE = 0xa031cced8`, mapping `0x42bddde4`.
  - GPIO (`0x411c9180`, `0xa02d98ff0`, `0xa02d98000`, `0xa02f331c0`), all 17 MCU code VAs + 3 RAM VAs (`0xa02808780`, `0xa03121718`, `0xa058e2358`), startup points (`0x40ed1380`, `0x40e033f0`, `0xa02835b08`, `0xa02835c38`, `0x402e1764`).
  - Resource tables shifted `+0xd60` (`items = 0xa02942208`, `groups = 0xa029434f8`); all 9 Flash group addresses identical across 1.11 and 2.00; cross-checked against `captures/read-0xa02942208-5120-reg-registry.bin` (`4,719/5,120` init bytes + live heap pointers).
  - Item `0x09` ROM default (`0x1FFFC` B at `VA 0x442c399a`) staged as `runs/eg-analysis/c200-input-set/zr-item09-default-rom.bin` (`ENDM`, target `0x46580000`) alongside `c200-pins.json`.
- **Missing external captures (not on disk, zero camera reads performed):** Runtime blobs for `0x64`, `0x0C`, `0x13` (`0x18`/`0x22`), `0x43`, `0x50`/`0x56`/`0x5A`/`0x62`, and display object `0x46dea800`.
- **Tracked docs:** `docs/zr-qemu-c200-inputs.md`, `.claude/memory/zr-qemu-c200-inputs.md`, updated `zr-qemu-c200-gap.md`, `MEMORY.md`, `handoff.md`.
- **Next:** Stop after Step 2; await owner approval to push local commits and decision on freeing host swap (`>= 1024 MiB` free) for Step 3 boot in `zr-qemu`.
