<div align="center">

# 🎬 zr-opengate

### 3:2 open-gate video research for the Nikon ZR — by RAM injection, never flashing

![target](https://img.shields.io/badge/camera-Nikon%20ZR-blue)
![firmware](https://img.shields.io/badge/firmware-C%202.00-blueviolet)
![safety](https://img.shields.io/badge/RAM--only-never%20flashes-success)
![status](https://img.shields.io/badge/status-research-orange)
![docs](https://img.shields.io/badge/start%20here-GETTING--STARTED.md-2ea44f)

**Tall 3:2 live view achieved on hardware · freeze cause found · the fix awaits one camera test**

[Getting started](docs/GETTING-STARTED.md) · [Status](#-status) · [How it works](#-how-it-works) · [References](docs/REFERENCES.md) · [Legal note](#-legal-note)

</div>

---

Research toward a **3:2 open-gate movie mode** on the Nikon ZR (firmware C 2.00) using
**RAM-only injection** over the camera's stock USB service mode. This repository documents
the whole road: the USB service protocol, the memory-mapping injector, the hook sites in
the firmware, the emulator that models the video pipeline, the camera rounds, the failure
analysis that found the cause of the live-view freeze, the package-format research with
the key recovery method, and the recovery-mode research.

> ### ⚠️ Read this first — the safety model
>
> - 🔒 **Nothing is written to flash.** Every patch lives in RAM. Firmware, settings and
>   files on the camera are never modified on disk.
> - ♻️ **A power cycle clears everything.** Switch off and on → 100 % stock again.
>   If the power switch ever hangs while a patch is active, battery out and back in
>   does the same.
> - 🧊 The patch can **freeze the live view while active** — the known failure mode of
>   this research, always recoverable as above, never damaging the camera.
> - 🖥️ The injection rides the stock USB service interface (PTP/MTP), the same channel
>   Nikon's own updater uses. Nothing happens without the operator at the camera.

This is the same class of work as the Sony homebrew and Magic Lantern communities:
research on hardware the community owns, RAM patches, no flashing.

## 📊 Status (2026-12-07)

| ✅ / 🧪 / ❌ | Item | State |
| :---: | --- | --- |
| ✅ | USB service protocol (`F033` RAM writes, `F032` reads) | working, proven on hardware |
| ✅ | RAM injector (page remap stub + MMU) | working, proven on hardware |
| ✅ | 21 hook sites mapped and unit-tested | Unicorn runs the real firmware code |
| ✅ | Emulator: full video pipeline with the hooks | boots C 2.00, records clips |
| 🧪 | 13 pipeline hooks on camera | **tall 3:2 live view achieved**, then a freeze |
| 🔍 | **Cause of the freeze** | **found**: the AF area is still converted with the 16:9 geometry, so the focus rectangle leaves the coordinate range — the exact failure the proven Z 8 patch fixed (their issue #57) |
| 🧪 | AF geometry fix (5 sites) | built, unit-tested, emulator-proven; **camera test pending** |
| ❌ | Sensor-mode record swap (2 earlier designs) | fails on the camera (instant stop); abandoned |
| ✅ | Package-key recovery (read-only, no flash) | working; method and tools published, the key file withheld |
| 🗺️ | Playback + remaining AF sites | mapped on the reference patches, not yet ported |

## 🧭 Getting started

**Three tracks**, no camera required for the first one:

| Track | You need | You get |
| --- | --- | --- |
| **A. Code & tests** | Python 3.12 | the patch builder, Unicorn tests on real firmware code, the twin finder |
| **B. Camera rounds** | a ZR on C 2.00 + the key | service-mode reads/writes, live experiments |
| **C. Emulator** | a Linux host | the full video pipeline with patch plans, zero camera risk |

Everything else — the rules, the first two steps (get the package, get the key), the
reading order and the open tasks — is in **[docs/GETTING-STARTED.md](docs/GETTING-STARTED.md)**.

## 🔬 How it works

```text
Nikon ZR (USB, stock service mode)
   │  F033: RAM writes through a page-remap stub (MMU)
   ▼
21 hook sites in the firmware (a code cave + gate word)
   │  plan · clusters · size · AF geometry · file words
   ▼
the sensor already scans the full height in movie mode
   │  the window words only decide which rows are "the image"
   ▼
6048 × 4032 open gate — the AF must follow in 3:2 (the fix)
```

The emulator (`tools/zr_video_record.py` on the [zr-qemu](https://github.com/WonderLantern/zr-qemu)
fork) boots C 2.00 and records clips with the patch plans active — the pre-camera test
bench. It has a stock sensor input and no lens data, so the camera decides the rest.

## 📁 Repository layout

```
tools/            USB session/sender · RAM injector · patch builder · emulator driver ·
                  thread-table reader · AF twin finder · package key search and decryptor
patches/          the ARM64 hook assembly (the code cave)
tests/            unit tests (Unicorn executes real firmware code; no camera needed)
notes/            research notes and dated session logs (the working diary)
docs/             protocols · procedures · recovery research · key recovery ·
                  REFERENCES.md (the community projects) · GETTING-STARTED.md
research_notes/   recovery boot-path research
```

## 🚧 Limitations

**One AI agent did this work.** The whole repository — the tools, the analysis, the
camera procedures, the notes — was produced with a single assistant: **GLM 5.4** running
in the ZCode agent harness.

- Early planning phases used a Gemini-based coding agent (Google Antigravity). Once the
  work moved to firmware reverse engineering, memory injection and key recovery, that
  agent stopped being usable for these steps.
- Claude was not usable for this work either. ChatGPT was not tried.
- The cause is the task itself. Reverse engineering camera firmware sits in a zone that
  most commercial assistant policies decline (license restrictions, dual-use concerns).
  Expect the same friction if you repeat this work with other assistants.
- Practical consequence: progress ran at the speed of one model and one operator. The
  heavy lifting that does not depend on an assistant — Ghidra, Unicorn, capstone, the
  QEMU emulator — is all open and local, and it is where most of the certainty in this
  repository comes from.

## 🙏 Credits

This research stands on the community's shoulders — every project and what it taught us
is in **[docs/REFERENCES.md](docs/REFERENCES.md)**:

[WonderLantern](https://github.com/WonderLantern) (zr-qemu · Fenestra) ·
[RdWing/z63patch](https://github.com/RdWing/z63patch) ·
[XinmiaoZhao/NikonFirmwarePatch](https://github.com/XinmiaoZhao/NikonFirmwarePatch) ·
[ArcaneLantern](https://github.com/ArcaneLantern) ·
[nightglasses/z7ii-qemu](https://github.com/nightglasses/z7ii-qemu) ·
[Ran-ying/Z63](https://github.com/Ran-ying/Z63) · Nikon's own GPL Linux sources ·
and the CHDK / Magic Lantern tradition. No code is copied from any of them.

## ⚖️ Legal note

The Nikon firmware is distributed under a license agreement that restricts reverse
engineering and modification. This project publishes research and host-side tools only;
it does not distribute any Nikon file. Everything documented here was done on the
author's own camera. This is not legal advice.

## 🔒 Withheld on purpose

The recovered key **file** (48 bytes) is not published. The method that recovers it is
documented and the tools are here ([`docs/key-recovery-r5.md`](docs/key-recovery-r5.md));
anyone with a camera can re-derive the key from that read. Distributing the key bytes is
a different act than describing the method, so the file stays out of Git.
