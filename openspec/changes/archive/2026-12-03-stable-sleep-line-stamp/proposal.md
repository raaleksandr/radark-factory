# Proposal

Handover: HO-20261202-32ac (backlog item RB-050, reported in HO-20261202-3so7).

## Why

`radark/tests/test_sleep.py::test_sleep_reported_once` failed once in the full suite under load and passes alone. The
dispatcher prints the sleep line with `stamp()` (its own reading of the clock), and the test builds the expected line
with a second `hm.stamp()` *after* `d.loop(...)` returned. When a minute boundary falls between the two readings the
stamps differ (e.g. `23:02` vs `23:01`). Under load the gap between the readings grows, so the flake shows up only
in the full suite. The owner wants the test stable without retries, skips or a weaker assertion on the message.

## What Changes

- A test helper (in `radark/tests/conftest.py`) records the clock readings the code's console stamps use: it replaces
  `radark.__main__.stamp` for the test with a wrapper that, for `stamp()` without an argument, takes one reading from
  a clock source (`time.time` by default, injectable), keeps it, and formats it with the real `stamp`. Calls with an
  explicit timestamp pass through unchanged.
- `test_sleep_reported_once` builds the expected stamp from the reading the code used, not from a new reading. The
  whole message (`! computer slept ... - not counted`) is still compared exactly.
- A new test forces the minute boundary: the injected clock source starts at `HH:MM:59.9` and advances 60 s per
  reading, so the code's reading and any later reading fall into different minutes; the sleep-line assertion still
  passes.
- Other tests that build an expected `stamp()` from a separate reading are checked for the same cause (see design D3).
  Finding of the propose session: only `test_sleep.py:85` builds it after the fact with no tolerance;
  `test_console.py::test_apply_start_line_names_time_team_phase_id_and_title` already accepts the reading before or
  after the run, so it cannot fail on a minute boundary; other uses pass an explicit timestamp. The result lists them.
- No retries, no skip, no change of production code (hub AGENTS.md §10).

## Capabilities

### New Capabilities

None.

### Modified Capabilities

None. Test code only; no requirement changes (`skip_specs: true`).

## Impact

- `radark/tests/conftest.py` (new helper), `radark/tests/test_sleep.py` (fixed test and the boundary test).
- No production code, no dependency, no user-visible behavior change; nothing for the running pipelines (no reinstall).
