# 2026-11-29-service-dispatcher: Offline Option C: service dispatcher, data container, and 192-command classification

> Converted to a normal note on 2026-12-05. Origin: `.planning/quick/20261129-service-dispatcher/`. The original text follows without changes. The metadata of the original file is at the end.

| | |
|---|---|
| Date | 2026-11-29 |
| Status | complete |

## Part 1: the task (former `PLAN.md`)

## Plan: Option C (Service Dispatcher & 192 Commands)

Execute Section 5 of `docs/handoff-antigravity-next-steps.md` offline on `payloads/official-2.00/eg2210_0200i0.b`.

### Tasks
1. **C1:** Disassemble the service-handler paths for `0x94FD`, `0x94FE`, `0x94FF`, `funcA` ordering, `+2` byte, `+0x28` init, and `0x4083B040`.
2. **C2:** Trace the PTP data-container buffer (`0x4083AF50`/`0x4083AF8C`), State 2 wait behavior, two hang conditions, and the on-paper `F033` sequence.
3. **C3:** Classify all `192` service commands by family, class, and code evidence, put risky commands first, and explain why a public 1.11 test reported `F033` absent.
4. **C4:** Write local `runs/eg-analysis/REPORT-C.md` and `service-commands-2.00.txt`, tracked `docs/service-dispatcher.md`, memory cards, and GSD quick task; verify `pytest` and `ip_guard.py`; commit locally.

## Part 2: the result (former `SUMMARY.md`)

## Summary: Option C (Service Dispatcher & 192 Commands)

### Result
- **C1 complete:** `0x4085A3F4` in earlier notes corresponds to old C0 offset `0x7BA3F4` (true VA `0x4085A794`). PTP opcode entries at `RAM 0xA029DE488..0xA029DE540` hide `0x94FD`/`0x94FE`/`0x94FF` from `GetDeviceInfo` (`+0x18 = 0`). On `0x94FE`, State 1 calls `record->funcA` **before** session, hook, length, and gate checks. Record `+2` has `0` readers; `+0x28` is startup `init_fn` (`0x4085A53C`).
- **C2 complete:** Receive buffer (`0x4083AF50`, `0x1FFFF8` B) is allocated in `0x4083AE40`. State 2 (`0x40839E7C`) waits with **no timer**. On `F033`, normal `0xA0_` RAM writes to the safe buffer and copies in `0x4085D15C`; non-normal addresses (including `0xE_`) return `addr` directly to USB Bulk-OUT RX (`max_len = 1024`) before `0x4085CD74`. Two hang conditions and the on-paper `F033` sequence are documented.
- **C3 complete:** Classified all `192` commands (`read` `66`, `mode change` `55`, `register or peripheral` `24`, `flash or settings` `23` incl. `15` NVM commits, `write` `23` incl. `F033`, `not known` `1` [`F2BA`], `remap` `0`), and explained all five reasons `F033` failed naive 1.11 tests.
- **C4 complete:** Saved local `runs/eg-analysis/{REPORT-C.md,service-commands-2.00.txt}`, tracked `docs/service-dispatcher.md`, memory cards, and GSD state.

### Verification
- `runs/eg-analysis/c1_c2_dispatcher.py` and `c3_classify.py` ran cleanly via `.venv/bin/python -I`.
- `.venv/bin/python -I -m pytest -q tests/` and `.venv/bin/python -I tools/ip_guard.py --all-tracked` verified before local commit.

## Original metadata (GSD front matter, kept for reference)

### Part 1: the task (former `PLAN.md`)

```yaml
date: 2026-11-29
type: quick-task
title: "Offline Option C: service dispatcher, data container, and 192-command classification"
status: complete
plan: 20261129-service-dispatcher
```

### Part 2: the result (former `SUMMARY.md`)

```yaml
date: 2026-11-29
type: quick-task
title: "Offline Option C: service dispatcher, data container, and 192-command classification"
status: complete
plan: 20261129-service-dispatcher
tasks: 4
```
