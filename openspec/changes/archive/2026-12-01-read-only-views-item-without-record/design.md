# Design

Handover: HO-20261201-o356 (RB-042).

## Context

`Dispatcher.holds(scan)` returns item → waits, including delegated waits found from the inboxes and `ho show`
results it fetched (`self._fetched`). `update_holds` (loop only) creates a record for a delegated item without one,
with `delegating_team(hid)` as its team. The read-only views call `holds` (or the goal skips) but not
`update_holds`, so an item can be held or paused with no record:

- `dry_run`: `d.state.get(hid).get('team')` → `AttributeError` when the record is missing.
- `paused_lines`: `(d.state.get(hid) or {}).get('team') or '?'` → no crash, but `?`.
- `status` reads `state.json` only (`result_hold_status`, `sender_hold_status`, `goal_status`): an item without a
  record is not in that file, so it cannot crash there; it is listed once the loop has created the record.
- `plan` takes its team from the candidates (`forecast`), which carry it.

## Decisions

### D1 — One helper for an item's team in the read-only views

`Dispatcher.item_team(hid) -> str | None`: the record's `team` if there is a record with one; else
`delegating_team(hid)` (the team whose `action_required` list from the same fetch contains the item: for a delegated
hold, the team that took the item and delegated it); else, from the fetched `ho show` of the item, its first
recipient that is a configured team (for a paused item that is not in any fetched inbox); else `None`. Callers print
`?` for `None`. It reads only data the call already fetched: no extra hub call, no record created, nothing saved.
`update_holds` keeps using `delegating_team` (unchanged behaviour).

*Assumption (no user to ask):* for a paused item the "recipient team" the handover asks for is the configured team
the item is addressed to and in whose inbox it is to act; the inbox is checked first because it is the team that
would get the session, the `to` list only as a fallback.

### D2 — No crash on a missing record

`dry_run` uses `d.item_team(hid)` for the held line. A sweep of `state.get(...)` on the paths of `dry-run`, `plan`
and `status` replaces any unguarded `.get` on the result by `(… or {})` or by `item_team`. Paths only the loop takes
(where the record exists by construction) are left alone. The record-less case of `paused_lines` uses the same
helper.

### D3 — `status` stays record-based

`status` needs no `ho` and no lock (machine-wide D9), so it cannot read the hub to find a team. It keeps listing
what is in `state.json`; a test pins that a state file with records missing `team` or `waiting_for` entries of an
unexpected shape gives no crash. *Assumption:* the handover's "`status` with such items" is satisfied by "no crash and
the record's team"; an item the loop has not yet seen has no line in `status`, as before.

### D4 — An unexpected exception is never silent

`main` wraps the command dispatch (after argument parsing) in a guard: an `Exception` that is not already handled
(`HoError`, `ConfigError`, `MachineError`, `KeyboardInterrupt` keep their handling; `SystemExit` passes through)
prints `radark: internal error in <command>: <ExcType>: <message>` and the traceback (`traceback.print_exc()`) to
stderr, flushes both streams, and returns 1.

Why the console script printed nothing is not known yet. Apply first reproduces it with a subprocess of the console
entry point (`python -c "from radark.__main__ import main; ..."` and, when available in the test venv, the `radark`
script) against a fake hub, and checks the candidates: stderr replaced or lost (the `Tee` of `tee_console` is only
for `run`/`once`; the `reconfigure(errors="replace")` of both streams), output buffering of a piped stdout lost on an
abnormal exit, or the caller's capture. The guard plus explicit flush covers the first two; if the cause turns out
to be outside radark (the caller's capture), the `ho done` result says so, and product records it separately as the
handover allows.

## Risks

- The guard must not swallow `SystemExit` from `argparse` or change exit codes of handled errors: tests pin exit 2 for
  a configuration error and 0 for a normal `dry-run`.
- `item_team` relies on `_fetched` from `holds`; `paused_lines` runs after `holds` in `dry_run`, so the data is there.
  Without fetched data it falls back to `None` → `?`, never an exception.

## Apply notes

- **Cause of the silent exit (task 2.1).** Reproduced the crash with the code before this change (a subprocess of
  the entry point, fake hub, fresh run directory, stdout and stderr captured apart): exit 1 and the full
  `AttributeError` traceback on stderr; the same through `python -c "...main()"` with an injected exception. The
  console script installed on the test machine is an older release without the delegated hold and exits 0 on the
  same hub. So radark itself never dropped the message: nothing in it replaces or silences stderr on that path
  (`tee_console` is not used by `dry-run`, `reconfigure(errors="replace")` keeps the text). The silence came from
  the caller's capture (for example only stdout read, or stderr lost by the shell wrapper). The guard of D4 still
  makes the failure explicit with its own one-line message on stderr and flushes both streams.
- `item_team` reads `_fetched` or, after `snapshot` consumed it, `_seen` (the last `fetch` of the same call):
  `paused_lines` runs after `plan` in `dry_run`, when `_fetched` is already `None`.
- Sweep (D2): the dry `Would finish:` line in `Dispatcher.plan` now guards its record too; `forecast` and `select`
  already read records with a fallback; `status` reads `state.json` with its own guards (pinned by a test).
- `main` now parses the arguments and calls `command(args, argv)` inside the guard; the error line names
  `args.command` (`run` for `run --dry-run`).
