# Getting started with zr-opengate

This page is for a new contributor. It says what you need, what is safe to do, and which
order to read the repository in. Read the README first, then this page, then the ground
rules — the rules are what keeps your camera safe.

## 0. The rules (short version)

1. Never flash the camera. Nothing in this project writes to flash.
2. Every camera command is gated behind an approval file that a human writes. Reads are
   commands too. Never bypass the gate.
3. A power cycle always returns the camera to stock. If a switch-off ever hangs, battery
   out and back in does the same.
4. Keep firmware files, captures, decrypted payloads and key files out of Git (the
   `.gitignore` already lists them).

## 1. What you need

- A **Nikon ZR** on firmware **C 2.00** for camera work (other versions are untested).
- A USB-C data cable and a Mac (Apple Silicon) or Linux host.
- Python 3.12 (`python3 -m venv .venv`). The host tools use `pyusb`; the tests use
  `capstone` and `unicorn`; decryption uses `cryptography`.
- Your own copy of the firmware package. **Never distributed here**: download the C 2.00
  package from the [Nikon Download Center](https://downloadcenter.nikonimglib.com/en/download/fw/611.html)
  (the page requires accepting Nikon's license agreement) and put the file in
  `firmware/` (gitignored).
- For the emulator track: a Linux host or VM (the repository carries `lima/zr-noble.yaml`,
  an Apple Virtualization VM definition used to build zr-qemu firmware-free).

## 2. The first decision: which track?

| Track | You need | You get |
| --- | --- | --- |
| **A. Code and tests** (no camera) | Python, a decrypted firmware image | the patch builder, the hook tests (Unicorn runs real firmware code), the twin finder |
| **B. Camera rounds** | a ZR on C 2.00 + the key | service-mode reads/writes, live experiments |
| **C. Emulator** | a Linux host and time to build | the full video pipeline with patch plans, no camera risk |

Every track starts with the same two steps: get the package, get the key.

### Step 1: get the firmware package

Download `ZR__0200.bin` from Nikon (link above), verify it, place it in `firmware/`.
Do not redistribute it.

### Step 2: get the package key

The package body is AES-256-CTR. The key lives only inside the camera and appears in its
shared memory while the camera decrypts a stock file (open Setup → Firmware Version with
the file on the card — no update is selected, nothing is written). The full procedure,
the tools and the verification steps are in [`docs/key-recovery-r5.md`](key-recovery-r5.md):
the read uses the service-mode memory read (`0xF032`), the search tool
(`tools/zr_keysearch.py`) finds the 48-byte key material in the dump, and
`tools/zr_decrypt.py` decrypts the package with every CRC check. The key file stays
local (`.gitignore`). This step needs a camera once; after that the decrypted parts are
local only.

## 3. Track A: code and tests

```
python3 -m venv .venv
.venv/bin/python -m pip install pyusb capstone unicorn cryptography
.venv/bin/python -I -m unittest discover -s tests
```

Start reading here:

1. `notes/README.md` — the map of the research notes.
2. `notes/research/design-p-af-geometry-20261206.md` — the AF module and the 5 AF hook
   sites (the current best candidate for the freeze fix).
3. `tools/zr_opengate_patch.py` — the 21 hook sites, the cave assembly build, the record
   patch builder. Every hook is unit-tested in Unicorn against the real firmware code.
4. `patches/c200_opengate/og_hooks.S` — the ARM64 cave code.
5. `tools/zr_twin_finder.py` — matches instruction sites between the Z6III and ZR images
   (the two share most of the code).

Good first tasks are listed in the README status table: porting the remaining AF sites
(grid, zoom, display, lit points), the playback records, and widening the injector's
remap table (it holds 15 page pairs; the current design uses 14).

## 4. Track B: camera rounds

Read `.claude`-free versions of the procedure in `docs/zr-service-mode-read-procedure.md`
and the session logs under `notes/sessions/` — each log is a real round with its results.

The camera procedure in one breath:

1. Camera on, in **photo mode**, started fully; USB cable to the host; close Photos/
   Image Capture if they open.
2. The session tool claims the USB interface and waits. Nothing is sent yet.
3. Each step (write the plan → trigger → read counters) is released one at a time by an
   approval file with an exact phrase. The tool prints what it sent.
4. Case A (the safe shape): inject in photo mode, unplug, turn the mode dial to video,
   observe. A power cycle clears the patch.
5. Read counters/threads back over the service mode (reads are approval-gated too).

The current open camera question is whether the plan `p-old13-af` (the 13 pipeline
sites + the 5 AF-geometry sites, mask `0x1F1FFF`) gives a stable tall 3:2 live view —
the Z 8 patch needed exactly this class of AF fix to stop its live-view freeze.

## 5. Track C: emulator

The emulator is the [WonderLantern/zr-qemu](https://github.com/WonderLantern/zr-qemu)
fork (see `docs/REFERENCES.md`). Our VM definition builds it firmware-free on Apple
Silicon (`lima/zr-noble.yaml`). With a decrypted `MAIN` it boots C 2.00, streams the
live view and records clips with the patch plans active (`tools/zr_video_record.py`).
The emulator has a stock sensor input and no lens data, so it proves the software paths
but not the sensor behavior — the camera decides that.

## 6. Reading order (the short path to competence)

1. `README.md` (safety model + status)
2. this page
3. `docs/REFERENCES.md` (what the community already knew)
4. `notes/research/SUMMARY.md` and `notes/research/ARCHITECTURE.md` (the system view)
5. the newest session logs (what actually happened on hardware)
6. `tools/zr_opengate_patch.py` (the patch model, with tests as executable docs)

## 7. If something goes wrong

The camera freezes: wait for the self power-off, power cycle (or battery out/in). The
patch is gone. Then read the newest session log for the closest known case, and open an
issue with what you saw. Never flash to "fix" anything.
