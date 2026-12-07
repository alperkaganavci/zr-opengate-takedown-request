# The live callers of the height getters (emulator TH15 to TH19)

Date: 2026-12-06, 02:30 to 03:00 UTC. Executor: ZCode. Offline work only: no camera command, no plan build, no firmware change.
Runs: `build/zr-qemu/runs/th15` to `th19` (run lists `runs/th15.runlist` to `runs/th19.runlist`). Read a receipt with `runs/eg-analysis/th15_summary.py RUN_ID`.

Question: which code asks for the hooked height in the running video live view? The static trace (`cc374-consumer-trace-20261206.md`) could not rank the readers.

## Result in one paragraph

The running stock video live view uses two paths. **Path B** builds the stream format record with the fallback getter (hook `cluster_c_fallback`, site `0x4125F418`): 74 or more calls per virtual second, all for stream type 10, from four callers. **Path A** calls the record function with the getter of hook `cluster_c_374`: 15 to 17 calls per virtual second, for 19 stream state objects, through one function that converts coordinates. `GetFormat` (`0x410A89E8`) has no hit in the live view.

## 1. Method and the tool fact

New option of the emulator tool: `--diag-points 0xVA=name[,0xVA=name ...]` in `tools/zr_video_record.py`. With `--stop-after liveview` and `--hold-after-liveview N`, the option arms read-only debugger points for the hold window. Each hit goes to `observer_hits` of the receipt with `x00` to `x03`, `x19`, `x20`, `lr` and the virtual time. Limit: 128 hits per point, 4000 hits in all. Helper `with_vm_paused(sess, action)` stops the VM for the insert and starts it again.

**Tool fact (3 runs).** A debugger point that goes into a RUNNING VM gets no answer from the gdb stub of this QEMU build: `gdb rsp timeout on 'Z1,...'`. TH15 (RAM plan, first point `0x410A89E8`), TH16 (stock, same point) and TH17 (stock, first point `0x410800B4`) all failed at the first insert. The address is not the cause, and the remap is not the cause. The points of the tool itself go in while the VM is stopped (before boot, or during a stop at a breakpoint). TH18 and TH19 used `with_vm_paused` and passed.

The hold window starts at the phase `liveview_streaming`. Rates below are per virtual second of the first 1.7 to 7 virtual seconds of the window. The flows are stock: no plan, no bundle, no hook active.

## 2. TH18: which paths run

| Point | Address | Hits | Rate per virtual s | Reading |
|---|---|---|---|---|
| `gf` = `GetFormat` entry | `0x410A89E8` | 0 | 0 | not in the live view |
| `d1` to `d8` = its 8 record call sites | `0x410A8CD0` ... | 0 | 0 | not in the live view |
| `h1` = call of the getter `0x4125F374` in `0x412553BC` | `0x4125558C` | 109 | 15.4 | path A |
| `h2` = its second call site | `0x4125564C` | 0 | 0 | |
| `f2` = call of the fallback getter in `0x41254FD0` | `0x41255088` | 128 (cap) | 74.4 or more | path B |
| `f1`, `f3` to `f5` = the other fallback call sites | `0x41254E5C`, `0x41255A5C`, `0x41255CC4`, `0x41256E70` | 0 | 0 | |
| `w2` = entry `0x41254084` | `0x41254084` | 109 | 15.4 | path A, 19 distinct `x0` |
| `w1`, `w3` to `w8`, `pe` | other wrappers, `0x4125DFC0` | 0 | 0 | |
| `pl` = entry of the plan function | `0x4125D8F0` | 128 (cap) | 180.7 or more | `x0` = 0 in all hits |

The tool's own single-hit points (armed at boot) record the FIRST hit only. First hits: the entry of the fallback getter `0x4125F3A0` at virtual 18.8 s (boot); the type 4 site of the plan function (`0x4125D980`, our hook site) at virtual 73.58 s (after the menu, before the video live view), caller = function `0x4125DB30`. **Correction of 04:43 UTC:** an earlier version of this line said that the plan site runs one time in the whole flow. That is wrong: the point stops after one hit. The hook counters show that the site runs continuously (TH11 r01: `plan` 1502 hits with a hold of 30 s; TH20 r02: `plan` 1293 hits).

## 3. TH19: the callers and the stream type

| Point | Entry of | Hits | Rate per virtual s | `lr` = call site in the caller | `x0` |
|---|---|---|---|---|---|
| `fd0` | `0x41254FD0` | 128 (cap) | 74.4 or more | `0x41255208` x45, `0x41084788` x38, `0x412B29F0` x23, `0x412546C8` x22 | type 10 in all 128 hits |
| `f51cc` | `0x412551CC` | 110 | 26.7 | `0x4106A664` x55, `0x41254578` x55 | 10 |
| `k37c` | `0x4125437C` | 70 | 17.0 | `0x41084788` (function `0x41084700`) | state object |
| `f84700` | `0x41084700` | 71 | 16.9 | `0x41085534` (function `0x41085078`, light method) | 33 distinct objects |
| `fb29c0` | `0x412B29C0` | 56 | 13.3 | `0x412AF37C` (function `0x412AEF40`, light method) | state `0xA03EC4A90` |
| `k6018` | `0x41256018` | 111 | 26.5 | `0x412B29F0` x56, `0x412546C8` x55 | state object |
| `f4518` | `0x41254518` | 55 | 13.2 | `0x4124B508` (function `0x4124B4C4`) | 19 distinct state objects |
| `c4b4c4` | `0x4124B4C4` | 55 | 13.2 | `0x41084DF0` (function `0x41084D80`) | state |
| `c55e60` | `0x41255E60` | 110 | 26.7 | `0x4106A664` (function `0x4106A5F8`) x55, `0x41254578` (function `0x41254518`) x55 | state object |
| `d9f0` | `0x4124D9F0` | 71 | 16.9 | `0x4124B2C8` (function `0x4124B288`) | state |

The call chains of path B:

```text
0x4106A5F8   -> 0x41255E60 -> 0x412551CC -> 0x41254FD0(type 10, flag 1)   x45 of the first 128
0x41085530 (function 0x41085078) -> 0x41084700 -> 0x4125437C  -> 0x41254FD0(type 10, flag 1)   x38
0x412AF378 (function 0x412AEF40) -> 0x412B29C0 -> 0x41256018  -> 0x41254FD0(type 10, flag 0)   x23
0x4124B4C4   -> 0x41254518 -> 0x41256018  -> 0x41254FD0(type 10, flag 0)   x22
                                 0x41254518 -> 0x41255E60 -> 0x412551CC    (second call of 0x41254518)
```

Path A:

```text
0x4124B2C4 (function 0x4124B288) -> 0x4124D9F0 -> 0x41254084(channel object, state, out point)
    -> 0x41254318 -> 0x412553BC -> getter 0x4125F374 (site 0x4125F398)
```

`0x41254084` works on 19 stream state objects: `x1` (the state) = `0xE2A648008 + k * 0x10000` and `x0` = state + `0x1AB8`, in the memory layout of the emulator.

## 4. What the two functions make

- `0x41254FD0(type, flag, state, out22)`: the same 22-byte record as `0x412553BC` (`{type, 0, pitch, w, h, w, h, x, y}`), with the fallback getter. It serves types 5 to 12, 17 and 19. `sub_4125437C` calls it with flag 1. `sub_41256018` calls it with flag 0 for types 6 to 11, and with flag 1 for types 5 and 12; for types 5 and 12 it then makes a type 3 record (12-bit packed, 1.5 bytes per pixel) with a second size from `0x4125F83C` and centering offsets.
- `0x41254084(object, state, out_point)`: reads two numbers at offsets `0x18` and `0x1C` of the object, scales them with the base size of the stream (`0x41251404`), adds the offsets of the record, and writes two numbers. It is a coordinate conversion that uses the stream geometry.

## Reading (not proved)

1. The per-frame consumers of the hooked height are the four callers of path B and the one caller of path A. A hook that changes the height changes 74 or more records and 15 conversions per second in the running live view.
2. Path A has the shape of the code that caused the lockup of the Z 8 patch (the AF area converted as 16:9). The Z 8 change log names that cause for a real-camera lockup.
3. The record of path B for types 5 and 12 is a 12-bit raw movie frame format. This is a candidate for the format that the raw encoder gets at the record start.

## Limits

- Stock flows. With a hook active the call tree can differ.
- The hit cap gives a lower bound for the rates of path B and the plan function.
- The first 1.7 to 7 virtual seconds of the hold only.
- The emulator has no model of the sensor, the image processor or the encoder (`limits` of the receipt). It feeds `synth_6064x4040.raw`, a full-height frame, in each mode. So it cannot show a sensor that gives 3402 rows only, and a diff of register writes between photo mode and video mode is not possible with these models.
- The plan function entry runs 180 or more times per second with `x0` = 0. The stream type (`w8`) is not in the record. The type 4 site does not run there.

## Not found

The ZR sites of the sensor driver class and of the front-end block. The Z 8 patch replaces `mov w9, #7` with class 2 (driver) and `0x7450` with `0x7490` (front-end block). A search for the same immediates and for `cmp w8, #4` followed by a small class number gave no ZR site: the candidates were struct field offsets and a table of text labels.

## Next

- Camera, with a new approval of the owner: record test R1 with plan `others` (trigger in the running live view, then a recording of 5 seconds). The clip shows whether the sensor gives the full 4032 rows in movie mode.
  - Done on 2026-12-06 (03:05 to 04:00 UTC, R1b and R2): the file is tall, but the frames are almost empty; with the tall plan the camera stops at the video start. See `record-test-nraw-file-20261206.md`.
- Emulator, optional: points at the MMIO write sites of the sensor driver, when that driver is found.
