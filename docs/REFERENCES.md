# Reference projects and how this research used them

Every project below was read as reference material. No code is copied from any of them;
facts are cited. This page records what the community already knew and what each project
taught this one. All repositories are the work of their own authors.

| Project | Camera / scope | What this project took from it |
| --- | --- | --- |
| [WonderLantern/zr-qemu](https://github.com/WonderLantern/zr-qemu) | Nikon ZR emulator | The QEMU fork this project builds and boots. Our Linux VM host (`lima/zr-noble.yaml`) compiles it firmware-free; it boots C 2.00, streams the live view and records clips with the patch plans active. The emulator is our main pre-camera test bench. |
| [WonderLantern/Fenestra](https://github.com/WonderLantern/Fenestra) | Nikon ZR patcher (C 1.11) | The package header layout, the brick warnings ("DO NOT FLASH"), the first description of a service-mode memory read on a stock ZR (their issue #16), and the repacker structure. |
| [RdWing/z63patch](https://github.com/RdWing/z63patch) | Nikon Z6III open-gate patcher (AGPL, C 2.01) | The design that made our sensor-mode record swap look wrong: z63patch never changes the sensor-mode record — it post-fixes the plan rows, the dims query, the sensor-setup copies, the sync tables, the size function, the classifier, the file words, plus 49 AF and 23 playback records. Its Z6III image also gave us the twin-matching anchors in the ZR (same 24.5 MP sensor, same 30 sensor-mode records). |
| [XinmiaoZhao/NikonFirmwarePatch](https://github.com/XinmiaoZhao/NikonFirmwarePatch) | Nikon Z 8 patch (v0.5.1, proven on a real camera) | The proof that open gate needs the **3:2 AF geometry**: their issue #57 describes the exact failure we hit on the ZR — the live view locks up because the AF area is still converted with the 16:9 geometry and the focus rectangle leaves the coordinate range. Their driver hook (one `mov` selecting the full-height continuous driver) and the plan-height and frontend-block hooks shaped our hook-site model. |
| [ArcaneLantern](https://github.com/ArcaneLantern) | Sony Alpha and FX, open gate | The safety model: temporary RAM writes over the USB service protocol, a packet allowlist, no firmware flash, power cycle restores. Our injection design follows this class. Their test repositories (`a7iv-open-gate-test`, `fx3-open-gate-test` and friends) show the community procedure end to end. |
| [nightglasses/z7ii-qemu](https://github.com/nightglasses/z7ii-qemu) | Nikon Z 7 II | Documents Nikon's USB service command family on physical hardware (`0x94FE`, the `0xF033` memory write) — the protocol family our ZR tools implement. |
| [Ran-ying/Z63](https://github.com/Ran-ying/Z63) | Nikon Z 6 III write-up | The read-only package-key capture route: the camera decrypts a stock same-version file by itself when the Firmware Version page opens; the key passes through shared memory. Our route (see `docs/key-recovery-r5.md`) is an independent ZR confirmation of that method. |
| [WonderLantern/nikon-fw-key-tool](https://github.com/WonderLantern/nikon-fw-key-tool) | Nikon legacy containers | The older XOR-container format that the ZR replaced; background for the package-format research. |
| [Nikon OSS](https://imaging.nikon.com/imaging/oss/en/) | Nikon Z firmware Linux parts | Nikon publishes the Linux part of the firmware under GPL: board files, the memory map, the reserved RTOS/Linux shared area ([ZR v2.00](https://imaging.nikon.com/imaging/oss/en/download/ZR_v2.00.html)). Free and legitimate reading. |
| [ShiSheng233/NLoader](https://github.com/ShiSheng233/NLoader) | Nikon loader (Rust) | Reference for loader and XIP validation patterns. |
| CHDK / Magic Lantern / Sony homebrew | Canon, Sony | The community tradition this work sits in: research on owned hardware, RAM patches, user-run procedures. |

## The package-key research (published with this release)

The ZR package (new scheme, shared by Zf, ZR, Z6III, Z5II and Z50II) encrypts its body
with AES-256-CTR under a key wrapped in an RSA envelope, and reuses one keystream across
versions — a format weakness. With reads only (no writes, no flash), the key can be
captured from the camera's own shared memory while it decrypts a stock file; the method
and the tools are in this repository (`docs/key-recovery-r5.md`, `tools/zr_keysearch.py`,
`tools/zr_decrypt.py`). The recovered key file itself is **not** published: anyone with a
camera can re-derive it with the documented read, but distributing the key bytes is a
different act than describing the method. If you use this research, consider whether
Nikon should hear about the format weakness first.
