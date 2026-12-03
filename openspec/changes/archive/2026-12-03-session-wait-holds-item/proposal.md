# Proposal

Handover: **HO-20261203-sjqi** (backlog item RB-053, from `radark-product`): a session that only waits for another
handover is held, not counted as no progress.

## Why

The dispatcher holds an item only when its team delegated work with `ho new … --ref` or named its own new handover
on the item. A team that keeps an item open on purpose until something else happens (a handover of another team is
closed, a time comes, the next goal check) has no way to say so: the dispatcher selects the item again, each session
finds nothing to do and counts as "no progress", and after `no_progress_limit` sessions the item is STALLED and
escalated to the owner — a false alarm and wasted sessions. RB-054 (goal ordering that holds and lifts by itself)
needs the same conditions, so they must be a small reusable grammar, not a goal-specific rule.

## What Changes

- **Machine-readable wait:** a work-item session MAY end its final message with one line `WAITING: <condition>`.
  The dispatcher reads the last such line of the session's final result (like `BLOCKED:` and `CHANGE:`).
- **Wait grammar** (fixed, small, documented in `radark/README.md`, reusable by RB-054 after `until`):
  - `<handover ID> closed` — the handover is closed;
  - `<handover ID> finished` (alias `done`) — every recipient's part is finished as `ho` defines it per `expects`,
    or the handover is closed with every part finished;
  - `time <YYYY-MM-DD>T<HH:MM>` (a space instead of `T` is accepted) — the local time of the dispatcher's computer
    has reached that minute;
  - `goal check` — in a goal run, a goal check has ended after the wait started.
  Keywords are case-insensitive; handover IDs are full IDs (`HO-` + date + `-` + suffix), never short ones.
- **Hold:** while the condition does not hold, the dispatcher starts no session of the waiting team for that item
  (no phase session, no review, no resume after a time limit or interruption). The session that set the wait and the
  held iterations do not count as "no progress"; the item is never STALLED or escalated for the wait itself.
- **Lift:** the hold ends when the condition holds, or when the item's sender returns it to the team after the wait
  started; the item is then selected as before.
- **A wait that goes wrong** is escalated to the owner (the only case the owner hears of): the awaited handover has a
  declined recipient part, or it was closed with an unfinished part (a force close). The hold ends and the item is
  escalated with the reason `wait went wrong: <condition>: <what happened>`.
- **Invalid wait** (bad grammar, unknown handover, the item itself, `goal check` outside a goal run): reported on the
  console and in the run log (`invalid_wait`), no hold, and the session counts as usual — so an invalid wait never
  holds forever.
- **Visible:** console `<item> (<team>) held: waits for <condition>` when the hold starts, `<item> (<team>): <condition>
  holds; selectable again` when it lifts; run-log events `waiting_on_condition` / `wait_lifted` / `wait_went_wrong`;
  `dry-run`, `status` and the plan mode list the held item and its condition.
- **Prompts:** the apply (new and returned), act and review prompts gain one core-owned sentence telling the session
  to end with `WAITING: <condition>` when it only waits, with the grammar in brief.
- The `ho` CLI is not changed: the wait is kept in the dispatcher's state; conditions are evaluated with the existing
  `ho show --json` / `ho list --json` fields.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `harness-dispatcher`: new requirements *Waiting for a condition*, *Wait conditions*, *A wait that goes wrong*,
  *Invalid wait*, *Reporting a waiting item*, *Wait line in work prompts*; *Selecting the next work item* and
  *Session outcome* skip and do not count items held by a wait.

## Impact

- New `radark/waits.py`: parsing the `WAITING:` line and the condition grammar, evaluating a condition (met, unmet,
  wrong, invalid) from hub data — shared with RB-054.
- `radark/__main__.py`: storing the wait in the item's record after a session, hold bookkeeping, console and run-log
  lines, escalation of a wait that went wrong, no "no progress" count, `dry-run` / `status` lines.
- `radark/select.py`: held-by-condition items are not candidates.
- `radark/prompts.py`: the core-owned wait sentence.
- `radark/forecast.py`: a handover condition is lifted by a predicted step that finishes or closes that handover; time
  and goal-check waits stay held in a prediction, with a note.
- `radark/README.md`: the wait grammar with neutral examples.
- Tests: new `radark/tests/test_condition_wait.py` (fake `ho` and `claude`, temporary folders only), prompt tests.
- No new configuration, CLI option or `ho` change.
