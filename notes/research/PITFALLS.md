# Pitfalls Research

> Formerly `.planning/research/PITFALLS.md`. Moved to `notes/` on 2026-12-05, when GSD was removed from the repository. The text is the original text.

**Domain:** Nikon ZR (EXPEED 7 / Firmware C 2.00) Firmware Reverse Engineering, USB Service Mode, `zr-qemu` Emulation, ARM64 Open-Gate Patching, and Brick Prevention
**Researched:** 2026-11-27
**Confidence:** HIGH (grounded in Stage 0 measurements and primary source inspection of `Fenestra`, `zr-qemu`, `NikonFirmwarePatch` v0.5.1, `NLoader`, and `nikon-fw-key-tool`)

## Critical Pitfalls

### Pitfall 1: Unqualified Cold-Boot Hooks, 16-Byte Multi-Instruction Trampolines, and Unverified `0x401a0000` RX Padding (Root Cause of `Fenestra`'s "DO NOT FLASH" Warning)

**What goes wrong:**
A patched Nikon ZR firmware image compiles cleanly, passes offline byte-restoration checks, and boots in QEMU, yet causes an immediate, unrecoverable cold-boot crash on physical hardware before the camera reaches the Setup › Firmware Version update menu. Because no public Boot ROM recovery, USB bootrom mode, or JTAG/UART procedure exists for non-starting Nikon Z bodies, a pre-menu boot fault requires Nikon service mainboard replacement (~EUR 880 / >$1,000 in documented Z 8 cases; DPReview thread 4813974, `NikonFirmwarePatch` issue #3).

**Why it happens:**
Primary inspection of `refs/Fenestra/` (`README.md`, `emulation/c110_menu.ld`, `host/build_c110_menu.py`, `host/repack.py`, `host/c110_capture_trampolines.py`, `targets/nikon-zr.json`, and `docs/architecture.md`) reveals four compounding hazards behind `Fenestra`'s explicit **"DO NOT FLASH CURRENT VERSION AS WE DISCOVERED POTENTIAL RISK OF BRICKING YOUR DEVICE"** banner and its refusal to ship a prebuilt `zr-c110` patch:
1. **Unqualified physical flash/boot-copy allocation at `0x401a0000`:** `emulation/c110_menu.ld` links up to `0x60000` (384 KiB) of extension code at `0x401a0000` (offset `0x40000` from `BASE = 0x40160000`), inside zero-filled component alignment padding of `eg2210_0110k0.b`. `build_c110_menu.py` explicitly labels this region `"emulator_rom_reservation"` with `"physical_firmware_allocation_qualified": False`. `zr-qemu` loads the flat `MAIN` file directly into emulated RAM, so `0x401a0000` is executable in QEMU. On physical hardware, whether the bootloader copies, maps as RX, or skips zero-padding spans during flash programming and DRAM boot copy is unverified (`NLoader` `docs/plan.md` §7.3 explicitly warns that blank-space placement and boot-copy boundaries must be proven independently). If `0x401a0000` contains zeros (`0x00000000` = ARM64 `UDF #0`) or lacks execute permission in physical DRAM, the first branch into the cave faults immediately.
2. **Early-boot hooks run unconditionally before manual activation:** Even though `Fenestra` defaults `Auto activate` to `Off` and uses a card flag (`A:\FENESTRA\boot.flag`), `docs/architecture.md` confirms that menu, UI wait/poll (`UI_DISPATCH_HOOKS` — 10 sites), font scope (`FONT_SCOPE_HOOKS` — 19 sites), RTOS printf (`0x40e05710`), and system event dispatch (`fx_c110_system_dispatch` at `0x40f760e4`) **execute on every cold boot while inactive**. Removing the memory card or keeping `Auto activate = Off` cannot save a body if a cold-boot hook or its target cave faults.
3. **16-byte overwriting trampolines and default experimental hook bundling:** Unlike `build_z9_core.py` (which patches single 4-byte PC-relative `B`/`BL` instructions on Z 9), `build_c110_menu.py` patches **16-byte indirect jumps** (`LDR X16, .+8; BR X16; .quad target`, overwriting 4 consecutive instructions) for core, PTP, and 29 capture/quick-menu hooks. Worse, `host/repack.py` invokes `build_c110_menu.py` for `zr-c110` with `--native-capture --sensor-trace --event-trace` enabled by default, while `build.json` records `"flashable": False`, `"physical_runtime_verified": False`, `"runtime_hooks_and_devices_qualified": False`, and `"release_allowed": False`. Overwriting 16-byte windows breaks any unseen branch into `site+4`/`+8`/`+12`, clobbers `X16` if live in a non-AAPCS helper, and relies on `c110_capture_trampolines.py` (which is not a general AArch64 relocator).
4. **Unreviewed version/model hash-swapping forks:** `README.md` line 7 specifically warns against unapproved ports/forks, and `targets/nikon-zr.json` hard-blocks `"C 1.11"` (`disallowed_target_versions`) because changing pinned SHA-256s without re-verifying every instruction window and ABI corrupts native code paths.

**How to avoid:**
- Restrict onboard `MAIN` modifications to a **minimal Stage-0 loader** using **single 4-byte PC-relative `B`/`BL` hooks** (±128 MiB range covers all of `MAIN`) rather than 16-byte multi-instruction overwrites.
- Never hook early startup, system event dispatch, RTOS `printf`, or global font/UI wait loops just to bootstrap an extension; trigger loader entry from a late, user-entered menu path or after verified `AppFirstStartComplete` + `SAFE_MODE` / button-escape checks (`NLoader` `docs/plan.md` §4.3–4.4, §7.3).
- Prove in Ghidra (via stock bootloader/MMU table setup analysis in `ZR__0200.bin`) that any chosen XIP code cave lies inside an existing RX segment whose full byte range is copied and mapped on cold boot — never assume zero bytes in `MAIN` are mapped RX on silicon merely because `zr-qemu` maps the whole file.
- Keep all experimental open-gate hooks (`~106` sites in Z 8 class) off onboard flash when feasible by applying them dynamically in RAM from a card-resident module gated by a boot-latch file (`boot.flag` / `STATE.NLS`), so pulling the CFexpress/SD card guarantees a 100% stock cold boot.

**Warning signs:**
- Linker script places code in zero-filled padding without a corresponding segment/MMU entry in stock `MAIN` initialization code.
- Patch builder emits 16-byte `LDR X16; BR X16` patches instead of 4-byte `B`/`BL` instructions, or Relocates instructions containing `ADR`, `ADRP`, `LDR (literal)`, `CBZ`/`CBNZ`, or `B.cond` without formal verification.
- Any hook executes during cold boot before the Setup menu and Firmware Update page become reachable when no memory card is inserted.

**Phase to address:**
Phase 4 (ZR C 2.00 Static Analysis & Cave/MMU Verification) and Phase 5 (Card-Loader & Open-Gate Patch Implementation).

---

### Pitfall 2: Persistent Banked NVRAM Settings Triggering Cross-Firmware Restart Loops (`FEN-CASE-0001` & Banked Item `0x120B`)

**What goes wrong:**
The camera writes an extension-specific enum value, frame-size ID, crop ratio, or open-gate flag into Nikon's persistent settings store (NVRAM/EEPROM). After a reboot, mode change, or reflash back to stock `ZR__0200.bin`, stock initialization reads the unknown setting, indexes past the end of a stock table, and enters an infinite power-on restart loop before USB/PTP or the Setup menu initializes.

**Why it happens:**
Nikon Z firmware persists shooting parameters per bank via internal data-store APIs:
- **Precedent 1 (`FEN-CASE-0001`, `Fenestra` issue #11):** A Nikon Zf entered a continuous restart loop with dead USB response because an invalid movie setting was saved in persistent storage. It survived only because flipping the physical Photo/Video selector to Photo before power-on skipped movie pipeline initialization long enough to recover.
- **Precedent 2 (`NikonFirmwarePatch` v0.5.1):** The Z 8 open-gate patch stores `OG_FLAG` in byte `+3` of banked data-store item `0x120B`, introduces ten new frame-size IDs (`0x35C0`–`0x35C9`), adds custom ProRes quality grades that **survive "Reset movie shooting menu"** (`docs/known-issues.md` line 34), and adds still crop ratios (`4:3`, `2.39:1`, `65:24`) whose `known-issues.md` (line 59) explicitly warns: *"Return the image area to FX before installing other firmware. Stock firmware... lacks the parameters for the new areas; live view can keep retrying or stay black."*
- On the Nikon ZR (a cinema-oriented body where video banks and R3D NE / N-RAW settings dominate startup state), an unguarded custom enum left in NVRAM when returning to stock `ZR__0200.bin` risks locking live view on boot without a guaranteed photo-switch bypass if photo settings also hold custom values.

**How to avoid:**
- Store open-gate selection state either on the memory card (`A:\...`) or in a volatile RAM shadow (`OG_STATE`), or keep stock-valid fallback IDs in Nikon's persistent data store while keeping a secondary flag in a reserved byte only after proving stock C 2.00 ignores that byte across all four shooting banks.
- Build an explicit **"Sanitize & Reset to Stock Values"** command/checklist into the loader UI and pre-flash protocol (`AGENTS.md` Safety Rule 6), and test the exact sequence in `zr-qemu`: enable 3:2 open gate across banks → save settings → reboot guest into **unpatched stock C 2.00 `MAIN`** using the same persistent NVRAM/settings image → verify stock C 2.00 boots cleanly to Live View and Firmware Update without retrying or crashing.

**Warning signs:**
- Patch writes new integer IDs (e.g., `row >= stock_count` or `file_type > stock_max`) directly into persistent Nikon property items rather than translating at runtime.
- Nikon's native "Reset all settings" / "Reset shooting menu" leaves patched bytes non-zero (`NikonFirmwarePatch` ProRes limitation).
- Rebooting `zr-qemu` with stock `MAIN` against a card/settings snapshot touched by the patched build stalls live view or logs an unhandled exception.

**Phase to address:**
Phase 4 (Data-Store & Banked Item Analysis) and Phase 5 (QEMU Stock-Revert Persistence Qualification).

---

### Pitfall 3: False-Positive `zr-qemu` Qualification Masking Real-Hardware Freezes, Pink Screens, Cache Faults, and Buffer Overruns

**What goes wrong:**
A patched C 2.00 build boots in `zr-qemu`, navigates menus, and writes a test movie clip, leading the developer to assume hardware safety — but on a real camera it freezes live view within 10 seconds requiring a battery pull, corrupts display buffers with green/magenta blocks, aborts recording on touch AF, or crashes from ARM64 I-cache/D-cache incoherence.

**Why it happens:**
`zr-qemu` (`docs/shared441.md`, `docs/shared221.md`, `docs/architecture.md`) is a functional system emulator, **not** cycle-accurate or silicon-complete EXPEED 7 hardware:
1. **Unmodeled silicon blocks in `zr-qemu`:** Original Nikon ISP, CEVA DSP, NeuPro neural AF engine (`inconclusive` in `shared441.md` line 98), physical CMOS sensor timing, real AE/AF/PDAF statistics, asynchronous DMA drain latency (DMA completes synchronously in `zr-qemu`), ARM64 instruction/data cache line incoherence (`NLoader` `docs/plan.md` §5.2 & §6.3), Boot ROM, and flash programming are replaced by host C++ functional stubs (`libjpeg`, `x265`, authored HE forward coder) or omitted.
2. **Process exit / UI rendering != capture acceptance:** In `shared441.md` (`Z9 run938`), the guest survived 5,138 BEGIN/END pairs and 126 inputs with zero fatal exceptions, yet **failed capture acceptance** (zero completed files on the virtual card; RAW ring unlatched). Conversely, qualified ZR Main10 and R3D runs in `shared439` exited with parent statuses `5` and `4` and required independent post-run container/pixel reconciliation (`recording_files.py` + `decode-he` + `ffmpeg -xerror`).
3. **Historical Z 8 camera-only failures (`NikonFirmwarePatch` `CHANGELOG.md` v0.5.1, issues #34 & #57):** All post-E1 fix layers (`E2`, `E3`, `E4`, `v0.5.1`) fixed bugs discovered **only on physical Z 8 bodies**:
   - **Issue #57 (10-second live-view lockup & pink screen):** Selecting N-RAW 4.1K 3:2 left AF area coordinate conversion in 16:9 math, pushing focus rectangles out of bounds. Live view froze within ~10s even without recording, the power switch stopped working (battery pull required), 120p crawled then rebooted to a pink screen, and touch AF stalled or terminated recording.
   - **Issue #34 (240 KiB per-frame playback buffer overrun):** 3:2 N-RAW frames (`1280×848`) exceeded stock 16:9 playback buffer slots by 240 KiB, painting green and magenta corruption blocks during playback.

**How to avoid:**
- Treat `zr-qemu` boot + menu screenshots as **necessary but insufficient**. Combine full-system `zr-qemu` runs with **bounded ARM64 unit emulation** of every coordinate, buffer-size, and table-lookup hook across all frame rates, aspect ratios, AF modes, and display surfaces (the exact method `NikonFirmwarePatch` v0.5.1 added in `docs/validation.md` line 31 to verify all seven 4.1K 3:2 AF rectangles stay within bounds and playback slots fit 3:2 frames across monitor and HDMI).
- Explicitly audit buffer allocations for ZR's specific display topology (4-inch DCI-P3 rear LCD + external HDMI, no EVF) whenever frame height increases from 16:9 (`3402`/`2160`) to 3:2 (`4016`-class).
- Enforce explicit ARM64 cache maintenance (`DC CVAU` → `DSB ISH` → `IC IVAU` → `DSB ISH` → `ISB`) in any dynamic RAM loader/hook installer even though QEMU TCG ignores missing cache flushes.
- Require independent packet/frame decoding (`recording_files.py`, `decode-he`, `ffprobe`/`ffmpeg -v error -xerror`) on every `zr-qemu` test recording, plus post-recording return to Live View and navigation to Setup › Firmware Version.

**Warning signs:**
- Declaring a recording test passed because `START` fired or a `.MOV`/`.R3D` directory entry appeared on the virtual exFAT card without decoding every frame and proxy packet.
- Implementing table/pipeline hooks for 3:2 height without hooking AF coordinate forward/inverse transforms (`af_geometry_hook`, `coordinate_family_hook`) and playback slot sizing (`playback_fit_hook`).
- Observing `Z9_UNKNOWN` MMIO lines in `zr-qemu` `stderr` (`probe_zr_mcu.py` line 31) and ignoring them.

**Phase to address:**
Phase 3 (`zr-qemu` Bring-Up & Audit Tooling) and Phase 5 (Patch Implementation, Bounded Hook Verification & QEMU Qualification).

---

### Pitfall 4: Blindly Porting Z 8 (8.3K / Legacy XOR) Parameters to ZR (6K R3D NE) or Swapping `zr-qemu` C 1.11 Hashes for C 2.00

**What goes wrong:**
1. Copying Z 8 open-gate dimensions (`8256×5504` / coded `8268×5512`), readout plan IDs (`11`/`12`/`13`), or 3.0 bpp bitrate formulas into ZR C 2.00 corrupts sensor readout, overflows the HE/R3D 167 MB codec packet ring, or misaligns R3D NE metadata.
2. Editing `MAIN_SHA` in `zr-qemu/tools/zr/probe.py` to accept `ZR__0200.bin`'s `MAIN` without re-deriving C 2.00 instruction and RAM bindings causes `zr-qemu` to hang silently during boot or fire GIC interrupts at random instructions.

**Why it happens:**
- **Z 8 vs ZR hardware & codec divergence:** Z 8 uses a 45.7 MP stacked sensor (`8280×5520` full readout) with N-RAW (`type 6`), ProRes, and H.265. Nikon ZR uses a **24.5 MP partially stacked 6K sensor** (`6016×4016` full-frame Bayer convention in `zr-qemu`; R3D NE 16:9 coded `6060×3410`, visible `6048×3402`) and adds **R3D NE (REDWideGamutRGB / Log3G10)** alongside N-RAW. Even on Z 8 (`opengate-nraw.md` line 89), 8.3K 3:2 High could **not** simply scale 16:9 High bitrate by height — it had to drop from 3.0 to 2.5 bits/pixel to stay within encoder/card limits, and changing row count `80 → 90` required patching three separate hardcoded instruction immediates (`list bound`, `selection count`, `-90` summary counter).
- **`zr-qemu` C 1.11 pin depth (`zr_mcu_bindings.py` & `zr-inputs.md`):** `zr-qemu` does not just check `MAIN_SHA` (`9ac53c08...`, `88,157,349` bytes). `tools/zr/zr_mcu_bindings.py` hardcodes **16 C 1.11 virtual addresses and 3 RAM pointers** (`gpio_tx_isr=0x40e16740`, `rx_after_flag_clear=0x40e9aba4`, `serial_rx_isr=0x40e15478`, `mode_reply_consumer=0x41378de0`, `serial_objects=0xa02808780`, `tx_state=0xa0304f718`, `config_callback=0xa057b7658`) where GDB breakpoints coordinate synthetic MCU SPI/GPIO replies with guest ISRs (`docs/architecture.md` line 16). In addition, `zr-native-preview.json` pins `mode_ready_ppm_sha256` and `zr-inputs.md` validates captured `--resources` (`0xa00000000` metadata and `0xe16c00000` fonts/icons) against C 1.11 static resource descriptors.

**How to avoid:**
- When adapting `zr-qemu` from C 1.11 to C 2.00, create a **dedicated C 2.00 profile and binding module** (`zr_c200_mcu_bindings.py` + `zr-c200-native-*.json`). Relocate all 19 `BINDINGS` symbols via normalized 32-word instruction-window matching in Ghidra (as `zr_mcu_bindings.py` documents in `zr-code-match-001.json`), re-verify `--resources` descriptors against C 2.00 `MAIN`, and replace C 1.11 `mode_ready_ppm_sha256` pins only after visually inspecting C 2.00 rendered LCD frames.
- Derive ZR 3:2 active and coded dimensions, readout plans, and bitrate ceilings strictly from stock ZR C 2.00 `MAIN` rate/bitrate records (Table 5 equivalent) and photo full-sensor geometry (`6016×4016` / `6048×4032` class), checking encoder clock/pixel-rate limits before defining 3:2 modes.

**Warning signs:**
- Changing a SHA-256 constant in `probe.py` or `platform_profiles.py` without diffing every referenced code/RAM address (`docs/firmware.md` line 28: *"do not change the accepted hash alone"*).
- Assuming 6K 3:2 supports 59.94p at the same bits/pixel budget as 6K 16:9 without checking pixel-per-second ceiling (`6060 × 4040 × 60` exceeds `6060 × 3410 × 60` by ~18.5%).
- Increasing a menu table row count without searching Ghidra for all immediate constants (`CMP`, `SUB`, `MOVN`, byte-size `count * stride + header`) referencing the stock count.

**Phase to address:**
Phase 3 (`zr-qemu` C 2.00 Adaptation) and Phase 4 (ZR C 2.00 Table & Pipeline Mapping).

---

### Pitfall 5: Outer Container Repack Blind Spot (`zr-qemu` Bypasses the Flash Updater) and Unproven ZR Same-Version Reflash / Downgrade

**What goes wrong:**
`zr-qemu` boots raw decrypted `MAIN` directly, so a developer qualifies `MAIN` in QEMU and builds a `.bin` update file with subtle outer-container errors (off-by-32-byte AES-CTR keystream offset, wrong CRC-16 init/endianness, stale directory entry, or corrupted FAT/exFAT write) — or assumes a modified C 2.00 package can always be overwritten by stock `ZR__0200.bin` when **zero public evidence confirms same-version reflash or downgrade behavior on Nikon ZR**.

**Why it happens:**
- **New AES-256-CTR container subtleties (`Fenestra/host/repack.py` & `zr-container-layout.md`):** Unlike Z 8 / Z 9 (`32`-byte header + `16 MiB` periodic XOR stream + `crc_hqx` init `0xcd18`), Nikon ZR uses the newer 608-byte header (`[0x000, 0x260)`) + body (`[0x260, end)`). Two traps exist inside `repack.py`:
  1. The first 32 bytes of the body (`[0x260, 0x280)`) are **plaintext ASCII spaces (`0x20`), yet they consume the first two 16-byte AES-CTR counter blocks** (`stream.update(bytes(32))` before encrypting `body[32:]`). Starting AES-CTR block 0 at offset `0x280` corrupts the entire ciphertext!
  2. Component and trailer CRCs use big-endian `binascii.crc_hqx(..., 0)` (init `0`, **not** Z 9's `0xcd18`), components align to 16-byte boundaries, header `[0x240, 0x254)` is `SHA1(plaintext_body + 8_byte_suffix)`, and `[0x254, 0x260)` is a 12-byte LCG tail seeded ONLY by `digest[0]` (`state = (214013 * state + 2531011) & 0xffffffff`, bytes `20..31` of `(state >> 16) & 0xff`).
- **Missing public recovery proof on ZR (`recovery-nikon-z.md`):** While Z 8 explicitly supports downgrades and same-version reinstalls (`NikonFirmwarePatch` issue #47), a Z50 reportedly failed to start after a `2.40 → 1.10` downgrade, and **no verified report exists for ZR C 2.00 same-version reflash or downgrade** (`AGENTS.md` Rule 5 forbids planning a downgrade).

**How to avoid:**
- Build a standalone, offline **byte-exact round-trip verifier** (`unpack(ZR__0200.bin) → verify all component CRCs & SHA-1 → repack unmodified → assert SHA256 == stock ZR__0200.bin`) BEFORE testing any modified `MAIN` repack (`NLoader` `docs/plan.md` §7.2).
- Also test **modified-package resealing** (`NLoader` `docs/plan.md` §7.1–7.2): repack a modified `MAIN` of identical byte length (`len(replacement) == len(main)`), independently reopen/decrypt the output without importing builder code, verify non-`MAIN` components are byte-identical, and confirm every outer header field (`H0`, `H0[::-1]`, preserved RSA envelope `Field A`, `SHA-1`, 12-byte LCG tail, 32 spaces).
- Never generate `.bin` outputs directly onto FAT/exFAT cards (`Fenestra` `docs/repacker.md` line 83); build atomically on local APFS/ext4, verify SHA-256, and after any future owner-approved copy to card, read back the entire file from the card and re-verify SHA-256 before unmount.
- Inspect the firmware update version-comparison routine inside C 2.00 `MAIN` in Ghidra during Phase 4/6 to determine programmatically whether stock C 2.00 permits same-version (`2.00 → 2.00`) reinstall or requires a higher version string (`02.01`—while confirming stock `2.00` or future Nikon official updates can still install over it).

**Warning signs:**
- Unpacking and repacking unmodified `ZR__0200.bin` differs by even 1 byte from the original `ZR__0200.bin` SHA-256.
- Modifying `MAIN` changes its byte length, shifts subsequent component offsets in the plaintext directory, or alters `Field A` (`[0x020, 0x120)`) unnecessarily when reusing the stock AES-256 key+IV.
- Planning a flash without static disassembly proof of ZR C 2.00's version-admission rules in the Firmware Update menu.

**Phase to address:**
Phase 6 (Outer Container Round-Trip Verifier & Pre-Flash Recovery Gate).

---

### Pitfall 6: USB Service-Mode Hardware Actuation (`0xF1xx`/`0xF2xx`), Unmapped Aperture Hangs, and Non-Atomic RAM Captures

**What goes wrong:**
While exploring or dumping plaintext from a Nikon ZR over USB service mode (`0x94FD`/`0x94FE`/`0x94FF`), a script probes undocumented opcodes in `0xF1xx`/`0xF2xx` that actuate physical hardware and leave the camera locked up, reads an unmapped/MMIO address via `0xF032` that hangs USB or triggers MMIO read side effects, or mistakes a live non-atomic RAM capture (`0xa0_` / `0xe_`) for a clean flash `MAIN` image.

**Why it happens:**
- **Hardware-driving opcodes (`Fenestra` issue #5 & `zr-service-mode-usb.md`):** On EXPEED 7 bodies (documented on Z5II), service commands in the `0xF1xx` and `0xF2xx` ranges drive physical camera subsystems (shutter/IBIS/sensor/power) and can leave the body in an abnormal hardware state requiring battery removal — or risk unintended NVRAM writes.
- **Unmapped reads & MMIO side effects (`Fenestra` issue #16 & `docs/debugging.md` line 33):** Reading an unmapped address within the `0xF032` aperture hangs the USB session until power-cycled; reading MMIO registers can clear latched hardware status bits. Furthermore, retrying a timed-out PTP command with a new sequence ID can execute a non-idempotent operation twice (`debugging.md` line 19).
- **C 2.00 unknown status & tear/skew in chunked dumps (`host/ptp_rtos.py` & `build_c110_menu.py`):** Service mode was surveyed only on **ZR C 1.11**; whether C 2.00 restricts `0xF001`/`0xF032` or alters aperture bounds is unknown. Worse, USB memory reads transfer small chunks (`<=1008` bytes per request in `ptp_rtos.py`, explicitly marked `atomic_snapshot=False`, and `zr-inputs.md` names its RAM dump `nonatomic-composite.bin`). Dumping 88 MB while RTOS tasks run produces torn data, and `Fenestra` `emulation/c110_menu_image.py` line 103 shows an `analysis-capture` image (`88,157,336` bytes) differs in length and hash from the official container `MAIN` (`88,157,349` bytes)!

**How to avoid:**
- Obey `AGENTS.md` Rule 3 strictly: **zero USB/PTP packets sent to the camera in Milestone v1 without separate, per-command owner approval**.
- In Phase 2's offline specification, hard-allowlist **only** read-only survey opcodes (`0xF001` enter, `0xF050` version, `0xF02D`/`0xF021`/`0xF025`/`0xF029` config reads, `0xF032` bounded memory read on verified mapped RAM/ROM spans, `0xF002` clean exit) and hard-ban `0xF100–0xFFFF` in code before any transport layer is written.
- Never auto-retry timed-out vendor PTP operations, enforce strict rate-limiting and range bounds, and repeat reads twice (`NLoader` `docs/plan.md` §3.2) to detect live-memory mutation.
- Treat any service-mode `0xe_` executable dump strictly as an `analysis-capture` input (for Ghidra study or `zr-qemu` bring-up), **never** as a byte-exact base image for repacking a `.bin` firmware update.

**Warning signs:**
- Any host script containing loop-based opcode fuzzing/scanning or lacking a hardcoded `0xF0xx` opcode and address-range allowlist.
- Treating a memory-read dump from `0xe_` or `0xa0_` as interchangeable with decrypted `eg2210_*.b` container payload bytes.

**Phase to address:**
Phase 2 (Read-Only USB Service-Mode Specification & Plaintext C 2.00 Gate).

---

### Pitfall 7: Exhausting the 24 GB Apple Silicon Host RAM and Disk Budget Across Ghidra 12.2, Linux VM, and `zr-qemu`

**What goes wrong:**
Running headless Ghidra 12.2 (`openjdk@25`) auto-analysis on the ~88.16 MB raw ARM64 `MAIN` binary while a Linux VM, `zr-qemu`, or multiple IDE/agent processes are active exhausts the MacBook's 24 GB unified memory, causing macOS compressed-memory thrashing, REA's 330-second Ghidra startup timeout (`ghidra-install.md` line 60), Linux VM OOM-killer crashes during `ninja`/`x265`/QEMU execution, or filling the ~129 GiB free SSD space with 28 GB R3D test cards.

**Why it happens:**
- **88 MB raw ARM64 binary scale jump:** Stage 0 only smoke-tested REA + Ghidra on a **44-byte** image (6 seconds). Auto-analyzing an 88 MB stripped ARM64 RTOS blob creates hundreds of thousands of functions/xrefs, driving JVM heap + native `mac_arm_64/decompile` processes to 8–14 GB RSS and >5 minutes initial import time if aggressive analyzers (e.g., Decompiler Parameter ID or aggressive constant reference propagation) are left enabled on first pass.
- **`zr-qemu` guest reservation & Linux filesystem traps (`docs/build.md` & `README.md`):**
  - `zr-qemu` reserves multiple multi-gigabyte guest apertures (`0x40160000`, `0x800000000`–`0x900000000` image RAM, `0xa00000000` DRAM, 167 MB codec ring) plus host C++ codec buffers; compiling QEMU 10.2.4 with default `-j$(nproc)` inside a RAM-capped Linux VM triggers C++ OOM kills (`docs/build.md` line 33 explicitly recommends `--jobs 2`).
  - Standard two-clip 6K R3D NE tests write **~28 GB per run** (`README.md` line 50; >=40 GiB headroom required) — three uncleaned runs consume >84 GB of the Mac's 129 GiB free disk!
  - Running `zr-qemu` output directories on a macOS-mounted shared filesystem (VirtioFS / 9p) instead of native Linux `ext4` stalls small diagnostic writes and causes 43–80 MiB `pmemsave` dumps to blow past the **3-second QMP command timeout** (`probe.py` line 36, `probe_zr_mcu.py` line 84).
  - Subtle `zr-qemu` guard: `run_zr.py` line 28 explicitly aborts if `WSL_DISTRO_NAME == 'ubuntu-noble'` (an upstream author host guard).

**How to avoid:**
- Enforce `AGENTS.md` pre-job checks (`memory_pressure | tail -1`, `sysctl vm.swapusage`, `ps -Ao rss,pcpu,comm -m | head`) before launching **either** Ghidra headless analysis **or** the Linux VM — **never run Ghidra and `zr-qemu` concurrently**.
- Benchmark and import the 88 MB `MAIN` image into a **persistent Ghidra project once** with bounded JVM `-Xmx` (e.g., `8G`–`10G`) and tuned analyzer flags before querying via REA, rather than re-importing an 88 MB raw binary ephemerally per CLI call (which will hit REA's 330s timeout). Remember `--entry-point 0x40160000` must equal file offset 0 (`AGENTS.md` line 39).
- Size the macOS Linux VM (Lima or OrbStack) to `8–12 GiB` RAM max (shutting it down when running Ghidra), compile `zr-qemu` with `--jobs 2` on an **in-VM native `ext4` filesystem**, and use `--deduplicated-card` (`libfuse2` + `fusepy` 4 KiB SQLite page sharing) plus immediate post-audit cleanup of large `.raw`/`.MOV`/`.R3D` scratch artifacts.

**Warning signs:**
- `memory_pressure` reports anything below `System-wide memory free percentage: >30%` or `vm.swapusage` shows multi-GB active swap before starting a build or analysis.
- REA `function` / `strings` CLI invocations re-analyze the 88 MB raw binary from scratch and time out at 330 seconds.
- `zr-qemu` `probe_zr_mcu.py` raises `TimeoutError('QMP command deadline expired')` because `--output` points to a VirtioFS mount on macOS instead of native guest `ext4`.

**Phase to address:**
Phase 1 (88 MB Ghidra Headless Benchmark & REA Setup) and Phase 3 (Linux VM Provisioning & `zr-qemu` Build).

---

### Pitfall 8: Proprietary Data Leakage, Nikon EULA Breach, and Premature AES-256-CTR Keystream Disclosure

**What goes wrong:**
Proprietary Nikon instruction bytes, extracted calibration/font/icon captures, emulator LCD screenshots, decrypted `MAIN` slices, AES-CTR keys, or details of the cross-version/cross-model AES-256-CTR keystream reuse weakness accidentally enter Git history, agent logs, or public issue/Discord messages.

**Why it happens:**
- **Nikon License Agreement Section 2 (`nikon-firmware-eula.md`):** Prohibits redistributing or disposing of Nikon firmware or derivative works containing Nikon trade secrets.
- **Hidden proprietary bytes in build/analysis artifacts (`zr-qemu/docs/firmware.md` & `Fenestra/docs/porting.md`):** `.gitignore` alone is not a publication audit (`firmware.md` line 25). Displaced-instruction `.inc` files, Ghidra exported C headers containing raw firmware lookup tables, `zr-qemu` `result.json` / `.ppm` / `.png` LCD dumps (which contain Nikon's copyrighted fonts/icons from `0xe16c00000`), and USB service-mode captures all contain proprietary Nikon data. Notice how `Fenestra` (`host/displaced.py`) and `NikonFirmwarePatch` verify hashes and extract stock bytes **locally at build time** from user-supplied firmware rather than committing Nikon bytes to Git.
- **Cryptographic vulnerability sensitivity (`zr-container-layout.md` & `AGENTS.md`):** Stage 0 proved `ZR__0111.bin` and `ZR__0200.bin` reuse the exact same AES-256 key and initial CTR counter (38.78% zero XOR bytes; 10.09 MB zero run), and `Fenestra` issue #5 notes this keystream is shared across Zf, ZR, Z6III, Z5II, and Z50II. Publishing plaintext-recovery techniques or keystream material without responsible-disclosure review and owner approval violates `AGENTS.md` Data Rule 4.

**How to avoid:**
- Keep all binary inputs, keys, captures, Ghidra projects, generated displaced-instruction `.inc` files, and QEMU runs strictly inside git-ignored directories (`firmware/`, `keys/`, `captures/`, `payloads/`, `build/`, `runs/`) on local non-iCloud storage (`FXICloudDriveDesktop == 0` verified in `lab-environment.md`).
- Store only **addresses, lengths, structure schemas, and SHA-256 preimage digests** in tracked `.planning/` docs and Python scripts — extract stock table rows or displaced instructions dynamically from local `MAIN` at build time, following `Fenestra`'s `displaced.py` pattern.
- Run a pre-commit `git status --ignored` and `git diff --cached` audit before every local `.planning/` commit; never use `git add -A` or `git add -f`, and never run `git push` without explicit owner request.

**Warning signs:**
- Writing hex dumps of stock ARM64 instructions, string pools, or LUT/matrix blobs longer than a single 4-byte instruction verification word into `.claude/memory/`, `.planning/`, or `tools/*.py`.
- Placing `zr-qemu` `--output` or Ghidra `.rep` project directories outside ignored paths (`build/`, `runs/`, `zr-qemu/.local/`).

**Phase to address:**
Phase 1 (Lab & Git Guardrails — enforced continuously across Phases 2–6).

---

## Technical Debt Patterns

Shortcuts that seem tempting during reverse engineering but create catastrophic brick or rework costs later.

| Shortcut | Immediate Benefit | Long-term Cost | When Acceptable |
|----------|-------------------|----------------|-----------------|
| Monolithic binary edits across ~106 `MAIN` sites instead of a small loader + card-resident payload | Avoids building an XIP/RAM module loader and cache-flush layer | Every open-gate bug fix (like Z 8's E2–E4 and v0.5.1 AF/playback fixes) requires reflashing internal camera NAND, multiplying brick exposure | **In `zr-qemu` only** (Phase 5 prototyping); never for a future physical flash candidate if card-loading is feasible |
| Changing `MAIN_SHA` in `zr-qemu` without re-matching `zr_mcu_bindings.py` ISR addresses | Saves 1–2 hours of Ghidra function matching | Silent MCU SPI/GPIO deadlocks, missed interrupts, and false-negative or false-positive boot behavior on C 2.00 | **Never** |
| Writing patch hooks without pre-image SHA-256 / stock-byte verification at every site | Faster iteration while experimenting with assembly | One typo in a virtual address silently overwrites unrelated RTOS/driver code (`NikonFirmwarePatch` and `Fenestra` both hard-stop on 1-byte mismatch) | **Never** |
| Hardcoding Z 8 bitrates/dimensions as placeholders in ZR tables | Faster initial menu UI mockups in QEMU | Corrupts R3D NE / N-RAW encoder ring sizes and invalidates recording tests | **Never** — read ZR C 2.00 Table 5 stock records first |
| Using ephemeral REA CLI calls on the 88 MB raw `MAIN` without a persistent Ghidra project | Zero setup scripting | Hits 330s timeouts repeatedly and burns 10+ GB RAM on every single function query | Only on tiny (<1 MB) extracted code slices (`build/smoke/`) |

## Integration Gotchas

Common mistakes when connecting host tools, emulators, and firmware formats in this lab.

| Integration | Common Mistake | Correct Approach |
|-------------|----------------|------------------|
| **REA (`rea-agents@6.10.1`) + Node** | Invoking `npx rea-agents` with default macOS PATH (`Node v26.11.1`, which REA rejects because `< 26.12.1`) or forgetting `JAVA_HOME` (JDK 25) | Prepend `~/.nvm/versions/node/v22.23.4/bin` to `PATH` and export both `GHIDRA_INSTALL_DIR` and `JAVA_HOME` on every command |
| **Ghidra 12.2 Raw ARM64 Import** | Leaving `--entry-point` at `0x0` when importing `MAIN` | Always pass `--entry-point 0x40160000` (`BASE` at file offset `0`) so virtual addresses in Ghidra match firmware pointers (`0x40160000`+) |
| **`zr-qemu` (`run_zr.py`)** | Running inside a WSL/Linux environment named `ubuntu-noble`, reusing an existing `--output` folder, or omitting `--resources` | Ensure `WSL_DISTRO_NAME != 'ubuntu-noble'`, pass a fresh `[A-Za-z0-9_-]+` `--output` directory on native Linux `ext4`, and supply verified `--resources` |
| **`zr-qemu` Card Export (`export_card.py`)** | Using inherited Z 9 `tools/export_card.py` or `--audit` to validate ZR video clips | `export_card.py` and `--audit` only check single Z 9/ZR NEF photos; use `tools/recording_files.py`, `decode-he`, and `ffmpeg -v error -xerror` for movies |
| **ZR Outer Container (`zr_transform`)** | Starting AES-256-CTR counter block 0 at ciphertext offset `0x280` or using Z 9's `0xcd18` CRC seed | Advance AES-CTR keystream by 32 bytes (`stream.update(bytes(32))`) for the clear space prefix `[0x260, 0x280)` and use big-endian `crc_hqx(data, 0)` |
| **Python Untrusted Binary Parsing** | Running system `python3` (`3.15.2`) without isolation flags or importing code from `refs/` | Always run `.venv/bin/python -I` (`3.12.16`) on owned scripts in `tools/`; never execute or `import` modules directly from `refs/` |

## Performance Traps

Host resource bottlenecks specific to an Apple Silicon Mac with 24 GB unified RAM and ~129 GiB free SSD.

| Trap | Symptoms | Prevention | When It Breaks |
|------|----------|------------|----------------|
| **Concurrent Ghidra + Linux VM (`zr-qemu`)** | macOS `memory_pressure` drops to warn/critical, swap spikes >8 GB, QEMU QMP 3s timeouts fire, or JVM throws `OutOfMemoryError` | Run strictly **one heavy workload at a time**; stop the Linux VM before headless Ghidra runs and close Ghidra before `zr-qemu` runs | Immediately when JVM (`~10 GB`) + Linux VM (`~10 GB`) + macOS/IDE (`~6 GB`) exceed 24 GB RAM |
| **Unbounded `ninja` jobs building QEMU 10.2.4** | Linux VM C++ compiler (`g++`/`clang++` on QEMU + x265 + HE codec) gets SIGKILLed (exit 137) | Pass `--jobs 2` to `tools/build.py` (`zr-qemu/docs/build.md` line 33) | At `-j6` or `-j8` inside an 8–10 GiB Linux VM |
| **Raw sparse virtual cards on R3D recording runs** | Free SSD space drops by ~28–35 GB per two-clip 6K R3D test run | Enable `--deduplicated-card` (`libfuse2` + `fusepy` SQLite 4 KiB page dedup) or delete verified raw `.MOV`/`.R3D` run outputs immediately after saving hash receipts | After 3–4 uncleaned R3D runs (~100+ GB disk used out of 129 GiB free) |
| **Cross-OS VirtioFS mount for `zr-qemu` `--work-dir` / `--output`** | Slow build times and `TimeoutError: QMP command deadline expired` during 43–80 MiB RAW/RAM snapshots | Keep `--work-dir` and `--output` on in-VM `ext4` storage; copy only small JSON/hash receipts out if needed | Whenever diagnostic peers emit thousands of small files or >40 MiB `pmemsave` dumps |

## Security & Compliance Mistakes

Domain-specific safety, cryptographic, and IP boundaries for Nikon firmware research.

| Mistake | Risk | Prevention |
|---------|------|------------|
| **Executing code from `refs/`** | Untrusted repository scripts could auto-probe USB devices, modify outside paths, or violate clean-room ownership | Enforce read-only inspection (`read_file` / `grep`) on `refs/`; write minimal, audited tools under `tools/` run with `.venv/bin/python -I` |
| **Committing displaced instruction `.inc` files, `MAIN` slices, or QEMU screenshots** | Violates Nikon License Agreement Section 2 and taints the private GitHub repo with copyrighted Nikon code/assets | Generate instruction windows locally at build time from hash-verified local firmware; verify `.gitignore` coverage before every commit |
| **Publishing the ZR 1.11 / 2.00 AES-CTR keystream reuse finding** | Discloses an unpatched cryptographic weakness across Nikon's newer Z-series container family (Zf, ZR, Z6III, Z5II, Z50II) without owner approval | Keep keystream XOR analysis private per `AGENTS.md`; require explicit owner sign-off and responsible-disclosure review before any external mention |
| **Issuing unapproved USB PTP commands (`0x94FD` / `0xF0xx` / `0xF1xx`)** | Violates `AGENTS.md` Rule 3; `0xF1xx`/`0xF2xx` can actuate hardware and wedge the camera | Maintain zero camera contact until separate owner approval per command; hard-block `>= 0xF100` in any future read-only client |

## Camera & Operator UX Pitfalls

Operational traps in how patched camera menus, live view, and recovery controls behave for the shooter.

| Pitfall | User Impact | Better Approach |
|---------|-------------|-----------------|
| **Overwriting stock 16:9 N-RAW / R3D NE modes instead of adding a distinct 3:2 mode/file-type** | Breaks standard 16:9 high-speed shooting (e.g., 6K 60p 16:9) and confuses saved bank presets | Follow `NikonFirmwarePatch` v0.5.0+ (`e1.py`): isolate 3:2 behind an explicit file-type or dedicated menu rows (`N-RAW 3:2` / `R3D NE 3:2`) leaving stock 16:9 rows untouched |
| **No physical-button or card-pull boot escape (`SAFE_MODE`)** | A buggy card module autoloads on every power-on, trapping the user in a crash loop on set | Require manual activation by default (`Auto activate = Off`), honor a `SAFE_MODE` file on card, and leave a `boot.flag` armed during boot so an abnormal crash automatically disables autoload on next power-on (`Fenestra` `startup.c` / `NLoader` `STATE.NLS`) |
| **Omitting multi-language string bounds & glyph checks** | Switching camera UI language away from English crashes menu rendering or displays garbage characters | Verify every added label character exists in stock UTF-16LE glyph pools across all 36 languages (`NikonFirmwarePatch` `patcher.py` `tier_names()` pattern) or restrict ASCII labels safely |
| **Silent remaining-time / card-full miscalculation** | Camera reports wrong recording minutes left or drops frames mid-take | Update Table 5 `bits_per_second` budgets accurately for 3:2 pixel counts and verify remaining-time display in QEMU |

## "Looks Done But Isn't" Checklist

Critical verification gates where a milestone artifact appears working on the surface but hides a fatal flaw.

- [ ] **`zr-qemu` C 2.00 Boot:** Showing a splash or partial menu is NOT done — verify zero unacknowledged `Z9_UNKNOWN` MMIO faults, working Live View frame counter increments, and navigation all the way to **Setup › Firmware Version** (`AGENTS.md` Rule 4).
- [ ] **3:2 Recording in `zr-qemu`:** A `START` callback or `.MOV`/`.R3D` file on the virtual card is NOT done — independently extract the file (`recording_files.py`), decode **every** video frame and proxy frame without error, verify 3:2 geometry (`width × height` in `3:2`), and verify clean `STOP` + return to Live View + menu entry (`shared221.md`).
- [ ] **AF & Playback Geometry:** Recording a 3:2 file is NOT done — verify AF coordinate forward/inverse hooks keep focus boxes inside sensor bounds across all 3:2 frame rates (preventing Z 8 issue #57 10s live-view freeze) and playback buffer slots fit 3:2 frame byte sizes without +240 KiB overrun (preventing Z 8 issue #34 green/magenta corruption).
- [ ] **Reversible Patch Hygiene:** A working patched `MAIN` is NOT done — verify that reversing only the declared patch windows and zeroing the declared cave reproduces the **exact SHA-256** of stock C 2.00 `MAIN` (`Fenestra` `verify_platform_build.py` / `NikonFirmwarePatch` `verify.py` standard).
- [ ] **Stock-Settings Persistence Safety:** Resetting menus in the patched build is NOT done — reboot **unpatched stock C 2.00 `MAIN`** in `zr-qemu` against the saved settings state after enabling and resetting 3:2 modes to prove zero `FEN-CASE-0001` restart loops.
- [ ] **Outer `.bin` Container Repack:** Decrypting `ZR__0200.bin` is NOT done — verify both (a) unmodified unpack → repack reproduces `ZR__0200.bin` byte-for-byte, and (b) a modified `MAIN` repack passes independent full-body decryption, component `crc_hqx(init=0)`, `SHA1(body + suffix)`, 12-byte LCG tail, and 32-byte CTR offset checks.

## Recovery Strategies

When a pitfall occurs during Milestone v1 (or a future owner-approved hardware stage), how to recover and at what cost.

| Pitfall | Recovery Cost | Recovery Steps |
|---------|---------------|----------------|
| **Ghidra / QEMU OOM or hung process on 24 GB Mac** | **LOW** | Kill only the owned PID (`owned_qemu_stopped=true` / headless Java PID), unmount any stale FUSE view (`fusermount -u`), clear `/tmp` or `.local` scratch run, recheck `memory_pressure`, and relaunch with lower `-Xmx` or `--jobs 2` |
| **USB link hang during future approved `0xF032` read** | **LOW** | Disconnect USB, turn camera power switch OFF, remove and reinsert EN-EL15c battery if unresponsive, power ON normally without USB, and strike that address range from the `0xF032` allowlist |
| **Guest boot loop or crash inside `zr-qemu`** | **LOW** | Zero hardware cost (this is why Milestone v1 stops at QEMU). Inspect QEMU `stderr` PC/MMIO trace and QMP snapshot, revert last hook layer, and re-run in a fresh `--output` directory |
| **Card-module crash on camera (with card-loader + `boot.flag` design)** | **LOW** | Power off (or pull battery), remove CFexpress/SD card on a computer, delete `boot.flag` or create `SAFE_MODE` file on card; camera boots stock `MAIN` path cleanly |
| **Persistent invalid setting restart loop (`FEN-CASE-0001`)** | **MEDIUM–HIGH** | Flip physical Photo/Video selector to Photo before power-on (`Fenestra` issue #11), reset all banks/settings to stock FX/16:9, then access Setup › Firmware Version. *Warning: if photo mode also holds an invalid custom setting, recovery may fail!* |
| **Cold-boot crash in onboard `MAIN` before Setup › Firmware Version** | **CRITICAL (~$1,000+)** | **No known public user recovery.** USB PTP does not start; card auto-boot recovery is undocumented on Nikon Z. Requires Nikon service mainboard replacement (~EUR 880 / >$1,000). **Prevention via QEMU + card-resident architecture is mandatory.** |

## Pitfall-to-Phase Mapping

How Milestone v1 roadmap phases must prevent and verify each pitfall.

| Pitfall | Prevention Phase | Verification |
|---------|------------------|--------------|
| **Pitfall 7:** 24 GB Mac OOM / Ghidra 330s timeout | **Phase 1:** Lab & Tooling Readiness | Persistent Ghidra project imports ~88 MB ARM64 test/target binary within `<12 GB` RSS and `<330s`; `memory_pressure` stays green; REA queries complete in `<15s` |
| **Pitfall 8:** Proprietary data / EULA / keystream leak | **Phase 1** (enforced all phases) | Automated pre-commit check confirms zero files from `firmware/`, `keys/`, `captures/`, `payloads/`, `build/`, `runs/`, or raw Nikon instruction blobs are staged |
| **Pitfall 6:** USB service-mode `0xF1xx` hardware risk & non-atomic dump skew | **Phase 2:** USB Service-Mode Spec & Plaintext Gate | Offline spec explicitly allowlists `0xF0xx` read opcodes, bans `0xF100+`, enforces no-retry session safety, and separates `analysis-capture` RAM dumps from container `MAIN` |
| **Pitfall 4 (Part A) & Pitfall 7 (Part B):** `zr-qemu` C 1.11 ISR pin trap & VM/ext4/40 GiB disk trap | **Phase 3:** Linux Host & `zr-qemu` C 2.00 Bring-Up | `zr-qemu` built with `--jobs 2` on in-VM `ext4`; all 19 `zr_mcu_bindings` relocated for C 2.00; stock C 2.00 `MAIN` boots to Live View, records baseline clip, and opens Firmware Update page |
| **Pitfall 1 (Part A) & Pitfall 4 (Part B):** Unqualified `0x401a0000` cave & Z 8 vs ZR 6K sensor mismatch | **Phase 4:** ZR C 2.00 Static Analysis & Mapping | Ghidra proof of stock C 2.00 RX segment/boot-copy bounds for code cave; ZR 6K R3D NE / N-RAW Table 1–5 addresses, row counts, and bitrate ceilings derived from C 2.00 `MAIN` |
| **Pitfall 1 (Part B), Pitfall 2 & Pitfall 3:** Early-boot hooks, `FEN-CASE-0001` NVRAM loops, AF/playback overruns, & QEMU false positives | **Phase 5:** Open-Gate Patch / Loader & QEMU Qualification | 4-byte `B`/`BL` hooks with preimage byte checks + exact reversibility test; `SAFE_MODE`/`boot.flag` guard; bounded AF & playback buffer checks; decoded 3:2 clip + clean stock-`MAIN` reboot test + Firmware Update page reached in `zr-qemu` |
| **Pitfall 5:** Outer AES-CTR `.bin` repack errors & unproven ZR same-version reflash | **Phase 6:** Container Round-Trip & Pre-Flash Safety Gate | Byte-identical stock `ZR__0200.bin` unpack→repack SHA-256 match; independent decrypt/CRC/SHA-1/LCG-tail audit of modified `.bin`; Ghidra proof of C 2.00 updater version-check logic; owner recovery gate review |

## Sources

- **Stage 0 Repository Dossier (`.claude/memory/`):** `safety-rules.md`, `recovery-nikon-z.md`, `zr-service-mode-usb.md`, `zr-container-layout.md`, `zr-container-new-scheme.md`, `z8-patch-model.md`, `z8-patch-tables.md`, `z8-patch-hooks.md`, `lab-environment.md`, `ghidra-install.md`, `nikon-firmware-eula.md`
- **`WonderLantern/Fenestra` (`refs/Fenestra` @ `f1c9e08`):** `README.md` ("DO NOT FLASH" brick warnings, `zr-c110` prebuilt patch unavailable), `emulation/c110_menu.ld` & `emulation/c110_menu_image.py` (`0x401a0000` padding reservation), `host/build_c110_menu.py` (`physical_firmware_allocation_qualified: False`, `flashable: False`, 16-byte indirect trampolines), `host/repack.py` (32-byte AES-CTR stream advance, LCG tail, `crc_hqx` init `0`), `host/c110_capture_trampolines.py`, `host/ptp_rtos.py` (`atomic_snapshot=False`), `targets/nikon-zr.json` (`disallowed_target_versions: ["C 1.11"]`), `docs/architecture.md`, `docs/debugging.md`, `docs/repacker.md`, `docs/porting.md`, plus GitHub issues #5 (`0xF1xx`/`0xF2xx` Z5II hardware risk & shared keystream), #11 (`FEN-CASE-0001` Zf restart loop), and #16 (ZR C 1.11 USB service mode)
- **`WonderLantern/zr-qemu` (`refs/zr-qemu` @ `a188b37`):** `README.md` (40 GiB R3D disk headroom, `--deduplicated-card`), `docs/shared441.md` (`Z9 run938` false-positive live-view vs failed capture acceptance, NeuPro inconclusive), `docs/shared221.md` (functional vs Nikon ISP/DSP/codec limits, 167 MB codec ring, post-run file reconciliation), `docs/zr-inputs.md` (`MAIN` + `nonatomic-composite.bin` resource pins), `docs/build.md` (`--jobs 2`, `ext4`, `ubuntu-noble` exclusion), `docs/architecture.md` (synchronous DMA, debug-assisted MCU servicing), `tools/zr/zr_mcu_bindings.py` (19 hardcoded C 1.11 ISR/RAM bindings), `tools/zr/probe.py` (3s QMP timeout)
- **`XinmiaoZhao/NikonFirmwarePatch` (`refs/NikonFirmwarePatch` @ `25fefa1`, v0.5.1):** `CHANGELOG.md` & `docs/validation.md` (issue #57 4.1K 3:2 10s live-view freeze & 120p pink screen from 16:9 AF coordinates; issue #34 EVF green/magenta blocks from +240 KiB 3:2 playback frame overflow), `docs/opengate-nraw.md` (2.5 vs 3.0 bpp 3:2 High bitrate limit), `docs/known-issues.md` (ProRes surviving menu reset; returning still crop to FX before reflashing), `z8opengate/patcher.py` (Table 1–5 bounds and 36-language glyph pool validation), plus GitHub issues #3 and #47
- **`ShiSheng233/NLoader` (`refs/NLoader` @ `731e20f`):** `docs/plan.md` (§4.3–4.4 `SAFE_MODE` & boot escape, §5.2 & §6.3 ARM64 D-cache/I-cache coherence missing in QEMU, §7.1–7.3 blank-space boot-copy validation & modified-package round-trip verification)

---
*Pitfalls research for: Nikon ZR (EXPEED 7 / C 2.00) Open-Gate Firmware Project (`NIKONZR-REA`)*
*Researched: 2026-11-27*
