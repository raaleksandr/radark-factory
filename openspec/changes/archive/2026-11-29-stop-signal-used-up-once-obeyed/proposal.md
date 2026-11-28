# Proposal

Handover: **HO-20261128-zqlv** (backlog item RB-036, from `radark-product`): a stop signal (`STOP` / `WRAP_UP`) is
used up once obeyed; a left-over one is named at start.

## Why

The dispatcher ends a run on a `STOP` file in the run directory but leaves the file there. The next run reads it and
exits at once without doing any work (`STOP file found; exiting.`), so the owner has to find out why and delete the
file by hand before every run after a stop. A stop the owner asks for must work exactly once.

**`WRAP_UP` today (checked first, as the handover asks):** it is already used up once obeyed. The run removes it when
it ends after a wrap-up on demand (`Dispatcher.owner_wrap_up_end` calls `drop_wrap_up_files`, `radark/__main__.py`
around line 872-882) and when `STOP` wins over it (`drop_wrap_up_files` in `end_run` and `loop_serial`, around lines
2342 and 2465). A `WRAP_UP` file found when a run starts is removed with a console note and ignored
(`Dispatcher.clear_stale_wrap_up`, around line 688, called from `main` around line 3672: `Removed a WRAP_UP file left
from an earlier run.`). So `WRAP_UP` keeps its consume-on-obey behaviour (now covered by tests); what changes for it
is the start: it is no longer deleted on the engine's own.

## What Changes

- **`STOP` is used up once obeyed.** When a run ends because of `STOP` (serial loop, parallel loop after the last
  session, a wait that sees it), the dispatcher deletes the file before the process exits, says so on the console
  (`STOP file found; removed it, exiting.`) and logs it (`stop` event with `consumed: true`). A file that cannot be
  removed is a problem line and the next start names it.
- **`WRAP_UP` stays used up once obeyed** (unchanged code path, new tests).
- **Safety net at start for both signals.** A `STOP` or `WRAP_UP` file present when a run (`run`, `run --once`,
  `once`, `run --goal`) starts is neither deleted nor obeyed silently: the start output names it with its local date
  and time, asks whether it is left from an earlier run and says how to clear it, e.g.
  `STOP from 2026-11-27 22:09 found - left from an earlier run? Not starting; the file stays. Delete <run_dir>/STOP to run.`
  The run then ends before its first step (exit 0), leaving the file in place. `dry-run` prints the same line plus
  that a run would end before its first step, and then its usual output.
- **`status`** names a left-over `STOP` / `WRAP_UP` file (no run running) the same way, instead of
  `the next run removes it`, and a pending `STOP` while a run runs.
- **Not chosen** (per the handover): deleting every signal file older than the run start.

## Capabilities

### New Capabilities

(none)

### Modified Capabilities

- `harness-dispatcher`: new requirements "Stop signal used up once obeyed", "Stop signal left from an earlier
  run" and "Left-over stop signal in dry-run and status"; modified requirement "Wrap-up request without a running run" (a `WRAP_UP` file found at start is no longer
  removed and ignored but named and left in place, and the run ends before its first step).

## Impact

- Code: `radark/__main__.py` (`Dispatcher.end_run`, `loop_serial`, a new `obey_stop` helper, `clear_stale_wrap_up`
  replaced by a start check of left-over signals, `dry_run`, `wrap_up_status` and the `status` output, `main`).
- Tests: `radark/tests/test_dispatcher.py`, `test_owner_wrap_up.py`, `test_parallel.py`, `test_goal.py`,
  `test_keep_awake.py`, `test_machine.py` (tests that create `STOP` before a start through `main` now hit the start
  check), plus new tests; fake `ho` and `claude`, temporary folders only.
- Docs: `radark/README.md` (Pause / stop, Wrap up on demand, run-directory file list), `docs/setup.md`.
- No state or run-log format break: one new field (`consumed`) on the `stop` event and one new event
  (`stop_signal_left`).
