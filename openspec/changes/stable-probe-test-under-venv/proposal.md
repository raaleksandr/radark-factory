# Proposal

Handover: HO-20261202-ziyb (backlog item RB-043).

## Why

`radark/tests/test_cockpit_now.py::test_probe_readonly_held_free_and_missing` fails every time the suite runs under a
Windows venv `python.exe` and passes under the base interpreter. A product review then reports a known red test and the
suite is rerun for nothing. The owner wants the full suite to pass under a venv Python too, the way users run it.

## What Changes

- Cause (reproduced in the propose session under a temporary Python 3.12 venv: the test fails, the base Python passes):
  on Windows a venv `python.exe` is a launcher that starts the base interpreter as its child. The test helper
  `hold_in_child` (`radark/tests/test_machine.py`) starts `sys.executable`, so `proc` is the launcher, not the lock
  holder. `kill(proc)` ends the launcher and `proc.wait()` returns as soon as the launcher is gone; the real holder is
  ended a moment later (the launcher's job object closes, measured at about 13 ms), so the probe right after `kill`
  still sees the lock held. The holder is not orphaned; it is a race.
- The test helper `hold_in_child` starts the holder with the base interpreter (`sys._base_executable`, falling back to
  `sys.executable`), so the process the test kills and waits for is the process that holds the lock, under a venv and
  the base Python alike. The holder reports its own PID and the helper asserts it equals `proc.pid`, so a launcher
  that sneaks in again fails at setup with a clear message instead of racing.
- No retries, no skip, no longer sleeps (hub AGENTS.md §10).
- Production code is checked for the same cause (killing or probing a child Python by the PID of a launcher). Finding of
  the propose session, confirmed in apply: no bug of the same cause - instance, run-lock and goal records store
  `os.getpid()` of the running interpreter (the real process under a venv); session processes are ended as a tree
  (`taskkill /T` or a job object), not by a single PID. The result names this.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

None. Test helpers only; no requirement changes (`skip_specs: true`).

## Impact

- `radark/tests/test_machine.py` (`HOLD`, `hold_in_child`); every test that uses `hold_in_child`/`kill`
  (`test_machine.py`, `test_cockpit_now.py`, `test_cockpit_now_ho.py`) gets the same deterministic end of the holder.
- No production code, no dependency, no user-visible behavior change.
