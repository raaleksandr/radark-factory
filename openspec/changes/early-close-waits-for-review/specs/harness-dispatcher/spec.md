## ADDED Requirements

### Requirement: Early close of a reviewed task
When the author of a task closes it while the task's technical team, reviewed by one or more reviewer teams, has recorded `done` and at least one of those reviewers has a review request created after that `done` that is still open and has no processed verdict, the dispatcher SHALL treat it as an *early close*: it SHALL write one console line and one `review_early_close` run-log event naming the task, the technical team, the author and each open review request with its reviewer, record the early close in the task's state record, and show it in `status` (`closed early, awaiting review (<reviewer>, <request>)` while it is held). The early close SHALL be detected once per `done`, also across a restart, and handled as configured by *On early close per reviewer*. A task closed after every reviewer's verdict on its latest `done`, a task closed before any review request for its latest `done` was sent, and a task of a team without a reviewer are not early closes.

#### Scenario: The reported case
- **WHEN** `app`, reviewed by `app-qa`, records `done` on a task from `product`, the dispatcher sends `app-qa` its review request, and `product` closes the task in a goal-check session before `app-qa` answers
- **THEN** the dispatcher writes one console line naming the task, `product` and `app-qa`'s open request, writes a `review_early_close` event, and `status` shows the task as closed early and awaiting review

#### Scenario: Close after the verdict
- **WHEN** `app-qa` accepts `app`'s latest `done` and `product` then closes the task
- **THEN** there is no early close

#### Scenario: Detected once
- **WHEN** the dispatcher restarts after it detected an early close of a task
- **THEN** it writes no second `review_early_close` event or console line for the same `done`

### Requirement: On early close per reviewer
A reviewer team entry SHALL accept `on_early_close` with one of the values `hold` (the default when the key is missing), `escalate` or `warn`; any other value or the key on a team that is not a reviewer SHALL stop the configuration load with exit 2 and a message naming the team and the allowed values. When several reviewers of the task's technical team have an open review at the early close, the strictest of their settings applies (`escalate`, then `hold`, then `warn`). `dry-run` and `status` SHALL show each reviewer's setting.

- `hold`: the task SHALL NOT count as accepted while any review of that `done` is open: it gets no archive session and no finish without a session, the dispatcher comments once on each open review request that the task was closed before the verdict and the verdict is still needed, and the reviewer's session on the request runs as before. When every reviewer of the technical team has a processed verdict for that `done` (or its review request was closed without one), the hold SHALL be settled, with one console line and a `review_early_close_settled` event: when no reviewer rejected, the hold lifts and the close stands; when at least one rejected, the dispatcher SHALL send one follow-up handover in the task's author's name to the technical team (title `Rework: <task title>`, expecting `done`, referencing the task, quoting every rejecting reviewer's reasons, run-log `review_rework_sent`) and then lift the hold, unless a rejecting reviewer has now rejected the task as many times as its `review_rounds` or the author is not a configured team, in which case the task SHALL be escalated to the owner with the reasons instead. Exactly one follow-up or escalation SHALL be made per `done`, also across a restart. The follow-up is a new task, reviewed as any other.
- `escalate`: the dispatcher SHALL escalate the task to the owner with a question that names the task, the author and each open review request; the task is held as any escalated item until the owner answers; the review request stays open, its verdict is commented on the task only.
- `warn`: nothing is held: the console line and event of *Early close of a reviewed task* are written, the task is named in the next product-team prompt as closed before its review, and a later verdict is commented on the task only.

#### Scenario: Default holds the task until the verdict
- **WHEN** `product` closes `app`'s task early and `app-qa` has no `on_early_close` key
- **THEN** the task gets no archive session, `app-qa`'s review request gets one comment that the verdict is still needed, and `app-qa`'s reviewer session runs on it

#### Scenario: Accepted after an early close
- **WHEN** `app-qa` accepts the early-closed task under `hold`
- **THEN** a console line says the review accepted the task and the close stands, and the task's archive session runs next

#### Scenario: Rejected after an early close
- **WHEN** `app-qa` rejects the early-closed task under `hold` for the first time
- **THEN** the dispatcher sends one handover `Rework: <title>` from `product` to `app` that references the task and quotes `app-qa`'s reasons, writes `review_rework_sent`, and lifts the hold

#### Scenario: Rejected too often after an early close
- **WHEN** `app-qa` (`review_rounds = 1`) rejects the early-closed task under `hold`
- **THEN** no follow-up is sent; the task is escalated to the owner with `app-qa`'s reasons

#### Scenario: Escalate
- **WHEN** `product` closes `app`'s task early and `app-qa` has `on_early_close = "escalate"`
- **THEN** the owner gets one escalation naming the task, `product` and `app-qa`'s open review request, and the task gets no archive session until the owner answers

#### Scenario: Warn
- **WHEN** `product` closes `app`'s task early and `app-qa` has `on_early_close = "warn"`
- **THEN** a console line names the early close, the task's archive session runs as before, and the next `product` session prompt names the task as closed before its review

#### Scenario: Strictest of two reviewers
- **WHEN** `app` is reviewed by `app-qa` (`warn`) and `security` (`hold`), both reviews are open and `product` closes the task
- **THEN** the task is held as under `hold`

#### Scenario: Invalid value
- **WHEN** a reviewer entry has `on_early_close = "ignore"`, or a technical team has `on_early_close`
- **THEN** the configuration load stops with exit 2 naming the team and the allowed values

### Requirement: Goal not complete while a goal task's review is open
In a goal run, the goal-check prompt SHALL name every open review request of a goal-work task (task, reviewer, request ID, whether the task was closed early). A goal-check verdict `complete` while any goal-work task has an open review request for its latest `done` SHALL NOT end the run: it SHALL be treated as `continue`, with one console line and a `goal_complete_refused` run-log event naming the open reviews. The review requests of goal-work tasks SHALL count as goal work. This applies whatever the reviewers' `on_early_close` value.

#### Scenario: Complete refused while a review is open
- **WHEN** a goal check returns `complete` while `app-qa`'s review request for a goal task is open
- **THEN** the goal run does not end, the console names the open review as the reason, a `goal_complete_refused` event is written, and `app-qa`'s session on the request runs as goal work

#### Scenario: Complete after the verdict
- **WHEN** a goal check returns `complete` after `app-qa` answered the review requests of every goal task
- **THEN** the goal run ends `complete` as before

#### Scenario: Prompt names open reviews
- **WHEN** a goal check starts while a goal task's review request is open
- **THEN** the prompt names the task, `app-qa` and the request ID, and says the goal is not complete while it is open

### Requirement: Open reviews named to the sender
In a pipeline with at least one reviewer team, every session prompt of a team that is the author of a reviewed task (its work, review, decision, idle-ask and goal-check sessions) SHALL carry one rule: a task whose review request is open is not closed before the reviewer's verdict; to wait for it, the session reports `WAITING: <review request ID> closed`. The prompt SHALL list that team's tasks whose review is open now, with reviewer and request ID, and under `warn` the tasks closed before their review since the team's previous session. A pipeline without a reviewer gets no such rule.

#### Scenario: Product told to wait
- **WHEN** `product` gets a goal-check session while `app-qa`'s review request for `product`'s task is open
- **THEN** the prompt says not to close the task before the verdict, names the task, `app-qa` and the request, and shows `WAITING: <request ID> closed`

#### Scenario: No reviewer, no rule
- **WHEN** the configuration has only `product` and `app`
- **THEN** no prompt carries the rule

## MODIFIED Requirements

### Requirement: Rejected verdict
When at least one reviewer rejects a technical team's latest `done`, the dispatcher SHALL wait until every reviewer of that team has a processed verdict for that `done`, and then, when the task's sender is a configured team and the task is not closed, return the technical team's part once in the sender's name with a message that says it was returned for the rejected verdicts and quotes every rejecting reviewer's reasons. Exactly one such return SHALL be made per `done`, also across a restart. The technical team's next `done` SHALL start a new review round for every reviewer. Rounds and rejections are counted per reviewer. When a rejecting reviewer has rejected the task as many times as its `review_rounds`, the dispatcher MUST escalate the task to the owner with every rejecting reviewer's reasons instead of returning it. When the task was closed early, the rejection is handled as described in *On early close per reviewer*. When the sender is not a configured team and the task is not closed, or the task was closed after every verdict, the verdict comments are the only action and `status` shows the rejection.

#### Scenario: Rejected, fixed, accepted
- **WHEN** `qa` rejects `app`'s task, `app` fixes it and records `done` again, and `qa` accepts the second round
- **THEN** the task was returned to `app` with `qa`'s reasons, a second review request was sent, and only then does `product` review the task

#### Scenario: One of two reviewers rejects
- **WHEN** `app`, reviewed by `qa` and `security`, records `done`, `security` rejects and `qa` has not answered yet
- **THEN** the task is not returned until `qa` answers; then it is returned once, quoting `security`'s reasons (and `qa`'s too if it also rejected)

#### Scenario: Both reviewers reject
- **WHEN** `qa` and `security` both reject `app`'s latest `done`
- **THEN** the task is returned to `app` once, and the return quotes the reasons of both reviewers

#### Scenario: Rounds per reviewer
- **WHEN** `qa` (`review_rounds = 3`) accepts rounds 1 and 2 of `app`'s task and `security` (`review_rounds = 2`) rejects rounds 1 and 2
- **THEN** after round 1 the task is returned to `app`, after round 2 it is escalated to the owner with `security`'s reasons, and `qa`'s verdicts are shown as its rounds 1 and 2, both accepted

#### Scenario: Too many rejections
- **WHEN** `qa` rejects `app`'s task for the third time with `review_rounds = 3`
- **THEN** the task is not returned again but escalated to the owner with `qa`'s reasons

#### Scenario: Rejected after an early close
- **WHEN** `qa` (`on_early_close` default) rejects `app`'s task that `product` closed before the verdict
- **THEN** no return is attempted on the closed task; the follow-up handover of *On early close per reviewer* is sent instead
