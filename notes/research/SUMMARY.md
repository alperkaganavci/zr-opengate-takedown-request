# Project Research Summary

> Formerly `.planning/research/SUMMARY.md`. Moved to `notes/` on 2026-12-05, when GSD was removed from the repository. The text is the original text.

**Project:** Nikon ZR Open-Gate Firmware (`NIKONZR-REA`)
**Domain:** Embedded Camera Firmware Reverse Engineering, EXPEED 7 AArch64 System Emulation (`zr-qemu`), and Bare-Metal Binary Patching / Card-Loader Engineering (Nikon ZR Firmware C 2.00)
**Researched:** 2026-11-27
**Confidence:** HIGH (host stack, `zr-qemu` C 1.11 internals, outer AES-256-CTR container mechanics, Z 8 v0.5.1 patch model, and EXPEED 7 failure modes); MEDIUM/LOW on C 2.00 internal symbol offsets and C 2.00 USB service-mode availability until the plaintext `MAIN` gate clears

## Executive Summary

Enabling 3:2 open-gate video recording on a modern Nikon EXPEED 7 cinema camera (`ZR__0200.bin`) is a high-consequence bare-metal systems engineering problem, not a simple table hex-edit. On Nikon Z bodies, no public Boot ROM recovery, UART/JTAG unbrick path, or blind card auto-flash exists: a camera has a user recovery path only if it still boots far enough to enter **Setup › Firmware Version / Update** (or escapes an invalid movie setting via the physical Photo/Video switch). Any cold-boot fault before menu initialization requires Nikon mainboard replacement (`~EUR 880` / `>$1,000`). Furthermore, Nikon ZR C 2.00 diverges sharply from the proven Z 8 C 3.11 open-gate reference (`NikonFirmwarePatch` v0.5.1) across seven axes: a 24.5 MP 6K partially-stacked sensor (`6048×4032` stills / `6060×3410` coded 16:9 R3D NE) instead of 8.3K, dual 12-bit RAW codecs (**R3D NE** and **N-RAW**) sharing a fixed `1,086,873,600`-byte RAW master pool (`Resource 80`), a larger 109+ row landscape cinema UI with no EVF, a `+909 KB` C 2.00 binary shift that invalidates all public C 1.10 (`Fenestra`) and C 1.11 (`zr-qemu`) addresses, and an AES-256-CTR + SHA-1 suffix outer container that `zr-qemu` bypasses completely.

The recommended Milestone v1 approach combines an **emulator-first qualification harness** with a **staged hybrid Thin XIP Gate + Card-Resident Payload architecture**, stopping strictly at a pre-flash safety and container round-trip gate with zero physical camera flashing. On the 24 GB Apple Silicon Mac host, static reverse engineering uses a two-stage headless Ghidra `12.2` project (`MAXMEM=8G`, base `0x40160000`) queried via `rea-agents@6.10.1`, strictly serialized against a native `arm64` Ubuntu 24.04 (`noble`) Lima `vz` virtual machine (`10 GiB` RAM cap, `64 GiB` `ext4` disk, FUSE 4 KiB block-deduplicated virtual cards) running `WonderLantern/zr-qemu` (`10.2.4`). Once C 2.00 plaintext `MAIN` and UI resource captures clear the owner-approval gate, we adapt `zr-qemu`'s Python MCU/ISR/DSID bindings to boot **unmodified stock C 2.00** first as a known-good oracle, derive ZR's 6K 3:2 readout plans and five video tables in Ghidra, prototype 6K 3:2 23.976/25/29.97p 12-bit RAW (R3D NE primary) in a static XIP cave inside QEMU, and then split handlers/tables into a CFexpress card payload (`A:\ZROG\OPENGATE.BIN`) behind passive 4-byte `B`/`BL` XIP gate stubs (`SAFE_MODE` + pending-boot crash latch).

Three systemic risks dominate this domain and dictate every phase boundary: (1) **cold-boot brick vectors** caused by placing code in unmapped zero-padding (`0x401a0000`), installing unconditional early-boot hooks, or overwriting 16-byte instruction windows (the exact root causes behind `Fenestra`'s upstream `"DO NOT FLASH"` warning on ZR C 1.10); (2) **persistent NVRAM restart loops (`FEN-CASE-0001`)** when custom frame-size/codec enums survive into stock firmware; and (3) **false-positive emulator runs** where QEMU's functional stubs mask real-silicon AF out-of-bounds 10-second live-view lockups (Z 8 issue #57), +240 KiB 3:2 playback buffer overruns (Z 8 issue #34), missing ARM64 I/D-cache maintenance, or outer `.bin` AES-CTR/CRC/SHA-1 repack bugs. We mitigate these by proving physical RX segment boot-copy bounds in Ghidra, enforcing single-instruction 4-byte `B`/`BL` hooks with preimage byte verification, unit-testing AF/playback math in `unicorn`, rebooting unpatched stock `MAIN` against patched NVRAM state in `zr-qemu`, and requiring an independent 100% byte-exact stock `ZR__0200.bin` unpack-repack proof.

## Key Findings

### Recommended Stack

Measured directly against the owner's Apple Silicon Mac (`arm64`, macOS 27.3, 24 GB unified RAM, `121 GiB` free APFS disk) and primary reference repositories (`zr-qemu`, `NikonFirmwarePatch`, `Fenestra`, `NLoader`). See [STACK.md](file://<repo>/.planning/research/STACK.md) for full details.

**Core technologies:**
- **Lima (`limactl`) + Ubuntu 24.04 LTS (`noble` `arm64`, Apple `vz` backend)**: Linux build/run host for `zr-qemu` — `zr-qemu` has zero `x86_64` dependencies; native `arm64` Linux preserves Apple Silicon NEON SIMD for `x265`/`x264`/QEMU TCG so hardcoded 3s/30s QMP socket deadlines do not expire, keeps proprietary run outputs on guest `ext4` (`64 GiB` sparse), caps guest RAM at `10 GiB`, and drops to `0 MB` host RAM on `limactl stop` (Docker Desktop `29.9.2` `linux/arm64` with named `ext4` volumes is a viable no-install fallback; never set `WSL_DISTRO_NAME=ubuntu-noble`).
- **`WonderLantern/zr-qemu` (`10.2.4` / `shared441`) + `libfuse2t64` (`--deduplicated-card`)**: EXPEED 7 `nikon-zr-lab` board emulator — only tool capable of booting ZR `MAIN`, rendering native UI, encoding Main10 HEVC and 6K R3D NE clips (`--jobs 2` build), and keeping 28 GB two-clip R3D runs inside disk budget via 4 KiB SQLite FUSE block deduplication.
- **Two-Stage Ghidra `12.2` (`analyzeHeadless` -> `REA_GHIDRA_PROJECT_PATH`) + `rea-agents@6.10.1`**: Static ARM64 reverse engineering — pre-importing `~88.16 MB` raw `MAIN` once (`MAXMEM=8G`, OpenJDK `25.0.5.1`, `-loader BinaryLoader -loader-baseAddr 0x40160000`) into `build/ghidra/` avoids REA's 330-second cold-import timeout and raw-binary checkpoint limitation, enabling sub-second `-noanalysis -readOnly` MCP queries under Node `v22.23.4` (`--tool-catalog-profile hot-cold`, `npx --offline` or global install).
- **Homebrew `llvm 23.1.6` + `lld 23.x` (`clang --target=aarch64-none-elf`, `ld.lld`, `llvm-objcopy`, `llvm-nm`)**: Bare-metal ARM64 compilation — matches all three Nikon reference codebases (none use `aarch64-none-elf-gcc`), enforcing `-ffreestanding -mgeneral-regs-only -mstrict-align` and zero writable XIP sections.
- **Python `3.12.16` (`.venv/bin/python -I`) + `capstone==5.0.7`, `unicorn>=2.1,<3`, `cryptography>=43,<47`, `pyusb>=1.2.1,<2`**: Host patcher, fail-closed instruction verifier, millisecond in-process ARM64 hook unit emulator, AES-256-CTR container verifier, and offline mock-transport PTP protocol modeler.

**Critical host rule:** Never run Ghidra headless/MCP analysis (`~9.5–10.5 GiB` RSS) and the Lima VM / `zr-qemu` (`~8–10 GiB` RSS) simultaneously on 24 GB RAM; verify `memory_pressure`, `vm.swapusage`, and `ps` before every heavy job.

### Expected Features

Derived from Z 8 v0.5.1 (`NikonFirmwarePatch`), ZR C 1.10 (`Fenestra`), ZR C 1.11 (`zr-qemu`), and Z 8/Z 6III (`NLoader`), adjusted for ZR C 2.00's 6K sensor and R3D NE pipeline. See [FEATURES.md](file://<repo>/.planning/research/FEATURES.md) for the full prioritization matrix.

**Must have (Milestone v1 table stakes):**
- **Lab & Zero-Contact Safety Baseline (`TS-LAB-1..3`)** — Antigravity REA MCP registration, ~88 MB Ghidra RAM/timeout benchmark, offline ZR USB service-mode (`0x94FD`/`0x94FF`, `0xF001`/`0xF032`/`0xF002`) specification & C 2.00 risk dossier, and automated secret/EULA git guards.
- **Owner-Gated C 2.00 Plaintext/Resource Resolution & Inner Container Codec (`TS-ACQ-1..2`)** — Approved C 2.00 `MAIN` + `0xa0_`/`0xe16c_` UI resource acquisition and clean-room `>16s4I` directory / big-endian `crc_hqx(..., 0)` parser-builder.
- **Stock ZR C 2.00 `zr-qemu` Bring-Up (`TS-EMU-1..2`)** — Native `arm64` Linux `zr-qemu` build adapted from C 1.11 to boot **unmodified** C 2.00 `MAIN` through English live view, stock 16:9 R3D NE/Main10 recording, and the Firmware Update menu.
- **ZR C 2.00 6K Open-Gate Mapping & Fail-Closed Patch Verifier (`TS-MOD-1..2`)** — Complete C 2.00 address manifest (Tables 1–5, 6K 3:2 sensor readout plan, R3D NE/N-RAW producers, Resource 80 pool, verified RX code caves) plus SHA-256/stock-byte/branch-range assertions.
- **Default-Inactive 6K 3:2 12-Bit RAW Mode (`23.976p / 25p / 29.97p`) (`TS-MOD-3..6`)** — Minimal passthrough loader + `SAFE_MODE` card bypass; primary **R3D NE 12-bit** 3:2 mode (N-RAW fallback) with scaled Resource 80 child pool (`unit × count ≤ 1,086,873,600`, `unit % 512 == 0`), `OWNER_STATE == 0` transaction gate, stock-safe NVRAM values, 3:2 live-view preview, AVC proxy height, `NCTG`/R3D metadata, AF coordinate clamping, and playback slot sizing.
- **4-Gate `zr-qemu` Qualification (`TS-EMU-3`) & Independent `ZR__0200.bin` Round-Trip / Pre-Flash Gate (`TS-ACQ-3..4`, `TS-MOD-7`)** — Automated cold boot, two 30-second decoded 3:2 clips, stock-settings reset + unpatched `MAIN` reboot check, Firmware Update menu reachability, 100% byte-exact stock `ZR__0200.bin` unpack-repack proof, modified-package range audit, and recovery dossier.

**Should have (high-value v1 Stage B / v1.x differentiators):**
- **Card-Resident Payload (`OPENGATE.BIN`) + Pending-Boot Crash Latch & Button Escape (`DF-1`, `DF-2`)** — Recommended for Milestone v1 Stage B so pulling the card or crashing once automatically reverts the camera to 100% stock execution without reflashing `MAIN`.
- **FUSE Block-Deduplicated Virtual Card (`DF-9`)** — Include early in emulator bring-up to prevent 28 GB R3D runs from exhausting SSD space.
- **Dual-RAW 3:2 (adding N-RAW `.NEV` alongside R3D NE `.R3D`, `DF-3`) & Cinema Quick Selector (`0xd2`, `DF-4`)** — Add in v1.x only after primary menu-selected 6K 3:2 RAW passes all four QEMU gates.

**Defer (v2+ / Separate Milestone) & Strict Anti-Features:**
- **Physical camera flashing (`AF-1`)** — Out of scope for Milestone v1; requires separate post-v1 owner approval and confirmed recovery path.
- **Downgrading below C 2.00 (`AF-2`), unapproved USB commands or `0xF1xx`/`0xF2xx` probing (`AF-3`), H.265/ProRes 3:2 (`AF-4`), full multi-app OS ports (`AF-5`), and raw NVRAM custom enum persistence (`AF-6`)** — Hard-blocked due to Wave5 VPU limits and brick risk.
- **Half-width 3:2 24–120p (`DF-5`), 6K 3:2 50/60p (`DF-6`), hardware PDAF outer-row calibration (`DF-7`), and Anamorphic Desqueeze (`DF-8`)** — Defer to v2+.

### Architecture Approach

Direct source inspection of `zr-qemu`, `Fenestra`, `NLoader`, and `NikonFirmwarePatch` uncovered two decisive architectural facts. First, **`zr-qemu`'s C hardware board (`nikon-zr-lab.c` / `nikon-z9-lab.c`) contains zero hardcoded C 1.11 hashes or PC traps** — every C 1.11 dependency is isolated in Python host modules (`probe.py`, `zr_mcu_bindings.py`'s 14 ISR PCs + 3 RAM addresses, `probe_zr_mcu.py`, `zr_data_registry.py`, `zr_resource_*_input.py`, `observe_zr_startup.py`, `zr_recording_pacing.py`, and `zr_video_callbacks.py`) and JSON profiles. Second, because `MAIN` executes XIP at `0x40160000..0x45000000` (modeled as read-only NOR ROM in `zr-qemu`) while allocatable guest work RAM sits **~24 GiB away** at `0xa00000000..0xa40000000`, a 4-byte ARM64 `B`/`BL` (`±128 MiB` range) cannot jump directly to card RAM, while 16-byte `LDR X16; BR X16` overwrites break PC-relative instruction windows and fault on NOR ROM. Therefore, **Option C — Thin 4-Byte `B`/`BL` XIP Gate Trampolines in verified `MAIN` RX slack indirecting via a RAM pointer to a card-loaded `OPENGATE.BIN` payload (built in two stages: Stage A static XIP cave prototype -> Stage B card-payload split)** — is the optimal architecture. See [ARCHITECTURE.md](file://<repo>/.planning/research/ARCHITECTURE.md).

**Major components:**
1. **Container Codec & Offline PTP Spec (`tools/zr_container.py`, `tools/container_codec.py`, `docs/`)** — Unpacks/reseals `ZR__0200.bin` (preserving stock `[0x000, 0x240)` RSA envelope in custom mode), verifies `crc_hqx`/`SHA-1(body||suffix)`/12-byte LCG tail, and specifies read-only `0x94FD`/`0x94FF` (`0xF001`/`0xF032`/`0xF002`) bounds with zero camera contact.
2. **Anchor-First Binary Mapper (`tools/binary_mapper.py` + Ghidra/REA -> `profiles/zr_c200_*.json`)** — Masks PC-relative immediates across 32-word C 1.11 instruction windows to locate C 2.00 QEMU bindings and traces from 24-byte Table 5 rate/bitrate records (`<HH3IQ`) to Tables 1–4, 6K sensor readout plans, and hook sites.
3. **Clean-Room `zr-qemu` C 2.00 Overlay (`qemu_adapter/` inside isolated Linux VM `ext4` worktree)** — Parameterizes `zr-qemu` for C 2.00 without executing `refs/` in place, validating stock and patched C 2.00 boot, R3D/N-RAW recording, NVRAM reboot safety, and Firmware Update menu navigation.
4. **Fail-Closed Open-Gate & Card-Payload Builder (`tools/build_opengate.py`, `loader/`)** — Verifies stock preimages and RX cave bounds, emits Stage A static XIP test builds and Stage B Thin XIP Gate + `A:\ZROG\OPENGATE.BIN` (`SAFE_MODE` + `AUTOLOAD_PENDING` crash guard + explicit ARM64 `DC CVAU`/`IC IVAU` cache maintenance), and proves exact patch reversibility.
5. **Pre-Flash Qualification & Container Gate Verifier (`tests/`, `docs/`)** — Combines 4-gate QEMU receipts, `unicorn` AF/playback bounds proofs, and 100% byte-exact `ZR__0200.bin` round-trip audits at the Milestone v1 stop boundary.

### Critical Pitfalls

Synthesized from documented EXPEED 7 incidents (`Fenestra` ZR C 1.10 brick warning, `FEN-CASE-0001` Zf restart loop, Z5II USB actuator lockups, and Z 8 hardware issues #3, #34, #47, #57). See [PITFALLS.md](file://<repo>/.planning/research/PITFALLS.md) for all 8 pitfalls and recovery playbooks.

1. **Unqualified `0x401a0000` Caves, Early-Boot Hooks, and 16-Byte Trampolines (`Fenestra` "DO NOT FLASH" Root Cause)** — `zr-qemu` maps flat `MAIN` padding as executable RAM, hiding physical boot-copy/MMU RX omissions; meanwhile unconditional UI/printf/event cold-boot hooks and 4-instruction `LDR X16; BR X16` overwrites crash before menus load (`$1,000+` mainboard replacement). *Prevention:* Prove stock bootloader/MMU RX coverage in Ghidra before choosing any cave; use only 4-byte `B`/`BL` hooks; never hook cold-boot initialization; gate activation behind `AppFirstStartComplete` + card `SAFE_MODE` / `AUTOLOAD_PENDING`.
2. **Persistent Banked NVRAM Settings Causing Stock Restart Loops (`FEN-CASE-0001`)** — Saving a custom frame-size/codec enum in Nikon's persistent data store causes unpatched stock firmware to index out of bounds on power-on before USB or menus start. *Prevention:* Keep persistent NVRAM IDs strictly within stock C 2.00 ranges (store 3:2 selection on card or volatile shadow state) and test rebooting **unpatched stock C 2.00 `MAIN`** against patched NVRAM snapshots in `zr-qemu`.
3. **False-Positive `zr-qemu` Runs Masking Hardware Freezes, Buffer Overruns, and Missing Cache Flushes** — `zr-qemu` omits Nikon's physical ISP, NeuPro AF engine, asynchronous DMA latency, and ARM64 I/D-cache incoherence; Z 8 v0.5.0 passed basic tests yet froze live view in 10s from 16:9 AF bounds (issue #57) and corrupted playback by +240 KiB per frame (issue #34). *Prevention:* Pair full-stream `decode-he`/`ffmpeg -xerror` clip audits in `zr-qemu` with `unicorn` unit sweeps over all AF coordinate transforms and 3:2 playback/Resource 80 buffer sizes, and emit explicit `DC CVAU -> DSB ISH -> IC IVAU -> DSB ISH -> ISB` barriers in the card loader.
4. **Outer AES-256-CTR Container Traps & Unproven ZR C 2.00 Same-Version Reflash** — In ZR's newer container, the 32 plaintext spaces at `[0x260, 0x280)` still advance the AES-CTR keystream by 2 blocks (`stream.update(bytes(32))`), CRCs use `crc_hqx(..., 0)` (not Z 9's `0xcd18`), `[0x254, 0x260)` uses a `digest[0]`-seeded LCG tail, and ZR same-version (`2.00 -> 2.00`) reflash behavior is publicly unverified. *Prevention:* Prove 100% SHA-256 byte identity on unmodified `ZR__0200.bin` unpack->repack first, and disassemble C 2.00's Firmware Update version-admission check in Ghidra.
5. **USB Service-Mode Hardware Hazards (`0xF1xx`/`0xF2xx`), Host 24 GB OOMs, and Proprietary Data Leaks** — `0xF1xx`/`0xF2xx` actuate physical hardware, unmapped `0xF032` reads hang USB, macOS `ptpcamerad` contends for USB `0x04B0`, concurrent Ghidra + QEMU thrash 24 GB RAM, and displaced `.inc` slices or QEMU `.ppm` LCD dumps leak Nikon IP. *Prevention:* Keep v1 USB work 100% offline with hard-coded `0xF0xx` allowlists, serialize Ghidra vs. Lima VM jobs, extract stock bytes dynamically at build time from gitignored `payloads/`, and audit `git status --ignored` before every local commit.

## Implications for Roadmap

Research reveals a clear **two-track firmware-free foundation (Phases 1–2)** separated by an **explicit owner-approval & plaintext/resource gate** from a **strictly linear C 2.00 mapping, baseline emulation, open-gate qualification, and container-verification pipeline (Phases 3–6)**:

### Phase 1: Host Lab Readiness, Guardrails & Offline USB Service-Mode Spec
**Rationale:** Zero external gates block local toolchain setup, RAM benchmarking, git IP guardrails, or offline protocol modeling. Completing the USB service-mode specification and C 2.00 risk dossier up front also equips the owner with clear facts if Fallback Route (c) is ever needed for Gate resolution.
**Delivers:** Antigravity `rea-agents@6.10.1` MCP registration (`--tool-catalog-profile hot-cold`), Homebrew `lld` + `.venv` (`capstone`, `unicorn`, `cryptography`, `pyusb`) setup, ~88 MB synthetic ARM64 headless Ghidra benchmark within `<11 GiB` RSS, pre-commit secret/EULA guardrails, and the zero-contact ZR USB service-mode (`0x94FD`/`0x94FF`, `0xF001`/`0xF032`/`0xF002`) specification + mock-transport unit tests.
**Addresses:** `TS-LAB-1`, `TS-LAB-2`, `TS-LAB-3`
**Avoids:** Pitfall 6 (USB `0xF1xx`/`0xF2xx` hazards & unmapped hangs), Pitfall 7 (Part A: 24 GB RAM / REA 330s timeout), Pitfall 8 (Nikon IP/keystream git leaks)

### Phase 2: Linux Emulator Host, Firmware-Free `zr-qemu` Build & Inner Container Codec
**Rationale:** Provisioning the `arm64` Ubuntu 24.04 VM, compiling `zr-qemu` (`10.2.4` + `x265`/`x264`/HE codec + FUSE deduplicated card), and building unit-tested inner `crc_hqx` container parsers require zero decrypted Nikon firmware and de-risk all host/Linux infrastructure before C 2.00 plaintext arrives.
**Delivers:** Configured `arm64` Ubuntu 24.04 Lima `vz` VM (`10 GiB` RAM, `64 GiB` `ext4`, `libfuse2t64` + `fusepy`), compiled `zr-qemu` passing firmware-free `tests/run.sh` + `--deduplicated-card` smoke tests outside tracked Git paths, and firmware-free unit-tested inner container directory/`crc_hqx` codec (`tools/container_codec.py` core).
**Uses:** Lima (`vz`), Ubuntu 24.04 `arm64`, `zr-qemu` `10.2.4`, `libx265-dev`/`libx264-dev`, `exfatprogs`, `libfuse2t64`, Python `3.12.16`
**Addresses:** `TS-EMU-1`, `TS-ACQ-2` (firmware-free parser/CRC core), `DF-9` (FUSE deduplicated card)
**Avoids:** Pitfall 7 (Part B: `x86_64` TCG slowdown, VirtioFS 3s QMP timeouts, `ninja` OOMs, 28 GB R3D SSD exhaustion, and `WSL_DISTRO_NAME=ubuntu-noble` trap)

### Phase 3: C 2.00 Plaintext/Resource Gate & Static Binary Mapping
**Rationale:** Once the plaintext `MAIN` + resource gate clears (with explicit per-action owner approval per `AGENTS.md` Rules 2–3), static binary discovery must run **before** either booting C 2.00 in `zr-qemu` or writing ARM64 hooks, because both `qemu_adapter/` and `build_opengate.py` consume the C 2.00 address/preimage manifests.
**Delivers:** Verified stock C 2.00 `MAIN` payload + resource capture inventory in gitignored `payloads/`/`captures/`, persistent `build/ghidra/zr_c200.gpr` project (`MAXMEM=8G`, `0x40160000`), Ghidra proofs of physical boot-copy/MMU RX code-cave bounds and C 2.00 Firmware Update version-comparison rules, `profiles/zr_c200_qemu.json` (all 19 `zr_mcu_bindings`, DSID getter, resource tables, video callbacks), and `profiles/zr_c200_opengate.json` (ZR 6K Tables 1–5, Resource 80 pool, R3D NE/N-RAW 3:2 sensor readout plans, and hook site preimages).
**Implements:** Static Binary Mapper (`tools/binary_mapper.py`) + Persistent Ghidra/REA Project
**Addresses:** `TS-ACQ-1`, `TS-MOD-1`
**Avoids:** Pitfall 1 (Part A: unqualified `0x401a0000` zero-padding caves), Pitfall 4 (copying Z 8 8.3K parameters or hash-swapping C 1.11 pins)

### Phase 4: Stock ZR C 2.00 `zr-qemu` Bring-Up & Regression Oracle
**Rationale:** Unmodified stock C 2.00 `MAIN` must boot cleanly, record valid 16:9 clips, and open the Firmware Update page in `zr-qemu` **before** a single byte of open-gate code is tested; otherwise, emulator ISR/resource binding shifts would be indistinguishable from open-gate patch bugs.
**Delivers:** Clean-room `qemu_adapter/` C 2.00 overlay (`c200_bindings.py`, C 2.00 resource framing, focus-gated UI recipes), automated stock C 2.00 English live-view boot with zero unacknowledged `Z9_UNKNOWN` MMIO faults, baseline 16:9 6K R3D NE and 4K Main10 clip recording + independent `decode-he`/`ffmpeg` verification, and scripted navigation to **Setup › Firmware Version / Update**.
**Implements:** C 2.00 `zr-qemu` Qualification Harness
**Addresses:** `TS-EMU-2`
**Avoids:** Pitfall 3 (Part A: superficial splash-screen "boot" without decode or Update-page proof), Pitfall 4 (Part A: silent MCU SPI/GPIO deadlocks on C 2.00)

### Phase 5: ZR C 2.00 6K 3:2 Open-Gate Patch, Card-Payload Split & 4-Gate QEMU Qualification
**Rationale:** With stock C 2.00 proven in `zr-qemu` and all 6K tables/hooks mapped, we first validate 6K 3:2 23.976/25/29.97p RAW recording via a Stage A static XIP cave (isolating video/sensor/pool math from loader mechanics) and then factor handlers/tables into Stage B's card-resident `OPENGATE.BIN` behind passive 4-byte `B`/`BL` XIP gates (`SAFE_MODE` + `AUTOLOAD_PENDING` crash latch) to satisfy the minimal-brick-surface requirement.
**Delivers:** Fail-closed stock-byte/relocation/reversibility builder (`tools/build_opengate.py`), `unicorn` unit test suite for AF coordinate transforms and 3:2 playback/Resource 80 buffer bounds, Stage A -> Stage B Thin XIP Gate + `A:\ZROG\OPENGATE.BIN` card payload (R3D NE 12-bit 3:2 primary; explicit ARM64 I/D-cache barriers; `OWNER_STATE == 0` transaction gate; stock-safe NVRAM storage), and complete 4-gate `zr-qemu` qualification receipts (card-absent 100% stock boot, two 30s decoded 3:2 clips, settings reset + unpatched stock `MAIN` NVRAM reboot test, and Firmware Update menu reachability).
**Implements:** Patch & Card-Payload Builder (`loader/`, `tools/build_opengate.py`)
**Addresses:** `TS-MOD-2`, `TS-MOD-3`, `TS-MOD-4`, `TS-MOD-5`, `TS-MOD-6`, `TS-EMU-3`, `DF-1`, `DF-2`
**Avoids:** Pitfall 1 (Part B: cold-boot hooks & 16-byte trampolines), Pitfall 2 (`FEN-CASE-0001` NVRAM restart loops), Pitfall 3 (Part B: AF 10s live-view freeze, +240 KiB playback overrun, missing I/D-cache flushes)

### Phase 6: Byte-Exact `ZR__0200.bin` Round-Trip Verifier & Pre-Flash Safety Gate (Milestone v1 Stop)
**Rationale:** Because `zr-qemu` bypasses Nikon's on-camera flash updater, outer `.bin` container packaging must pass an independent cryptographic and structural proof before Milestone v1 closes. Keeping this decoupled in Phase 6 ensures `K8` SHA-1 suffix availability never blocks Phases 3–5 if plaintext `MAIN` arrives first via another route.
**Delivers:** 100% SHA-256 byte-identical unpack->repack verification on unmodified `ZR__0200.bin` (once 48B AES-CTR + 8B suffix gate and owner approval clear), independent modified-package decrypt/CRC-16/SHA-1/LCG-tail/edit-range audit (or `.fxpatch` range artifact), verified C 2.00 version-admission findings, and the consolidated owner Pre-Flash Recovery Dossier & Stock-Return SOP — **stopping strictly prior to any physical camera flash**.
**Addresses:** `TS-ACQ-3`, `TS-ACQ-4`, `TS-MOD-7`, `DF-10`
**Avoids:** Pitfall 5 (32-byte AES-CTR space-prefix offset error, `crc_hqx` init mismatch, LCG tail bug, exFAT write corruption, and unproven same-version reflash assumptions)

### Phase Ordering Rationale

- **Front-loads all zero-gate work (Phases 1–2):** Host LLVM/REA tooling, USB safety specs, Linux VM setup, and `zr-qemu` compilation proceed immediately while external outreach (`drafts/`) or plaintext/key gate decisions mature.
- **Separates Plaintext `MAIN`, UI Resources, and Outer Container Secrets (`K8`):** Ghidra mapping (Phase 3) needs only C 2.00 `MAIN`; `zr-qemu` UI/recording (Phases 4–5) needs `MAIN` + `--resources`; outer `.bin` resealing (Phase 6) needs the 48B AES-CTR key+IV + 8B SHA-1 suffix. Ordering Phase 6 after QEMU qualification prevents `K8` suffix delays from stalling emulator engineering.
- **Enforces "Known-Good Stock Oracle Before Patch" (Phase 4 -> Phase 5) and "Static Pipeline Proof Before Dynamic Loader Split" (Phase 5 Stage A -> Stage B):** Eliminates multi-variable debugging across firmware version shifts, sensor/codec math, and RTOS card-loading mechanics.

### Research Flags

Phases likely needing deeper targeted research during planning (`/gsd-plan-phase --research-phase`):
- **Phase 3 (C 2.00 Static Binary Mapping):** High Firmware-Specific Discovery — C 2.00 (`+909,872` B over C 1.11) added H.265 Log3G10, R3D 3D LUT peaking, and UI changes; exact C 2.00 sensor 3:2 readout plan IDs, R3D NE 12-record projection constraints, physical boot-copy RX descriptors, and C 2.00 `0xF032` handler status must be verified directly inside C 2.00 `MAIN` once decrypted.
- **Phase 4 (Stock C 2.00 `zr-qemu` Bring-Up):** Medium Integration Uncertainty — Needs verification of whether C 1.10/C 1.11 `--resources` (`0xa0_` composite and `0xe16c_` fonts/icons) pass C 2.00's static resource integrity descriptors (`item9` / group `0x13` / `0x64`) without modification or require C 2.00-specific adjustments, plus C 2.00 menu key-count adjustments.
- **Phase 5 (6K 3:2 Open-Gate & Card-Payload Split):** High Domain Complexity — Selecting the minimal ~6 RTOS/card/MMU bindings (`card.open/read/close`, `memory.allocate`, MMU RX protection) on C 2.00 for Stage B `OPENGATE.BIN` and verifying ZR's non-EVF 4-inch LCD + HDMI AF/playback buffer geometry warrant focused phase-level verification against C 2.00 disassembly.

Phases with well-documented patterns (skip external research-phase; plan directly from existing specs):
- **Phase 1 (Host Lab Readiness & Offline USB Spec):** Fully specified across [STACK.md](file://<repo>/.planning/research/STACK.md), `AGENTS.md`, `refs/Fenestra/host/ptp_*.py`, and `refs/NLoader/crates/nloader-camera/src/memory_wire.rs`.
- **Phase 2 (Linux Lima VM & Firmware-Free `zr-qemu` Build):** Exact packages, Lima `vz` flags, `--jobs 2` build sequence, and FUSE `--deduplicated-card` dependencies are verified from `refs/zr-qemu/tools/build.py` and host measurements.
- **Phase 6 (Outer Container Round-Trip Verifier & Recovery Gate):** Exact byte offsets, 32-byte AES-CTR stream advance, `crc_hqx(..., 0)`, `SHA1(body + suffix)`, and 12-byte LCG tail formulas are already verified from `.claude/memory/zr-container-layout.md` and `refs/Fenestra/host/repack.py`.

## Confidence Assessment

| Area | Confidence | Notes |
|------|------------|-------|
| Stack | **HIGH** | Directly measured on this 24 GB Apple Silicon Mac (`df`, `memory_pressure`, `llvm 23.1.6` ELF64 emission, `rea-agents@6.10.1` guidance) and cross-checked line-by-line against `zr-qemu`, `NikonFirmwarePatch`, `Fenestra`, and `NLoader` build scripts. |
| Features | **MEDIUM-HIGH** | **HIGH** on Z 8 v0.5.1 open-gate mechanics, ZR C 1.10 (`Fenestra`) 109-row UI / R3D NE 12-record / `1.08 GB` Resource 80 pool structures, and safety anti-features; **MEDIUM** on whether R3D NE vs. N-RAW proves cleaner as primary 3:2 codec on C 2.00 until Ghidra inspection. |
| Architecture | **HIGH** | Verified directly from `nikon-zr-lab.c`, `nikon-z9-lab.c`, all `tools/zr/*.py` pin modules, ARM64 `±128 MiB` / NOR ROM rules, and `repack.py` custom-mode RSA envelope preservation. |
| Pitfalls | **HIGH** | Grounded in documented real-hardware incidents (`Fenestra` "DO NOT FLASH" C 1.10 linker/trampoline inspection, `FEN-CASE-0001`, Z5II `0xF1xx` lockups, and Z 8 issues #3, #34, #47, #57). |

**Overall confidence:** **HIGH** on engineering methodology, host/emulator architecture, container cryptography, and brick-prevention controls; **GATED (pending Phase 3 plaintext inspection)** on exact C 2.00 virtual addresses and C 2.00 USB service-mode status.

### Gaps to Address

- **Gap 1: External Plaintext `MAIN`, UI Resource Captures (`--resources`), and Outer Container Secrets (`48B` AES-CTR + `8B` SHA-1 Suffix):** `ZR__0111.bin` and `ZR__0200.bin` are in `firmware/` and proved to share one AES-256-CTR keystream, while owner outreach drafts in `drafts/` have not yet been sent. *Resolution:* Complete firmware-free Phases 1–2 immediately while tracking Gate Routes (a) WonderLantern key/resource exchange, (b) public tool updates, and (c) owner-approved read-only USB dump (if C 2.00 supports `0xF032`). Keep Ghidra/QEMU work decoupled from the `8B` SHA-1 suffix needed only in Phase 6.
- **Gap 2: Unknown USB Service-Mode (`0xF001`/`0xF032`) Behavior on ZR C 2.00:** Surveyed publicly on ZR C 1.11 (`Fenestra` issue #16), not C 2.00. *Resolution:* Keep Phase 1 100% zero-contact. If Path A/B decrypts C 2.00 `MAIN` first, inspect C 2.00's `0x94FD`/`0x94FF` PTP handler in Ghidra in Phase 3 to prove allowed apertures mathematically before any camera read is ever considered.
- **Gap 3: C 2.00 Resource Compatibility with V1.10/C1.11 `--resources` Captures:** C 2.00 added UI features that may alter `group 0x13` font/icon descriptors or `item9` defaults. *Resolution:* Verify C 2.00's static resource descriptor tables (`zr_resource_integrity_input.py` equivalents) during Phase 3/4 before launching full GUI sessions.
- **Gap 4: Unverified Physical Boot-Copy RX Caves & Same-Version (`2.00 -> 2.00`) Reflash Rules on ZR:** `Fenestra`'s `0x401a0000` padding is explicitly marked unqualified for silicon, and no public report confirms ZR same-version reflash. *Resolution:* Mandate static disassembly proof in Phase 3/6 of both (a) stock bootloader/MMU RX segment boundaries for our Thin XIP Gate stubs and (b) C 2.00's Firmware Update version-comparison routine.
- **Gap 5: Primary 3:2 RAW Codec Choice (R3D NE vs. N-RAW) & 6K 3:2 Sensor Timing on C 2.00:** ZR photo mode already reads full 3:2 `6048×4032` RAW, and `zr-qemu` validates 16:9 `6060×3410` R3D NE, but C 2.00 R3D NE vs. N-RAW 3:2 producer constraints must be checked in Ghidra. *Resolution:* Audit both `native_codec=7` (R3D NE, preferred for `zr-qemu` `--profile r3d` parity) and `type=6` (N-RAW fallback) during Phase 3 table mapping before committing Phase 5 hook targets.

## Sources

### Primary (HIGH confidence)
- **Stage 0 Repository Dossier (`.claude/memory/` & `tools/zr_container.py`)** — `zr-container-layout.md`, `zr-container-new-scheme.md` (measured 38.78% XOR zero bytes / 10.09 MB zero run across `ZR__0111.bin` and `ZR__0200.bin`), `z8-patch-model.md`, `z8-patch-tables.md`, `z8-patch-hooks.md`, `recovery-nikon-z.md`, `zr-service-mode-usb.md`, `safety-rules.md`, `lab-environment.md`, `ghidra-install.md`, `nikon-firmware-eula.md`
- **Local Apple Silicon Host Inspection & `rea-agents@6.10.1` Guidance** — Disk/RAM/swap telemetry, Homebrew `llvm 23.1.6` `aarch64-none-elf` ELF64 verification, `REA_GHIDRA_PROJECT_PATH` / `REA_GHIDRA_STARTUP_TIMEOUT_MS` / raw-binary checkpoint rules
- **`WonderLantern/zr-qemu` (`refs/zr-qemu` @ `a188b372`)** — `qemu/nikon-zr-lab.c`, `qemu/nikon-z9-lab.c`, `qemu/prepare_source.py`, `tools/build.py`, `tools/run_zr.py`, `tools/zr/probe.py`, `tools/zr/probe_zr_mcu.py`, `tools/zr/zr_mcu_bindings.py`, `tools/zr/zr_data_registry.py`, `tools/zr/zr_resource_*_input.py`, `tools/zr/observe_zr_startup.py`, `tools/zr/zr_recording_pacing.py`, `tools/zr/deduplicated_card.py`, `docs/shared441.md`, `docs/shared221.md`, `docs/zr-inputs.md`
- **`WonderLantern/Fenestra` (`refs/Fenestra` @ `f1c9e089`)** — `README.md` ("DO NOT FLASH" warning), `emulation/c110_menu.ld` (`0x401a0000` padding), `host/build_c110_menu.py`, `host/repack.py` (AES-CTR 32-byte advance, `crc_hqx` init `0`, LCG tail, custom-mode RSA envelope preservation), `src/platform/zr_c110/capture_*.c` (`Resource 80` `1,086,873,600`-byte pool, `OWNER_STATE == 0`, 109 rows, `0xd2` quick selector), `host/ptp_*.py`, issues #5, #11 (`FEN-CASE-0001`), and #16
- **`XinmiaoZhao/NikonFirmwarePatch` (`refs/NikonFirmwarePatch` @ `25fefa1e`, v0.5.1)** — `z8opengate/patcher.py`, `z8opengate/sites.py`, `z8patch/compiled.py`, `CHANGELOG.md`, `docs/opengate-nraw.md`, `docs/validation.md`, `docs/known-issues.md`, issues #3, #34, #47, #57
- **`ShiSheng233/NLoader` (`refs/NLoader` @ `731e20f7`)** — `docs/plan.md` (`SAFE_MODE`, `STATE.NLS` boot journal, ARM64 I/D-cache maintenance, package round-trip audit), `core/hook.c`, `crates/nloader-build/src/lib.rs`, `crates/nloader-camera/src/memory_wire.rs`

### Secondary (MEDIUM confidence)
- **Nikon ZR Official Specifications & C 2.00 Release Notes (2026-11-24)** — 24.5 MP partially-stacked full-frame sensor (`6048×4032` 3:2 stills, `6048×3402` 6K 16:9 23.976–59.94p in R3D NE 12-bit and N-RAW 12-bit), C 2.00 feature additions (H.265 Log3G10, R3D NE 3D LUT peaking), and Nikon's 2027 target window for official open gate / anamorphic desqueeze

### Tertiary (LOW confidence — requires Phase 3/6 Ghidra validation)
- **ZR C 2.00 Internal Virtual Addresses, USB Service-Mode (`0xF001`/`0xF032`) Presence, and Same-Version (`2.00 -> 2.00`) Flash Admission Rules** — Inferred from ZR C 1.10/1.11 and Z 8 C 3.11; must be proven directly from decrypted C 2.00 `MAIN` in Ghidra prior to reliance

---
*Research completed: 2026-11-27*
*Ready for roadmap: yes*
