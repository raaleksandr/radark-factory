## MODIFIED Requirements

### Requirement: Configuration
The dispatcher SHALL read its settings from one TOML file: the hub path, each team (id, repository path, kind `technical`, `product` or `reviewer`; for a `reviewer` team the technical teams it reviews, `reviews`, the number of rejected verdicts per task before the owner is asked, `review_rounds`, default 3, and what it checks, as inline text `review_focus` or a file `review_focus_file` relative to the configuration file), the Claude Code launch options, the auto-answer rules (default answer and escalation keywords), the product triage settings (triage team, the teams whose questions are triaged — all teams when not given — and the triage limit per handover), the polling interval, the per-item session limit, the session inactivity limit and the session maximum duration (default 180 minutes), the limit check extension (default 60 minutes) and the number of limit checks per session (default 3; 0 turns limit checks off), the wrap-up grace period at the last time limit (default 15 minutes; 0 turns the wrap-up off), the grace period after a wake of the computer, the idle re-ask interval in awake minutes (default 60; 0 asks again only on hub activity), and the run-time directory (logs, state, lock). The former single session timeout key SHALL be accepted as the maximum duration. It MUST refuse to start, with a message naming the problem, if the file is missing a required value, a repository path does not exist, or `ho` or `claude` cannot be found. It MUST also refuse to start, naming the team and the key, when a `reviews` entry names a team that is not configured or is not `technical`, when `reviews`, `review_rounds`, `review_focus` or `review_focus_file` is set on a team that is not a reviewer, when `review_rounds` is not an integer of 1 or more, when `review_focus` is not a non-empty string, when both `review_focus` and `review_focus_file` are set, or when the `review_focus_file` does not exist, cannot be read as UTF-8 or is empty; `check` reports the same problems. A technical team MAY be reviewed by several reviewer teams. A reviewer team that has no focus (neither key nor a `review-focus` template in its workflow profile) is valid; `check`, `dry-run` and the start summary SHALL print a warning naming it.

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

#### Scenario: Two reviewers of one team
- **WHEN** the configuration has reviewer teams `qa` and `security`, both with `reviews = ["app"]`, and each with its own focus file
- **THEN** `check` reports no problem, and the start summary and `dry-run` show `Review: app -> qa (focus: <qa's file>, up to 3 rounds), security (focus: <security's file>, up to 3 rounds)`

#### Scenario: Reviewer without a focus
- **WHEN** a reviewer team sets neither `review_focus` nor `review_focus_file` and its workflow profile has no `review-focus` template
- **THEN** the dispatcher starts, and `check`, `dry-run` and the start summary warn that the reviewer has no review focus and reviews only against the task and the rules it had to follow

#### Scenario: Missing focus file
- **WHEN** a reviewer team's `review_focus_file` names a file that does not exist
- **THEN** `check` and the start exit with a non-zero code naming the team, `review_focus_file` and the path, and no session starts

#### Scenario: Both focus keys
- **WHEN** a reviewer team sets both `review_focus` and `review_focus_file`
- **THEN** `check` and the start exit with a non-zero code naming the team and that only one of the two may be set

### Requirement: Review request after a finished task
When a technical team that one or more configured reviewer teams review records `done` on a handover, the dispatcher SHALL, without a session, send each of those reviewer teams its own review request handover in the technical team's name: expecting a response, tagged `review`, referencing the task's handover, without auto-close. Its body MUST name the task's handover ID and title, the technical team's repository path, the task's commit range in that repository (from the branch head when the task's work began to the branch head when the request is sent; in that reviewer's later rounds also the range since its previous round and its previous rejection's reasons), the technical team's own instructions file (`CLAUDE.md`, and `AGENTS.md` when present) and the verdict format. The body MUST NOT name a subject of review (such as tests, quality assurance, user interface or security); what the reviewer checks comes from its configured focus. Exactly one review request per reviewer SHALL exist per `done`: the dispatcher sends a reviewer one only when no review request for the task from that team to that reviewer was created after the team's latest `done`, so a restart never loses or repeats a request of any reviewer. A technical team without a reviewer gets no review request.

#### Scenario: Done starts a review
- **WHEN** `app`, reviewed by `qa`, records `done` on a task from `product`
- **THEN** the dispatcher sends one review request from `app` to `qa` that names the task, `app`'s repository, the commit range and `app`'s `CLAUDE.md`, and `ho sync`s

#### Scenario: Done starts a review per reviewer
- **WHEN** `app`, reviewed by `qa` and `security`, records `done` on a task from `product`
- **THEN** the dispatcher sends one review request from `app` to `qa` and one from `app` to `security`

#### Scenario: Restart after done
- **WHEN** the dispatcher restarts after `app`'s `done` and the review request was already sent
- **THEN** it sends no second review request for that `done`

#### Scenario: Restart between two requests
- **WHEN** the dispatcher stops after sending `qa`'s review request for `app`'s `done` and before sending `security`'s, and is started again
- **THEN** it sends `security`'s review request and no second request to `qa`

#### Scenario: Team without a reviewer
- **WHEN** `backend`, which no reviewer team reviews, records `done`
- **THEN** no review request is sent and the sender reviews as before

### Requirement: Reviewer sessions
A reviewer team's `action_required` handovers SHALL become its work candidates like any team's: a review request from a team it reviews gets the verdict phase, any other handover addressed to it (for example one expecting a response) gets the act phase. The verdict prompt MUST name the review request, the task, the repository path, the commit range and the instructions file, and MUST tell the agent to read the reviewed repository with read-only commands only, to run a check its instructions allow in a clone inside its own folder or the session temp directory, to commit nothing in the reviewed repository, not to act on the task's handover, and to answer with `ho respond <request>` whose first non-empty line is `Verdict: accepted` or `Verdict: rejected`, followed by the reasons. The verdict prompt MUST tell the agent to review the work against the task and the rules it had to follow, and MUST quote the reviewer team's focus when one is configured: its `review_focus` text, the content of its `review_focus_file` as read when the prompt is built, or else its workflow profile's `review-focus` template. Apart from the quoted focus, the verdict prompt MUST NOT name a subject of review (such as tests, quality assurance, user interface or security). Reviewer sessions follow the existing session limits, no-progress, stall and escalation rules on the review request.

#### Scenario: Verdict session
- **WHEN** `qa` has an open review request from `app`
- **THEN** the dispatcher runs `qa` in its own folder with the verdict prompt for that request

#### Scenario: Focus from inline text
- **WHEN** `qa` has `review_focus = "Check that every new behaviour has a test that fails without it."` and an open review request
- **THEN** `qa`'s verdict prompt quotes that text as its review focus

#### Scenario: Focus from a file
- **WHEN** `security` has `review_focus_file = "security-focus.md"` and the file is edited between two of its sessions
- **THEN** each verdict prompt quotes the file's content as it was when that prompt was built

#### Scenario: Focus from a profile template
- **WHEN** `qa` sets no focus key and its workflow profile has a `review-focus` template
- **THEN** `qa`'s verdict prompt quotes the rendered template as its review focus

#### Scenario: No focus
- **WHEN** `qa` has no focus configured
- **THEN** its verdict prompt asks it to review the work against the task and the rules it had to follow, and names no subject such as tests or security

#### Scenario: Direct question to the reviewer
- **WHEN** `product` sends `qa` a handover expecting a response
- **THEN** the dispatcher runs `qa` for it with the act prompt and the reviewer's read-only rules

### Requirement: Review gate
A task's sender SHALL get its `review` session only when, for every recipient that has one or more reviewers and has finished its part with `done`, each of that recipient's reviewers has a review request created after the recipient's latest `done` with an `accepted` verdict. Until then the task MUST NOT be a review candidate, whatever the state of any of those reviews (not yet sent, open, answered, rejected or escalated). The sender's review prompt MUST quote each verdict (reviewer, round, reasons). Recipients without a reviewer are not gated. A reviewer session that stalls, crashes or times out never opens the gate.

#### Scenario: Product reviews after acceptance
- **WHEN** `app` has finished a task from `product` and `qa` has accepted it
- **THEN** the dispatcher runs `product`'s review of the task, and the prompt quotes `qa`'s verdict

#### Scenario: Product waits for every reviewer
- **WHEN** `app`, reviewed by `qa` and `security`, has finished a task from `product`, `qa` has accepted it and `security`'s review request is still open
- **THEN** `product` gets no review session for the task, and `status` shows it as waiting for `security`'s verdict

#### Scenario: Both reviewers accept
- **WHEN** `qa` and `security` have both accepted `app`'s latest `done`
- **THEN** the dispatcher runs `product`'s review of the task, and the prompt quotes both verdicts

#### Scenario: Product waits for the verdict
- **WHEN** `app` has finished a task from `product` and `qa`'s review request is still open
- **THEN** `product` gets no review session for the task, and `status` shows it as waiting for the reviewer's verdict

#### Scenario: Stalled reviewer
- **WHEN** `qa`'s sessions on the review request make no progress until the item is stalled
- **THEN** the review request is handled as any stalled item, and `product` still gets no review session for the task

### Requirement: Rejected verdict
When at least one reviewer rejects a technical team's latest `done`, the dispatcher SHALL wait until every reviewer of that team has a processed verdict for that `done`, and then, when the task's sender is a configured team and the task is not closed, return the technical team's part once in the sender's name with a message that says it was returned for the rejected verdicts and quotes every rejecting reviewer's reasons. Exactly one such return SHALL be made per `done`, also across a restart. The technical team's next `done` SHALL start a new review round for every reviewer. Rounds and rejections are counted per reviewer. When a rejecting reviewer has rejected the task as many times as its `review_rounds`, the dispatcher MUST escalate the task to the owner with every rejecting reviewer's reasons instead of returning it. When the sender is not a configured team or the task is already closed, the verdict comments are the only action and `status` shows the rejection.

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

### Requirement: Read-only reviewer sessions
A reviewer session SHALL run in the reviewer team's own folder and MUST NOT change a repository it reviews. The session's hooks MUST deny a file write or edit outside the reviewer's folder and the session temp directory, and a shell command that works in or names a reviewed repository unless it is a read-only command (reading history, diffs and files, or cloning the repository to a place outside it), with a reason that names the allowed way. Before and after each reviewer session the dispatcher SHALL compare each reviewed repository's branch heads and working-tree status; a difference is a violation: it is logged and reported, the session's verdict does not count, and the review request is escalated to the owner. A reviewer session and a session in a repository it reviews MUST NOT run at the same time, and two reviewer sessions that review the same repository MUST NOT run at the same time, so a violation is always attributed to the session that caused it.

#### Scenario: Write denied
- **WHEN** a reviewer session tries to edit a file in `app`'s repository
- **THEN** the edit is denied with a reason naming the reviewer's own folder and the session temp directory

#### Scenario: Commit denied
- **WHEN** a reviewer session runs `git commit` in `app`'s repository
- **THEN** the command is denied with a reason naming the read-only commands and the clone

#### Scenario: Change detected after the session
- **WHEN** `app`'s branch head or working tree differs after a reviewer session from before it
- **THEN** the dispatcher reports a read-only violation, does not process that session's verdict, and escalates the review request to the owner

#### Scenario: Two reviewers one at a time
- **WHEN** `qa` and `security` both have an open review request for `app`'s task
- **THEN** their verdict sessions run one after the other, not at the same time

### Requirement: Reporting and predicting the review step
`check`, the start summary, `dry-run`, `status` and plan mode SHALL show reviewer teams and the teams they review; the start summary and `dry-run` SHALL show, per reviewed team, every reviewer with the source of its focus (the focus file's path, inline text, the profile template, or no focus) and its rounds limit. A task held by the review gate SHALL be shown as waiting for the reviewers' verdicts with, for every reviewer that has not accepted, the reviewer, the review request and its state. A prediction SHALL treat a reviewed team's `done` as starting a review request for each of its reviewers, assume each reviewer's verdict step accepts, and only then predict the sender's review.

#### Scenario: Plan with a reviewer
- **WHEN** plan mode predicts the steps of a task that `app`, reviewed by `qa`, will finish
- **THEN** the predicted steps are `app` apply, `qa` verdict (assumed accepted), then `product` review

#### Scenario: Plan with two reviewers
- **WHEN** plan mode predicts the steps of a task that `app`, reviewed by `qa` and `security`, will finish
- **THEN** the predicted steps are `app` apply, `qa` verdict and `security` verdict (both assumed accepted), then `product` review
