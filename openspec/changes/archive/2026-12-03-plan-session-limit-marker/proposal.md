# Proposal

Handover: **HO-20261203-yali** (backlog item RB-056, from `radark-product`): the plan line
`  --max-sessions N ends the run here` is tested again. Part 5 of the owner's goal of 2026-12-03; a follow-up from
the review of HO-20261203-6ptp (RB-054, change `goal-ordering-holds-and-lifts`).

## Why

RB-054 made every goal run open with a goal check, and `plan --goal` now stops at that opening check. The test
`test_plan_prints_the_steps_and_writes_nothing` was rewritten without `--goal` / `--max-sessions 2` and lost its
assertion on the session-limit marker. The marker now has no test.

Reading the code shows the marker is not only untested but **unreachable in every plan shape**:

- `plan --max-sessions N` without `--goal` is refused (exit 2, "--max-sessions needs --goal"): a run without a goal
  has no session limit, so a plan "outside a goal run" with `--max-sessions` cannot exist.
- `plan --goal` returns after its first step (the opening goal check), before the loop that prints the marker; in
  that loop `limit` is set only when `goal` is set, so it is always `None` there.

So `plan` no longer shows where a session limit ends the run, the spec scenario "five steps of a goal run with
`--max-sessions 3`" no longer holds, and the README example shows a plan shape that no longer occurs. The handover
allows exactly this case: "If the line turns out to be unreachable or wrong in some plan shape, fix it and say so".

## What Changes

- **Marker where it can be true.** A goal plan's only step is the opening goal check, and the goal check counts as
  a session of the goal run. With a session limit of 1 (`--max-sessions 1` or `[goal] max_sessions = 1`), the plan
  prints `  --max-sessions 1 ends the run here` right after the goal-check step: that run ends after the check,
  whatever its verdict. With a larger limit the plan stops before the limit is reached and prints no marker.
- **Dead code removed.** The marker in the forecast loop (never reached with a goal) goes; `plan` without `--goal`
  keeps refusing `--max-sessions`, unchanged.
- **Tests.** Plan tests with the fake `ho`: `--goal --max-sessions 1` shows the marker directly after the goal-check
  line and writes nothing; `--goal --max-sessions 2` shows no marker; the configured default `[goal] max_sessions = 1`
  shows the marker; `plan --max-sessions 2` without `--goal` is refused with exit 2 and writes nothing. The marker
  test fails if the line is removed.
- **Docs and spec.** `radark/README.md` (plan section and example) and the spec's plan requirements describe the
  opening goal check and the marker as they are now.

No other behaviour change: `run`, `dry-run`, the forecast simulation and the goal limits are untouched.

## Capabilities

### Modified Capabilities

- `harness-dispatcher`: *Limits and assumptions in a prediction* (where the session-limit marker appears) and
  *End of a prediction* (a goal plan stops at the opening goal check).

## Impact

- `radark/__main__.py` (`plan_run`), `radark/tests/test_forecast.py`, `radark/README.md`,
  `openspec/specs/harness-dispatcher/spec.md` (on archive).
- No `ho` change needed.
