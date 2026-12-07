# Nikon ZR Recovery — Static Analysis R1

**Date:** 2026-12-05
**Branch:** `research/recovery-mode-r1-static` (local)
**Scope:** Offline static analysis of already approved local inputs. Nikon ZR firmware C 2.00.
**Verdict:** **Gate A is NOT SATISFIED.** No independent ZR recovery path is proven. This gate mapped the Linux launch code, the stock flash write routine and the Firmware Management framework in `eg`. It did not find the actor that releases core 3, the image of the loader below `eg`, or a recovery selector.

## 1. Inputs, method, limits

**Inputs** (local only; none is committed):

- Decrypted C 2.00 components in `payloads/official-2.00/` (decrypt approved 2026-11-29).
- Camera capture of read D (2026-11-28): `captures/read-0xe02d49000-12289-security-window.bin`, 12,289 bytes at bus `0xE02D49000`.
- Camera capture of read R7: `captures/rtos-info.bin`.
- Public Nikon GPL board files in `refs/nikon-oss/` (read only; no code from `refs/` ran).

**Method:** Python 3.12 and capstone 5.0.7. Scripts in `runs/recovery-static/` (gitignored, local to the session worktree). Linear disassembly with address tracking (`ADRP`+`ADD`, `MOVZ`+`MOVK`, literal loads), a BL-target function heuristic and veneer resolution. No Ghidra ran in this gate.

**Actions not done:** no camera command, no new decrypt, repack or patch, no flash, no hardware step.

**Limits:**

- Function names come from file-name strings or from behavior. They are INFERRED when no string gives the name.
- Function limits come from a heuristic.
- Static presence is not execution. No statement here is a physical behavior, unless a capture is named.

**Labels:** **CONFIRMED (static)** = the bytes or instructions show the statement. **CONFIRMED (capture)** = an approved camera capture shows it. **INFERRED** = interpretation. **UNKNOWN** = not answered.

## 2. Status of the open questions

| Question | Status on 2026-11-30 | Status after this gate |
|---|---|---|
| Gate A — independent entry | NOT SATISFIED | **NOT SATISFIED.** No recovery selector found. |
| S06 — Linux launch code | UNKNOWN | Located in `eg` (section 5). The actor that releases core 3 is UNKNOWN. |
| U10 — component write set | UNKNOWN | Framework and device list mapped (section 7). The Loader module has no write function. |
| U11 — erase, program, verify | UNKNOWN | Flash write routine mapped (section 6): 128 KiB block unit, read-back, compare, 6 attempts. |
| COMP-04 `_tps`, COMP-07 `vr` | UNKNOWN | Consumer is the device `Tp` or `Bvr` of Firmware Management, each with a driver in `eg` (section 9). Bus and destination are UNKNOWN. |
| REC-05 — watchdog, reset reason, boot count | UNKNOWN | No such node in the Linux device trees. A debug command `watchdog` exists in `eg` (section 8). Physical behavior is UNKNOWN. |
| Admission and version policy | UNKNOWN | **NOT RUN.** |
| Consumer of the package result list | UNKNOWN | **NOT RUN.** |
| Settings persistence | UNKNOWN | **NOT RUN.** |

## 3. `li` component structure

CONFIRMED (static). `li2210_0200i0.b` has 27,377,664 bytes. Header `NISI`. Record count 4 at `0x10`. Version text `0200i0` at `0x14`. Four records of 16 bytes at `0x20`: `{u32 A, u32 B, u64 size}`. A × `0x800` = start offset. B = number of 2 KiB blocks.

| Record | Start | Size (bytes) | Content |
|---|---|---|---|
| 0 | `0x800` | `0x5D1808` = 6,101,000 | arm64 kernel Image (text_offset 0, image_size `0x628000`, magic `ARM\x64` at +56) |
| 1 | `0x5D2800` | `0x1447113` = 21,262,611 | gzip initramfs |
| 2 | `0x1A1A000` | `0xF05` = 3,845 | flattened device tree `pt1` (production) |
| 3 | `0x1A1B000` | `0xC60` = 3,168 | flattened device tree `pt0` |

The size of record 1 equals the initramfs size in the kernel command line of the camera (`0xa08e56000,0x1447113`, Linux-01).

## 4. The two device trees

CONFIRMED (static). The values agree with the physical `pt1` map of Linux-02.

| Item | `pt1` (production) | `pt0` |
|---|---|---|
| memory | `0xA08800000`, size `0xD400000` | `0xA07800000`, size `0x7800000` |
| CPUs | one node `cpu@3`; no `enable-method`; no `psci` node | not compared |
| bootargs | `console=ttyS0,115200 rdinit=/sbin/init keepinitrd` | not compared |
| `share_mem` | `0xA15C00000`, size `0xFFF000` | `0xA0F002000`, size `0x7FD000` |
| `OS_COM` | — | `0xA0F000000`, 8 KiB |
| RTC, poweroff | `0xA16BFF000`, `0xA16BFF100` (`halt-magic-no = 0x544C4148`) | `0xA0F7FF000`, `0xA0F7FF100` |
| UART | `nikon,nkj-uart` at `0x0F000000` | — |
| USB | `socionext,sc2007-xhci` at `0x17880000` | — |
| TPM | `infineon,slb9670` on SPI at `0x0E700600` | no node |
| IPC | `ipcu` at `0x0C851000` | — |

Absent in `pt1`: watchdog, flash or MTD, reset reason, reboot mode, `remoteproc` nodes. The node list of `pt0` equals the public `nikon-xxx_pt0.dts`.

INFERRED: Linux has no watchdog, no flash device and no reset path of its own. It starts only through the hand-off in sections 5 and 6.5.

## 5. Linux launch in `eg`

CONFIRMED (static). The initramfs address agrees with the camera command line (Linux-01).

Command-line format string at VA `0x42B00193` (file `0x29A0193`): `console=ttyS0,115200 rdinit=/sbin/init keepinitrd initrd=0x%lx,0x%x`.

| Step | Function | Fact |
|---|---|---|
| 1 | `0x40EA3D04` (caller `0x42F52410`) | Control block at RAM `0xA03133000`. Kernel base `0xA08800000`. Copies the `0x60`-byte `NISI` header to `0xA031330D0`. Checks `NISI` and count 4. Initramfs address = `0xA08800000 + align_up(kernel_bytes + 0x80000, 0x1000)` = `0xA08E56000`. Stores it at control block `+0x130/+0x138/+0x140`. Mode 0 loads the two device trees after the initramfs. |
| 2 | `0x40EA4104` | Formats the command line into RAM `0xA03134000` (limit `0x200`). Calls veneer `0x40E01698(initramfs, command line, 0xA08800000)`. That veneer goes to `0xA02D49080` and stores the three words at `0xA1D047FC8/D0/D8`. |
| 3 | `0x40EA4104` | Status loop through `0x40E01660` → `0x40E013E8`, `0x40E016D8` → `0xA02D490C0` and `0x40E016C8` → `0x40E01400`. Clears RAM `0xA15C00000` size `0xFFF000` (`0x40EA5AA0`). Sends `sh echo mem > /sys/power/state &` through `0x40EA4474("linux", buf)`. Polls `0xA16BFF100` for `0x544C4148`. |

Strings near this code: `LinuxTID`, `LinuxCh0`, `linuxmem`, `linuxget`, `linuxput`, `linuxlog`, `UpdateLinux`, `A:\Li1990~1.bin`.

Boot entry `0xA02D4901C` (in the RAM copy of section 6): clears the byte at `0xA1D047FC0`, masks all interrupts (`msr daifset, #0xf`), loads x0, x1, x2 from `0xA1D047FC8/D0/D8`, and jumps to the address in x2 with x1 = x2 = x3 = 0. INFERRED: the arm64 Linux boot protocol (x0 = device tree, x2 = kernel entry).

UNKNOWN:

- The actor that starts core 3 at `0xA02D4901C`. No pointer in the `eg` file equals this address or its flash alias `0x4560401C`.
- The first call of the entry goes to address `0x082013C8`. Its address space is not identified.

## 6. The security window is the RAM copy of the flash-driver code

### 6.1 Identity

CONFIRMED (static + capture).

- The camera capture of read D and the `eg` RAM data image at file `0x54A4000` are byte-identical: 12,289 of 12,289 bytes. SHA-256 prefix `944bb2da6c7030eb` for both.
- Data: `0xA02D49000..0xA02D4B428` (9,256 bytes). Zeros: `0xA02D4B428..0xA02D4C000`.
- The same code is in flash at VA `0x45604000..0x4560B428`. Flash VA = RAM VA − `0xA02D49000` + `0x45604000`.
- `eg` calls it through 23 veneers (`0x40E01520..0x40E01710`, `0x402016B0..0x40201710`). 25 veneers inside the window go back into `eg`.
- No `smc`, `hvc`, `svc`, `eret`, `wfi` or `wfe` word is in the window (check of each 4-byte word). INFERRED: the code runs at the exception level of `eg`.
- The window holds code and data blocks side by side. The data blocks at `0xA02D49C00..0xA02D4B400` were not printed or decoded in this gate (rule 10 of the safety rules). The earlier result stands: tables, no key.

### 6.2 Entries

CONFIRMED (static) for the addresses. The behavior is INFERRED.

| RAM VA | Flash VA | `eg` veneer | Observed behavior |
|---|---|---|---|
| `0xA02D49000` | `0x45604000` | `0x40E01578` | Sets the byte `0xA1D047FC0` to 1 |
| `0xA02D4901C` | `0x4560401C` | none | Boot entry (section 5) |
| `0xA02D49080` | `0x45604080` | `0x40E01698` | Stores x0, x1, x2 at `0xA1D047FC8/D0/D8` |
| `0xA02D490C0` | `0x456040C0` | `0x40E016D8` | Reads the byte `0xA1D047FC0` |
| `0xA02D49370` | `0x45604370` | `0x40E01620` | Uses `0xA02ECE8FC`, `0xA02ECE900` |
| `0xA02D493F4` | `0x456043F4` | `0x40E01680` | Uses `0xA02ECE900` |
| `0xA02D49434` | `0x45604434` | `0x40E015C0` | Uses `0xA02ECE8F8/FC/900` |
| `0xA02D49528` | `0x45604528` | `0x40E01520` | Uses `0xA02ECE8FC/900`, `0xA02F2E900/914` |
| `0xA02D4987C` | `0x4560487C` | `0x40E01548` | Uses `0xA02F2E914` |
| `0xA02D49A48` | `0x45604A48` | `0x40201710` | Registers handler `0xA02D49AD8` for event `0xDF`; uses `0xA0280F0A0/A8` |
| `0xA02D49B08` | `0x45604B08` | `0x402016F8` | One instruction to `ret` |
| `0xA02D49B24` | `0x45604B24` | `0x402016C8` | One instruction to `ret` |
| `0xA02D49B28` | `0x45604B28` | `0x402016B0` | One instruction to `ret` |
| `0xA02D49E54` | `0x45604E54` | `0x40E01608` | Not read in detail |
| `0xA02D4A0BC` | `0x456050BC` | `0x40E01590` | Flash-window read (section 6.4) |
| `0xA02D4A504` | `0x45605504` | `0x40E015F0` | Writes `0x9EB30401` to MMIO `0x0E007090`; reads `0x0E0070A0`; returns 3 bytes |
| `0xA02D4A74C` | `0x4560574C` | `0x40E015D8` | Sets a byte; waits until a second byte is not zero |
| `0xA02D4A8FC` | `0x456058FC` | `0x402016E0` | Writes 8 bytes to `0xA035CD650` |
| `0xA02D4ADC8` | `0x45605DC8` | `0x40E01708` | Waits for an event bit; then sets bit n+16 |
| `0xA02D4ADCC` | `0x45605DCC` | `0x40E01638` | Waits while the event bit is set |
| `0xA02D4ADDC` | `0x45605DDC` | `0x40E01560` | Fills the write request (section 6.3) |
| `0xA02D4AEE0` | `0x45605EE0` | `0x40E016F0` | Returns the address `0xA02D4AEF4` (the write routine) |
| `0xA02D4B290` | `0x45606290` | `0x40E015A8` | Registers two event flags (`0xA058E24C0..D8`) |

### 6.3 The stock write request and routine

CONFIRMED (static) for the instructions. The meaning is INFERRED.

1. Request: `0xA02D4ADDC(x0, x1, x2)` (veneer `0x40E01560`) fills the block `0xA04200980..0xA042009C4`. x0 goes to `+0x00`. A zero-terminated word list from `x2+0x10` goes to `+0x08`. `*(u32)x2` goes to `+0x30`. Other fields come from `x1 >> 17`.
2. `0xA02D4AEE0()` (veneer `0x40E016F0`) returns the address of the write routine `0xA02D4AEF4` (flash `0x45605EF4`).
3. The write routine reads a destination descriptor at `0xA041FB6A8`: `+8` = destination bus address, `+0x18` = byte count.
4. Block index = `(destination − 0x400000000) >> 17`. The unit is 128 KiB.
5. For each block it calls `0xA02D4A120(index, 1)` (flash `0x45605120`). That function checks the range against a 128 MiB window (`0x8000000`) and against the unit value at `0xA0280F0A8` (`0x10000` is one case). It then writes to MMIO `0x0E007000` and measures time with `cntpct_el0`. INFERRED: the erase and program primitive of the flash controller.
6. It reads back `0x8000` bytes with `0xA02D4A0BC` and compares `0x20000` bytes. A block that is already equal is skipped.
7. On any error the routine starts again, at most 6 times.
8. It calls the callback pointer at `0xA029C6980` with the event `0x4050005` (progress) and `0x4050006` (end: `1` = failed, `0` = done).
9. At the end it calls `0xA02D4B30C` and `0xA02D4B390`, then `0xA02D4B3D4`. That last function sets two event bits and loops forever at `0xA02D4B418`. This happens when `0xA02D4B290` registered the event flags.

Not in this routine (CONFIRMED static, for this routine only): slot or bank selection, generation counter, boot count, backup copy, "valid" marker after the data. The higher layers (Firmware Management, the confirmation handler `0x405CF500`) are not traced.

INFERRED:

- A power loss during a stock update can leave a block erased or half written. The skip rule and the 6 attempts work only while the camera runs. This agrees with the Nikon warning (U13).
- The routine ends in a deliberate endless loop. A reset after a write must come from outside this code. Not verified.

### 6.4 Flash-window read

CONFIRMED (static). `0xA02D4A0BC(addr, size, dst)` (flash `0x456050BC`) accepts only `0x40000000 ≤ addr < 0x48000000`, `size ≤ 0x2000000` and `dst ≠ 0`. It takes a lock (`0xA02D4A558`), copies and processes through `0xA02D49EC4`, releases the lock (`0xA02D4A68C`), and returns 0. INFERRED: the read path of the 128 MiB flash window.

### 6.5 The request byte for Linux

- The byte `0xA1D047FC0` and the words `0xA1D047FC8/D0/D8` have their users in this module only (full-file search of `eg`).
- `eg` sets the byte, stores the three words and polls the byte. The boot entry clears it.
- UNKNOWN: the code that acts on the byte and starts core 3. It is outside `eg`, or it is in no approved input.

## 7. Firmware Management in `eg`

CONFIRMED (static) for addresses and strings. The meaning of a function is INFERRED.

### 7.1 Source file strings

At file `0x42B6288..0x42B6967`: `FirmwareManagement_Device_{Loader, Eg, Ex, Bvr, Tp, Linux, Combi, Sb, Rg, Ai, Cloud, DSmallMic, DTallyLamp, ModelInfo, MakerOption, ShutterSound, ImageFlashMap}.c`, `FirmwareManagement_Bin_{Rg, Ai, DSmallMic}.c`, `FirmwareManagement_LensCommon.c`.

### 7.2 Device records

Dispatcher `0x4121CD44`, jump table `0x44416508`, 29 cases. Each record is in RAM data: `{flag, name pattern, id, f18, f20, f28, f30}`.

| Id | Device | Name pattern | Record | `f18` | `f20` | `f28` | `f30` |
|---|---|---|---|---|---|---|---|
| 1 | Ex | — | `0xA029C76B0` | `0x4121CE70` | `0x4121D35C` | `0x4121D558` | `0x4121CEBC` |
| 2 | Eg | — | `0xA029C7678` | `0x4121CE70` | `0x4121CF2C` | `0x4121D158` | `0x4121CEBC` |
| 3 | Bvr | — | `0xA029C76E8` | — | `0x4121D72C` | `0x4121D8C8` | — |
| 4 | Combi | `ZR_?????.BIN` | `0xA029C7790` | `0x4121CE70` | `0x4121CEAC` | `0x4121CEB4` | `0x4121E420` |
| 6 | Sb | — | `0xA029C78E8` | — | — | — | — |
| `0xA` | Tp | `_TPS00??.BIN` | `0xA029C7720` | `0x4121CE70` | `0x4121DAEC` | `0x4121DCD0` | `0x4121CEBC` |
| `0xB` | MA | — | `0xA029C7858` | — | — | — | — |
| `0xF` | LF | — | `0xA029C77C8` | — | — | — | — |
| `0x10` | ML | — | `0xA029C7810` | — | — | — | — |
| `0x14` | TC | — | `0xA029C78A0` | — | — | — | — |
| `0x15` | Linux | `LI2210??.BIN` | `0xA029C7758` | `0x4121DF54` | `0x4121DF5C` | `0x4121E150` | `0x4121CEBC` |
| `0x16` | Rg | — | `0xA029C7920` | — | — | — | — |
| `0x17` | Ai | — | `0xA029C7958` | — | — | — | — |
| `0x18` | Cloud | `ZR_?????.BIN` | `0xA029C79A0` | — | — | — | — |
| `0x19` | DSmallMic | `MIC??????.BIN` | `0xA029C7A10` | — | — | — | — |
| `0x1A` | MI | — | `0xA029C7A48` | — | — | — | — |
| `0x1B` | MO | — | `0xA029C7A80` | — | — | — | — |
| `0x1C` | ST | — | `0xA029C7AB8` | — | — | — | — |
| `0x1D` | SZ | — | `0xA029C7AF0` | — | — | — | — |

Ids 8 and `0x13` (GN) return no record. `f30` compares a CRC-16 (`0x4139218C`) for Ex, Eg, Tp and Linux. `f20` returns `0x35` for Combi. "—" = not recorded; regenerate with `s10_devtable.py` (local). INFERRED: `f20` is the function that the package parser calls for each component.

### 7.3 Module tables

Each table is in RAM data and has 18 words: word 0 = header, word 1 = next, words 2..17 = functions.

| Module | Table | Word 11 (program) | Observed |
|---|---|---|---|
| Loader | `0xA029C6A18` | `0x41219890`: returns 1 | Words 7, 8 and 10 are stubs (return 0, `0x35`, 3). Word 2 (`0x4121990C`) forms the address `0x40002504`. |
| Eg | `0xA029C6AA8` | `0x41219AE0` | Version text `Ver.02.00.i0` at `0x4184AA8C`. Program: delay 200 ms, state 5, erase size from `0x40F8263C(2,&x)`, pad `0xFF` to that size, request through veneer `0x40E01560`, delay 1000 ms, `0x40E016F0`, then `0x40EB2090` (not identified). |
| Ex | `0xA029C6B40` | `0x41219C60` | Module function `0x41219BC4` |
| Bvr | `0xA029C6BD8` | `0x41219F3C` | Delay 200 ms, state 7, `0x410AEEF4(&{data,size}, 0x4121A0E0, 0x4121A124)` |
| Tp | `0xA029C6C70` | `0x4121A3B8` | Delay 200 ms, state `0xA`, `0x40ECC1C8(&{data,size,cb 0x4121A500})`. Completion `0x4121A43C` waits `0x412185D4(0xC00,&flag,1000)` for `(flag & 0xC00) == 0x400`, else `0x40ECC364`. |
| Linux | `0xA029C6D08` | — | Module function `0x4121A5A0` |
| Combi | `0xA029C6DA0` | — | Module function `0x4121A80C` |

More tables: Rg `0xA029C7098`, Ai `0xA029C7130`, Cloud `0xA029C71C8`, DSmallMic `0xA029C7260`, DTallyLamp `0xA029C7388`, ModelInfo `0xA029C7418`, MakerOption `0xA029C74B0`, ShutterSound `0xA029C7548`, ImageFlashMap `0xA029C75E0` (function `0x4121CC04`).

### 7.4 The loader below `eg`

- CONFIRMED (static): the Loader module function `0x4121990C` forms the address `0x40002504` (INFERRED: it reads the loader version there). That address is below the `eg` image (`eg` starts at flash VA `0x40160000`). No package component is placed at `0x40000000..0x40160000`.
- CONFIRMED (static): the Loader module has no program function. Its word 11 is a stub that returns 1.
- INFERRED: a stock update does not write this stage.
- UNKNOWN: its code (in no approved input; the service read gate denies the flash window), its behavior with an invalid `eg`, its write protection.

### 7.5 Combi parser

Functions `0x4121A880` → `0x4121E318`.

- Reads a header of `0x260` bytes or `0x20` bytes (flag from `0x41217D1C`) through `0x41217A7C`.
- Name list at `0x444165F0`, 10 patterns: `VR2210_?????????` (3), `_TPS00??????????` (`0xA`), `_GN?????????????` (`0x13`), `MI??????????????` (`0x1A`), `MO??????????????` (`0x1B`), `ST??????????????` (`0x1C`), `SZ??????????????` (`0x1D`), the `LI` name (`0x15`), then the `EX` and `EG` names.
- For each match it calls the dispatcher and then `f20` of the device.
- INFERRED: the result list for the official package has the order VR, TPS, LI, EX, EG (loop order). The consumer of the list is not traced. The true write order is UNKNOWN.
- Parser functions: `0x41218080`, `0x41218200`, `0x41218350`.

## 8. Watchdog, boot factor, debug commands

CONFIRMED (static strings in `eg`).

- Debug command table at file `0x16E9A5C..`: `stackdump`, `memdump`, `pcierl`, `regdump`, `interrupt`, `watchdog` (text `Suspend watchdog.` and `Resume watchdog.`), `loglevelchg`, `binlogcard`, `binlognor`, `kernelsysmem`.
- Command names: `eSyscCommandId_PowerOnBoot`, `eSyscCommandId_SyncExtBootUpFactorNotice`, FastBoot commands at file `0x415FC81..`.
- `captures/rtos-info.bin` (read R7): 52 strings, no loader string.

INFERRED: the real-time system has a watchdog. UNKNOWN: time-out, action, state on a production camera, and the interface of the debug commands.

## 9. `vr`, `_tps` and `ex`

| Component | CONFIRMED (static) | UNKNOWN |
|---|---|---|
| `vr2210_010000.b` | Text `NikonBVR` at +`0xA`. Firmware Management device 3 `Bvr`. Program `0x41219F3C` → driver `0x410AEEF4` (RAM block `0xA02CB4CF0`). | Bus, processor, destination, boot criticality |
| `_tps00_1500.bin` | 261,120 bytes. Low-entropy records with many `0x87xx` 16-bit values; format not identified. Device `0xA` `Tp`, name pattern `_TPS00??.BIN`. Program `0x4121A3B8` → driver `0x40ECC1C8` (flash `0x418538C0`, RAM `0xA031C9B28`). | Format, bus, processor, destination |
| `ex2210_010100.b` | ARM Cortex-M vector table (SP `0x20000C08`, reset `0x080002B5`). Device 1 `Ex`, program `0x41219C60`. | MCU, destination, boot role |

Public names (README of a public tool, read only): `ex` = external body-control MCU; `_tpj01` = second microcontroller; `vr` = vibration-reduction unit; `li` = Linux image.

## 10. Physical evidence after 2026-11-30

From the open-gate project. No camera action in this gate.

- 2026-12-05: a RAM write command (`F033`) worked on the camera. An injected RAM plan froze the camera at the switch to video mode. The USB service answered a read on the frozen camera. Power off (battery out) and on: the camera was stock again (n = 1).
- Effect on the fault model, row "Volatile RAM hooks": one physical case shows that a power cycle cleared a volatile fault. This is not a recovery path for persistent damage.

## 11. Meaning for the recovery design

1. **Stage outside the stock write set.** A loader stage exists below `eg`. It is in no package component, and the updater has no write function for it (section 7.4). It is the only known candidate for a protected stage. Its behavior is UNKNOWN.
2. **Single-image write.** The stock write routine has no slot, bank, generation or boot-count logic in the traced code (section 6.3).
3. **Linux is not a recovery environment.** It has no watchdog, flash or reset node, and it starts only through the hand-off (sections 4, 5, 6.5).
4. **No selector.** No button-strap, card-boot, boot-count or crash-counter evidence was found in the reviewed inputs.

**Gate A stays NOT SATISFIED.** No evidence shows that a stage outside `eg` can select a recovery image when `eg` is invalid.

## 12. Next steps

**Static (no approval needed):**

1. Consumer of the package result list and the confirmation handler `0x405CF500`: true write order, conditions per device, cleanup.
2. Admission and version policy: `0x405CEF0C`, `0x405CF500`, `0x41218080`, `0x41218200`, `0x41218350`, `0x41218794`, `0x41218D20`, `0x41219000`.
3. Actor that releases core 3: the user of the byte `0xA1D047FC0` outside `eg`; the address space of `0x082013C8`; functions `0x40EE87A4` and `0x40E9F414`.
4. Settings persistence: `0x4121CC04` (ImageFlashMap) and the NVM commit handlers.
5. Ghidra decompilation of `0x45605120`, `0x45605EF4` and `0x41219AE0`, when no VM runs.
6. Emulator-only test of the write routine with a model of the controller at `0x0E007000`.

**Not available offline:** the loader image below `eg`. It is in the flash window `0x40000000..0x40160000`. The service read gate denies that window, and no approved input contains it.

This document grants no new permission. No camera command, firmware read, decryption, repack, patch, flash or hardware step is included.
