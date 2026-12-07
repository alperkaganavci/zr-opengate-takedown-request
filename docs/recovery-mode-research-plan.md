# Nikon ZR Android-Style Recovery Mode — Research Plan

**Date:** 2026-11-30
**Branch:** `research/recovery-mode`
**Status:** R0 and lightweight public-source R1 complete (2026-11-30); offline static gate ran in part (2026-12-05, `docs/recovery/static-analysis-r1.md`); Gate A NOT SATISFIED
**Relationship to Milestone v1:** Separate future research track. Milestone v1 and the RAM-only open-gate work stay unchanged.

## 1. Objective

Determine whether the Nikon ZR can support a recovery architecture that allows persistent custom firmware while preserving a proven way back to stock firmware.

The research must answer three questions:

1. Can code outside the writable main firmware select recovery after a boot failure?
2. Can the camera keep a known-good firmware set while an update is interrupted or invalid?
3. Can the complete design be proved in emulation without writing the physical camera?

A negative answer is a valid result. An emulator prototype does not prove physical recovery.

## 2. Hard Boundaries

This research track permits:

- Public-source and web research.
- Read-only inspection of existing project files.
- Offline static analysis of already approved local inputs.
- Synthetic firmware images and synthetic keys.
- Host-side simulators.
- Emulator-only prototypes.

This research track does not authorize:

- A physical camera flash.
- A physical camera RAM write or flash write.
- Any camera command, including a memory read.
- A new firmware decryption, repack, or patch.
- A downgrade.
- Execution of code from `refs/`.
- Commits or uploads of firmware, keys, captures, decrypted payloads, build output, or run output.

Each future prohibited action needs a new plan and the owner's explicit approval for that action. This document never supplies that approval.

## 3. Known Starting Points

The project has confirmed:

- Linux runs on one Cortex-A53 core with kernel `4.14.313-ts-aarch64`.
- Linux uses a Buildroot-style initial RAM file system.
- The main camera application belongs to a separate real-time system.
- The `eg` application executes from a flash window at `0x40000000`.
- The package contains the components `ex`, `_tps`, `eg`, `vr`, and `li`.
- `li` contains the Linux kernel and initial RAM file system.
- A TPM 2.0 device is visible on the Linux SPI bus.
- The current RAM-only design has an emulator-tested `safe_mode` stock fallback.

The project has not confirmed:

- The BootROM capabilities.
- The first-stage bootloader and its write protection.
- A recovery entry that works when the main firmware does not boot.
- The complete flash layout and spare capacity.
- A/B slot support.
- The firmware update verification and flash programming sequence.
- A hardware watchdog recovery policy.
- A public user recovery method for a non-booting Nikon Z camera.

The TPM does not prove secure boot, measured boot, or recovery support.

## 4. Design Targets

The preferred end state has these properties:

1. An independent boot stage can start recovery without the main application.
2. Normal updates cannot modify that boot stage or the recovery image.
3. Recovery can verify and restore a complete stock firmware set.
4. The real-time and Linux components change as one compatible set.
5. An interrupted update leaves a bootable system and a working recovery path.
6. Recovery rejects images for the wrong model, invalid images, and prohibited downgrades.
7. A card-absent or explicit safe-mode path starts stock behavior.
8. All normal feature development remains possible after the safety design is proved.

Two candidate storage models need comparison:

- **A/B model:** Two complete firmware slots. The updater writes only the inactive slot.
- **Golden-recovery model:** One main firmware slot plus an independent recovery system. Recovery installs a verified image after a failure.

A/B updates are useful, but they are not mandatory if independent recovery can always restore the single system slot.

## 5. Research Workstreams

### R0 — Evidence Register and Fault Model

**Actions**

- Create one evidence register for boot, storage, trust, update, and recovery facts.
- Label every statement `CONFIRMED`, `INFERRED`, or `UNKNOWN`.
- Record the source and firmware version for each statement.
- List the ways each boot stage can fail.
- Define the component set that must remain version-compatible.

**Deliverables**

- `docs/recovery/evidence-register.md`
- `docs/recovery/fault-model.md`

**Completion test**

- Every required boot and update fact has an evidence label.
- No design conclusion depends on an unlabeled assumption.

### R1 — Boot-Chain and Update-Path Map

**Actions**

- Research the reset path through the real-time system and Linux handoff.
- Determine the roles of `ex`, `_tps`, `eg`, `vr`, and `li` without assuming roles from their names.
- Locate early core bring-up, memory mapping, card detection, and Linux launch stages.
- Map the stock update path from package admission to component verification and flash programming.
- Identify which stages are outside the normal update write set.
- Search public sources for BootROM, bootloader, UART, USB, card-boot, and watchdog evidence.
- Treat the GPL package, public emulator source, and reference clones as read-only material.

**Deliverables**

- `docs/recovery/boot-chain-map.md`
- `docs/recovery/update-path-map.md`
- A machine-readable boot-stage and component manifest.

**Completion test**

- The map identifies each mutable boot stage.
- The map either identifies an independent recovery selector or records that none is known.
- The update write set has explicit evidence, not an assumption based on package layout.

### R2 — Trust, Storage, and Recovery-Entry Feasibility

**Actions**

- Determine where package authenticity and integrity checks occur.
- Separate encryption, integrity, authenticity, and rollback protection.
- Investigate the TPM role without treating its presence as proof.
- Map physical and logical storage, including resource regions and settings storage.
- Calculate whether two complete compatible firmware sets fit.
- Investigate redundant slot metadata with sequence numbers and integrity checks.
- Investigate button, card, USB, watchdog, and crash-counter recovery selectors.
- Record external recovery evidence such as UART, JTAG, or SPI only from public documentation. Do not probe hardware.

**Deliverables**

- `docs/recovery/trust-model.md`
- `docs/recovery/storage-feasibility.md`
- `docs/recovery/entry-point-options.md`

**Completion test**

- Each candidate recovery entry names the earliest boot stage that controls it.
- Each storage candidate has a power-failure behavior.
- The design states whether recovery survives corruption of every writable main-firmware region.

### R3 — Architecture Comparison and Selection

Compare at least these candidates:

| Candidate | Persistent camera change | Main potential benefit | Primary unknown |
|---|---|---|---|
| Stock card or USB recovery | None, if stock supports it | Lowest modification risk | An independent stock entry may not exist |
| Temporary RAM recovery environment | No | Useful for diagnostics and emulation parity | It cannot recover a camera that cannot load it |
| Independent Linux recovery plus one system slot | Yes | Smaller storage requirement | Boot selector and recovery protection |
| Independent recovery plus A/B system slots | Yes | Updates can preserve the last working set | Capacity and atomic slot selection |
| External hardware recovery | Hardware-specific | Possible last resort | No public ZR method is known |

Score each candidate against:

- Independence from the main application.
- Recovery write protection.
- Power-failure behavior.
- Storage requirements.
- Verification strength.
- Stock-settings restoration.
- Development usefulness.
- Evidence available for physical hardware.

**Deliverable**

- `docs/recovery/architecture-decision.md`

**Selection rule**

- Select an emulator prototype freely.
- Do not select a physical installation design without evidence for an independent entry and a protected recovery path.

### R4 — Synthetic Recovery Simulator

Build a host-side model before changing any emulator boot code.

The model should contain:

- A simulated immutable recovery region.
- One or two simulated system slots.
- Complete synthetic component sets for each slot.
- Redundant slot metadata.
- Synthetic verification keys.
- An update engine that writes only the permitted target.
- Boot-count and crash-fallback state.
- Deterministic fault injection after every write unit.

**Deliverables**

- A clean-room recovery state-machine tool.
- Unit tests and a machine-readable fault-matrix receipt.
- `docs/recovery/simulator-model.md`

**Required invariants**

- Recovery never writes its own protected region.
- The updater never writes the active slot in the A/B model.
- Verification finishes before slot activation.
- Mixed component versions do not activate.
- A torn metadata write cannot select an invalid slot.
- Every interrupted-update state has a defined next boot action.
- Prohibited downgrades fail closed.

### R5 — Emulator-Only Recovery Prototype

Start with synthetic firmware. Add unmodified stock inputs only when the boot-chain evidence supports the model.

Possible prototype pieces:

- A minimal Linux recovery initramfs built from public source material.
- A read-only recovery console.
- A synthetic card containing a known-good image.
- A virtual flash device with protected regions and slot metadata.
- A boot selector with manual, watchdog, and crash-counter inputs.
- Emulator observers that prove every write range.

**Deliverables**

- Emulator source changes on this research branch, if needed.
- `docs/recovery/emulator-prototype.md`
- Repeatable test scripts and receipts in gitignored output directories.

**Boundary**

- No Nikon package patch or repack is part of this stage.
- A future request for such an action needs separate owner approval.

### R6 — Feasibility Dossier

**Deliverable**

- `docs/recovery/feasibility-dossier.md`

The dossier must give one verdict:

- `SUPPORTED BY EVIDENCE`
- `EMULATOR-ONLY CONCEPT`
- `NOT FEASIBLE WITH CURRENT EVIDENCE`

It must include:

- Confirmed boot and update paths.
- Unresolved unknowns.
- Recovery coverage by failure type.
- Power-failure results.
- **Coverage limit:** Regions that recovery cannot repair.
- Stock-restoration limits.
- Emulator limitations.
- A list of actions that would still need separate approval.

## 6. Emulator Fault-Injection Matrix

The prototype must cover at least these cases:

1. Normal boot from the current slot.
2. Corrupt active application with a valid alternate slot.
3. Truncated write to the inactive slot.
4. Power interruption after every update write unit.
5. Power interruption during each metadata state transition.
6. Invalid image digest or synthetic signature.
7. Image for the wrong camera model.
8. Prohibited downgrade attempt.
9. Torn primary and redundant slot metadata.
10. Repeated application crashes and boot-count fallback.
11. Missing recovery card.
12. Valid stock-recovery card.
13. Recovery-region write attempt.
14. Active-slot write attempt in the A/B model.
15. Valid Linux set with an invalid real-time component.
16. Mixed versions across `ex`, `_tps`, `eg`, `vr`, and `li`.
17. Corrupt settings with valid firmware.
18. Same-version stock restoration.
19. Explicit safe-mode selection.
20. Both system slots invalid while protected recovery remains intact.

A pass requires the predicted next state, the actual next state, and a complete write-range audit. A boot logo or shell prompt alone is not a recovery proof.

## 7. Execution Order and Mac Limits

Use this order:

1. `R0` evidence and fault model.
2. Public-source research for `R1` and `R2`.
3. Offline static analysis for `R1` and `R2`.
4. `R3` architecture decision.
5. `R4` synthetic simulator.
6. `R5` emulator prototype.
7. `R6` feasibility dossier.

Lightweight document research can run in parallel. Heavy jobs stay sequential on the 24 GB Mac:

- Do not run Ghidra and Lima/QEMU together.
- Do not run parallel emulator test suites.
- Check memory pressure, swap, and top processes before each heavy job.
- Reuse the existing Ghidra/Lima mutex.
- Stop orphaned test workers after a run.

## 8. Decision Gates

### Gate A — Independent Entry

Continue persistent-recovery design only if a boot stage outside the writable main firmware can select recovery.

If not proved: keep the result emulator-only and continue the RAM-only project route.

### Gate B — Protected Recovery

Continue only if normal updates cannot overwrite the recovery selector and recovery image.

If not proved: do not claim that recovery solves the brick risk.

### Gate C — Complete Failure Coverage

Continue only if the emulator proves the required fault matrix and write-range restrictions.

If not proved: revise the model offline.

### Gate D — Separate Future Decision

Any firmware modification, package operation, camera command, or hardware step needs a new explicit owner decision. Passing Gates A–C does not approve hardware work.

## 9. Relationship to Custom Firmware Features

Recovery research comes first. Persistent custom firmware features come later.

The future development sequence is:

1. Prove the recovery model.
2. Define the compatible firmware component set.
3. Define a verifiable custom-image format.
4. Keep feature payloads separate from recovery code.
5. Test feature installation and stock restoration in emulation.
6. Stop again before any hardware decision.

This separation prevents feature work from weakening the recovery path.

## 10. Immediate Next Action

`R0` and the lightweight public-source portion of `R1` are complete. The outputs are:

- `reports/Nikon ZR recovery boot paths.md`
- `docs/recovery/evidence-register.md`
- `docs/recovery/fault-model.md`
- `docs/recovery/boot-chain-map.md`
- `docs/recovery/update-path-map.md`
- `docs/recovery/boot-stage-manifest.json`

Gate A is **NOT SATISFIED**. No independent ZR recovery path is proven.

The next research gate is offline static analysis of already approved local inputs. That work ran in part on 2026-12-05. The result is `docs/recovery/static-analysis-r1.md` and section 9 of `docs/recovery/evidence-register.md`. The static gate mapped the Linux launch code in `eg`, the stock flash write routine, the Firmware Management framework and the `_tps`/`vr` consumers. It found that a loader stage below `eg` is in no package component and has no write function in the updater. It did not map the actor that releases core 3, the image of that loader, the Firmware Version parser, the update admission policy or settings persistence. No recovery selector was found. The open items are in section 12 of the result document.

**Update 2026-12-05:** Gate A is still **NOT SATISFIED**.

This status update grants no new permission. No research prototype, firmware modification, package operation, camera command, or hardware action is included. All safety gates remain unchanged.
