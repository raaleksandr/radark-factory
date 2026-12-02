# Design

Handover: HO-20261202-32ac (RB-050).

## Context

`Dispatcher.problem()` prints `f"{stamp()}  ! {text}"`; `stamp(ts=None)` in `radark/__main__.py` reads
`time.time()` and formats local `HH:MM` (or `DD.MM HH:MM` when not today). The code calls `stamp` through the module
global, so replacing `radark.__main__.stamp` with `monkeypatch.setattr` takes effect for every console line of the
dispatcher during the test. `test_sleep_reported_once` compares `[f"{hm.stamp()}  {want}"]` - a second, later reading.

## Decisions

### D1. Record the code's own reading instead of reading the clock again

A fixture `console_clock(monkeypatch)` in `radark/tests/conftest.py` returns an object with:

- `now`: the clock source, `time.time` by default; a test may replace it (D2);
- `readings`: the list of timestamps taken by `stamp()` calls without an argument, in order;
- `stamp(ts)`: the original `radark.__main__.stamp`, kept for building expectations.

It installs `lambda ts=None: real(ts) if ts is not None else real(record(now()))` as `radark.__main__.stamp`.
The test then expects `f"{clock.stamp(t)}  {want}"` for the reading `t` that belongs to the sleep line.

The wrapper does not see the line's text, and the loop prints other console lines too, so the test does not rely on
the index of the reading: it asserts the sleep line equals `f"{clock.stamp(t)}  {want}"` (a full-string match) for
some `t` in `clock.readings`.
Equivalent, simpler alternative allowed in apply: compare `line == f"{line[:5]}  {want}"` plus
`line[:5] in {clock.stamp(t) for t in clock.readings}`. Either way the message part is compared exactly and the stamp
must be one the code actually produced.

Rejected:
- Freezing `time.time` globally (`hm.time` is the `time` module): it stops every clock in the dispatcher loop
  (timeouts, monotonic-like waits built on `time.time`) and changes what the test exercises.
- Taking `before`/`after` readings around the loop (as `test_console.py` does): stable for one boundary, but it does
  not tie the expectation to the code's reading as the handover asks; kept where it already exists (D3).
- Retry or rerun: forbidden by hub AGENTS.md §10.

### D2. Forced boundary test

`test_sleep_line_stamp_survives_a_minute_boundary`: the same scenario with `clock.now` replaced by a counter that
starts at a local time `HH:MM:59.9` today (e.g. 12:00:59.9, so the day does not change) and advances 60 s per call.
Any two readings fall into different minutes, so the old pattern (`hm.stamp()` after the loop, real clock) would
fail; the new assertion passes. The test also asserts that at least one reading was taken (the wrapper is in effect).
The sleep's own `start`/`end` stamps use explicit timestamps and are unaffected.

### D3. Other tests with the same cause

Checked in propose with `grep` over `radark/tests` for `stamp(`:

- `test_sleep.py:85` - the flaky one; fixed here.
- `test_console.py:95-97` - takes `before = stamp()` and accepts `before` or a later `stamp()`; a single boundary
  between the readings cannot fail it (the run is far shorter than a minute). Same idea, not the same defect; left
  as is unless apply finds otherwise, and listed in the result. Apply may switch it to `console_clock` for
  consistency if that is a small edit.
- `test_console.py:45-47`, `test_keep_awake.py:285` - explicit timestamps; not affected.

Apply re-runs this search (also for `day_clock(`/`hhmm(` built from a second `time.time()` reading) and fixes any
test of the same cause in this change, listing them in `ho done`.

## Risks

- A midnight passing between `a_sleep()` and the loop could still change the `DD.MM` form of `stamp(s.start)`
  computed by the code and by the test (both use `dt.date.today()`); this is a day boundary, not the reported
  minute boundary, and both readings are milliseconds apart. Out of scope; noted in the result.

## Assumptions (unattended session)

- The helper lives in `conftest.py` so other console-line tests can reuse it; name `console_clock` is a suggestion.
- The boundary check is a separate test rather than a parametrization of the fixed test, to keep the original test
  on the real clock.
