# Public sources on Nikon open-gate patches (subagent report of 2026-12-06, 01:33 UTC)

Executor: a read-only web research subagent (ZCode dispatched it on the word of the owner). Public pages only. ZCode did not open the pages a second time. Each item is "stated by the source" unless it is marked as an inference.

## Projects

- `XinmiaoZhao/NikonFirmwarePatch`, Nikon Z 8, firmware C 3.11 only, GPL-3.0: https://github.com/XinmiaoZhao/NikonFirmwarePatch. The package `z8opengate` is in it. The account name `NikonFirmwarePatch` alone gives a 404 page.
- `RdWing/z63patch`, Nikon Z 6III, firmware C 2.01, AGPL-3.0, "Emulator-only, DO_NOT_FLASH": https://github.com/RdWing/z63patch. The open-gate code is in groups: https://github.com/RdWing/z63patch/tree/main/native/arm_time/groups.
- `WonderLantern/z63-qemu` (Z 6III, 57 patches on QEMU 10.2.4): https://github.com/WonderLantern/z63-qemu. `WonderLantern/zr-qemu` (ZR C 1.11, GPL-2.0): https://github.com/WonderLantern/zr-qemu.
- Zf, Z 6, Z 5, Z 50: no open-gate patch project found.

## How the patches work

- Z 8: `sites.py` has 42 `SITES`, 5 `NAV_SITES` and 19 `EXTRA` (66 branch hooks). `fix_sites.py` adds 7. `patcher.py` adds 3 bound and counter fixes, 4 session-end restores, a 42-record rate table and 28 open-gate tier half-rows. One patch grows a movie output pool slot from `0x151800` to `0x18D800` bytes. Modes: 8256x5504 3:2 at 30p, 25p and 24p only. 4128x2752 at 120p to 24p. N-RAW only: ProRes and H.265 stay 16:9. https://github.com/XinmiaoZhao/NikonFirmwarePatch/blob/main/docs/opengate-nraw.md
- Z 6III: the all-features build installs 273 records. Open gate is group 10 of 11, with 231 relocations, 2 assets and 1 derived asset. 7 shared site files: `lv_display`, `nctg_class`, `nraw_budget`, `nraw_copy`, `pb_preview` (17 call sites), `prores_copy`, `video_refresh`. Open gate is limited to 30p, 25p and 24p. 50p and 60p are "not built yet". Sizes 6048x4032 and 4032x2688. R3D NE is "under investigation" (README).
- Failure modes: Z 8 v0.5.0 had a 4.1K 3:2 live view freeze. v0.5.1 fixed it. One Z 8 user bricked a body: https://www.kieranhayesphotography.com/nikon-z8-firmware-hack. z63patch: "if a patched firmware fails to start on a real camera, there is no known way to recover it".

## Minimum requirements

No source gives a checklist. Inference from the site lists: both projects patch more than the geometry. Rate and budget tables, a buffer pool slot, proxy height and SPS, display and live view placement, playback, AF geometry, menu rows and a writer-close hook ship together.

## Nikon ZR

Nikon USA: firmware 2.00 shipped on 2026-11-24 (Log3G10 in H.265). Nikon "is also developing new firmware" with "open gate recording" and desqueeze display "in 2027": https://www.nikonusa.com/press-room/da-zr-firmware-2-0

## Pipeline

"MVD", "liveview engine" and "Expedior": not found in a public source. "NRMT" is a hook name in `z8opengate/sites.py`. zr-qemu documents the ZR pipeline: EXPEED 7, three A53 RTOS cores and one Linux core, STM32F4 body MCU, Wave5 encoder, AVC proxy stream, NeuPro NPU.

## The 5 most useful facts for this project

1. Complete patches are much larger than 13 hooks.
2. The Z 8 patch grows a movie output pool slot (`0x151800` to `0x18D800`). A freeze with a taller readout can be a problem of a buffer size.
3. Both projects ship open gate at 30p and below only.
4. The Z 8 v0.5.1 delta shows which site type fixed a live view freeze: the 3:2 conversion of the AF area.
5. The file type of the owner's camera is R3D NE. The Z 6III patch marks R3D NE with open gate as "under investigation".
