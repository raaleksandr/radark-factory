# Tasks

Handover: HO-20261201-k3y5 (RB-039). Archiving the change and syncing its specs are a separate phase after the author
closes the handover; they are not tasks of this change. `ho done` is the last step of apply.

Constraint from the handover: running pipelines must not be disturbed — no reinstall, no change to the installed
version, no writes to any real run directory or hub; tests run in temporary folders only, with the fake `ho` and
`claude`. Commits stay local (no push, tag or release). Nothing private lands in the repository (no owner paths,
pipeline or product names, hub or run excerpts); examples use `product`, `app`, `backend`.

## 1. Paused and goal-work sets

- [x] 1.1 Add a parser for `Paused:` lines (after optional `-` / `*` list marks, case-insensitive) that returns the
      full handover IDs on them, and one that returns the IDs mentioned in the goal text outside those lines (design
      D1, D2); unit tests in `radark/tests/test_goal_paused.py` (list marks, several IDs per line, several lines, text
      around the IDs, no IDs)
- [x] 1.2 `prompts.GOAL_SCHEMA`: add optional `paused` and `goal_work` arrays of strings (not in `required`);
      `parse_goal_verdict` keeps them when they are lists of strings and drops them otherwise; a verdict without them
      stays valid (design D1, Migration); tests
- [x] 1.3 `GoalRun` (`radark/state.py`): product's `paused` / `goal_work` lists (replaced by each valid verdict that
      has them, kept otherwise), `goal_work_ended`, the time of the last goal check, and the set of skip notices
      already printed; `goal.json` gains `paused` (ID → source) and `goal_work`; older files read as empty (design D1,
      D5, D6)
- [x] 1.4 `Dispatcher.goal_skips()`: handover ID → (reason, source) for paused items (goal file, verdict) and for
      wrapped-up items (`resume_after_timeout.reason == "owner_wrap_up"`) that are not goal work; `goal_work_ids()`
      from the goal text, the verdict lists (`goal_work`, IDs inside `done` / `left` elements) and `goal_handovers()`;
      a pause wins over goal work (design D2, D3, D4)

## 2. Selection

- [x] 2.1 `select.candidates()`: optional `skip` mapping; skipped items yield no work, review or archive candidate
      (including resume candidates); `Candidate` gets `goal_work: bool`; no change when `skip` is None (design D3)
- [x] 2.2 `Dispatcher.plan()`: in a goal run pass the skips, mark goal work, and order goal work first (stable) (design
      D5); without a goal call it exactly as today
- [x] 2.3 Owner-answer resumes (`owner_answers()`) skip paused items in a goal run and keep the answer; the denial retry
      decision skips an item that became paused (design D3)
- [x] 2.4 `loop_serial()` and `_loop_parallel()`: when `goal_work_ended` is later than the last goal check and no
      goal-work candidate is selectable, run a goal check (cause `goal_work_done`) before other candidates; record
      `goal_work_ended` when a goal-work session ends; keep the existing end and `_goal_wait_hub` rules (design D5)

## 3. Prompt and visibility

- [x] 3.1 `prompts.goal_check_prompt`: the block on `paused` / `goal_work`, the current lists, the wrapped-up items
      held, and the request for complete lists (design D7); tests in `radark/tests/test_prompts.py`; update the
      golden prompt files if `test_workflow_golden.py` covers the goal check
- [x] 3.2 Console skip line and `goal_paused_skip` event once per item until it was runnable again; goal-check line and
      `goal_check` field `cause: "goal_work_done"` (design D6)
- [x] 3.3 Plan mode and dry-run (`radark/forecast.py` and its caller): skipped items are not steps; `Paused by goal:`
      list after the steps (design D6); tests in `radark/tests/test_forecast.py`
- [x] 3.4 `status`: paused and held items of a running goal run from `goal.json`; goal report: `Paused (not run)`
      section (design D6)

## 4. Tests (fake `ho` and `claude`, temporary folders only) — `radark/tests/test_goal_paused.py`

- [x] 4.1 Goal file pauses item X (with a pending timeout resume record) and names goal item Y → Y runs, X gets no
      session (no fresh and no `--resume` call) for the whole run; console skip line once; `goal_paused_skip` once
- [x] 4.2 Goal check returns `paused: [X]` → X not started afterwards; a later verdict without X in `paused` → X runs;
      a verdict without the field keeps the pause
- [x] 4.3 Item stopped by wrap-up on demand (record with `owner_wrap_up`), then a goal run not naming it → no session
      for it; the same with the item named in the goal → resumed with the wrap-up message; a run without a goal →
      resumed as before
- [x] 4.4 Goal check verdict `complete` after the last goal-work session while a non-goal candidate exists → the run
      ends `complete`, no session for that candidate; with `continue` → the non-goal candidate runs
- [x] 4.5 Goal-work candidate picked before a newer non-goal candidate; with `parallel_sessions = 2` the goal check
      after goal work is done runs before an other candidate starts
- [x] 4.6 Owner answer to a paused item's escalation is not delivered during the goal run
- [x] 4.7 Without a goal: the same hub (including a `Paused:` line in a handover body) gives the same selection as
      before; existing goal tests pass unchanged or are updated only where the new rule is the intended behaviour
      (note each such update in the implementation notes)
- [x] 4.8 Run the full suite `python -m pytest radark/tests`; all pass; a failing or flaky test is handled per hub
      `AGENTS.md` §10 and reported in the `ho done` message

## 5. Docs and report

- [x] 5.1 `radark/README.md`: in *Goal run* how to mark an item paused (goal-file line, `radark note`, the verdict
      lists), what goal work is, goal work first and the goal check when it is done, the skip line and event; in the
      wrap-up-on-demand and resume descriptions that a goal run does not resume wrapped-up non-goal items; neutral
      examples only
- [x] 5.2 Check the diff holds nothing private; commit locally citing HO-20261201-k3y5
- [ ] 5.3 `ho done HO-20261201-k3y5 -m "..."` with: how "paused" is marked, what the dispatcher does with paused and
      wrapped-up items and at goal end, the change name, the commits and the full-suite counts; then `ho sync`

## Workflow follow-up

- Archive the change and sync the `harness-dispatcher` spec in the archive phase, after the author closes the handover.

## Notes (assumptions taken without an owner to ask)

- Pause marks: goal-file `Paused:` lines and the verdict's `paused` list; no hub tag, since `ho` sets tags only at
  creation (design D1).
- Full handover IDs only; short IDs are not resolved (design D1).
- Product's latest valid verdict replaces its lists; the owner's goal-file lines are separate (design D1).
- A pause wins over a goal-work mention (design D2).
- Owner answers to paused items are held until the pause ends or the goal run ends (design D3).
- The wrap-up rule covers a wrap-up done in any earlier run (design D4).
- No goal check at the very start of a goal run when no goal work is known; the cockpit page is unchanged (design,
  Non-goals).

## Implementation notes

- Selection: `select.candidates(skip=..., skipped=...)` leaves paused items out and returns what they would have been;
  `select.ordered` puts `goal_work` candidates first (stable), which is a no-op without a goal (all false).
- The product team's handovers of the run come from the loop's own `ho list --from` scan (`update_holds`), so a goal
  run makes no extra `ho` call per iteration; `plan` and the dispatcher's other callers read them once when needed.
- `GoalRun.checked_at` is set when a goal check starts (restored when it ends at a usage limit or is interrupted), so a
  goal-work session that ends while a check runs next to it still leads to one more check.
- Parallel loop: when goal work is done and the product team's repository is busy, the loop waits instead of starting
  other work (decision: "the next step is a goal check" also with parallel sessions).
- Denial retry of an item that became paused: no retry; the end is handled as without the retry (an owner
  escalation), since the retry is the only step it would get. Assumption, as no owner was available.
- Wrapped-up items held by a goal run appear in `goal.json` `paused` with the source `wrap-up`.
- `dry-run` is read-only also for the new lists: it writes no `goal.json` and logs no skip.
- 3.1: `test_workflow_golden.py` renders the goal check without a pause block (the new `pauses` argument defaults to
  empty), so no golden file changed.
- 4.7: no existing goal test needed a change.
- 4.8: full suite 1238 passed (12 min 14 s); no failing or flaky test.

