# Tasks

Handover: HO-20261201-o356 (RB-042). Archiving the change and syncing its specs are a separate phase after the author
closes the handover; they are not tasks of this change. `ho done` is the last step of apply.

Constraints from the handover: tests use the fake `ho` and `claude` and temporary folders only; commits stay local
(no push, tag, release or reinstall); nothing private lands in the repository (no owner paths, hub or run excerpts);
examples use `product`, `app`, `backend`. radark-handover is not changed. The known separate failure RB-043
(`test_cockpit_now.py::test_probe_readonly_held_free_and_missing` under a Windows venv Python) is not fixed here;
only report it if seen.

## 1. Item team without a record

- [x] 1.1 `Dispatcher.item_team(hid)`: record team, else `delegating_team(hid)`, else the first configured recipient
      from the fetched `ho show`, else `None` (design D1); no hub call, no record created
- [x] 1.2 `dry_run`: the held line uses `item_team` (`?` for `None`); `paused_lines` uses it for an item without a
      record
- [x] 1.3 Sweep the `dry-run`, `plan` and `status` paths for `state.get(...)` results used without a fallback; guard
      them (design D2)

## 2. Unexpected error never silent

- [x] 2.1 Reproduce the silent exit 1 of the console script with a subprocess test against a fake hub; record the
      cause in the design notes (design D4)
- [x] 2.2 Guard in `main`: an unhandled `Exception` prints `radark: internal error in <command>: <type>: <message>`
      and the traceback to stderr, flushes, returns 1; handled errors and `SystemExit` keep their codes

## 3. Tests (`radark/tests/test_read_only_views.py`)

- [x] 3.1 Fresh run directory (no `state.json`): `product` acknowledged O naming H (to `app`, pending, no `--ref`);
      `dry-run` and `run --dry-run` exit 0 and print `Held (waits for a handover's result): O (product) waits for H
      (delegated, app, pending)`; no `state.json` is written
- [x] 3.2 Goal run dry-run with a paused item without a record: the `Paused by goal:` line names its recipient team,
      not `?`
- [x] 3.3 `plan` with the same hub: exits 0 and leaves the held and paused items out of the steps; `status` with a
      state file whose records lack `team` or have odd `waiting_for` entries: exits 0
- [x] 3.4 An injected exception in `dry_run` (monkeypatched) gives exit 1 and the `radark: internal error in dry-run`
      line plus a traceback on stderr, also through a subprocess of the entry point; a configuration error still
      exits 2

## 4. Finish

- [x] 4.1 `radark/README.md`: mention the internal-error line if the README describes exit codes; otherwise nothing
- [x] 4.2 Full suite passes: `radark-test-slot python -m pytest radark/tests` (failing and flaky tests per hub
      AGENTS.md §10; report RB-043 if seen)
- [x] 4.3 Commit locally citing HO-20261201-o356; `ho done HO-20261201-o356 -m "<summary, incl. the cause of the
      silent exit>"`
