# Proposal

Handover: **HO-20261204-sfyn** (backlog item RB-058, from `radark-product`; source: owner request
HO-20261204-ix4g): a goal run has no session limit and no duration limit by default; the caps stay optional.

## Why

A goal run started with `--max-sessions 60` ended mid-morning with "the maximum of 60 sessions is reached" while its
goal (with `--until` in the afternoon) was not done; one task costs 6-8 sessions (propose, apply, reviewer verdict,
review, archive, goal check), and the pipeline then stood idle for hours. Without the flag the default caps apply
(`[goal] max_sessions = 40`, `max_hours = 12`), and `0` is refused ("must be positive"), so a goal run cannot run
without a cap at all. The owner wants a pipeline to run as long as it is useful: a goal run ends when its goal is
complete or blocked, at `--until`, on STOP / WRAP_UP, or on the usage guard. A session-count or duration cap only adds
a way to stop early by mistake; looping is stopped by the loop guards, not by a session count.

## What Changes

- **No cap by default.** `run --goal goal.md` with no flag and no `[goal]` keys has no session limit and no duration
  limit. All other end conditions are unchanged: goal `complete` / `blocked`, `stalled`, `--until` (and
  `--until-strict`), `STOP`, wrap-up, usage budget and usage guard.
- **Caps stay optional.** `--max-sessions N` / `--max-hours H` and `[goal] max_sessions` / `max_hours` behave as
  today when set (for example a step-by-step run with `--max-sessions 3`; the `plan` marker for a limit of 1 keeps
  working).
- **`0` means "no limit"** on the flags and in `[goal]`, so a flag can lift a configured cap for one run
  (`--max-sessions 0`). Negative values are refused with a clear message (config: at start and in `check`; flags:
  exit code 2 before any session). `--max-sessions` without `--goal` stays refused.
- **Texts.** The start line (`run`), `dry-run`, the goal report and `plan` say "no session limit" / "no duration
  limit" when none is set and show the cap as today when one is set; `plan` prints no limit marker without a limit.
- **State.** Run state (`goal.json`, the `goal_start` and goal report fields) records "no limit" as `null`, never as a
  fake large number; an older `goal.json` with numeric limits still loads.
- **Loop-guard backstop.** Audit of the guards (per-item no-progress / stalled, per-item session limit, review
  rounds, escalations, the goal run's `stalled` rule, usage guard): one relied on the cap as its backstop — a goal
  check that returns a valid `continue` and itself touches the hub (a comment, a note) counts as "hub activity", so
  the `stalled` rule never fires and, without a cap, goal checks could repeat forever with no work. Fix in this
  change: a goal run also ends `stalled` after 3 goal checks in a row with no other session between them (design D5).
- **Docs.** `radark/README.md` (configuration table, goal-run section, command lines) says there is no default cap
  and how to set one.

## Capabilities

### New Capabilities

(none)

### Modified Capabilities

- `harness-dispatcher`: *Goal run* (no default caps, optional caps, `0` = no limit), new *Back-to-back goal checks*
  (3 goal checks in a row with no other session end the run `stalled`), *End of a goal run* (caps only when set; report text), *Limits and assumptions in a
  prediction* (no marker without a limit; `0` on the flag lifts the configured limit).

## Impact

- `radark/config.py` (`[goal]` defaults and validation), `radark/state.py` (`GoalRun` limits optional),
  `radark/__main__.py` (`new_goal`, `goal_limit`, start line, `dry-run`, `plan_run`, `goal_report`, goal-check
  stall count, argument help), `radark/README.md`, tests in `radark/tests/` (`test_goal.py`, `test_config.py`,
  `test_forecast.py`, `test_until.py`, `test_parallel.py` where they assume the default caps).
- Behaviour change for owners who relied on the implicit 40 sessions / 12 h: they now set the cap explicitly.
- No `ho` change needed.
