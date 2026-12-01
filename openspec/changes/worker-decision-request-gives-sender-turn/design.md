# Design

Handover: HO-20261201-zmgv (RB-040). No one is available to ask; every unclear detail below is decided here and
listed under *Assumptions*.

## Context

- `select.candidates()` builds work candidates from each team's `action_required`, review candidates from
  `to_review`, and archive candidates from records; `handovers_to_show()` already fetches `ho show --json` for every
  `action_required` item, so the events of a worker's open item (with `team`, `action`, `body`, `at`) are available
  at selection time.
- A sender's inbox lists a handover in `to_review` only when every recipient is finished; a worker's comment lands in
  the sender's `updates`, which the dispatcher does not read.
- `made_progress()` counts hub activity of the session's team on the handover since the session start; a session
  without progress increments the record's `no_progress`, and `no_progress_limit` such sessions stall the item.
- Holds while a team waits for another handover's result (`held_items`, `waiting_for`) already exist, with console
  lines and `waiting_for_handover` / `wait_ended` events.

## Goals / Non-Goals

Goals: a worker's decision request gives the sender the next turn for that handover; the worker is held, without
"no progress" or STALLED for that wait; the sender's answer releases the worker; a progress note changes nothing; all
of it visible.

Non-goals: a new hub state or `ho` command; reading the sender's `updates` list in general; detecting unmarked
questions in free text; requests to teams other than the handover's sender (those are new handovers, as today).

## Decisions

### D1. The signal: a marked comment (option b of the handover, with a fixed marker)

A worker asks with `ho comment <ID> -m "Decision needed: ..."`: the request is a `comment` event of a recipient team
whose body's first non-empty line starts with `Decision needed:` (case-insensitive, leading spaces and Markdown
emphasis/list marks `*`, `_`, `-`, `>` ignored). Chosen because:

- it needs no change of the `ho` contract (radark-handover is not asked for anything);
- a fixed marker makes "a comment that asks nothing" unambiguous, so progress notes never change the picking (the
  handover's last check); guessing questions from free text was rejected as fragile;
- `ho done` already means "finished, please accept"; for a finished package the prompt points the worker to `ho done`
  (the existing review is the acceptance). `ho done` for an unfinished item to get a reply was rejected: the sender
  could close it, and the dispatcher would archive unfinished work.

### D2. When a request is open

For each recipient team W of an open handover H: take W's latest request event on H. It is open if no non-`seen`
event of the sender team (`show.from`) on H has a later `at`. Any sender event ends it (comment, return, close, or
any other action), so the sender may answer however fits. A later `done`/`decline` of W removes H from W's
`action_required`, so it needs no extra rule. A self-sent handover (sender = W) never has an open request.

### D3. The sender's candidate

`select._candidates()` adds, for each open request on an item in a worker's `action_required` list whose sender is a
configured team, one `Candidate(kind="decision", team=<sender>, phase="review", recency=<request time>,
handover=H, decision_request=<request body>)` (a new field, not `return_comment`; several open requests from several recipients on H give one candidate quoting all of them). The
usual filters apply: escalated / stalled records and escalation handovers yield none, goal-run skips apply to it like
to any candidate of H, and goal work marks it as goal work.

`phase="review"` (not a new phase) keeps the session accounting of a review: the session works on the worker's record
(`run_candidate` resolves the record's team for `decision` as for `review`), its hub progress is an event of the
sender team on H, `phase_complete` counts any sender event on H after the session start (comment, return, close) as
complete, and it does not move the record's phase. `work_prompt` chooses the prompt by `kind`.

### D4. The decision prompt (core-owned)

`prompts.decision_prompt(c, goal, no_goal, profile)`: head `Handover H ("title"). Phase: review (decision request).`,
then: start and end with `ho sync`; team W asks your team, the sender, for a decision on H (the request quoted);
read the handover with `ho show H --json`; answer on the handover: `ho comment H -m "..."` with the decision or
answer, `ho return H --to W -m "..."` if the work must change, or `ho close H` only if the work is finished and
accepted; do not start the worker's work yourself. Then the team's standing rule and the goal / no-goal block as in
other prompts. Core-owned (not a profile template) so custom profiles need no new file; `TEMPLATES` is unchanged.

### D5. The worker's hold

While W has an open request on H, `_candidates()` yields no work candidate of W for H, whatever else applies (a new
phase, a returned-apply release, a time-limit or interruption resume, a kept session). No session means no
`no_progress` change and no STALLED, and the asking session itself made hub progress (its comment). When the request
ends, W's candidates come back exactly as before; a resume record waits through the hold and is used afterwards.

The record of H keeps `waiting_for_sender: {"team": <sender>, "since": <request time>}` while the hold lasts, set and
cleared by the loop like `waiting_for` (only for the console/log transitions and `dry-run`/`status`; selection
itself is computed from the events every iteration, so a missed transition cannot stick).

If the sender is not a configured team (for example the owner), W is still held and there is no decision
candidate; the console line says the sender is not run by this dispatcher. The owner sees the comment in that team's
`updates` and answers on the hub; no escalation is created (Assumption A3).

### D6. Visibility

- Hold start: `"<time>  H (W) waits for the sender's decision (S); not selected until S answers"` (or `S is not run
  by this dispatcher`), run-log `waiting_for_sender` with `handover`, `team`, `sender`, `since`.
- Hold end: `"<time>  H (W): S answered; selectable again"`, run-log `sender_answered` with the answering action.
- The pick line of a decision session carries the reason `sender asked for a decision` (with W); the session's
  run-log event has `kind: "decision"`.
- `dry-run` and `status`: a line `Held (waits for the sender's decision): H (W) asked S at <time>`, and the decision
  step is shown as the next step when picked.
- Plan mode (`forecast.simulate`): a decision step's assumed outcome is a sender comment on H, which ends the request
  and makes W's item selectable again.

### D7. How workers learn it

`DECISION_NOTE` in `prompts.py`, appended (core-owned) to the propose, apply, returned-apply and act prompts after
the profile's body: "If you need the sender of this handover to decide something (accept a part, choose an option,
answer a question), ask with `ho comment <ID> -m "Decision needed: <question>"` and end the session; the dispatcher
gives the sender the next turn and runs you again after it answers. A finished result needs no such request: report
it with `ho done`, the sender's review accepts it. A comment without that first line is only a note." Also described
in `radark/README.md`.

## Risks / Trade-offs

- A worker that writes the marker but keeps waiting for something else is held until the sender answers: acceptable,
  the sender's session answers.
- A sender session that does not answer gets the decision candidate again; its `no_progress` counts on H, so a sender
  that never answers ends in STALLED as any other loop (the right side is stalled).
- The marker is English text the models must follow; tests pin the prompt sentence.

## Migration

None: records without `waiting_for_sender` read as not waiting; no configuration or `ho` change.

## Assumptions

- A1. The marker is `Decision needed:`; the handover left the form open, a fixed first-line marker is the simplest
  unambiguous signal without a hub change.
- A2. Any non-`seen` event of the sender team after the request ends it, including a plain comment that does not
  decide; the worker then reads the answer itself.
- A3. A request to a sender that is not a configured team holds the worker without escalation; the owner (or that
  team) answers on the hub.
- A4. Decision sessions reuse the `review` phase name in logs and accounting; `kind: "decision"` tells them apart.
- A5. radark-handover is not changed and no handover is sent to it.
