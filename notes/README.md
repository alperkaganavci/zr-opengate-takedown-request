# Notes

Plain Markdown notes of the Nikon ZR open-gate project. This folder replaces the planning folder of GSD (`.planning/`). GSD was removed from the repository on 2026-12-05. The project uses no workflow framework now.

## Where to start

| You want | Read |
|---|---|
| The current state and the next steps | `.claude/memory/handoff.md` (the newest item is on top), then `.claude/memory/MEMORY.md` |
| The rules for every agent | `AGENTS.md` at the repository root |
| What was done, in order, with the directions and decisions of the owner | `project-log.md`, then the notes in `sessions/` |
| What the project must do | `requirements.md` |
| The first plan and its phases | `roadmap.md`, `phase-01-host-lab-readiness/`, `phase-02-linux-emulator-host/` |
| Technical research of 2026-11-27 | `research/` |
| Engineering documents | `docs/` |

## How to keep the notes

1. When a block of work ends, write one session note in `sessions/`. Name it `YYYY-MM-DD-topic.md`. Write what the owner asked, what was done, the results, and what is open.
2. Update `.claude/memory/handoff.md` and the fact cards in `.claude/memory/`.
3. Update `requirements.md` by hand when a requirement changes.
4. Do not create a state file. The handoff note holds the state.

## Status on 2026-12-05

- **Goal.** 6K 3:2 open-gate movie mode on the Nikon ZR of the owner (firmware C 2.00). The change goes into the RAM of the camera over the USB service write command `F033`. Nobody flashes the camera.
- **Done.** The package key is recovered with reads only. The packages 1.10, 1.11 and 2.00 are decrypted locally. The emulator (`zr-qemu` in the Linux VM `zr-noble`) boots C 2.00 and records clips. The RAM injector plan schema 2 (SHA-256 `16fe19a8...017`) and the sender tool are built.
- **Camera session of 2026-12-05.** Each stage passed with the approval of the owner: `F033` works, the plan went in, the hooks were live. The test froze the camera at the switch to video mode. A power off cleared the plan. The camera works as stock. See `docs/camera-step3-ram-injector.md`, section 8.
- **Open problem.** The hooks change the sizes also for the live view. The live view of the real camera can not work with that. Analysis: `docs/liveview-freeze-analysis-20261205.md`.
- **Emulator test of the same day.** Hooks that give 3:2 values only from the REC key break a recording (2 of 2 runs). The hooks must be active when the movie live view starts. That is the state that froze the camera. So the latch idea (design L) is out. Two designs stay: D (consistent 3:2 for each reader) and F (read the task tables of the frozen camera to find the part that fails).
- **Next step.** The stock read in video mode (2026-12-05) shows the difference to the frozen state: 16 contexts, and one state machine of the video part sits one level higher at the freeze than in healthy video mode. Next: design D offline. Details: `docs/camera-step3-ram-injector.md`, sections 9.9 and 9.10. See `sessions/2026-12-05-task-table-read-mode.md`.
- **First plan.** The plan of 2026-11-27 had 6 phases. Phase 1 and phase 2 are complete. The project then took a different route (reads, key, decryption, RAM-only injection), so phases 3 to 6 of that plan are not the plan of today. Their text stays in `roadmap.md` as written on 2026-11-27.

## Structure and origin

The text of each note is the original text. Only the paths in the table below changed where a link had to work. A path that starts with `.planning/` inside a note is the old path.

| Now | Before (GSD) | Content |
|---|---|---|
| `project-brief.md` | `.planning/PROJECT.md` | What the project is, key decisions |
| `requirements.md` | `.planning/REQUIREMENTS.md` | 19 requirements of the first plan |
| `roadmap.md` | `.planning/ROADMAP.md` | 6 phases of the first plan |
| `project-log.md` | `.planning/STATE.md` | History with the directions and decisions of the owner, quick task table |
| `research/*.md` | `.planning/research/*.md` | Research of 2026-11-27: summary, architecture, features, pitfalls, stack |
| `phase-01-*/NN-MM.md` | `NN-MM-PLAN.md` and `NN-MM-SUMMARY.md` | Part 1 is the plan, part 2 is the summary |
| `phase-01-*/NN-CONTEXT.md` and the 3 other files | same names | Context, patterns, research, validation of the phase |
| `sessions/YYYY-MM-DD-*.md` | `.planning/quick/<name>/PLAN.md` and `SUMMARY.md` | Part 1 is the task, part 2 is the result |

The YAML metadata of each GSD file is at the end of its note, under "Original metadata". The files that GSD used for its own state (`config.json`, `state.json`, `milestone.lock`, the research cache) were not kept. The original files are in the git history under `.planning/` up to the commit before the removal.

| Old path | New path |
|---|---|
| `.planning/PROJECT.md` | `notes/project-brief.md` |
| `.planning/REQUIREMENTS.md` | `notes/requirements.md` |
| `.planning/ROADMAP.md` | `notes/roadmap.md` |
| `.planning/STATE.md` | `notes/project-log.md` |
| `.planning/research/` | `notes/research/` |
| `.planning/phases/01-*/` | `notes/phase-01-host-lab-readiness/` |
| `.planning/phases/02-*/` | `notes/phase-02-linux-emulator-host/` |
| `.planning/quick/<date>-<name>/` | `notes/sessions/<date with dashes>-<name>.md` |

## What was removed with GSD

- `.planning/` (content moved here).
- `.agents/`: the GSD framework for Antigravity (agents, hooks, skills, settings). It was not in git.
- `.zcode/agents/`, `.zcode/commands/`, `.zcode/skills/`, `.zcode/scripts/`, `.zcode/gsd-core/` and the GSD manifests: the GSD install for ZCode. They were not in git. `.zcode/journal.md` and `.zcode/plans/` are not GSD and stay.
- `.gsd/`: state files of GSD.
- The GSD workflow text in `GEMINI.md`.
