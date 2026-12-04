# Tasks

Handover: HO-20261204-sfyn (RB-058). Decisions and assumptions: see design.md (D1â€“D6, A1â€“A5). Tests use the fake
`ho` and `claude` and temporary folders only â€” never a real hub or `pipelines/*/.harness`. Archiving the change and
syncing its specs are not part of this work (a separate phase after the author closes the handover).

## 1. Configuration and flags (D1)

- [x] 1.1 `radark/config.py`: `goal_max_sessions: int | None = None`, `goal_max_hours: float | None = None`; reading
  `[goal]`: missing or `0` â†’ `None`, positive kept, negative / boolean / non-number â†’ `ConfigError` naming the key
  (`goal.max_sessions must be 0 (no limit) or more, not â€¦`). Verify: `check` on a config with `max_sessions = -5`
  reports the key.
- [x] 1.2 `new_goal` (`radark/__main__.py`): flag given replaces config; `0` â†’ `None`; negative â†’ refused (exit 2,
  `--max-sessions and --max-hours must be 0 (no limit) or more.`). `--max-sessions` without `--goal` stays refused.
  Update the `--max-sessions` / `--max-hours` help texts (D3).
- [x] 1.3 `radark/state.py`: `GoalRun.max_sessions: int | None`, `max_hours: float | None`; `to_json` writes `null`
  for unset limits (D4).

## 2. Limits and loop guard (D2, D5)

- [x] 2.1 `goal_limit`: check each limit only when set; messages unchanged.
- [x] 2.2 Back-to-back goal checks: `GoalRun.checks_in_row` (also in `goal.json`), incremented by a goal check that
  did not run next to other sessions, reset by every other session the dispatcher starts (serial and parallel loops);
  at `GOAL_IDLE_CHECKS_LIMIT = 3` the goal check returns `stalled` with the reason from D5. Verify the existing
  `stalled` rule and its tests are unchanged.
- [x] 2.3 Re-check the guard audit of D5 against the code while implementing; if another guard turns out to rely on
  the goal caps, fix it in this change and record it in design.md and the result.

## 3. Texts (D3, D6)

- [x] 3.1 Helper `goal_limits_text`; use it in `start_goal` and `dry-run` (`Goal run: â€¦ (no session limit, no
  duration limit)`, mixed cases as in the D3 table).
- [x] 3.2 `goal_report`: `(no limit)` for an unset session or duration limit, `(limit N)` / `(limit H h)` as today.
- [x] 3.3 `plan_run`: effective limit per D6 (`--max-sessions 0` lifts a configured 1); marker only for a limit of 1.

## 4. Tests (`radark/tests/`, fake `ho` and `claude`)

- [x] 4.1 Existing tests that relied on the default 40 / 12 caps (`test_goal.py`, `test_until.py`,
  `test_parallel.py`, `test_forecast.py`, `test_config.py`) set explicit caps where they need them, or assert the new
  default; none may hang.
- [x] 4.2 Goal run with no flag and no `[goal]` keys: more than 40 sessions run (fake claude, fake clock where the
  duration matters, awake time beyond 12 h) and the run ends only by another condition (goal `complete`, `--until`
  or STOP); no `maximum of â€¦ sessions` / `maximum duration` text.
- [x] 4.3 `--max-sessions 3` and `[goal] max_sessions = 3` stop at 3 with status `limit`; `--max-hours` and
  `[goal] max_hours` stop at the awake duration (fake clock).
- [x] 4.4 `0` = no limit: `[goal] max_sessions = 0` / `max_hours = 0` valid and unlimited; `--max-sessions 0` lifts
  `[goal] max_sessions = 3`; `--max-hours 0` lifts a configured `max_hours`.
- [x] 4.5 Negative refused: `--max-sessions -1`, `--max-hours -1` (exit 2, message, no session, nothing written);
  `[goal] max_sessions = -5` and `max_hours = -1` (config error naming the key, in `run` and `check`).
- [x] 4.6 Texts: start line and `dry-run` for no limits, both caps, and each mixed case; goal report `(no limit)` and
  `(limit 3)`; `plan` with no limit (no marker), with `[goal] max_sessions = 1` (marker), with `--max-sessions 0` over
  a configured 1 (no marker).
- [x] 4.7 State: `goal.json` and `goal_start` hold `null` for unset limits; an older `goal.json` with
  `max_sessions: 40, max_hours: 12` still loads (`previous_goal`, `ended_goal`, the cockpit's goal reading).
- [x] 4.8 Back-to-back guard: a goal run without limits whose goal checks each return `continue` and write a hub
  comment (fake claude) ends `stalled` after the third check with the D5 reason; a check, a work session, a check, a
  work session â€¦ does not stall; a parallel goal check next to running work is not counted.

## 5. Docs

- [x] 5.1 `radark/README.md`: configuration table row for `[goal] max_sessions` / `max_hours` (not set by default,
  `0` = no limit, negative refused); goal-run section (no default cap, the run ends on complete / blocked / stalled /
  `--until` / STOP / wrap-up / usage guard; how to set a cap); the back-to-back `stalled` rule; command lines and help
  for `--max-sessions` / `--max-hours`; the `limit` status line; log fields (`goal_start` limits may be `null`). Only
  neutral team names (`product`, `app`, `backend`).

## 6. Check and report

- [x] 6.1 Full suite `python -m pytest radark/tests` passes; report failing or flaky tests per `$HO_HUB/AGENTS.md`
  Â§10, never hidden with retries or skips.
- [x] 6.2 Sample `dry-run` output for both cases (no limit; `--max-sessions 3 --max-hours 2`) from the sandbox
  (`python radark/sandbox/make_sandbox.py <tmp dir>`, tmp dir outside the repository), neutral names only, for the
  result.
- [x] 6.3 Commit locally (no push, tag, release or reinstall) citing HO-20261204-sfyn.
- [x] 6.4 `ho done HO-20261204-sfyn -m "..."` listing the change name `goal-run-no-default-cap`, the commits, the test
  counts, the decisions (D1â€“D6, A1â€“A5, including the back-to-back guard as the fix for the one guard that relied on
  the cap), and the sample `dry-run` outputs.

## Apply notes

- 2.3: the audit of D5 holds against the code; no other guard reads the goal caps (`goal_limit` is their only
  reader). The limit-check consultation of a session at its deadline also resets `checks_in_row` (it is a session the
  dispatcher starts, run next to work).
- 4.2: instead of running 41 fake sessions, the test starts the run with 41 sessions and 13 h of awake time already
  counted and checks that further sessions start and the run ends only on `complete` (same code path, seconds
  instead of minutes).
- `[goal] max_sessions` must be an integer and `max_hours` a number (int or float); booleans, strings and fractions of
  a session are refused like negative values, naming the key.
