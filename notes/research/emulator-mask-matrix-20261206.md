# Emulator TH20: which hook sites make the pixel source tall and which make the clip 3:2 (2026-12-06)

Date: 2026-12-06, 04:12 to 04:35 UTC. Executor: ZCode. Offline: one VM session, 7 runs, no camera command.
Run list `runs/th20.runlist`; receipts `build/zr-qemu/runs/th20/r01` to `r07` (local, gitignored).

Question: record test R1b gave a tall N-RAW file with empty frames. So some hooks change the file format, and other hooks must change the pixel source. Which hook sites do what? The hooks are active from the start of the video pipeline here (deferred chain: photo mode, selector, video menu, video live view, REC key, clip of 1.5 s), the line of LV1.

## Result in one paragraph

The three Cluster C sites make the pixel source tall. `plan` and `ce` do not: alone or together they change no size that the stream receiver and the RAW transport report. The 8 sites of `others` change only the format of the receiver. With `others` the receiver asks for 6060 x 4040 and the source stays at stock, and the emulator refuses the frames. That is the software picture of record test R1b.

## The 7 runs

| Run | Plan (mask) | Passed | Receiver fields | RAW transport | Encoder rejects | Hit counters at the end |
|---|---|---|---|---|---|---|
| r01 | stock (no plan) | yes | 6060 x 3410 | 6060 x 3410 | 0 | none |
| r02 | `only-plan` (0x20) | yes | 6060 x 3410 | 6060 x 3410 | 0 | `plan` 1293 |
| r03 | `only-ce` (0x40) | yes | 6060 x 3410 | 6060 x 3410 | 0 | `ce` 1914 |
| r04 | `plan,ce` (0x60) | yes | 6060 x 3410 | 6060 x 3410 | 0 | `plan` 1299, `ce` 1913 |
| r05 | `others` (0x1f91, the plan of R1b) | no: time-out at `app_video_stopped_callback` (180 s) | 6060 x 4040 | stock source | 4141 | `t5` 5, `inner` 5, `cap` 1 |
| r06 | `no-cc` (0x1ff1, the plan of R2-a) | no: the same time-out | 6060 x 4040 | stock source | 3685 | `t5` 5, `inner` 5, `plan` 333, `ce` 480, `cap` 1 |
| r07 | `all` (0x1fff) | no: a navigation stop in the menu ("Failed reaching Tab 1") | 6064 x 1140 | | none |

The fields come from `engine152c_stream_receiver_state` (`width_field`, `height_field`) and `video_raw_transport_state` of each receipt. In r05 and r06 the last job of the transport is 6064 x 1140, a small size, so "stock source" is a reading: the runs did not reach a tall source.

Reference: LV1 r01 (2026-12-05), all 13 sites from the start: pass, transport 6060 x 4040, 0 rejects, `cc` 1187. LV1 r02, the hooks enabled right before the REC key: fail, receiver 6060 x 4040, 3820 rejects.

## Reading

1. `plan` and `ce` change the buffer plan, not the size of the source. With them alone or together the software path passes. On the camera `plan,ce` alone stops the live view (case B, round 2), and with them the video start stops the camera (R2-a, R2-b).
2. `t5`, `inner`, `nrmt`, `crop`, `nctg`, `proxy_main` change the format of the receiver and of the file. With them alone the source stays at stock and the frames do not fit: 4141 rejects.
3. The three Cluster C sites are the only sites that make the source tall in the emulator. On the camera each of the two sites that run in the live view stops the camera in 1 s (case B).
4. So a tall recording with real pixels needs Cluster C for the source, `others` for the file, and probably `plan` and `ce` for the buffers. That is close to the set of all 13 sites, the set that stops the camera at the video start (R2-b).

## Limits

- The emulator has no model of the sensor, the image processor and the encoder. It accepts the tall source because its input is always a full-height frame.
- One run per plan. The stop of r07 is the navigation stop of the emulator menu. It came with stock and with hooks on 2026-12-05, so it is not a result of the hooks.
- The hit counters of r02 to r04 are large (about 1300 and 1900): the sites run through the whole flow, also in photo mode of the emulator.

## Next

- Camera, case A (trigger in photo mode, then the dial to video), one plan per round, each with a new approval: `only-plan`, `only-ce`, `cc`, `cc-plan-ce`. The rounds show which site stops the video start, and whether a smaller set than all 13 stays alive with a tall source.
