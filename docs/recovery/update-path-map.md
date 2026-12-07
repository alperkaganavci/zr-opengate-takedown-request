# Nikon ZR Initial Update-Path Map

**Date:** 2026-11-30
**Scope:** Lightweight public-source R1 plus existing local ZR C 2.00 evidence
**Status:** The menu and parsing entry are mapped. Authenticity policy, version policy, component write order, activation, and interrupted-update behavior remain unknown. No update was executed by this research.

## 1. Confirmed entry and unknown transaction

```text
[CONFIRMED — official ZR]
Camera-formatted card + official `.bin` in card root
+ required Z-mount NIKKOR lens or FTZ II/FTZ adapter
    |
    v
[CONFIRMED — physical ZR C 2.00]
Normal application boot -> SETUP MENU -> Firmware version
    |
    v
[CONFIRMED — physical ZR C 2.00]
Card package detection / version-reading decryption
Package key material appears in shared memory before confirmation.
No Update selection and no firmware write occurred in the evidence run.
    |
    v
[CONFIRMED — physical ZR C 2.00]
Page actions: Done / Update (from memory card) / Delete firmware update files
    |
    v
[CONFIRMED STATIC, UNEXECUTED]
Update-from-card handler VA 0x405CEF0C
Confirmation handler VA 0x405CF500
    |
    v
[UNKNOWN]
Model/authenticity/integrity/version admission policy
    |
    v
[UNKNOWN]
Per-component destination, erase, program, verify, and activation order
    |
    v
[UNKNOWN]
Power-failure state, cleanup, retry, rollback metadata, and health commit

Conditional rollback:
A known-good official card helps only while Firmware version and package
admission still work. Loss of that path leaves Nikon authorized service as
the documented support channel. Its recovery mechanism is unknown.
```

## 2. Update-stage register

| Stage | Label | Evidence and boundary | Sources |
|---|---|---|---|
| **U00 — Official card preparation** | **CONFIRMED** | Nikon requires the update `.bin` in the root of a camera-formatted card. Nikon instructs the user to attach a Z-mount NIKKOR lens or FTZ II/FTZ adapter to avoid malfunction. | `.claude/memory/zr-firmware-versions.md`; [Nikon ZR Firmware 2.00](https://downloadcenter.nikonimglib.com/en/download/fw/611.html) |
| **U01 — Official version scope** | **CONFIRMED** | The C 2.00 page lists installed C 1.01–C 1.11 as update sources. It does not list C 2.00 as a source. It also does not state the result of a same-version installation attempt. | [Nikon ZR Firmware 2.00](https://downloadcenter.nikonimglib.com/en/download/fw/611.html) |
| **U02 — Normal menu entry** | **CONFIRMED** | The official path starts the camera normally and uses Setup → Firmware Version. A card file in the root is update input, not evidence of automatic card boot. | [Nikon ZR Firmware 2.00](https://downloadcenter.nikonimglib.com/en/download/fw/611.html); `docs/key-recovery-r5.md` |
| **U03 — Package detection and version parsing** | **CONFIRMED / INFERRED** | On the owner's C 2.00 camera, an official same-version card file caused package key material to appear in shared memory when the owner opened only Firmware Version. The page showed the version and update/delete actions. This confirms parsing/decryption before confirmation. The exact full verification scope is INFERRED only and remains open. | `docs/key-recovery-r5.md`; `.claude/memory/zr-key-capture-route.md` |
| **U04 — Linux crypto-service candidate** | **CONFIRMED interface / INFERRED request** | `LaSecurity` uses `/dev/nikon_ipcu`, shared-memory helpers, and AES/RSA/TPM functions. Key appearance after page entry is consistent with an RTOS-to-Linux package service. No instruction-level request trace or exact message format is established. | `.claude/memory/zr-linux-userland.md`; `.claude/memory/zr-linux-oss-source.md`; `docs/key-recovery-r5.md` |
| **U05 — Update selection and confirmation** | **CONFIRMED STATIC / UNEXECUTED** | Static C 2.00 analysis locates the selection handler at VA `0x405CEF0C` and confirmation handler at VA `0x405CF500`. Emulator runs reached Firmware Version with both tripwires armed and zero hits. These runs did not test admission or programming. | `docs/zr-qemu-c200-inputs.md`; `docs/pre-camera-readiness-report.md` |
| **U06 — Package format and integrity fields** | **CONFIRMED format** | The package has an RSA-wrapped key envelope, AES-256-CTR body encryption, component and whole-body CRC-16, and SHA-1 over plaintext body plus an unknown 8-byte suffix. H0 and a second 256-byte block are unresolved. | `.claude/memory/zr-container-layout.md` |
| **U07 — Authenticity and integrity enforcement** | **UNKNOWN** | The camera-side verification order and cryptographic policy are not mapped. CRCs provide error detection, not origin authentication. Encryption and RSA key wrapping do not alone prove image signatures or secure boot. Offline repacker consistency does not prove camera acceptance. | `.claude/memory/zr-container-layout.md`; [Fenestra repacker documentation](https://github.com/WonderLantern/Fenestra/blob/main/docs/repacker.md) |
| **U08 — TPM role** | **UNKNOWN** | Linux sees a TPM 2.0 on SPI and logs a self-test error/manual startup. `LaSecurity` exposes TPM functions. These facts do not establish measured boot, package authentication, rollback counters, or recovery. | `.claude/memory/zr-linux-kernel-log.md`; `.claude/memory/zr-linux-userland.md` |
| **U09 — Same-version and rollback admission** | **UNKNOWN** | Physical C 2.00 same-version parsing is confirmed. Same-version installation is not. ZR downgrade behavior is also unknown and is not planned. Z8 maintainer claims and general forward-only guidance do not resolve ZR policy. | `docs/key-recovery-r5.md`; `.claude/memory/recovery-nikon-z.md`; [NikonFirmwarePatch](https://github.com/XinmiaoZhao/NikonFirmwarePatch); [Nikon ZR Firmware 2.00](https://downloadcenter.nikonimglib.com/en/download/fw/611.html) |
| **U10 — Component write set** | **UNKNOWN** | All packages contain `ex`, `_tps`, `eg`, `vr`, and `li`. No source proves which components are always, conditionally, or never written. Physical destinations, comparisons, scratch use, fixed addresses, and stages outside the write set are unknown. | `.claude/memory/zr-container-layout.md`; `docs/recovery-mode-research-plan.md` |
| **U11 — Erase/program/verify/activation sequence** | **UNKNOWN** | No local or scoped public source traces per-component erase, program, readback, verification, activation, or cleanup. The 15 static NVM/flash/settings commit handlers are not an official-updater write map. | `docs/service-dispatcher.md`; `docs/recovery-mode-research-plan.md` |
| **U12 — External resources and settings** | **CONFIRMED inputs / UNKNOWN update semantics** | External flash resources are separate from package `eg`. Settings have runtime and persistent views, but physical storage and schema are unmapped. No evidence proves that an official update regenerates every resource or sanitizes settings. | `docs/zr-qemu-c200-inputs.md`; `.claude/memory/zr-service-mode-usb.md`; `notes/research/PITFALLS.md` |
| **U13 — Interrupted update** | **UNKNOWN** | Nikon warns against power/card/battery interruption and says an unsuccessful update can make the product inoperable. No ZR evidence establishes atomic replacement, A/B metadata, backup copies, resume, retry, or automatic fallback. Nikon directs the owner to authorized service after inoperability. | [Nikon Z-series update guide](https://download.nikonimglib.com/archive3/jFBMN00KI4Ix03x9LuU85FxJko41/Z-series_FirmUp_Win_En.pdf); [Nikon ZR Firmware 2.00](https://downloadcenter.nikonimglib.com/en/download/fw/611.html) |
| **U14 — Conditional stock rollback** | **INFERRED from confirmed entry conditions** | A known-good official package can serve as rollback only while Firmware Version remains accessible and the package is admitted. Z30/Z8 menu-based restoration and Z5 card-module removal are related-model examples, not ZR proof. No reviewed source demonstrates ZR recovery after loss of Firmware Version. | `.claude/memory/recovery-nikon-z.md`; [Wonder Lantern Z30](https://github.com/WonderLantern/wonder-lantern-z30); [NikonFirmwarePatch](https://github.com/XinmiaoZhao/NikonFirmwarePatch); [Wonder Lantern Z5](https://github.com/WonderLantern/wonder-lantern-z5) |

## 3. Conservative component set for any future recovery design

The current compatibility unit is one set containing `ex`, `_tps`, `eg`, `vr`, and `li`. Stable component bytes across C 1.10, C 1.11, and C 2.00 do not prove that a mixed set is safe. Package membership also does not prove that a stock update writes every member.

The external resource generation needs a separate binding to the same compatibility manifest. Nine stable resource descriptors do not establish content compatibility. The settings schema needs its own binding and migration rule. Settings restoration must remain separate from firmware-slot activation.

This is an **INFERRED conservative design rule**, not a discovered Nikon manifest. Sources: `docs/recovery-mode-research-plan.md`, `.claude/memory/zr-container-layout.md`, and `docs/zr-qemu-c200-inputs.md`.

## 4. Generic architecture references are not Nikon facts

The following patterns define future acceptance criteria only:

- **Android A/B:** Keep the old slot successful and bootable. Mark the target unbootable before writing it. Give a candidate bounded trials. Mark it successful only after defined health checks. Advance anti-rollback state after acceptance. A/B supplies fallback; it does not supply authentication by itself. ([Android A/B updates](https://source.android.com/docs/core/ota/ab); [Android Verified Boot](https://source.android.com/docs/security/features/verifiedboot))
- **Android non-A/B recovery:** A separate recovery system can repair normal partitions. That recovery is independent only if its own boot path and update protection survive normal-system failure. ([Android non-A/B updates](https://source.android.com/docs/core/ota/nonab))
- **TF-A:** An immutable BL1/root-key pattern can authenticate later stages. TBBR FWU can accept authenticated recovery images after firmware loss. These capabilities require platform implementation. TF-A does not prove that the ZR SoC has them. ([TF-A Trusted Board Boot](https://tf-a.docs.trustedfirmware.org/en/latest/design/trusted-board-boot.html); [TF-A Firmware Update](https://tf-a.docs.trustedfirmware.org/en/latest/components/firmware-update.html))
- **U-Boot FIT:** Signed configurations bind a selected set of images and prevent unintended mix-and-match combinations. FIT signatures alone do not supply A/B, power-fail-safe metadata, or anti-rollback. ([U-Boot FIT signatures](https://docs.u-boot.org/en/latest/usage/fit/signature.html))
- **Power-failure metadata:** Two records in different erase units need generations, validation, ordered writes, a final commit marker, readback, and storage-specific flush semantics. A CRC alone does not prove atomic persistence. ([littlefs metadata pairs](https://github.com/littlefs-project/littlefs/blob/master/DESIGN.md#metadata-pairs); [U-Boot environment implementation](https://raw.githubusercontent.com/u-boot/u-boot/master/env/common.c))

No ZR A/B slot, Verified Boot chain, TF-A stage, U-Boot bootcount, littlefs metadata, or protected recovery partition is established.

## 5. Next offline static-analysis gate

The next work must use already approved local inputs and stay offline. It ran in part on 2026-12-05; see section 6. The ordered targets are:

1. Trace Firmware Version parsing from the known page functions into package detection, IPC requests, `LaSecurity`, version display, and the two unexecuted update handlers.
2. Locate model, version, same-version, authenticity, digest, CRC, and rollback decisions. Record each decision as static evidence until it executes.
3. Trace confirmation into component selection and storage operations. Identify every destination, erase/program unit, verification readback, activation write, and cleanup action. Do not infer this sequence from the package directory.
4. Locate early card detection, resource-generation checks, settings reads/writes, and failure exits. Map which faults still permit Firmware Version.
5. Resolve `li` loading/core-3 launch and `_tps`/`vr` consumers so the update map and boot map use the same component dependency model.

This report does not approve any new camera command, firmware read, decryption, repack, patch, flash, or hardware step beyond existing permissions. Gate A remains **NOT SATISFIED**, and no independent ZR recovery path is proven.

## 6. Static gate results (2026-12-05)

Detail: `docs/recovery/static-analysis-r1.md`. Offline static analysis of approved local inputs, ZR C 2.00. No update was executed.

| Stage | Change |
|---|---|
| **U03 — Package detection and parsing** | **CONFIRMED static:** the package parser of Firmware Management is `0x4121A880` → `0x4121E318`. It reads a header of `0x260` or `0x20` bytes and matches 10 name patterns: `VR2210_`, `_TPS00`, `_GN`, `MI`, `MO`, `ST`, `SZ`, the `LI` name, the `EX` name and the `EG` name. For each match it calls the device function `f20`. The call from the Firmware Version page to this parser is not traced. |
| **U07 — Authenticity and integrity enforcement** | **NOT RUN.** No new fact. |
| **U09 — Same-version and rollback admission** | **NOT RUN.** No new fact. |
| **U10 — Component write set** | **CONFIRMED static:** Firmware Management has 21 device records and module tables; word 11 of a module table is the program function. The `Loader` module has no program function. The `Eg`, `Ex`, `Bvr`, `Tp` and `Linux` devices have program functions. `Bvr` and `Tp` hand the data to their own drivers. **INFERRED:** the result list of the parser has the order VR, TPS, LI, EX, EG (loop order). The consumer of the list is not traced, so the true write order is UNKNOWN. |
| **U11 — Erase/program/verify/activation sequence** | **CONFIRMED static:** the flash write routine `0xA02D4AEF4` writes in 128 KiB block units into the window `0x40000000..0x48000000`. It reads each block back (`0x8000` bytes), compares `0x20000` bytes, skips a block that is already equal and starts again at most 6 times. The erase and program primitive `0xA02D4A120` uses MMIO `0x0E007000`. The `Eg` program function pads the data with `0xFF` to the erase size before the request. **UNKNOWN:** the sequence for the other devices and the activation step. |
| **U13 — Interrupted update** | **CONFIRMED static:** the traced routine has no slot, bank, generation, boot-count or backup logic, and no "valid" marker after the data. **INFERRED:** a power loss can leave a block erased or half written. This agrees with the Nikon warning. The routine also ends in a deliberate endless loop; a reset after a write must come from outside this code (not verified). |
| **U14 — Conditional stock rollback** | No change. A loader stage below `eg` is in no package component and has no write function in the updater. Its behavior with an invalid `eg` is UNKNOWN, so it does not give an independent rollback path. |
