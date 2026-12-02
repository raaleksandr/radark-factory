# Proposal: team kind `reviewer` — an independent read-only review of every finished task

Handover: **HO-20261202-c4gq** (product backlog item RB-044, owner's request of 2026-12-02).

## Why

A session that writes a change can also rewrite its own tests so that they pass; today the technical team that wrote
the code is the only judge of its own tests. The owner wants an independent reviewer team — its own folder, its own
instructions, read-only access to the technical team's repository — to check **every finished task** before the
product team reviews it. Today such a team cannot be part of a pipeline: `KINDS = ("technical", "product")`, a
`technical` team gets OpenSpec phases and is expected to change code, and a team left out of the configuration is
never started.

## What Changes

- New team kind **`reviewer`** in the configuration, with a `reviews = ["<technical team>", …]` list (the technical
  teams it reviews) and an optional `review_rounds` limit (default 3). `check` / start reject a reviewed team that is
  not configured or not `technical`, a technical team reviewed by two reviewers, and `reviews` on a non-reviewer team.
- **Review request after every `done`.** When a reviewed technical team records `done` on a task, the dispatcher
  (no session) sends a *review request* handover from that technical team to its reviewer (`ho new --expects
  response --tag review --ref <task>`), naming the task, the task's commit range in the technical repository, the
  repository path and the technical team's own `CLAUDE.md`.
- **Reviewer sessions.** The reviewer team's session for a review request reads the repository read-only and answers
  with `ho respond`, the first line `Verdict: accepted` or `Verdict: rejected`, then its reasons. Handovers addressed to
  the reviewer directly are handled by ordinary reviewer sessions (phase `act`).
- **Verdict on the hub.** The dispatcher closes the answered review request, comments the verdict on the task's
  handover (so product and the owner see it) and records it in the run log.
- **Review gate.** The task's sender gets its `review` session only after an `accepted` verdict for the latest `done` of
  every reviewed recipient; its review prompt quotes the verdict. While the gate is shut, the item is shown as
  "waits for the reviewer's verdict".
- **Rejected verdict = return.** The dispatcher returns the task to the technical team in the sender's name with the
  reviewer's reasons (only when the sender is a configured team); the technical team's next `done` starts a new review
  round. After `review_rounds` rejections the task is escalated to the owner instead.
- **No pass-through.** A reviewer session that stalls, crashes or times out follows the existing no-progress / stall /
  escalation rules on the review request; the gate stays shut until there is an `accepted` verdict.
- **Read-only enforcement.** Reviewer sessions run in the reviewer's own folder; the guard hook denies writes (Write,
  Edit, NotebookEdit) outside the reviewer's folder and session temp directory, and shell commands that touch a reviewed
  repository unless they are read-only (git log/show/diff/…, readers, `git clone` out of it). After each reviewer
  session the dispatcher compares the reviewed repositories' branch heads and working-tree status with the snapshot
  taken before it; a change is a violation: the session's verdict does not count and the review request is escalated.
- `check`, `status`, `plan`, `dry-run`, the start summary and the forecast know the new kind and the new step.
- A pipeline without a reviewer team behaves exactly as today.
- Docs: README / configuration reference describe the `reviewer` kind with a neutral example (`product`, `app`, `qa`);
  the sandbox can add a `qa` reviewer team for the product's end-to-end check.

## Capabilities

### New Capabilities

None — the reviewer is part of the dispatcher's behaviour.

### Modified Capabilities

- `harness-dispatcher`: configuration (new kind and keys), selection (review gate, review requests are not review
  items of the technical team, dispatcher hub writes), phase prompts (reviewer verdict prompt, verdict in the sender's
  review prompt), session outcome (read-only violation), new requirements for the review request, the verdict, the
  rejected-verdict return, read-only reviewer sessions, reporting and prediction of the review step.

## Impact

- Code: `radark/config.py` (kind, `reviews`, `review_rounds`, validation, summary), `radark/select.py` (review gate,
  reviewer work phase, review requests excluded from the technical team's `to_review`), `radark/__main__.py` (review
  dispatch step, verdict handling, status/plan/dry-run lines, post-session integrity check), `radark/prompts.py`
  (verdict prompt, verdict block in the review prompt), `radark/runner.py` + `radark/hooks/guard.py` (read-only rule,
  NotebookEdit matcher, env for the reviewed repositories), `radark/forecast.py` (review step in predictions),
  `radark/sandbox/make_sandbox.py` (optional `qa` team), README and `radark/README.md`.
- Hub: uses only existing `ho` commands (`new`, `respond`, `close`, `comment`, `return`, `--team`); no new `ho`
  command, flag or JSON field is needed, so nothing is asked of `radark-handover`.
- Tests: fake `ho` gains `return`; new loop and unit tests (see tasks).
