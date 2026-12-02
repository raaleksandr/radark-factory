# Design

Handover: HO-20261202-medx.

## Context

Parallel loop (`Dispatcher.loop_parallel`): the main thread holds the big lock, picks work and calls
`launch(kind, team, handover, fn, *args)` → `start_work`, which creates a `Work`, appends it to `self.workers` and
starts a thread whose body takes the lock and runs `fn`. A session is entered in `self._sessions` (and `ctx.info`)
inside `session()` and removed when it ends. `wip()` returns the other entries of `_sessions`.

Race: after launching `app`, the main loop's next iteration sees `app`'s repository busy and no other candidate, and
launches the idle ask. Which worker thread takes the lock first is not defined. If the idle ask's thread does, it
builds its prompt with `wip() == []`. The test's fake `app` session waits for the idle ask to finish, so it is long,
but its *registration* is not guaranteed to precede the idle prompt. Under load the bad order shows up.

## Decisions

### D1 — Planned record on the worker (fix in the product code)

`Work` gets `planned: dict | None` — `{team, handover, phase, title?}` of the work it was launched for. It is set by
`start_work` from a new optional argument, before the thread starts, so it is visible to every later reader under the
lock:

- `work` (a candidate): team = `cand.team`, handover, phase = `cand.phase`, title = `cand.title`.
- `answer` (owner answer resume): team = `link["team"]`, handover = `link["handover"]` (the hid launched with), phase =
  `link.get("phase") or "apply"` (as `resume_with_answer` uses), title from the state record if any.
- `idle`, `goal`: no planned record (whole-hub steps; their own session is still named via `_sessions` when it runs,
  as before).

Alternative rejected: register in `_sessions` at launch. `_sessions` also drives `_running` (suspend) and the
"N running" count of the start line; a not-yet-started session must not be counted as running there.

Alternative rejected: make the idle ask wait until all launched workers registered. Adds a wait/coupling between
workers and does not cover the gap between two sessions of one worker.

### D2 — `wip()` from the workers

`wip()` returns, for every worker in `self.workers` other than the current context and not `done`: its `info` (running
session) if set, else its `planned` record if set; workers with neither are skipped. Entries of `_sessions` that
belong to no worker (the serial path) are kept as before, so the serial loop behaves as today (there `wip()` is empty
anyway: one session at a time). Order: launch order of the workers.

Assumption (made unattended, no sender decision needed): a worker between two of its sessions (e.g. after its work
session, during checks or before a resume) is still work in progress and is named with its planned record. The spec
text "work in progress" covers it, and the repository is busy for selection in that state as well (`busy()` uses the
workers too).

### D3 — Tests: force the bad order, no timing

New test(s) in `radark/tests/test_parallel.py`:

- `test_idle_ask_names_work_not_yet_in_session`: same setup as `test_idle_ask_next_to_a_long_apply`; the dispatcher's
  `run_candidate` is wrapped (monkeypatch on the instance) so `app`'s worker, before calling the real one, releases
  the big lock (`with d.lock.released()`) and waits on a file the fake product `claude` touches as its first step
  (`idle.started`), with a timeout that fails the test rather than passing silently. So the idle ask's prompt is
  built strictly before `app`'s session registers. Assert the prompt contains
  `Work in progress right now (other sessions are working on it): app <A>` and the run ends cleanly. The `app` fake
  no longer needs to wait for `idle.done` in this variant (the order is enforced by the wrapper); the product fake
  still touches STOP so nothing new starts.
- The same forced order for the goal check (`goal_check` prompt names `app`, and the goal-run "waiting is no stall"
  path sees running work).
- Verified once by hand: with D1/D2 reverted, the forced idle test fails (missing line). Noted in the tasks' apply
  notes.

`test_idle_ask_next_to_a_long_apply` stays unchanged: with the fix its assertion holds in either lock order.

The wait in the wrapper is a wait on a real condition (the file), not a sleep; if the step order in `run_candidate`
needs a hub call before the session, the wrapper sits before all of it, so the gap is the widest possible.

## Risks

- Naming a planned item that then does not start a session (e.g. its preparation finds the item closed): the idle ask
  is told it is in progress for that short time. Acceptable: the repository and handover are busy for selection in
  that time too, and the next idle ask sees the current state.
