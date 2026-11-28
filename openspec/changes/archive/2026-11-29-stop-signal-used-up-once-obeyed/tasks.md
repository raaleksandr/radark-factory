# Tasks

Handover: HO-20261128-zqlv (RB-036). Archiving the change and syncing its specs are a separate phase after the author
closes the handover; they are not tasks of this change.

Constraint from the handover: a pipeline runs on the installed engine right now — no reinstall, no change to the
installed version, no writes to any real run directory or hub; tests in temporary folders only.

## 1. STOP used up once obeyed

- [x] 1.1 Add `Dispatcher.obey_stop()` in `radark/__main__.py` (design D1): remove `STOP`, drop the wrap-up files,
      log `stop` with `consumed`, print `STOP file found; removed it, exiting.` (or a problem line on a failed
      removal), return 0 / `end_goal("stopped", "STOP file found")`
- [x] 1.2 Use it in `end_run()` and `loop_serial()` instead of the duplicated blocks; grep `"STOP"` in
      `radark/__main__.py` and confirm every run end caused by `STOP` goes through `obey_stop()` (`ending()` only reads)
- [x] 1.3 Keep the `WRAP_UP` removal in `owner_wrap_up_end()` and on STOP-wins unchanged

## 2. Left-over signal at start

- [x] 2.1 Add a pure helper `left_signals(run_dir) -> list[(name, time)]` (`STOP` by modification time, `WRAP_UP` by
      `read_wrap_up()` request time) and a line formatter (printable ASCII, local `YYYY-MM-DD HH:MM`, full path)
      (design D2)
- [x] 2.2 Replace `clear_stale_wrap_up()` with a start check in `main` at the same place (after the lock and
      `recover()`): still remove `wrap-up-request.json`; for left-over signals print the lines, log
      `stop_signal_left`, and end with exit 0 before the goal, budget, end time and keep-awake start
- [x] 2.3 `dry_run()`: print the same lines with `Would not start:` first, then the usual output; write nothing (D3)
- [x] 2.4 `status`: a `STOP` of a live run as a pending stop; a `STOP` / `WRAP_UP` without a live run named with its
      time and "the next run will not start until you delete it" (replaces `the next run removes it`) (D4)

## 3. Tests (fake `ho` and `claude`, temporary folders only)

- [x] 3.1 STOP created during a serial run: the run ends with 0, `STOP` is gone, console line and `stop` event with
      `consumed: true`; the next `run --once` starts its step
- [x] 3.2 STOP with two parallel sessions: the file stays while they run, is gone after the run ends
- [x] 3.3 STOP during a goal run: goal ends `stopped`, file gone; STOP while waiting for a machine slot: file gone
- [x] 3.4 STOP that cannot be removed (patched `unlink` raising `OSError`): problem line, exit 0
- [x] 3.5 WRAP_UP: gone after the wrap-up end and after STOP wins (existing tests extended)
- [x] 3.6 Left-over `STOP` at start of `run`, and left-over `WRAP_UP` at start of `run --once`: the line names the
      file, its time (set with `os.utime` / the request JSON) and the delete hint, no `claude` call, exit 0, file still
      there, `stop_signal_left` logged; both files present: two lines, `STOP` first
- [x] 3.7 `dry-run` with a left-over `STOP` and a candidate: the line, `Would not start`, the candidate list; file,
      state and run log unchanged
- [x] 3.8 `status` with a left-over `STOP` / `WRAP_UP` and no live run; with a live run (fake lock PID) and `STOP`
- [x] 3.9 Adapt tests that created `STOP` before a start through `main` (for example
      `test_keep_awake.py::test_stop_file_stops_the_keeper`) and the stale-`WRAP_UP` tests in
      `test_owner_wrap_up.py` to the new behaviour, keeping what they check (design D5)

## 4. Docs and finish

- [x] 4.1 `radark/README.md`: Pause / stop (STOP is removed when the run ends on it; a left-over one stops the next
      start with the named line), Wrap up on demand (replace the "is removed ... and the run goes on" sentence), the
      `status` lines, the run-directory file list
- [x] 4.2 `docs/setup.md`: the pause / stop paragraph (STOP works once; a left-over file is named at start, delete it
      to run)
- [x] 4.3 Check that nothing private lands in the repository (no owner paths, product or pipeline names, hub or run
      excerpts; neutral names only)
- [x] 4.4 Full suite: `radark-test-slot python -m pytest radark/tests`; failing or flaky tests per hub `AGENTS.md`
      section 10, reported in the result
- [x] 4.5 Commit locally (no push, tag, release or reinstall), citing HO-20261128-zqlv
- [x] 4.6 `ho done HO-20261128-zqlv -m "<WRAP_UP finding with code location, chosen start behaviour, change name,
      commit IDs, test counts, failing/flaky tests>"` — the last step
