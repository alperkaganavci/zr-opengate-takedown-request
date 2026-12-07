# Requirements: Nikon ZR Open-Gate Firmware (NIKONZR-REA)

> Formerly `.planning/REQUIREMENTS.md`. Moved to `notes/` on 2026-12-05, when GSD was removed from the repository. The text is the original text.

**Defined:** 2026-11-27
**Core Value:** Enable and verify 3:2 open-gate recording for Nikon ZR firmware C 2.00 inside `zr-qemu` — proving that the patched firmware boots cleanly, records valid clips, resets custom settings safely, and opens the Firmware Update menu — without ever risking an unrecoverable brick on the owner's $2,000 camera.

## v1 Requirements

Requirements for Milestone v1 (emulator-qualified and container-verified C 2.00 release candidate, stopping strictly before any physical hardware flash). Each maps to exactly one roadmap phase.

### Host Lab & Zero-Contact Safety

- [x] **LAB-01**: User can query a persistent headless Ghidra `12.2` project (`MAXMEM=8G`, base `0x40160000`) through `rea-agents@6.10.1` MCP/skill in Antigravity, benchmarked on an ~88 MB raw ARM64 image within `<11 GiB` peak RSS on the 24 GB Mac
- [x] **LAB-02**: User can assemble and test bare-metal ARM64 code using Homebrew `llvm`/`ld.lld` and `.venv` (`capstone`, `unicorn`, `cryptography`, `pyusb`) with automated pre-commit checks blocking `firmware/`, `keys/`, `captures/`, `payloads/`, `build/`, `runs/`, and `refs/` execution
- [x] **LAB-03**: User can review a zero-contact ZR USB service-mode (`0x94FD`/`0x94FF`, `0xF001`/`0xF032`/`0xF002`) wire specification, C 2.00 risk dossier, and offline mock-transport test suite that rejects `0x94FE` (`0xF033`) and `0xF1xx`/`0xF2xx` hardware opcodes

### Linux `zr-qemu` Infrastructure

- [ ] **EMU-01**: User can start and stop a native `arm64` Ubuntu 24.04 Linux VM (`Lima` `vz`, `10 GiB` RAM cap, `64 GiB` `ext4` disk) gated by host RAM/swap checks so Ghidra and QEMU never run concurrently
- [ ] **EMU-02**: User can compile `zr-qemu` (`--jobs 2`) inside the Linux VM and pass all firmware-free board, pixel, and 4 KiB SQLite FUSE block-deduplicated virtual card (`--deduplicated-card`) tests outside Git-tracked directories
- [ ] **EMU-03**: User can boot unmodified stock ZR C 2.00 `MAIN` with local `--resources` in `zr-qemu` (via clean-room C 2.00 Python/JSON MCU, ISR, and resource bindings) to English live view, record and independently decode baseline 16:9 6K R3D NE and 4K Main10 clips, and navigate to **Setup › Firmware Version / Update**

### C 2.00 Gate Resolution & Binary Mapping

- [ ] **MAP-01**: User can register and hash-verify C 2.00 plaintext `MAIN` and `0xa0_`/`0xe16c_` UI resource captures in gitignored local directories strictly after explicit per-action owner approval under `AGENTS.md` Rules 2–3
- [ ] **MAP-02**: User can inspect `profiles/zr_c200_qemu.json` containing all relocated C 2.00 MCU/ISR/DSID/resource bindings, Ghidra proof of physical boot-copy/MMU RX code-cave coverage, and C 2.00 Firmware Update version-admission disassembly findings
- [ ] **MAP-03**: User can inspect `profiles/zr_c200_opengate.json` mapping ZR C 2.00 6K rate/bitrate records, 109+ row frame-size/row/event/page tables, 6K 3:2 sensor readout plans, R3D NE 12-record producers, `1,086,873,600`-byte Resource 80 pool descriptors, ~6 RTOS card/MMU symbols, and stock instruction preimages

### 6K 3:2 Open-Gate Card-Loader & QEMU Qualification

- [ ] **MOD-01**: User can run a fail-closed builder (`tools/build_opengate.py`) that verifies stock `MAIN` SHA-256, expected preimage bytes at every 4-byte `B`/`BL` hook site, RX cave bounds, zero writable XIP sections, and byte-exact patch reversibility
- [ ] **MOD-02**: User can select and record **6K 3:2 12-bit R3D NE** at `23.976p`, `25p`, and `29.97p` via the Video Recording Menu (with N-RAW fallback if C 2.00 R3D producer limits require it), enforcing 512-byte-aligned Resource 80 child-pool scaling (`unit × count ≤ 1,086,873,600`) and `OWNER_STATE == 0` transaction gating
- [ ] **MOD-03**: User receives coherent 3:2 live-view aspect framing, H.264/AVC proxy height/SPS, R3D/`NCTG` container metadata height, and bounded AF coordinate / playback buffer geometry verified by automated `unicorn` ARM64 unit sweeps
- [ ] **MOD-04**: User can load open-gate handlers and tables from a CFexpress card payload (`A:\ZROG\OPENGATE.BIN`) behind passive 4-byte `B`/`BL` XIP gate stubs with explicit ARM64 I/D-cache barriers, `SAFE_MODE` bypass, and an `AUTOLOAD_PENDING` crash latch so card removal or a single fault restores 100% stock execution
- [ ] **MOD-05**: User retains stock-compatible persistent NVRAM setting IDs (`FEN-CASE-0001` prevention), verified by rebooting unpatched stock C 2.00 `MAIN` against a post-3:2 NVRAM snapshot in `zr-qemu` without fault or restart loop
- [ ] **MOD-06**: User can run an automated 4-gate `zr-qemu` qualification suite on patched C 2.00 proving: (1) card-absent stock boot and card-present 3:2 HUD boot, (2) two 30-second START/STOP 6K 3:2 clips passing full-frame `decode-he` and `ffmpeg -xerror` proxy decode, (3) stock settings reset plus two menu/live-view returns, and (4) **Setup › Firmware Version / Update** page reachability

### Container Verification & Pre-Flash Safety Gate

- [ ] **PKG-01**: User can parse and rebuild inner ZR plaintext component directories (`32` clear spaces, `>II` header, 16-byte aligned `>16s4I` entries, big-endian `crc_hqx(..., 0)` per-component and body trailers) verified by firmware-free unit tests
- [ ] **PKG-02**: User can verify 100% SHA-256 byte-identical unpack-and-repack round-trip reconstruction of unmodified `ZR__0200.bin` (preserving `[0x000, 0x240)` RSA envelope, 2-block CTR advance over `[0x260, 0x280)`, `SHA-1(body || 8B suffix)`, and 12-byte LCG tail) once owner-approved key/suffix material is available
- [ ] **PKG-03**: User can audit a resealed C 2.00 `.bin` package in an independent re-unpack pass confirming modified bytes touch only approved `MAIN` Thin XIP Gate ranges and emit a keyless `.fxpatch` ciphertext-range diff artifact
- [ ] **PKG-04**: User receives a consolidated Pre-Flash Recovery Gate Dossier (4-gate QEMU receipts, `ZR__0200.bin` round-trip proof, C 2.00 same-version reflash findings, lens-attached rule, and mandatory stock-settings reset SOP) that stops Milestone v1 prior to any physical camera flash

## v2 Requirements

Deferred beyond Milestone v1. Tracked for future milestones once baseline 6K 3:2 24/25/30p R3D NE passes all QEMU and container gates.

### Extended Video Codecs & Frame Rates

- **VID-01**: User can record 6K 3:2 open gate in both R3D NE 12-bit (`.R3D`) and N-RAW 12-bit (`.NEV`) (`Dual-RAW`)
- **VID-02**: User can select 3:2 open-gate modes directly from ZR's landscape Cinema Quick Selector (`0xd2`) and `i`-menu with deferred-batch race locking
- **VID-03**: User can record half-width oversampled/binned ~3K 3:2 high-speed modes (`23.976p`–`119.88p`) if supported by C 2.00 sensor readout tables
- **VID-04**: User can evaluate and enable 6K 3:2 at `50p` / `59.94p` if sensor readout bandwidth and HE encoder timing permit
- **VID-05**: User can enable anamorphic desqueeze live-view and HDMI preview (`1.25×`–`2.00×`) alongside 3:2 open gate

### Physical Hardware Qualification (Separate Owner-Approved Milestone)

- **HW-01**: Owner-approved physical recovery verification and staged hardware qualification ladder (`marker` → `hook-only` → `load-only` → `open-gate`)
- **HW-02**: Full 3:2 outermost-row PDAF and subject-tracking calibration validated against real lens telemetry

## Out of Scope

Explicitly excluded to prevent unrecoverable brick risk (`~EUR 880` / `>$1,000` mainboard replacement), hardware VPU mismatches, or `AGENTS.md` rule violations.

| Feature | Reason |
|---------|--------|
| Physical camera flashing in Milestone v1 | Violates `AGENTS.md` Rule 1 and v1 stop boundary; requires separate post-v1 owner approval and confirmed recovery path |
| Downgrading owner's ZR to C 1.10 or C 1.11 | Violates `AGENTS.md` Rule 5; carries unverified brick risk and loses C 2.00 Log3G10 / 3D LUT features |
| Unapproved USB commands or `0xF1xx`/`0xF2xx` service probing | Violates `AGENTS.md` Rule 3; `0xF1xx`/`0xF2xx` actuate physical hardware and unmapped `0xF032` reads hang USB |
| 3:2 open gate in H.265, ProRes 422, or ProRes RAW HQ | Wave5 hardware VPU and YUV ISP scalers enforce rigid 16:9 constraints; restrict 3:2 to 12-bit HE wavelet RAW |
| General-purpose third-party app OS / SDK or hot hook unloading | High attack/crash surface (`Fenestra` C 1.10 "DO NOT FLASH" lesson) and use-after-free hazard on native RTOS tasks |
| Storing custom frame-size/codec enums in persistent stock NVRAM | Causes fatal cold-boot restart loops (`FEN-CASE-0001`) when stock firmware boots |
| Bootloader / non-`MAIN` flash edits or committing proprietary data | Destroys Firmware Update menu recovery path and violates `AGENTS.md` Data Rules / Nikon EULA |

## Traceability

Which phases cover which requirements. Populated by `gsd-roadmapper` during roadmap creation.

| Requirement | Phase | Status |
|-------------|-------|--------|
| LAB-01 | Phase 1 | Complete |
| LAB-02 | Phase 1 | Complete |
| LAB-03 | Phase 1 | Complete |
| EMU-01 | Phase 2 | Pending |
| EMU-02 | Phase 2 | Pending |
| EMU-03 | Phase 4 | Pending |
| MAP-01 | Phase 3 | Pending |
| MAP-02 | Phase 3 | Pending |
| MAP-03 | Phase 3 | Pending |
| MOD-01 | Phase 5 | Pending |
| MOD-02 | Phase 5 | Pending |
| MOD-03 | Phase 5 | Pending |
| MOD-04 | Phase 5 | Pending |
| MOD-05 | Phase 5 | Pending |
| MOD-06 | Phase 5 | Pending |
| PKG-01 | Phase 2 | Pending |
| PKG-02 | Phase 6 | Pending |
| PKG-03 | Phase 6 | Pending |
| PKG-04 | Phase 6 | Pending |

**Coverage:**
- v1 requirements: 19 total
- Mapped to phases: 19
- Unmapped: 0 ✓

---
*Requirements defined: 2026-11-27*
*Last updated: 2026-11-27 after roadmap creation*
