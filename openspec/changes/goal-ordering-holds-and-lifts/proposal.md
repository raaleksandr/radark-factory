# Proposal

Handover: **HO-20261203-6ptp** (backlog item RB-054, from `radark-product`): a goal's order of work holds and lifts
by itself. Builds on RB-053 (HO-20261203-sjqi, change `session-wait-holds-item`, grammar in `radark/waits.py`).

## Why

A goal often states an order ("no task of team `app` before build task X is done"). Today two gaps let that order
slip or stick:

1. A goal run starts with ordinary work. The product team gets its first goal check only when no candidate is left
   (or goal work is done), so it cannot return `paused` / `goal_work` before the first non-goal session starts — in
   the reported case a `propose` session of `app` started although the goal forbade it.
2. A `Paused:` line (or a verdict's `paused` entry) has no end condition: it holds until someone edits the goal file
   or the next verdict drops it. The owner has to remember to lift it by hand.

## What Changes

- **Opening goal check:** every goal run starts with a goal check of the product team, before any other step (owner
  answers, work items, reviews, archives), even when work is waiting. It merges with the carried-guidance check
  (one session). It does not count toward the `stalled` rule. A check without a valid verdict counts as `continue`
  without new work, and the run goes on with the goal file's pauses; a check cut by the usage limit or interrupted
  runs again (as today). A goal run without a product team is already refused before any session (unchanged).
- **Pauses with an end condition**, using the RB-053 grammar from `radark/waits.py` after `until` (no fork):
  - per item: `Paused: HO-… [, HO-…] until <condition>`;
  - per team: `Paused: team <team> [, <team>] [except goal work] until <condition>` — the team gets no session for
    any item that is not goal work; goal work of that team still runs (the default; `except goal work` may be written
    and means the same). `until` is optional here too: a team pause without it holds for the whole goal run;
  - conditions: `<handover ID> closed | finished | done`, `time <YYYY-MM-DDTHH:MM>`, `goal check`;
  - the same forms as strings in the goal-check verdict's `paused` list (backward compatible: the list stays an
    array of strings; a plain ID still means "paused for the whole goal run").
  - IDs after `until` are the condition, not paused items, and not goal work from that line.
- **Lifting by itself:** the dispatcher evaluates every pause's condition before each selection; when it holds the
  pause is lifted for the rest of the run (`HH:MM  pause lifted: <what> (<condition>)`, run-log `goal_pause_lifted`)
  and the items run as usual. A pause without `until` keeps today's meaning.
- **Invalid condition:** reported once per pause on the console and in the run log (`goal_pause_invalid`) and named in
  the goal-check prompt; the item or team stays paused as a plain pause (the safe side of the order) until the line or
  the verdict is fixed — never silently.
- **A condition that goes wrong** (awaited handover declined, or force-closed with an unfinished part): the pause is
  not lifted, it is reported (`pause went wrong: …`, `goal_pause_wrong`), and the next step is a goal check (cause
  `pause_wrong`) whose prompt names it, so the product team decides; a goal-file pause that went wrong is shown to the
  product team as one only the owner can remove (it may report `blocked`).
- **Visible:** skip lines and `goal_paused_skip` carry the condition (`paused by goal until HO-… closed`);
  `goal.json` records every pause with its condition and state; `status`, `plan --goal` and `run --dry-run --goal`
  list active pauses with their conditions and team pauses (a plan of a goal run stops at its opening goal check).
- **Prompt:** the goal-check prompt names the active, lifted, invalid and gone-wrong pauses with their conditions
  and tells the product team the new syntax.
- No `ho` change: pauses and their state are kept in the engine's goal record; conditions use existing
  `ho show --json` fields.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `harness-dispatcher`: *Goal check* (opening check, pause block), *Marking work paused in a goal run* (`until`,
  team pauses, verdict entries), *Paused work gets no session in a goal run* (team pauses, goal work of a paused
  team), *Reporting paused work* (conditions in lines and views); new *Opening goal check*, *Pause lifted by its
  condition*, *Invalid or failed pause condition*.

## Impact

- `radark/select.py`: `Paused:` line parsing returns pause entries (items or teams, optional condition); IDs after
  `until` are excluded from paused items and from goal-work mentions.
- `radark/waits.py`: reused as is (`parse`, `evaluate`, `Context`); at most a helper to split `… until <condition>`.
- `radark/__main__.py`: opening goal check at the start of a goal run; pause evaluation, lifting, invalid and
  gone-wrong handling; team pauses in `goal_skips`; console and run-log lines; `status`, dry-run, plan views.
- `radark/state.py`: `GoalRun` keeps pause entries with `since`, state and condition; `goal.json` field `pauses`.
- `radark/prompts.py`: the goal-check pause block names conditions and the new syntax; schema unchanged.
- `radark/README.md`: pause syntax with neutral examples (`app`, `backend`, `product`).
- Tests: new `radark/tests/test_goal_pause_until.py` (fake `ho` and `claude`, temporary folders only); existing
  `test_goal_paused.py` and `test_goal.py` stay green (adjusted only where a goal run now starts with a goal check).
