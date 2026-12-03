# Design

Handover HO-20261203-s6jc (RB-055). Decisions D1–D8, assumptions A1–A6. The dispatcher was run unattended; every
open point of the handover was decided here and is reported in `ho done`.

## Context

- The review gate (`select.review_gates`, reviewer-team-kind R6) withholds only the sender's `review` candidate.
  The sender may close the task in any other session; `request_reviews` then skips the closed task, `settle_reviews`
  and `reject` only comment on a closed task ("the task is already closed (verdict commented only)"), and the
  worker's archive candidate appears as soon as the task is closed (`_candidates`, `rec.phase == "done"` and
  `is_closed(show)`).
- `ho` has no reopen: `ho close` archives the handover; a closed handover cannot be returned. `ho new --ref` exists.
- The goal check accepts `complete` from the structured verdict without looking at the hub (`goal_check`).
- RB-053 gives a session-reported `WAITING: <ID> closed` that holds the item for that team.

## Decisions

### D1 — Detection in the review step
In `review_step`, after `process_verdicts` and before `settle_reviews`, a new `early_closes(reviews)` walks the
records with `phase == "done"` of reviewed workers (same loop shape as `settle_reviews`, reusing the iteration's
`ho show`). For a closed task with `done_at = latest_done(show, worker)`, a reviewer is *open* when it has a review
request created after `done_at` (`sel.review_requests(sent[worker], hid, reviewer)`) whose part is not answered /
declined and that is not closed, and it has no verdict newer than `done_at`. Any open reviewer → early close. The
record gets `early_close = {"done": done_at, "at": now, "by": show["from"], "mode": <D3>, "requests":
{reviewer: rid}}`; `rec["early_close"]["done"] == done_at` makes it once per `done` across restarts. Console:
`HH:MM  HO-… (app) closed by product before the verdict of app-qa (HO-…); <held: awaiting review | escalated | warn
only>`. The close time comes from the show's close event when present (`at` falls back to now).

A pure helper `sel.open_reviews(show, worker, reviewers, sent, records) -> list[{reviewer, request, state}]`
(built on `review_state`) is shared by detection, the goal guard (D6) and the prompt rule (D7).

### D2 — Name and values: `hold` | `escalate` | `warn`, default `hold`
The handover suggested `reopen`. `ho` cannot reopen a closed handover, so the engine cannot undo the close; the
honest name of the safe default is `hold` (the task is held as *awaiting review* and does not count as accepted).
No `reopen` alias (one name per behaviour). Parsed in `radark/config.py` next to `_readonly_keys`; `Team.on_early_close:
str = "hold"`; error on another kind or value (exit 2). Shown in `dry-run` / `status` next to the readonly label
(`on early close: hold`).

### D3 — Several reviewers: the strictest applies
Order `escalate` > `hold` > `warn`, among the reviewers with an open review at detection. Stored in
`early_close.mode`, so a later config edit does not change an early close already in progress (A5).

### D4 — `hold`
- **Not accepted:** `_candidates` gives no `archive` candidate for a record with an unsettled `early_close`; the
  finish without a session (profiles without archive) is skipped the same way. `select` reads only the record, so
  the rule needs no hub call.
- **Review request:** one `ho comment <request> --team <worker>` ("The task's author closed <task> before your
  verdict; your verdict is still needed and decides what happens next."), recorded as `early_close.commented`. The
  request stays open; the reviewer's candidate is unchanged.
- **Verdict comments** on the closed task: `record_verdict` already comments on the task; a failing `ho comment` on a
  closed handover is logged as a problem and does not stop the settlement (A2).
- **Settlement** (new branch at the top of `settle_reviews` for records with an unsettled `early_close`): when every
  reviewer of the worker has a verdict newer than `done` or its request is closed: all accepted (or closed without a
  verdict) → `early_close.settled = now`, console `HO-…: review accepted after the early close; the close stands`;
  any rejected → the round count of `reject` decides: at `review_rounds` → `escalate` with the reasons (as today);
  author not configured → escalate (`review rejected after an early close; author <x> is not run by this
  dispatcher`); else `hub.new(author, worker, "Rework: <title>", body, expects done, refs [task], tag
  "review-rework")` with `prompts.rework_body` (the `review_return_body` rejections plus one paragraph that the
  task was closed before its review), event `review_rework_sent`, then settled. Event `review_early_close_settled`
  with the outcome (`accepted`, `rework`, `escalated`). `review_settled = done` is set too, so the ordinary path
  never returns the closed task.
- **Why no sender session after the verdict:** the handover asked for "the sender's review of the task runs again".
  A closed task never reaches the sender's `to_review`, and the sender already accepted it; the deterministic
  follow-up in the sender's name is the closed-task form of the reviewer `return` (it reaches the worker, then the
  normal review chain incl. the sender's review of the follow-up). Recorded as decision for `ho done`.

### D5 — `escalate` and `warn`
- `escalate`: `self.escalate(task, worker, "closed before the review", question=…)` naming the task, the author and
  each open request; the existing escalation block holds the task (no archive) until the owner answers. Verdicts are
  commented only; `early_close.settled` is set at detection (the owner owns the outcome).
- `warn`: console line + event only; `early_close.settled` at detection; the task id goes to
  `early_close_notices[author]` in the state, emptied when the author's next session prompt was built (D7).

### D6 — Goal guard
- `goal_work_ids` adds the review request IDs of goal-work tasks (from the records' `reviews` entries whose request is
  still open), so the reviewer's session marks goal work done and the goal-check-when-goal-work-done rule waits for
  it.
- `goal_check_prompt(..., reviews=...)` gets a block `Open reviews of goal tasks:` with `- <task> (<worker>):
  <reviewer> <request> <state>[, closed early]` and one sentence: the goal is not complete while any of them is open.
- In `goal_check`, a valid verdict `complete` with any open review of a goal-work task (fresh `ho show` of those
  tasks) → status rewritten to `continue` for the run (the verdict logged as given, plus `goal_complete_refused` with
  the open reviews), console `    goal: complete not accepted - open review: HO-… (app-qa, HO-…)`. It then follows the
  normal `continue` path (stall counting unchanged: the reviewer's work moves the hub).

### D7 — Prompt rule for authors of reviewed tasks
A core-owned block (`prompts.open_review_rule(entries, warned)`) is appended by the prompt builders of every session
of a team that authored a reviewed task (work, review, decision, idle ask, goal check) when the configuration has a
reviewer: "Do not close a task whose review request is open; the reviewer's verdict comes first. To wait for it,
end with `WAITING: <request ID> closed`." plus the list of that team's tasks with an open review, and under `warn`
the tasks closed before their review. Built from the iteration's gates / records; no extra hub call. Not in a
profile template (core rule, like the read-only rule). Not added without a reviewer (R11 unchanged).

### D8 — `status` and history
`status` shows `closed early, awaiting review (app-qa, HO-…)` for a held record and the setting per reviewer; the
cockpit reads the new events like other review events (no new view).

## Assumptions

- **A1** The close is detected at the next review step (start of the next iteration, or right after the closing
  session in the parallel loop); between the close and detection no archive candidate can be selected, because the
  archive candidate is built in the same iteration after the review step.
- **A2** `ho comment` on a closed (archived) handover: the apply phase checks it against the fake `ho` and the
  installed `ho`; if refused, the verdict stays in the review request and run log, and the console line names it.
- **A3** A task closed before the review request was sent stays unreviewed as today (R2). In the serial loop the
  request is sent in the step right after the `done`, so this needs a parallel session closing it in between; making
  it an early close would also send requests for old closed tasks when a reviewer is added to an existing pipeline.
- **A4** No `ho` change is requested: the engine-side guard is complete without it; a refusing `ho close` is the
  handover team's call and can be asked later.
- **A5** A config edit of `on_early_close` applies to early closes detected after the edit.
- **A6** `review_rounds` counts rejections per reviewer on the original task; the follow-up task counts its own
  rounds.

## Risks / Trade-offs

- Holding the archive keeps a technical team's change unarchived while the reviewer works — intended; it lifts by
  itself on the verdict.
- An archive after a rejected-and-reworked early close archives the first change before the rework change exists;
  accepted: the rework is a new task and a new change.

## Migration

No migration: `on_early_close` missing means `hold`; records without `early_close` behave as before. Existing
pipelines with reviewers get the stricter default (the owner's stated goal).

## Apply notes (decisions taken while implementing)

- **A2 checked:** the installed `ho` refuses `ho comment` on a closed handover (exit 3, code `archived`: "closed and
  archived; it accepts no further actions"). The fake `ho` now does the same. `record_verdict` therefore closes the
  review request even when the task takes no comment (one problem line naming it), and keeps the verdict, its reasons
  and its time in the record's `reviews` entry; the early-close settlement reads the verdict from the task's comments
  when there is one, else from that entry. Before this change a verdict on a closed task was retried every iteration.
- **D1 order:** `early_closes` runs first in the review step, before `process_verdicts`: a request the reviewer
  answered but whose verdict the dispatcher has not yet recorded on the task counts as open, because the author could
  not see the verdict when it closed the task.
- **A3 by time:** only reviews whose request was created before the task's latest close event count, so a task
  auto-closed at the `done` (and reviewed as before, R2) is no early close.
- **A7 (D7):** the open-review rule is added only when the team has something to wait for (an open review of a task
  it authored, or a `warn` notice); prompts of a team with nothing open stay unchanged. The author is taken from the
  task (`ho show`'s `from`, kept as `author` in the record when the review request is sent).
- **D8:** `status` prints the `Review:` lines (with `on early close: <mode>`) next to the held items.
