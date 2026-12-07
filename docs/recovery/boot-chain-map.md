# Nikon ZR Initial Boot-Chain Map

**Date:** 2026-11-30
**Scope:** Lightweight public-source R1, constrained by local ZR C 2.00 evidence
**Status:** The post-`eg` model is mapped. The cold reset chain, physical `eg` entry transition, and Linux launcher remain open. No independent recovery selector is known.

## 1. Evidence classes

- **[P] Physical ZR:** Direct evidence from the owner's ZR C 2.00 or Nikon ZR source package.
- **[E] Emulator:** Static C 2.00 analysis and execution in `zr-qemu`. This evidence does not prove cold physical behavior.
- **[H] Related-model hypothesis:** Public Z6III/Z7II evidence. It guides research only.
- **[U] Unknown:** The reviewed evidence does not resolve the block or transition.

Direct local ZR evidence controls conflicts. Linux on physical CPU `0x3` and the `pt1` map are **[P] CONFIRMED**, even though the scoped public sources alone leave those fields open. No Z6III address or behavior is copied into the ZR map.

## 2. Map at a glance

```text
[U] Cold reset / BootROM / immutable root
    |
    | [U] Reset vector, image, authentication, recovery interface
    v
[U] First writable stage / possible loader / write protection
    |
    | [U] Actor and physical transition into `eg`
    v
[E] `eg` image and entry model at VA 0x40160000
    |  [P] Physical R7 confirms image base and a separate entry candidate,
    |      but not the reset vector or the executed entry transition.
    v
[E] Flash boot stub + loader + header at VA 0x40168000
    |
    | [E] Copy selected regions; enable MMU; remap selected VAs to RAM;
    |     retain other code and `.rodata` as flash-XIP.
    v
[E] Four-core RTOS startup in `zr-qemu`
    |  CPUs 0–2 run RTOS idle paths.
    |  CPU 3 sleeps in the emulator service-core model.
    |
    | [U] Physical `li` loader, kernel/initramfs placement, command-line
    |     source, and core-3 release are not located.
    | [H] Z6III emulator evidence suggests RTOS releases Linux when ready.
    |     This is not a ZR physical fact.
    v
[P] Linux 4.14.313 on physical CPU 0x3, one Cortex-A53, `pt1` RAM map
    |
    | [P] Runtime services include `LaSecurity` and `/dev/nikon_ipcu`.
    v
[P] Mailbox + reserved shared-memory IPC with the real-time domain

[U] No proven branch from cold BootROM or a protected first stage
    to an independent recovery image when `eg` is invalid.
```

## 3. Stage register

| Stage | Label | ZR map and evidence boundary | Sources |
|---|---|---|---|
| **S00 — Cold BootROM** | **UNKNOWN [U]** | Entry address, immutable image, root key, verification policy, external boot interfaces, recovery trigger, and behavior with no valid OS are unknown. `zr-qemu` starts too late to answer these questions. | `docs/recovery-mode-research-plan.md`; [canonical ZR emulator repository](https://github.com/WonderLantern/zr-qemu); [ZR emulator architecture](https://github.com/WonderLantern/zr-qemu/blob/main/docs/architecture.md) |
| **S01 — First writable stage** | **UNKNOWN [U]** | Existence, location, size, mutability, protection, and update membership are unknown. A Z6III loader-before-EG model is [H] only. It supplies no ZR address or recovery proof. | `docs/recovery-mode-research-plan.md`; [Z6III research repository](https://github.com/Ran-ying/Z63); [Z6III emulator](https://github.com/WonderLantern/z63-qemu) |
| **S02 — `eg` image and entry model** | **CONFIRMED [E], partial [P]** | Static/emulator C 2.00 uses VA `0x40160000`. Physical R7 records image base `0x40160000`, size `0x597000`, code start `0x40168000`, and entry candidate `0x401691D0`. R7 does not establish the reset vector or the actual physical entry sequence. | `docs/zr-qemu-c200-inputs.md`; `.claude/memory/zr-linux-oss-source.md` |
| **S03 — `eg` loader and memory setup** | **CONFIRMED [E]** | The first 32 KiB is flash-only boot/loader code. The header at `eg + 0x8000` / VA `0x40168000` describes runtime regions. Loader `0x40161144` copies the header. Early setup enables EL1 MMU, 4 KiB granules, and 40-bit physical addresses. | `docs/open-gate-tables.md`; `docs/mmu-feasibility.md` |
| **S04 — Mixed XIP/RAM execution** | **CONFIRMED [E]** | Selected `.text` and initialized data are copied/remapped to RAM. Other `.text` and `.rodata` remain flash-only. The Firmware Version page at VA `0x405CE554` is in a flash-only `.text` gap. Runtime remap uses PTE updates, TLB invalidation, and instruction-cache maintenance. | `docs/open-gate-tables.md`; `docs/mmu-feasibility.md`; `docs/zr-qemu-c200-inputs.md` |
| **S05 — RTOS startup** | **CONFIRMED [E]** | C 2.00 starts a four-core SMP scheduler in `zr-qemu`, initializes application workers, checks resources, and reaches graphics/LCD setup. Later emulator runs reach the Firmware Version page. CPU 3 sleep is an emulator service-core behavior, not physical launch evidence. | `docs/zr-qemu-c200-boot.md`; `docs/pre-camera-readiness-report.md` |
| **S06 — Linux launch transition** | **UNKNOWN [U]** | The code that loads `li`, places the kernel/initramfs, supplies boot arguments, and releases physical core 3 is not located. The Z6III RTOS-ready release model is [H] only. | `docs/recovery-mode-research-plan.md`; `.claude/memory/zr-linux-kernel-log.md`; [Z6III emulator](https://github.com/WonderLantern/z63-qemu) |
| **S07 — Linux runtime** | **CONFIRMED [P]** | Physical CPU `0x3` runs one Cortex-A53 with kernel `4.14.313-ts-aarch64`. The `pt1` map gives Linux 212 MiB at `0xA08800000..0xA15C00000`. The kernel Image starts at bus `0xE08800000`. The retained initramfs starts at bus `0xE08E56000`. | `.claude/memory/zr-linux-kernel-log.md`; `.claude/memory/zr-linux-oss-source.md`; `.claude/memory/zr-linux-userland.md` |
| **S08 — RTOS/Linux IPC** | **CONFIRMED [P]** | Nikon source describes the mailbox. The physical reserved shared area begins at `0xA15C00000`, is 16,383 KiB, and holds 32 channel structures with `MASTER`, `FIFOLOCK`, and allocation records. `LaSecurity` opens `/dev/nikon_ipcu`. The exact package-decryption request format remains UNKNOWN. | `.claude/memory/zr-linux-oss-source.md`; `.claude/memory/zr-key-capture-route.md`; `.claude/memory/zr-linux-userland.md`; `docs/key-recovery-r5.md` |
| **S09 — Independent recovery selector** | **UNKNOWN [U]** | No button, card, USB, watchdog, crash counter, boot count, or alternate-slot selector is known before the main application. No protected recovery image is located. | `docs/recovery-mode-research-plan.md`; `.claude/memory/recovery-nikon-z.md`; `docs/recovery/fault-model.md` |

## 4. ZR C 2.00 memory map used by the chain

This table is not a complete physical flash partition map. It combines static/emulator `eg` addresses with physical RAM observations. The physical destinations of `ex`, `_tps`, `vr`, and `li` remain unknown.

| Region | Label | Address and role | Sources |
|---|---|---|---|
| Emulator main-image window | **CONFIRMED [E]** | `0x40000000..0x47FFFFFF`, 128 MiB. `zr-qemu` maps `eg` here. The service deny-list covers the same window, but neither fact supplies the full physical flash layout. | `notes/research/ARCHITECTURE.md`; `docs/service-command-table.md` |
| `eg` boot stub/loader | **CONFIRMED [E]** | VA `0x40160000..0x40168000`, first 32 KiB, flash-only. | `docs/open-gate-tables.md` |
| `eg` header/early code | **CONFIRMED [E]** | VA `0x40168000..0x4018D140`, copied to RAM `0xA18200000..0xA18225140`. | `docs/open-gate-tables.md` |
| Unremapped `.text` gap | **CONFIRMED [E]** | VA `0x4018D140..0x40200000`, flash-only. It includes the Firmware Version page path. | `docs/open-gate-tables.md`; `docs/zr-qemu-c200-inputs.md` |
| Main RAM-remapped `.text` | **CONFIRMED [E]** | Flash VA `0x40200000..0x41800000`, RAM copy `0xA16C00000..0xA18200000`. | `docs/open-gate-tables.md`; `docs/mmu-feasibility.md` |
| Flash `.text` tail and `.rodata` | **CONFIRMED [E]** | `.text` tail `0x41800000..0x41847000`; `.rodata` `0x41847000..0x450C3000`, 59,228,160 bytes, flash-only. | `docs/open-gate-tables.md` |
| Initialized data and runtime RAM | **CONFIRMED [E]** | C 2.00 `ram_base = 0xA02808000`; `.bss` and MMU tables are RAM-only runtime objects. The bus alias is `bus = RAM_VA + 0x400000000`. | `docs/zr-qemu-c200-inputs.md`; `docs/open-gate-tables.md` |
| External resources | **CONFIRMED [E], physical map UNKNOWN [U]** | Examples include item `0x09` at `0x46580000`, group `0x13` at `0x46DE0000`, and device parameters at `0x47E80000`. These inputs are separate from package `eg`. Their physical generation/update rules are unknown. | `docs/zr-qemu-c200-inputs.md` |
| Linux RAM | **CONFIRMED [P]** | `0xA08800000..0xA15C00000`, 212 MiB under `pt1`. Bus alias starts at `0xE08800000`. | `.claude/memory/zr-linux-oss-source.md`; `.claude/memory/zr-linux-kernel-log.md` |
| Reserved shared area | **CONFIRMED [P]** | Starts at `0xA15C00000`, size 16,383 KiB. Bus alias starts at `0xE15C00000`. | `.claude/memory/zr-linux-oss-source.md`; `.claude/memory/zr-key-capture-route.md` |
| Hardware mailbox | **CONFIRMED from ZR GPL source [P-source]** | `0x0C851000`; 8 channels, 8 mailboxes, nine 32-bit words per message. The separate physical shared-memory structures are confirmed by camera reads. | `.claude/memory/zr-linux-oss-source.md` |

## 5. Related-model hypotheses kept outside the ZR fact map

Public Z6III research supports a qualitative `loader → EG/RTOS → Linux` model. Its emulator reports RTOS releasing the Linux core after RTOS readiness. Its author reports separate body-MCU and controller components. These statements help choose static-analysis targets. They do not locate a ZR loader, prove a ZR recovery mode, or establish the ZR `_tps` role. ([Z6III emulator](https://github.com/WonderLantern/z63-qemu); [Z6III research repository](https://github.com/Ran-ying/Z63))

The Z7II project explicitly leaves cold BootROM and pre-component loader evidence open. Its TPJ work does not identify ZR `_tps`. Its component entry choices are emulator profile choices, not ZR physical reset evidence. ([Z7II CPU/board matrix](https://github.com/nightglasses/z7ii-qemu/blob/main/docs/startup/cpuboard.md); [Z7II architecture](https://github.com/nightglasses/z7ii-qemu/blob/main/docs/architecture.md))

## 6. Missing transitions and the next offline gate

The next offline static-analysis gate must resolve these questions in order:

1. Locate references to the `li` image, kernel/initramfs addresses, boot arguments, CPU `0x3`, and core-release/inter-processor interrupt paths in approved C 2.00 inputs.
2. Trace backward from the known `eg` entry/header to any available earlier-stage references. Record absent evidence rather than inventing a loader block.
3. Identify consumers and formats of `_tps` and `vr`. Keep `ex` as a separate MCU domain until its actual ZR interfaces are mapped.
4. Map early card detection and resource registration. Determine which failures occur before Firmware Version and USB service availability.
5. Locate watchdog, reset-reason, boot-count, crash-counter, button-strap, or alternate-image references. Static presence alone will not prove physical recovery.

This work ran in part on 2026-12-05; see section 7. The map does not approve new firmware reads, decryption, repacking, patches, camera commands, or hardware actions. Gate A remains **NOT SATISFIED**.

## 7. Static gate results (2026-12-05)

Detail: `docs/recovery/static-analysis-r1.md`. Offline static analysis of approved local inputs, ZR C 2.00.

| Stage | Change |
|---|---|
| **S01 — First writable stage** | Still **UNKNOWN [U]**, with one new fact. **CONFIRMED static:** the Firmware Management module `Loader` reads a version at flash VA `0x40002504`, below the `eg` image (`0x40160000`). No package component is placed there. The module has no program function. **INFERRED:** a loader stage exists below `eg`, and a stock update does not write it. Its code and its behavior with an invalid `eg` are in no approved input. |
| **S06 — Linux launch transition** | **CONFIRMED static:** the launch code is in `eg`. `0x40EA3D04` computes the initramfs address `0xA08E56000` and loads the two device trees. `0x40EA4104` formats the command line and stores three words at `0xA1D047FC8/D0/D8`. The boot entry `0xA02D4901C` clears the byte `0xA1D047FC0`, masks interrupts and jumps to the kernel. **UNKNOWN [U]:** the actor that starts core 3 at that entry. No pointer in `eg` points to it. |
| **S07 — Linux runtime** | No change. New fact: the `pt1` device tree in `li` has no watchdog, flash, PSCI, reset-reason or remoteproc node. |
| **S09 — Independent recovery selector** | Still **UNKNOWN [U]**. No button, card-boot, boot-count or crash-counter evidence was found in the reviewed inputs. `eg` has a debug command `watchdog`; its physical behavior is unknown. |

New rows for the memory table of section 4:

| Region | Label | Address and role |
|---|---|---|
| Flash-driver RAM copy | **CONFIRMED [E] + camera capture** | `0xA02D49000..0xA02D4B428`, RAM copy of the `eg` code at `0x45604000`. The camera capture of read D and the `eg` file are byte-identical. It holds the stock flash write routine and the Linux hand-off byte. |
| Flash controller | **CONFIRMED static, INFERRED role** | MMIO `0x0E007000`. The erase and program primitive `0xA02D4A120` writes there. |
| Linux hand-off block | **CONFIRMED static** | `0xA1D047FC0` (request byte), `0xA1D047FC8/D0/D8` (three words for the boot entry). |
| Flash write request | **CONFIRMED static** | `0xA04200980..0xA042009C4`, destination descriptor `0xA041FB6A8`. |
