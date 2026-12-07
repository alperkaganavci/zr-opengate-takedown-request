# zr-opengate

Research toward a 3:2 open-gate movie mode on the **Nikon ZR** (firmware C 2.00), by
**RAM-only injection** over the camera's USB service mode. No firmware is ever flashed.

This repository documents the whole road: the USB service protocol, the memory-mapping
injector, the hook sites in the firmware, the emulator that models the video pipeline,
the camera rounds, the failure analysis that found the cause of the live-view freeze,
the package-format research with the key recovery method, and the recovery-mode research.

## Safety model (read this first)

- **Nothing is written to flash.** Every patch lives in RAM. The camera's firmware,
  settings and files are never modified on disk.
- **A power cycle clears everything.** Switch the camera off and on, and the camera is
  100 % stock again. If the power switch should ever hang while a patch is active, taking
  the battery out and putting it back does the same.
- The patch can make the camera **freeze while it is active** (a hung live view). That is
  the known failure mode of this research, it is recoverable as above, and it has never
  damaged the camera in this project.
- The injection rides the stock USB service interface (PTP/MTP). It needs the camera on
  a table with a cable, exactly like Nikon's own updater. Nothing runs without the
  operator pressing the shutter/mode controls.

This is the same class of work as the Sony homebrew and Magic Lantern communities:
research on hardware the community owns, RAM patches, no flashing.

## Status (2026-12-07)

| Item | State |
| --- | --- |
| USB service protocol (`F033` RAM writes, `F032` reads) | working, proven on hardware |
| RAM injector (page remap stub + MMU) | working, proven on hardware |
| 21 hook sites mapped and unit-tested (Unicorn) | done |
| Emulator: full video pipeline with the hooks | working (boots C 2.00, records clips) |
| 13 pipeline hooks on camera | **tall 3:2 live view achieved**, then a freeze |
| Cause of the freeze | **found**: the AF area is still converted with the 16:9 geometry; the focus rectangle leaves the coordinate range (matches the proven Z 8 patch fix, issue #57) |
| AF geometry fix (5 sites) | built, unit-tested, emulator-proven; camera test pending |
| Sensor-mode record swap (2 earlier designs) | **fails** on the camera (instant stop); abandoned |
| Package-key recovery (read-only, no flash) | working; the method and tools published, the key file withheld |
| Playback and remaining AF sites | mapped on the reference patches, not yet ported |

## Recovery research

The repository also contains the recovery research: what the service mode of a stock ZR
allows, which boot paths exist, and the evidence register for the update path. See
`docs/recovery/`, `docs/zr-service-mode-read-procedure.md` and `research_notes/`.

## Repository layout

```
tools/      host tools: USB session/sender, RAM injector, patch builder, emulator driver,
            thread-table reader, AF twin finder, package key search and decryptor
patches/    the ARM64 hook assembly (the cave code)
tests/      unit tests (Unicorn runs the real firmware code; no camera needed)
notes/      research notes and dated session logs (the working diary)
docs/       protocols, procedures, recovery research, the key recovery, the reference
            projects (REFERENCES.md), and how to start (GETTING-STARTED.md)
research_notes/  recovery boot-path research
```

Start with [`docs/GETTING-STARTED.md`](docs/GETTING-STARTED.md).

## What a contributor needs

- A Nikon ZR on firmware C 2.00 (other versions untested), a USB cable, a Mac (Apple
  Silicon) or Linux host.
- Python 3.12; the tools use `pyusb`, the tests use `capstone` and `unicorn`.
- You bring your own firmware package. This repository never distributes Nikon files,
  decrypted images or the key file.
- Every camera step is approval-gated by the tools; reads are commands too.

## Ground rules

1. Never flash the camera. This project never writes to flash.
2. Each camera command needs the operator's explicit approval (the tools gate every step
   behind an approval file; reads included).
3. Do not redistribute Nikon firmware, captures, decrypted payloads or the key file.
4. The reference patches we study (Fenestra, z63patch, NikonFirmwarePatch and the others
   in `docs/REFERENCES.md`) are cited as references; no code is copied from them.

## Legal note

The Nikon firmware is distributed under a license agreement that restricts reverse
engineering and modification. This project publishes research and host-side tools only;
it does not distribute any Nikon file. Everything documented here was done on the
author's own camera. This is not legal advice.

## Withheld on purpose

The recovered key **file** (48 bytes) is not published. The method that recovers it is
documented and the tools are here (`docs/key-recovery-r5.md`); anyone with a camera can
re-derive the key from that read. Distributing the key bytes is a different act than
describing the method, so the file stays out of Git.

## Limitations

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

## Credits

The community projects this research builds on are documented in
[`docs/REFERENCES.md`](docs/REFERENCES.md): WonderLantern (zr-qemu, Fenestra),
RdWing/z63patch, XinmiaoZhao/NikonFirmwarePatch, ArcaneLantern, nightglasses/z7ii-qemu,
Ran-ying/Z63, and Nikon's own GPL Linux sources. No code is copied from any of them.
