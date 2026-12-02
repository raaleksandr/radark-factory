# Tasks

Handover: HO-20261202-32ac. Archiving and spec sync are a separate phase after the author closes the handover;
`ho done` is the last step here.

## 1. Helper

- [x] 1.1 Add the `console_clock` fixture to `radark/tests/conftest.py` (design D1): replaces
      `radark.__main__.stamp` via `monkeypatch`, records readings of `stamp()` without an argument from an injectable
      clock source, passes explicit timestamps through, exposes the original `stamp`.

## 2. Fix the flaky test

- [x] 2.1 `test_sleep_reported_once` uses `console_clock` and builds the expected stamp from a reading the code took;
      the message is still compared exactly (no weaker assertion, no retry, no skip).
- [x] 2.2 Add `test_sleep_line_stamp_survives_a_minute_boundary` (design D2): the clock source starts at `HH:MM:59.9`
      today and advances 60 s per reading; the sleep-line assertion passes. Check once by hand that the old assertion
      (`hm.stamp()` after the loop) fails under this clock, and note it.

## 3. Same cause elsewhere

- [x] 3.1 Re-run the search of design D3 over `radark/tests`; fix any test of the same cause here and list every
      checked test with its verdict for the `ho done` summary.

## 4. Verify

- [x] 4.1 `python -m pytest radark/tests/test_sleep.py radark/tests/test_console.py` passes 5 runs in a row.
- [x] 4.2 Full suite: `radark-test-slot python -m pytest radark/tests` passes; failures or flakes follow hub AGENTS.md §10
      (report them, no retries or skips).
- [x] 4.3 The diff holds no private paths, names or hub excerpts.
- [x] 4.4 Commit locally (no push, tag, release or reinstall), citing HO-20261202-32ac.
- [ ] 4.5 `ho done HO-20261202-32ac -m "<summary: cause, fix, boundary test, checked tests, suite result>"`.

## Apply notes

- 2.2: the boundary test itself checks the old pattern: a stamp read again after the loop (`stamp()` through the
  same clock) does not match the line, while the code's own reading does.
- 3.1 checked tests: `test_sleep.py::test_sleep_reported_once` - fixed (console_clock);
  `test_owner_wrap_up.py::test_command_with_a_running_run_writes_the_request` - same cause (`hhmm(t0)` read before the
  command, the command prints its own `now`), fixed: the expectation uses the request time the command wrote;
  `test_console.py::test_apply_start_line_names_time_team_phase_id_and_title` - accepts the reading before or after,
  cannot fail on one minute boundary, left as is; `test_keep_awake.py:530`, `test_until_strict.py:171`
  (`day_clock(..., time.time())`) - depend on the day only (today/tomorrow), not on the minute, left as is;
  `test_console.py:45-47`, `test_keep_awake.py:285`, `test_owner_wrap_up.py:139,167,172` - explicit timestamps.
