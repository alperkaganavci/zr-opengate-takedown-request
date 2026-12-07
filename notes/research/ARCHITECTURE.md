# Architecture Research

> Formerly `.planning/research/ARCHITECTURE.md`. Moved to `notes/` on 2026-12-05, when GSD was removed from the repository. The text is the original text.

**Domain:** Embedded Camera Firmware Reverse Engineering, Full-System QEMU Emulation, and ARM64 Binary Patching / Card-Loader Engineering (Nikon ZR Firmware C 2.00, EXPEED 7)
**Researched:** 2026-11-27
**Confidence:** HIGH (container, `zr-qemu` C 1.11 internals, `Fenestra`/`NLoader` protocols, and `z8opengate` mechanics verified directly from primary source); LOW/UNVERIFIED on ZR C 2.00 USB service-mode availability and C 2.00 internal symbol shifts until plaintext gate clears.

## Standard Architecture

### System Overview

```
┌──────────────────────────────────────────────────────────────────────────────┐
│                     UNTRACKED INPUT & GATE LAYER (LOCAL ONLY)                │
│  ┌────────────────────┐  ┌──────────────────────┐  ┌──────────────────────┐  │
│  │ firmware/          │  │ keys/ (Gate A/B)     │  │ captures/ (Gate C)   │  │
│  │ ZR__0111.bin       │  │ 48B AES-256-CTR + IV │  │ 0xa0_ base composite │  │
│  │ ZR__0200.bin       │  │ 8B SHA-1 suffix      │  │ 0xe16c_ alias dump   │  │
│  └─────────┬──────────┘  └──────────┬───────────┘  └──────────┬───────────┘  │
└────────────┼────────────────────────┼─────────────────────────┼──────────────┘
             │                        │ (Owner Approval Gate)   │
             ▼                        ▼                         ▼
┌──────────────────────────────────────────────────────────────────────────────┐
│                 1. CONTAINER & PLAINTEXT EXTRACTION LAYER                    │
│  ┌─────────────────────────┐  ┌──────────────────────┐  ┌─────────────────┐  │
│  │ tools/zr_container.py   │  │ Plaintext Unpacker   │  │ Service-Mode    │  │
│  │ Read-only header & CTR  │  │ AES-CTR + CRC-16     │  │ Read Spec       │  │
│  │ keystream XOR inspector │  │ -> C 1.11 & 2.00 MAIN│  │ (0x94FD/0x94FF) │  │
│  └────────────┬────────────┘  └──────────┬───────────┘  └────────┬────────┘  │
└───────────────┼──────────────────────────┼───────────────────────┼───────────┘
                │ (38.78% zero XOR bridge) │ payloads/             │
                ▼                          ▼                       ▼
┌──────────────────────────────────────────────────────────────────────────────┐
│             2. STATIC BINARY MAPPING LAYER (macOS Host: 24 GB RAM)           │
│  ┌─────────────────────────┐  ┌──────────────────────┐  ┌─────────────────┐  │
│  │ C 1.11 -> C 2.00        │  │ Ghidra 12.2 + REA    │  │ ZR C 2.00       │  │
│  │ Anchor & Window Matcher │─▶│ Headless AArch64     │─▶│ Profile Manifest│  │
│  │ (MCU, UI, DSID, Tables) │  │ (@ 0x40160000 XIP)   │  │ (TOML / JSON)   │  │
│  └─────────────────────────┘  └──────────────────────┘  └────────┬────────┘  │
└──────────────────────────────────────────────────────────────────┼───────────┘
                                                                   │
        ┌──────────────────────────────────────────────────────────┴───┐
        ▼                                                              ▼
┌───────────────────────────────────────┐  ┌───────────────────────────────────┐
│   3. PATCH & CARD-PAYLOAD BUILDER     │  │  4. LINUX EMULATOR HARNESS (VM)   │
│  ┌─────────────────────────────────┐  │  │  ┌─────────────────────────────┐  │
│  │ Stock-Byte & Zero-Slack Verifier│  │  │  │ nikon-zr-lab (QEMU 10.2.4)  │  │
│  ├─────────────────────────────────┤  │  │  │ 4x AArch64 @ 0x40160000     │  │
│  │ Stage A: XIP Cave + 5 Tables    │  │  │  │ 1 GiB Work RAM @ 0xa00000000│  │
│  │ Stage B: Thin XIP Gate Stubs    │──┼─▶│  │ Resource Loaders @ 0x465e.. │  │
│  │   + Card Payload (OPENGATE.BIN) │  │  │  │ Virtual exFAT NVMe Card     │  │
│  │   + SAFE_MODE / AUTOLOAD Guard  │  │  │  │ C 2.00 MCU Peer & Observers │  │
│  └────────────────┬────────────────┘  │  │  └──────────────┬──────────────┘  │
└───────────────────┼───────────────────┘  └─────────────────┼─────────────────┘
                    │                                        │
                    ▼                                        ▼
┌──────────────────────────────────────────────────────────────────────────────┐
│             5. PRE-FLASH QUALIFICATION & ROUND-TRIP GATE (v1 STOP)           │
│  ┌───────────────────────────────────┐  ┌─────────────────────────────────┐  │
│  │ Outer Container Verifier          │  │ Emulator Qualification Receipt  │  │
│  │ Stock ZR__0200.bin byte-exact     │  │ Boot + 3:2 R3D/N-RAW clip +     │  │
│  │ round-trip + custom CRC/SHA1/tail │  │ stock reset + Update Menu page  │  │
│  └───────────────────────────────────┘  └─────────────────────────────────┘  │
└──────────────────────────────────────────────────────────────────────────────┘
```

### Component Responsibilities

| Component | Responsibility | Typical Implementation |
|-----------|----------------|------------------------|
| **Container Inspector & Codec** | Inspects `[0x000, 0x280)` outer headers, proves shared AES-256-CTR keystream across `ZR__0111.bin` and `ZR__0200.bin`, unpacks component directories (`>16s4I`), verifies `crc_hqx` checksums, and performs byte-exact stock round-trip reconstruction before any custom repack. | Python 3.12 (`-I`) scripts in `tools/`, modeled on `tools/zr_container.py`, `Fenestra/host/zr_plain_container.py`, and `Fenestra/host/repack.py`. |
| **USB Service-Mode Spec & Allowlist** | Documents vendor PTP maintenance session (`0x94FD` with `0xF001`/`0xF002`) and bounded 1024-byte memory reads (`0x94FF` with `0xF032`), enforcing strict address-window allowlists, double-read consistency checks, and zero write/hardware opcodes (`0x94FE`, `0xF1xx`, `0xF2xx`). | Offline specification in `docs/` + non-executing protocol validator modeled on `NLoader/crates/nloader-camera/src/memory.rs`. Zero camera contact without separate per-command owner approval. |
| **Static Binary Mapper (C 1.11 -> C 2.00)** | Diffs C 1.11 vs. C 2.00 `MAIN` (starting from the shared keystream XOR map and known C 1.11 anchors), runs headless Ghidra 12.2 / REA 6.10.1 at `0x40160000`, and emits versioned JSON/TOML address profiles for both `zr-qemu` and the open-gate builder. | Python anchor matchers + `rea-agents@6.10.1` (`--provider ghidra --entry-point 0x40160000`) producing `profiles/zr_c200.json`. |
| **C 2.00 `zr-qemu` Harness (Linux VM)** | Runs unmodified and patched ZR C 2.00 `MAIN` on `nikon-zr-lab` (QEMU 10.2.4 overlay), reconstructs framed ROM resources (`0x465e0000..0x48000000`), paces synthetic MCU/shutter/menu waveforms, records to a virtual exFAT NVMe card, and verifies Firmware Update menu reachability. | Ubuntu Noble Linux guest on macOS (ext4 filesystem, >=40 GiB free) running adapted `zr-qemu` C 2.00 profile and Python QMP/GDB/plugin peers. |
| **Open-Gate Patch / Card-Loader Builder** | Verifies stock instruction preimages and zero-slack caves, relocates the five video frame-size/rate/menu tables for ZR's 6K sensor, compiles AArch64 hooks (`clang` + `ld.lld`), and emits either a Stage A XIP cave image (for rapid QEMU iteration) or Stage B Thin XIP Gate + card-resident `OPENGATE.BIN`. | Deterministic Python + LLVM bare-metal AArch64 build pipeline outputting into gitignored `build/` with JSON provenance manifests. |

## Recommended Project Structure

```
NIKONZR-REA/
├── .claude/memory/             # Durable Stage 0+ fact cards (MEMORY.md, handoff.md)
├── .planning/                  # GSD project state, research, roadmap, and phase plans
├── docs/                       # Tracked technical specs (service-mode spec, recovery checklist)
├── profiles/                   # Tracked, clean-room address/hash manifests (NO proprietary bytes)
│   ├── zr_c111_anchors.json    # Known C 1.11 reference coordinates for cross-version matching
│   ├── zr_c200_qemu.json       # C 2.00 MCU bindings, startup/video observer points, DSID getter
│   └── zr_c200_opengate.json   # C 2.00 5-table coordinates, XIP slack bounds, hook sites & preimages
├── tools/                      # Host Python 3.12 (-I) analysis, verification, and build scripts
│   ├── zr_container.py         # Existing read-only outer header & ciphertext XOR inspector
│   ├── container_codec.py      # Owner-gated unpacker + stock round-trip verifier (no embedded keys)
│   ├── binary_mapper.py        # C 1.11 -> C 2.00 normalized instruction-window & table locator
│   └── build_opengate.py       # Stock-byte-checked XIP cave / card-payload builder
├── loader/                     # Camera-side AArch64 assembly & freestanding C sources
│   ├── xip_gates.S             # Minimal 4-byte B/BL targets, SAFE_MODE check, stock fallbacks
│   ├── card_loader.c           # Bounded card reader + RX heap publisher + AUTOLOAD_PENDING guard
│   └── opengate_hooks.S        # ZR 6K 3:2 readout, menu, bitrate, AF geometry, playback fit hooks
├── qemu_adapter/               # Clean C 2.00 profile/observer overlays for Linux zr-qemu worktree
│   ├── profiles/               # C 2.00 preview, r3d, nraw-32, and update-menu test profiles
│   └── c200_bindings.py        # Drop-in C 2.00 replacement for hardcoded C 1.11 Python pins
├── tests/                      # Firmware-free unit tests (CRC-16, container framing, ARM64 encoding)
│
├── firmware/                   # [GITIGNORED] Official ZR__0111.bin, ZR__0200.bin
├── keys/                       # [GITIGNORED] User-supplied 48B AES-CTR material + 8B digest suffix
├── captures/                   # [GITIGNORED] Camera resource captures (0xa0_ composite, 0xe16c_ alias)
├── payloads/                   # [GITIGNORED] Extracted stock MAIN binaries (read-only chmod 444)
├── build/                      # [GITIGNORED] Candidate patched MAIN, OPENGATE.BIN, manifests
├── runs/                       # [GITIGNORED] Emulator logs, PPM screenshots, virtual exFAT cards
└── refs/                       # [GITIGNORED] Read-only reference clones (NEVER execute directly)
```

### Structure Rationale

- **Strict Tracked vs. Untracked Boundary:** Every directory holding Nikon binaries, keys, memory captures, patched images, or QEMU outputs (`firmware/`, `keys/`, `captures/`, `payloads/`, `build/`, `runs/`, `refs/`) stays `.gitignore`d per `AGENTS.md`. Tracked directories (`profiles/`, `tools/`, `loader/`, `qemu_adapter/`, `docs/`, `tests/`) contain only authored code, SHA-256 fingerprints, virtual addresses, and short 4-to-16-byte instruction preimage assertions.
- **Read-Only `refs/` Isolation:** Reference clones (`refs/zr-qemu`, `refs/Fenestra`, `refs/NLoader`, `refs/NikonFirmwarePatch`) are never executed in place. For the Linux emulator, `zr-qemu` is cloned or copied into an isolated Linux ext4 work directory inside the VM, and our tracked `qemu_adapter/` overlays apply cleanly on top of commit `a188b372`.
- **Separation of Binary Discovery from Patch Emission:** `tools/binary_mapper.py` writes declarative JSON profiles (`profiles/zr_c200_*.json`) consumed by both `qemu_adapter/` and `tools/build_opengate.py`. Neither the emulator harness nor the patcher embeds magic numbers in imperative code.

## Exact C 1.11 Pin Inventory in `zr-qemu` (Porting Surface to C 2.00)

Direct inspection of `refs/zr-qemu` reveals a critical architectural boundary: **the QEMU C hardware board (`qemu/nikon-z9-lab.c` and `qemu/nikon-zr-lab.c`) contains zero hardcoded C 1.11 SHA-256 hashes or C 1.11 PC traps.** All C 1.11 coupling lives in the Python host launcher, resource reconstructors, MCU/startup observers, and JSON profiles.

### 1. What Stays Unchanged in QEMU C Board Code

- `qemu/nikon-zr-lab.c`: Pure QOM subclass (`nikon-zr-lab` inheriting `nikon-z9-lab`) setting `default_ram_id = "zr.work-ram"`. Only `mc->desc` mentions `"C1.11"`.
- `qemu/nikon-z9-lab.c`: Maps `0x40000000` (`128 MiB` NOR/ROM `z9.main-image`), `0xa00000000` (`1024 MiB` work RAM), `0x800000000..0x900000000` (image DMA banks), `0x08200000..0x0821f000` (service/mailbox SRAM), GICv3 (`0x0d000000`), and DesignWare PCIe/NVMe. It loads `-kernel` at `rvbar = 0x40160000` (line `22733`, `23095`). The only ZR address passed into C is `serial8-write-clock-peer` / `serial-write-clock-peer` via CLI properties derived from `BINDINGS["serial_objects"]`.

### 2. Exact Python & JSON Files Pinning C 1.11 Identity and Addresses

| File in `refs/zr-qemu/` | Hardcoded C 1.11 Pin(s) | Role & C 2.00 Adaptation Required |
|-------------------------|-------------------------|-----------------------------------|
| `tools/zr/probe.py` | `MAIN_SHA = '9ac53c08...'` (line 11) | Root SHA-256 check imported across all `tools/zr/*.py` modules; parameterize by firmware profile (`1.11` vs `2.00`). |
| `tools/zr/probe_zr_boot.py` | `MAIN_BYTES = 88157349`, `ENTRY = 0x40160000` | Verify `ENTRY = 0x40160000` holds in C 2.00; update `MAIN_BYTES` to C 2.00 payload byte length. |
| `tools/zr/zr_data_registry.py` | `PROFILES['9ac53c08...'] = ('1.11', 0x41205a4c, '5fd0487d...')` (and `1.10` at `0x41205a64`) | Scalar DSID setting getter. Once the C 2.00 getter address is located (note only a `0x18`-byte shift between `1.10` and `1.11`), `Registry` automatically extracts `groups`, `descriptors`, and `methods` from its `MOVZ`/`MOVK` instructions and `eDSID_` anchor strings (`firmware_diagnostic_names.py`). |
| `tools/zr/zr_mcu_bindings.py` | `BINDINGS` dict: 14 code PCs (`0x40e14fc8`..`0x4137d340`) + 3 RAM addresses (`serial_objects=0xa02808780`, `tx_state=0xa0304f718`, `config_callback=0xa057b7658`) | **Blocking for boot/UI:** Hardware breakpoints that clock emulated SPI/MCU TX/RX FIFOs and deliver power/mode/lens frames. Must be re-matched in C 2.00 via 32-word normalized instruction windows. |
| `tools/zr/probe_zr_mcu.py` | GPIO slots (`0xa0304f740/748/700`, map `0xa02e611c0`), TCB globals (`0xa057e2200/300`, `0x40f42204`, `0x401898cc`), worker objects (`0xa02835600/730`), app state (`0xa0282f4b8`), battery PC (`0x40ed141c`), mode/recording RAM (`0xa030f9fe8`, `0xa03e3d5a8`) | Core session runner. Separates into **boot-critical** (`validate_gpio`, `generic_worker_objects`, `power_event_consumer`, `battery_native` at `0x40ed141c`) vs. **stop-time diagnostic snapshots** (app/mode/TCB captures). |
| `tools/zr/zr_device_parameter_input.py`, `zr_resource_group_input.py`, `zr_resource_integrity_input.py`, `zr_orientation_input.py`, `zr_resource0c_input.py` | `BASE_SHA='966d6f64...'`, `MANIFEST_SHA='410ce785...'`, `CAPTURE_SHA='a65ef7a7...'`; item table `0xa029414a8`, group table `0xa02942798`, item9 default `0x442b81aa`; `MAIN` header offsets `0x80d0` (`ram_size`), `0x80d8` (`ram_base`), `0x8148` (`file_base`) | Cross-checks captured V1.10/C1.11 resources against `MAIN`'s initialized RAM segment, appends `0xff` padding + synthetic `ENDM`, and attaches QEMU `-device loader,addr=0x465e0000..0x47e80000`. Must update item/group table RAM base and `item9` ROM source address for C 2.00, and verify whether C 2.00 static resource descriptors still match existing captures or C 2.00 captures. |
| `tools/zr/zr_ui_language_input.py` | `CACHE=0xa03fd1768`, `INIT=0x403fd95c`, `SETTER=0x4033a034`, `LOCALE=0xa030faed8`, descriptor offsets `0x4430a868`, `0x442e7948`, `0x42bddd24` | Sets cached language to English (code `4`) at paused init breakpoint. Re-locate via DSID descriptor table in C 2.00. |
| `tools/zr/observe_zr_startup.py` | `POINTS` dict (~180 diagnostic PCs), `ui_menu_key_handler` (`0x405284ec` / `0x405285e0`), `ui_mode_key_consumer` (`0x40f398f8`), `fault_cpu_exception_context` (`0x40e033f0`), ready bitmap (`0xa03e461a0`) | Note that most `POINTS` are diagnostic trace stops; **only** `fault_cpu_exception_context`, `ui_menu_key_handler`, `ui_mode_key_consumer`, `ui_view_*`, and `ui_worker_*` actively gate key-sequence pacing! |
| `tools/zr/zr_recording_pacing.py` & `zr_video_callbacks.py` | `FIRMWARE='9ac53c08...'`, `parent=0xa0282f4b8`, `ACTOR=0xa02830858` (`0x40f729cc`), state3 actor `0xa02830148` (`0x40f71bb0`), start/stop callbacks (`0x40f72f2c`, `0x40f72f80`) | **Blocking for `main10`/`r3d` recording profiles:** Paces 30-second video recording START/STOP transitions and detects early recording errors. |
| `tools/zr/profiles/*.json` & `tools/recording_files.py` & `tools/audit_native_nef.py` | `firmware_sha256` / `main_sha256`, `mode_ready_ppm_sha256` (`48e0e879...`), `mode_keys` UP/DOWN counts, `zr-video-raw-banks-bindings.json` lifecycle points | Menu navigation key recipes and expected PPM screen hashes will change if C 2.00 adds/reorders menu items (C 2.00 added new video/UI features) or changes the version string on screen. Prefer focus/highlight gates (`mode_focus_after_state`) over brittle full-frame PPM SHA-256 hashes where possible. |

## Architectural Patterns

### Pattern 1: Dual-Path Plaintext Acquisition & Shared-Keystream Differential Bridge

**What:** Acquire C 2.00 `MAIN` and ROM resource inputs through one of two strictly gated paths while exploiting the Stage 0 finding that `ZR__0111.bin` and `ZR__0200.bin` reuse the exact same AES-256-CTR keystream:
1. **Path A/B (Container Keystream Path):** Given the 48-byte `(AES-256 key || 16-byte initial counter)` for *any* ZR version (or an exact plaintext of C 1.11 `MAIN` at its known container offset), `ZR__0200.bin` decrypts immediately because `Plain_0200 = Cipher_0200 XOR Keystream` and `Cipher_0111 XOR Cipher_0200 == Plain_0111 XOR Plain_0200` (38.78% identical bytes across 117.16 MB). However, container decryption alone yields `MAIN` (`eg2210_0200*.b`), **not** the camera's separate flash resource partitions (`group 0x13` fonts/icons at `0x46de0000`, `0x64` device params at `0x47e80000`, `0x0c` sequence data at `0x465e0000`) required by `zr-qemu` for native UI rendering.
2. **Path C (Allowlisted Read-Only USB Service Mode):** As verified in `NLoader/crates/nloader-camera/src/memory_wire.rs` and `Fenestra` issue #16, EXPEED 7 maintenance mode over standard USB PTP uses:
   - `0x1001` (`GetDeviceInfo`), `0x1002` (`OpenSession`, param `[1]`)
   - `0x94FD` (`CONTROL`, params `[0xF001, 0, 0, 0, 0]`) -> enter internal mode
   - `0x94FF` (`READ`, params `[0xF032, addr_lo32, addr_hi32, len (1..=1024), 0]`) -> read memory with immediate repeat-read consistency check
   - `0x94FD` (`[0xF002, 0, 0, 0, 0]`) + `0x1003` (`CloseSession`) -> cleanup

**When to use:** Path A/B is always preferred for byte-clean `MAIN` extraction and outer-container repacking; Path C is the fallback or supplement for camera resource regions (`0xa00000000..0xa16bff000` metadata and `0xe16c00000..0xe2a874400` alias) if external captures are unavailable and if C 2.00 still supports `0xF001`/`0xF032` (requires separate owner approval per `AGENTS.md` Rule 3).

**Trade-offs:**
- Path A/B has zero camera contact risk, but still needs `--resources` captures for `zr-qemu` UI rendering.
- Path C can supply runtime resource captures directly from the owner's camera, **but** reading an unmapped address hangs USB until power-cycle, `0xF001` can alter active camera mode (`capture.rs` line 97), and `0x94FE` (`0xF033`) / `0xF1xx` / `0xF2xx` must be hard-blocked in code. If C 2.00 `MAIN` is already decrypted via Path A/B first, we can inspect C 2.00's `0xF032` range-check handler in Ghidra *before* ever sending a USB packet to prove allowed address windows!

### Pattern 2: Anchor-First Binary Mapping (`C 1.11 -> C 2.00` + `Z 8 -> ZR`)

**What:** Never search an 88 MB raw ARM64 binary blindly. Use a two-axis automated + REA/Ghidra locator pipeline:
1. **Cross-Version Axis (`ZR C 1.11 -> ZR C 2.00` for `zr-qemu`):** Mask out PC-relative immediates (`ADRP`, `ADD`, `B`, `BL`, `LDR` literal) over 32-instruction windows around each known C 1.11 function in `zr_mcu_bindings.py`, `probe_zr_mcu.py`, `observe_zr_startup.py`, and `zr_video_callbacks.py`, plus `MAIN`'s `0x8000` segment header (`0x80d0` RAM size, `0x80d8` RAM base, `0x8148` file offset) and `eDSID_` ASCII diagnostic table (`firmware_diagnostic_names.py`).
2. **Feature Axis (`Z 8 C 3.11 -> ZR C 2.00` for Open-Gate):** Locate **Table 5 (24-byte rate/bitrate records: `<HH3IQ` = `width, height, fps_num, fps_den, reserved, bps`)** first in C 2.00 `MAIN` by scanning for ZR's known stock 6K / 4K rational frame rates (`60000/1001`, `30000/1001`, `25000/1000`, `24000/1001`) paired with ZR 6K coded dimensions (`~6048x3402` / `6016x3384` class). Follow XREFs in Ghidra/REA from Table 5's reader functions to locate:
   - **Table 1:** Frame-size menu mapping (`24` bytes/row)
   - **Table 2:** Row table (`44` bytes/row = `11` u32 words, verified identical record size in `NLoader` `96/80/44/32` and `z8opengate`)
   - **Table 3:** Event pointer array (`8` bytes/row)
   - **Table 4:** Frame-size page record (`80` bytes, row count at `+32`, row/event pointers at `+16`)
   - **ZR Sensor Readout Plans:** Trace from the recording pipeline (`driver_hook`, `plan_height_hook`, `size_hook`, `nrmt_hook` / R3D NE & N-RAW metadata writers) to extract ZR's native 3:2 full-sensor readout plan (6016x4016 class; note ZR photo mode already reads full 3:2 6048x4032 RAW in `probe_zr_mcu.py` line 955!).

### Pattern 3: Patch vs. Card-Loader Architecture (Trade-Off Comparison & Staged Hybrid Recommendation)

A central architectural decision for Milestone v1 (`PROJECT.md` Key Decision #6) is how open-gate code and tables are packaged and executed on ZR C 2.00. Primary source inspection of `z8opengate`, `Fenestra`, `NLoader`, and `zr-qemu` exposes two hard hardware/emulator constraints that govern this choice:

1. **ARM64 Direct Branch Limit (`±128 MiB`):** `MAIN` executes in the `0x40160000..0x45000000` XIP region, whereas allocatable guest work RAM lives at `0xa00000000..0xa40000000` (**~24 GiB away**). A single 4-byte `B` or `BL` instruction at a mid-function hook site in `MAIN` *cannot* branch directly to card-loaded code in `0xa0_` RAM; it *must* land inside an XIP code cave within `0x40000000..0x48000000`.
2. **16-Byte Detour & NOR ROM Constraint:** `NLoader` (`core/hook.c`) attempts runtime code patching from card extensions by writing a 16-byte absolute detour (`LDR X16, [PC, #8]; BR X16; .quad handler`) through a writable DRAM alias. However:
   - Overwriting 4 consecutive instructions (`16` bytes) is **illegal** whenever any of those 4 instructions is `ADR`, `ADRP`, `B`, `BL`, `B.cond`, `CBZ`, `TBZ`, or literal `LDR` (`hook.c` lines 104–119) — which disqualifies a large fraction of `z8opengate`'s ~106 mid-function hook sites (`sites.py`).
   - In `zr-qemu` (`nikon-z9-lab.c` line 22685), `0x40000000` is backed by a read-only NOR ROM device (`nor_window_ops`), **not** a `0xa0_` DRAM alias; runtime writes to `MAIN` without NOR erase/program commands fault immediately with `Z9_UNKNOWN`.
   - Meanwhile, `Fenestra`'s dynamic hook VM (`src/hooks.c`) only intercepts writable 8-byte RAM function-pointer tables (`FX_BIND_TABLE`), requires porting ~55 RTOS/MMU/UI/PTP bindings (`platform_profiles.py`), and carries an active upstream brick warning on ZR C 1.10.

#### Architecture Comparison Matrix

| Criterion | Option A: Static XIP Code-Cave Patch (`z8opengate` style) | Option B: Full Extension Framework Port (`Fenestra` / `NLoader`) | Option C (Recommended Target): Thin XIP Gate Trampolines + Card Payload (`OPENGATE.BIN`) |
|-----------|-----------------------------------------------------------|------------------------------------------------------------------|------------------------------------------------------------------------------------------|
| **Onboard `MAIN` Footprint** | Medium (~32–64 KiB in verified XIP zero-slack + ~106 4-byte `B`/`BL` sites + relocated tables) | Large (~60+ C/ASM runtime files, custom Setup pages, MMU/task/UI/PTP subsystems) | Minimal (~2–4 KiB XIP loader + tiny 16-byte passive XIP gate stubs in zero-slack + 4-byte `B`/`BL` sites) |
| **Mid-Function 4-Byte Hook Compatibility** | **Yes** — 4-byte `B`/`BL` reaches XIP cave directly within ±128 MiB | **No** — `Fenestra` only hooks RAM pointer tables; `NLoader` needs 16-byte 4-insn movable windows | **Yes** — 4-byte `B`/`BL` hits XIP gate stub (`±128 MiB`), which indirects via RAM pointer to `0xa0_` card payload |
| **`zr-qemu` Compatibility (`nor-model=on`)** | **Native** — XIP cave is part of `MAIN` loaded at `0x40160000` | **Partial / Divergent** — `NLoader` DRAM code-alias writes fail against `zr-qemu` NOR ROM | **Native** — XIP stubs live in `MAIN`; `OPENGATE.BIN` loads from `zr-qemu`'s virtual exFAT NVMe card (`capture-card.raw`) into `0xa0_` RAM |
| **Physical Card-Eject Recovery Kill-Switch** | **No** — code is always present in `MAIN` (relies on `OG_FLAG` / photo-mode switch recovery) | **Yes** — `SAFE_MODE` / auto-activate off skips card modules (though core UI/PTP hooks still run) | **Yes** — removing card or placing `A:\ZROG\SAFE_MODE` leaves RAM dispatch pointer `NULL`; every XIP stub executes stock instruction and returns |
| **Iteration Cycle for Hook/Table Fixes** | Requires reflashing `ZR__0200.bin` for every fix layer (E1..E4, AF, playback) | Update `.wlm`/`.nlp` on card (if hook sites don't need new XIP patches) | Update `A:\ZROG\OPENGATE.BIN` on card for any table, bitrate, UI, AF, or handler logic tweak; reflash only if adding a new `MAIN` hook site |
| **RTOS / MMU Binding Surface Required** | **Zero** — pure instruction/table level | **50–60+ functions & tables** (high port effort and bug surface) | **~6 functions** (`card.open/read/close`, `memory.allocate`, `mmu.context.protect`, `mmu.invalidate-all` + cache clean/inval) |

#### Recommended Two-Stage Implementation Strategy

1. **Stage A (Emulator Prototype — Static XIP Cave):** First bring up ZR 3:2 open-gate in `zr-qemu` using a direct `z8opengate`-style XIP cave (`build_opengate.py --mode xip-static`). This isolates video pipeline, sensor readout, R3D NE / N-RAW container, and menu table variables from MMU/heap/card-loading mechanics during initial QEMU debugging.
2. **Stage B (Pre-Gate Qualification — Thin XIP Gate + Card Payload):** Once the 5 tables and hook handlers pass clip recording in `zr-qemu`, factor the handlers and relocated tables into `A:\ZROG\OPENGATE.BIN` loaded into an RX/RW heap allocation, leaving only:
   - Passive XIP gate stubs in `MAIN` slack that test a single atomic `og_dispatch_ready` flag/pointer in RAM and execute the displaced stock instruction when `0`.
   - A `Fenestra`/`NLoader`-style **boot crash guard** (`A:\ZROG\AUTOLOAD_PENDING` written before payload activation and cleared on clean shutdown/menu entry, plus `A:\ZROG\SAFE_MODE` check) so any abnormal crash automatically disables card loading on the next power-on.

```armasm
/* Pattern 3: Thin XIP Gate Stub (lives in verified MAIN zero-slack @ 0x4096xxxx) */
og_plan_height_gate:
    adrp    x16, og_ram_dispatch_slot      /* Wait: >4 GiB RAM uses literal load */
    ldr     x16, .Lslot_plan_height        /* 0xa0xxxxxx slot in loader BSS/state */
    ldr     x16, [x16]                     /* NULL when card absent or SAFE_MODE  */
    cbz     x16, .Lstock_plan_height
    br      x16                            /* Jump to card payload in 0xa0_ RX RAM */
.Lstock_plan_height:
    mov     w9, #0x122c                    /* Verified displaced stock instruction */
    b       original_resume_addr
```

### Pattern 4: Independent Outer-Container Round-Trip Verification

**What:** Because `zr-qemu` loads decrypted `MAIN` directly (`-kernel` at `0x40160000`) and bypasses Nikon's on-camera flash updater, outer `.bin` container generation **cannot** be validated by booting `MAIN` in QEMU. Instead, inspect `Fenestra/host/repack.py` (lines 63–90):
- For custom builds on ZR (`--release custom`), `ZR__0200.bin` bytes `[0x000, 0x240)` — including `H0` (`[0x000, 0x020)`), the **original RSA-2048 PKCS#1 v1.5 wrapped key envelope** (`[0x020, 0x120)`), the unknown block (`[0x120, 0x220)`), and `H0 reversed` (`[0x220, 0x240)`) — **are preserved unchanged** because the body is re-encrypted under the exact same 48-byte `(AES-256 key || IV)` already wrapped in `[0x020, 0x120)`!
- Only two secret inputs are strictly required to unpack and custom-repack `ZR__0200.bin`: the **48-byte AES-CTR key+IV** and the **8-byte SHA-1 digest suffix** (an RSA-2048 public key is only needed if re-wrapping a new PKCS#1 envelope with custom padding as in `Fenestra` `r3`).
- **Mandatory Gate Proof:** Before touching any modified `MAIN`, `tools/container_codec.py` must decode stock `ZR__0200.bin` -> verify all component `crc_hqx` and whole-body `crc_hqx` -> re-serialize stock `MAIN` without edits -> recompute `SHA-1(body || suffix)` at `[0x240, 0x254)` and `zr_tail(digest)` at `[0x254, 0x260)` -> re-encrypt `[0x280, end)` -> and assert `SHA256(rebuilt_stock) == SHA256(ZR__0200.bin)` across all ~117 MB!

## Data Flow

### End-to-End Engineering Pipeline & Memory Apertures

```
[ZR__0111.bin] ──┐ (tools/zr_container.py: shared CTR keystream XOR map)
                 ├──▶ [Plaintext Gate (Owner Approval)]
[ZR__0200.bin] ──┘         │
                           ├─▶ Path A/B (48B key+IV + 8B suffix) ──▶ Stock C 2.00 MAIN (~88 MB)
                           └─▶ Path C (USB 0xF001/0xF032 allowlist) ──▶ Resource Captures
                                                                          │
    ┌─────────────────────────────────────────────────────────────────────┘
    ▼
[Ghidra 12.2 / REA + Binary Mapper]
    ├── Diffs C 1.11 vs C 2.00 instruction windows ──▶ profiles/zr_c200_qemu.json
    └── Locates Table 5 -> Tables 1..4 -> ~106 sites ─▶ profiles/zr_c200_opengate.json
                                                               │
    ┌──────────────────────────────────────────────────────────┘
    ▼
[Linux VM: zr-qemu (nikon-zr-lab)]
    ├── 0x40000000..0x48000000 (128 MiB NOR/ROM Window)
    │     ├── 0x40160000: Stock or Patched C 2.00 MAIN (-kernel)
    │     │     └── 0x409xxxxx: Verified Zero-Slack XIP Caves / Gate Stubs
    │     ├── 0x465e0000: Resource 0x0c (+ 0xff pad + gen0 + ENDM) (-device loader)
    │     ├── 0x46de0000: Resource Group 0x13 fonts/icons (+ ENDM) (-device loader)
    │     └── 0x47e80000: Resource 0x64 device params (+ ENDM)     (-device loader)
    ├── 0x800000000..0x900000000: Image/RAW DMA Banks (NZ9RAW1 6016x4016 14-bit RGGB)
    ├── 0xa00000000..0xa40000000: 1 GiB Work RAM (Initialized from MAIN @ 0x80d8/0x8148;
    │                             hosts card-loaded OPENGATE.BIN RX/RW heap blocks)
    └── dw-pcie -> NVMe (capture-card.raw exFAT)
          ├── Reads:  A:\ZROG\SAFE_MODE, A:\ZROG\OPENGATE.BIN
          └── Writes: Recorded 3:2 R3D NE / N-RAW clips -> Host full-file decode audit
```

### Key Data Flows & Explicit Blocking Gates

1. **Gate 1 — Owner Per-Action Approval Gate (`AGENTS.md` Rules 1–3):** Decrypting `ZR__0200.bin`, patching `MAIN`, repacking a `.bin` container, or sending *any* USB/PTP command (including `GetDeviceInfo` or `0xF032` read) each require separate explicit owner approval. Offline tooling, read-only specs, Linux VM setup, and synthetic tests proceed without blocking on Gate 1.
2. **Gate 2 — Plaintext `MAIN` + Camera Resource Gate:** Blocks C 2.00 address extraction, stock C 2.00 QEMU boot, and open-gate table discovery. Note the **split input requirement**:
   - Ghidra/REA table & hook mapping only needs **C 2.00 `MAIN`**.
   - Full `zr-qemu` UI/menu/recording qualification needs **C 2.00 `MAIN` PLUS compatible `--resources` captures** (`0xa00000000-a16bff000` composite metadata + `0xe16c00000-e2a874400` resource content).
3. **Gate 3 — Stock C 2.00 QEMU Baseline Gate:** Stock, unmodified C 2.00 `MAIN` must boot in `zr-qemu`, render live view, record a stock 16:9 R3D NE / N-RAW clip, and navigate to the **Setup -> Firmware version / Update** page *before* any open-gate patch bytes are tested. Otherwise emulator porting bugs would be misdiagnosed as open-gate patch bugs.
4. **Gate 4 — Outer Container Secrets & Pre-Flash Recovery Gate (Milestone v1 Terminal Boundary):** Requires the 48-byte AES-CTR key+IV + 8-byte SHA-1 suffix for byte-exact stock `ZR__0200.bin` round-trip proof, plus QEMU verification that patched C 2.00 boots with and without the card payload, resets custom 3:2 movie settings cleanly to stock values (`FEN-CASE-0001` prevention), and reaches the Firmware Update screen. Milestone v1 stops here.

## Build Order & Roadmap Phase Implications

Hard data dependencies dictate a **two-track start followed by a strictly linear post-gate pipeline**:

```
[Phase 1: Host Lab, REA Setup & Service-Mode Read-Only Spec] ──┐
                                                               ├──▶ [Gate: Plaintext C 2.00 MAIN + Resources]
[Phase 2: Linux VM & Stock zr-qemu Build + Synthetic Tests]  ──┘                     │
                                                                                     ▼
                                                [Phase 3: Plaintext Unpack & C 1.11->C 2.00 Binary Mapping]
                                                   │                                         │
                                                   ▼ (zr_c200_qemu.json)                     ▼ (zr_c200_opengate.json)
                                      [Phase 4: Stock C 2.00 zr-qemu Bring-Up]    [Phase 5A: Open-Gate Table & Hook Prep]
                                                   │                                         │
                                                   └────────────────────┬────────────────────┘
                                                                        ▼
                                      [Phase 5B: ZR C 2.00 Open-Gate Patch + Card Payload Qualification in QEMU]
                                                                        │
                                                                        ▼
                                      [Phase 6: Outer-Container Round-Trip Verifier & Pre-Flash Safety Gate]
```

### Suggested Phase Breakdown for `ROADMAP.md`

1. **Phase 1: Offline Tooling Readiness & USB Service-Mode Specification (Pre-Gate, Parallelizable)**
   - Register `rea-agents@6.10.1` for Antigravity, benchmark Ghidra 12.2 headless analysis memory footprint on an ~88 MB synthetic/reference raw ARM64 image within the 24 GB Mac RAM budget, and write the zero-contact ZR USB service-mode (`0x94FD`/`0x94FF`, `0xF001`/`0xF032`/`0xF002`) specification and C 2.00 risk dossier.
2. **Phase 2: Linux Emulator Host & Firmware-Free `zr-qemu` Build (Pre-Gate, Parallelizable)**
   - Select and provision the macOS Linux VM runtime (evaluating OrbStack / Lima / UTM for ARM64/x86_64 toolchain compatibility, ext4 I/O speed, `libfuse2` support for `--deduplicated-card`, and >=40 GiB disk headroom), compile `zr-qemu` (QEMU 10.2.4 + overlays + `x264`/`x265`/HE codec), and pass `bash tests/run.sh` firmware-free tests.
3. **Phase 3: Plaintext C 2.00 Acquisition & Ghidra/REA Binary Mapping (Post-Gate)**
   - Resolve the plaintext/resource gate (with explicit owner approval for any decrypt or read-only dump action), extract C 2.00 `MAIN`, verify segment headers (`0x8000`) and zero-slack caves, map all C 1.11->C 2.00 `zr-qemu` bindings (`zr_c200_qemu.json`), and map ZR C 2.00's five video tables, 6K 3:2 sensor readout plans, and hook sites (`zr_c200_opengate.json`).
4. **Phase 4: Stock ZR C 2.00 `zr-qemu` Bring-Up & Update-Page Baseline**
   - Apply `zr_c200_qemu.json` to `qemu_adapter/`, verify resource framing compatibility (`ENDM` loaders at `0x465e0000..0x47e80000`), boot unmodified stock C 2.00 `MAIN` to English live view, pass stock R3D NE / Main10 recording cycles, and script navigation into Setup -> Firmware Version/Update as our regression oracle.
5. **Phase 5: Open-Gate 3:2 Implementation, Card-Payload Split & QEMU Qualification**
   - Build the stock-byte-verified 3:2 patch (Stage A XIP cave prototype -> Stage B Thin XIP Gate + `A:\ZROG\OPENGATE.BIN` card payload + `SAFE_MODE`/`AUTOLOAD_PENDING` guard), and qualify in `zr-qemu`: (a) card-absent cold boot = 100% stock behavior, (b) card-present 3:2 open-gate selection & valid clip decode, (c) photo/video switch & stock settings reset without boot-loop (`FEN-CASE-0001` check), and (d) Firmware Update menu reachability.
6. **Phase 6: Byte-Exact Container Round-Trip Verifier & Pre-Flash Recovery Gate**
   - Prove byte-identical round-trip reconstruction of stock `ZR__0200.bin` (`100%` SHA-256 match), verify custom `.bin` / `.fxpatch` integrity checks (fixed package byte length, unchanged non-`MAIN` components, valid `crc_hqx`, SHA-1 + 8-byte suffix, 12-byte LCG tail), and assemble the final owner recovery & flash-readiness dossier (stopping before physical flash).

## Scaling & Host Resource Considerations

| Bottleneck on 24 GB Apple Silicon Mac | Impact if Unmanaged | Architectural Mitigation |
|---------------------------------------|---------------------|--------------------------|
| **Concurrent JVM (Ghidra 12.2) + Linux VM (QEMU)** | Headless Ghidra decompiling an ~88 MB raw ARM64 image consumes 8–14 GB RSS; Linux VM + QEMU (`1 GiB` work RAM + image DMA banks + host codecs) consumes 4–8 GB RSS -> swap thrashing or OOM. | Enforce `AGENTS.md` single-heavy-job rule: check `memory_pressure`, `vm.swapusage`, and `ps` before starting either job; stop the Linux VM (or suspend QEMU) while running Ghidra headless analysis, and persist all discovered facts into `profiles/*.json` so QEMU never runs alongside Ghidra. |
| **R3D / N-RAW Virtual Card Disk Growth** | Two 30-second 6K R3D clips require ~28 GB on a 32/64 GiB virtual exFAT NVMe image (`~40 GiB` free space per run). | Store Linux VM disk on ext4, enable `zr-qemu`'s `--deduplicated-card` (`libfuse2` + `fusepy` 4 KiB SQLite page deduplication) for functional workflow tests, and clean up superseded `runs/` directories promptly. |
| **Cross-Filesystem Latency (macOS VirtioFS vs. Linux ext4)** | `zr-qemu` diagnostic peers write thousands of small observation files and Unix domain sockets (`qmp.sock`, `gdb.sock`, `qtest.sock`); mounted host filesystems cause 3-second QMP deadlines to trip (`probe.py` line 27). | Build QEMU and write all active `--work-dir` and `--output` run artifacts on native guest **ext4** inside the Linux VM; copy only compact summary JSONs/screenshots out when needed. |
| **Ghidra Auto-Analysis Time on 88 MB Raw Blob** | Full aggressive auto-analysis over embedded tables/icons/strings inside `MAIN` wastes hours creating false code disassembly in data regions. | Parse `MAIN`'s `0x8000` header and section bounds first; restrict executable disassembly to the verified code prefix (`0x40160000..~0x41500000`) while marking data/string/table ranges (`0x41500000+`) read-only data before running REA/Ghidra analysis. |

## Anti-Patterns

### Anti-Pattern 1: Copying Z 8 Sensor Dimensions or Readout Plan IDs into ZR

**What people do:** Copy `z8opengate`'s `8268x5512` / `4140x2756` coded sizes, bitrate budgets, or "plan 11/12/13" readout IDs into ZR hooks.
**Why it's wrong:** Z 8 uses a 45.7 MP 8.3K stacked sensor; Nikon ZR uses a 24.5 MP 6K partially stacked sensor (`6016x4016` / `6048x4032` class) with both R3D NE and N-RAW pipelines. Feeding 8.3K dimensions to ZR's ISP/Wave5/RAW receiver causes immediate DMA bounds faults or sensor hangs.
**Do this instead:** Use `z8opengate` strictly as a *structural* blueprint (the 5-table schema, `OG_FLAG` banking rule, and hook-group taxonomy) while deriving every resolution, line-timing plan, and bitrate record from ZR C 2.00's own photo/video tables in Ghidra.

### Anti-Pattern 2: Changing `MAIN_SHA` in `zr-qemu` Without Re-Binding `zr_mcu_bindings.py`

**What people do:** Replace `MAIN_SHA` and `MAIN_BYTES` in `probe.py` / `probe_zr_boot.py` to force `zr-qemu` to boot C 2.00 `MAIN`.
**Why it's wrong:** `probe_zr_mcu.py` installs GDB hardware breakpoints (`Z1,<addr>,4`) at C 1.11 instruction addresses to service the emulated SPI MCU FIFO. Even a 16-byte shift in C 2.00 causes breakpoints to land mid-function or miss ISR boundaries, hanging boot or corrupting simulated peripheral traffic (`docs/firmware.md` lines 28–30).
**Do this instead:** Build a dedicated `zr_c200` profile and validate every breakpoint target's surrounding instruction window against C 2.00 `MAIN` before launching QEMU.

### Anti-Pattern 3: Persisting Out-of-Range Movie Settings Across Firmware Transitions (`FEN-CASE-0001`)

**What people do:** Store a custom new enum ID directly into Nikon's persistent NVRAM movie frame-size setting without guarding boot/menu readers or resetting before stock reflash.
**Why it's wrong:** As proven in `Fenestra` issue #11 (`FEN-CASE-0001` on Nikon Zf), an unrecognized saved movie setting causes stock firmware (or unpatched boot paths) to enter a continuous restart loop before USB or menus come up.
**Do this instead:** Follow `z8opengate`'s `boot_reset_hook` / banked `OG_FLAG` pattern **plus** `AGENTS.md` Rule 6: keep stored file-type IDs stock-valid when card payload is absent, clamp unknown frame-size IDs to a safe stock 16:9 mode on cold boot if `OPENGATE.BIN` is missing, and test setting-persistence + stock-reset transitions explicitly in `zr-qemu`.

### Anti-Pattern 4: Treating `zr-qemu` Boot as Proof of Valid `.bin` Container Repacking

**What people do:** Assume that because a patched `MAIN` boots in `zr-qemu`, a repacked `ZR__0200.bin` is safe to flash.
**Why it's wrong:** `zr-qemu` loads raw `MAIN` via QEMU `-kernel` and never runs Nikon's outer RSA/AES-CTR/SHA-1/CRC-16 updater. A single byte error in `crc_hqx`, `SHA-1(body || suffix)`, `zr_tail`, or component alignment padding can fail mid-update or brick the body.
**Do this instead:** Gate container repacking on a separate byte-for-byte stock round-trip test (`repack(unpack(ZR__0200.bin)) == ZR__0200.bin`) plus `Fenestra`-style reversible patch verification (proving that reversing declared edits yields the exact stock `MAIN` SHA-256).

## Integration Points

### External Boundaries

| Boundary | Integration Pattern | Critical Constraints & Gotchas |
|----------|---------------------|-------------------------------|
| **Ghidra 12.2 + REA (`rea-agents@6.10.1`)** | CLI (`npx --yes rea-agents@6.10.1 ... --provider ghidra --json`) and Antigravity MCP server | Requires `~/.nvm/versions/node/v22.23.4/bin` first in `PATH`, `JAVA_HOME` (OpenJDK 25), `GHIDRA_INSTALL_DIR`, and `--entry-point 0x40160000` for raw ARM64 `MAIN`. |
| **Linux VM (`zr-qemu` Host)** | Isolated Ubuntu Noble Linux VM on macOS with ext4 build/run volume | Note `zr-qemu` explicitly rejects `WSL_DISTRO_NAME=ubuntu-noble` (`run_zr.py` line 28); on native Linux VM (OrbStack/Lima/UTM), `WSL_DISTRO_NAME` is unset and runs cleanly. Needs `aarch64` TCG build deps (`libx265-dev`, `libx264-dev`, `exfatprogs`, `libfuse2`). |
| **Camera USB PTP (If Path C Approved)** | Standard PTP bulk endpoints (`VID 0x04B0`), `0x1001`/`0x1002`/`0x94FD`/`0x94FF`/`0x1003` | Strictly zero contact until explicit per-command owner approval. Never detach kernel drivers forcefully without cleanup; abort immediately on any transport timeout (never auto-retry a tainted PTP bulk pipe). |

### Internal Module Boundaries

| Boundary | Communication Contract | Notes |
|----------|------------------------|-------|
| **`binary_mapper.py` -> `qemu_adapter/` & `build_opengate.py`** | Versioned JSON manifests (`profiles/zr_c200_qemu.json`, `profiles/zr_c200_opengate.json`) | Every address entry carries `(virtual_address, file_offset, length, expected_stock_hex_or_sha256)`. Consumers abort if `MAIN` SHA-256 or any site preimage mismatches. |
| **`build_opengate.py` -> `zr-qemu` Runner** | Candidate `MAIN` binary in `build/` + optional `OPENGATE.BIN` copied into `capture-card.raw` (`A:\ZROG\`) before QEMU start | `zr-qemu`'s `probe_zr_mcu.py` checks `sha(MAIN) == MAIN_SHA` at start and exit; for patched builds, the C 2.00 runner accepts a `--expected-main-sha256` manifest from `build/` rather than disabling hash verification. |
| **`build_opengate.py` -> `container_codec.py`** | Fixed-size replacement `MAIN` (`len(patched) == len(stock)`) + edit-range manifest | `container_codec.py` independently verifies that reversing the declared edit ranges reproduces stock C 2.00 `MAIN` byte-for-byte before computing `crc_hqx` and AES-CTR output. |

## Sources

- **Local Stage 0 Dossier (HIGH confidence):** `.claude/memory/zr-container-layout.md`, `.claude/memory/zr-service-mode-usb.md`, `.claude/memory/z8-patch-model.md`, `.claude/memory/z8-patch-tables.md`, `.claude/memory/z8-patch-hooks.md`, `.claude/memory/recovery-nikon-z.md`, `tools/zr_container.py`.
- **`WonderLantern/zr-qemu` @ `a188b372` (HIGH confidence):** `docs/architecture.md`, `docs/zr-inputs.md`, `docs/firmware.md`, `docs/build.md`, `qemu/nikon-zr-lab.c`, `qemu/nikon-z9-lab.c`, `tools/run_zr.py`, `tools/zr/probe.py`, `tools/zr/probe_zr_boot.py`, `tools/zr/probe_zr_mcu.py`, `tools/zr/contract_guest.py`, `tools/zr/zr_data_registry.py`, `tools/zr/firmware_diagnostic_names.py`, `tools/zr/zr_mcu_bindings.py`, `tools/zr/zr_device_parameter_input.py`, `tools/zr/zr_resource_group_input.py`, `tools/zr/zr_resource_integrity_input.py`, `tools/zr/zr_orientation_input.py`, `tools/zr/zr_resource0c_input.py`, `tools/zr/zr_ui_language_input.py`, `tools/zr/observe_zr_startup.py`, `tools/zr/zr_recording_pacing.py`, `tools/zr/zr_video_callbacks.py`, `tools/zr/native_lifecycle_plugin.py`, `tools/zr/profiles/zr-native-preview.json`, `tools/zr/profiles/zr-native-r3d-he-whole.json`, `tools/zr/profiles/zr-video-raw-banks-bindings.json`.
- **`WonderLantern/Fenestra` @ `f1c9e089` (HIGH confidence):** `docs/architecture.md`, `docs/porting.md`, `docs/repacker.md`, `targets/nikon-zr.json`, `host/repack.py`, `host/zr_plain_container.py`, `host/release_exact.py`, `host/platform_profiles.py`, `host/target_c110.py`, `host/build_c110_menu.py`, `host/ptp_contract.py`, `host/ptp_usb.py`, `host/ptp_observe.py`, `emulation/c110_menu.ld`, `src/hooks.c`, `src/native_hook_pages.c`, `src/exec.c`.
- **`ShiSheng233/NLoader` @ `731e20f7` (HIGH confidence):** `docs/plan.md`, `profiles/schema.md`, `core/hook.c`, `core/exec.c`, `tool/nloader/crates/nloader-camera/src/memory_wire.rs`, `tool/nloader/crates/nloader-camera/src/memory.rs`, `tool/nloader/crates/nloader-profile-gen/src/capture.rs`.
- **`XinmiaoZhao/NikonFirmwarePatch` @ `25fefa1e` v0.5.1 (HIGH confidence):** `patch.py`, `z8opengate/patcher.py`, `z8opengate/linker.py`, `z8opengate/sites.py`.

---
*Architecture research for: Nikon ZR C 2.00 Open-Gate Firmware Engineering Pipeline (NIKONZR-REA)*
*Researched: 2026-11-27*
