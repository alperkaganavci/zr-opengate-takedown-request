# Project log (up to 2026-12-04)

> Formerly `.planning/STATE.md`, the state file of GSD. Moved on 2026-12-05. This is history: the narrative of the project with the directions and decisions of the owner, in order. The current state is in `.claude/memory/handoff.md` and in `notes/README.md`. The progress numbers below were those of GSD and are not current. A path that starts with `.planning/` is the old path of a note (see `notes/README.md`).

## Project Reference

See: .planning/PROJECT.md (updated 2026-11-27)

**Core value:** Enable and verify 3:2 open-gate recording for Nikon ZR firmware C 2.00 inside `zr-qemu` — proving that the patched firmware boots cleanly, records valid clips, resets custom settings safely, and opens the Firmware Update menu — without ever risking an unrecoverable brick on the owner's $2,000 camera.
**Current focus:** Phase 02 — Linux Emulator Host, Firmware-Free `zr-qemu` Build & Inner Container Codec

## Current Position

Phase: 02 (Linux Emulator Host, Firmware-Free `zr-qemu` Build & Inner Container Codec) — COMPLETE (3 of 3 plans done)
Plan: 3 of 3 complete (02-01 PKG-01, 02-02 EMU-01, 02-03 EMU-02). Next: Phase 3 entry — hard stop for explicit per-action owner approval on C 2.00 plaintext/resources (`AGENTS.md` Rules 2-3).
Status: Phase 02 complete; awaiting owner-gated Phase 3
Owner direction (2026-11-28): fix zr-qemu for C 2.00. Quick task 20261128-zr200-emulator-readiness completed the firmware-free prep (`tools/zr_pkg_diff.py` + C 1.11-vs-2.00 differential run map, C 2.00 gap fact card, issue #1 and Discord drafts). Phase 3 gate unchanged; the two unlock routes (upstream key material via goodwill, C 2.00 service-mode read) both need explicit owner approval.
Owner pivot (2026-11-28, night): self-research from 0 to end — local decrypt attempts approved, all ZR firmware versions to be downloaded. Phase 3 will be re-planned around keystream recovery. Camera contact happens only under per-command owner approval (steps 1-4 of the service-mode read were so approved and executed on 2026-11-28; see `docs/zr-service-mode-read-procedure.md` and `.claude/memory/keystream-recovery-route.md`).
Quick task 20261128-selfresearch-path (complete): C 1.10 package recovered from the live Nikon archive through Wayback-held redirect codes (SHA-256 matches the Fenestra pin; C 1.01 concluded never hosted); `tools/zr_dir_attack.py` recovered the inner component directory of all three packages with no key (count 3, application `eg2210_*.b` at container offset 29,002,000, C 2.00 application payload 89,067,221 — a new constant for the C 2.00 profile); `docs/zr-service-mode-read-procedure.md` written. Reports under gitignored `runs/`. Phase 3 re-planning can now start from a known directory and a known target size.
Owner direction (2026-11-28, after the self-research pivot): find the service mode and read from the camera memory. Quick task 20261128-selfresearch-path (complete): C 1.10 package recovered; `tools/zr_dir_attack.py` recovered the package directory with no key (C0 25,047,648 B at package offset 112, C1 3,954,190 B, application `eg2210_*.b` 88,157,349 B in 1.10 and 1.11 and 89,067,221 B in 2.00 at package offset 29,001,968). Quick task 20261128-camera-read-session (complete): first live session on the owner's camera in seven approved steps and five approved reads, no freeze. Component C0 (the kernel and low-level system) is in plain text for 1.10, 1.11 and 2.00 from its offset `0x15fc60`; the keystream is proven (decoded code valid at 17 of 17 points; two public emulator references match). The read command is a deny list: it denies the flash window `0x40000000..0x47FFFFFF` (Rule 3 up to `0x48000000`, Rule 4 end `>= 0x46480000`), the image of C0 in `0xa0_`, one window of 12 KiB, and run-time region 9 (the settings block). The application C2 runs from the flash and is not reachable through the read command. The package key is not found in the decoded part of C0 and not in the security window. Read E ran at a wrong address (error of the agent). The `0xe_` view carries data only from bus `0xe16c00000` up.
Quick task 20261128-application-unreachable (complete, after the context compaction, offline only, zero camera commands): candidate read F is withdrawn (the memory below bus `0xe16c00000` is never written, so the first 1,440,864 bytes of C0 are not in the work memory). The read command has two send paths, both processor copies. Two blocks inside the C0 image are never written and are byte-identical in 1.10, 1.11 and 2.00. The public machine model of the emulator project puts the application in a 128 MiB flash window at `0x40000000` (CPU reset vector `0x40160000`); the read gate denies that window and its only alias, so no memory read reaches the application code. The readable part of C0 has no crypto code or table (planted-positive test); the security window has no RSA structure. A zero-fill method on the packages gives about 25 KiB of application code. **The 48-byte key material is the only technical route to the plaintext application; the other route is the community.** Optional camera reads R1 to R3 wait for the approval of the owner.
Owner decision (2026-11-28, note on the optional reads): "Lets go this route but I will continue to it in antigravity. So lets save everything, both as for GSD and you also write a handoff so I can continue there." Quick task 20261128-antigravity-handoff (complete): the handoff for Antigravity is `docs/handoff-antigravity-camera-reads.md` (route R1 sparse scan above bus `0xe2a874400`, R2 run-time region 9 through `0xe_`, R3a sparse scan below the image of C0, R3b one test piece of 1 MiB, R3c full work-memory dump of 657 MiB in 657 pieces with a clean stop after 25 minutes). New tracked tools: `tools/zr_segment_reader.py` (piece reader with split of pieces in which the memory changes), `tools/zr_capture_assemble.py` (assembly), `tools/zr_keysearch.py` (search for the 48-byte key material in a dump; 4.1 million candidates per second with 12 processes). Tests: 130 passed, ip_guard clean. Zero camera commands since read E.
Owner direction (2026-11-28, night): "check and understand how arcane lantern works" and "do a deep research as to how we can possibly improve our chances ... we don't push any firmware to my camera at all ... We only read, never write ... research how Arcane Lantern works and how other exploits for Canon or Fuji work ... trace their steps and do the same with Nikon". Quick task 20261128-exploit-research (complete, zero camera commands): `docs/community-playbooks-and-zr-options.md`. ArcaneLantern is a Sony project (temporary RAM writes over the USB service protocol, no firmware flash, allowlist of packets). Canon, Fujifilm and Sigma used update files with no or weak protection plus a stock door (update menu, card script, boot from the card, USB jig mode). Three public Nikon sources change the route: `nightglasses/z7ii-qemu` documents Nikon's service family on a physical Z 7 II (`0x94FE` with `0xF033` is the memory write, reported absent on the ZR with 1.11); `Ran-ying/Z63` describes a read-only capture of the package key during a decryption by the camera (one key set serves ZR, Zf, Z6III, Z5II and Z50II); Nikon publishes the Linux part of the ZR firmware under GPL (board files with the memory map and a reserved shared area). Offline finding: the service command table has the fixed virtual address `0x44443f50` (read B used a wrong bus address). Reads alone cannot turn on open gate; they get the plain text and a tested design.
Owner decisions (2026-11-29): "we will never flash a firmware"; "we will try the same type of exploits people are using on Sony cameras, such as writing to ram"; "for now yes" to an approval for each read; "lets try to do everything ourselves". Quick task 20261129-owner-decisions-single-pass (complete, zero camera commands): new read mode `--passes 1` (each byte once, half the time) with tests (136 passed); Nikon's kernel source has no service-command code and no allocator code; decoded C0 has no Linux strings; the handoff for camera reads has an addendum with reads R4 (service command table), R6a/R6b/R6c (probes of the shared area and the Linux RAM) and the key capture R5 with the exact procedure. Antigravity ran no camera read.
Reads of 2026-11-29 (R4, R6a, R6b, R7, R8, R9; each with the approval of the owner; 80 pieces, no error, no freeze): the production ZR uses the pt1 memory map of Nikon's board files (Linux kernel Image in plain text at bus 0xe08800000; initial RAM file system at bus 0xe08e56000; reserved shared area at bus 0xe15c00000; boot data of the real-time system at bus 0xe02800000). The shared area holds the Linux kernel log, a control block of 32 IPC channels and a pool of 2 MiB. The baseline of the shared area holds no key (self-test PASS, five search passes, 0 hits). The service command table is not at the two guessed bus addresses; its physical address is unknown. Quick task 20261129-save-point-r9 (complete): resume file.
Milestone (2026-11-29, after the save point): the package key is recovered with reads only. Quick task 20261129-r5-key-found (complete). The owner put the official 2.00 file on the card and opened the page "Firmware version" with the cable unplugged; nobody selected "Update (from memory card)". On the ZR, the cable makes the camera leave the page; the key stayed in the shared memory. Read R5-1 (shared area, 16 MiB) holds the AES key at area offset 0x349e00; only the new key-only search (`tools/zr_keysearch.py scankey`) found it (the counter is not near the key); the baseline of the normal state has no key. The owner wrote "go decrypt": `tools/zr_decrypt.py` decrypted ZR 1.10, 1.11 and 2.00 with all CRC checks (five components each; `eg` is the application, 89,067,221 bytes in 2.00). Read R5-2 (Linux memory, 212 MiB) holds the Linux user land in plain text (3,253 files; `LaSecurity`) and the RSA private key text. Key file, captures and decrypted parts are local only. Tracked: `docs/key-recovery-r5.md`, the tools with tests, the memory cards. Detail: `.planning/quick/20261129-r5-key-found/SUMMARY.md`. Static analysis of the decrypted application on the same day: the service command table has 192 commands (the same set in 1.10, 1.11 and 2.00), and `F033` is a memory write of up to 1024 bytes behind the same gate as the read (`docs/service-command-table.md`). A RAM write still needs the explicit approval of the owner. Owner direction: the open-gate analysis goes to Antigravity (`docs/handoff-antigravity-open-gate-analysis.md`).
Last activity: 2026-11-29 — Quick task 20261129-r5-key-found complete

Progress: [███░░░░░░░] 33%

## Performance Metrics

**Velocity:**
- Total plans completed: 6
- Average duration: 22 min
- Total execution time: 2.2 hours

**By Phase:**

| Phase | Plans | Total | Avg/Plan |
|-------|-------|-------|----------|
| 01 | 3 | 52 min | 17 min |
| 02 | 3 | 80 min | 27 min |

**Recent Trend:**
- Last 5 plans: 01-01 (16m), 01-02 + 01-03 (36m), 02-01 (25m), 02-02 (20m), 02-03 (35m)
- Trend: steady

*Updated after each plan completion*

## Accumulated Context

### Decisions

Decisions are logged in PROJECT.md Key Decisions table.
Recent decisions affecting current work:

- [Init]: Target firmware C 2.00 to match the owner's Nikon ZR and avoid unverified downgrade risks.
- [Init]: Milestone v1 stops strictly at `zr-qemu` 4-gate qualification, byte-exact `ZR__0200.bin` round-trip proof, and the Pre-Flash Recovery Gate Dossier (zero physical camera flashing).
- [Init]: Use Thin 4-Byte `B`/`BL` XIP Gate stubs in verified `MAIN` RX slack indirecting to card-loaded `A:\ZROG\OPENGATE.BIN` (`SAFE_MODE` + `AUTOLOAD_PENDING` crash latch).
- [Init]: Serialize Ghidra headless/REA jobs (`MAXMEM=8G`) against the `arm64` Ubuntu 24.04 Lima `vz` VM (`10 GiB` cap) on the 24 GB Mac.
- [Phase 01]: Prepend a deterministic 4 KiB `ET_EXEC` `EM_AARCH64` single-`PT_LOAD` ELF64 header at `0x40160000` (`wrap_raw_arm64_as_elf64`) when binding `rea-agents@6.10.1` via `REA_GHIDRA_PROJECT_PATH` (`2.0079 GiB` peak RSS `< 11 GiB`, `5.446 s` warm query).
- [Phase 01]: Classify Nikon ZR firmware C 2.00 USB service mode as `UNVERIFIED` until Phase 3 static Ghidra disassembly of C 2.00 `MAIN` (`0x94FD`/`0x94FF`).
- [Phase 02]: Lima 2.x base-template merging APPENDS list entries, so `mounts: []` cannot clear the inherited host-home mount — `tools/zr_vm.py build_create_cmd` always passes `--mount-none` (applies yq `.mounts = null` after the merge; verified against lima v2.3.0 source and live).
- [Phase 02]: Post-stop VM RSS is attributed per-instance via `lsof` on `~/.lima/zr-noble/disk` + name-scoped `limactl`/`hostagent` ps scan, because Docker Desktop's own VM keeps a `com.apple.Virtualization.VirtualMachine` XPC process resident on this Mac.
- [Phase 02]: The EMU-02 dedup proof writes 64 individual page-aligned 4 KiB pages (one large FUSE write can split a page mid-boundary and leave a transient orphan block; `unique_blocks` counts every block ever stored, so the per-page `pages`-table mapping is the authoritative proof).
- [Phase 02]: Upstream `check_*` tools open `--output` with exclusive mode `x` and never create parent dirs — the runner provisions `runs/` and clears stale outputs so reruns stay idempotent; ZR's `tools/zr/virtual_recording_card.py` must sit ahead of `tools/` on `sys.path` to avoid the Z9 module shadow.

### Pending Todos

None yet.

### Blockers/Concerns

- [Phase 3 Gate]: C 2.00 plaintext `MAIN` and `0xa0_`/`0xe16c_` UI resource captures require explicit per-action owner approval (`AGENTS.md` Rules 2–3) and external key/capture resolution.
- [Blocker, 2026-11-28]: no camera read reaches the application (flash window at `0x40000000`, denied by the read gate). Phase 3 needs the 48-byte key material or the community. See `.claude/memory/zr-application-in-flash-window.md`.
- [Resolved 2026-11-29]: the blocker above and the Phase 3 gate for the C 2.00 plaintext are open now: the owner approved the decryption ("go decrypt"), and the three packages are decrypted locally. The Phase 6 gate (the 8-byte SHA-1 suffix for a byte-exact outer round-trip) stays: the suffix is not needed for a decryption. The owner plans no modified firmware.
- [Route, 2026-11-28, night]: three read-only ways to the key material now exist: the Linux RAM and the reserved shared area are inside the range of the read command (Nikon board files), a public Z 6 III write-up reads the key there during a decryption by the camera, and two public parties hold the plain text or the key. The key is not in RAM in the normal state. See `.claude/memory/zr-key-capture-route.md`.
- [Owner rule, 2026-11-28]: "We only read, never write." No firmware flash and no RAM write. Each read still needs the approval of the owner for that command.
- [Phase 6 Gate]: Outer `ZR__0200.bin` byte-exact round-trip verification requires the 48-byte AES-256-CTR key+IV and 8-byte SHA-1 suffix plus explicit owner approval (`AGENTS.md` Rule 2).

### Quick Tasks Completed

| # | Description | Date | Commit | Directory |
|---|-------------|------|--------|-----------|
| 261127-skj | Complete Phase 1 Wave 2 (01-02) and Wave 3 (01-03) | 2026-11-27 | 58bf79f | [261127-skj-continue](sessions/2026-11-27-261127-skj-continue.md) |
| 20261128-zr200 | zr-qemu C 2.00 emulator-readiness prep, firmware-free: `tools/zr_pkg_diff.py` differential run map (71,726,401 changed bytes), C 2.00 gap fact card, issue #1 + Discord draft updates | 2026-11-28 | uncommitted | [20261128-zr200-emulator-readiness](sessions/2026-11-28-zr200-emulator-readiness.md) |
| 20261128-selfresearch | Self-research path: C 1.10 recovered, package directory recovered with no key, service-mode read procedure | 2026-11-28 | 33cdaf9 | [20261128-selfresearch-path](sessions/2026-11-28-selfresearch-path.md) |
| 20261128-camera | State save after the first live camera session and the analysis of C0: C0 decoded for three versions, read gate and memory map decoded, reads A-E recorded | 2026-11-28 | see SUMMARY | [20261128-camera-read-session](sessions/2026-11-28-camera-read-session.md) |
| 20261128-unreachable | Read F withdrawn; the application is in the flash window and no memory read reaches it; no crypto code in the readable C0; zero-fill method gives about 25 KiB; candidate reads R1-R3 defined | 2026-11-28 | see SUMMARY | [20261128-application-unreachable](sessions/2026-11-28-application-unreachable.md) |
| 20261128-antigravity | Handoff to Antigravity for camera reads R1-R3: handoff document, piece reader with split and clean time limit, assembler for mixed piece sizes, key search tool; corrected plan of R3 | 2026-11-28 | see SUMMARY | [20261128-antigravity-handoff](sessions/2026-11-28-antigravity-handoff.md) |
| 20261128-research | Exploit research: ArcaneLantern, Canon, Fujifilm, Sigma, Nikon Z playbooks; Nikon GPL source of ZR 2.00 with the memory map; read-only key capture route; candidate reads R4, R6, R5; owner rule read only | 2026-11-28 | bbd2013 | [20261128-exploit-research](sessions/2026-11-28-exploit-research.md) |
| 20261129-decisions | Owner decisions (never flash, RAM write later, do it ourselves), one-pass read mode, reads R4 and R6, key capture plan in the handoff addendum | 2026-11-29 | 3bebc70 | [20261129-owner-decisions-single-pass](sessions/2026-11-29-owner-decisions-single-pass.md) |
| 20261129-savepoint | Save point before the compaction: reads R4, R6a, R6b, R7, R8, R9 done with no error; pt1 memory map confirmed; baseline of the shared area clean; R5 key capture ready; resume file | 2026-11-29 | 796423e | [20261129-save-point-r9](sessions/2026-11-29-save-point-r9.md) |
| 20261129-key | R5: the package key recovered from the camera memory with reads only; key-only search; ZR 1.10, 1.11 and 2.00 decrypted with all CRC checks (`tools/zr_decrypt.py`); Linux user land captured; document `docs/key-recovery-r5.md`; resume file | 2026-11-29 | see SUMMARY | [20261129-r5-key-found](sessions/2026-11-29-r5-key-found.md) |
| 20261129-tables | Offline T1/T2/T3 analysis of `eg2210_0200i0.b` and 1.11: runtime map, 109-row movie tables, coded `6060x3410` Table 5, flash-vs-RAM verdict (`docs/open-gate-tables.md`) | 2026-11-29 | 43a4f4a | [20261129-eg-open-gate-tables](sessions/2026-11-29-eg-open-gate-tables.md) |
| 20261129-svcdisp | Offline Option C: PTP service dispatcher, `F033` pre-gate RX behavior, data container hangs, and 192-command classification (`docs/service-dispatcher.md`) | 2026-11-29 | 99c8aff | [20261129-service-dispatcher](sessions/2026-11-29-service-dispatcher.md) |
| 20261129-optA1 | Option A Steps 1 & 2 save points: `zr-noble` config/receipts checked (`zr_vm.py start` refused at `507.0 MiB` free swap); C 2.00 emulator pin set, item 9 ROM default, and capture gap documented (`docs/zr-qemu-c200-inputs.md`) | 2026-11-29 | 39b2c17 | [20261129-option-a-step1-step2](sessions/2026-11-29-option-a-step1-step2.md) |
| 20261129-optA3 | Option A Step 3 save point: `--max-swap-used-mib`, first C 2.00 boot in `zr-qemu` (`4.0477s` virtual, item `0x09` pass, graphics/LCD init, stops on orientation I2C3 reg `0x77`), `docs/zr-qemu-c200-boot.md` | 2026-11-29 | 6f0cca0 | [20261129-option-a-step3-boot](sessions/2026-11-29-option-a-step3-boot.md) |
| 20261129-optAB | Option B (MMU study) & Option A Steps 4–6 complete: `0x413867D8` MMU+TLBI+IC, live L2->L3 remap `0x42C2DC80` -> `0xA07002C80`, orientation `0x77` diagnosis, C 2.00 3:2 spec + live RAM write proof | 2026-11-29 | 5f957b9 | [20261129-option-a-b-complete](sessions/2026-11-29-option-a-b-complete.md) |
| 20261129-c200og | C 2.00 Open-Gate ARM64 hooks (`og_hooks.S`, `208` B), Unicorn suite (`test_zr_opengate_patch.py`), resource framer (`zr_c200_resources.py`), and `11.51 s` unblocked QEMU boot + live hook injection | 2026-11-29 | b1cbf9d | [20261129-c200-opengate-toolchain](sessions/2026-11-29-c200-opengate-toolchain.md) |
| 20261129-zcoderev | ZCode review fixes (Parts A & B1–B4): spans `0x540000`/`0x300000` + registry drift refusal, Region 9 deny gate, proven `OG_CTRL_ADDR 0xA065CF000`, `<= 30p` shared N-RAW/R3D NE hook, full-function Unicorn tests | 2026-11-29 | local | [20261129-zcode-review-fixes-ab](sessions/2026-11-29-zcode-review-fixes-ab.md) |
| 20261130-ram-injector | Step 2 offline artifacts and IA1–IA4 on the pure RAM-only route in zr-qemu (apply+chain, `6060x4040` clip, safe-mode stock clip, Firmware version page) | 2026-12-01 | 738e47d | [20261130-ram-injector-ia1-ia2](sessions/2026-11-30-ram-injector-ia1-ia2.md) |
| 20261205-schema2 | RAM injector plan schema 2 after a review of 9 findings, plan sender with a dry-run default, emulator lines 1 to 6, camera package at the approval gate of the owner | 2026-12-05 | 2726c45 | [20261205-ram-injector-schema2](sessions/2026-12-05-ram-injector-schema2.md) |

## Deferred Items

| Category | Item | Status | Deferred At | Milestone |
|----------|------|--------|-------------|-----------|
| EMU-01 live receipt | Rerun `tools/zr_vm.py qualify-lifecycle` in a green swap window | CLOSED 2026-11-28 during plan 02-03 (10/10 checks true, `post_stop_vz_rss_bytes == 0`, receipt at `build/zr-qemu/vm_lifecycle_receipt.json`; refusal history preserved in `vm_lifecycle_precheck_refusal.txt`) | 02-02 (2026-11-28) | v1 |

## Session Continuity

Last session: 2026-11-29
Stopped at: B6.1 diagnosis session D1 in `zr-qemu` (paused by the owner, weekly usage low; no stage accepted).
Resume file: .planning/quick/20261129-zcode-b6-diagnosis-paused/SUMMARY.md (then .claude/memory/handoff.md entry `000s`)
Next: Read the D1 receipts in `build/zr-qemu/runs/d1/`. Fix the stall after the selector switch. Then B6.1, B6.2, B6.3, D4. Zero camera commands.

## Original metadata (GSD front matter, kept for reference)

> These fields were the state of GSD on its last day. They are not current. The current state is in `.claude/memory/handoff.md`.

```yaml
gsd_state_version: "1.0"
current_phase: 02
current_phase_name: Linux Emulator Host, Firmware-Free `zr-qemu` Build & Inner Container Codec
status: phase_complete
stopped_at: ZCode review fixes (Parts A & B1–B4) complete and verified (2026-11-29): `zr_c200_resources.py` (`0x0A`/`0x0B`/`0x0D`, spans `0x540000` & `0x300000`, registry drift refusal, Region 9 + Rule 3), proven `OG_CTRL_ADDR = 0xA065CF000` (`L3 0x60000A065CF74F`, WB RW), `<= 30p` shared N-RAW/R3D NE Table 5 hook (`232` B), epilogue/RET checks, and full-function Unicorn tests. Ready at Part C pre-check. `zr-noble` stopped (`0` VM RSS).
last_updated: "2026-12-04T23:10:00.000Z"
last_activity: 2026-12-05
last_activity_desc: RAM injector plan schema 2 and sender built, camera package at the approval gate (quick task 20261205-schema2)
state_head: ef10d10
progress:
  total_phases: 6
  completed_phases: 2
  total_plans: 6
  completed_plans: 6
  percent: 33
```
