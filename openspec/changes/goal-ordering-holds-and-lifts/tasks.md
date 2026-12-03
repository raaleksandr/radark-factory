# Tasks

Handover: HO-20261203-6ptp (RB-054). Decisions and assumptions: see design.md (D1–D7, A1–A6). Tests use the fake
`ho` and `claude` and temporary folders only — never a real hub or `pipelines/*/.harness`. Archiving the change and
syncing its specs are not part of this work (a separate phase after the author closes the handover).

## 1. Pause grammar

- [x] 1.1 `radark/select.py`: `goal_pauses(text)` → pause entries (item IDs or `team` + team ids, optional
  `except goal work`, optional condition via `waits.parse` after a whole-word `until`), canonical key; `paused_ids`
  stops at `until`; `goal_text_ids` unchanged (skips `Paused:` lines); the same parser for verdict strings (no
  prefix) (D2). Verify: unit tests in `radark/tests/test_goal_pause_until.py` for item and team forms, several IDs and
  teams, `except goal work`, every condition kind, case-insensitivity, IDs after `until` neither paused nor goal work,
  invalid conditions, plain IDs unchanged.

## 2. Opening goal check

- [x] 2.1 `GoalRun.opening` set by `start_goal`; both loops (parallel and serial) run the goal check first when it is
  set, merged with pending guidance; `goal_check` event `cause: "opening"`; one prompt sentence; flag cleared when
  the check ran (not on `usage_limit` / `interrupted`); the opening check does not increase `empty_continues` (D1).
  Verify: tests — first session of a goal run is a goal check while a work item waits; carried guidance gives one
  check; an invalid verdict lets work go on with the goal file's pauses; a usage-limit hit runs it again first.
- [x] 2.2 `plan --goal` and `run --dry-run --goal`: first step `goal check` and stop (D1). Verify: plan / dry-run
  tests with waiting work; adjust existing goal tests that expected work first (assertions on later steps kept).

## 3. Pauses with conditions

- [x] 3.1 `radark/state.py`: `GoalRun.pauses` (key, source, target, until, since, state, detail) in `goal.json`;
  `carry_verdict` copies it for the same goal file; keys no longer present are dropped (D4, Migration). Verify: unit
  test of the round trip and of an older `goal.json` without `pauses`.
- [x] 3.2 `Dispatcher.goal_paused` / `goal_skips`: derive pauses from the goal text and the last verdict each step;
  `since` for goal-file (first seen) and verdict (end of its goal check) pauses; team pauses skip the team's non-goal
  candidates (all candidate kinds, resumes, owner answers, denial retries), goal work of the team runs; per-item pause
  still wins (D3, D4). Verify: tests — team pause holds a non-goal item and a pending resume, lets goal work run;
  `except goal work` is the same; other teams unaffected; product goal check not affected.
- [x] 3.3 Evaluate active pauses with `waits.evaluate` before each selection, reusing the iteration's `ho show` data;
  failing hub call keeps the pause; `met` → lifted, console `pause lifted: <target> (<condition>)`, run-log
  `goal_pause_lifted`, skip notices reset; already-true condition lifts at once (D4). Verify: the reported-case test —
  goal file `Paused: team app until HO-X closed`, no `app` session (except goal work) while HO-X is open, HO-X closed →
  one lift line and the `app` item runs; per-item pause with `until` from the goal file (handover and time with a fake
  clock) and from a verdict (`finished`, `goal check`).
- [x] 3.4 Invalid conditions: unparsable, short or unknown ID (`ho show` exit 2), self-reference, unknown team →
  console line once per key, `goal_pause_invalid`; item / known-team pause held as plain, unknown team holds nothing
  (D5). Verify: tests for each case.
- [x] 3.5 Condition that goes wrong: declined part or force close → `state = wrong`, not lifted, console
  `pause went wrong: …`, `goal_pause_wrong`, next step a goal check with `cause: "pause_wrong"` once per pause (D6).
  Verify: tests for decline (goal-file pause: prompt says only the owner can change the line) and force close
  (verdict pause).
- [x] 3.6 Plain pauses unchanged. Verify: existing `radark/tests/test_goal_paused.py` stays green without changes to
  its assertions on what is paused.

## 4. Views, prompt, report, docs

- [x] 4.1 Skip line reason `paused by goal until <condition>`; `goal_paused_skip` gains `until` and `pause` (team)
  (D7). Verify: test of the line and the event.
- [x] 4.2 `status`, `plan --goal`, `run --dry-run --goal`: `Paused by goal:` lists items with conditions and team
  pauses with condition, source, start and state; nothing written (D7). Verify: tests with a state/goal.json checksum
  before and after.
- [x] 4.3 `radark/prompts.py` `paused_block`: active pauses with conditions and sources, lifted, invalid and
  gone-wrong pauses with reasons, the syntax in brief; schema unchanged; golden prompt tests updated (D7). Verify:
  prompt tests.
- [x] 4.4 Goal report: `Paused (not run)` with conditions, lifted pauses with time (D7). Verify: report test.
- [x] 4.5 `radark/README.md` *Goal run*: opening goal check, pause syntax with neutral examples (`app`, `backend`,
  `product`), lifting, invalid and gone-wrong rules, views. Verify: read through; no private names or paths.

## 5. Verification and report

- [x] 5.1 Run the full suite `python -m pytest radark/tests`; all pass. Report failing or flaky tests per hub
  AGENTS.md §10 (no retries, no skips). Verify: test counts recorded for the report.
- [x] 5.2 Commit locally (no push, tag, release or reinstall), citing HO-20261203-6ptp; check the diff holds nothing
  private. Verify: `git log` shows the commits.
- [x] 5.3 Report with `ho done HO-20261203-6ptp -m "<commits, change name, test count, decisions D1, D3, D5, D6>"`
  and `ho sync`. Verify: `ho show HO-20261203-6ptp --json` shows radark-factory `done`.

## Notes (apply)

- Test helper `goal_disp` in `radark/tests/test_goal.py` takes `opening=False` by default: the existing goal tests
  are about the steps after the opening check; the opening check itself is tested in `test_goal_pause_until.py`.
  Two carried-guidance tests turn it off explicitly; the plan / dry-run paused tests now expect the opening check
  as the only step.
- `Paused: (until later) HO-…`: an `until` before any ID or `team` word is prose, so the line stays a plain pause
  (keeps the earlier grammar test green).
- In the parallel loop the goal check does not evaluate pauses itself (the loop's selection does), to avoid two
  threads changing the pause list.
- Full suite: 1751 passed (12:45 min), no flaky test seen.
