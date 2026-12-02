# Design: team kind `reviewer`

Handover: HO-20261202-c4gq (RB-044). The owner's decisions in the handover: a review after **every** finished task
(not per release, not only for test changes); the product team reviews only after the verdict and sees it; a rejected
verdict goes back to the technical team like a return; a reviewer that cannot finish never lets the task through; a
pipeline without a reviewer is unchanged. The hub transport of the verdict was left to us.

## Context

- Selection (`select._candidates`) builds work candidates from each team's `action_required`, review candidates from
  `to_review`, decision candidates and archive candidates from records. `work_phase` maps a `product` team to `act`
  and a `technical` team to propose/apply.
- After a session, `Dispatcher.hub_phase` moves the item's record to `done` when the worker records `done`.
- The dispatcher already writes to the hub in a team's name: escalation handovers (`ho new` as the worker team) and
  forced closes of declined escalations. `ho` 0.2.1 (contract 1) has every command this design needs: `new` with
  `--tag`/`--ref`, `respond`, `close`, `comment`, `return --to`, each with `--team`.
- The guard hook (`hooks/guard.py`, PreToolUse on Bash/PowerShell/Write/Edit) already enforces narrow limits with a
  deny reason that names the allowed way. Each work session gets `HARNESS_REPO`, `HARNESS_TEMP` and `--add-dir <temp>`.
- An item's first work session stores a snapshot `base` with the repository's branch heads.

## Goals / Non-Goals

Goals: the configuration kind, the review request / verdict / gate / return cycle, read-only enforcement with a
dispatcher-side backstop, reporting (`check`, `status`, `plan`, `dry-run`, start summary, forecast), docs, sandbox.

Non-goals: a sandbox at OS level (a separate user or file ACLs); reviewing work of `product` teams; several reviewers
of one technical team; cockpit changes beyond what the existing held/escalation views already show; any change to
`ho` or the hub format.

## Decisions

### R1. Configuration

```toml
[[teams]]
id = "qa"
repo = '<reviewer folder>'
kind = "reviewer"
reviews = ["app"]        # technical teams this reviewer reviews
review_rounds = 3        # optional: rejected verdicts per task before the owner is asked (default 3, >= 1)
```

`KINDS = ("technical", "product", "reviewer")`. Load errors (exit 2, also reported by `check`): `reviews` not a list of
strings; a listed team not configured (`team 'qa': reviews 'web', which is not configured in [[teams]]`) or not
`technical`; a technical team listed by two reviewers; `reviews` or `review_rounds` on a team that is not a reviewer;
`review_rounds` not an integer >= 1. A reviewer with an empty or missing `reviews` is valid (it only handles handovers
addressed to it). A reviewer cannot be the triage team (already: the triage team must be `product`). `Config` gets
`reviewer_of(team) -> Team | None`. The start summary prints the kind and, for a reviewer, `reviews app`. A reviewer
team keeps a workflow profile only for its progress checks (commits in its own folder); its phases are not used.

### R2. Transport: a review request handover, the verdict as its answer

Chosen over a comment protocol on the task itself because it reuses the hub's own state machine: the reviewer's work
appears in its `action_required`, its answer is an ordinary `respond`, the no-progress and stall rules work on it
unchanged, and the history stays readable.

- **Trigger** (a dispatcher step without a session, run each loop iteration before selection and also right after a
  worker session's `hub_phase`): for each record whose team `W` has a reviewer `V`, whose phase is `done`, where the
  task's `ho show` has W's latest `done` event at time `t` and no review request (from W, tag `review`, ref the task)
  created after `t` exists in `ho list --from W` (already fetched for holds) — send one:
  `ho new --team W --to V --expects response --tag review --ref <task> --title "Review: <task title>"`, no
  `--auto-close`, then `ho sync`. Log `review_requested` (task, request, reviewer, round, range).
- The trigger uses the hub as the source of truth (a review request newer than the latest `done`), so a restart or a
  crash between `done` and the request never loses or duplicates a round. The record caches `review = {"request",
  "reviewer", "round", "range", "sent"}` for display; `round` = 1 + the number of earlier review requests of W for the
  task.
- **Body** (`prompts.review_request_body`): task ID and title; the technical team and its repository path; the commit
  range `<from>..<to>` (R4); for round > 1 also the range since the previous round and the previous rejection's
  reasons; the path of the team's `CLAUDE.md` (and `AGENTS.md` if present) to read as the rules the work had to follow;
  the verdict format (R3).
- An auto-closed task (`--auto-close`) is already closed when the request would be sent: the review still runs and the
  verdict is commented, but there is no gate and no return (a rejected verdict on a closed task is only commented and
  reported in `status`).

### R3. Verdict

The reviewer answers `ho respond <request> --body-file <file>`; the first non-empty line is `Verdict: accepted` or
`Verdict: rejected` (case-insensitive, after Markdown list/emphasis marks, as the decision-request marker), the rest
are reasons. The dispatcher processes an answered, still open request (each loop iteration and after the reviewer's
session):

- `accepted`: `ho comment <task> --team W -m "Reviewer <V> verdict (round n): accepted\n\n<reasons>"`, then
  `ho close <request> --team W`, `ho sync`; log `review_verdict`.
- `rejected`: the same comment with `rejected`, close the request, then the return (R5).
- No valid verdict line: `ho return <request> --to V --team W -m "<format reminder>"` once; the reviewer's next session
  answers again. A second answer without a verdict escalates the request to the owner (reason `review without a
  verdict`).
- A reviewer `decline` of a request: the request is escalated to the owner (reason `reviewer declined the review`); the
  gate stays shut.

Comment before close, so a crash between the two leaves an open answered request that is processed again; the comment
is skipped when the task already has a verdict comment for this request ID (the comment names the request ID).

### R4. Commit range

`from`: the head of the technical repository's current branch in the snapshot `base` of the item's first work session
(the record already stores it); fallback when there is no snapshot: the first commit after the item's first session
start (`git rev-list --since`), else the empty range is replaced by "the last commits of the branch; find the change by
the handover ID". `to`: the branch head at the time the request is sent (the technical team may start other work
afterwards; the reviewer reviews by hashes). Round n > 1 also names `<previous to>..<to>`.

### R5. Rejected verdict

- If the task's sender is a configured team and the task is not closed: `ho return <task> --to W --team <sender> -m
  "Returned for reviewer <V>'s rejected verdict (round n):\n\n<reasons>"`. The technical team then sees an ordinary
  return (`my_state: returned`, phase apply, `return_comment` = the reasons); its next `done` makes a new round (R2).
  The sender's to_review item disappears while the task is returned, so product never reviews a rejected state.
- Acting in the sender's name is the same pattern as escalations sent in the worker's name; the return message says it
  was made by the dispatcher for the reviewer. Assumption recorded: the owner wants the return automatic (handover
  "goes back to the technical team like a return").
- Sender not configured (the owner or an outside team): the dispatcher does **not** act in its name; the verdict
  comment is the result, the task waits for that author, `status` shows `rejected by <V>`.
- Round limit: when the rejected round is `review_rounds`, instead of the return the task's record is escalated to the
  owner (existing escalation, reason `reviewer rejected <n> times`) with the last reasons; the owner's answer resumes
  the technical team as for any escalation.

### R6. Review gate

Pure function `select.review_gates(teams, reviews, shows, sent, records) -> {task: [{team, reviewer, state, request}]}`:
for a task in a sender's `to_review`, every recipient `W` that has a reviewer and whose part is `done` needs an
answered review request created after W's latest `done` with an `accepted` verdict; otherwise an entry with state
`requested` (open, not answered), `answered` (verdict not yet processed), `rejected`, `escalated` or `missing` (not yet
sent). A gated task yields no `review` candidate (the decision and archive candidates are unchanged). Text in
`status` / `dry-run` / plan: `waits for the reviewer's verdict (qa, <request>, <state>)`, printed once per change of
state in the loop like a held item.

The sender's review prompt gets a block `Independent review` quoting each verdict (round, reviewer, reasons) — the
product sees the verdict before deciding.

### R7. Selection of reviewer work

- `work_phase` for kind `reviewer`: `verdict` for a handover tagged `review` whose sender is a team it reviews,
  otherwise `act`. A new prompt `prompts.verdict_prompt` (R8); `act` uses the product-style act prompt with the
  reviewer's read-only rules added.
- A review request never yields a `review` candidate for the technical team (its `to_review` after the reviewer's
  answer): the dispatcher processes it (R3). It is recognised by the tag `review` plus a `--ref` to a task whose record
  team is the sender, so a team's ordinary handovers tagged `review` are not affected.
- The review request's `--ref` to the task makes `held_items` hold the task for W while the request is open; this only
  matters for the task's `action_required` (after a return, the request is already closed), so it never blocks.
- Reviewer sessions count for parallel limits like any session; the reviewer's repository key is its own folder.

### R8. Reviewer prompts

`verdict_prompt`: the request ID, the task ID, the repository path and range, the instructions path; rules: read the
repository with read-only commands only (git log/show/diff/blame/status, file reads); to run a check its instructions
allow, `git clone` the repository into the session temp directory or the reviewer's folder and run it there; commit
nothing in the reviewed repository; do not act on the task's handover (no ack/done/comment there — the dispatcher
posts the verdict); answer `ho respond <request> --body-file …` with the verdict line first; `ho sync` first and last;
a question goes as `ho comment <request> -m "Decision needed: …"` (the sender's turn is then the technical team's
existing decision flow — acceptable, the technical team knows its change).

### R9. Read-only enforcement

- The runner passes, for a reviewer session, `HARNESS_READONLY` = the reviewed teams' repository paths (os.pathsep
  separated) and `--add-dir` for each (so reads are not prompted), and `HARNESS_KIND=reviewer`.
- `guard.py` gets a `readonly` rule (only when `HARNESS_READONLY` is set) and `NotebookEdit` joins the matchers:
  - Write / Edit / NotebookEdit: deny unless the resolved path is inside `HARNESS_REPO` (the reviewer's folder) or the
    session temp directory. Reason: "A reviewer writes only in its own folder or the session temp directory".
  - Bash / PowerShell: when the command's `cwd` is inside a read-only repository, or the command text names one (any
    spelling: backslashes, forward slashes, Git Bash `/c/...`, case-folded on Windows), or a token resolves into one
    relative to `cwd` — deny unless every segment is on the read-only allowlist and the command has no output
    redirection: `git` with `log show diff status blame rev-parse rev-list ls-files ls-tree cat-file grep branch
    (without -d/-D/-m/-c) tag (list only) describe shortlog` and `git -C <ro> <same>`, `git clone <ro> <dest outside
    every read-only repository>`; readers `cat head tail ls dir wc grep rg find (without -delete/-exec) sed (without
    -i) awk sort uniq diff`, PowerShell `Get-Content Get-ChildItem Select-String Measure-Object Test-Path
    Resolve-Path`. `cd`/`Set-Location`/`pushd` into a read-only repository is allowed alone. Reason: "The reviewed
    repository is read-only: use git log/show/diff and file reads; to run a check, git clone it into <temp> and run it
    there".
  - The guard never allows by this rule; it only denies, so the permission mode still decides the allowed commands.
- Backstop: before a reviewer session the dispatcher records, per read-only repository, the branch heads and
  `git status --porcelain`; after it, any difference is a `readonly_violation`: logged, printed, the session's verdict
  (if any) is not processed, and the review request is escalated to the owner (reason `reviewer changed the reviewed
  repository`). The dispatcher never repairs the repository itself. A concurrent session of the technical team in the
  same repository would also change it, so reviewer sessions do not run while a session of a reviewed team's
  repository runs, and vice versa (both repository keys are busy during a reviewer session).

### R10. Reporting and prediction

- `check`: configuration errors of R1; a reviewer whose `reviews` is empty is a note, not an error.
- Start summary / `dry-run`: kind column shows `reviewer`; a line `Review: app -> qa (up to 3 rounds)`.
- `status` / `dry-run` / plan: gated tasks (R6); open review requests appear as the reviewer's work; a rejected
  verdict waiting for an unconfigured author is shown.
- `forecast.apply_outcome`: a technical `done` of a reviewed team adds a review request to the reviewer's
  `action_required` (outcome text `finished; qa reviews (verdict)`), not the sender's `to_review`; the reviewer's
  predicted `verdict` step assumes `accepted` (as predictions assume a review accepts) and then adds the task to the
  sender's `to_review` (`accepted; product reviews`).

### R11. Unchanged pipelines

Every new path is conditional on a configured reviewer whose `reviews` lists the worker team; without one no review
request is sent, the gate is empty, the guard's readonly rule is off (`HARNESS_READONLY` unset) and NotebookEdit's
guard entry returns no decision. Existing tests must pass unchanged.

## Risks / Trade-offs

- **Guard is pattern-based**, so a determined session could write through an indirect command. Mitigation: the
  post-session integrity check (R9) catches any change of heads or working tree and voids the verdict; the reviewer's
  instructions and prompt say read-only. An OS-level sandbox is out of scope.
- **Acting in the sender's name for the return** (R5) — limited to configured senders; the message says who acted.
- **Assumption: `ho return` is allowed on a part that is `done` while the handover is open or resolved** (it is the
  sender's normal review action). Verified in apply against the real `ho` in the sandbox; if not allowed, the
  dispatcher asks `radark-handover` and falls back to commenting + escalating.
- **Extra sessions and hub traffic** per task: one short reviewer session per `done` (owner accepted the cost).
- **Reviewer asks a decision**: it goes to the request's sender, the technical team, not to product; acceptable.

## Migration Plan

None: a new kind; existing configurations are unaffected. Rollback: remove the reviewer team from the configuration
(open review requests then wait for a team the dispatcher does not run; gated tasks are released because the gate only
applies to recipients that have a configured reviewer).

## Open Questions

None blocking; assumptions are recorded above (R5 automatic return, R2 auto-close tasks, R9 OS sandbox out of scope).

## Implementation notes (apply)

Decisions taken during apply, within the design:

- **Gate from the hub.** `select.review_gates` reads the verdict comments the dispatcher posted on the task (first line
  `Reviewer <V> verdict (round <n>, <request>): accepted|rejected`) and the worker's `ho list --from` items; no extra
  `ho show` per loop. A verdict counts when it is newer than the worker's latest `done`.
- **Closed tasks.** A task whose author already closed it is reviewed only when it was auto-closed at the `done` and has
  no review yet; a task closed by its author after a review gets no new request.
- **Read-only violation.** Besides the escalation, an answered request is returned to the reviewer
  (`ho return <request> --to <V>`), so the void verdict is visible on the hub and the reviewer answers again after the
  owner's answer.
- **NotebookEdit matcher** is registered only when a reviewer team is configured, so the session settings of a
  pipeline without a reviewer stay byte-for-byte the same (R11).
- **Guard allowlist** (R9) also allows `ho` (hub, not the repository), `cd`/`pushd`, `git config --get/--list`, `git
  reflog/show-ref/for-each-ref/merge-base` and common read-only text tools; `2>&1` and redirection to the null device
  are not output redirection.
- **`check` command** added (it did not exist): configuration only, exit 2 on a problem.
- **Fake `ho`**: `new` now records `recipients` (`{to: pending}`) like the real `ho`; `return` was added.

### Product review fix (2026-12-02, HO-20261202-c4gq returned)

The `readonly` rule denied the documented allowed way in real reviewer sessions. Changed in `guard.readonly_rule`:

- **Effective cwd per segment.** A line is split at `;`, `&&`, `||`, `|`, `&` and newlines and read in order. A `cd` /
  `chdir` / `pushd` / `Set-Location` / `sl` / `Push-Location` sets the directory of the following segments when the
  target is an existing directory and the separator after it is not `|`, `||` or `&`; otherwise (a directory that
  does not exist yet, as after `git clone ... app-clone && cd app-clone`, a pipeline, `||`) both the old and the new
  directory count, because the shell may run the rest in either. `cd -`, a bare `cd` or a variable target makes the
  directory unknown: the rest counts as touching the repository when the line names it. `popd` / `Pop-Location`
  restore the pushed directory. Touched-ness is per pipeline (segments joined by `|` share data), not per line, so a
  test run after a `cd` out of the repository is no longer judged by the inherited cwd; a `cd` back into the
  repository makes the following segments touched again.
- **Assignments.** `$name = <literal>`, `$env:NAME = <literal>` (PowerShell, case-insensitive) and `NAME=<literal>`
  (Bash) are read-only; later `$name` / `${name}` / `$env:NAME` are replaced by the literal before judging. A
  remaining variable, `$(` or backtick in a segment of a line that names a reviewed repository counts as touching it
  (an unresolved target never hides a write).
- **`git branch`** is read-only only without a name, or in list mode (`-l/--list`, `-v/-vv/--verbose`,
  `--contains`, `--no-contains`, `--merged`, `--no-merged`, `--points-at`, `--show-current`); `-a`/`-r` with a name,
  `--track`, `-f` and the old write flags are denied.
- **Deny reason** prints the temp path once without nested backticks and says the clone and the check may be separate
  commands.
- The sandbox script warns when the sandbox lies inside the system temporary directory (the `temp` rule would deny
  every command there); the radark README says so under **Tests and sandbox**.

