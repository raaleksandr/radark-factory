# Design

Handover: HO-20261128-zqlv (RB-036).

## Context

The owner steers a run through files in the run directory: `PAUSE` (wait while it exists), `STOP` (end between
steps, running sessions finish first) and `WRAP_UP` (wrap-up on demand). `STOP` is read in three places of
`radark/__main__.py`: `Dispatcher.ending()` (why no new session may start), `Dispatcher.end_run()` (the end of the
parallel loop) and `Dispatcher.loop_serial()` (before every step). The last two print `STOP file found; exiting.`,
drop the wrap-up files and return 0 (a goal run ends `stopped`); neither removes `STOP`, so every later run of the
configuration exits at once on the same file.

`WRAP_UP` (finding requested by the handover): already used up once obeyed — `owner_wrap_up_end()` (around line
872-882) calls `drop_wrap_up_files()`, and the two `STOP` paths drop it too (STOP wins, owner-wrap-up-on-demand D8).
At start `clear_stale_wrap_up()` (around line 688, called in `main` after `recover()`, around line 3672) removes a
left-over `WRAP_UP` and `wrap-up-request.json`, notes it and lets the run go on. `wrap_up_status()` says `the next run
removes it`.

## Goals / Non-Goals

**Goals:** a stop the owner asked for works exactly once (`STOP` removed when obeyed, `WRAP_UP` stays so); a signal
file present at start is never deleted by the engine on its own and never obeyed silently: it is named with its time,
the question whether it is left over, and how to clear it, in the start output, in `dry-run` and in `status`.

**Non-Goals:** deleting signal files older than the run start (rejected by the owner: it would erase a stop the owner
meant); a new subcommand to clear signals; any change to `PAUSE` (it is a state, not a one-shot signal: the owner
removes it to resume); the cockpit (it already shows a pending wrap-up; a left-over signal there can be a later item).

## Decisions

### D1 — One helper obeys STOP and uses it up

A new `Dispatcher.obey_stop()` replaces the duplicated blocks in `end_run()` and `loop_serial()`: it removes `STOP`
(`unlink(missing_ok=True)`), drops the wrap-up files as today, writes the run-log event `stop` with
`consumed: true` (or `consumed: false` and a problem line `! could not remove STOP: <error>` when the removal fails),
prints `STOP file found; removed it, exiting.` and returns the run's code (0; a goal run `end_goal("stopped", ...)`).
`ending()` keeps only reading the file (it decides that no new session starts; the run then ends through `end_run()`,
which obeys and removes it once the last session has ended). Every path where the run ends because of `STOP`
(including a machine-slot wait and a `PAUSE` wait, which return to the loop that checks `STOP`) goes through
`obey_stop()`; the apply phase checks this with a grep for `"STOP"` in `radark/__main__.py`.

The file is removed when the run *ends* because of it, not when it is first seen: while running sessions finish, the
file stays, so `status` and the owner can see that a stop is pending. A `STOP` the owner creates again after the
removal, while the process exits, is left over and is caught by D2 at the next start — that is the intended safety
net, not a race to fix.

### D2 — A signal present at start: named, left in place, the run ends before its first step

Chosen behaviour (the handover leaves it to us, "never silent"): **the run still stops on it**, without deleting
it. Reasons: with D1 a left-over file is no longer the normal end of a stop; it is either a file the owner created
while no run was running (a stop meant for the next run), or one a crashed or killed run could not remove. Ignoring
it could run work the owner meant to stop; deleting it is what the owner ruled out. Stopping visibly and leaving the
file is the only choice that loses no intent; clearing it is one file deletion.

The check runs in `main` for `run`, `once`, `run --once` and `run --goal` after the run lock is taken and
`recover()` has run (so a second start against a live run still gets the "already running" refusal, not a false
"left over" line), at the place of today's `clear_stale_wrap_up()`, before the goal, budget, end time and keep-awake
start. `wrap-up-request.json` (internal hook texts, not an owner signal) is still removed at start as today.

For each present file, `STOP` first, one console line (printable ASCII, so it shows the same in any console and in
`console.log`):

```
STOP from 2026-11-27 22:09 found - left from an earlier run? Not starting; the file stays. Delete <run_dir>/STOP to run.
WRAP_UP from 2026-11-27 22:09 found - left from an earlier run? Not starting; the file stays. Delete <run_dir>/WRAP_UP to run.
```

The time is local `YYYY-MM-DD HH:MM` (always with the date: a left-over file is usually from another day): the file's
modification time for `STOP`, the request time from `read_wrap_up()` for `WRAP_UP` (its modification time when the
file is not the command's JSON, as today). `<run_dir>` is the real run directory path at runtime (never in docs or
tests committed here, which use neutral placeholders). The run log gets `stop_signal_left` with `files: [{name,
time}]`. The start then ends with exit code 0: no step, no goal record or goal report, no keep-awake, no budget or
end-time start lines. Exit 0 rather than 2: the file is the owner's own signal, obeyed, not a configuration error;
the console line is what makes it visible. (Assumption recorded: 0 matches "ended by `STOP`" everywhere else.)

How to clear: deleting the file (named with its full path). No new subcommand: the owner already creates these files
by hand or with `wrap-up`, and a delete is one step in any shell or file manager.

### D3 — dry-run names it too

`dry_run()` prints the same line(s) (with `Would not start:` instead of `Not starting;`), then its usual output, so
the owner sees both the left-over signal and what a run would do after clearing it. dry-run still writes nothing (no
log event, no file removed).

### D4 — status

`status` (per configuration) shows, after the repository-conflict lines:

- a `STOP` file with a live dispatcher: `STOP requested at HH:MM: no new step starts; the run ends after the running
  sessions.`
- a `STOP` or `WRAP_UP` file without a live dispatcher: `A STOP file from 2026-11-27 22:09 exists but no run is
  running; the next run will not start until you delete it.` (same for `WRAP_UP`, replacing `the next run removes
  it`).
- a pending wrap-up with a live dispatcher: unchanged.

### D5 — Tests

Tests drive the dispatcher with the fake `ho` and `claude` in temporary folders only. Tests that today create `STOP`
before calling `main([... "run" ...])` to make a run end at once (for example the keep-awake test) now hit the start
check; they are changed to create `STOP` during the run (a fake-`claude` `touch` step or a timer, as other tests do)
or to assert the start check, keeping what they test. Tests that call `Dispatcher.loop()` directly bypass `main` and
keep working; they gain an assertion that `STOP` is gone.

## Risks / Trade-offs

- A pipeline wrapper that pre-creates `STOP` to keep runs from starting keeps working (the run ends at once, exit 0),
  with an extra console line.
- The installed engine of a running pipeline is not touched by this change (owner's release step).
