# Record test with plan `others`: the N-RAW file is tall, but the frames are almost empty (R1b, 2026-12-06)

Date: 2026-12-06, 03:05 to 03:49 UTC. Executor: ZCode. The owner was at the camera.
Approval of the owner: `approve the record test` (about 03:05 UTC). Plan `others` (`338c0bbd...`, mask `0x1f91`: `t5` plus the 7 recording hooks `inner`, `cd`, `nrmt`, `crop`, `nctg`, `proxy_main`, `cap`). All work is RAM only.
Session folders: `runs/usb/session-20261206-0316`, `-0326`, `-0327`, `-0328-read`, `-0332-read` (gitignored). The timeline is in the session note `notes/sessions/2026-12-06-hook-bisect-camera.md`.

Question: does the sensor give the full 4032 rows in movie mode? Plan: the hooks ask for the full height in a recording, and the clip shows the result.

## Result in one paragraph

The camera recorded with the hooks active and stayed alive. The N-RAW file is **6060 x 4040** (stock: 6060 x 3410). But the frames of that file hold almost no data: 81 to 97 % of the bytes of each frame are filler (stock: 10 %). So the format hooks made the file tall, and the pixels did not follow. The proxy files are 1920 x 1080 for both clips, so the playback in the camera shows a 16:9 picture.

## 1. What happened on the camera

| Time (UTC) | Event |
|---|---|
| 03:27:09 to 03:27:11 | `trigger`: pass, in the running video live view (N-RAW 6K 25p) |
| 03:27:13 | `counters:ri0`: `t5` 6, all other sites 0, mask `0x1f91` |
| 03:28:07 | The camera is gone from USB: the owner unplugged the cable |
| about 03:28:10 to 03:28:28 | The owner recorded with the cable out: "no errors, no freezes" |
| before 03:28:30 | The owner plugged the cable in again |
| 03:28:58 | `counters:ri1`: `t5` 17, `inner` 213, `nrmt` 205, `crop` 205, `nctg` 1, `proxy_main` 1; `cc`, `plan`, `ce`, `cd`, `cap` 0 |
| 03:29:03 and 03:29:09 | `threads:ri1`, `threads:rilate`: pass. 513 threads, 2,252 reads. The state counts equal the stock video table within one thread |
| 03:29:04 and 03:32:45 | `counters:ri2`: `t5` 29; `counters:ri3`: `t5` 47. The other counters did not move |

The clip has 195 frames. So `inner`, `nrmt` and `crop` ran about one time for each frame, and `nctg` and `proxy_main` ran one time at the start of the recording. These 625 hook calls did not stop the camera.

**Camera fact.** With the USB cable in, the camera did not see the SD card and did not record (the owner, 03:21 UTC, USB setting "upload priority"). The owner took the card out and put it in again: no change. A change of the setting to "shooting priority" did not help (about 03:33 UTC). With the cable out, the card worked at once. The cause is not known: the cable, the USB mode, or the service mode of our tool. Nobody made the control without our tool.

So a record test has 5 parts: inject with the cable in, cable out, record, cable in, read. The counters keep their values in RAM, so the read after the recording gives the hits of the recording.

## 2. The files

The owner copied two clips to `captures/clips-r1/` (gitignored, local). The stock clip came from a power cycle without a plan (about 03:37 UTC).

| File | Clip | Video stream | Frames | Duration | Bytes per frame | Bit per pixel | Filler per frame (min / median / max) |
|---|---|---|---|---|---|---|---|
| `A030_C011_1206D4.NEV` | R1b, hooks active | NRAW 6060 x 4040, 25p | 195 | 7.80 s | 4,591,616 | 1.5004 | 80.9 / 88.5 / 96.9 % |
| `A030_C012_1206T6.NEV` | stock | NRAW 6060 x 3410, 25p | 174 | 6.96 s | 3,875,840 | 1.5005 | 10.2 / 10.4 / 10.8 % |
| `A030_C011_1206D4.MP4` | R1b, proxy | H.264 1920 x 1080, 25p | 195 | 7.80 s | | | |
| `A030_C012_1206T6.MP4` | stock, proxy | H.264 1920 x 1080, 25p | 174 | 6.96 s | | | |

Method. `ffprobe` gives the stream size, the frame count and the duration. `runs/eg-analysis/nraw_scan.py FILE ...` reads the sample table of the `.NEV` file (ISO-BMFF, brand `niko`, one sample per frame) and counts, for each frame, the bytes `0x00` and `0xFF`. "Filler" is their part of the frame.

More numbers of the frames (64 KiB pieces of frames 0, 1, 60, 100, 150 and the last frame):

| Clip | Entropy | Distinct byte values | Filler byte |
|---|---|---|---|
| R1b, hooks active | 0.3 to 1.4 bit per byte | 44 to 215 | `0x00` or `0xFF`, in every 64 KiB block of the frame about the same part |
| stock | 7.4 to 7.6 bit per byte | 256 | about 9 % `0x00`, 1.5 % `0xFF` |

Both files have the Nikon metadata atom `NCDT` in `moov` (`NCHD`, `NCTG`, `NCTH`, `NCVW`, `NCM1`, `NCM2`, `NCDB`). I did not decode it. The proxy frames 100 of both clips show the same room as a normal 16:9 picture.

The creation times in the files are 03:29:08 UTC (R1b) and 03:37:31 UTC (stock). These times come from the clock of the camera. The Mac clock gave the end of the R1b recording before 03:28:30 UTC. So the clock of the camera is 40 seconds or more ahead of the Mac.

## 3. Reading

1. The 7 recording hooks change the format of the file, and they are harmless: 195 frames, no stop.
2. The pixels did not follow the format. The N-RAW encoder writes a fixed budget of 1.5 bit per pixel of the tall format. A real picture uses that budget (stock frames are dense). The tall frames use only 3 to 19 % of it. So the input of the encoder was near-empty, or it had a different geometry and the encoder dropped it. I cannot decode N-RAW, so I cannot say which of the two it is.
3. The hooks `plan` and `ce` were off in this test. The pixel pipeline (plan 6064 x 3432) stayed at the stock size. So this result says: a tall file format without a tall pipeline gives an empty file. It does not say if the sensor can give the full height in movie mode.
4. The proxy encoder did not follow: the proxies are 1920 x 1080, although `proxy_main` and `nctg` ran.
5. The playback in the camera shows the proxy. That is why the owner saw `wide`.

## Limits

- I cannot decode N-RAW. "Almost empty" comes from byte statistics against one stock clip of the same scene.
- One clip for each case. The owner held the camera by hand.
- The card problem with the cable in has no control without our tool.

## Next

- Case A record rounds R2 (approval `approve the case a record rounds`, 03:50 to 04:00 UTC): the hooks are active from the start of the video pipeline. Result in the session note: a freeze at the change to video, with and without the three Cluster C sites. No recording was possible.
- Static: find the piece that gives the N-RAW encoder its frames, and the piece that stops at a taller plan.
