# Proposal

Handover: **HO-20261201-k3y5** (backlog item RB-039, from `radark-product`): a goal run keeps paused work paused and
ends with a goal check.

## Why

A goal run selects work exactly like a normal run: the goal text can say "pause the other work", but the dispatcher
does not know which items that means. In a real urgent goal run, an `apply` session of a non-goal item, which the
owner had stopped with `wrap-up`, was resumed by the dispatcher on its own three times, each time while the goal's
own item waited for the owner or had just finished. The owner had to stop it each time (and `wrap-up` also ended
the run). With `parallel_sessions = 1` such a resume holds the goal's next step for up to an hour.

Three gaps cause it:

1. There is no way to mark an item **paused** for a goal run, so nothing keeps it from being started or resumed.
2. An item the owner **wrapped up** carries a resume record (cause `owner_wrap_up`), and the next run resumes it
   first thing, goal run or not.
3. When the goal's work is done, the goal check runs only when *no* candidate is left, so the run first works
   through every other candidate instead of ending with a goal check.

## What Changes

- **Marking work paused** (both forms are plain text the owner and product already write):
  - the owner writes a line `Paused: <handover IDs>` in the goal file (or appends it with `radark note`); removing the
    line removes the pause, the file being re-read between sessions as today;
  - the product team returns the list in its goal-check verdict: the verdict gains two optional lists, `paused` and
    `goal_work`, of handover IDs; the latest valid verdict sets product's lists.
- **Paused items get no session while the goal runs:** no new phase session, no review or archive, no resume after a
  time limit, an interruption, a wrap-up or a denial, and no owner-answer resume (the answer is kept for later). A
  session already running is not cut. Paused items do not count as candidates, so the goal check runs when only
  paused work is left.
- **Wrapped-up items are not auto-resumed in a goal run** unless the goal text, product's `goal_work` list or the
  product team's own handovers of this run name them as goal work.
- **Goal work first, then a goal check:** in a goal run, goal-work candidates are picked before other candidates;
  when a goal-work session has ended since the last goal check and no goal-work candidate is left, the next step is a
  goal check, before any other work. A `complete` verdict ends the run as today, so no paused or other item is
  started after it.
- **Visible:** one console line and run-log event per skipped item (`paused by goal`, or `wrapped up by the owner,
  not goal work`); the plan mode and `status` list paused and held items as such, not as next steps; `goal.json`
  records the paused and goal-work lists.
- Without a goal file nothing changes.
- Docs (`radark/README.md`: goal run, wrap-up on demand, resumes) describe how to mark an item paused and what the
  dispatcher does with it.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `harness-dispatcher`: new requirements for marking work paused, paused and wrapped-up work in a goal run, goal work
  first with a goal check when it is done, and reporting paused work; "Goal check" gains the optional `paused` and
  `goal_work` lists in its verdict and the prompt text about them.

## Impact

- `radark/select.py`: candidates carry whether they are goal work; paused and held items are filtered out with a
  reason.
- `radark/__main__.py`: the goal run computes the paused and goal-work sets (goal file, last verdict, the product
  team's handovers of the run), filters candidates and owner-answer resumes, orders goal work first, runs the goal
  check when goal work is done (serial and parallel loops), logs and prints skips, `goal.json` fields, plan mode and
  `status` output.
- `radark/state.py`: `GoalRun` keeps the product's lists and the skip notices; `goal.json` gains `paused` and
  `goal_work`.
- `radark/prompts.py`: `GOAL_SCHEMA` gains `paused` and `goal_work`; the goal-check prompt explains them and lists the
  current ones.
- `radark/forecast.py`: the plan leaves paused and held items out of its steps and names them.
- Tests: new `radark/tests/test_goal_paused.py`, plus `test_goal.py`, `test_forecast.py`, `test_prompts.py` where
  needed; fake `ho` and `claude`, temporary folders only.
- `radark/README.md`. No new configuration or CLI option; the run log gains `goal_paused_skip`.
