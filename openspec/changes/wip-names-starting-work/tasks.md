# Tasks

Handover: HO-20261202-medx. Archiving and spec sync are a separate phase after the author closes the handover;
`ho done` is the last step here.

## 1. Fix the race (design D1, D2)

- [ ] 1.1 `Work` gets a `planned` record; `start_work` (and `launch`) take it as an optional argument and set it
      before the thread starts.
- [ ] 1.2 The parallel loop passes the planned record for `work` (from the candidate) and `answer` (from the owner
      answer's link and state record) launches; `idle` and `goal` pass none.
- [ ] 1.3 `wip()` names other live (not done) workers in launch order with `info` or else `planned`, plus
      `_sessions` entries of no worker (serial path); `_running` and the start line's running count stay on
      `_sessions`.

## 2. Tests (design D3)

- [ ] 2.1 Add `test_idle_ask_names_work_not_yet_in_session`: `app`'s worker held (lock released) before its session
      until the idle ask's fake session has started; the idle prompt names `app <A>`. No sleeps as ordering, a
      bounded wait that fails the test on timeout.
- [ ] 2.2 Add the same forced order for the goal check (prompt names `app`; the "ran next to work" path sees it).
- [ ] 2.3 Check by hand that 2.1 fails with 1.3 reverted; note it under "Apply notes".
- [ ] 2.4 Keep `test_idle_ask_next_to_a_long_apply` unchanged; it must pass with the fix.

## 3. Verify

- [ ] 3.1 `python -m pytest radark/tests/test_parallel.py` passes 5 runs in a row.
- [ ] 3.2 Full suite `radark-test-slot python -m pytest radark/tests` passes in at least 3 runs; record each run's
      result. Other failures or flakes follow hub AGENTS.md §10 (report, no retries or skips).
- [ ] 3.3 The diff holds no private paths, names or hub excerpts.
- [ ] 3.4 Commit locally (no push, tag, release or reinstall), citing HO-20261202-medx.
- [ ] 3.5 `ho done HO-20261202-medx -m "<summary: the race in wip() (a real dispatcher bug), the fix, the forced-order
      tests and their hand check, full-suite runs and results>"`.

## Apply notes
