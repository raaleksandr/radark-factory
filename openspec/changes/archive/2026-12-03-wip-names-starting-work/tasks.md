# Tasks

Handover: HO-20261202-medx. Archiving and spec sync are a separate phase after the author closes the handover;
`ho done` is the last step here.

## 1. Fix the race (design D1, D2)

- [x] 1.1 `Work` gets a `planned` record; `start_work` (and `launch`) take it as an optional argument and set it
      before the thread starts.
- [x] 1.2 The parallel loop passes the planned record for `work` (from the candidate) and `answer` (from the owner
      answer's link and state record) launches; `idle` and `goal` pass none.
- [x] 1.3 `wip()` names other live (not done) workers in launch order with `info` or else `planned`, plus
      `_sessions` entries of no worker (serial path); `_running` and the start line's running count stay on
      `_sessions`.

## 2. Tests (design D3)

- [x] 2.1 Add `test_idle_ask_names_work_not_yet_in_session`: `app`'s worker held (lock released) before its session
      until the idle ask's fake session has started; the idle prompt names `app <A>`. No sleeps as ordering, a
      bounded wait that fails the test on timeout.
- [x] 2.2 Add the same forced order for the goal check (prompt names `app`; the "ran next to work" path sees it).
- [x] 2.3 Check by hand that 2.1 fails with 1.3 reverted; note it under "Apply notes".
- [x] 2.4 Keep `test_idle_ask_next_to_a_long_apply` unchanged; it must pass with the fix.

## 3. Verify

- [x] 3.1 `python -m pytest radark/tests/test_parallel.py` passes 5 runs in a row.
- [x] 3.2 Full suite `radark-test-slot python -m pytest radark/tests` passes in at least 3 runs; record each run's
      result. Other failures or flakes follow hub AGENTS.md §10 (report, no retries or skips).
- [x] 3.3 The diff holds no private paths, names or hub excerpts.
- [x] 3.4 Commit locally (no push, tag, release or reinstall), citing HO-20261202-medx.
- [x] 3.5 `ho done HO-20261202-medx -m "<summary: the race in wip() (a real dispatcher bug), the fix, the forced-order
      tests and their hand check, full-suite runs and results>"`.

## Apply notes

- 1.2: the `answer` launch's planned record uses the handover the worker is launched for (the escalated item, the
  first element of the owner answer), not `link["handover"]` (that is the escalation handover); phase as
  `resume_with_answer` uses it, title from the item's state record.
- 1.3: a worker whose session has ended (its `info` is kept but it is no longer in `_sessions`) is named with its
  planned record, so a stale session phase is not shown between two sessions.
- 2.3: checked by hand: with `wip()` reverted to the `_sessions`-only version, both new tests fail (the idle prompt
  lacks `Work in progress right now ...: app <A>`, the goal check prompt lacks `backend <B>`); with the fix both pass.
- 3.1: `python -m pytest radark/tests/test_parallel.py`: 5 runs in a row, 52 passed each.
- 3.2: full suite `radark-test-slot python -m pytest radark/tests`, 3 runs: 1694 passed (13:14), 1694 passed
  (12:07), 1694 passed (12:38); no failures or flakes.
- 3.5: reported done; the handover shows this team's state `done` and the author closed it.
