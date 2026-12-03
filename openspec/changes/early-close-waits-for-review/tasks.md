# Tasks

Handover: HO-20261203-s6jc (RB-055). Decisions and assumptions: see design.md (D1–D8, A1–A6). Tests use the fake
`ho` and `claude` and temporary folders only — never a real hub or `pipelines/*/.harness`. Archiving the change and
syncing its specs are not part of this work (a separate phase after the author closes the handover).

## 1. Configuration

- [x] 1.1 `radark/config.py`: `on_early_close` on reviewer entries (`hold` default, `escalate`, `warn`); exit 2 on
  another value or another kind, message names the team and the values; `Team.on_early_close`; shown in `dry-run` and
  `status` next to the readonly label (D2). Verify: config unit tests for each value, the default, an invalid value
  and the key on a technical team.

## 2. Detection and hold

- [x] 2.1 `radark/select.py`: `open_reviews(show, worker, reviewers, sent, records)` on top of `review_state`; the
  archive candidate is withheld for a record with an unsettled `early_close` (D1, D4). Verify: unit tests — open,
  answered, closed request; archive candidate held and released.
- [x] 2.2 `radark/__main__.py`: `early_closes` in `review_step` (after `process_verdicts`, before `settle_reviews`):
  record `early_close`, strictest mode (D3), console line, `review_early_close` event, once per `done` across a
  restart; the finish without a session of profiles without archive held the same way (D1, D4). Verify: the reported
  case test — `app` done → request to `app-qa` → `product` closes the task in a goal-check session → one console
  line, event, no archive session, `status` shows `closed early, awaiting review`; a restart writes no second event;
  a close after the verdict is no early close.
- [x] 2.3 `hold`: one comment on each open request (`early_close.commented`); settlement in `settle_reviews` — all
  accepted → close stands and archive runs; rejected → `Rework: <title>` follow-up from the author to the worker
  (refs, tag `review-rework`, `prompts.rework_body`, `review_rework_sent`); at `review_rounds` or an unconfigured
  author → escalation; `review_early_close_settled`; `review_settled` set so no return on the closed task; check
  `ho comment` on a closed handover with the fake and the installed `ho` and handle a refusal as a problem line (D4,
  A2). Verify: tests for accepted, rejected (follow-up sent once, also after a restart), rejected at `review_rounds`
  (escalated), request closed without a verdict (hold lifts).
- [x] 2.4 `escalate` and `warn` (D5). Verify: tests — `escalate` sends one escalation naming task, author and
  request, no archive until the owner's answer; `warn` writes the line, archive runs, the next `product` prompt names
  the task; two reviewers `warn` + `hold` → held.

## 3. Goal guard

- [x] 3.1 Review request IDs of goal-work tasks in `goal_work_ids`; `goal_check_prompt` block of open reviews of goal
  tasks; a `complete` verdict with an open review → `continue`, console line, `goal_complete_refused` (D6). Verify:
  tests — complete refused while `app-qa`'s request is open and the reviewer session runs as goal work; complete
  accepted after the verdict; prompt names task, reviewer and request; applies under `warn` too.

## 4. Prompt rule

- [x] 4.1 `prompts.open_review_rule` appended to the work, review, decision, idle-ask and goal-check prompts of a team
  that authored a reviewed task, only with a reviewer configured; lists the team's open reviews with
  `WAITING: <request ID> closed`, and `warn` notices (D7). Verify: prompt tests — rule and list present for `product`
  with an open review; absent without a reviewer; existing prompt tests unchanged in a pipeline without reviewer.

## 5. Docs and status

- [x] 5.1 `radark/README.md` (reviewer section and run-log events) and the setting table in `README.md`: document
  `on_early_close` with an example using `app`, `app-qa`, `product`; `status` line for a held task (D8). Verify:
  docs read through; no private names or paths (public repository).

## 6. Check and report

- [x] 6.1 Run the full suite `python -m pytest radark/tests`; all pass; failing or flaky tests reported per
  `$HO_HUB/AGENTS.md`, never hidden with retries or skips. Existing review tests stay green (pipelines without a
  reviewer unchanged).
- [ ] 6.2 Commit locally (no push, tag, release or reinstall), then `ho done HO-20261203-s6jc -m "..."` listing the
  commits, the change name, the test count and the decisions on the handover's open points (D2 name `hold` instead of
  `reopen`, D4 follow-up instead of a second sender session, D3 strictest of several reviewers, D6 guard in every
  mode, A3 close before the request, A4 no `ho` change requested); `ho sync` first and last.
