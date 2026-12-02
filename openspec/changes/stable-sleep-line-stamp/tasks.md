# Tasks

Handover: HO-20261202-32ac. Archiving and spec sync are a separate phase after the author closes the handover;
`ho done` is the last step here.

## 1. Helper

- [ ] 1.1 Add the `console_clock` fixture to `radark/tests/conftest.py` (design D1): replaces
      `radark.__main__.stamp` via `monkeypatch`, records readings of `stamp()` without an argument from an injectable
      clock source, passes explicit timestamps through, exposes the original `stamp`.

## 2. Fix the flaky test

- [ ] 2.1 `test_sleep_reported_once` uses `console_clock` and builds the expected stamp from a reading the code took;
      the message is still compared exactly (no weaker assertion, no retry, no skip).
- [ ] 2.2 Add `test_sleep_line_stamp_survives_a_minute_boundary` (design D2): the clock source starts at `HH:MM:59.9`
      today and advances 60 s per reading; the sleep-line assertion passes. Check once by hand that the old assertion
      (`hm.stamp()` after the loop) fails under this clock, and note it.

## 3. Same cause elsewhere

- [ ] 3.1 Re-run the search of design D3 over `radark/tests`; fix any test of the same cause here and list every
      checked test with its verdict for the `ho done` summary.

## 4. Verify

- [ ] 4.1 `python -m pytest radark/tests/test_sleep.py radark/tests/test_console.py` passes 5 runs in a row.
- [ ] 4.2 Full suite: `radark-test-slot python -m pytest radark/tests` passes; failures or flakes follow hub AGENTS.md §10
      (report them, no retries or skips).
- [ ] 4.3 The diff holds no private paths, names or hub excerpts.
- [ ] 4.4 Commit locally (no push, tag, release or reinstall), citing HO-20261202-32ac.
- [ ] 4.5 `ho done HO-20261202-32ac -m "<summary: cause, fix, boundary test, checked tests, suite result>"`.
