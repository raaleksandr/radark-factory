# Proposal

Handover: **HO-20261203-s6jc** (backlog item RB-055, from `radark-product`): a task cannot be silently accepted
while its reviewer's verdict is pending. Builds on RB-053 (HO-20261203-sjqi, change `session-wait-holds-item`, wait
grammar in `radark/waits.py`) and RB-054 (HO-20261203-6ptp, change `goal-ordering-holds-and-lifts`).

## Why

The review gate (reviewer-team-kind R6) only withholds the sender's *review session* until every reviewer's
verdict. Nothing stops the sender from closing the task in another session (a goal check, a decision, an idle ask):
`ho close` is the sender's right. In the reported case a technical team reported a task `done`, the dispatcher sent
the review request to the reviewer team and logged "the sender's review waits"; two minutes later the product team
closed the task inside a goal-check session and the goal ended `complete` while the review request was still open.
The independent review was skipped and nobody noticed. "Every task is reviewed" must hold by the engine, not by the
product team's memory.

## What Changes

- **Early close detected.** A task of a reviewed technical team that its author closes while a reviewer's review
  request for the latest `done` has no verdict yet is an *early close*: one console line and a `review_early_close`
  run-log event, named in `status`.
- **New per-reviewer setting `on_early_close`** next to `review_focus` / `readonly`, values:
  - `hold` (**default**): the task is not counted as accepted — it is held as *awaiting review*: no archive (and no
    dispatcher-side finish for a profile without an archive phase) until every open review of that `done` is settled.
    The review request stays open and gets one comment that the task was closed early and the verdict is still
    needed. When every verdict is in: all accepted → the hold lifts and the close stands; any rejected → the
    dispatcher sends one follow-up handover (`Rework: <title>`) in the sender's name to the technical team with every
    rejection (the reviewer "return" for a closed task, which `ho` cannot reopen); after `review_rounds` rejections the
    task is escalated to the owner instead, as today.
  - `escalate`: an owner escalation names the task and the open review request(s); the task is held until the owner
    answers (the existing escalation hold); verdicts are commented only.
  - `warn`: a console line and run-log event, and the task is named in the next product-team prompt; nothing is held
    (today's behaviour plus the notice).
  Several reviewers of one team: the strictest setting among those with an open review applies
  (`escalate` > `hold` > `warn`).
- **Goal check guard.** The goal-check prompt names the open review requests of goal tasks. A verdict `complete`
  while any goal task has an open review is not accepted: it is treated as `continue`, with a console line and a
  `goal_complete_refused` event naming the open reviews. The review requests of goal tasks count as goal work. This
  holds for every `on_early_close` value.
- **Product-team prompts** in a pipeline with a reviewer carry one core rule: do not close a task whose review
  request is open; wait for it (`WAITING: <request ID> closed`, the RB-053 grammar), listing the tasks whose review is
  open now.
- Docs: `radark/README.md` (and the setting table in `README.md`) document `on_early_close` with an example using
  `app`, `app-qa`, `product`.
- A pipeline without a reviewer is unchanged.

## Non-goals

- No change to `ho`: whether `ho close` itself should refuse or warn when a linked review request is open is
  radark-handover's call; the engine-side guard works without it (no handover to the `ho` team in this change).
- A task closed by its author *before* the review request was sent (the request is sent in the step right after the
  `done`, before any other session in the serial loop) stays as today (R2: not reviewed unless auto-closed); see
  design A3.

## Capabilities

### New Capabilities

(none)

### Modified Capabilities

- `harness-dispatcher`: new requirements *Early close of a reviewed task*, *On early close per reviewer*, *Goal not
  complete while a goal task's review is open*, *Open reviews named to the sender*; modified *Rejected verdict*
  (the closed-task case defers to the early-close handling).

## Impact

- `radark/config.py` (new key, validation, display), `radark/__main__.py` (detection in the review step, hold of the
  archive candidate, follow-up / escalation, goal-check guard, `status`), `radark/select.py` (open reviews, archive
  candidate held), `radark/prompts.py` (goal-check list, product rule), docs, tests with the fake `ho` / `claude`.
- Run log: new events `review_early_close`, `review_early_close_settled`, `review_rework_sent`,
  `goal_complete_refused`. State record: new key `early_close`.
