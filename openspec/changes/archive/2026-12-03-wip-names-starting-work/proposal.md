# Proposal

Handover: HO-20261202-medx (backlog item RB-051, reported in HO-20261202-7siw).

## Why

`radark/tests/test_parallel.py::test_idle_ask_next_to_a_long_apply` failed once in the full suite (the idle ask's
prompt lacked the `Work in progress right now` line) and passes alone and with its own file.

Cause (found in the propose session): a **real race in the dispatcher**, not only in the test. In the parallel loop
the main thread launches `app`'s worker (`start_work` appends the `Work` and starts its thread) and, in the next
iteration, launches the idle ask while `app`'s repository is busy. The work-in-progress list `Dispatcher.wip()` is
read only from `_sessions`, and a worker is entered there only when its thread reaches `session()` (after taking the
big lock and running the candidate's preparation). Both worker threads then compete for the lock; when the idle ask
takes it first, its prompt is built with an empty work-in-progress list. Under full-suite load this order happens. The
same gap exists for the goal check (`goal_check` prompt and its `if self.wip()` "ran next to work" decision) and for a
worker between two sessions of one item (e.g. after its work session, during checks or a resume).

So the product prompt can tell the product team that nothing runs while `app` is already started; the product team
may then hand over or start work that touches the same handover. The spec already requires the prompt to name the
work in progress.

## What Changes

- A launched worker carries its planned work (team, handover, title, phase) from the moment it is launched
  (`launch`/`start_work`), not from the moment its session starts.
- `wip()` names every other live worker of the parallel loop: the running session's record when one runs, otherwise
  the planned record, until the worker has ended. Whole-hub steps (idle ask, goal check) without a running session
  carry no planned record and are not named (as before, a running idle ask or goal check session is named by its
  session record).
- The flaky test is kept as it is (it now holds by construction), and a new test forces the bad order: `app`'s worker
  is held before its session starts until the idle ask's session has started; the idle prompt still names `app`'s
  handover. Checked once by hand that the forced test fails without the fix.
- The same forced order is checked for the goal check (its prompt names the starting work, and the "ran next to
  work" decision sees it).
- No retries, no skip, no xfail, no larger sleeps (hub AGENTS.md §10).

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `harness-dispatcher`: requirement "Whole-hub steps while sessions run" — work in progress includes work that has
  been started but whose session has not begun yet (or is between two of its sessions).

## Impact

- `radark/__main__.py`: `Work` (planned record), `start_work`/`launch` callers in the parallel loop, `wip()`.
- `radark/tests/test_parallel.py`: forced-order tests.
- Behavior: the idle ask and goal check prompts name a just-started work reliably. A product-code bug fix, so the
  running pipelines get it with the owner's next install (no reinstall from a session).
