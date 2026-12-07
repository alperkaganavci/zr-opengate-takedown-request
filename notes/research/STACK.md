# Stack Research

> Formerly `.planning/research/STACK.md`. Moved to `notes/` on 2026-12-05, when GSD was removed from the repository. The text is the original text.

**Domain:** Nikon ZR (EXPEED 7 / AArch64) firmware reverse engineering, Linux QEMU emulation (`zr-qemu`), bare-metal ARM64 patching/loader compilation, and USB PTP service-mode protocol specification on Apple Silicon macOS (24 GB RAM)
**Researched:** 2026-11-27
**Confidence:** HIGH

## Host Baseline (Measured Read-Only on 2026-11-27)

All recommendations below are anchored to actual measurements on this Mac (`arm64`, macOS 27.3, 24 GB unified RAM):

- **Disk headroom:** `121 GiB` free on `/` (`/dev/disk3s1s1`, APFS, `FXICloudDriveDesktop=0`). Exceeds the `~40 GiB` free-space requirement for `zr-qemu` source, build tree, and two-clip 6K R3D output (`~28 GB` raw card writes + receipts).
- **Memory pressure:** 24 GB total RAM (`58%` free during multi-agent operation; `5.74 GiB` swap in use). Enforces strict **one-heavy-job-at-a-time** scheduling: never run Ghidra headless analysis and `zr-qemu` simultaneously.
- **Already installed on macOS:**
  - Stage 0 core: Python `3.12.16` (`.venv`), Node `v22.23.4` (`nvm`), OpenJDK `25.0.5.1` (`openjdk@25`), Ghidra `12.2` with custom `mac_arm_64` `decompile`/`sleigh` binaries, `rea-agents@6.10.1` (cached in `~/.npm/_npx`).
  - Compilers & native libs: Homebrew `llvm 23.1.6` (keg-only at `/opt/homebrew/opt/llvm/bin`: `clang`, `llvm-mc`, `llvm-objcopy`, `llvm-objdump`, `llvm-readelf`, `llvm-nm`), Apple `clang 21.0.0`, Rust `1.99.0` (`rustc`/`cargo`), `libusb 1.0.30`, `uv 0.13.9`, `ninja 1.13.2`, `meson 1.12.1`, `cmake 4.5.0`, `pkgconf 3.0.11`, `x264 r3222`, `x265 4.3`, `ffmpeg 9.0.2`.
  - Containers/VMs: `Docker.app` (`29.9.2`) is installed. `limactl`, `orb`, `utmctl`, `podman`, `colima`, and `qemu-system-aarch64` are **not** installed. `lld` (`ld.lld`) is **not** installed (Homebrew splits `lld` from `llvm`).

---

## Recommended Stack

### Core Technologies

| Technology | Version | Purpose | Why Recommended |
|------------|---------|---------|-----------------|
| **Lima (`limactl`) + Ubuntu 24.04 LTS (`noble` `arm64`)** | Lima latest (`brew`) + Ubuntu `24.04` (`aarch64`, Apple `vz` backend) | Linux build and execution host for `WonderLantern/zr-qemu` | `zr-qemu` requires Linux-only facilities (`/proc/[0-9]*/exe` in `build_he_codec.py`, `exfatprogs` `mkfs.exfat`/`fsck.exfat` + `SEEK_DATA`/`SEEK_HOLE` in `virtual_recording_card.py`, ELF `.so` TCG plugin compilation in `native_lifecycle_plugin.py`, and `/dev/fuse` + `libfuse2t64` for `--deduplicated-card`). Lima with `vmType: vz` runs an `arm64` Ubuntu 24.04 kernel at native Apple Silicon speed, enforces a hard `10 GiB` RAM cap, provides a real `ext4` disk (`64 GiB` sparse), and drops to **0 MB host RAM** on `limactl stop`. |
| **`WonderLantern/zr-qemu` (QEMU fork)** | `10.2.4` (`shared441` overlay, archive SHA-256 `821b545b...`) | Nikon ZR EXPEED 7 AArch64 board emulation (`nikon-zr-lab`) | The only public emulator booting stock Nikon ZR `MAIN` (`0x40160000`), rendering native menus/live-view LCD frames, and qualifying Main10 HEVC and 6K R3D NE recording plus Firmware Update menu navigation before any physical flash discussion. |
| **Ghidra Headless + REA MCP (`rea-agents`)** | Ghidra `12.2` + OpenJDK `25.0.5.1` + `rea-agents@6.10.1` (Node `22.23.4`) | Static ARM64 reverse engineering of `~88.16 MB` (`88,157,349`-byte class) raw `MAIN` image | Pre-analyzing `MAIN` once with `analyzeHeadless` (`MAXMEM=8G`, `-loader BinaryLoader -loader-baseAddr 0x40160000 -processor AARCH64:LE:64:v8A`) into `build/ghidra/` and binding REA via `REA_GHIDRA_PROJECT_PATH` bypasses REA's 330-second cold-startup timeout and MCP client call deadlines, giving sub-second `-noanalysis -readOnly` queries in Antigravity. |
| **Homebrew LLVM + LLD (`aarch64-none-elf`)** | `llvm 23.1.6` (installed) + `lld 23.x` (`brew install lld`) | Bare-metal ARM64 assembly, C compilation, and linker-script ELF linking for hooks and loaders | Verified directly from `refs/NikonFirmwarePatch/z8patch/compiled.py`, `refs/Fenestra/host/build_c110_menu.py`, and `refs/NLoader/crates/nloader-build`: **all three reference projects use `clang --target=aarch64-none-elf`**, not `aarch64-none-elf-gcc`. Homebrew `llvm 23.1.6` already emits verified `ELF64` `EM_AARCH64` objects on this Mac; adding `lld` completes `Fenestra`'s four-tool contract (`clang`, `ld.lld`, `llvm-objcopy`, `llvm-nm`). |
| **Python 3.12 Host Toolchain (`.venv`)** | Python `3.12.16` (`-I` isolated mode for untrusted inputs) | Patcher orchestration, deterministic ELF relocation, container inspection, and offline PTP protocol modeling | Already provisioned in Stage 0; matches `zr-qemu` (`3.12+`), `Fenestra` (`3.11+`), and `NikonFirmwarePatch` (`capstone` wheel compatibility). |

### Supporting Libraries

#### macOS Host `.venv` (Python `3.12.16`)

| Library | Version | Purpose | When to Use |
|---------|---------|---------|-------------|
| **`capstone`** | `==5.0.7` | ARM64 instruction decoding, branch-target verification, and pre-patch stock-byte assertions | Always install for table/hook discovery and patcher verification. Exact version pinned by `refs/NikonFirmwarePatch/requirements.txt`. |
| **`cryptography`** | `>=43,<47` | AES-256-CTR stream cipher and RSAES-PKCS1-v1_5 key-envelope verification | Install for building and unit-testing the `ZR__0200.bin` outer-container round-trip verifier (`refs/Fenestra/requirements.txt`). Never run against real firmware without explicit owner approval (`AGENTS.md` Rule 2). |
| **`unicorn`** | `>=2.1,<3` | Fast in-process ARM64 CPU emulation of isolated hook/trampoline snippets | Use during patch development to unit-test register preservation (`X0`–`X30`, `NZCV`, `SP`) on individual code-cave hooks in milliseconds before booting full `zr-qemu`. |
| **`pyusb`** (+ Homebrew `libusb`) | `>=1.2.1,<2` (`libusb 1.0.30` installed) | USB Still Image / PTP (`0x04B0`, class `6/1/1`) framing model and transport | Install for offline unit-tested PTP container builders/decoders (modeled on `Fenestra/host/ptp_usb.py` and `NLoader`'s allowlist `memory_wire.rs`). **Zero camera contact** unless separately approved per command (`AGENTS.md` Rule 3). |

#### Ubuntu 24.04 (`noble` `arm64`) Guest VM for `zr-qemu`

| Library / Package | Version | Purpose | When to Use |
|-------------------|---------|---------|-------------|
| **`libx265-dev` / `libx264-dev` / `libjpeg-dev`** | Ubuntu `24.04` (`arm64` NEON) | Functional HEVC Main10, AVC proxy, and JPEG encoding linked into `qemu-system-aarch64` | Required at `tools/build.py` time (`qemu/prepare_source.py` lines 71–84). `arm64` packages use Apple Silicon NEON SIMD natively. |
| **`exfatprogs`** | Ubuntu `24.04` (`1.2.2+`) | `mkfs.exfat` and `fsck.exfat` for virtual CFexpress/NVMe recording cards | Required by `tools/zr/virtual_recording_card.py` for every recording run and post-run filesystem integrity audit. |
| **`numpy` + `Pillow`** | `numpy>=1.26,<3`, `Pillow>=10,<13` | Bayer `NZ9RAW1` synthetic CMOS generation (`make_cmos.py`) and LCD framebuffer PNG extraction | Required in the Linux guest `.venv` (`refs/zr-qemu/requirements.txt`). |
| **`libfuse2t64` + `fuse3` + `fusepy`** | Ubuntu `24.04` + `fusepy>=3.0.1` | Lossless SQLite 4 KiB block-deduplicated virtual card (`--deduplicated-card`) | Recommended for repeated 6K R3D test runs so static-scene RAW clips do not consume ~28 GB of fresh virtual card storage per run. Note Ubuntu 24.04's `t64` package name (`libfuse2t64`, not `libfuse2`). |
| **`rawpy`** | `>=0.20,<1` | Independent LibRaw NEF pixel decoding (`--audit` on `--profile photo`) | Optional (`requirements-capture.txt`); install in Linux guest `.venv` for photo-mode regression checks. |

### Development Tools

| Tool | Purpose | Notes |
|------|---------|-------|
| **REA 6.10.1 MCP (`antigravity` client)** | Agentic Ghidra queries (`function`, `decompile`, `xrefs`, `search-bytes`, `inspect-native-instruction`) | Install globally under Node `v22.23.4` (`npm install -g rea-agents@6.10.1`) or invoke with `npx --offline rea-agents@6.10.1` — `npx --yes` fails with `E403` when npm registry access is restricted, and `~/.npm/_npx` cache paths are ephemeral. Register with `--tool-catalog-profile hot-cold` to avoid flooding MCP context. |
| **Ghidra `analyzeHeadless`** | One-time batch import and auto-analysis of `~88 MB` raw ARM64 `MAIN` | Run with `MAXMEM=8G` (`_JAVA_OPTIONS="-Xmx8g -XX:+UseG1GC"`), `-processor AARCH64:LE:64:v8A -loader BinaryLoader -loader-baseAddr 0x40160000`. Store project in gitignored `build/ghidra/`. |
| **Linux `gdb` + QEMU Unix Sockets** | Non-intrusive SMP hardware breakpoints (`Z1,<addr>,4`) and QMP/HMP inspection (`pmemsave`) | `zr-qemu`'s `probe.py` speaks QMP, QTest, and GDB RSP directly over `AF_UNIX` sockets; install `gdb` inside Ubuntu Noble for interactive triage when a patched C 2.00 hook faults. |
| **`ffmpeg` (`9.0.2`, installed on macOS)** | Host-side Main10 HEVC and AVC proxy stream validation | Already installed via Homebrew; use to decode and frame-count exported clips from `zr-qemu` virtual cards. (Independent 6K R3D NE decoding requires external RED/DaVinci Resolve tooling, not redistributed.) |

---

## Architecture-Critical Findings

### 1. Why `arm64` Ubuntu 24.04 (`noble`) is Mandatory Over `x86_64` on Apple Silicon
Inspection of `refs/zr-qemu/tools/build.py`, `tools/build_he_codec.py`, `qemu/prepare_source.py`, and `qemu/nikon-z9-lab.c` confirms **zero `x86_64`-specific assembly, headers, or host checks**. `zr-qemu` compiles QEMU `10.2.4` with `--target-list=aarch64-softmmu` (TCG).
- On **`arm64` Ubuntu 24.04** under Apple `Virtualization.framework` (`vz`), the Linux host compiler (`gcc`/`g++`), QEMU's AArch64 TCG JIT backend, `x265`/`x264` NEON codecs, and `libnikon-he-runtime.a` run natively on M-series silicon.
- On **`x86_64` Ubuntu**, TCG guest instructions and software 6K RAW / 4K HEVC encoding suffer massive translation overhead, risking violations of `zr-qemu`'s hardcoded **30-second QMP `stop` / `pmemsave` socket deadlines** (`tools/zr/probe.py` line 36, `probe_zr_mcu.py` line 88).
- **`WSL_DISTRO_NAME` Guard:** Five `zr-qemu` scripts reject `os.environ.get('WSL_DISTRO_NAME') == 'ubuntu-noble'` (an upstream author guard for a Windows coursework WSL instance). In Lima/Docker on macOS, `WSL_DISTRO_NAME` is unset (`None`), so standard Ubuntu 24.04 (`noble`) passes all checks unmodified. Never set `WSL_DISTRO_NAME`.

### 2. Why Two-Stage Ghidra (`analyzeHeadless` -> `REA_GHIDRA_PROJECT_PATH`) is Required for `~88 MB` `MAIN`
Verified from `rea-agents@6.10.1` built-in documentation (`rea guidance`):
1. **Cold startup deadline:** REA's default `REA_GHIDRA_STARTUP_TIMEOUT_MS` is `330,000` ms (5.5 min). Importing and auto-analyzing an `88,157,349`-byte raw ARM64 firmware image takes 10–25+ minutes, and MCP client per-call deadlines cannot be overridden by server progress notifications.
2. **Checkpoint limitation:** `REA_GHIDRA_CHECKPOINT_DIR` supports stock `ELF/PE/Mach-O` targets, **not** `--target-format raw-binary`. Without an external `.gpr` project, every new MCP session would re-import the 88 MB raw binary from scratch.
3. **Sandbox boundary:** Subagent shell sandboxes receive `EPERM` on `~/Applications/ghidra-12.2/...`, whereas the Antigravity host MCP process reads both `~/Applications/ghidra-12.2` and `build/ghidra/<project>.gpr` directly.
4. **24 GB RAM budget:** Setting `MAXMEM=8G` caps the JVM heap at 8 GiB (~9.5–10.5 GiB total RSS including native `mac_arm_64/decompile` processes), preventing macOS swap thrashing while leaving ~13 GiB for macOS and Antigravity.

### 3. Bare-Metal ARM64 Flag Contract Across Reference Projects
All three Nikon EXPEED 7 codebases compile position-dependent code-cave hooks or XIP/RAM loaders with LLVM `clang --target=aarch64-none-elf` and strict bare-metal flags that prevent compiler-synthesized OS/libc calls or misaligned accesses before MMU/SCTLR expectations are met:

```text
--target=aarch64-none-elf -march=armv8-a -ffreestanding -fno-builtin
-fno-stack-protector -fno-unwind-tables -fno-asynchronous-unwind-tables
-mgeneral-regs-only -mstrict-align -ffunction-sections -fdata-sections
```

- **Important exception:** Omit `-mgeneral-regs-only` (and add `-ffp-contract=off`) only in isolated floating-point/NEON math units if explicitly verified safe in the calling task context (as seen in `NikonFirmwarePatch` `pixelshift-af`).
- **XIP Flash Cave Rule (`NLoader` `inspect_object`):** Code executing in-place from flash/RX caves (`0x40160000+`) must contain **zero writable sections** (`.data`, `.bss`, `COMMON`) and `-fno-jump-tables` for position-independent card payloads; mutable patch state must live in an explicitly audited work-RAM stash window (`0xa0...`).

### 4. macOS USB PTP Contention Reality (`Fenestra` vs `NLoader`)
- `refs/Fenestra/host/ptp_transport.py` explicitly raises `RuntimeError` on `sys.platform == 'darwin'`, supporting only Windows WPD (`comtypes`) and Linux (`pyusb` + `libusb`).
- `refs/NLoader/crates/nloader-camera/src/usb.rs` and `memory_wire.rs` implement cross-platform `libusb` (`rusb 0.9`) with a strict read-only allowlist (`0x1001`, `0x1002`, `0x1003`, `0x94FD` with `0xF001`/`0xF002`, and `0x94FF` with `0xF032` bounded to `1..=1024` bytes, zero retries on error).
- **macOS caveat:** When a Nikon camera connects over USB in MTP/PTP mode, macOS ImageCaptureCore spawns `ptpcamerad` (`/System/Library/Image Capture/Devices/PTPCamera.app`), claiming exclusive `IOUSBHostInterface` ownership and causing `libusb_claim_interface` (`pyusb`/`rusb`) to fail with `LIBUSB_ERROR_ACCESS` — or leaving an open PTP session so `OpenSession (0x1002)` fails with `0x201E (Session_Already_Open)`. In addition, Apple `Virtualization.framework` (`vz` in Lima/Docker Desktop) **does not support raw USB bulk device passthrough** to Linux guests.
- **Milestone v1 stack rule:** Build and test all ZR PTP service-mode protocol parsers/serializers **100% offline against mock byte transports** in `.venv`. Document in the read-only specification that any future owner-approved live read should prefer a bare-metal Linux/Windows host (or explicit macOS `ptpcamerad` quiescence verification before opening `0x04B0`).

---

## Installation

### 1. macOS Host Additions (Homebrew + Python `.venv`)

```bash
# Install missing LLVM linker (ld.lld) and Lima VM manager
brew install lld lima

# Put Node 22 and Homebrew LLVM + LLD on PATH for build/REA tasks
export PATH="~/.nvm/versions/node/v22.23.4/bin:/opt/homebrew/opt/llvm/bin:/opt/homebrew/opt/lld/bin:$PATH"

# Install offline RE, patching, and protocol-modeling packages in Stage 0 .venv
<repo>/.venv/bin/python -m pip install \
  "capstone==5.0.7" \
  "cryptography>=43,<47" \
  "unicorn>=2.1,<3" \
  "pyusb>=1.2.1,<2"
```

### 2. Stable REA 6.10.1 + Ghidra 12.2 Registration for Antigravity

```bash
export PATH="~/.nvm/versions/node/v22.23.4/bin:$PATH"
export GHIDRA_INSTALL_DIR="~/Applications/ghidra-12.2/ghidra_12.2_PUBLIC"
export JAVA_HOME="/opt/homebrew/opt/openjdk@25/libexec/openjdk.jdk/Contents/Home"
export REA_GHIDRA_STARTUP_TIMEOUT_MS="1800000"

# Optional once online: install globally under Node 22 to eliminate .npm/_npx eviction & npm E403
npm install -g rea-agents@6.10.1

# Preview, apply, and verify Antigravity MCP registration (use --offline if cached)
npx --offline rea-agents@6.10.1 setup --client antigravity --tool-catalog-profile hot-cold --dry-run
npx --offline rea-agents@6.10.1 setup --client antigravity --tool-catalog-profile hot-cold --yes
npx --offline rea-agents@6.10.1 doctor --client antigravity --provider ghidra --format json
```

**One-time headless Ghidra project creation (once plaintext `MAIN` is available and approved):**

```bash
# Check RAM first per AGENTS.md:
memory_pressure | tail -1 && sysctl vm.swapusage && ps -Ao rss,pcpu,comm -m | head

mkdir -p <repo>/build/ghidra
JAVA_HOME="/opt/homebrew/opt/openjdk@25/libexec/openjdk.jdk/Contents/Home" \
MAXMEM=8G \
_JAVA_OPTIONS="-Xmx8g -XX:+UseG1GC" \
~/Applications/ghidra-12.2/ghidra_12.2_PUBLIC/support/analyzeHeadless \
  <repo>/build/ghidra zr_c200 \
  -import <repo>/payloads/zr_c200_main.bin \
  -processor "AARCH64:LE:64:v8A" \
  -loader BinaryLoader -loader-baseAddr 0x40160000
```

Then set `REA_GHIDRA_PROJECT_PATH=<repo>/build/ghidra/zr_c200.gpr` in the Antigravity MCP registration and restart Antigravity for instant `-noanalysis -readOnly` sessions.

### 3. Lima Ubuntu 24.04 (`arm64`) VM for `zr-qemu`

Create a Lima instance with Apple `vz`, `6` CPUs, `10 GiB` RAM cap, `64 GiB` sparse `ext4` disk, and read-only `virtiofs` access where needed (keep all `zr-qemu` build trees and run outputs inside the VM's native `ext4` `$HOME` so proprietary run outputs never touch the Git repo):

```bash
limactl create --name=zr-noble --vm-type=vz --cpus=6 --memory=10 --disk=64 template://ubuntu-24.04
limactl start zr-noble

# Inside `limactl shell zr-noble`:
sudo apt-get update
sudo apt-get install -y \
  build-essential ninja-build patch pkg-config python3-venv python3-dev gdb \
  libglib2.0-dev libpixman-1-dev zlib1g-dev libfdt-dev libjpeg-dev \
  libx265-dev libx264-dev exfatprogs libfuse2t64 fuse3

# Inside the Linux ext4 copy of zr-qemu (outside tracked repo):
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt -r requirements-capture.txt "fusepy>=3.0.1"
python tools/build.py --work-dir "$HOME/wonderlantern-zr-build" --jobs 2

# Always stop the VM after runs to free all 10 GiB RAM back to macOS:
limactl stop zr-noble
```

---

## Alternatives Considered

| Recommended | Alternative | When to Use Alternative |
|-------------|-------------|-------------------------|
| **Lima (`vz`, Ubuntu 24.04 `arm64`)** | **Docker Desktop `29.9.2` (`linux/arm64` `ubuntu:24.04` container)** | Already installed on this Mac (`/Applications/Docker.app`). Viable fallback if `brew install lima` is unwanted, **provided** `--work-dir` and `--output` use a named Docker `ext4` volume (`-v zr-work:/work`, never a macOS VirtioFS bind mount) and `--device /dev/fuse --cap-add SYS_ADMIN --security-opt apparmor:unconfined` is added if `--deduplicated-card` is needed. Quit `Docker.app` after runs to reclaim background VM RAM. |
| **Lima (`vz`, Ubuntu 24.04 `arm64`)** | **OrbStack / UTM** | Use OrbStack only if the owner already holds a license and prefers its GUI; avoid UTM unless full USB hardware passthrough under slower `qemu` backend emulation is explicitly needed (not needed for `zr-qemu`). |
| **Homebrew `llvm 23.1.6` + `lld`** | **GNU `aarch64-none-elf-gcc` (`arm-gnu-toolchain`)** | Only if porting a legacy Makefile from outside the Nikon ecosystem. Neither `NikonFirmwarePatch`, `Fenestra`, nor `NLoader` uses GCC; compiler codegen differences alter instruction scheduling and break reproducible patch-unit byte checks (`Fenestra/docs/getting-started.md`). |
| **Two-stage `analyzeHeadless` + `REA_GHIDRA_PROJECT_PATH`** | **Direct cold REA MCP `open_binary` on raw `MAIN`** | Only for tiny binary slices (such as the 44-byte Stage 0 smoke test or `<1 MB` extracted code caves). Fails or times out on full `~88 MB` raw firmware. |
| **Python + LLVM (`NikonFirmwarePatch` / `Fenestra` style)** | **Rust `nloader` workspace (`rustc 1.99.0` installed)** | `rustc 1.99.0` and `cargo 1.99.0` are already installed on this Mac (exceeding `NLoader`'s `rust-version = "1.85"`). Reference `NLoader`'s XIP section validator and PTP allowlist rules directly, or build clean-room Python equivalents inside `.venv` to keep the project single-language with `tools/zr_container.py`. |

---

## What NOT to Use

| Avoid | Why | Use Instead |
|-------|-----|-------------|
| **`x86_64` (`linux/amd64`) Ubuntu VM or container** | Translating `x86_64` QEMU TCG + `x265`/`x264` on Apple Silicon sacrifices native ARM64 NEON SIMD and can trip `zr-qemu`'s 30-second QMP `stop` / `pmemsave` socket timeouts. | Native **`arm64` (`aarch64`) Ubuntu 24.04 LTS (`noble`)** via Lima `vz`. |
| **Native macOS build of `zr-qemu`** | Fails on Linux-only `/proc/[0-9]*/exe` checks, `exfatprogs` (`mkfs.exfat`/`fsck.exfat`), ELF `.so` `-Werror` TCG plugin compilation, and `libfuse2`. | Build and run `zr-qemu` inside the Ubuntu 24.04 `arm64` Lima VM on an `ext4` path. |
| **macOS VirtioFS shared folders for `zr-qemu` `--work-dir` or `--output`** | VirtioFS degrades small-file diagnostic I/O, alters `SEEK_DATA`/`SEEK_HOLE` sparse card behavior, and risks leaking proprietary run outputs onto the host workspace. | Native guest `ext4` paths (`$HOME/wonderlantern-zr-build`, `$HOME/zr-runs`) inside the Lima VM. |
| **Default Node (`v26.11.1`) or `npx --yes` for REA** | Node `26.11.1` fails REA's engine check (`>=26.12.1` required on 26.x), and `npx --yes` hits npm registry `E403` in restricted/offline shells. | Node **`v22.23.4`** first in `PATH` with `npx --offline rea-agents@6.10.1` or global `npm install -g rea-agents@6.10.1`. |
| **Unbounded JVM heap or cold MCP auto-analysis on 88 MB `MAIN`** | Either OOMs/thrashes GC on a 4 GB default heap or starves macOS on 24 GB RAM alongside active agents/VMs; cold raw-binary import also does not auto-checkpoint in `REA_GHIDRA_CHECKPOINT_DIR`. | `analyzeHeadless` with explicit **`MAXMEM=8G` (`-Xmx8g -XX:+UseG1GC`)** while Lima is stopped, reused via `REA_GHIDRA_PROJECT_PATH`. |
| **Keystone Engine (`keystone-engine` pip)** | Unmaintained prebuilt wheels frequently fail or segfault on newer Python `3.12+` / macOS `arm64`, and lack C preprocessor (`.S`) and linker-script support. | **`/opt/homebrew/opt/llvm/bin/clang --target=aarch64-none-elf -x assembler-with-cpp`** + `ld.lld` or deterministic Python ELF64 relocation. |
| **Live USB PTP passthrough into Lima `vz` / Docker Desktop** | Apple `Virtualization.framework` does not expose raw USB Still Image bulk interfaces to Linux guests, and macOS `ptpcamerad` contends for `0x04B0` on the host. | Offline mock-transport tests in `.venv` for Milestone v1; bare-metal Linux/Windows (or verified `ptpcamerad`-quiescent macOS) only if owner approves a future live read. |

---

## Stack Patterns by Variant

**If building inline code-cave hooks (`NikonFirmwarePatch` `z8opengate` pattern):**
- Compile `.S` / freestanding `.c` units with `/opt/homebrew/opt/llvm/bin/clang --target=aarch64-none-elf -c`.
- Relocate `R_AARCH64_JUMP26` (`282`) and `R_AARCH64_CALL26` (`283`) in Python (verifying `±128 MiB` branch range and exact stock instruction bytes at every hook site via `capstone==5.0.7`).
- Because single-cave assembly patches need zero external linker script, this path works even before `ld.lld` is invoked.

**If building a small resident loader + SD/CFexpress card payload (`Fenestra` / `NLoader` pattern, preferred in `PROJECT.md`):**
- Compile freestanding C11 + `.S` units with `clang --target=aarch64-none-elf -ffunction-sections -fdata-sections`.
- Link the flash-resident loader against an explicit `.ld` script using `/opt/homebrew/opt/lld/bin/ld.lld -m aarch64elf --gc-sections` and extract flat bytes with `llvm-objcopy -O binary` + symbol addresses via `llvm-nm`.
- Compile card-resident payloads (`.wlm` / `.nlb` style) with `-fPIC -fvisibility=hidden -fno-jump-tables -fno-common` and enforce zero writable XIP sections on the flash-resident loader.

**If running repeated 6K R3D NE qualification loops in `zr-qemu`:**
- Pass `--deduplicated-card` to `tools/run_zr.py` (backed by `libfuse2t64` + `fusepy` + SQLite WAL inside the Lima `ext4` filesystem).
- Because two 30-second 6K R3D clips write ~28 GB of virtual exFAT sectors per run; 4 KiB SHA-256 page deduplication keeps multi-run disk usage well inside the `64 GiB` Lima disk while preserving byte-exact guest reads.

---

## Version Compatibility

| Package A | Compatible With | Notes |
|-----------|-----------------|-------|
| `rea-agents@6.10.1` | Node `v22.23.4` (installed) | Incompatible with default nvm Node `v26.11.1` (requires `>=22.23.4`, `>=24.22.1`, or `>=26.12.1`). |
| Ghidra `12.2` | OpenJDK `25.0.5.1` (`openjdk@25`, installed) | Requires custom-built `Ghidra/Features/Decompiler/os/mac_arm_64/{decompile,sleigh}` (completed in Stage 0). |
| Homebrew `llvm 23.1.6` | Homebrew `lld 23.x` | Keep `clang`, `ld.lld`, `llvm-objcopy`, and `llvm-nm` on the same LLVM major release (`23.x`) for deterministic patch byte hashes. |
| `zr-qemu` (`shared441`) | QEMU `10.2.4` (`821b545b...`) + Python `3.12` (Ubuntu `24.04`) | `qemu/prepare_source.py` rejects any other QEMU tarball version or partially patched tree. Build with `--jobs 2` under `10 GiB` VM RAM. |
| Ubuntu `24.04` (`noble`) | `libfuse2t64` + `fusepy>=3.0.1` | Ubuntu 24.04 transitioned to 64-bit `time_t` (`libfuse2t64` replaces `libfuse2`); `fuse3` supplies `fusermount`. |
| Python `.venv` (`3.12.16`) | `capstone==5.0.7`, `cryptography>=43,<47`, `unicorn>=2.1,<3`, `pyusb>=1.2.1,<2` | Do not use Homebrew default `python3` (`3.15.2`) — prebuilt `capstone`/`unicorn` wheels target `<=3.12`/`3.13` reliably. Always pass `-I` when parsing external binaries. |

---

## Sources

- Local macOS read-only inspection (`df -h /`, `memory_pressure`, `sysctl vm.swapusage`, `brew list --versions`, `/opt/homebrew/opt/llvm/bin/clang --target=aarch64-none-elf` ELF64 verification, `Docker.app 29.9.2` check) — **HIGH confidence**
- `rea-agents@6.10.1` bundled documentation (`npx --offline rea-agents@6.10.1 guidance` on `REA_GHIDRA_PROJECT_PATH`, `REA_GHIDRA_CHECKPOINT_DIR`, `REA_GHIDRA_STARTUP_TIMEOUT_MS`, and `detail: "summary"` pagination) and `.claude/memory/ghidra-install.md` — **HIGH confidence**
- `refs/zr-qemu/` (`README.md`, `docs/build.md`, `docs/zr-inputs.md`, `docs/shared441.md`, `tools/build.py`, `tools/build_he_codec.py`, `tools/run_zr.py`, `qemu/prepare_source.py`, `qemu/nikon-zr-lab.c`, `qemu/nikon-z9-lab.c`, `tools/zr/probe.py`, `tools/zr/probe_zr_boot.py`, `tools/zr/contract_guest.py`, `tools/zr/deduplicated_card.py`, `tools/zr/virtual_recording_card.py`, `tools/zr/native_lifecycle_plugin.py`) — **HIGH confidence**
- `refs/NikonFirmwarePatch/` (`requirements.txt`, `tools/compile_units.py`, `z8patch/compiled.py`, `z8patch/asm.py`, `z8opengate/linker.py`, `z8opengate/patcher.py`) — **HIGH confidence**
- `refs/Fenestra/` (`docs/getting-started.md`, `requirements.txt`, `requirements-host.txt`, `host/build_c110_menu.py`, `host/build_z9_core.py`, `host/repack.py`, `host/ptp_transport.py`, `host/ptp_usb.py`, `host/ptp_contract.py`) — **HIGH confidence**
- `refs/NLoader/` (`AGENTS.md`, `tool/nloader/Cargo.toml`, `crates/nloader-build/src/lib.rs`, `crates/nloader-camera/src/usb.rs`, `crates/nloader-camera/src/memory.rs`, `crates/nloader-camera/src/memory_wire.rs`) — **HIGH confidence**

---
*Stack research for: Nikon ZR Open-Gate Firmware (NIKONZR-REA) Milestone v1*
*Researched: 2026-11-27*
