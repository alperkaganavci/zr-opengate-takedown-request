# 2026-12-05: emulator test of a late hook enable, and the removal of GSD

Session note. Executor: ZCode. Camera contact: none (offline work only).

The emulator has no model of the sensor, the image processor, or the encoder. A pass proves the software path only.

## What the owner asked

1. After the camera session of 2026-12-05 (the test froze the camera at the switch to video mode, a power off cleared the plan): "I turned off and turned on the camera by pulling out the battery and everything is working. What is next". Then "go" for the offline analysis of the 4 hooks and of the state that marks a recording.
2. "run the emulator": run the prepared emulator session.
3. "Can we also get rid of GSD overall from this repo? Read all the md files and merge them to normal md notes within the repo, remove .gsd workflows completely from this project save everything it had to normal way. Because we will not be using GSD any longer"

## Part 1: analysis of the freeze (offline)

Full text: `docs/liveview-freeze-analysis-20261205.md`.

- The 4 hooks that ran on the camera (`t5`, `cc`, `plan`, `ce`) are value sites in 7 small functions. These functions give a width and a height to many callers. No argument says "live view" or "recording".
- The static call graph can not separate the live view from the recording. The record-start code reaches these functions through function pointers.
- The firmware has a state word for a video recording: `0xA02830F88` (0 idle, 5 start requested, 6 recording, 7 stop requested).
- Correction of an earlier statement: the stops of the emulator in the menu navigation are not evidence for the freeze. A run with stock values (`ia5c/r03`) stopped in the same way.
- 3 candidate designs: L (latch on the state word), D (consistent change of the size tables), F (read the task table of the frozen camera).

## Part 2: emulator sessions LV1 and LV2

Tool: `tools/zr_video_record.py` with the new options `--late-enable-hooks` and `--late-enable-at {menu_configured,liveview_streaming}`. Each phase snapshot holds the hook counters (`og_ctrl`). 7 unit tests for these parts.

| Run | Hooks active from | Result |
|---|---|---|
| `lv1/r01` | the start | Pass. 3:2 clip. |
| `lv1/r02` | right before the REC key | Fail. The stopped callback did not come in 180 s. |
| `lv2/r01` | the end of the menu | No result. The menu did not open after the selector turn. |
| `lv2/r02` | right before the REC key | Fail. Same as `lv1/r02`. |

Results:

1. In the passing run, the movie live view calls `cc` 22 times, `plan` 22 times and `ce` 35 times at its start. `nrmt` and `crop` run from the REC key on.
2. Design L fails in the emulator: 2 of 2 runs. With a late enable, the receiver of the encoder gets the 3:2 size (6060 x 4040). The source given to the raw transport keeps the stock 16:9 size (6064 x 3432). The 2 parts do not agree, and the recording does not stop.
3. Inference: the sensor scan size for a recording is fixed when the movie live view starts. So the hooks must be active when the live view starts. That is the state that froze the camera.
4. The test of the boundary (hooks active from the end of the menu) has no result. One run stopped in the navigation. The cause of the navigation stops is not confirmed.

## Part 3: removal of GSD

The repository uses no workflow framework now.

- **New folder `notes/`.** The content of `.planning/` is there as plain Markdown: `project-brief.md`, `requirements.md`, `roadmap.md`, `project-log.md`, `research/` (5 notes), the notes of phase 1 and phase 2 (16 notes), and one note for each of the 29 earlier blocks of work in `sessions/`. Start with `notes/README.md`.
- **No text lost.** The body of each old file is in its note without changes. A line-by-line check of all old files found one gap (the metadata block of the old state file, 35 lines). That block is now at the end of `project-log.md`. The YAML metadata of each file is at the end of its note.
- **Not kept:** the settings files of GSD itself (`config.json`, `state.json`, `milestone.lock`) and its research cache. They are in the git history under `.planning/`.
- **Deleted:** `.planning/` (from git and from disk), `.agents/`, `.gsd/`, and the GSD parts of `.zcode/` (agents, commands, skills, scripts, `gsd-core`, 2 manifests, the profile, the staging folder). `.zcode/journal.md` and `.zcode/plans/` stay. They are not GSD.
- **References repaired:** 15 tracked files pointed to `.planning/` paths. They point to `notes/` now. 3 old handoff documents for Antigravity have a note at the top and corrected paths.
- **Rules updated:** `AGENTS.md` has a section "Project notes" (one session note for each block of work). `GEMINI.md` is rewritten without the GSD workflow text. The memory card `gsd-milestone-v1.md` is now `milestone-v1.md`. The handoff note has the current state.
- **Tool settings:** `.gitignore` and `pyproject.toml` no longer list the GSD folders. `tools/zr_capture_assemble.py` takes `notes/` as a tracked directory.
- **Not touched:** GSD definitions for Antigravity at user level of the Mac (`~/.gemini/antigravity/mcp/gsd`, `~/.gemini/antigravity-cli/mcp/gsd`). They are outside the repository. The owner decides about them.

Checks: test suite 309 passed, `tools/ip_guard.py` without a violation, `git diff --check` clean.

## What is open

1. The owner decides the next design. Proposed: design F first. Step 1 is offline: a read mode for the task table in `tools/zr_usb_live.py`, built and tested. Step 2 is one camera session with the same plan: switch to video mode, expected freeze, read of the task table, power off and on. Each stage needs a new approval of the owner. Then design D with the result of F.
2. Optional, emulator: find the code that sets the source size at a record start.
3. Optional, emulator: repeat the boundary run on a Mac without other heavy jobs.
4. The owner decides about the GSD definitions of Antigravity at user level.
5. The local commits are not pushed. The owner did not ask for a push.
