# Design

Handover: HO-20261202-6r4v (RB-049). No one is available to ask; every unclear detail below is decided here and
listed under *Assumptions*.

## Context

- `Dispatcher.session()` decides, before the end line is printed, whether a `waiting_for_owner` session whose only
  reason is denials (`denial_only(r)`) and which ended normally (`normal_end(r)`) completed its phase
  (`phase_complete`); if so its outcome becomes `finished` and `r.unescalated_denials` is set
  (finished-outcome-after-denial D1, escalate-denial D1).
- `after_session()` then calls `denial_not_escalated()` (log, `!` line, kept for the next review, goal report) for
  such a session; otherwise a `waiting_for_owner` session goes to `retryable_denials()` / `denial_retry()` or to
  `escalate_wait()`.
- A decision request is a worker `comment` whose first non-empty line starts with `Decision needed:`
  (`select.is_decision_request`); the selection gives the sender a `decision` candidate and holds the worker
  (decision-request D3, D5). A decision session does not consume the item's kept denials; the next real review does.
- `after_session()` drops a `BLOCKED:` line when `r.unescalated_denials` is set ("a completed phase is handled as
  before, whatever its last line says").

## Goals / Non-Goals

Goals: a denial session that ends with a decision request is handled as that decision request (sender's turn, worker
held), not as an owner escalation; its denials stay visible; denials alone, and a decision request with an owner
`BLOCKED:` line, behave as today.

Non-goals: changing the decision-request selection or hold; changing denial retries or escalations of other sessions;
treating unmarked questions as decision requests; RB-050 / RB-051 (flaky tests, own handovers).

## Decisions

### D1. Where: the same pre-end-line decision as a completed phase

In `session()`, in the block that already checks `phase_complete` for a `denial_only` / `normal_end` work session:
if the phase is not complete, check for a decision request. A session counts as *ended by a decision request* when

- its phase is `propose`, `apply` or `act` (the phases whose prompt carries the decision note),
- `ho show <ID> --json` has a decision request (`select.is_decision_request`) of the session's team on the handover
  with `at` after the session's start (`since or r.started`, so a resumed session counts from its first start), and
- neither its result text nor its assistant text ends with a `BLOCKED: owner — …` line whose reason does not start
  with `denied:` (the same reading as `retryable_denials`).

Then `r.outcome = "finished"` and `r.unescalated_denials = len(r.denials)`, exactly as for a completed phase, so the
end line, `session_end`, the session entry and the record report `finished` with `unescalated_denials`, and
`after_session()` neither retries nor escalates. Deciding it here (not in `after_session`) keeps the "one outcome
everywhere" rule of finished-outcome-after-denial.

Rejected: folding the decision request into `phase_complete`. That function is also used to drop a `BLOCKED:` line
for a completed phase; a decision request plus an owner `BLOCKED:` line must still reach the owner.

### D2. The rest of the session end

With the outcome `finished` the usual work-phase handling runs: the session made hub progress (its comment), so
`no_progress` is reset; the record's phase is set as for any session of that phase; the decision request holds the
worker and gives the sender the next turn (unchanged selection). The worker is resumed only after the sender answers.

### D3. Visibility

`denial_not_escalated()` gains a `reason` argument: `"phase_complete"` (today) or `"decision_request"`. The run-log
event carries it as `ended_by`; the `!` line for a decision request reads
`<team> <ID>: session ended with a decision request despite the permission denial(s) (<tools>); not escalated`.
Everything else is the same as for a completed phase: the denials are kept with the item for its next review prompt
(the sender's decision session does not consume them), and in a goal run they are listed under "Permission denials
not escalated".

### D4. Unchanged paths

- Denials without a decision request: escalation or one retry as today.
- A decision request with an owner `BLOCKED:` line not starting with `denied:` (money, publishing, a decision only the
  owner takes): `waiting_for_owner`, escalated with the `BLOCKED` reason and question as today. The decision request
  still gives the sender its turn (selection is unchanged); the owner's question wins for the owner side.
- An escalation or question marker, a time limit, a kill, an interruption, missing hooks or a non-zero exit: as today
  (`denial_only` / `normal_end` fail).
- Review, archive, verdict and decision sessions: not affected (no decision note in those prompts).

## Risks / Trade-offs

- A worker could ask a trivial "Decision needed" only to escape a denial it should have reported. The denials stay in
  the log, in the goal report and in the next review prompt, where the sender sees them; the sender can also ask the
  owner. Accepted, as the handover asks.
- One extra `ho show` for a denial session that did not complete its phase — only in that rare case; `phase_complete`
  already called it once. Acceptable.

## Migration

None.

## Assumptions

- A1. A `BLOCKED: owner — denied: …` line together with a decision request counts as the decision request (not
  escalated): such a line is the denial itself, which the handover says should not become an owner question when a
  decision request exists.
- A2. Only a decision request recorded during the session (after its start, including a denial-retry resume counted
  from the first start) counts; an older open request of the same team does not.
- A3. A decision request in a propose session is treated the same way; the propose handling after it is as for a
  decision request without denials today.
- A4. The first session's denials of a denial retry stay logged by `denial_retry` as today; only the denials of the
  session that ended with the decision request are passed to `denial_not_escalated`.
- A5. radark-handover is not changed and no handover is sent to it.
