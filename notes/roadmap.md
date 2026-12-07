# Roadmap: Nikon ZR Open-Gate Firmware (NIKONZR-REA)

> Formerly `.planning/ROADMAP.md`. Moved to `notes/` on 2026-12-05, when GSD was removed from the repository. The text is the original text.

## Overview

Milestone v1 takes the Nikon ZR C 2.00 open-gate firmware project from Stage 0 research to an emulator-qualified, container-verified release candidate while stopping strictly before any physical camera flash. Work begins with two zero-gate foundation phases on the 24 GB Apple Silicon Mac: locking down the Ghidra/REA reverse-engineering lab, bare-metal ARM64 toolchain, Git IP guardrails, and zero-contact USB service-mode specification (Phase 1), followed by provisioning the native `arm64` Linux VM, compiling `zr-qemu` with block-deduplicated virtual cards, and unit-testing the inner ZR container codec (Phase 2). Once explicit per-action owner approval resolves the C 2.00 plaintext and UI resource gate, static Ghidra discovery maps all relocated C 2.00 QEMU bindings, physical RX code-cave bounds, Firmware Update admission rules, and 6K 3:2 video/sensor/pool structures (Phase 3). Unmodified stock C 2.00 then boots and records baseline 16:9 clips inside `zr-qemu` as a known-good regression oracle (Phase 4) before 6K 3:2 12-bit RAW open-gate recording is built behind passive 4-byte `B`/`BL` Thin XIP Gate stubs loading `A:\ZROG\OPENGATE.BIN` and qualified across all four `zr-qemu` safety gates (Phase 5). Finally, an independent byte-exact `ZR__0200.bin` unpack-repack verifier, edit-range audit, and Pre-Flash Recovery Gate Dossier close Milestone v1 prior to touching the physical Nikon ZR (Phase 6).

## Phases

**Phase Numbering:**
- Integer phases (1, 2, 3): Planned milestone work
- Decimal phases (2.1, 2.2): Urgent insertions (marked with INSERTED)

Decimal phases appear between their surrounding integers in numeric order.

- [x] **Phase 1: Host Lab Readiness, IP Guardrails & Offline USB Service-Mode Spec** - Benchmark persistent headless Ghidra/REA within 24 GB RAM, verify freestanding ARM64 build/test tools and Git leak guards, and specify read-only ZR USB service mode with zero camera contact
- [ ] **Phase 2: Linux Emulator Host, Firmware-Free `zr-qemu` Build & Inner Container Codec** - Provision the memory-gated `arm64` Ubuntu 24.04 Lima VM, compile `zr-qemu` with FUSE deduplicated virtual cards, and verify the firmware-free inner ZR component directory and `crc_hqx` codec
- [ ] **Phase 3: C 2.00 Plaintext Gate Resolution & Static Binary Mapping** - Register owner-approved C 2.00 plaintext `MAIN` and UI resource captures and emit complete C 2.00 QEMU binding, RX code-cave, version-admission, and 6K 3:2 open-gate manifests
- [ ] **Phase 4: Stock ZR C 2.00 `zr-qemu` Bring-Up & Regression Oracle** - Boot unmodified stock C 2.00 `MAIN` in `zr-qemu` to English live view, decode recorded 16:9 6K R3D NE and 4K Main10 clips, and reach the Firmware Update screen
- [ ] **Phase 5: 6K 3:2 Open-Gate Patch, Card-Loader Split & 4-Gate QEMU Qualification** - Build the fail-closed Thin XIP Gate + `A:\ZROG\OPENGATE.BIN` card payload for 6K 3:2 12-bit RAW recording, prove stock NVRAM reboot safety, and pass the automated 4-gate `zr-qemu` suite
- [ ] **Phase 6: Byte-Exact `ZR__0200.bin` Round-Trip Verifier & Pre-Flash Safety Gate** - Prove 100% SHA-256 byte-exact `ZR__0200.bin` unpack-repack fidelity, audit resealed Thin XIP Gate byte ranges, and deliver the Pre-Flash Recovery Gate Dossier stopping before any hardware flash

## Phase Details

### Phase 1: Host Lab Readiness, IP Guardrails & Offline USB Service-Mode Spec
**Goal**: User has a memory-bounded ARM64 reverse-engineering and bare-metal build lab with automated IP leak guardrails and a zero-contact USB service-mode specification.
**Depends on**: Nothing (first phase)
**Requirements**: LAB-01, LAB-02, LAB-03
**Success Criteria** (what must be TRUE):
  1. User can query a persistent headless Ghidra `12.2` project (`MAXMEM=8G`, base `0x40160000`) through `rea-agents@6.10.1` MCP in Antigravity on an ~88 MB synthetic raw ARM64 image while peak host RSS stays below `11 GiB` on the 24 GB Mac.
  2. User can assemble, link, and unit-emulate freestanding ARM64 code using Homebrew `llvm`/`ld.lld` and `.venv` (`capstone`, `unicorn`, `cryptography`, `pyusb`).
  3. Automated Git pre-commit checks reject any staged path or leaked binary slice from `firmware/`, `keys/`, `captures/`, `payloads/`, `build/`, `runs/`, and block direct execution from `refs/`.
  4. User can review a zero-contact ZR USB service-mode wire specification (`0x94FD`/`0x94FF`, `0xF001`/`0xF032`/`0xF002`) and C 2.00 risk dossier backed by offline mock-transport unit tests that hard-reject `0x94FE` (`0xF033`) writes and `0xF1xx`/`0xF2xx` hardware opcodes.
**Plans**: 3/3 plans executed

Plans:
**Wave 1**
- [x] 01-01-PLAN.md — Bare-metal ARM64 LLVM/LLD + Capstone/Unicorn lab & 3-layer Git IP/refs guardrails (`LAB-02`)

**Wave 2** *(blocked on Wave 1 completion)*
- [x] 01-02-PLAN.md — Antigravity REA MCP registration & ~88 MB synthetic ARM64 Ghidra `<11 GiB` RSS benchmark (`LAB-01`)

**Wave 3** *(blocked on Wave 2 completion)*
- [x] 01-03-PLAN.md — Zero-contact ZR USB service-mode wire specification, C 2.00 risk dossier & mock-transport validator (`LAB-03`)

### Phase 2: Linux Emulator Host, Firmware-Free `zr-qemu` Build & Inner Container Codec
**Goal**: User can run a host-memory-gated `arm64` Linux `zr-qemu` environment with block-deduplicated virtual cards and rebuild inner ZR firmware component directories without decrypted Nikon binaries.
**Depends on**: Phase 1
**Requirements**: EMU-01, EMU-02, PKG-01
**Success Criteria** (what must be TRUE):
  1. User can start and stop a native `arm64` Ubuntu 24.04 Lima `vz` virtual machine (`10 GiB` RAM cap, `64 GiB` `ext4` disk) through a host wrapper that checks `memory_pressure`, swap usage, and running processes so Ghidra and QEMU never execute concurrently.
  2. User can compile `zr-qemu` (`--jobs 2`) inside the Linux VM and pass all firmware-free board, pixel, and 4 KiB SQLite FUSE block-deduplicated virtual card (`--deduplicated-card`) tests outside Git-tracked directories.
  3. User can parse and rebuild inner ZR plaintext component directories (`32` clear spaces, `>II` header, 16-byte aligned `>16s4I` entries, and big-endian `crc_hqx(..., 0)` per-component and body trailers) verified by firmware-free unit tests.
**Plans**: 3 plans

Plans:
**Wave 1**
- [x] 02-01-PLAN.md — Clean-room inner ZR plaintext component directory & big-endian `crc_hqx(..., 0)` codec (`PKG-01`)

**Wave 2** *(blocked on Wave 1 completion)*
- [ ] 02-02-PLAN.md — Homebrew Lima `vz` `aarch64` Ubuntu 24.04 VM (`mounts: []`) & bidirectional Ghidra/Lima host RAM mutex (`EMU-01`)

**Wave 3** *(blocked on Wave 2 completion)*
- [ ] 02-03-PLAN.md — Guest `ext4` `zr-qemu` `--jobs 2` build, firmware-free board/pixel suites & 4 KiB SQLite FUSE `--deduplicated-card` qualification (`EMU-02`)

### Phase 3: C 2.00 Plaintext Gate Resolution & Static Binary Mapping
**Goal**: User has owner-approved, hash-verified ZR C 2.00 plaintext and resource inputs plus complete machine-readable C 2.00 QEMU binding, code-cave, and 6K open-gate symbol manifests.
**Depends on**: Phase 1, Phase 2
**Requirements**: MAP-01, MAP-02, MAP-03
**Success Criteria** (what must be TRUE):
  1. User can verify SHA-256 inventory records for C 2.00 plaintext `MAIN` and `0xa0_`/`0xe16c_` resource captures stored only in gitignored local directories after explicit per-action owner approval under `AGENTS.md` Rules 2 and 3.
  2. User can inspect `profiles/zr_c200_qemu.json` containing all relocated C 2.00 MCU, ISR, DSID, and resource bindings, static Ghidra proof of physical boot-copy and MMU RX code-cave coverage, and disassembled C 2.00 Firmware Update version-admission findings.
  3. User can inspect `profiles/zr_c200_opengate.json` mapping ZR C 2.00 6K rate/bitrate records, 109+ row frame-size/row/event/page tables, 6K 3:2 sensor readout plans, R3D NE 12-record producers, `1,086,873,600`-byte Resource 80 pool descriptors, ~6 RTOS card/MMU symbols, and stock instruction preimages.
**Plans**: TBD

### Phase 4: Stock ZR C 2.00 `zr-qemu` Bring-Up & Regression Oracle
**Goal**: User can boot unmodified stock ZR C 2.00 `MAIN` inside `zr-qemu` as a deterministic baseline oracle for live view, video recording, clip decoding, and Firmware Update reachability.
**Depends on**: Phase 2, Phase 3
**Requirements**: EMU-03
**Success Criteria** (what must be TRUE):
  1. User can boot unmodified stock ZR C 2.00 `MAIN` with local `--resources` in `zr-qemu` via clean-room C 2.00 Python/JSON bindings to English live view with zero unacknowledged `Z9_UNKNOWN` MMIO faults.
  2. User can record baseline stock 16:9 6K R3D NE and 4K Main10 clips in `zr-qemu` onto a block-deduplicated virtual card and independently decode every recorded stream without error.
  3. User can run a repeatable input script on stock C 2.00 in `zr-qemu` that enters Setup and reaches **Setup › Firmware Version / Update**.
**Plans**: TBD

### Phase 5: 6K 3:2 Open-Gate Patch, Card-Loader Split & 4-Gate QEMU Qualification
**Goal**: User can build a fail-closed, reversible ZR C 2.00 Thin XIP Gate + CFexpress card payload that records valid 6K 3:2 12-bit RAW clips, preserves stock NVRAM safety, and passes all four `zr-qemu` qualification gates.
**Depends on**: Phase 3, Phase 4
**Requirements**: MOD-01, MOD-02, MOD-03, MOD-04, MOD-05, MOD-06
**Success Criteria** (what must be TRUE):
  1. User can run `tools/build_opengate.py` to verify stock `MAIN` SHA-256, expected preimage bytes at every 4-byte `B`/`BL` hook site, verified RX cave bounds, zero writable XIP sections, and byte-exact patch reversibility, failing closed on any mismatch.
  2. User can load open-gate handlers and tables from `A:\ZROG\OPENGATE.BIN` behind passive 4-byte `B`/`BL` XIP gate stubs with explicit ARM64 I/D-cache barriers, `SAFE_MODE` bypass, and an `AUTOLOAD_PENDING` crash latch so card removal or a single fault restores 100% stock execution.
  3. User can select and record **6K 3:2 12-bit R3D NE** at `23.976p`, `25p`, and `29.97p` via the Video Recording Menu (or N-RAW fallback if C 2.00 R3D producer limits require it) with 512-byte-aligned Resource 80 child-pool scaling (`unit × count ≤ 1,086,873,600`), `OWNER_STATE == 0` transaction gating, coherent 3:2 live-view/AVC proxy/`NCTG` metadata height, and `unicorn`-verified AF coordinate and playback buffer bounds.
  4. User can reboot unpatched stock C 2.00 `MAIN` in `zr-qemu` against a post-3:2 NVRAM snapshot without fault or restart loop (`FEN-CASE-0001` prevention).
  5. User can run the automated 4-gate `zr-qemu` qualification suite on patched C 2.00 proving: (1) card-absent stock boot and card-present 3:2 HUD boot, (2) two 30-second START/STOP 6K 3:2 clips passing full-frame `decode-he` and `ffmpeg -xerror` proxy decode, (3) stock settings reset plus two menu/live-view returns, and (4) **Setup › Firmware Version / Update** reachability.
**Plans**: TBD

### Phase 6: Byte-Exact `ZR__0200.bin` Round-Trip Verifier & Pre-Flash Safety Gate
**Goal**: User has independent cryptographic proof of outer `ZR__0200.bin` container round-trip integrity, a Thin XIP Gate edit-range audit, and a complete Pre-Flash Recovery Gate Dossier stopping Milestone v1 prior to any physical camera flash.
**Depends on**: Phase 2, Phase 3, Phase 5
**Requirements**: PKG-02, PKG-03, PKG-04
**Success Criteria** (what must be TRUE):
  1. User can execute an unpack-and-repack pass on unmodified `ZR__0200.bin` (after explicit owner approval and key/suffix availability under `AGENTS.md` Rule 2) and produce a 100% SHA-256 byte-identical binary preserving the `[0x000, 0x240)` RSA envelope, 2-block CTR advance over `[0x260, 0x280)`, `SHA-1(body || 8B suffix)`, and 12-byte LCG tail.
  2. User can execute an independent re-unpack audit on a resealed C 2.00 `.bin` package confirming modified bytes touch only approved `MAIN` Thin XIP Gate ranges and emitting a keyless `.fxpatch` ciphertext-range diff artifact.
  3. User can review a consolidated Pre-Flash Recovery Gate Dossier containing 4-gate `zr-qemu` receipts, stock `ZR__0200.bin` round-trip proof, C 2.00 same-version reflash findings, lens-attached guidance, and the mandatory stock-settings reset SOP, concluding Milestone v1 with zero physical camera commands or flashes.
**Plans**: TBD

## Progress

**Execution Order:**
Phases execute sequentially in numeric order: 1 → 2 → 3 → 4 → 5 → 6

| Phase | Plans Complete | Status | Completed |
|-------|----------------|--------|-----------|
| 1. Host Lab Readiness, IP Guardrails & Offline USB Service-Mode Spec | 3/3 | Complete | 2026-11-27 |
| 2. Linux Emulator Host, Firmware-Free `zr-qemu` Build & Inner Container Codec | 1/3 | Executing | - |
| 3. C 2.00 Plaintext Gate Resolution & Static Binary Mapping | 0/TBD | Not started | - |
| 4. Stock ZR C 2.00 `zr-qemu` Bring-Up & Regression Oracle | 0/TBD | Not started | - |
| 5. 6K 3:2 Open-Gate Patch, Card-Loader Split & 4-Gate QEMU Qualification | 0/TBD | Not started | - |
| 6. Byte-Exact `ZR__0200.bin` Round-Trip Verifier & Pre-Flash Safety Gate | 0/TBD | Not started | - |
