# Community playbooks and what a read-only Nikon ZR session can copy

Research of 2026-11-28 (night). The owner asked to understand ArcaneLantern and the Canon and Fujifilm exploits. The owner also asked to "trace their steps and do the same with Nikon". The rule is "We only read, never write."

This document has text and addresses only. It has no firmware bytes, keys or captures. Three research reports with the full source lists are in the local folder `runs/research/20261128-exploits/` (not in Git): `canon-report.md`, `fuji-sony-report.md`, `nikon-report.md`.

Labels: **Verified** = read in the primary source (repository code, project wiki, page of the author). **Snippet** = seen only in a search result. **Inference** = conclusion of the agent.

**Status after read R4 (2026-11-29).** R4 ran with the approval of the owner (32 KiB at bus `0xe1ae40000`, no error). Its result refuted the inference of section 9: the service command table is **not** at bus `0xe1ae43f50`. The table has the virtual address `0x44443f50`, and its physical address is unknown. Read B at `0xa04443f50` found no table either. The correction of read B in section 9 is withdrawn. Ways to find the table: a pattern search in the full RAM read R3c, or a page-table walk. See the fact card `zr-service-command-table`.

## 1. Result in one page

1. Every public camera project used one chain: plain text of the firmware, then a way to run code, then RAM or card only. See section 2.
2. ArcaneLantern is a Sony project. It writes temporary values into RAM through the USB service protocol. A cold boot returns the camera to stock. See section 3.
3. Canon, Fujifilm and Sigma start from an update file that has no real protection or a weak one. Nikon's new package scheme (ZR, Zf, Z6III, Z5II, Z50II) uses AES-CTR. Thus nobody can decrypt that package offline.
4. Three public Nikon sources change our route (section 6):
   - A public project for the Z 7 II documents Nikon's service commands on a real camera. The read command that we use is one of them.
   - A public write-up for the Z 6 III (`Ran-ying/Z63`) describes how its author **read the package key with reads only**. The camera decrypted a stock file by itself.
   - Nikon publishes the **open-source part of the ZR firmware under GPL**. We did not examine it before. Its board files give the memory map of the ZR.
5. One AES key and counter serve all five new-scheme models, the ZR included. That is the statement of the author of the write-up, with CRC checks on the official packages. The key gives the plain text of ZR 1.10, 1.11 and 2.00 offline.
6. The key sits in RAM only during a decryption by the camera, in a reserved shared-memory area. A full RAM read in the normal state has almost no chance to find it.
7. That shared-memory area is inside the RAM range that our read command permits (inference from the board files). Thus a read-only capture is possible in principle. First read the allocation slots of that area in the normal state. Then read them again while the camera decrypts the stock file. See option 3 and option 5 in section 8.
8. **Reads alone cannot turn on open gate.** Reads can get the plain text, the design of a patch and a test in the emulator. A patch on the camera needs a RAM write or a firmware flash. The owner decides on that later.

## 2. The common chain

| Link | ArcaneLantern (Sony) | Magic Lantern (Canon) | Fujifilm projects | Sigma fp | Nikon Z, public |
|---|---|---|---|---|---|
| Plain text of the firmware | Reads the firmware files from the camera through the service file read. They are plain text in the camera. | Decrypts the update file offline. XOR tables from known plain text in the file. | The update file is only XOR `0xff` with a byte sum. No key. | The update file "has no password and no permission checks". | Decrypted images stay private. The old scheme (Z5 to Z9) falls to padding in the file. The new scheme does not fall. |
| Service entry | USB service protocol. The authentication keys come from camera code. | None. The card and the update menu are the entry. | USB "jig" mode, or the boot from the card. | USB shell over PTP endpoints. | `0x94FD` with `0xF001`. Works on the ZR on 2.00 (our step 2). |
| Memory read | File read with a path trick. | None. | Jig mode dumps RAM. | USB shell. | `0x94FF` with `0xF032`. Works on the ZR (our steps 3 to 6). |
| Memory write | File write to one fixed path. | None. | Jig mode injects code. | `mem set` patch code. | `0x94FE` with `0xF033`. Verified on a Z 7 II. A researcher found `0xF033` absent on the ZR with firmware 1.11. |
| Code execution | The camera loads the written helper library by itself. | `autoexec.bin` from a marked card, after one boot flag. | Firmware from the card, or a RAM hook in the boot loader. | Stock `AutoRun.txt` script from the card. | None public on a stock body. |
| Permanent change | None. | One boot flag in NVRAM, reversible. | None, or one flag for an automatic boot. | None. | None for RAM. |
| Brick record | Freeze, then battery pull. | Risk in the boot flag write and in settings. | Risk only with a flash through the updater. | One public case, repaired by the user. | No public brick from a RAM change. |

**Inference.** The Nikon ZR has the service entry and the memory read on stock firmware. The plain text of the package is the missing piece. Section 8 shows the ways to get it.

## 3. ArcaneLantern (Sony Alpha and FX)

Sources: [organization](https://github.com/ArcaneLantern), [a7iv-open-gate-test](https://github.com/ArcaneLantern/a7iv-open-gate-test), local read-only clones in `refs/ArcaneLantern/`. Detail: fact cards `arcane-lantern-method` and `arcane-lantern-test-method`.

### 3.1 What it is (verified)

- Created on 2026-11-18. It announces full-frame open gate for the a7 IV (3840x2560) on 2026-11-18 and 5.7K open gate (5760x3840) on 2026-11-20.
- 13 repositories, one per camera: a7 IV, FX3, FX30, ZV-E1, FX2, A7C II, A7S III, A7 III, FX6, A6700, A1, A1 II and A7C.
- Each kit is for one firmware version (examples: a7 IV 6.02, FX3 7.02, ZV-E1 2.02).
- The a7 IV README says that the kit writes temporary settings into the memory of the camera only. A cold boot (battery out for a few seconds) returns the camera to stock.

### 3.2 The chain (verified in the code)

1. Enter the Sony service protocol over USB. `Sony-PMCA-RE` holds the authentication keys. That project recovered them from camera code.
2. Read any file of the camera. The service file commands `SET_FILE_PATH`, `GET_FILE2`, `SET_FILE2` and `FILE_DELETE2` accept a path with `../../`. So the kit reads the firmware files from the camera.
3. Run code. The kit writes one helper library (at most 65,520 bytes) to `/tmp/jiritsu/libJit.so`. The camera loads it and runs it with root rights. `Erlla/sony-a7m4-custom-firmware` showed this path. No memory exploit is necessary.
4. Change RAM. A "site" is one RAM address with its stock bytes and its new bytes. The helper writes only when the site holds the stock bytes.
5. Report and remove. The helper writes a result file. The kit reads it and removes the helper.

The open gate itself changes table values that the stock firmware already has:
- the height of the raw write buffer
- the sensor window of the drive mode
- the output size
- the encoder descriptors
- the MP4 header size and the screen fit mode

One step adds a small code hook for the C3 key.

### 3.3 The test method to copy (verified in the code)

| Guard | What it does |
|---|---|
| Allowlist | Only packets on a fixed list can leave the computer. A different packet stops before any USB write. |
| Named never-send group | The code names the "coprocessor debug group (NOR read/write)" and comments "it is never sent". The self-test proves the refusal of the flash and firmware commands. |
| Pinned library | The runner checks the SHA-256 of the helper and refuses any other file. |
| Known-answer read | First the kit reads a file and compares it byte for byte with the file from the firmware update. |
| Firmware gate | The user types the firmware version. A different version ends the kit before the first packet. |
| Stop rule | A stop rule ends the stage. The stage retries nothing. |
| Session record | The session log holds each packet with its size and hash. |
| Levels | Read levels first. Write levels later, each with a put-back level. |
| Predictions | The team writes predictions P1 to P12 before the first contact. After the session, each one gets the outcome `confirmed` or `refuted`. |
| Simulation | A simulated camera runs each dry-run and self-test. A port runs the camera's own code in Unicorn and qemu-arm. |

`tools/zr_usb_live.py` permits four modes only. That is an allowlist by construction. Not yet copied: a predictions file, a known-answer read before each session, and a packet log.

### 3.4 Incidents in the repositories (verified)

- FX3: a playback retry froze the camera. A battery pull recovered it.
- The README of the kit warns about a record mode that is not set up. Such a mode "can stop the camera responding". It then needs a cold boot.

### 3.5 The Sony sources that it credits (verified in `fuji-sony-report.md`, section 3)

- `Sony-PMCA-RE`: the keys are in its `constants.py`. The tool copies a defective SHA-1 of Sony. Thus the keys came from camera code.
- `Erlla/sony-a7m4-custom-firmware`: the service protocol loads a temporary `libJit.so` into the service process. The effective user ID is 0.
- `DavidBuchanan314/fwtool.py`: adds AES-CBC keys for the chip CXD90057. The report did not find where those keys came from.
- `leogenot/sony-a7iv-feature-research`: shows that no setting alone unlocks open gate on the a7 IV.

## 4. Canon

Sources: [Trammell Hudson, Magic Lantern firmware](https://trmm.net/Magic_Lantern_firmware), ML wiki [Firmware file](https://magiclantern.fandom.com/wiki/Firmware_file), [Fir Security](https://magiclantern.fandom.com/wiki/Fir_Security), [Bootdisk](https://magiclantern.fandom.com/wiki/Bootdisk), [simoneluconi/magiclantern-eosr](https://github.com/simoneluconi/magiclantern-eosr), [CHDK FAQ](https://chdk.fandom.com/wiki/FAQ).

### 4.1 CHDK (verified in `canon-report.md`, section 3)

- 2006: VitalyB disassembled the updater of an IXUS. He installed a small program through the "Firmware Update" menu. The program then sent the firmware out of the camera by blinking the LED (1 to 7 hours). That was the first plain text, and it came from inside the camera.
- Later CHDK runs from the card only: a locked card with `DISKBOOT.BIN` on a factory boot path. No write to the camera.
- The CHDK FAQ states that there are no confirmed cases of CHDK damaging a camera.

### 4.2 Magic Lantern on DSLR (verified)

- First hack: EOS 5D Mark II, May 2009, by Trammell Hudson. The way in was Canon's own firmware update file (`.FIR`). The update process loads the new code into RAM and runs it.
- The `.FIR` file holds the updater code and the payload. Old models: XOR with two tables (512 and 513 bytes). From 2010: AES with "2010 keys", plus a signature check on more models.
- Researchers recovered the XOR tables offline from known plain text in the updater images (2007 and 2008). That was before any code execution on a camera. Who recovered the 2010 AES keys first, and how: the agent did not find it in the sources read.
- Install: the ML installer runs through Canon's Firmware Update menu. It calls Canon's own function `EnableBootDisk`. The FAQ says that this "flag is stored in ROM, so the modification is persistent, but can be reverted easily". The installer "does not reflash the original firmware".
- After that, the boot ROM of the camera runs `autoexec.bin` from a card with the markings `EOS_DEVELOP` and `BOOTDISK`. ML runs from the card.
- Risk: the boot flag write can fail in the middle. The camera then asks for a firmware update. ML calls the routine with interrupts disabled. The FAQ names corrupted settings in NVRAM as the real hazard.
- Canon EOS R (DIGIC 8 and later): a1ex wrote in 2019, "Encryption changed - we can no longer create FIR files for this camera." The bootloader verifies signatures (snippet).

### 4.3 Magic Lantern on the EOS R6, 2026-11 (verified: README and INSTALL of the repository)

- The repository `simoneluconi/magiclantern-eosr` (created 2026-11-25) offers open gate 4K in 3:2 (4096x2736) and 4:3 (3840x2880) on the EOS R6 with firmware 1.9.0. ML runs from the SD card. Tested on one camera.
- Step 1: a Canon Basic script from the card turns on the boot flag, once. The card carries the marking `SCRIPT` and two files: `script.req` (text `for DC_scriptdisk`) and `extend.m`. The script computes the firmware signature, calls `EnableBootDisk()` only when the signature is the one of R6 1.9.0, and writes the result to `BOOTFLAG.TXT`.
- Step 2: the ML card gets the markings `EOS_DEVELOP` and `BOOTDISK` and holds `autoexec.bin`. The camera loads ML at each start.
- A second script calls `DisableBootDisk()` and turns the flag off.
- Two stock features make this possible: a script engine that starts from a marked card, and a boot path for a marked card. Nobody flashes firmware.

## 5. Fujifilm and Sigma

Sources: [rjcalow/Fujifilm-xpro1-CC-patch](https://github.com/rjcalow/Fujifilm-xpro1-CC-patch), [fujihack](https://github.com/fujihack/fujihack) and the [write-up of Daniel C](https://danielc.dev/blog/hacking-the-fujifilm-digital-cameras), [justjake/fujimod](https://github.com/justjake/fujimod), [tiredboffin/fffw](https://github.com/tiredboffin/fffw), [EnglandLobster/XT30II-4K60-RAW-PATCH](https://github.com/EnglandLobster/XT30II-4K60-RAW-PATCH), [johnborillo/xt3-cfw](https://github.com/johnborillo/xt3-cfw). Sigma and other brands: section 4 of `fuji-sony-report.md`.

### 5.1 Fujifilm (verified in `fuji-sony-report.md`)

- The update file (`FPUPDATE.DAT`) of the X-Pro1 is only inverted by XOR `0xff`. Integrity is a byte sum. There is no signature. Newer bodies carry an ECDSA trailer.
- The author recovered the format offline from two official files. No key was necessary.
- First code execution (fujihack): a flash write through the stock updater. The author calls this "very dangerous" and recommends a route that is not permanent, "such as via a special USB/PTP command".
- Fujifilm's own service path "SD_BOOT" is in the boot ROM. With Fn and the command dial held at power-on, the camera loads `ffsys.bin`, `ffboot.bin` and `ffuser.bin` from a FAT32 card. The firmware then runs from the card. The flash is never written. The same path recovers a camera that does not start.
- fujimod rule: "DO NOT FLASH CUSTOM FIRMWARE TO YOUR CAMERA WITHOUT DUAL BOOTING FIRST."
- The closest analogue of ArcaneLantern: `EnglandLobster/XT30II-4K60-RAW-PATCH`. A RAM-only video patch on an X-T30 II with firmware 2.06, installed over USB with the "jig" tool `ff80` of `fffw`. It is gone after power-off. The installer checks fingerprints, stops on a mismatch, and has probe and apply steps.
- `ff80` of `fffw` is the "jig mode": it can dump RAM, inject code, and read and change adjustment data.
- The research found no Fujifilm 3:2 or open-gate hack as of 2026-11-28.

### 5.2 Sigma fp and other brands (verified in `fuji-sony-report.md`, section 4)

- Sigma fp: the update file has no protection. A stock script (`AutoRun.txt`) on the card runs at boot and applies patch code in RAM. A USB shell works over PTP endpoints. An open-gate RAW function came from this route. One public brick, repaired by the user.
- Panasonic, Pentax and Ricoh: modifications go through a permanent flash. "No official recovery" warnings exist.
- OM-1: the community ports functions of the Mark II. The method is unpublished.

## 6. Nikon: what is public

Sources: [nightglasses/z7ii-qemu, docs/ptp](https://github.com/nightglasses/z7ii-qemu/blob/main/docs/ptp/index.md) (pages `memory`, `objects`, `recovery`, `recipes`, `services`), [Ran-ying/Z63, 对固件的解密.md](https://github.com/Ran-ying/Z63/blob/main/%E5%AF%B9%E5%9B%BA%E4%BB%B6%E7%9A%84%E8%A7%A3%E5%AF%86.md), [Nikon open-source page](https://imaging.nikon.com/imaging/oss/en/), [ShiSheng233/NLoader](https://github.com/ShiSheng233/NLoader), [summershrimp/NikonUnlock](https://github.com/summershrimp/NikonUnlock), [PuzzleFF/nikon-z-region-unlock](https://github.com/PuzzleFF/nikon-z-region-unlock), [WonderLantern/Fenestra issue 5](https://github.com/WonderLantern/Fenestra/issues/5), [issue 16](https://github.com/WonderLantern/Fenestra/issues/16), [WonderLantern/nikon-fw-key-tool issue 1](https://github.com/WonderLantern/nikon-fw-key-tool/issues/1), [sartox/nikon-firmware-tools](https://github.com/sartox/nikon-firmware-tools).

### 6.1 The service family on Z bodies (verified in the z7ii-qemu notes and in three independent host tools)

- Session: `OpenSession`, then `0x94FD [0xF001,0,0,0,0]` (unlock), work, then `0x94FD [0xF002,0,0,0,0]` (lock).
- Read RAM: `0x94FD` or `0x94FF` with `[0xF032, address_low, address_high, length, 0]`. The limit is 1024 bytes.
- Write RAM: `0x94FE [0xF033, address, length, 0, 0]` plus a data container. The limit is 1024 bytes. The executor is one `memcpy`.
- The write **must** use `0x94FE`. In the words of the note: "A data phase sent with `0x94FD` is never consumed". The session then "hangs until a power cycle".
- The address gate is a deny list, shared by the read and the write. A refusal looks like success: response `0x2001`, an empty data container, inner parameter `0x201d`. The data length is the signal.
- Object services do not use the gate. An object has a record in RAM with a base address and a length. The service copies `base + offset`.
- Not exposed: a NOR write, an upload to the card (`SendObjectInfo` answers `0x2020`).
- `NLoader` permits `0xF001`, `0xF002` and `0xF032` only, and refuses `0x94FE` with `0xF033`. It warns: "F001 can change camera mode and reload configuration."

### 6.2 The Z 7 II recipe "read the boot region" (that project verified it on a physical body)

1. Read the record of object 17 (24 bytes). Keep the base field.
2. Write the base field with `0xF033`: new base = start of the flash window.
3. Read the record back. Check the change.
4. Read with the object service `0x94FD [0xF021, offset, length, 0, 0]`. The service now streams from the flash window.
5. Write the saved base back. Read back. Check the restore.

Their boundaries: "This procedure only reads the boot region. It does not write NOR, does not start an update and does not touch a card." "None of this survives a reboot." "If a restore fails, power-cycle."

### 6.3 The ZR in the public notes (verified in Fenestra issues 5 and 16)

- Firmware 1.11: a researcher enumerated `0xF000` to `0xF800` on the ZR. Read services with data: `F006`, `F021`, `F025`, `F029`, `F02D`, `F040`, `F050`. The researcher reports `0xF033` (the memory write) as absent on the ZR with firmware 1.11. The numbers can move between firmware versions.
- Z5 II: the region unlock writes one byte in the settings block (`0x94FE [0xF02E,16,1,0,0]` plus data) and commits with `0xF030`. The change stays after a power cycle. No firmware is flashed.
- Z5 II: `0xF02D` with a large offset passes the range check and then crashes the camera. Parts of `0xF1xx` and `0xF2xx` drive hardware and can need a battery pull.
- The public notes support the rule of this project: never send a subcommand except `0xF001`, `0xF002` and `0xF032` before its record and its functions are known.

### 6.4 The package schemes (verified)

- Old scheme (DSLR and Z5 to Z9): XOR with three 256-byte tables. The tools recover the tables from padding sectors in the update files. No camera is necessary.
- New scheme (Zf, ZR, Z6III, Z5II, Z50II): the body uses AES-256-CTR. An RSA PKCS#1 v1.5 unwrap gives a 32-byte key and a 16-byte counter. A key-storage library works with TPM objects. The keystream is the same for all these models (Fenestra issue 5).
- The write-up of section 6.5 adds: the RSA slot uses a key of each model. The 48 bytes inside are the same for all five models.
- The maintainers of `zr-qemu` have a decrypted ZR MAIN (its SHA-256 is public) and publish no key and no decryptor. Their words in issue 5: "I'd prefer to keep the actual key material private for now."

### 6.5 The write-up for the Z 6 III: read the key with reads only (verified at the source, in Chinese)

Source: `Ran-ying/Z63`, file `对固件的解密.md`, published around 2026-11-22. The author used a personal Z 6 III with firmware 2.00. The author states that the method is a reference only for other models.

**The container (statement of the author, with checks on the official packages).**
- Outer header 32 bytes. RSA slot A at `0x020` (256 bytes, main) and slot B at `0x120`. A byte-reversed mirror of the header at `0x220`. A salted SHA-1 at `0x240`. A plaintext prefix of 32 spaces at `0x260`.
- The counter zero point is file offset `0x260`. The encryption starts at `0x280`, thus at counter IV + 2.
- Directory header of 16 bytes, then component records of 32 bytes (name, offset relative to `0x260`, length with 2 bytes of CRC16, 8 zero bytes). The tail of 16 bytes holds the package CRC16.
- ZR 2.00 only: zero padding to 16-byte alignment between the components.
- This agrees with our decode (body from `0x260`, first 32 bytes clear).

**How the key moves in the camera (statement of the author).**
- The real-time system (component EG) does not do the crypto itself. It copies the RSA material, the ciphertext, the AES key and the counter into shared memory. Then it sends a request over IPC to a Linux service `LaSecurity`.
- The shared-memory allocator has 256 record slots. Each slot holds the address and the length of one allocation.
- The key transfer happens "only during the short moment of the firmware decryption". A revocation follows. The author writes that a full memory read in the normal state has almost no chance to find the key.

**The procedure of the author (Z 6 III, firmware 2.00).**
1. Copy the official file of the same firmware version to the card.
2. Unplug the USB cable. Open the menu item "Firmware version". The camera decrypts the file to read its version. Wait until the camera shows the version.
3. With the cable connected in PTP mode, the same menu item does not decrypt the file.
4. Plug the cable in at once. Read the 256 record slots with `0xF032`. Then read the buffers that the records name. One of them holds the 48 bytes.
5. The computer sends `0xF001`, `0xF032` and `0xF002` only.

**Limits of that statement.**
- The author did it on one model and one firmware version. Nobody reports it on a ZR.
- The author publishes no key, no plain text and no reading code. The preface names a legal risk for the publication of keys and of methods that bypass the TPM. The license position of this project is in the card `nikon-firmware-eula`.
- For a changed package, the outer SHA-1 of the ZR needs an 8-byte seed. The camera reads it from the loader at `0x4000250C`. That seed is not in the package. This matters only for a firmware build, which the owner excludes.

### 6.6 The open-source part of the ZR firmware (verified: Nikon page and the package)

- Nikon lists source packages for the ZR: versions 1.01, 1.10, 1.11 and 2.00. The package of 2.00 is `ZR_v2.00-GPL_sources.tar.xz` (123,649,884 bytes, SHA-256 `876ec9b7baf279fabf2e2fbd9f1d6bdb53da250e096949703d5d1c94973f518d`). Page: [ZR v2.00](https://imaging.nikon.com/imaging/oss/en/download/ZR_v2.00.html). The agent downloaded it on 2026-11-28 into `refs/nikon-oss/` (not in Git, read-only, nobody runs code from it).
- Contents: `linux-src-4.14.tar.xz` (Linux kernel 4.14) and 11 libraries (busybox, glib2, libnl, avahi and others).
- Nikon-specific files in the kernel source: three board files `nikon-xxx.dts`, `nikon-xxx_pt0.dts`, `nikon-xxx_pt1.dts`, the IPC driver `drivers/soc/nikon/ipcu.c` with `include/uapi/linux/soc/nikon/ipcu.h`, a defconfig, clock, SD, RTC, SPI and power-off drivers.
- Linux runs on one Cortex-A53 (core 3). Boot arguments: `console=ttyS0,115200 rdinit=/sbin/init keepinitrd`.

**Memory map in the three board files (verified, read in the files):**

| Board file | Linux RAM | `OS_COM` (reserved) | `share_mem` (reserved) |
|---|---|---|---|
| `nikon-xxx.dts` | `0x807800000`, 120 MiB | `0x80f000000`, 8 KiB | `0x80f002000`, 8,183 KiB |
| `nikon-xxx_pt0.dts` | `0xA07800000`, 120 MiB | `0xA0f000000`, 8 KiB | `0xA0f002000`, 8,183 KiB |
| `nikon-xxx_pt1.dts` | `0xA08800000`, 212 MiB | not seen | `0xA15c00000`, 16,383 KiB |

- The IPC driver is a hardware mailbox: 8 channels, 8 mailboxes, 9 words of 32 bits per message. The write function puts the words of the user into the data registers of one mailbox. The Z 6 III write-up names 7 parameters for an RSA request (offsets and lengths in the shared memory). **Inference:** those parameters travel in these 9 words.
- **Inference (agent):** the production ZR uses the `pt1` layout. Reason: under `pt1`, the shared area ends at `0xA16BF0000`, and our read E found only never-written memory from bus `0xE169E0000` up to exactly `0xE16C00000`. The range table of the camera permits `0xA01800000` to `0xA19B2B000` for the direct read. Both the Linux RAM and the shared area of `pt1` are inside that range. Not verified by a read.
- The shared memory of `pt1` in the `0xe_` view: bus `0xE15C00000` to `0xE16BF0000`. Read E covered only its top part (`0xE169E0000` up).

### 6.7 Code execution on a Nikon Z (verified)

- Every public Nikon Z extension project (`wonder-lantern-z30`, `wonder-lantern-z5`, `WonderLantern-z6`, `Fenestra`, `NLoader`, `NikonFirmwarePatch`) installs its loader with **one firmware update through the update menu**. Features then come from the card.
- No public source shows code from a card on a stock Z body at boot.
- `Fenestra` for the ZR: "DO NOT FLASH CURRENT VERSION ... POTENTIAL RISK OF BRICKING YOUR DEVICE".

## 7. Mapping to the Nikon ZR on firmware 2.00

| Step of the chain | ZR 2.00 status | Class |
|---|---|---|
| Enter the service mode | Works. Done (step 2). | Read |
| Read RAM with `0xF032` | Works. Done (steps 3 to 6, reads A to E). The gate is a deny list. | Read |
| The list of all service commands | Not read. The table is at a fixed virtual address. Candidate read R4 (section 9). | Read |
| Object services without the gate | Unknown numbers on 2.00. The table of R4 gives them. Their functions in C0 can be decoded offline. | Read (to learn) |
| The memory map of the Linux side and the shared area | The board files of Nikon give it (section 6.6). The IPC driver is public. | No camera |
| The Linux RAM and the crypto service in RAM | Not read. Inside the range of R3c. | Read |
| The allocation slots of the shared area | Not read. Inside the range of R3c. Candidate read R6 (section 8). | Read |
| The package key (48 bytes) | In the shared area only during a decryption by the camera. Candidate read R5 (section 8). | Read, with an action of the owner on the camera |
| Plain text of the flash image | Possible with the recipe of section 6.2. It needs a temporary RAM write. `0xF033` was absent on the ZR with firmware 1.11. | RAM write |
| RAM values of tables (ArcaneLantern style) | Needs the plain text first. Needs RAM writes. | RAM write |
| Code from the card on a stock body | No public path. | None |
| A loader through the update menu | Needs a rebuilt package. | Firmware flash, excluded |

Class "Read": a read command. Each one still needs the approval of the owner for that command (`AGENTS.md` rule 3). Class "RAM write": not approved. The owner wrote "We only read, never write." Class "Firmware flash": excluded by the owner.

## 8. Options, ranked

### 8.1 With reads only

1. **The open-source package of Nikon for ZR 2.00. No camera.** The agent read the board files and the header of the IPC driver. Next: read `ipcu.c` in full and the defconfig. Goal: the message format, the start of the shared area on the production board, and any hint on the allocation slots.
2. **Read R4: the service command table.** 32 KiB at bus `0xe1ae40000`. About one minute. Same path as reads A to D. Gain: every service subcommand of firmware 2.00 with the address of its two functions. Each function in C0 is then decoded offline before anybody sends its command.
3. **Candidate read R6: the start of the shared area and the start of the Linux RAM.** Read-only probes in the normal state, same path as reads A to D:
   - `0xE15C00000`, 64 KiB (start of `share_mem` under `pt1`). Look for the 256 allocation slots by their pattern (sparse records of address and length).
   - `0xE08800000`, 64 KiB (start of the Linux RAM under `pt1`). Look for a gzip header (the kept initial RAM file system).
   - `0xE0F002000`, 64 KiB (start of `share_mem` under `pt0`). Only when the first probe shows no table.
   Each probe is 16 pieces of 4 KiB, some seconds. Dry-run of 2026-11-28: 16 pieces each, no capture exists in these windows. **Needs the approval of the owner.**
4. **The full RAM read R3c, with more analysis.** Three uses:
   - The Linux RAM and the shared area come in full. The crypto service of Linux and the allocation slots are in them.
   - Search for the key with two more modes in `tools/zr_keysearch.py`. Mode A: the 32-byte key alone with an assumed counter. Mode B: a finder for an expanded AES key schedule. The chance is low (section 6.5).
   - Read the page with the boot parameters of the real-time system. The author of section 6.5 found such a page at bus `0xA02800000` on the Z 6 III.
   The agent has not built the two search modes at this time.
5. **Candidate read R5: the key during a decryption by the camera.** This is the procedure of section 6.5 on the ZR. Preconditions:
   - Options 1 to 4 are done. The address of the allocation slots on the ZR is known.
   - A reader reads the slots and their buffers in a few seconds.
   - The owner puts the official 2.00 file on a card, opens "Firmware version" with the cable unplugged, and **does not confirm an update**. A confirmed update writes the firmware. That is the one risk of this option.
   - The owner leaves the update question with the MENU key after the read.
   No command exists for R5 at this time. It needs a new mode in the tool and the approval of the owner for the command and for the action on the camera.
6. **The community route, with a sharper request.** Two public parties hold the plain text or the key: the maintainers of `zr-qemu` and the author of section 6.5. A request for help with the method may work better than a request for the key. Examples: the allocation slots on the ZR, or the emulator with 2.00.
7. **R1 and R2** as in `docs/handoff-antigravity-camera-reads.md`.
8. **The test method of section 3.3** for every session: predictions file, known-answer read, packet log.

### 8.2 With one temporary RAM write (decision of the owner)

9. **The flash image in plain text, with the recipe of section 6.2.** A researcher found `0xF033` absent on the ZR with firmware 1.11. The table of R4 shows the status on 2.00. Other conditions exist. The ZR object service and its executor must be decoded in C0. The tool must have a write mode with the guards of section 3.3. The stock record must be saved. Risk: a freeze until the battery comes out, when the restore fails. No flash write.
10. **After the plain text: RAM values of tables**, as ArcaneLantern does. This needs tests in the emulator first and RAM writes on the camera.

### 8.3 What does not help (inference of the agent)

- Statistical attacks on the AES-CTR body with two or three versions. The counter mode has no repetition.
- A key search in a RAM read of the normal state alone. The key is not there (section 6.5).
- The update menu with a changed file on the card. A failed update can erase a part of the flash. Excluded.
- Reads below 1 GiB (peripherals). They caused timeouts on the camera of the researcher.

## 9. New offline findings of this session (C0 2.00, no camera command)

Detail: fact card `zr-service-command-table`, local `runs/usb/c0-analysis/REPORT.md`.

- The service command table has one fixed virtual address: `0x44443f50` (function at C0 `0x7ba1dc`). A record is 48 bytes: subcommand, check function, data function.
- Read B looked for the table at bus `0xa04443f50` and found zeros. That address does not follow the RAM rule that is proven for C0. Under that rule the table is at bus `0xe1ae43f50`. The step 5 sample at `0xe1ae00000` shows written data. The earlier conclusion "the table is not in the work memory" is not proven.
- C0 has a second memory read with the same gate (check `0x7bcd28`, data function `0x7bcdbc`).
- C0 has a dispatcher "read a data block by kind" with a pointer table at virtual `0x444464e0`.
- The object registry of read A has 100 records. All base addresses are in RAM. No object points into the flash window on 2.00.
- No memory-write function was found in the decoded part of C0. That is not proof that none exists.

**Candidate read R4 (needs the approval of the owner):**

```
.venv/bin/python -I runs/usb/read_image.py --start 0xe1ae40000 --length 0x8000 --segment 0x1000 --label svc-table --approve-read
```

- 8 pieces of 4 KiB. Dry-run of 2026-11-28: start `0xe1ae40000`, end `0xe1ae48000`.
- Known-answer test for the RAM rule: the 64 bytes at read offset `0x64e0` must hold eight values out of `0x4085d29c`, `0x4085d2ac`, `0x4085d2bc`, `0x4085d2cc`, `0x4085d2dc` and `0x4085d2f8`.
- The full RAM read R3c contains the same window.

## 10. Sources

- ArcaneLantern:
  - [organization](https://github.com/ArcaneLantern), [a7 IV kit](https://github.com/ArcaneLantern/a7iv-open-gate-test), [FX3 kit](https://github.com/ArcaneLantern/fx3-open-gate-test), [ZV-E1 kit](https://github.com/ArcaneLantern/zve1-open-gate-test), [Discord](https://discord.gg/YPPTm44rz).
- Sony roots:
  - [ma1co/Sony-PMCA-RE](https://github.com/ma1co/Sony-PMCA-RE), [Erlla/sony-a7m4-custom-firmware](https://github.com/Erlla/sony-a7m4-custom-firmware), [DavidBuchanan314/fwtool.py](https://github.com/DavidBuchanan314/fwtool.py), [leogenot/sony-a7iv-feature-research](https://github.com/leogenot/sony-a7iv-feature-research).
- Canon:
  - [trmm.net](https://trmm.net/Magic_Lantern_firmware), [ML wiki: firmware file](https://magiclantern.fandom.com/wiki/Firmware_file), [Fir Security](https://magiclantern.fandom.com/wiki/Fir_Security), [Bootdisk](https://magiclantern.fandom.com/wiki/Bootdisk), [EOS R6 port](https://github.com/simoneluconi/magiclantern-eosr), [petabyt/mlinstall](https://github.com/petabyt/mlinstall), [CHDK FAQ](https://chdk.fandom.com/wiki/FAQ).
- Fujifilm and Sigma:
  - [X-Pro1 CC patch](https://github.com/rjcalow/Fujifilm-xpro1-CC-patch), [fujihack](https://github.com/fujihack/fujihack), [Daniel C write-up](https://danielc.dev/blog/hacking-the-fujifilm-digital-cameras), [fujimod](https://github.com/justjake/fujimod), [fujimod.com safety](https://fujimod.com/safety), [fffw](https://github.com/tiredboffin/fffw), [XT30 II patch](https://github.com/EnglandLobster/XT30II-4K60-RAW-PATCH), [xt3-cfw](https://github.com/johnborillo/xt3-cfw).
  - Sigma and other brands: the source list of section 4 in `fuji-sony-report.md`.
- Nikon:
  - z7ii-qemu notes: [index](https://github.com/nightglasses/z7ii-qemu/blob/main/docs/ptp/index.md), [memory](https://github.com/nightglasses/z7ii-qemu/blob/main/docs/ptp/memory.md), [objects](https://github.com/nightglasses/z7ii-qemu/blob/main/docs/ptp/objects.md), [recovery](https://github.com/nightglasses/z7ii-qemu/blob/main/docs/ptp/recovery.md), [recipes](https://github.com/nightglasses/z7ii-qemu/blob/main/docs/ptp/recipes.md), [services](https://github.com/nightglasses/z7ii-qemu/blob/main/docs/ptp/services.md).
  - Z 6 III write-up: [Ran-ying/Z63](https://github.com/Ran-ying/Z63/blob/main/%E5%AF%B9%E5%9B%BA%E4%BB%B6%E7%9A%84%E8%A7%A3%E5%AF%86.md).
  - Open-source packages of Nikon: [index](https://imaging.nikon.com/imaging/oss/en/), [ZR v2.00](https://imaging.nikon.com/imaging/oss/en/download/ZR_v2.00.html), [Z6III v2.00](https://imaging.nikon.com/imaging/oss/en/download/Z6_3_v2.00.html).
  - Host tools: [NLoader](https://github.com/ShiSheng233/NLoader), [NikonUnlock](https://github.com/summershrimp/NikonUnlock), [region unlock](https://github.com/PuzzleFF/nikon-z-region-unlock/blob/main/docs/NIKON-REGION-LANGUAGE-UNLOCK.md).
  - Package scheme: [Fenestra issue 5](https://github.com/WonderLantern/Fenestra/issues/5), [issue 16](https://github.com/WonderLantern/Fenestra/issues/16), [nikon-fw-key-tool issue 1](https://github.com/WonderLantern/nikon-fw-key-tool/issues/1), [nikon-firmware-tools](https://github.com/sartox/nikon-firmware-tools).
  - Loaders and bricks: [Fenestra issue 11](https://github.com/WonderLantern/Fenestra/issues/11), [issue 13](https://github.com/WonderLantern/Fenestra/issues/13), [NikonFirmwarePatch issue 3](https://github.com/XinmiaoZhao/NikonFirmwarePatch/issues/3), [issue 73](https://github.com/XinmiaoZhao/NikonFirmwarePatch/issues/73).

## 11. Limits of this research

- Discord servers were not readable. The discussions there (WonderLantern, ArcaneLantern) can hold more.
- The notes of z7ii-qemu: that project measured them on a Z 7 II with firmware 1.60. It checked them against C 1.70 code. The ZR has other addresses and maybe other subcommand numbers. Nothing in this document proves that the ZR has the same object services. Read R4 and the C0 decode answer that.
- The write-up of section 6.5: one author, one Z 6 III, one firmware version. The agent of this project read the document and did not test the procedure.
- The board files of Nikon use three layouts. The choice of `pt1` for the production ZR is an inference of the agent. The probes of option 3 test it.
- The agent read the board files and the write function of the IPC driver. The agent did not read `ipcu.c` in full.
- The Canon AES keys of 2010: the agent did not find their first recovery.
- The agent found no Fujifilm open-gate hack.
