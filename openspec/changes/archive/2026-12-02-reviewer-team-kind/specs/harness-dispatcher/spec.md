## MODIFIED Requirements

### Requirement: Configuration
The dispatcher SHALL read its settings from one TOML file: the hub path, each team (id, repository path, kind `technical`, `product` or `reviewer`; for a `reviewer` team the technical teams it reviews, `reviews`, and the number of rejected verdicts per task before the owner is asked, `review_rounds`, default 3), the Claude Code launch options, the auto-answer rules (default answer and escalation keywords), the product triage settings (triage team, the teams whose questions are triaged — all teams when not given — and the triage limit per handover), the polling interval, the per-item session limit, the session inactivity limit and the session maximum duration (default 180 minutes), the limit check extension (default 60 minutes) and the number of limit checks per session (default 3; 0 turns limit checks off), the wrap-up grace period at the last time limit (default 15 minutes; 0 turns the wrap-up off), the grace period after a wake of the computer, the idle re-ask interval in awake minutes (default 60; 0 asks again only on hub activity), and the run-time directory (logs, state, lock). The former single session timeout key SHALL be accepted as the maximum duration. It MUST refuse to start, with a message naming the problem, if the file is missing a required value, a repository path does not exist, or `ho` or `claude` cannot be found. It MUST also refuse to start, naming the team and the key, when a `reviews` entry names a team that is not configured or is not `technical`, when one technical team is reviewed by two reviewer teams, when `reviews` or `review_rounds` is set on a team that is not a reviewer, or when `review_rounds` is not an integer of 1 or more; `check` reports the same problems.

#### Scenario: Valid configuration
- **WHEN** the owner starts the dispatcher with a complete configuration
- **THEN** it prints the hub, the teams with their repositories and the Claude Code version, and begins its loop

#### Scenario: Broken configuration
- **WHEN** a team's repository path does not exist
- **THEN** the dispatcher exits with a non-zero code and names the team and the path, and starts no session

#### Scenario: Old timeout key
- **WHEN** the configuration sets only `session_timeout_minutes = 180`
- **THEN** the session maximum duration is 180 minutes and the inactivity limit has its default

#### Scenario: Default wake grace period
- **WHEN** the configuration does not set the grace period after a wake
- **THEN** it is 3 minutes

#### Scenario: Default limit check settings
- **WHEN** the configuration sets neither the maximum duration, the limit check extension nor the number of limit checks
- **THEN** the first limit check comes at 180 minutes and a progressing session is extended by 60 minutes at a time, at most 3 times

#### Scenario: Invalid limit check settings
- **WHEN** the configuration sets the limit check extension to 0 or the number of limit checks to a negative value
- **THEN** the dispatcher exits with a non-zero code naming the key, and starts no session

#### Scenario: Default wrap-up grace period
- **WHEN** the configuration does not set `wrap_up_minutes`
- **THEN** a session that runs out of time gets 15 minutes to wrap up

#### Scenario: Invalid wrap-up grace period
- **WHEN** the configuration sets `wrap_up_minutes` to a negative value
- **THEN** the dispatcher exits with a non-zero code naming the key, and starts no session

#### Scenario: Default idle re-ask interval
- **WHEN** the configuration does not set `idle_reask_minutes`
- **THEN** the idle ask is repeated after 60 minutes of awake time without hub activity

#### Scenario: Invalid idle re-ask interval
- **WHEN** the configuration sets `idle_reask_minutes` to a negative value or a non-integer
- **THEN** the dispatcher exits with a non-zero code naming the key, and starts no session

#### Scenario: Valid reviewer team
- **WHEN** the configuration lists `product`, `app` (technical) and `qa` with kind `reviewer` and `reviews = ["app"]`
- **THEN** the dispatcher starts, and its start summary shows `qa` as a reviewer of `app` with up to 3 review rounds

#### Scenario: Reviewer of an unknown team
- **WHEN** a reviewer team's `reviews` names `web`, which is not a configured team
- **THEN** `check` and the start report the problem naming `qa`, `reviews` and `web`, exit with a non-zero code, and no session starts

#### Scenario: Reviewer of a product team
- **WHEN** a reviewer team's `reviews` names the product team
- **THEN** the dispatcher exits with a non-zero code naming the team and that a reviewed team must be technical

### Requirement: Selecting the next work item
The dispatcher SHALL query `ho inbox --json` for every configured team (with `HO_TEAM` set to that team and `HO_HUB` to the configured hub) and build one candidate list from: each team's `action_required` items, each team's `to_review` items, the sender's turn for each open decision request (see *Sender's turn for a decision request*), and approved changes waiting to be archived (see *Archive gate*). It SHALL pick the candidate with the most recent hub activity first; ties are broken by the order of teams in the configuration. Items marked escalated or stalled MUST be skipped, and so MUST items held while they wait for a handover's result (see *Waiting for a handover's result*) and a worker's items held while it waits for its sender's decision (see *Worker held while it waits for its sender*). A sender's `to_review` item MUST also be skipped while it waits for a reviewer's verdict (see *Review gate*). Escalation handovers (those the dispatcher sent to the owner) MUST NOT become candidates for any team, and review requests (see *Review request after a finished task*) MUST NOT become `review` candidates of the technical team that sent them. The dispatcher MUST NOT edit the teams' handovers or carry task content between repositories itself; its only hub writes are the escalation handovers described in *Escalation to the owner*, the review requests, verdict comments, closes and returns described in *Review request after a finished task*, *Reviewer verdict* and *Rejected verdict*, and `ho sync`.

#### Scenario: Newest handover wins
- **WHEN** `app` has an older `action_required` item and `backend` has just received a newer handover from `app`
- **THEN** the dispatcher runs `backend` first

#### Scenario: Nothing to do
- **WHEN** no team has a selectable candidate
- **THEN** the dispatcher starts no session and waits for the polling interval before checking again

#### Scenario: Escalated item ignored
- **WHEN** the only `action_required` item is marked escalated
- **THEN** the dispatcher treats the hub as having nothing to do

#### Scenario: Escalation handover is not a review item
- **WHEN** the owner has responded to an escalation handover sent from `app`
- **THEN** the dispatcher does not start a `review` session for `app` on that escalation handover

#### Scenario: Held item ignored
- **WHEN** the only `action_required` item is held while its team waits for another team's result
- **THEN** the dispatcher treats the hub as having nothing to do

#### Scenario: Decision request picks the sender
- **WHEN** `app` has asked `product`, the sender of its item, for a decision and no other candidate is newer
- **THEN** the dispatcher runs `product` for that item, not `app`


#### Scenario: Review request is not a review item of the technical team
- **WHEN** the reviewer `qa` has answered a review request sent in the name of `app`
- **THEN** the dispatcher does not start a `review` session for `app` on that review request

## ADDED Requirements

### Requirement: Review request after a finished task
When a technical team that a configured reviewer team reviews records `done` on a handover, the dispatcher SHALL, without a session, send a review request handover in the technical team's name to the reviewer team: expecting a response, tagged `review`, referencing the task's handover, without auto-close. Its body MUST name the task's handover ID and title, the technical team's repository path, the task's commit range in that repository (from the branch head when the task's work began to the branch head when the request is sent; in later rounds also the range since the previous round and the previous rejection's reasons), the technical team's own instructions file (`CLAUDE.md`, and `AGENTS.md` when present) and the verdict format. Exactly one review request SHALL exist per `done`: the dispatcher sends one only when no review request for the task from that team was created after the team's latest `done`, so a restart never loses or repeats a round. A technical team without a reviewer gets no review request.

#### Scenario: Done starts a review
- **WHEN** `app`, reviewed by `qa`, records `done` on a task from `product`
- **THEN** the dispatcher sends one review request from `app` to `qa` that names the task, `app`'s repository, the commit range and `app`'s `CLAUDE.md`, and `ho sync`s

#### Scenario: Restart after done
- **WHEN** the dispatcher restarts after `app`'s `done` and the review request was already sent
- **THEN** it sends no second review request for that `done`

#### Scenario: Team without a reviewer
- **WHEN** `backend`, which no reviewer team reviews, records `done`
- **THEN** no review request is sent and the sender reviews as before

### Requirement: Reviewer sessions
A reviewer team's `action_required` handovers SHALL become its work candidates like any team's: a review request from a team it reviews gets the verdict phase, any other handover addressed to it (for example one expecting a response) gets the act phase. The verdict prompt MUST name the review request, the task, the repository path, the commit range and the instructions file, and MUST tell the agent to read the reviewed repository with read-only commands only, to run a check its instructions allow in a clone inside its own folder or the session temp directory, to commit nothing in the reviewed repository, not to act on the task's handover, and to answer with `ho respond <request>` whose first non-empty line is `Verdict: accepted` or `Verdict: rejected`, followed by the reasons. Reviewer sessions follow the existing session limits, no-progress, stall and escalation rules on the review request.

#### Scenario: Verdict session
- **WHEN** `qa` has an open review request from `app`
- **THEN** the dispatcher runs `qa` in its own folder with the verdict prompt for that request

#### Scenario: Direct question to the reviewer
- **WHEN** `product` sends `qa` a handover expecting a response
- **THEN** the dispatcher runs `qa` for it with the act prompt and the reviewer's read-only rules

### Requirement: Reviewer verdict
The dispatcher SHALL process an answered, still open review request: the first non-empty line of the reviewer's answer (after spaces and Markdown list, quote or emphasis marks, any case) is `Verdict: accepted` or `Verdict: rejected`. For either verdict it MUST comment the verdict with its round, the reviewer and the reasons on the task's handover in the technical team's name, close the review request and record the verdict in the run log, so the product team and the owner see it on the hub. An answer without a verdict line SHALL be returned to the reviewer once with the format; a second answer without one, or a decline of the request by the reviewer, escalates the review request to the owner and lets nothing through.

#### Scenario: Accepted verdict
- **WHEN** `qa` answers the review request with `Verdict: accepted` and reasons
- **THEN** the task's handover gets a comment with `qa`'s accepted verdict and reasons, and the review request is closed

#### Scenario: Answer without a verdict
- **WHEN** `qa` answers the review request without a verdict line
- **THEN** the dispatcher returns the request to `qa` with the expected format, and the sender's review stays held

### Requirement: Review gate
A task's sender SHALL get its `review` session only when, for every recipient that has a reviewer and has finished its part with `done`, a review request created after that recipient's latest `done` has an `accepted` verdict. Until then the task MUST NOT be a review candidate, whatever the state of the review (not yet sent, open, answered, rejected or escalated). The sender's review prompt MUST quote each verdict (reviewer, round, reasons). Recipients without a reviewer are not gated. A reviewer session that stalls, crashes or times out never opens the gate.

#### Scenario: Product reviews after acceptance
- **WHEN** `app` has finished a task from `product` and `qa` has accepted it
- **THEN** the dispatcher runs `product`'s review of the task, and the prompt quotes `qa`'s verdict

#### Scenario: Product waits for the verdict
- **WHEN** `app` has finished a task from `product` and `qa`'s review request is still open
- **THEN** `product` gets no review session for the task, and `status` shows it as waiting for the reviewer's verdict

#### Scenario: Stalled reviewer
- **WHEN** `qa`'s sessions on the review request make no progress until the item is stalled
- **THEN** the review request is handled as any stalled item, and `product` still gets no review session for the task

### Requirement: Rejected verdict
On a `rejected` verdict, when the task's sender is a configured team and the task is not closed, the dispatcher SHALL return the technical team's part in the sender's name with a message that says it was returned for the reviewer's rejected verdict and quotes the reasons. The technical team's next `done` SHALL start a new review round. When the rejected round is the reviewer's `review_rounds`, the dispatcher MUST escalate the task to the owner with the reasons instead of returning it. When the sender is not a configured team or the task is already closed, the verdict comment is the only action and `status` shows the rejection.

#### Scenario: Rejected, fixed, accepted
- **WHEN** `qa` rejects `app`'s task, `app` fixes it and records `done` again, and `qa` accepts the second round
- **THEN** the task was returned to `app` with `qa`'s reasons, a second review request was sent, and only then does `product` review the task

#### Scenario: Too many rejections
- **WHEN** `qa` rejects `app`'s task for the third time with `review_rounds = 3`
- **THEN** the task is not returned again but escalated to the owner with `qa`'s reasons

### Requirement: Read-only reviewer sessions
A reviewer session SHALL run in the reviewer team's own folder and MUST NOT change a repository it reviews. The session's hooks MUST deny a file write or edit outside the reviewer's folder and the session temp directory, and a shell command that works in or names a reviewed repository unless it is a read-only command (reading history, diffs and files, or cloning the repository to a place outside it), with a reason that names the allowed way. Before and after each reviewer session the dispatcher SHALL compare each reviewed repository's branch heads and working-tree status; a difference is a violation: it is logged and reported, the session's verdict does not count, and the review request is escalated to the owner. A reviewer session and a session in a repository it reviews MUST NOT run at the same time.

#### Scenario: Write denied
- **WHEN** a reviewer session tries to edit a file in `app`'s repository
- **THEN** the edit is denied with a reason naming the reviewer's own folder and the session temp directory

#### Scenario: Commit denied
- **WHEN** a reviewer session runs `git commit` in `app`'s repository
- **THEN** the command is denied with a reason naming the read-only commands and the clone

#### Scenario: Change detected after the session
- **WHEN** `app`'s branch head or working tree differs after a reviewer session from before it
- **THEN** the dispatcher reports a read-only violation, does not process that session's verdict, and escalates the review request to the owner

### Requirement: Reporting and predicting the review step
`check`, the start summary, `dry-run`, `status` and plan mode SHALL show reviewer teams and the teams they review; a task held by the review gate SHALL be shown as waiting for the reviewer's verdict with the reviewer, the review request and its state. A prediction SHALL treat a reviewed team's `done` as starting a review request for its reviewer, assume the reviewer's verdict step accepts, and only then predict the sender's review.

#### Scenario: Plan with a reviewer
- **WHEN** plan mode predicts the steps of a task that `app`, reviewed by `qa`, will finish
- **THEN** the predicted steps are `app` apply, `qa` verdict (assumed accepted), then `product` review

### Requirement: Pipeline without a reviewer unchanged
A configuration without a reviewer team, or a technical team that no reviewer reviews, SHALL behave exactly as before this requirement: no review request, no review gate and no read-only rule in its sessions.

#### Scenario: No reviewer configured
- **WHEN** the configuration has only `product` and `app`
- **THEN** `app`'s `done` leads straight to `product`'s review, as before
