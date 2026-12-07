# R5: the package key of the ZR and the decryption of the official packages

Date: 2026-11-29. Author: the ZCode agent. All work was local and offline, except the two camera reads of R5. The camera got reads only. No write went to the camera.

## 1. Result

- Read R5 (attempt 1) captured the AES-256 key of the ZR packages from the shared memory of the camera. The key is 32 bytes.
- The counter block comes from the known keystream. Key and counter are 48 bytes in one local file.
- One key file decrypts the three official packages: ZR 1.10, 1.11 and 2.00. Each package has five components. All CRC checks pass: the CRC-16 of each component and the CRC-16 of the whole inner container.
- The decrypted parts are local only, in `payloads/official-1.10/`, `payloads/official-1.11/` and `payloads/official-2.00/`.

## 2. Timeline of R5 (attempt 1)

| Time (UTC) | Event |
|---|---|
| 21:42 | The agent copied `firmware/ZR__0200.bin` (SHA-256 verified) to the root of the card. |
| 21:45:40 | The agent started `runs/usb/r5_capture.sh`. The script waited. It sent nothing. |
| 21:46:16 | The owner switched the camera off and unplugged the cable. The card went into the camera. |
| 21:47:19 | The owner opened Setup menu, "Firmware version", then plugged the cable in. The camera left the page and showed the live view. |
| 21:47:21 to 21:47:55 | Read 1: the shared area, bus `0xe15c00000`, 16 MiB, 8 pieces of 2 MiB, one pass, 33.1 s, no error. File `captures/shm-capture.bin`. |
| 21:49:22 to 21:56:43 | Read 2: the Linux memory, bus `0xe08800000`, 212 MiB, 106 pieces of 2 MiB, one pass, 441.1 s, no error. File `captures/linux-capture.bin`. |
| 21:58 to 22:06 | Key search on read 1 in seven passes. The key-only search found the key at 22:06. |
| 01:13 local | The owner wrote "go decrypt". The agent decrypted the three packages. |

## 3. What the owner did on the camera

- The page "Firmware version" shows `C 2.00`, `L/F 2.00`, then three lines: "Done", "Update (from memory card)" and "Delete firmware update files".
- The owner opened that page only. The owner did not select "Update (from memory card)".
- The camera loaded the package key when it read that page with the firmware file on the card. The key was not in the memory of the normal state (the baseline read R8 has no key).
- On the ZR, the USB cable makes the camera leave the page. The Z 6 III report says that the page stays open on that camera. The first procedure of the agent was wrong for the ZR.
- The key stayed in the shared memory after the camera left the page. Read 1 started 2 seconds after the cable came in and found the key.

## 4. The search mode that found the key

- The old search modes need the counter near the key. On the ZR the counter is not near the key. The five layout passes on read 1 gave no hit.
- The new mode `scankey` of `tools/zr_keysearch.py` needs the key only. It decrypts four known keystream blocks with each 32-byte candidate. Only the true key gives counter blocks that follow each other (counter + 1). Each test is a condition on 128 bits.
- The hit is at area offset `0x349e00` of the shared area, form "natural", convention `be128`. That is bus address `0xe15f49e00`.
- The same mode on the baseline gives no hit. So the key is not a permanent resident of the shared memory.
- The command that wrote the 48 bytes (the key file is local and is not in Git):

```
.venv/bin/python -I tools/zr_keysearch.py scankey --dump captures/shm-capture.bin \
    --keystream keys/keystream-15fcd0-1800000.bin --jobs 6 --quiet --form natural \
    --write-key keys/aes256-key-ctr-from-r5-shm.bin
```

## 5. Verification

- With the key and the counter, the agent made the keystream of the known keystream file. 1,110,112 of 1,572,864 blocks agree (70.6%). A wrong key agrees with none.
- The old file `payloads/c0-200-from-15fcd0.bin` agrees with the decrypted `eg2210_0200i0.b` in the same 1,110,112 blocks. The other blocks of the old file are not proven plaintext. The start of the old file is offset `0xa0000` of `eg`.
- The final proof is the decryption: each component CRC-16 and the CRC-16 of the whole inner container pass in all three packages.

## 6. What the two captures hold

- Read 1: the AES key at area offset `0x349e00`. Right after it: the start of the RSA private key of the camera in text form (PEM), then the text `Ver.02.00.i0`.
- Read 1: a block of 256 KiB at `+0x34a000` with text of the monitor driver (`HX83121-A`, `ROM V2.1.1.20`). It is not part of the package.
- Read 2: the Linux programs of the camera in plain text, among them `usr/bin/LaSecurity`, `LaMainApp`, `LaIfCtrl`, `LaLiveView`, `LaNetCameraCtrl`, `LaSyncRelease`, `LaFtpClient` and `LaSmartClient`. `LaSecurity` uses OpenSSL EVP (`EVP_aes_256_ctr`, `EVP_PKEY_decrypt`) and the functions `taw_DATA_decrypt`, `taw_KEY_load` and `taw_TPM_takeOwner`.
- Read 2: the RSA private key text two times, with the lines `-----BEGIN RSA PRIVATE KEY-----` and `-----END RSA PRIVATE KEY-----`.
- Read 2: the initial RAM file system in gzip form at bus `0xe08e56000`, 21,262,611 bytes (the earlier number 21,261,203 was wrong). It decompresses to a cpio archive of 58,427,392 bytes with 3,253 files.
- Read 2: no byte of the firmware file is in the Linux memory 2 seconds or more after the cable came in. This includes the outer header, the RSA slots and the ciphertext. Read 1 shows the same for the shared memory.

## 7. Rules for the key material

- The key file, the captures and the decrypted parts stay on the Mac of the owner. They are not in Git (`keys/`, `captures/` and `payloads/` are in `.gitignore`).
- No agent prints, copies or uploads the key file or the RSA private key. The tools print positions and hash values only.
- `AGENTS.md`: "The keystream finding is a security weakness in a package format. Do not publish it without the approval of the owner."
- Another agent that works in this folder follows the same rules.

## 8. Tool for the decryption

`tools/zr_decrypt.py` decrypts one package with the 48-byte key file. The command line needs `--approve-decrypt` (the owner approves each decryption). The tool checks the directory, the padding, the CRC-16 of each component and the CRC-16 of the whole inner container. It writes nothing when one check fails. The output folder must be ignored by Git.

```
.venv/bin/python -I tools/zr_decrypt.py decrypt --key keys/KEY_FILE --out payloads/NAME \
    --approve-decrypt firmware/PACKAGE.bin
```

The self-test is `tools/zr_decrypt.py selftest`. The tests are in `tests/test_zr_decrypt.py`.

## 9. The three official packages

File offsets are inside the package file. Sizes are payload bytes without the 2 CRC bytes.

| Part | 2.00: offset, size | 1.11: offset, size | 1.10: offset, size |
|---|---|---|---|
| `ex2210_010100.b` | 816, 524,288 B | 816, 524,288 B | 816, 524,288 B |
| `_tps00_1500.bin` (2.00, 1.11), `_tps00_1400.bin` (1.10) | 525,120, 261,120 B | 525,120, 261,120 B | 525,120, 261,120 B |
| `eg2210_0200i0.b` (2.00), `eg2210_011100.b` (1.11), `eg2210_0110k0.b` (1.10) | 786,256, 89,067,221 B | 786,256, 88,157,349 B | 786,256, 88,157,349 B |
| `vr2210_010000.b` | 89,853,488, 838,662 B | 88,943,616, 838,662 B | 88,943,616, 838,662 B |
| `li2210_0200i0.b` (2.00), `li2210_011100.b` (1.11), `li2210_0110k0.b` (1.10) | 90,692,160, 27,377,664 B | 89,782,288, 27,377,664 B | 89,782,288, 27,377,664 B |

- `ex`, `_tps`, `vr` and `li` have the same size in all versions. `ex` and `vr` have the same SHA-256 in all versions.
- `eg` is the main application of the camera (AArch64 code, version text `Ver.02.00.i0`). It starts at package file offset 786,256 (`0xc0070`). The image in the work memory of the camera at bus `0xe16c00000` is `eg` from offset `0xa0000`.
- `li` starts with the text `NISI`, holds the Linux kernel (`Linux version` at offset 4,524,120) and a cpio archive at offset 4,923,035.
- `vr` starts with the text `NikonBVR`.
- All three packages have 16-byte aligned components with zero padding.
- The directory values of the earlier attack without a key were wrong for the offsets. The true directory is above.

## 10. Lessons

- Write the known-answer tests before a read. Read 1 had them (the control block and the kernel log).
- A capture of a new boot does not compare well with a baseline of an earlier boot. The kernel log, the uptime values and the monitor firmware differ. The comparison with the baseline gave 2.6 million different bytes. Most of them were noise.
- The search must not assume that key and counter are near each other. The key-only search finds a key with no counter near it.
- In zsh, a variable with spaces does not split into words. Write commands out in full or use a bash script.
- The size of the initial RAM file system is 21,262,611 bytes (`0x1447113`). The earlier number in the records was a calculation error.

## 11. Open items

- The service command table: resolved on 2026-11-29. See `docs/service-command-table.md`. Firmware 1.10, 1.11 and 2.00 have 192 commands, and `F033` is a memory write.
- The movie image-area tables in `eg` for open gate (model of the Z 8 patch in the memory cards `z8-patch-model`, `z8-patch-tables` and `z8-patch-hooks`).
- `LaSecurity`: analysis of `taw_DATA_decrypt` and of the key handling.
- Read 2: the agent stopped the key search on the Linux memory when the search on read 1 gave the hit. Two of the five layout passes were complete (no hit). The key-only search did not run on read 2.
- The re-sign of a ZR package needs the 8-byte seed of the loader at `0x4000250C` (statement of the Z 6 III report). The owner does not plan a modified firmware.

## 12. Sources

- Z 6 III report: `Ran-ying/Z63`, `对固件的解密.md` (the container, the counter rule, the CRC rules).
- Nikon ZR Reference Guide, "Firmware version": [09-06-35.html](https://onlinemanual.nikonimglib.com/zr/en/09-06-35.html). It describes the page and the three ways to update. It does not describe the screen after "Update (from memory card)".
- Nikon Download Center, ZR firmware 2.00: [fw/611.html](https://downloadcenter.nikonimglib.com/en/download/fw/611.html).
