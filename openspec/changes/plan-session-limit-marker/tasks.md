# Tasks

Handover: HO-20261203-yali (RB-056). Decisions and assumptions: see design.md (D1–D4, A1–A3). Tests use the fake
`ho` and `claude` and temporary folders only — never a real hub or `pipelines/*/.harness`. Archiving the change and
syncing its specs are not part of this work (a separate phase after the author closes the handover).

## 1. Marker

- [ ] 1.1 `plan_run` (`radark/__main__.py`): in the goal branch, after the goal-check step line and before the paused
  lines, print `  --max-sessions {limit} ends the run here` when `limit == 1`, with
  `limit = max_sessions or d.cfg.goal_max_sessions` (D1). Remove the marker and `limit` from the forecast loop (D2).
  Verify: `plan` without `--goal` prints the same output as before for the existing plan tests.

## 2. Tests (`radark/tests/test_forecast.py`, fake `ho`)

- [ ] 2.1 `plan --goal goal.md --max-sessions 1`: the line directly after the goal-check step is
  `  --max-sessions 1 ends the run here`; it comes before `Stops:`; `files(env)` unchanged, no `runs.jsonl`,
  `console.log`, `lock`, no `claude` call. Verify: the test fails with the marker print removed (check once by hand,
  then restore).
- [ ] 2.2 `plan --goal goal.md --max-sessions 2`: no line contains `ends the run here`.
- [ ] 2.3 Configured `[goal] max_sessions = 1`, `plan --goal goal.md` without the flag: the marker follows the goal
  check (A2).
- [ ] 2.4 `plan --max-sessions 2` without `--goal`: exit 2, stderr names `--max-sessions needs --goal`, nothing
  written, no step printed (D3).

## 3. Docs

- [ ] 3.1 `radark/README.md` plan section: `--max-sessions` marks the end of the run only when the limit falls
  inside the predicted steps, which for a goal plan (opening goal check only) means a limit of 1; replace the example
  with a goal plan using `--max-sessions 1` (neutral team names, A3).

## 4. Check and report

- [ ] 4.1 Full suite `python -m pytest radark/tests` passes; report failing or flaky tests per `$HO_HUB/AGENTS.md`
  §10, never hidden with retries or skips.
- [ ] 4.2 Commit locally (no push, tag, release or reinstall) citing HO-20261203-yali.
- [ ] 4.3 `ho done HO-20261203-yali -m "..."` listing the commits, the change name `plan-session-limit-marker`, the
  test count, and that the marker was unreachable in every plan shape (D1–D3) and how it was fixed.
