# Feature Research

> Formerly `.planning/research/FEATURES.md`. Moved to `notes/` on 2026-12-05, when GSD was removed from the repository. The text is the original text.

**Domain:** Camera Firmware Reverse Engineering, EXPEED 7 Emulation (`zr-qemu`), and 3:2 Open-Gate Video Patching (Nikon ZR C 2.00)
**Researched:** 2026-11-27
**Confidence:** MEDIUM (HIGH on Z 8 C 3.11, ZR C 1.10/1.11 reference implementations, and ZR outer container layout; MEDIUM/LOW on C 2.00 internal offsets and C 2.00 USB service-mode status pending plaintext `MAIN` inspection)

## ZR C 2.00 vs. Z 8 C 3.11 Architectural Delta

Milestone v1 cannot copy the Z 8 open-gate patch (`NikonFirmwarePatch` v0.5.1) verbatim. Primary inspection of `refs/NikonFirmwarePatch`, `refs/Fenestra` (`zr_c110`), and `refs/zr-qemu` (`C 1.11`) establishes seven structural differences on the Nikon ZR:

| Dimension | Nikon Z 8 (C 3.11 Blueprint) | Nikon ZR (C 2.00 Target) | Impact on Milestone v1 Features |
|-----------|------------------------------|--------------------------|---------------------------------|
| **Sensor & 3:2 Raster** | 45.7 MP stacked; stills `8256×5504`, readout `8280×5520`, coded 3:2 `8268×5512` (16:9 coded `8268×4652`) | 24.5 MP partially-stacked; stills `6048×4032`, 16:9 R3D active `6048×3402` (coded `6060×3410`); synthetic QEMU host input `6016×4016` | Derive exact 6K 3:2 readout, active (`6048×4032` class), and coded (`6060×4040` class) geometry from C 2.00 `MAIN` sensor plans. |
| **Internal RAW Codecs** | N-RAW 12-bit (`.NEV`, `type=6`), ProRes RAW HQ | **R3D NE 12-bit** (`.R3D`, `native_codec=7`) **and** **N-RAW 12-bit** (`.NEV`, `type=6`), plus ProRes RAW HQ | Both R3D NE and N-RAW share the EXPEED 7 HE wavelet engine. Target one primary RAW codec in v1 (prefer **R3D NE** for `zr-qemu` `--profile r3d` parity, with N-RAW as fallback/v1.x). |
| **RAW Buffer Pool** | 8.3K N-RAW pool sized for 45.7 MP class | Resource 80 master pool fixed at `1,086,873,600` B (`120 × 9,057,280` B in C 1.10 16:9 R3D) | Increasing frame height by ~18% (16:9 to 3:2) increases `raw_unit_bytes`. Child descriptor must reduce `raw_count` (e.g., ≤100) so `unit × count ≤ 1,086,873,600` B and `unit % 512 == 0`. |
| **Menu & Cinema UI** | 80 stock frame-size rows; EVF + rear LCD; photo/video `i`-menu | **109 stock frame-size rows** (in C 1.10; verify ≥109 in C 2.00); **no EVF** (4-inch landscape monitor); cinema quick selector (`0xd2`, 17 templates) | Update ZR's larger row/event tables cleanly; defer cinema quick-selector (`0xd2`) hook complexity until base menu selection works. |
| **C 2.00 Delta** | Stable C 3.11 target | Released 2026-11-24 (+909,872 B over C 1.11); adds H.265 Log3G10, R3D NE 3D LUT peaking, dial ISO/WB | Every C 1.10 (`Fenestra`) and C 1.11 (`zr-qemu`) virtual address and SHA-256 pin is invalid on C 2.00 and must be re-identified. |
| **Outer Container** | Legacy periodic XOR + public repacker (`nikon-fw-key-tool`) | AES-256-CTR (`[0x280, end)`), RSA-2048 envelope, SHA-1 + 8-byte suffix; 1.11 and 2.00 share one keystream | `zr-qemu` loads decrypted `MAIN` directly, bypassing the camera updater. Outer `.bin` round-trip verification must be an independent v1 gate. |
| **Patch Architecture** | Monolithic static edits + ~106 `B`/`BL` cave hooks in `MAIN` | Owner safety rule prefers minimal camera loader + card-resident payload (`WonderLantern` / `Fenestra` / `NLoader` pattern) | Keep onboard `MAIN` hook footprint minimal and default-inactive when the card payload is absent or `SAFE_MODE` is present. |

---

## Feature Landscape

### Table Stakes (Users Expect These)

Capabilities required for a safe, emulator-qualified Milestone v1 build that stops at the pre-flash recovery gate. Missing any of these invalidates qualification or violates `AGENTS.md` safety rules.

#### Domain 1: Lab & Service-Mode Readiness

| Feature | Why Expected | Complexity | Notes |
|---------|--------------|------------|-------|
| **TS-LAB-1: Antigravity REA 6.10.1 Registration & 88 MB Ghidra Benchmark** | C 2.00 `MAIN` is ~88–89 MB raw ARM64 (`base 0x40160000`). Headless analysis must fit within the 24 GB Mac RAM ceiling without swap thrashing. | LOW | Register REA MCP/skill for Antigravity (`Node 22.23.4`, `JDK 25`, `Ghidra 12.2`). Enforce single-heavy-job memory check (`memory_pressure`, `vm.swapusage`) before analysis. |
| **TS-LAB-2: Zero-Contact ZR USB Service-Mode Spec & C 2.00 Risk Dossier** | Documents fallback Route (c) for plaintext/resource reads (`0x94FD`/`0x94FE`/`0x94FF`, `0xF001`, `0xF032`, `0xF002`) before any owner decision on camera contact. | MEDIUM | Derive strictly offline from `refs/Fenestra/host/ptp_*.py` and issue #16. Document unmapped-read USB hangs, `0xF1xx`/`0xF2xx` hardware-actuator hazards, and unknown C 2.00 status. |
| **TS-LAB-3: Untrusted-Repo & Secret-Isolation Guardrails** | Prevents accidental execution of `refs/` code or Git leakage of Nikon binaries, keys, captures, or emulator outputs. | LOW | Enforce `python -I` on untrusted inputs, read-only inspection of `refs/`, and `.gitignore` verification across `firmware/`, `keys/`, `captures/`, `payloads/`, `build/`, and `runs/`. |

#### Domain 2: Plaintext/Resource Acquisition & Container Verification

| Feature | Why Expected | Complexity | Notes |
|---------|--------------|------------|-------|
| **TS-ACQ-1: C 2.00 Plaintext `MAIN` & Resource Capture Gate Resolution** | Neither Ghidra mapping nor `zr-qemu` C 2.00 boot can start without decrypted C 2.00 `MAIN` and compatible `0xa0_`/`0xe_` UI resource captures. | MEDIUM | Track Routes (a) WonderLantern key/resource exchange, (b) public tool updates, and (c) owner-approved read-only USB service-mode dump. Requires explicit owner approval before any decrypt or USB read (`AGENTS.md` Rules 2–3). |
| **TS-ACQ-2: ZR Plaintext Body Parser & `crc_hqx` Builder** | Extracts `MAIN` and companion components from decrypted body and rebuilds 16-byte aligned component directories with big-endian CRC-16 trailers. | MEDIUM | Re-implement cleanly in project `tools/` from `zr-container-layout.md` specification (`32` spaces, `>II` count/header size, `>16s4I` entries, component `crc_hqx`, body `crc_hqx` + 14 zero bytes). |
| **TS-ACQ-3: Byte-Exact Stock `ZR__0200.bin` Round-Trip Verifier** | Because `zr-qemu` does not test Nikon's flash updater, repacking logic must prove 100% byte identity when unpacking and repacking unmodified `ZR__0200.bin`. | MEDIUM | Verifies H0/reversed-H0, preserved RSA envelope (custom mode), SHA-1 over `plaintext + 8-byte suffix`, 12-byte digest-seeded tail, 32 clear spaces (consuming 2 CTR blocks), and AES-256-CTR stream. |
| **TS-ACQ-4: Modified-Package Reseal & Edit-Range Auditor** | Proves a patched `ZR__0200.bin` updates only intended `MAIN` offsets, valid CRCs, SHA-1 digest, and 12-byte tail without corrupting bootloader/other components. | MEDIUM | Re-unpacks the resealed `.bin` in an independent check pass (`NLoader` Section 7.1 pattern) and rejects any byte diff outside approved `MAIN` address ranges. |

#### Domain 3: C 2.00 `zr-qemu` Qualification Harness

| Feature | Why Expected | Complexity | Notes |
|---------|--------------|------------|-------|
| **TS-EMU-1: macOS-Hosted Linux Build & Run Environment (`≥40 GiB` ext4)** | `zr-qemu` (QEMU 10.2.4 + EXPEED 7 + `libx265`/`libx264` + `nikon-he` + `libfuse2`) requires Linux and ~28–40 GiB disk headroom for two-clip 6K R3D runs. | MEDIUM | Evaluate Lima, OrbStack, UTM, or Docker on Apple Silicon (24 GB RAM). Use `--jobs 2` and keep all build/run outputs outside tracked Git paths. |
| **TS-EMU-2: `zr-qemu` Adaptation from C 1.11 to Stock ZR C 2.00** | Public `zr-qemu` hardcodes C 1.11 `MAIN` size/SHA-256, MCU/ISR instruction bindings (`zr_mcu_bindings.py`), Wave5 IRQ sites, and resource item descriptors (`zr_resource_integrity_input.py`). | HIGH | Locate C 2.00 equivalents for MCU serial/GPIO ISRs, default item-9 ROM source (`0x442b81aa` in C 1.11), and static resource descriptors (`0xa029414a8`/`0xa02942798` in C 1.11). Must pass stock C 2.00 boot, live view, and 16:9 recording before testing any patch. |
| **TS-EMU-3: Automated 4-Gate `zr-qemu` Qualification Workflow** | Operationalizes `AGENTS.md` Rule 4 and `PROJECT.md` Core Value into deterministic, machine-checked emulator evidence. | HIGH | Must verify on patched C 2.00: (1) cold boot to landscape HUD, (2) two complete START/STOP 3:2 recordings + independent full-stream decode (`decode_he` / `ffmpeg`), (3) stock settings reset + clean menu/live-view returns, and (4) navigation to the Setup › **Firmware version / Update** page. |

#### Domain 4: ZR C 2.00 Open-Gate Binary Mapping & Patch/Loader

| Feature | Why Expected | Complexity | Notes |
|---------|--------------|------------|-------|
| **TS-MOD-1: C 2.00 Video Table, Readout Plan, & Hook-Site Mapping** | Identifies exact C 2.00 virtual addresses for frame-size menu rows, rate/bitrate records, sensor 3:2 readout plans, R3D/N-RAW pipeline producers, and unused XIP caves. | HIGH | Start from rate/bitrate records (`6060×3410` / `6048×3402` known dimensions) and C 1.10 16-byte instruction-window signatures (`c110_capture_trampolines.py` / `z8opengate`) to locate C 2.00 targets in Ghidra. |
| **TS-MOD-2: Fail-Closed Stock-Byte & Relocation Verifier** | Prevents silent instruction corruption if an address or compiler output drifts by even one instruction. | MEDIUM | Before patching any site or cave, verify complete `MAIN` SHA-256, exact expected stock bytes at every hook site, zero-filled cave bounds, and ARM64 PC-relative branch range (`±128 MiB` for `B`/`BL`, relocated `B.cond`/`CBZ`/`CBNZ` in trampolines). |
| **TS-MOD-3: Default-Inactive Minimal Loader / Passthrough Gate** | Minimizes brick surface (`safety-rules.md` Rule 5). If no card config/payload is present or `SAFE_MODE` exists on card, every hook immediately executes the displaced stock path. | HIGH | Combines `Fenestra` checked-trampoline passthrough (`selected() == NULL` returns stock) with `NLoader` `SAFE_MODE` file check. Avoids mutating shared ROM tables in place. |
| **TS-MOD-4: Primary 6K 3:2 12-Bit RAW Open-Gate Mode (23.976p / 25p / 29.97p)** | Core user deliverable: full-sensor-height 3:2 recording on ZR C 2.00 within proven EXPEED 7 pixel-rate and RAW pool limits. | HIGH | Target **R3D NE 12-bit** (`native_codec=7`, `.R3D`) as primary choice (aligns with `zr-qemu` `--profile r3d` and `Fenestra` `zr_c110` 12-record R3D projection model), or **N-RAW 12-bit** (`type=6`, `.NEV`) if C 2.00 R3D producer constraints block 3:2. Recompute Resource 80 `Child` (`unit × count ≤ 1,086,873,600` B, `unit % 512 == 0`). |
| **TS-MOD-5: Transaction-Gated Mode Handoff & Stock-Safe Settings** | Prevents live DMA pool corruption during mode changes and prevents `FEN-CASE-0001` NVRAM boot loops on return to stock firmware. | HIGH | Admit 3:2 mode changes only when capture owner state is idle/released (`OWNER_STATE == 0`). Keep stored NVRAM codec/size IDs valid for stock C 2.00 (or store 3:2 activation strictly in volatile/card state so stock firmware never sees an unknown enum). |
| **TS-MOD-6: 3:2 Live-View Preview, AVC Proxy, Container Metadata, & Playback Fit** | Without matching preview/proxy/metadata/playback geometry, 3:2 recording triggers live-view freezes, green/magenta playback blocks, or unreadable `.R3D`/`.NEV` files (seen in early Z 8 v0.3.0–v0.5.0). | HIGH | Project 3:2 aspect into `preview` (`width * active_h == height * active_w`), H.264/AVC proxy SPS/height (`proxy_main_height_hook` / `proxy_sps_hook`), `NCTG 0x23` / container header height, and in-camera playback fit. |
| **TS-MOD-7: Pre-Flash Recovery Gate & Stock-Return Procedure** | Hard milestone stop required by `AGENTS.md` Rules 1, 4, and 6 before any future physical-camera discussion. | LOW | Consolidates QEMU 4-gate receipts, `ZR__0200.bin` round-trip proof, same-version C 2.00 reflash/recovery status, lens-attached update rule, and mandatory stock-settings reset checklist. |

---

### Differentiators (Competitive Advantage)

High-value capabilities that improve safety, usability, or cinema flexibility beyond the minimum v1 emulator proof. Some (DF-1, DF-2) are strong candidates for v1 inclusion if C 2.00 card-read bindings map cleanly; others belong in v1.x/v2.

| Feature | Value Proposition | Complexity | Notes |
|---------|-------------------|------------|-------|
| **DF-1: Card-Resident Open-Gate Payload / Profile File (`.ogp` / `.nlb` style)** | Allows iterating 3:2 mode parameters, bitrates, and secondary frame rates on the memory card in `zr-qemu` (and later on camera) without rebuilding or reflashing `MAIN`. | HIGH | Minimal Stage-0 XIP loader in `MAIN` cave reads a CRC/SHA-256-verified open-gate payload from CFexpress (`A:\`) only after RTOS + card mount complete, mapping RW data and RX code into separate owned blocks (`NLoader` Section 5.2). |
| **DF-2: Pending-Boot Crash Latch + Physical Button Boot Escape** | Automatic self-disarm if a card payload ever faults or hangs during boot or mode init: next power cycle skips loading automatically without needing a computer to delete card files. | MEDIUM | Write a pending boot flag to card before activating payload and clear on clean shutdown/quiescence (`Fenestra` startup flag / `NLoader` `STATE.NLS`), plus sample held `DISP` button at boot prior to card I/O. |
| **DF-3: Dual-RAW 3:2 Support (Both R3D NE 3:2 and N-RAW 3:2)** | Gives ZR shooters native choice between RED workflow (`.R3D` Log3G10 / RWG) and Nikon `.NEV` workflow in 3:2 open gate. | HIGH | Requires mapping both `native_codec=7` (R3D NE) and `type=6` (N-RAW) producer/metadata paths on C 2.00. Add second codec only after primary codec passes all 4 QEMU gates. |
| **DF-4: Cinema Quick Selector (`0xd2`) & `i`-Menu 3:2 Integration** | Surfaces 3:2 frame sizes directly in ZR's landscape shooting quick selector (17+ templates) and `i`-menu instead of requiring deep Video Recording Menu navigation. | MEDIUM | `Fenestra` `zr_c110/capture_quick.c` proves ZR's quick selector uses deferred horizontal-highlight batches (`fx_c110_capture_quick_commit` / `handoff`) that are race-prone if not locked. Defer until standard menu page selection is rock solid. |
| **DF-5: Oversampled / Scaled Half-Width 3:2 High-Speed Modes (24p–120p)** | Adds ~3K (`3024×2016` class) 3:2 modes at 24/25/30p (2:1 oversampled full-width readout) and 50/60/100/120p (binned/cropped 3:2), matching Z 8 v0.5.0's 4.1K 3:2 capability. | HIGH | Depends on whether ZR's 24.5 MP partially-stacked sensor table exposes a 2:1 scaled or binned full-width readout mode in C 2.00 `MAIN`. |
| **DF-6: 6K 3:2 at 50p / 59.94p Feasibility & Enablement** | Unlike Z 8 (capped at 8.3K 30p in 3:2), ZR shoots 6K 16:9 (`6048×3402`) at 59.94p in stock firmware. Full 6K 3:2 60p would be a major cinema differentiator. | HIGH | Feasibility-gated: 6K 3:2 60p requires ~18% higher sensor line readout bandwidth (~1.46 GP/s vs ~1.23 GP/s), HE encoder throughput, and tighter Resource 80 ring buffer rotation. Must verify sensor timing registers first. |
| **DF-7: Full 3:2 Autofocus Grid & Touch/Tracking Coordinate Remap** | Expands PDAF box rendering, touch-to-focus mapping, and subject-tracking bounds across the top and bottom 3:2 strips instead of clamping to the 16:9 inner box. | HIGH | Z 8 required dedicated fix layers (`af_geometry_hook`, `af_forward_hook`, `af_inverse_hook`, `coordinate_family_hook` in v0.5.1) after live-view AF freezes on hardware. Note: `zr-qemu` does not calibrate physical PDAF, so full AF validation spans QEMU UI bounds + later hardware checks. |
| **DF-8: Anamorphic Desqueeze Display Preview (1.25×–2.00×)** | Natural companion to 3:2 open gate for anamorphic lenses; Nikon delayed official ZR desqueeze alongside open gate to 2027. | HIGH | Pure display/HUD/playback window scaling (`z8anamorphic` blueprint); recorded `.R3D`/`.NEV` pixels remain unmodified. Keep decoupled from v1 open-gate core. |
| **DF-9: Deduplicated FUSE Virtual Card (`--deduplicated-card`) & Multi-Tier Bitrates** | Deduplicated SQLite 4 KiB FUSE storage cuts 28+ GB two-clip 6K R3D host disk usage dramatically during repeated QEMU test runs; Fine/Basic bitrate tiers extend real card recording times. | MEDIUM | Enable `libfuse2`/`fusepy` in the Linux VM for fast QEMU iteration; defer custom Fine/Basic bitrate tables until stock High/Normal 3:2 bitrates pass decode checks. |
| **DF-10: Keyless Ciphertext-Range Patch Format (`.fxpatch`)** | Separates key-holding container resealing from deterministic binary application against `ZR__0200.bin` SHA-256 (`Fenestra` `repacker.md` model). | LOW | Useful for reproducible local builds and integrity auditing without keeping AES/suffix material in active build scripts. |

---

### Anti-Features (Commonly Requested, Often Problematic)

Capabilities to explicitly **exclude** from Milestone v1 due to unrecoverable brick risk (`~EUR 880` / `>$1,000` mainboard replacement), EXPEED 7 hardware/emulator limits, or `AGENTS.md` hard stops.

| Anti-Feature | Why Requested | Why Problematic | Alternative |
|--------------|---------------|-----------------|-------------|
| **AF-1: Physical Camera Flashing in Milestone v1** | Immediate desire to shoot 3:2 open gate on the owner's ZR body. | Violates `AGENTS.md` Rule 1 and Milestone v1 boundary. No public unbrick exists if a Nikon Z body fails to boot to the update menu (`recovery-nikon-z.md`). | End Milestone v1 at 4-gate `zr-qemu` qualification + byte-exact `ZR__0200.bin` round-trip proof + recovery gate review. |
| **AF-2: Downgrading Owner's ZR to C 1.10 or C 1.11** | `Fenestra` targets C 1.10 and `zr-qemu` targets C 1.11; downgrading seems like a shortcut to avoid porting to C 2.00. | Violates `AGENTS.md` Rule 5. ZR downgrade safety is unverified (a Z50 downgrade brick report exists), and the user loses C 2.00 features (H.265 Log3G10, R3D LUT peaking). | Port `zr-qemu` bindings and open-gate hooks forward to **C 2.00**, matching the owner's camera. |
| **AF-3: Unapproved USB Commands or `0xF1xx`/`0xF2xx` Service Probing** | Automated memory scanning or live PTP hook injection speeds up reverse engineering on some cameras. | Violates `AGENTS.md` Rule 3. On Nikon EXPEED 7 (`Fenestra` issues #5, #16), unmapped `0xF032` reads hang USB, and `0xF1xx`/`0xF2xx` commands drive physical hardware actuators into states requiring battery pull. | Write a strictly offline, read-only `0xF032` aperture plan first; never send any USB command without separate per-command owner approval. |
| **AF-4: 3:2 Open Gate in H.265, ProRes 422, or ProRes RAW HQ** | Smaller file sizes and direct NLE editing without RAW debayering. | H.265 runs through the Wave5 hardware VPU (`0x1601xxxx`) and YUV ISP scalers with rigid 16:9 macroblock/timer assumptions; ProRes added grades on Z 8 fail to reset cleanly on menu reset (`known-issues.md`). Even mature Z 8 v0.5.1 restricts 3:2 strictly to 12-bit RAW. | Restrict 3:2 open gate to 12-bit RAW (R3D NE / N-RAW) via the HE wavelet path; transcode to ProRes/H.265 in post. |
| **AF-5: General-Purpose Third-Party App OS / SDK (DOOM, EL0 GUI Apps, Hot Unload)** | `Fenestra` and `NLoader` build full multi-app runtimes with custom UI toolkits, task schedulers, and SDKs. | Massive code/hook footprint (~40+ files in `Fenestra` `zr_c110`, custom MMU/IRQ/UI dispatchers). `Fenestra` currently carries an explicit `"DO NOT FLASH"` brick warning; hot-unloading hooks while native tasks hold pointers causes use-after-free crashes. | Build a single-purpose, tiny open-gate loader/trampoline unit. Pin any activated callback memory until clean reboot (`capture_menu.c` line 284 rule). |
| **AF-6: Persisting Custom Mode IDs Directly in Stock NVRAM Settings** | Makes the camera remember a custom frame-size enum ID across firmware flashes using Nikon's stock property store. | If stock firmware boots with an unrecognized saved movie setting in NVRAM, Nikon Z cameras enter a fatal boot/restart loop (`FEN-CASE-0001` on Zf, where USB also stayed dead). | Keep persistent NVRAM IDs strictly within stock C 2.00 ranges (use card state or a stock-compatible bank byte + mandatory reset-to-stock rule before flashing stock). |
| **AF-7: Mutating Live Capture Pools (`OWNER_STATE != 0`) or Exceeding Resource 80** | Simplifies code by overwriting resolution globals immediately on menu click or keeping `raw_count = 120` at taller 3:2 frame sizes. | Changing geometry while `OWNER_STATE == 4` (stopped-but-unreleased) corrupts live DMA buffers; keeping 120 buffers at 3:2 frame byte size overflows the `1,086,873,600`-byte master pool and faults pipeline creation. | Enforce atomic admission (`OWNER_STATE == 0` check) and scale `raw_count` down inside the `Child` pool descriptor so `raw_unit_bytes × raw_count ≤ 1,086,873,600`. |
| **AF-8: Bootloader / Non-`MAIN` Flash Edits or Committing Proprietary Artifacts** | Patching boot/updater code to bypass signature/digest checks or checking test binaries into Git for convenience. | Touching boot blocks destroys the only known recovery path (Firmware Update menu). Committing Nikon binaries/keys/captures/runs violates `AGENTS.md` Data Rules and Nikon EULA. | Modify `MAIN` (`eg` application) only; reseal valid outer container digests locally in gitignored directories; never execute code from `refs/`. |

---

## Feature Dependencies

```
[TS-LAB-1: REA + Ghidra 88MB Benchmark] ──┐
[TS-LAB-2: Offline USB Service-Mode Spec] ┼──> [TS-ACQ-1: C 2.00 Plaintext MAIN + Resources Gate]
[TS-LAB-3: Data & Untrusted-Repo Guards] ─┘          │
                                                     ├──requires──> [TS-ACQ-2: Plaintext Body & CRC-16 Tool]
                                                     │                    └──requires──> [TS-ACQ-3: Stock ZR__0200.bin Round-Trip Verifier]
                                                     │                                         └──requires──> [TS-ACQ-4: Modified Package Reseal Auditor]
                                                     │                                                               │
                                                     ├──requires──> [TS-EMU-1: Linux VM + zr-qemu Build]             │
                                                     │                    └──requires──> [TS-EMU-2: Stock C 2.00 zr-qemu Bring-Up]
                                                     │                                         │                     │
                                                     └──requires──> [TS-MOD-1: C 2.00 Table, Sensor & Hook Mapping]  │
                                                                          └──requires──> [TS-MOD-2: Stock-Byte & Branch Verifier]
                                                                                               └──requires──> [TS-MOD-3: Default-Inactive Loader + SAFE_MODE]
                                                                                                                    └──requires──> [TS-MOD-4: 6K 3:2 RAW Mode + Pool Fit]
                                                                                                                                         └──requires──> [TS-MOD-5: Transaction Gate & Safe Settings]
                                                                                                                                                              └──requires──> [TS-MOD-6: 3:2 Preview, Proxy, Metadata & Playback]
                                                                                                                                                                                   │
                                                     ┌─────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┘
                                                     ▼
                                       [TS-EMU-3: 4-Gate Patched C 2.00 zr-qemu Qualification] + [TS-ACQ-4]
                                                                          │
                                                                          └──requires──> [TS-MOD-7: Pre-Flash Recovery Gate]

[DF-1: Card-Resident Payload] ──enhances──> [TS-MOD-3: Default-Inactive Loader]
[DF-2: Crash Latch + Boot Escape] ──enhances──> [DF-1: Card-Resident Payload]
[DF-9: Deduplicated FUSE Card] ──enhances──> [TS-EMU-3: 4-Gate zr-qemu Qualification]
[AF-2: Downgrade to C 1.10/1.11] ──conflicts──> [TS-MOD-7: Pre-Flash Recovery Gate]
[AF-4: H.265/ProRes 3:2] ──conflicts──> [TS-MOD-5: Safe Settings & Wave5 VPU Limits]
```

### Dependency Notes

- **`TS-EMU-2` (Stock C 2.00 `zr-qemu` Bring-Up) must precede any patched firmware testing (`TS-EMU-3`):** Public `zr-qemu` is pinned to C 1.11 (`88,157,349` bytes) with V1.10-captured resources. Until unmodified C 2.00 `MAIN` boots, renders live view, records a baseline 16:9 clip, and opens the Firmware Update page in `zr-qemu`, it is impossible to distinguish an emulator binding mismatch from an open-gate patch bug.
- **`TS-ACQ-3` / `TS-ACQ-4` (Outer-Container Round-Trip & Reseal) is an independent parallel gate from `zr-qemu`:** `zr-qemu` loads raw `MAIN` directly into guest RAM (`--firmware`), completely skipping Nikon's outer AES-256-CTR decryptor, SHA-1 + 8-byte suffix check, RSA envelope unwrap, and `crc_hqx` directory parser. A build that passes `zr-qemu` with a subtly broken outer container could brick or fail during a real flash; both gates must pass independently before `TS-MOD-7`.
- **ZR 6K Sensor Readout & Resource 80 Pool (`TS-MOD-1` → `TS-MOD-4`) govern codec and frame-rate scope:** Unlike Z 8 (`8256×5504` N-RAW only), ZR exposes both R3D NE (`native_codec=7`) and N-RAW (`type=6`) over a `1,086,873,600`-byte RAW master pool (`Resource 80` in C 1.10). `TS-MOD-1` must confirm in C 2.00 `MAIN` whether R3D NE's 12 projection records (`FX_C110_SOURCE` through `FX_C110_NCTG_HEIGHT`) accept `6048×4032` / `6060×4040`-class 3:2 heights cleanly at 23.976/25/29.97p, and compute exact `raw_unit_bytes` (512-byte aligned) and reduced `raw_count` before writing any mode code.
- **USB Service-Mode Route (c) vs. External Key Material (`TS-ACQ-1` vs `TS-ACQ-3`):** A service-mode memory read (`0xF032`, if still present on C 2.00 and approved by the owner) can unblock plaintext `MAIN` + `0xa0_`/`0xe_` resources for Ghidra and `zr-qemu` (`TS-MOD-1`, `TS-EMU-2`), and XORing plaintext `MAIN` against `ZR__0200.bin` recovers the `MAIN` slice of the shared keystream — **but it does not yield the 8-byte SHA-1 digest suffix (`K8`) or RSA-2048 public key** required by `TS-ACQ-3`/`TS-ACQ-4` to reseal an installable `.bin` container. Keep plaintext analysis/emulation decoupled from container resealing so emulator engineering is not blocked on `K8`.

---

## MVP Definition

### Launch With (Milestone v1 — Safe Emulator-Qualified & Container-Verified Release Candidate)

Minimum capability set to prove Nikon ZR C 2.00 3:2 open gate works safely in `zr-qemu` without touching physical camera flash:

- [ ] **TS-LAB-1 / TS-LAB-2 / TS-LAB-3** — Antigravity REA + Ghidra 88 MB benchmark within 24 GB RAM, offline ZR USB service-mode spec & C 2.00 risk assessment, and strict untrusted/data-isolation guards.
- [ ] **TS-ACQ-1 / TS-ACQ-2** — Approved acquisition of C 2.00 plaintext `MAIN` + `zr-qemu` resource captures, plus clean-room inner container parser/builder (`crc_hqx`).
- [ ] **TS-EMU-1 / TS-EMU-2** — Linux `zr-qemu` build on macOS (`≥40 GiB` ext4, `--deduplicated-card` optional) adapted to boot **stock** ZR C 2.00 `MAIN` through live view, 16:9 recording, and the Firmware Update menu.
- [ ] **TS-MOD-1 / TS-MOD-2** — Complete C 2.00 Ghidra address map (frame-size tables, rate/bitrate records, 6K 3:2 sensor readout plan, R3D NE / N-RAW producers, Resource 80 pool, code caves) + fail-closed stock-byte/relocation verifier.
- [ ] **TS-MOD-3 / TS-MOD-4 / TS-MOD-5 / TS-MOD-6** — Default-inactive minimal loader/trampoline patch (with `SAFE_MODE` card bypass) enabling **6K 3:2 12-bit RAW (23.976p / 25p / 29.97p)** in the primary RAW codec (R3D NE preferred; N-RAW fallback), with Resource 80 child-pool sizing, `OWNER_STATE == 0` transaction gating, stock-safe NVRAM settings, 3:2 live-view framing, AVC proxy height, container metadata, and playback fit.
- [ ] **TS-EMU-3** — Patched C 2.00 `MAIN` passes all 4 `zr-qemu` gates: cold boot, two 30-second START/STOP 3:2 clips independently decoded (`decode_he` + `ffmpeg` proxy check), stock settings reset + two menu/live-view roundtrips, and Firmware Update menu visibility.
- [ ] **TS-ACQ-3 / TS-ACQ-4 / TS-MOD-7** — Byte-exact stock `ZR__0200.bin` round-trip reconstruction + modified-package range audit (gated on AES/suffix key material) + complete pre-flash recovery dossier stopping prior to hardware flash.

### Add After Validation (v1.x — Emulator-Tested Enhancements)

Add inside `zr-qemu` once the core 6K 3:2 24/25/30p build passes `TS-EMU-3`:

- [ ] **DF-1 / DF-2** — Externalized card-resident mode configuration/payload file + pending-boot crash latch (`STATE.NLS` pattern) + held-`DISP` boot escape (trigger: once Stage-0 card file read and worker/GUI task boundaries are verified on C 2.00).
- [ ] **DF-9** — FUSE SQLite 4 KiB deduplicated virtual card (`--deduplicated-card`) enabled by default for regression runs + multi-tier RAW bitrate budgets (trigger: during repeated 30-second R3D regression runs on the 24 GB Mac).
- [ ] **DF-3** — Second 12-bit RAW codec in 3:2 (adding N-RAW 3:2 `.NEV` alongside R3D NE 3:2 `.R3D`, or vice versa) (trigger: primary RAW codec passes full decode verification).
- [ ] **DF-4** — Cinema quick selector (`0xd2`) and `i`-menu 3:2 mode entries with deferred-batch locking (trigger: standard Video Recording Menu 3:2 switching passes race/stress tests).

### Future Consideration (v2+ — Separate Milestone & Owner Approval)

Defer until Milestone v1 is complete and recovery conditions are separately approved by the owner:

- [ ] **Physical Camera Qualification Ladder** — Separate owner-approved milestone: same-version stock `ZR__0200.bin` recovery check (if approved), diagnostic `marker` → `hook-only` → `load-only` → `open-gate` ladder, and real-sensor color/thermal testing.
- [ ] **DF-5 / DF-6** — Half-width oversampled/high-speed 3:2 modes (24p–120p) and 6K 3:2 50p/59.94p sensor-bandwidth investigation.
- [ ] **DF-7** — Full 3:2 PDAF outermost-row and subject-tracking coordinate remapping (requires real-lens PDAF feedback not modeled in `zr-qemu`).
- [ ] **DF-8** — Anamorphic desqueeze display preview (1.25×–2.00×) across landscape monitor and HDMI.

---

## Feature Prioritization Matrix

| Feature | User Value | Implementation Cost | Priority |
|---------|------------|---------------------|----------|
| **TS-LAB-1 / 2 / 3:** REA setup, 88 MB Ghidra benchmark, offline USB spec, data guards | HIGH | LOW | **P1** |
| **TS-ACQ-1 / 2:** C 2.00 plaintext `MAIN` + resources resolution & inner `crc_hqx` tool | HIGH | MEDIUM | **P1** |
| **TS-EMU-1 / 2:** Linux `zr-qemu` host + stock C 2.00 `MAIN` bring-up | HIGH | HIGH | **P1** |
| **TS-MOD-1 / 2:** C 2.00 Ghidra mapping (tables, 6K readout, hooks) + fail-closed verifier | HIGH | HIGH | **P1** |
| **TS-MOD-3:** Default-inactive minimal loader/trampolines + `SAFE_MODE` card bypass | HIGH | HIGH | **P1** |
| **TS-MOD-4 / 5 / 6:** 6K 3:2 24/25/30p RAW + Resource 80 pool fit + safe settings + preview/proxy/metadata | HIGH | HIGH | **P1** |
| **TS-EMU-3:** Automated 4-gate patched C 2.00 `zr-qemu` qualification (incl. Update menu) | HIGH | HIGH | **P1** |
| **TS-ACQ-3 / 4 & TS-MOD-7:** Stock `ZR__0200.bin` round-trip verifier, range audit & recovery gate | HIGH | MEDIUM | **P1** |
| **DF-1 / DF-2:** Card-resident mode payload + pending-boot crash latch & button escape | HIGH | HIGH | **P2** |
| **DF-9:** Deduplicated FUSE virtual card in `zr-qemu` + Fine/Basic bitrate tiers | MEDIUM | MEDIUM | **P2** |
| **DF-3:** Dual-RAW 3:2 (both R3D NE `.R3D` and N-RAW `.NEV`) | HIGH | HIGH | **P2** |
| **DF-4:** Cinema quick selector (`0xd2`) & `i`-menu 3:2 integration | MEDIUM | MEDIUM | **P2** |
| **DF-10:** Keyless `.fxpatch` ciphertext-range distribution artifact | LOW | LOW | **P3** |
| **DF-5 / DF-6:** Half-width 3:2 24–120p & 6K 3:2 50/60p modes | MEDIUM | HIGH | **P3** |
| **DF-7 / DF-8:** Full 3:2 PDAF outer-row remap & anamorphic desqueeze (1.25×–2.00×) | MEDIUM | HIGH | **P3** |

**Priority key:**
- **P1:** Must have for Milestone v1 completion (safe emulator-qualified & container-verified gate)
- **P2:** High-value safety/workflow upgrades for late v1 or v1.x once core 6K 3:2 boots and records in `zr-qemu`
- **P3:** Defer to v2+ (post-baseline or post-hardware-qualification)

---

## Competitor / Reference Project Feature Analysis

| Capability | `NikonFirmwarePatch` v0.5.1 (Z 8 C 3.11) | `Fenestra` r3 (ZR C 1.10 / Z 9 C 5.32) | `NLoader` (Z 8 C 3.11 / Z 6III 2.00) | `zr-qemu` shared441/221 (ZR C 1.11) | Our Approach (NIKONZR-REA Milestone v1) |
|------------|------------------------------------------|----------------------------------------|--------------------------------------|-------------------------------------|-----------------------------------------|
| **Target Firmware** | Z 8 C 3.11 | ZR C 1.10 (`disallowed: C 1.11`), Z 9 C 5.32 | Z 8 C 3.11 first; Z 6III 2.00 next (no ZR) | ZR C 1.11 (`88,157,349` B) | **ZR C 2.00** (matches owner's camera; zero downgrade). |
| **Open-Gate Video** | Production-tested N-RAW 3:2: 8.3K 24–30p + 4.1K 24–120p | Experimental C 1.10 R3D capture/menu/quick adapters (`FX_C110_CAPTURE_EXPERIMENT`, disabled in release) | Planned only (`Phase P3`, after full OS/SDK) | Runs stock 16:9 6K R3D NE (`6060×3410`) & 4K Main10 | **6K 3:2 24/25/30p 12-bit RAW** (R3D NE primary, N-RAW fallback/v1.x) combining Z 8 domain completeness with `Fenestra` C 1.10 R3D producer insights. |
| **Patch vs. Card Loader** | Monolithic `MAIN` edits: 5 tables + ~106 `B`/`BL` cave hooks; reflashes per feature change | Full `.wlm` card-module OS + custom menus + PTP debugger; carries `"DO NOT FLASH"` brick warning | Full `.nlb` card-program OS + Rust build + `SAFE_MODE` + `STATE.NLS` dual-record journal | N/A (emulator runs unmodified or patched `MAIN`) | **Purpose-built minimal loader/trampolines**: default-inactive passthrough + `SAFE_MODE` bypass (DF-1/DF-2 card payload + crash latch), avoiding bloated general-purpose app OS risk. |
| **Byte & Safety Checks** | Fail-closed old-byte check at every site, cave overlap check, recipe hash check | Full input SHA-256, 16-byte displaced trampoline check, `OWNER_STATE == 0` gate, Resource 80 child check | Full profile semantic check, XIP no-`.bss` check, independent unpack/re-verify pass | Strict SHA-256 input pins, WFE/SEV/DMA guards, full-stream independent decode | **Adopt all four**: stock-byte + trampoline verification, `OWNER_STATE == 0` & Resource 80 budget checks, independent `.bin` round-trip/range audit, and 4-gate QEMU qualification. |
| **Settings & Recovery** | Banked `0x120B` flag (`type` stays 6); warns to reset crop before reflashing stock | Card startup flag cleared on clean shutdown; documented Zf restart loop (`FEN-CASE-0001`) | `SAFE_MODE` file + `DISP` boot escape + `STATE.NLS` pending flag; QEMU test suite | Tests two menu/live-view returns after two 30s clips | **Stock-safe NVRAM values** + mandatory QEMU Firmware Update page check + settings-reset verification before stopping at v1 recovery gate. |

---

## Sources

- **Local Stage 0 Memory Cards (HIGH confidence on measured/documented facts):**
  - `.claude/memory/zr-container-layout.md` & `.claude/memory/zr-container-new-scheme.md` — Measured `ZR__0111.bin` vs `ZR__0200.bin` header layout and shared AES-256-CTR keystream (`38.78%` XOR zeros, `10.09 MB` zero run).
  - `.claude/memory/z8-patch-model.md`, `z8-patch-tables.md`, `z8-patch-hooks.md` — Complete breakdown of Z 8 C 3.11 5-table edits, code caves (`0x408C0000`–`0x4096F000`), and ~106 ARM64 hook sites.
  - `.claude/memory/recovery-nikon-z.md`, `recovery-other-brands.md`, `safety-rules.md`, `zr-service-mode-usb.md` — Nikon Z recovery limits, `FEN-CASE-0001` settings boot loop, and C 1.11 USB service-mode opcodes (`0xF001`/`0xF032`/`0xF002`).
- **Read-Only Primary Reference Clones in `refs/` (HIGH confidence on reference code mechanics; MEDIUM confidence on C 2.00 transferability):**
  - `refs/NikonFirmwarePatch` (`25fefa1`, v0.5.1) — `z8opengate/patcher.py`, `docs/opengate-nraw.md`, `docs/known-issues.md`, `docs/anamorphic.md`, `docs/prores.md`, `docs/h265.md`.
  - `refs/Fenestra` (`f1c9e08`) — `src/platform/zr_c110/capture_hooks.c`, `capture_menu.c`, `capture_quick.c`, `host/c110_capture_trampolines.py`, `host/platform_profiles.py`, `docs/architecture.md`, `docs/repacker.md` (establishes ZR C 1.10 109-row frame-size table, 17-entry `0xd2` quick selector, `native_codec=7` R3D NE 12-record projection, `OWNER_STATE == 0` transaction gate, and `1,086,873,600`-byte Resource 80 RAW pool).
  - `refs/zr-qemu` (`a188b37`) — `README.md`, `docs/zr-inputs.md`, `docs/shared221.md`, `docs/shared441.md`, `docs/recording-qualification221.json`, `tools/run_zr.py`, `tools/zr/zr_mcu_bindings.py`, `tools/zr/zr_resource_integrity_input.py`, `tools/zr/profiles/zr-native-r3d-he-whole.json` (establishes ZR C 1.11 `6060×3410` coded / `6048×3402` visible R3D NE geometry, 2-clip 30s qualification contract, and C 1.11 pinned SHA-256/binding requirements).
  - `refs/NLoader` (`731e20f`) — `docs/plan.md` (establishes XIP stage-0 loader rules, `SAFE_MODE` / boot escape, `STATE.NLS` pending-boot crash journal, and independent package re-unpack verification).
- **External Specifications (MEDIUM confidence via verified Nikon documentation summaries):**
  - Nikon ZR sensor & RAW video specifications (`24.5 MP` partially-stacked full-frame sensor, `6048×4032` 3:2 stills grid, `6048×3402` 6K 16:9 23.976–59.94p in R3D NE 12-bit and N-RAW 12-bit) and Nikon C 2.00 release notes (2026-11-24; open gate and anamorphic desqueeze slated by Nikon for 2027).

---
*Feature research for: Nikon ZR C 2.00 3:2 Open-Gate Firmware Engineering & `zr-qemu` Qualification (Milestone v1)*
*Researched: 2026-11-27*
