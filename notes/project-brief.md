# Nikon ZR Open-Gate Firmware (NIKONZR-REA)

> Formerly `.planning/PROJECT.md`. Moved to `notes/` on 2026-12-05, when GSD was removed from the repository. The text is the original text.

## What This Is

A safety-first firmware reverse-engineering, emulation, and patching project to enable 3:2 open-gate video recording on the owner's Nikon ZR running firmware C 2.00. Milestone v1 takes the Stage 0 research lab through offline tooling readiness, plaintext C 2.00 acquisition, Linux `zr-qemu` bring-up, ARM64 table/hook mapping, and emulator-qualified open-gate patching — stopping at the pre-flash safety and container-repack gate before touching the physical camera.

## Core Value

Enable and verify 3:2 open-gate recording for Nikon ZR firmware C 2.00 inside `zr-qemu` — proving that the patched firmware boots cleanly, records valid clips, resets custom settings safely, and opens the Firmware Update menu — without ever risking an unrecoverable brick on the owner's $2,000 camera.

## Requirements

### Validated

- ✓ Read-only outer header and AES-256-CTR ciphertext XOR inspector (`tools/zr_container.py`) proving `ZR__0111.bin` and `ZR__0200.bin` share one keystream — Stage 0
- ✓ Local ARM64 reverse-engineering lab (Python 3.12.16, Ghidra 12.2, JDK 25, self-built arm64 decompiler, REA 6.10.1) and read-only reference clones in `refs/` — Stage 0
- ✓ Architectural study of the Z 8 C 3.11 open-gate patch (`NikonFirmwarePatch` v0.5.1: five tables, code-cave layout, ~106 ARM64 hook sites) and Nikon Z recovery dossier — Stage 0

### Active

- [ ] Register REA 6.10.1 MCP and skill for Antigravity and benchmark Ghidra 12.2 headless analysis on an ~88 MB raw ARM64 image within the 24 GB Mac RAM budget
- [ ] Write a read-only ZR USB service-mode specification and C 2.00 risk assessment from `Fenestra` PTP sources with zero camera contact
- [ ] Track and resolve the plaintext C 2.00 `MAIN` + camera resource gate (via external key/capture material, public tool updates, or owner-approved read-only USB service-mode dump)
- [ ] Provision an Ubuntu Linux build environment on macOS (evaluating Lima, OrbStack, UTM, or Docker) and build `zr-qemu` locally without committing run outputs
- [ ] Adapt `zr-qemu` from its hardcoded C 1.11 profile and resource SHA-256 checks to boot stock ZR C 2.00 `MAIN` and reach live view, video recording, and the Firmware Update page
- [ ] Locate the ZR C 2.00 equivalents of the Z 8 open-gate tables (rate/bitrate records, frame-size menu, row, event, and page structures), code caves, and ARM64 hook groups in Ghidra
- [ ] Implement a byte-checked open-gate 3:2 patch/loader for ZR C 2.00 (targeting a small loader + card-resident payload design where feasible) and qualify boot, 3:2 recording, stock-settings reset, and Firmware Update menu navigation inside `zr-qemu`
- [ ] Build a byte-exact `ZR__0200.bin` outer-container round-trip verifier (once key/suffix/RSA material is available) and complete the pre-flash recovery checklist

### Out of Scope

- Physical firmware flashing onto the owner's Nikon ZR in Milestone v1 — v1 ends at QEMU qualification, container round-trip verification, and recovery-gate review; any real flash requires separate owner approval at that moment
- Downgrading the owner's Nikon ZR below C 2.00 — Camera runs C 2.00; downgrades carry unverified brick risk
- Executing any USB/PTP command against the camera without separate per-command owner approval — Even a service-mode memory read counts as a camera command under `AGENTS.md`
- Decrypting, patching, or repacking a Nikon firmware package without explicit owner approval for that specific action — Enforced by `AGENTS.md` Safety Rule 2
- Committing, pushing, or uploading firmware binaries, keys, captures, decrypted payloads, or emulator run outputs — Restricted by Nikon License Agreement and `.gitignore`
- Publishing the shared AES-256-CTR keystream weakness without owner approval — Requires responsible-disclosure review

## Context

- **Camera & Target Firmware**: The owner's Nikon ZR runs firmware C 2.00 (`ZR__0200.bin`). Nikon announced official open-gate recording and anamorphic desqueeze for ZR only as a 2027 goal. Targeting C 2.00 matches the camera and avoids any downgrade.
- **Outer Container & Keystream Finding**: ZR uses Nikon's newer firmware container (`[0x000, 0x260)` 608-byte header, `[0x260, 0x280)` 32 spaces, `[0x280, end)` AES-256-CTR ciphertext). `tools/zr_container.py` measured 38.78% zero bytes (longest zero run: 10.09 MB) when XORing `ZR__0111.bin` and `ZR__0200.bin`, confirming reuse of the same AES key and initial counter across ZR versions. Repacking requires three non-public items: a 48-byte key+counter, an 8-byte SHA-1 suffix, and an RSA-2048 public key.
- **Alternative Plaintext Route (USB Service Mode)**: `Fenestra` issue #16 documents vendor PTP opcodes (`0x94FD`/`0x94FE`/`0x94FF`, `0xF001` enter, `0xF032` memory read, `0xF002` exit) on stock ZR C 1.11 that read RAM (`0xa0_`) and executable/resource apertures (`0xe_`). Behavior on C 2.00 is currently unknown, and `0xF1xx`/`0xF2xx` hardware commands or unmapped reads carry hang/state risks.
- **Emulator (`zr-qemu`) Mechanics & Hurdles**: `WonderLantern/zr-qemu` emulates EXPEED 7 on QEMU 10.2.4. It does not flash `.bin` containers; it loads a decrypted `MAIN` binary directly (`--firmware`) alongside captured camera resource regions (`--resources`: `0xa00000000-0xa16bff000` metadata and `0xe16c00000-0xe2a874400` fonts/icons). Four hurdles exist for this project:
  1. Linux build host required (`ubuntu-noble` toolchain, `libfuse2`, ~40 GiB headroom for R3D tests) via VM/container on macOS.
  2. Decrypted C 2.00 `MAIN` payload required.
  3. Compatible camera resource captures required for native UI rendering.
  4. `zr-qemu` profiles and SHA-256 input checks are pinned to C 1.11 and must be adapted for C 2.00.
  Because `zr-qemu` bypasses the camera's flash updater, outer `.bin` repacking must be verified independently via byte-exact round-trip reconstruction of stock `ZR__0200.bin`.
- **Z 8 Open-Gate Blueprint**: `XinmiaoZhao/NikonFirmwarePatch` v0.5.1 (for Z 8 C 3.11) adds N-RAW 3:2 modes by editing five tables (frame-size menu, row table, event pointers, frame-size page, and 24-byte rate/bitrate records), adding quality tiers/icons/strings, and installing ~106 ARM64 `B`/`BL` hooks into code caves after verifying stock bytes at each site. Note that Z 8 is an 8.3K sensor while ZR uses a 6K sensor (6016x4016 class / R3D NE & N-RAW pipeline), so ZR sensor readout plans and dimensions must be derived from ZR C 2.00 `MAIN` rather than copied blindly.
- **Recovery Reality**: A Nikon Z body has a known user recovery path only if it boots far enough to enter the Firmware Update menu (or recovers from an invalid saved movie setting via photo-mode switch, per `FEN-CASE-0001`). A non-booting camera requires Nikon mainboard replacement (~EUR 880 / >$1,000).
- **Workspace Memory Dual-Tracking**: Development moved from ZCode to Antigravity on 2026-11-27. GSD manages `.planning/` and `GEMINI.md`, while durable fact cards in `.claude/memory/` (`MEMORY.md` and `handoff.md`) remain maintained per `AGENTS.md`.

## Constraints

- **Safety (Hard Stops)**: Follow `AGENTS.md` Rules 1–6 unconditionally — no physical flash, no decrypt/patch/repack, and no USB/service-mode camera command without explicit separate owner approval for each action; every build must boot in QEMU and reach the Firmware Update page before any flash discussion; reset all movie/photo settings to stock before returning to stock firmware.
- **Data & IP Isolation**: Never commit, push, or upload `firmware/`, `refs/`, `keys/`, `captures/`, `payloads/`, `build/`, or `runs/`. Never execute untrusted code directly from `refs/`.
- **Git Discipline**: Local GSD commits for `.planning/` and `GEMINI.md` are approved by the owner; never run `git push` or `gh auth switch` unless the owner explicitly asks.
- **Host Hardware**: Apple Silicon Mac with 24 GB RAM. Run at most one heavy job (Ghidra headless analysis or QEMU compilation/run) at a time after checking `memory_pressure`, `vm.swapusage`, and `ps`.
- **Toolchain Versions**: Use `~/.nvm/versions/node/v22.23.4/bin` first in `PATH` for REA (`rea-agents@6.10.1`), `GHIDRA_INSTALL_DIR=~/Applications/ghidra-12.2/ghidra_12.2_PUBLIC`, `JAVA_HOME=/opt/homebrew/opt/openjdk@25/libexec/openjdk.jdk/Contents/Home`, and `.venv/bin/python -I` (Python 3.12) for scripts parsing external binaries.
- **Communication Style**: Write user-facing prose in ASD-STE100 style (short active sentences, lists, no semicolons, literal failure reporting).

## Key Decisions

| Decision | Rationale | Outcome |
|----------|-----------|---------|
| Target firmware C 2.00 | Matches the owner's Nikon ZR (`2.00`) and avoids unverified downgrade risks | ✓ Good |
| Milestone v1 stops at emulator qualification + recovery gate (no physical flash) | QEMU absorbs crash/boot-loop risk on host; physical flash awaits proven recovery path and separate owner approval | — Pending |
| Skip `/gsd-map-codebase` and import `.claude/memory/` Stage 0 dossier | Only `tools/zr_container.py` exists as project code while `.claude/memory/` already documents container, Z 8 patch, and recovery facts | ✓ Good |
| Allow local GSD git commits for `.planning/` docs only (no `git push`) | Preserves atomic GSD state checkpoints locally while honoring data isolation and remote push control | ✓ Good |
| Defer macOS Linux host choice (Lima / OrbStack / UTM / Docker) to the emulator phase | Lets us inspect installed tools, disk headroom (~40 GiB), and FUSE/RAM behavior on this 24 GB Mac before locking a VM runtime | — Pending |
| Prefer small camera loader + SD/CFexpress card payload architecture (WonderLantern Z30/Z5 style) | Minimizes modifications to onboard `MAIN` flash and reduces brick surface compared to monolithic binary edits | — Pending |

## Evolution

This document evolves at phase transitions and milestone boundaries.

**After each phase transition** (via `/gsd-transition`):
1. Requirements invalidated? → Move to Out of Scope with reason
2. Requirements validated? → Move to Validated with phase reference
3. New requirements emerged? → Add to Active
4. Decisions to log? → Add to Key Decisions
5. "What This Is" still accurate? → Update if drifted

**After each milestone** (via `/gsd-complete-milestone`):
1. Full review of all sections
2. Core Value check — still the right priority?
3. Audit Out of Scope — reasons still valid?
4. Update Context with current state

---
*Last updated: 2026-11-27 after initialization*
