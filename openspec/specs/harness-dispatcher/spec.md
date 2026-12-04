# harness-dispatcher Specification

## Purpose

Our own Python dispatcher that replaces the owner in the manual workflow: it reads the handover hub, wakes the right Claude Code team agent one session at a time, keeps the agent moving through pre-agreed stops, gates archiving on the author's approval, and leaves a log the owner can audit.

## Requirements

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

### Requirement: Selecting the next work item
The dispatcher SHALL query `ho inbox --json` for every configured team (with `HO_TEAM` set to that team and `HO_HUB` to the configured hub) and build one candidate list from: each team's `action_required` items, each team's `to_review` items, the sender's turn for each open decision request (see *Sender's turn for a decision request*), and approved changes waiting to be archived (see *Archive gate*). It SHALL pick the candidate with the most recent hub activity first; ties are broken by the order of teams in the configuration. Items marked escalated or stalled MUST be skipped, and so MUST items held while they wait for a handover's result (see *Waiting for a handover's result*) a worker's items held while it waits for its sender's decision (see *Worker held while it waits for its sender*), and a team's items held while a wait its session reported does not hold yet (see *Waiting for a condition*). A sender's `to_review` item MUST also be skipped while it waits for a reviewer's verdict (see *Review gate*). Escalation handovers (those the dispatcher sent to the owner) MUST NOT become candidates for any team, and review requests (see *Review request after a finished task*) MUST NOT become `review` candidates of the technical team that sent them. The dispatcher MUST NOT edit the teams' handovers or carry task content between repositories itself; its only hub writes are the escalation handovers described in *Escalation to the owner*, the review requests, verdict comments, closes and returns described in *Review request after a finished task*, *Reviewer verdict* and *Rejected verdict*, and `ho sync`.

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

#### Scenario: Item held by a reported wait ignored
- **WHEN** the only `action_required` item of `product` is held because its last session ended with `WAITING: HO-20261203-cd34 closed` and HO-20261203-cd34 is open
- **THEN** the dispatcher treats the hub as having nothing to do

#### Scenario: Decision request picks the sender
- **WHEN** `app` has asked `product`, the sender of its item, for a decision and no other candidate is newer
- **THEN** the dispatcher runs `product` for that item, not `app`

#### Scenario: Review request is not a review item of the technical team
- **WHEN** the reviewer `qa` has answered a review request sent in the name of `app`
- **THEN** the dispatcher does not start a `review` session for `app` on that review request

### Requirement: Phase prompts
For each selected candidate the dispatcher SHALL choose a phase and send the team agent a prompt that names the handover ID, the phase and the expected next step:
- a technical team's new handover → **propose**: read the handover, acknowledge it, create an OpenSpec change citing the handover ID;
- a technical team's handover whose change is proposed → **apply**: implement the change; report `ho done` when finished, or send a handover to another team if it needs one;
- a handover returned to a technical team → **apply** on the same change, following the return comments;
- an author's `to_review` item → **review**: close the handover if the result is accepted, or return it with the request;
- an approved change → **archive**: archive the OpenSpec change;
- a product team's `action_required` item → **act** on the handover per the hub guide, without creating an OpenSpec change for routine work.
A technical handover's change counts as proposed only when the dispatcher knows it: the propose session named it, or a change in the team repository cites the handover ID. A propose session after which no such change is known, whatever its outcome, MUST leave the handover new, so that its next session is propose again; the dispatcher SHALL log this and show it on the console. The no-progress rule of *Session outcome* still applies to these repeated propose sessions.
Every prompt MUST also carry the standing rule: never ask the user; choose the best variant, record the assumption in the change, and continue; stop only when the phase is complete or blocked by something outside the repository.
Every session the dispatcher starts, new or resumed, MUST also carry the long-wait rule in its system prompt: do not wait silently on a command or a background task for longer than the check interval; check its progress at least once per interval (its latest output, a progress counter, whether the process is alive); if two checks in a row show no progress, treat it as hung: stop it, record what was seen, and continue another way or report it. The check interval SHALL be half the configured inactivity limit (`loop.session_idle_minutes`), rounded down to whole minutes, and at least 1 minute (10 minutes with the default 20-minute limit), and the rule SHALL state both the interval and the inactivity limit. The inactivity limit and what counts as activity are unchanged.

#### Scenario: New task goes to propose
- **WHEN** `app` has a new `action_required` handover `HO-20261016-ab12` with no change recorded for it
- **THEN** the session prompt asks the agent to read `HO-20261016-ab12`, acknowledge it and create an OpenSpec change citing that ID

#### Scenario: Returned task continues the same change
- **WHEN** the author returns a handover whose change `add-export` is recorded for `app`
- **THEN** the prompt asks the agent to continue `add-export` according to the return comments, and not to create a new change or archive

#### Scenario: Propose cut before the change exists
- **WHEN** the propose session for `HO-20261026-rs56` acknowledges the handover and then ends with an API error, and no change in `app` cites `HO-20261026-rs56`
- **THEN** the console shows that propose created no change, and the next session for `HO-20261026-rs56` is propose, not apply

#### Scenario: Propose that failed after creating the change
- **WHEN** a propose session ends with an error and gives no `CHANGE:` line, but a change `fix-scroll` in the team repository cites the handover ID
- **THEN** `fix-scroll` is recorded for the handover and the next session is apply on `fix-scroll`

#### Scenario: Repeated propose without progress stalls
- **WHEN** two consecutive propose sessions for the same handover end with no change, no hub activity, no commits and no checked tasks
- **THEN** the item is marked stalled and escalated to the owner, as for any item without progress

#### Scenario: Record from an older dispatcher
- **WHEN** a stored record says phase `propose` with no change, the handover is not returned and the hub shows no `done` by the team
- **THEN** the next session for that handover is propose

#### Scenario: Long-wait rule with the default limit
- **WHEN** the dispatcher starts or resumes any session with the default inactivity limit of 20 minutes
- **THEN** the session's system prompt carries the standing rule and the long-wait rule with a check interval of 10 minutes, and names the 20-minute limit

#### Scenario: Long-wait rule follows the configured limit
- **WHEN** `loop.session_idle_minutes` is 30
- **THEN** the long-wait rule names a check interval of 15 minutes and the 30-minute limit

#### Scenario: Non-integer limit rounds the interval down
- **WHEN** `loop.session_idle_minutes` is 25, or 2.5
- **THEN** the long-wait rule names a check interval of 12 minutes, or of 1 minute with the 2.5-minute limit

### Requirement: Archive only after the author closes
The propose prompt SHALL tell a technical team that the change's tasks must not include archiving the change or syncing its specs, and that archive is a separate phase run after the author closes the handover. Every apply prompt, for a new or a returned handover, SHALL tell the team not to archive the change and not to sync its specs, and to end with `ho done`, leaving any archive task unchecked.

#### Scenario: Propose prompt keeps archive out of the tasks
- **WHEN** the dispatcher starts a propose session of `app` for `HO-20261104-hk78`
- **THEN** the prompt says the change's tasks must not include archiving or spec sync, because archive runs after the author closes the handover

#### Scenario: Apply prompt for a new handover forbids archiving
- **WHEN** the dispatcher starts an apply session of `app` for a handover that was not returned
- **THEN** the prompt tells it not to archive the change and not to sync its specs, and to report with `ho done`

#### Scenario: Apply prompt for a returned handover forbids archiving
- **WHEN** the dispatcher starts an apply session for a handover the author returned
- **THEN** the prompt tells it not to archive the change and not to sync its specs, as for a new handover

#### Scenario: Archive prompt unchanged
- **WHEN** the dispatcher starts an archive session after the author closed the handover
- **THEN** the prompt asks to archive the change, as before

### Requirement: Local TODO entries reach the product team
The apply prompt SHALL tell a technical team that, when its work added an entry to its repository's own TODO or backlog or materially changed one, it names each entry in its `ho done` summary on a `Local TODO:` line (id, title, one line why), and omits the line otherwise. The review prompt SHALL tell the product team to decide for each named entry whether it belongs in the product backlog, record those that do, and state the decision in its close or return message.

#### Scenario: Apply prompt asks for local TODO entries
- **WHEN** the dispatcher starts an apply session of `backend` for `HO-20261103-mp90`
- **THEN** the prompt asks `backend` to list, on a `Local TODO:` line of its `ho done` summary, every entry of its own TODO it added or materially changed, with id, title and one line why

#### Scenario: Review prompt asks the product team to take them in
- **WHEN** the dispatcher starts a review session of `product` for `HO-20261103-mp90`
- **THEN** the prompt asks it to decide for each entry on a result's `Local TODO:` line whether it belongs in the product backlog, record those that do, and say what it decided when it closes or returns the handover

#### Scenario: A missing backlog entry does not return the work
- **WHEN** a result names a local TODO entry that the product backlog does not have yet
- **THEN** the review prompt tells the product team to add it itself; the missing entry is not a reason to return the handover

#### Scenario: Other phases unchanged
- **WHEN** the dispatcher builds a propose, archive or act prompt
- **THEN** the prompt does not mention local TODO entries

### Requirement: Claude Code sessions per repository
The dispatcher SHALL run each phase as a new non-interactive Claude Code session (`claude -p`) with the team repository as working directory, using the owner's own installation and login, so the repository's CLAUDE.md, skills, settings and hooks load. It MUST NOT pass any API key of its own to the session and MUST NOT use a mode that skips the repository's settings or the login. At most one session SHALL run in a repository and for a handover at any moment, and at most the configured number of sessions in all (see *Number of parallel sessions*), except that a read-only consultation (a limit check, a triage consultation) runs next to the session it serves and does not count; when the dispatcher is stopped or the owner ends a session, its consultation is ended with it. A lock in the run-time directory MUST prevent a second dispatcher instance from starting. A handover MAY be marked in the state to continue its previous session, in which case the next phase resumes that session instead of starting a new one.

#### Scenario: Session in the right repository
- **WHEN** the dispatcher selects a `app` candidate
- **THEN** a `claude -p` session runs with `D:\work\app` (from the configuration) as working directory and receives the phase prompt

#### Scenario: Second instance refused
- **WHEN** the owner starts the dispatcher while another instance holds the lock
- **THEN** the new instance exits with a message and starts no session

#### Scenario: Kept session resumed
- **WHEN** a handover is marked to continue in one session and its propose phase has ended
- **THEN** the apply phase resumes the propose session by its session ID

#### Scenario: Owner ends the run during a limit check
- **WHEN** the owner presses Ctrl+C twice while a limit check runs next to a work session
- **THEN** both process trees are ended and the work session's outcome is `interrupted` with cause owner

#### Scenario: Two candidates for one repository
- **WHEN** two sessions may run in parallel and the two newest candidates are both for `app`
- **THEN** one `app` session runs, and the other candidate waits until it has ended, while a candidate of another team may start

### Requirement: Session outcome
The dispatcher SHALL save each session's full event stream to its own file and classify the outcome as one of: `finished` (normal end with a final result), `error` (non-zero exit or failure event, including a session ended by a time limit), `waiting_for_owner` (an escalation was recorded, a permission request was denied and the session did not complete its phase, see "Permission denial in a completed phase", or the worker reported that only the owner can unblock it, see "Worker blocked on the owner"), `question` (the agent's question was recorded for product triage and nothing was escalated), `usage_limit` (the plan's usage limit was hit), `interrupted` (the session was ended because the computer slept, the owner ended it with a second Ctrl+C, or the dispatcher stopped while it ran; see "Session after a wake" and "Recovery of an interrupted session"). An `interrupted` session MUST NOT count as an error or as no progress. A session ended by a time limit SHALL be logged with the limit that ended it (`idle_timeout` or `max_time`). After a `usage_limit` outcome it MUST start no new session until the configured back-off has passed. A session for a handover makes progress if, since its item's work began in that session, the hub shows new activity by the team on that handover or a new handover from that team, the team repository has new commits, or the item's OpenSpec change has more checked tasks. In the apply and act phases, new commits count only if at least one of them changes a file outside the item's own OpenSpec change directory; commits that change only files inside it (for example a note in `tasks.md` that the work still waits) MUST NOT count as progress, while more checked tasks in that change still do. A session that ends `finished` with a valid wait that does not hold yet (see *Waiting for a condition*) SHALL NOT be counted as no progress, and its count of sessions without progress SHALL NOT change. If a session for a handover ends without progress, the dispatcher SHALL count it as no progress; after the configured number of sessions without progress the item MUST be marked stalled and escalated.

#### Scenario: Normal end
- **WHEN** the session exits with code 0 and a final result, with no denials and no escalations
- **THEN** the outcome is `finished` and the session ID is recorded

#### Scenario: Usage limit
- **WHEN** a session reports a rate-limit failure
- **THEN** the outcome is `usage_limit` and the dispatcher waits for the back-off before starting any session

#### Scenario: Agent going in circles
- **WHEN** two consecutive apply sessions for the same handover end without hub activity, new commits or newly checked tasks
- **THEN** the item is marked stalled, escalated to the owner, and no further session is started for it

#### Scenario: Work without hub activity counts
- **WHEN** an apply session ends with no hub event but with two new commits in the team repository that change source files
- **THEN** it counts as progress and the no-progress counter is reset

#### Scenario: Checked tasks count
- **WHEN** an apply session ends with no hub event and no commit, but three more tasks checked in the change's `tasks.md`
- **THEN** it counts as progress

#### Scenario: Only a waiting note in the change
- **WHEN** two consecutive apply sessions for HO-20261031-fg56 each end with one commit that changes only `openspec/changes/app-faster-resizing/tasks.md`, with no more checked tasks and no hub activity
- **THEN** neither counts as progress, the console says the commits changed only the change's own files, and after the second the item is marked stalled and escalated to the owner

#### Scenario: Change notes with real work
- **WHEN** an apply session's commits change the change's `tasks.md` and also a test file outside the change directory
- **THEN** it counts as progress

#### Scenario: Session that reports a wait
- **WHEN** an act session of `product` for HO-20261203-ab12 ends without hub activity, commits or checked tasks, and its final message ends with `WAITING: HO-20261203-cd34 closed` while HO-20261203-cd34 is open
- **THEN** it is not counted as no progress, the item's count of sessions without progress does not change, and the item is held

#### Scenario: Interrupted is not an error
- **WHEN** a session is ended because the computer slept and it gives no sign of life after the wake
- **THEN** its outcome is `interrupted`, the no-progress counter of its item does not change, and the console end line names the cause

#### Scenario: Denial with an incomplete phase
- **WHEN** an apply session ends normally with one permission denial and the worker has not marked its part `done` or `declined`
- **THEN** the outcome is `waiting_for_owner` and the item is escalated with the reason `permission denied: <tool>`

### Requirement: Permission denial in a completed phase
A work-item session whose only reason to wait for the owner is a permission denial SHALL NOT be escalated when it completed its phase: it ended normally (exit 0, a final result, hooks loaded, no time limit, not interrupted) and during it the phase's signal appeared — propose: the change exists; apply or act: the worker marked `done` or `declined`; review: the handover was closed or returned to the worker; archive: the change directory is gone. Such a session SHALL get the outcome `finished`, and that outcome SHALL be the one the dispatcher reports for it everywhere: the console end line (and so `console.log` and the goal report's steps), the `session_end` event in the run log and the session entry in the item's record. Its end line SHALL name the denials after the duration, as `→ finished (<duration>; <N> permission denial(s), not escalated)`, and its `session_end` event and session entry SHALL carry `unescalated_denials` with their count. The outcome `waiting_for_owner` SHALL be reported only for a session that really waits for the owner. Any other denial session SHALL be escalated as before. Sessions without a work item are not affected.

#### Scenario: Agent works around a denial and finishes
- **WHEN** an apply session has a PowerShell `Stop-Process` denied, stops its test run another way, marks its part `done` and exits with code 0 and a final result
- **THEN** the outcome is `finished`, no escalation handover is sent, the console shows the denial line and a line that the phase was completed despite it, and the run log has `denial` and `denial_not_escalated`

#### Scenario: Denial and an escalation together
- **WHEN** a session has a permission denial and also asks a question with an escalation keyword, then marks its part `done`
- **THEN** the item is escalated with both reasons, as before

#### Scenario: Denial in a session cut by a time limit
- **WHEN** a session with a permission denial is ended by the maximum duration
- **THEN** the phase is not complete and the item is escalated, as before

#### Scenario: Outcome line of a completed phase with a denial
- **WHEN** an apply session for HO-20261101-aaaa has one Bash denial, marks its part `done` and ends normally after 2 h 15 min
- **THEN** the console end line reads `app · apply · HO-20261101-aaaa → finished (2 h 15 min; 1 permission denial, not escalated)`, the run log's `session_end` has outcome `finished`, `denials` 1 and `unescalated_denials` 1, the item's session entry has outcome `finished`, and no line or record of that session says `waiting_for_owner`

#### Scenario: Escalated denial still waits for the owner
- **WHEN** a session has a permission denial and an escalation marker, or a denial without completing its phase
- **THEN** its end line, `session_end` and session entry say `waiting_for_owner`, without `unescalated_denials`

### Requirement: Permission denial before a decision request
A propose, apply or act session whose only reason to wait for the owner is permission denials, that ended normally and during which its team left a decision request on its handover SHALL NOT be escalated or retried for those denials: its outcome SHALL be `finished`, reported as for a denial in a completed phase. This SHALL NOT apply when the session ends with a `BLOCKED: owner` line whose reason is not a denial.

#### Scenario: Denials, then a decision request
- **WHEN** an apply session of `app` for HO-20261101-aaaa has two hook denials and one classifier denial, then runs `ho comment HO-20261101-aaaa -m "Decision needed: keep v1 or move to v2?"` and ends normally
- **THEN** its outcome is `finished` with 3 permission denials not escalated, no escalation handover is sent to the owner, no denial retry starts, the run log has the three `denial` events and a `denial_not_escalated` event, and the next session for HO-20261101-aaaa is the sender's decision session

#### Scenario: Denials without a decision request
- **WHEN** an apply session has a classifier denial, does not mark its part `done` and ends normally without a decision request
- **THEN** the outcome is `waiting_for_owner` and the item is escalated to the owner as before

#### Scenario: Decision request and an owner question for money
- **WHEN** an apply session has a denial, leaves a decision request and ends with `BLOCKED: owner — go-ahead for a paid benchmark (up to $0.30)`
- **THEN** the outcome is `waiting_for_owner` and the owner receives an escalation naming the paid benchmark, as before

#### Scenario: Older request does not count
- **WHEN** `app` left a decision request on HO-20261101-aaaa before the session started and the session ends with a denial and no new request
- **THEN** the session is handled as a denial without a decision request

### Requirement: Visibility of a denial that was not escalated
For a denial that was not escalated the dispatcher SHALL keep the `denial` event and its `!` console line, also log `denial_not_escalated` (team, handover, phase, session, denials, and whether the phase was completed or the session ended with a decision request) and print one `!` line that the phase was completed despite it, or, for a session that ended with a decision request, that it ended with a decision request despite it. It SHALL keep the denials with the item and name each (tool, shortened command or input) in the prompt of the item's next review, asking the reviewer to check that nothing required was skipped; then drop them. A sender's decision session SHALL NOT drop them. A goal report SHALL list them under "Permission denials not escalated" with item, team, phase, tool and command.

#### Scenario: Reviewer told about the denial
- **WHEN** the next session for that item is the author's review
- **THEN** the review prompt names the denied PowerShell command and asks the reviewer to check that nothing required was skipped because of it

#### Scenario: Goal report lists the denial
- **WHEN** a goal run ends after a session whose denial was not escalated
- **THEN** the report has a section "Permission denials not escalated" naming the item, team, phase, tool and command

#### Scenario: Line for a session ended by a decision request
- **WHEN** an apply session of `app` for HO-20261101-aaaa has one Bash denial and ends with a decision request
- **THEN** the console shows `app HO-20261101-aaaa: session ended with a decision request despite the permission denial (Bash); not escalated`, the `denial_not_escalated` event says it ended with a decision request, and the denial is named in the prompt of the item's later review, not consumed by the sender's decision session

### Requirement: Worker blocked on the owner
The apply and act prompts SHALL tell the worker: when it waits for another team's handover, stop without committing or commenting only to record that it still waits; when a decision is needed that its team's instructions (its `CLAUDE.md`, the owner's goal) allow the team to take, take it, record it in the change, inform the owner with a non-blocking handover (expecting only an acknowledgement) and continue; when only the owner can unblock it — what those instructions reserve for the owner, or, where they say nothing, a decision, money, credentials, a production step — end its final message with one line `BLOCKED: owner — <what is needed>`. When a work session ends with such a line as the last `BLOCKED:` line of its result and did not complete its phase (apply or act: the worker's part is not marked `done`, `declined` or answered), its outcome SHALL be `waiting_for_owner`, and the item MUST be escalated to the owner at once with the text after the dash as the reason, without waiting for `no_progress_limit`. A session that completed its phase is handled as before, whatever its last line says. The console escalation line and the run log SHALL carry the reason.

#### Scenario: Paid step needs the owner
- **WHEN** an apply session of `backend` for HO-20261031-fg56 ends with `BLOCKED: owner — go-ahead for a paid benchmark (up to $0.30)` and `backend` has not answered the handover
- **THEN** its outcome is `waiting_for_owner`, the owner receives an escalation handover naming the paid benchmark, and no further session is started for HO-20261031-fg56 until the owner answers

#### Scenario: Blocked line after the phase was completed
- **WHEN** an apply session marks its part `done` and its final message also ends with a `BLOCKED: owner — …` line
- **THEN** it is handled as a completed phase and nothing is escalated

#### Scenario: No line, no change
- **WHEN** an apply session ends normally without completing its phase and without a `BLOCKED:` line
- **THEN** the outcome and progress rules are the same as before this requirement

#### Scenario: Waiting for another team
- **WHEN** an apply session sends its own handover to `backend` with `ho new` and stops that part
- **THEN** it is not escalated; the item is held as described in "Waiting for a handover's result"

#### Scenario: Prompt tells the team to decide what its policy allows
- **WHEN** the dispatcher builds an apply or act prompt
- **THEN** the prompt tells the worker to take the decisions its team's instructions allow, record them, inform the owner with a handover that expects only an acknowledgement, and use `BLOCKED: owner` only for what those instructions reserve for the owner or, where they say nothing, for a decision, money, credentials or a production step

### Requirement: Session time limits
Both limits SHALL count only time while the computer is awake. The dispatcher SHALL end a running session (the whole process tree) when its event stream has produced no event other than a tool progress heartbeat for the configured inactivity limit (default 20 minutes), or when it has run for the configured maximum duration (default 180 minutes), whichever comes first. For a work session the maximum duration is a checkpoint: a limit check MAY extend it (see "Limit check at the maximum duration"), and when no extension is left the session is asked to wrap up instead of being cut (see "Wrap-up at the last time limit"). A session that is not checked and not wrapped up ends at the maximum duration. An active session MUST NOT be ended by the inactivity limit. When a session ended by a time limit made progress, the next session for that item SHALL resume it, with a message saying it was stopped by a time limit, that the working tree may hold a partial edit, and to check the state and continue the phase; a session ended by a time limit without progress SHALL start no resume and counts as no progress.

#### Scenario: Hung session cut early
- **WHEN** a session's stream has been silent for 20 minutes
- **THEN** the dispatcher ends it, logs `idle_timeout`, and does not wait for the maximum duration

#### Scenario: Hung tool call cut
- **WHEN** a tool call has run for 20 minutes and the stream has carried only tool progress heartbeats meanwhile
- **THEN** the dispatcher ends the session and logs `idle_timeout`

#### Scenario: Long productive session not cut
- **WHEN** a work session keeps producing stream events for 5 hours and each of its limit checks answers `progressing`
- **THEN** it is not ended (checkpoints at 3, 4 and 5 hours; with the defaults it is asked to wrap up after 6 hours)

#### Scenario: Unchecked session ends at the maximum duration
- **WHEN** a goal check session has run for 180 minutes with the default configuration
- **THEN** it is ended and logged with `max_time`, without a limit check and without a wrap-up

#### Scenario: Continue after a limit
- **WHEN** an apply session was ended by `max_time` after committing part of the change
- **THEN** the item's next session resumes that session with the "stopped by a time limit, check and continue" message

#### Scenario: Timeout without progress
- **WHEN** a session was ended by `idle_timeout` with no hub activity, no commits and no newly checked tasks
- **THEN** the next session for the item starts fresh and the no-progress counter increases

#### Scenario: Sleep does not end a session by a time limit
- **WHEN** a `review` session starts at 01:15, the computer sleeps from 01:17 to 03:17 and the session goes on producing events after the wake
- **THEN** the session is not ended by `max_time` or `idle_timeout`, and its awake time counts about 2 minutes before the sleep

#### Scenario: Extended session ends at its new deadline
- **WHEN** a session was extended once from 180 to 240 minutes and its next limit check answers `hung`
- **THEN** it is ended at about 240 minutes and logged with `max_time`

### Requirement: Limit check at the maximum duration
When a work session for a handover reaches its maximum duration and limit checks are on, the dispatcher SHALL NOT end it at once. It SHALL start a limit check consultation with the product team (the triage team, else the first product team) while the session keeps running. The check SHALL receive a digest of the session and return one verdict, `progressing` or `hung`, with a reason. It MUST NOT modify files, run `ho` write commands or contact other teams.

#### Scenario: Check instead of a cut
- **WHEN** a `app` apply session for HO-20261028-vw90 reaches its maximum duration of 180 minutes
- **THEN** the session is not ended, a limit check consultation starts in the product team's repository, and the console shows that the product team is asked whether the session is hung

#### Scenario: Digest of the session
- **WHEN** a limit check starts
- **THEN** its prompt names the team, handover, phase and how long the session has run, and gives the session's recent status texts and tool calls, the tool running now and for how long, the time since the session's last event other than a heartbeat, and the session's progress so far (new commits, newly checked tasks, hub activity)

#### Scenario: Consultations are not checked
- **WHEN** a triage consultation, a limit check, a goal check or an idle ask reaches the maximum duration
- **THEN** it is ended as before, without a limit check

#### Scenario: Check changes nothing
- **WHEN** a limit check has ended
- **THEN** the product repository and the hub have no changes made by it

### Requirement: Verdict of a limit check
For `progressing`, the dispatcher SHALL move the session's deadline forward by the configured extension and check again at the new deadline. After the configured number of extensions the session MUST NOT be checked again at its deadline; it SHALL be asked to wrap up (see "Wrap-up at the last time limit"). For `hung`, a missing or malformed verdict, or a failed check, the session SHALL be ended by `max_time` as before, without a wrap-up; after `hung` the resume message SHALL carry the product team's reason. Every verdict SHALL be written to the run log.

#### Scenario: Progressing session extended
- **WHEN** the limit check of a session at 180 minutes answers `progressing` because the session runs its final test suite
- **THEN** the session goes on, its new deadline is 240 minutes, and the log and the console show the verdict, the reason and the extension

#### Scenario: Extensions used up
- **WHEN** a session has been extended 3 times (the default) and reaches its deadline again
- **THEN** it is not checked again and is asked to wrap up

#### Scenario: Hung session ended
- **WHEN** the limit check answers `hung` because the session has repeated the same failing command for an hour
- **THEN** the session is ended by `max_time` without a wrap-up, and if it made progress, the item's next session resumes it with the time-limit message and the product team's reason

#### Scenario: Check fails
- **WHEN** the limit check ends with an error or a verdict that does not fit the expected structure
- **THEN** the session is ended by `max_time` without a wrap-up, as if the check had answered `hung`, and the problem is shown on the console

#### Scenario: Session ends during the check
- **WHEN** the checked session finishes, or is ended by the inactivity limit, while its limit check runs
- **THEN** the check is ended, its verdict is ignored, and the session's outcome is classified as without the check

#### Scenario: Checks turned off
- **WHEN** the configuration sets the number of limit checks to 0
- **THEN** a work session at its maximum duration is not checked and is asked to wrap up at once

### Requirement: Wrap-up at the last time limit
When a work session for a handover reaches its deadline with no extension left (checks used up, checks off, or no product team) and the wrap-up grace period is not 0, the dispatcher SHALL NOT cut it by `max_time`. It SHALL end the process and at once resume the same session with a wrap-up prompt, limited to the grace period, without a limit check or a second wrap-up. Sessions judged `hung` or whose check failed, and non-work sessions, SHALL NOT be wrapped up.

#### Scenario: Checks turned off
- **WHEN** the configuration sets the number of limit checks to 0 and a work session reaches 180 minutes
- **THEN** it is asked to wrap up at 180 minutes, without a limit check

#### Scenario: Hung session gets no wrap-up
- **WHEN** the limit check of a session answers `hung`
- **THEN** the session is ended by `max_time` and no wrap-up session starts

#### Scenario: Wrap-up turned off
- **WHEN** the configuration sets `wrap_up_minutes = 0` and a work session's extensions are used up
- **THEN** it is ended by `max_time` at its deadline, as before

### Requirement: Wrap-up prompt
The wrap-up prompt SHALL give the grace period, say the running step was cut off, and ask the session to check `git status`, start no new work, commit what works, report what is done the way its phase reports it, and name what is left on a `Left:` line. For apply it SHALL ask to check off finished tasks and report with `ho done` starting `Wrapped up at the time limit.`.

#### Scenario: Apply wrap-up prompt
- **WHEN** an apply session for HO-20261028-vw90 is asked to wrap up with the default grace period
- **THEN** the resumed session's prompt names the 15-minute grace period, asks to check `git status`, commit what works, check off finished tasks and report with `ho done HO-20261028-vw90` starting `Wrapped up at the time limit.` with a `Left:` line, and not to archive

### Requirement: Outcome of a wrap-up
The stopped first part SHALL be classified `interrupted` and MUST NOT count as an error. The step's outcome SHALL be the wrap-up session's outcome, and the item's progress SHALL be measured from the first part's start. A wrap-up session still running at the end of the grace period SHALL be ended by `max_time`, and the rules for a session ended by a time limit apply to it. The inactivity limit, the wake grace period and the owner's Ctrl+C SHALL apply to the wrap-up session as to any session.

#### Scenario: Progressing session wraps up after its last extension
- **WHEN** an apply session was extended 3 times, reaches its deadline again, and in its wrap-up session commits, checks off its finished tasks and reports with `ho done` within 15 minutes
- **THEN** the step's outcome is `finished` (not `error`, not `max_time`), the console shows that the session is asked to wrap up, and the run log has `wrap_up_start` and `wrap_up` events with the extensions used, the grace period and the outcome

#### Scenario: Session ignores the wrap-up
- **WHEN** the wrap-up session keeps working past the 15-minute grace period
- **THEN** it is ended by `max_time`, its outcome is `error`, and the `wrap_up` event records `max_time`

### Requirement: Signal of a too-big task
Each wrap-up SHALL be shown on the console and written to the run log as `wrap_up_start` and `wrap_up` events with the team, handover, phase, session, elapsed time, extensions used and grace period, and for `wrap_up` the wrap-up session, its outcome and its time limit, if any. The item's state SHALL keep a history of its sessions that were wrapped up or ended by a time limit (kind, reason, extensions used, elapsed time, outcome).

#### Scenario: Wrap-up in the run log
- **WHEN** a session is wrapped up after 3 extensions and its wrap-up session finishes
- **THEN** the run log has `wrap_up_start` and `wrap_up` with 3 extensions, the grace period and the outcome `finished`, and the item's history has one `wrap_up` entry

### Requirement: Time-limit note in the review
When the product team's review prompt for a handover is built and the item's time-limit history is not empty, the prompt SHALL contain a paragraph that summarizes the history, says the task may be too big for one session, and asks the product team to check the result's `Left:` list and, if work is left, to return the handover for it or record it as a follow-up and say which in its close or return message.

#### Scenario: Review names the wrap-up
- **WHEN** an apply session on a handover was wrapped up after 6 hours with 3 extensions and finished, and the product team now reviews that handover
- **THEN** the review prompt contains the time-limit paragraph naming the wrap-up after 6 h with 3 extensions

#### Scenario: Repeated cuts are counted
- **WHEN** two sessions on the same handover were ended by a time limit before the item reached review
- **THEN** the review prompt's paragraph names both

#### Scenario: No time limit, no paragraph
- **WHEN** no session on a handover was wrapped up or ended by a time limit
- **THEN** its review prompt has no time-limit paragraph

### Requirement: Sleep of the computer
The dispatcher SHALL notice when the computer has slept (a gap of at least one minute between real time and awake time), during a session, between sessions and in its waits. For each sleep it SHALL print one `!` console line with the local start, end and length of the sleep, saying the time is not counted, and write a `suspend` run-log event with the start, end and length. Waits for a moment in real time (a usage window's reset, a back-off) SHALL keep counting real time.

#### Scenario: Night's sleep reported
- **WHEN** the computer sleeps from 01:17 to 11:14 local time while a goal run is active
- **THEN** after the wake the console shows `!` "computer slept 01:17–11:14 (9 h 57 min) - not counted" and the run log has one `suspend` event

#### Scenario: Usage reset during a sleep
- **WHEN** the dispatcher waits for a usage window that resets at 04:20 and the computer sleeps from 01:00 to 07:00
- **THEN** after the wake the window counts as reset and the next step starts without further waiting

### Requirement: Session after a wake
When the computer wakes while a session runs, the dispatcher SHALL give the session the configured grace period of awake time. A session that produces a stream event in that period SHALL go on as before; otherwise the dispatcher SHALL end it with outcome `interrupted` (cause: sleep).

#### Scenario: Session recovers by itself
- **WHEN** the computer wakes during an `apply` session and the session produces a stream event within 3 minutes
- **THEN** the session is not ended and only the sleep line is printed

#### Scenario: Silent session after a wake
- **WHEN** the computer wakes during a `review` session that produces no stream event in the next 3 minutes
- **THEN** the session is ended with outcome `interrupted` and cause sleep

### Requirement: Recovery of an interrupted session
The dispatcher SHALL keep in its state a record of the running session (session ID, team, handover, phase, process) until its end has been processed. When `run` or `once` starts and finds such a record left by a dispatcher that is no longer running, it SHALL end any leftover process of that session, print a `!` line, write an `interrupted` run-log event and treat the session as `interrupted` (cause: dispatcher stopped). A second Ctrl+C makes the session `interrupted` with cause owner.

#### Scenario: Window closed during apply
- **WHEN** the owner closes the dispatcher's window during an `apply` session of HO-20261024-gh78 and starts `run` again the next morning
- **THEN** the dispatcher prints that the session was interrupted and logs an `interrupted` event, and the session counts as `interrupted`

#### Scenario: Owner ends a session with Ctrl+C
- **WHEN** the owner presses Ctrl+C twice during a `propose` session
- **THEN** the session's outcome is `interrupted` with cause owner, and the item's no-progress counter is unchanged

### Requirement: Resuming an interrupted session
The next session of an item whose session was `interrupted` SHALL resume that session in its own context, with a message naming the cause, saying the working tree may hold a partial edit, and asking to check the state and continue the phase. If the resume fails, a fresh session of the phase SHALL start. An interrupted step without a handover (goal check, idle ask, triage consultation) SHALL instead be run again when it is due.

#### Scenario: Resumed after a wake
- **WHEN** a `review` session of HO-20261024-gh78 was ended as `interrupted` after a sleep
- **THEN** the next step resumes it by its session ID with a message that the computer slept and to check the state and continue

#### Scenario: Resumed after a restart
- **WHEN** a new `run` found an interrupted `apply` session of HO-20261024-gh78
- **THEN** its first session for that item resumes the `apply` session by its session ID instead of starting a fresh one

#### Scenario: Goal check interrupted
- **WHEN** the dispatcher stopped during a goal check and a goal run starts again
- **THEN** the record is dropped and the goal run starts with a fresh goal check

### Requirement: Auto-answering agreed stops
Every session the dispatcher starts SHALL carry hooks, supplied by the dispatcher without editing the team repository, that handle an `AskUserQuestion` call as follows:
- if the question matches an escalation keyword, refuse it with an instruction to stop and report, and record an escalation;
- otherwise, if the session's team is configured for product triage, refuse it with an instruction to end the turn because the question is being referred, and record the question with its options (see *Product triage of questions*);
- otherwise answer it with the configured default answer ("choose the best variant, record the assumption, continue").

The hooks SHALL also:
- when the agent ends its turn early with a plain-text question and its team is configured for product triage, let the session end and record the question; on any other early stop, send one "continue" instruction, never more than once in a row, so the session cannot loop;
- record a usage-limit failure so the dispatcher can see it;
- record that the hooks were loaded when the session starts.
Permission requests that the repository's allowlist and the permission mode do not settle MUST be denied rather than left waiting, and each denial recorded. Every automatic answer, refusal and denial MUST be written to the run log with the session, team and handover ID.

#### Scenario: Question from a triaged team referred
- **WHEN** the `app` agent asks "Which approach: A or B?" through `AskUserQuestion`
- **THEN** the hook refuses the call, records the question and its options, the session ends with outcome `question`, and the log shows the referral

#### Scenario: Product team's own question referred too
- **WHEN** the `product` agent, in a work session, asks "Which approach: A or B?" and no `triage.teams` limit is configured
- **THEN** the question is referred like any other team's question, to a separate consultation session of `product`

#### Scenario: Question from a non-triaged team answered directly
- **WHEN** the configuration limits triage to `app` and `backend`, and the `strategy` agent asks "Which approach: A or B?" through `AskUserQuestion`
- **THEN** the hook answers with the default answer, the agent continues, and the log shows the question and the answer

#### Scenario: Risky question escalated
- **WHEN** the agent asks whether to push to the remote repository
- **THEN** the hook refuses the question, the session ends `waiting_for_owner`, and the item is marked escalated

#### Scenario: Early stop nudged once
- **WHEN** the agent ends its turn early without a question
- **THEN** it receives one "continue" instruction; if it stops again immediately, the stop is allowed and the session ends

#### Scenario: Plain-text question referred
- **WHEN** the `backend` agent ends its turn with "Should the endpoint return 404 or an empty list?"
- **THEN** the stop is allowed, the question is recorded, and the session ends with outcome `question`

#### Scenario: Hooks not loaded
- **WHEN** a session ends and its hook-load record is missing
- **THEN** the dispatcher records the session as `error`, stops the loop and tells the owner that hooks did not fire

### Requirement: Product triage of questions
When a session ends with outcome `question`, the dispatcher SHALL refer the question directly — without creating a hub handover — to the configured product team (by default `product`) in a consultation session in that team's repository. Product triage is the fallback for every question the rules do not settle: by default the questions of every configured team are triaged, including the product team's own questions from its work sessions (answered in a separate consultation session); the configuration MAY limit triage to a list of teams. A question raised inside a consultation session is never triaged again; it gets the default answer. The consultation receives the question, its options, the asking team, the handover ID and the change name, and MUST NOT modify files, run `ho` write commands or contact other teams. The consultation prompt SHALL tell the product team to decide everything its instructions (its `CLAUDE.md`, the owner's goal) allow it to decide, to answer `owner` only for what those instructions reserve for the owner or, where they say nothing, for what a human must decide, and to put what the owner should know about a decision it takes into `note_for_owner`. It SHALL return one structured verdict:
- `technical` — the question cannot affect product success, user count or other key product figures; the team chooses the best variant;
- `product` — it can affect them; the verdict carries the chosen answer and the reason;
- `owner` — a human must decide; the verdict carries the reason.
The verdict MAY carry `note_for_owner` (see "Team decision notice"). The dispatcher SHALL then resume the asking team's session: with the default answer for `technical`, or with the product agent's answer and reason for `product`, instructing the agent to record it in the change as a product decision. For `owner`, a missing or malformed verdict, or a failed consultation, the item MUST be escalated. More than the configured number of triages for one handover (default 3) MUST also be escalated. Every verdict SHALL be written to the run log. The consultation runs only after the asking session has ended and before it is resumed, so the *one session at a time* rule holds; it is not a work phase and does not count as progress.

#### Scenario: Technical question
- **WHEN** `app` asked "Use a Map or a plain object for the cache?" and the product agent answers `technical`
- **THEN** the `app` session is resumed with "choose the best variant, record the assumption, continue", and the log shows the verdict

#### Scenario: Product-relevant question decided by product
- **WHEN** `app` asked "Show the onboarding tour on first install or only on request?" and the product agent answers `product` with "on first install, it drives activation"
- **THEN** the `app` session is resumed with that answer and reason, to be recorded in the change as a product decision

#### Scenario: Product asks for the owner
- **WHEN** the product agent answers `owner` because the question changes pricing
- **THEN** the item is escalated to the owner with the product agent's reason, and the asking session is not resumed

#### Scenario: Consultation fails
- **WHEN** the consultation session ends with an error or a verdict that does not fit the expected structure
- **THEN** the item is escalated and the asking session is not resumed

#### Scenario: Consultation changes nothing
- **WHEN** a consultation session has ended
- **THEN** the product repository and the hub have no changes made by it

#### Scenario: Consultation prompt names the team's policy
- **WHEN** the dispatcher builds a consultation prompt
- **THEN** it tells the product team to decide what its instructions allow, to answer `owner` only for what they reserve for the owner (or, where they say nothing, what a human must decide), and to put what the owner should know into `note_for_owner`

#### Scenario: Verdict without the note
- **WHEN** a consultation returns a verdict without `note_for_owner`
- **THEN** the verdict is valid and handled as before

### Requirement: Archive gate
The dispatcher SHALL keep a state record per handover: the team working on it, the OpenSpec change name (as reported by the agent in its final result or found in the repository), the current phase, the session IDs and the no-progress counter. It SHALL send a technical team the archive prompt only after the hub shows that the handover's author has closed it. It MUST NOT send an archive prompt for a handover that is reported done but not yet closed, or that was returned.

#### Scenario: Approved and archived
- **WHEN** `app` reported `done` on a handover and `product` closed it
- **THEN** the dispatcher selects an archive phase for `app` with the recorded change name

#### Scenario: Done but not reviewed
- **WHEN** a handover is reported done and the author has not acted yet
- **THEN** no archive prompt is sent; the author's review is the candidate instead

### Requirement: Asking for the next task when idle
When no candidate remains, and the option is enabled in the configuration, the dispatcher SHALL run one session in the product team asking it to choose the next work by its usual task-choice rule from its backlog, its technical debt and its own regular product tasks together. A regular task that is overdue or due within a day SHALL go first, in place of a usual task, and the product team SHALL do it itself in that session; the prompt SHALL point to the task-choice rule and schedule named in the team's own instructions without naming team files; otherwise it hands over the best backlog task that a technical team can do fully without a human (preferred) or partly, or answers that none should be started. The prompt SHALL ask for exactly one backlog item per handover, bundling items only when they are strongly linked or there is a strong reason to do them together, with that reason stated in the handover. When items are escalated or stalled, the prompt SHALL name each of them (handover, team, reason) and SHALL ask for ready work that does not depend on them, stating that a blocked item is no reason to leave other ready work waiting and that `none` is right only when every ready item waits for the owner or depends on a blocked item. The session SHALL return a structured verdict: `handed_over`, `did_regular` or `none`, a reason, and the backlog items that wait for an owner decision. After `did_regular` the dispatcher SHALL treat the idle ask as due again at once, unless the last three idle asks all returned `did_regular`; then it waits as after `none` and writes `idle_regular_limit` to the run log. When the verdict is `none` and items wait for the owner, the dispatcher SHALL escalate only the items that no open owner question of the product team already covers (as defined in *Same owner-waiting item*): it SHALL send one escalation handover to the owner listing those items and naming, for every other item, the open question it is already asked in. When every item is covered, it SHALL send nothing, write `idle_escalation_skipped` with the covering handovers to the run log, and show `waiting: <handover ID> closed` for each of them (the condition text of *Wait conditions*) in the verdict's console line; a later re-ask by time SHALL NOT escalate a covered item again. When the product team's handovers cannot be read, it SHALL send nothing if its last idle escalation listed the same items, and write `idle_escalation_skipped`. After an idle ask that returned `handed_over` or `none` the dispatcher MUST NOT ask again until the hub shows new activity or, when `idle_reask_minutes` is greater than zero, until that many minutes of awake time have passed since the end of the last session; with `idle_reask_minutes` set to 0 it asks again only on new hub activity. The console line of a `none` verdict SHALL give its reason and, when a re-ask is due by time, its local time.

#### Scenario: Backlog asked once
- **WHEN** the hub has had no candidates and no new activity since the last idle question, and fewer than `idle_reask_minutes` of awake time have passed
- **THEN** the dispatcher does not start another idle session

#### Scenario: Asked again after a quiet hour
- **WHEN** `idle_reask_minutes` is 60, an idle ask returned `none` at 09:26 and the hub has shown no new activity since
- **THEN** the dispatcher starts the next idle session at 10:26, and the console line of the 09:26 verdict named 10:26

#### Scenario: Re-ask by time switched off
- **WHEN** `idle_reask_minutes` is 0 and an idle ask returned `none`
- **THEN** no further idle session starts until the hub shows new activity

#### Scenario: Sleep does not count toward the re-ask
- **WHEN** `idle_reask_minutes` is 60, an idle ask returned `none` at 09:26 and the computer slept from 09:40 to 11:00
- **THEN** the next idle session starts at 11:46, not on wake

#### Scenario: Overdue regular task goes first
- **WHEN** no candidate remains, the product team's weekly report was due two days ago and a high-priority backlog item is ready
- **THEN** the idle prompt asks the team to choose from backlog, technical debt and regular tasks with overdue regular tasks first; the team writes the weekly report itself and returns `did_regular`, and the dispatcher runs the next idle ask right after it

#### Scenario: Regular task does not wait for hub activity
- **WHEN** an idle ask returned `did_regular` and the session changed only the product team's repository
- **THEN** the next idle ask starts in the next loop, without waiting for hub activity or `idle_reask_minutes`

#### Scenario: Regular tasks limited to three in a row
- **WHEN** three idle asks in a row returned `did_regular` and the hub has shown no new activity
- **THEN** the dispatcher writes `idle_regular_limit` to the run log and waits for hub activity or `idle_reask_minutes` of awake time before the next idle ask

#### Scenario: One item per handover
- **WHEN** the product team is asked for the next task
- **THEN** the prompt asks for one backlog item, and for a stated reason if it bundles several

#### Scenario: Blocked item named, other work asked for
- **WHEN** `HO-1` of `app` is escalated to the owner and no candidate remains
- **THEN** the idle prompt names `HO-1`, its team and reason, and asks for ready work that does not depend on it

#### Scenario: Nothing left without the owner
- **WHEN** the idle session returns `none` with two backlog items waiting for an owner decision
- **THEN** the owner receives one escalation handover from the product team naming both items and the reason

#### Scenario: Same owner items on a re-ask
- **WHEN** a re-asked idle session returns `none` with the same two backlog items waiting for the owner as the last idle escalation, which is still open and unanswered
- **THEN** no new escalation handover is sent, `idle_escalation_skipped` and the verdict are written to the run log, and the console line shows `waiting: <that escalation's ID> closed`

#### Scenario: Different owner items on a re-ask
- **WHEN** a re-asked idle session returns `none` with a third backlog item waiting for the owner besides the two of the last idle escalation, which is still open
- **THEN** one new escalation handover naming only the third item is sent, and its body names the open escalation for the other two

#### Scenario: Re-ask by time does not re-escalate
- **WHEN** `product`'s escalation about `RB-7` is open and unanswered, and idle asks at hub activity and an hour later by time both return `none` with `RB-7` waiting for the owner
- **THEN** no second owner handover about `RB-7` is open after either ask

#### Scenario: Escalated again after the owner answered
- **WHEN** the owner responded to `product`'s escalation about `RB-7` and a later idle ask returns `none` with `RB-7` still waiting for the owner
- **THEN** a new escalation about `RB-7` is sent

#### Scenario: Hub not readable
- **WHEN** `ho list --from product` fails during an idle escalation and the verdict names the same items as the last idle escalation
- **THEN** no escalation is sent and `idle_escalation_skipped` is written

#### Scenario: Nothing to do at all
- **WHEN** the idle session returns `none` with no items waiting for the owner
- **THEN** no escalation handover is sent and the verdict is written to the run log

### Requirement: Open owner questions named to the product team
An *open owner question* of a team SHALL be a handover sent by that team to the owner team that is open and whose owner part is not finished (as defined in *Waiting for a handover's result*), whatever created it. The idle-ask and goal-check prompts SHALL list the product team's open owner questions, each with its ID, title, local creation time and that it is still unanswered, and SHALL state: do not open a new handover to the owner about something already asked there; with genuinely new information about it, add a comment to the open one (`ho comment`). The idle-ask prompt SHALL also ask to give, for each item in `waiting_for_owner` that is already asked in an open owner question, that handover's ID as `asked_in`; the idle verdict SHALL accept `asked_in` as an optional field of such an item. When there is no open owner question the block SHALL be left out; when the team's handovers cannot be read it SHALL be left out and the failed call shown as a problem. `dry-run` SHALL list the open owner questions the next idle ask would name.

#### Scenario: Open escalation named in the idle prompt
- **WHEN** `product` has an open, unanswered handover to `owner` titled `RB-7: choose the store price` and no candidate remains
- **THEN** the idle prompt names its ID, title and creation time as still unanswered and says not to open a new owner handover about it but to comment on it

#### Scenario: Named in the goal check
- **WHEN** a goal check starts while that handover is open
- **THEN** the goal-check prompt names it with the same rule

#### Scenario: Answered question not named
- **WHEN** the owner has responded to it
- **THEN** neither prompt names it

### Requirement: Same owner-waiting item
The dispatcher SHALL decide whether an owner-waiting item or a new owner handover is about the same item as an open owner question by their *item keys*, without needing a hub field. Keys are backlog IDs and handover IDs. A backlog ID is a token of a prefix, a hyphen and digits that is not a handover ID. When the configuration sets the top-level key `backlog_prefixes` (a list of prefixes of letters and digits starting with a letter, such as `["BL", "RB"]`), only tokens with one of those prefixes are backlog IDs, compared without case; an empty list means there are no backlog-ID keys; an invalid value SHALL stop the dispatcher with a configuration error. Without the key, a backlog ID SHALL have a prefix written in capital letters and digits that starts with at least two letters, such as `RB-7`, and whose prefix, with or without its trailing digits, is not one of the common technical tokens `UTF`, `UCS`, `SHA`, `MD`, `CRC`, `AES`, `RSA`, `ISO`, `IEC`, `RFC`, `CVE`, `PEP`, `ECMA`, `TLS`, `SSL`, `HTTP`, `IPV`; tokens such as `UTF-8`, `SHA-256`, `phase-2` and `v-1` SHALL NOT be backlog IDs. Backlog IDs are compared upper-cased. The keys of an open owner question SHALL be its own ID, the backlog and handover IDs in its title, its references, its tags that are backlog IDs, and for a dispatcher idle escalation the backlog IDs of each listed item. The keys of an owner-waiting item of an idle verdict SHALL be the backlog and handover IDs in its text and its `asked_in`. The keys of a new owner handover SHALL be the backlog and handover IDs in its title, its references, its tags that are backlog IDs and the handover IDs in its body. Two are about the same item when their keys intersect; when one of them has no key, when their texts are equal after case folding and collapsing everything but letters and digits to single spaces (an item's text against the question's title and listed items; a handover's title against the question's title). When several open questions match, the oldest one covers the item. The start summary and `dry-run` SHALL name the backlog-ID rule in use. The rule and the key SHALL be documented with neutral examples.

#### Scenario: Backlog ID in the title
- **WHEN** `product`'s open owner question is titled `RB-7: choose the store price` and an idle verdict lists the item `RB-7 publication`
- **THEN** the item is covered by that question

#### Scenario: Asked-in given
- **WHEN** an idle verdict lists an item `the publication task` with `asked_in` naming an open owner question of `product`
- **THEN** the item is covered by that question

#### Scenario: Different item
- **WHEN** `product`'s only open owner question is about `RB-7` and an idle verdict lists `RB-9` waiting for the owner
- **THEN** `RB-9` is not covered and is escalated

#### Scenario: Shared technical token is no key
- **WHEN** `backlog_prefixes` is not set, `product`'s open owner question is titled `Export files as UTF-8` and tagged `SHA-256`, and an idle verdict lists the item `Store logs as UTF-8 with a SHA-256 checksum`
- **THEN** the item is not covered and is escalated

#### Scenario: New handover sharing only a technical token
- **WHEN** `backlog_prefixes` is not set, `product` has an open owner question titled `UTF-8 in the export`, and its idle-ask session creates an owner handover titled `UTF-8 in the import`
- **THEN** the new handover is not folded and stays open

#### Scenario: Configured prefix links questions
- **WHEN** `backlog_prefixes = ["BL"]`, `product`'s open owner question is titled `BL-12: choose the price`, and an idle verdict lists the item `bl-12 publication`
- **THEN** the item is covered by that question

#### Scenario: Configured prefixes replace the default
- **WHEN** `backlog_prefixes = ["BL"]`, `product`'s open owner question is titled `RB-7: choose the store price`, and an idle verdict lists the item `RB-7 publication`
- **THEN** `RB-7` is no key, the texts differ, and the item is escalated

#### Scenario: Invalid prefix list
- **WHEN** the configuration sets `backlog_prefixes = "BL"` or `backlog_prefixes = ["B-L"]`
- **THEN** `run` and `dry-run` stop with exit 2 and a configuration error naming `backlog_prefixes`

### Requirement: Duplicate owner question from an idle ask or goal check
After an idle-ask or goal-check session of the product team, the dispatcher SHALL look for handovers to the owner that the session created (in the team's sent handovers after the session and not before it). Each one that is about the same item as an open owner question the team had before the session (*Same owner-waiting item*) SHALL be folded into the oldest such question: the dispatcher SHALL comment on the open question, in the team's name, with the duplicate's ID, title and body, and only then close the duplicate in the team's name with a message naming the open question; it SHALL print one console line naming both and write an `owner_duplicate_folded` run-log event. If the comment fails the duplicate SHALL be kept, with a problem line and an `owner_duplicate_kept` event; if the close fails after the comment, the same. New owner handovers about other items, owner handovers created by work sessions, and those of other teams SHALL be left unchanged.

#### Scenario: Session repeats an open question
- **WHEN** `product` has an open owner question `HO-A` about `RB-7`, and its idle-ask session creates an owner handover titled `RB-7: still waiting for the price` whose body says it was already asked in `HO-A`
- **THEN** `HO-A` gets a comment with the new handover's title and body, the new handover is closed with a message naming `HO-A`, the console shows one line naming both, and `owner_duplicate_folded` is written

#### Scenario: Session asks about another item
- **WHEN** during the same state the goal-check session creates an owner handover about `RB-9`
- **THEN** it stays open and unchanged

#### Scenario: Comment fails
- **WHEN** the comment on `HO-A` fails
- **THEN** the duplicate stays open, a problem line is shown and `owner_duplicate_kept` is written

#### Scenario: After the owner answered
- **WHEN** the owner has responded to `HO-A` and a later idle-ask session creates an owner handover about `RB-7`
- **THEN** it is not folded

### Requirement: Escalation to the owner
When an item is escalated or stalled, the dispatcher SHALL leave the item's handover untouched, mark the item in its state, write the reason to the run log, print a notice to the console, send an escalation handover to the owner, and continue with other items. The escalation handover SHALL be sent from the team whose session escalated, to the hub team `owner`, expecting a response, closing automatically once answered, tagged `escalation` and referencing the item's handover; its body SHALL contain the question or reason, the phase, what the session reported so far and the session ID. The dispatcher SHALL send at most one open escalation handover per item. If sending fails, the item stays escalated and the failure is logged. The owner MUST also be able to list escalated items and clear one so it becomes selectable again, through dispatcher commands. For a handover waiting on a team the dispatcher does not run (see "Handover to a team the dispatcher does not run"), the escalated item SHALL be the sender's item that the handover references, if the dispatcher has a record of it that is not already escalated or stalled; the escalation is sent from the sending team, and its title and body SHALL state that the handover waits for the named team, which is not set up in the dispatcher, give the handover's ID and title, its sender, the waiting item, the configuration file, and the fix: add the team (`id`, `repo`, `kind`) and restart the dispatcher, or have the work done another way and answer. Without such an item, a standalone escalation handover with the same content SHALL be sent, referencing the waiting handover.

#### Scenario: Escalation reaches the owner through the hub
- **WHEN** a `app` session on `HO-1` ends with a question containing an escalation keyword
- **THEN** the owner's inbox shows a handover from `app`, tagged `escalation`, referencing `HO-1`, with the question and the session ID, and `HO-1` itself is unchanged

#### Scenario: Question in Russian reaches the owner
- **WHEN** a session ends with the question "Удалить старый файл тестов и заменить его новым?" and the default escalation keywords are used
- **THEN** the question is escalated to the owner, not referred to product triage

#### Scenario: Stalled item reaches the owner
- **WHEN** an item is marked stalled after the configured number of sessions without progress
- **THEN** the owner receives an escalation handover stating that it stalled and what the last session reported

#### Scenario: Owner clears an escalation
- **WHEN** the owner has answered the agent's question by hand and clears the item
- **THEN** the item is selectable again in the next loop

#### Scenario: Waiting item escalated for a missing team
- **WHEN** HO-20261025-mn12 from `app` to the unconfigured team `backend` references HO-20261025-pq34, an item of `app` the dispatcher works on
- **THEN** HO-20261025-pq34 is marked escalated and skipped by selection, and the owner's escalation handover from `app` references HO-20261025-pq34 and says that HO-20261025-mn12 "Build the cache layer now…" waits for team `backend`, which is not set up in the dispatcher, naming the configuration file and the `[[teams]]` entry to add

#### Scenario: Owner answers after adding the team
- **WHEN** the owner adds `backend` to the configuration, restarts the dispatcher and responds to that escalation handover
- **THEN** HO-20261025-pq34 is cleared and its session is resumed with the answer, and HO-20261025-mn12 is selected as work of `backend`

#### Scenario: No waiting item
- **WHEN** a handover to an unconfigured team references no item of the sender that the dispatcher has a record of
- **THEN** a standalone escalation handover from the sender to the owner, referencing that handover, carries the same message, and no item is marked

### Requirement: Handover to a team the dispatcher does not run
Before every new step the dispatcher SHALL look for open handovers sent by a configured team to a hub team that is neither configured nor the owner, whose recipient's part is not finished (as defined in *Waiting for a handover's result*). For each such handover it SHALL escalate once, as soon as it is found, write an `unconfigured_team` run-log event and print a `!` console line naming the team. `dry-run` SHALL list such handovers.

#### Scenario: Forgotten team
- **WHEN** `app` has sent HO-20261025-mn12 to `backend`, which is a hub team but not in the configuration, and `backend` has not acted on it
- **THEN** before the next step the owner receives one escalation handover saying that HO-20261025-mn12 waits for team `backend`, which is not set up in the dispatcher, and the console shows a `!` line naming `backend`

#### Scenario: Escalated once
- **WHEN** the dispatcher has escalated HO-20261025-mn12 and the next loop iterations find it still open
- **THEN** no further escalation is sent for it

#### Scenario: Recipient finished
- **WHEN** the unconfigured team has finished its part (done or answered as expected, or declined; acknowledged for an `ack` handover), or the handover is closed
- **THEN** it is not escalated

#### Scenario: Part returned to the unconfigured team
- **WHEN** the sender returns the part of a handover to a team that is not configured
- **THEN** the handover waits again and is escalated once, as a new wait

#### Scenario: Configured team
- **WHEN** a handover is addressed to a team listed in the configuration, or to the owner
- **THEN** it is handled as before and not escalated by this rule

#### Scenario: Dry run
- **WHEN** the owner runs `dry-run` while HO-20261025-mn12 waits for the unconfigured team `backend`
- **THEN** the output names the handover, its sender and `backend`, and says it would be escalated; nothing is sent

### Requirement: Waiting for a handover's result
An item SHALL be held, not selected as work, while its team has an open handover that references it and has a recipient whose part is not finished. An item SHALL also be held while its work is delegated: an event of the item's team on the item other than `seen` (its acknowledgement, a comment) names, by full handover ID, a handover that the same team created, that is open, that is not the item itself and not an escalation handover, and that has a recipient whose part is not finished. A named ID that is unknown, closed, finished, an escalation handover or created by another team MUST NOT hold the item. A part is finished as `ho` defines it per `expects`: `ack` acknowledged or declined, `done` done or declined, `response` answered or declined; `pending` and `returned` are never finished. Escalation handovers do not hold an item. The hold ends when every such handover is finished or closed. A return of the held item by its own sender SHALL release it for one session only: once a session of the item's team for that item has started after the latest return, the item is held again until the hold ends or the sender returns it again. When a hub call needed to decide a hold fails, the hold stored for the item SHALL be kept for that check: a failing call neither releases nor creates a hold.

#### Scenario: Waiting for a configured team
- **WHEN** `app` has sent HO-20261025-mn12, referencing its item HO-20261025-pq34, to the configured team `backend`, and `backend`'s part is pending
- **THEN** HO-20261025-pq34 is not selected, and `backend`'s HO-20261025-mn12 is selected although HO-20261025-pq34 has newer hub activity

#### Scenario: Result arrives
- **WHEN** `backend` marks HO-20261025-mn12 done
- **THEN** the sender's review of HO-20261025-mn12 is selected as before, and HO-20261025-pq34 is selectable again

#### Scenario: Part returned to the recipient
- **WHEN** `app` returns its handover's part to `backend`
- **THEN** the referenced item is held again until `backend` finishes the part

#### Scenario: Acknowledgement is enough
- **WHEN** the waiting handover expects `ack` and the recipient has acknowledged it
- **THEN** the referenced item is not held

#### Scenario: Request to the owner
- **WHEN** a team has sent the owner a direct request (not an escalation handover) that references its item and the owner has not answered it
- **THEN** the item is held until the owner answers or the request is closed

#### Scenario: Item returned while it waits
- **WHEN** `product` returns HO-20261031-de34 to `app` while `app`'s HO-20261031-bc12 to `backend`, referencing it, is still pending
- **THEN** one apply session of `app` for HO-20261031-de34 is selected; after it ends without `ho done`, HO-20261031-de34 is held again and `backend`'s HO-20261031-bc12 is selected next

#### Scenario: Returned again
- **WHEN** a held item had its one session after a return and its sender returns it once more
- **THEN** one more session is selected for it

#### Scenario: Item returned or cut short
- **WHEN** a held item was returned to its team by its own sender and no session for it has started since, or its last session was cut by a time limit or an interruption and is to be resumed
- **THEN** the item is selected as before

#### Scenario: No stall while waiting
- **WHEN** an item is held for several loop iterations
- **THEN** no session runs for it and its count of sessions without progress does not change

#### Scenario: Delegated work named in the acknowledgement
- **WHEN** `product` acknowledged HO-20261201-ab12 with a body naming HO-20261201-cd34, which `product` created without a reference to HO-20261201-ab12, and `app`'s part of HO-20261201-cd34 is pending
- **THEN** HO-20261201-ab12 is not selected for `product`, its count of sessions without progress does not change, and it is neither stalled nor escalated for that wait

#### Scenario: Delegated work finished
- **WHEN** `app` marks HO-20261201-cd34 done, or HO-20261201-cd34 is closed, while HO-20261201-ab12 is still open
- **THEN** HO-20261201-ab12 is selectable again as before

#### Scenario: Named ID that does not hold
- **WHEN** `product`'s acknowledgement of HO-20261201-ab12 names a handover that is closed, an ID the hub does not know, or a handover created by `app`
- **THEN** HO-20261201-ab12 is not held and is selected as before

#### Scenario: Acknowledged without delegation
- **WHEN** `product` acknowledged HO-20261201-ab12 and no open handover of `product` references it or is named in its events
- **THEN** HO-20261201-ab12 is selected as before, and sessions without progress count towards stalling it as before

### Requirement: Reporting a held item
When an item starts being held the dispatcher SHALL print one console line naming the item, its team and each handover it waits for with the recipient and its state, and write a `waiting_for_handover` run-log event; a wait found through a delegation named in the item's events (not through a reference) SHALL be marked `delegated` in that line, in the run-log event, in `dry-run` and in `status`, as `<handover> (delegated, <recipient>, <state>)`. When the hold ends it SHALL print one line and write `wait_ended`. `dry-run` SHALL list every held item with its team and the handovers it waits for, also for an item the dispatcher has no record of yet (on a fresh run directory, or a delegated item no session ran for): its team is then the team in whose `action_required` list the item is, else its first recipient that is a configured team, and `?` only if neither is known. `dry-run`, `run --dry-run`, `plan` and `status` SHALL NOT fail on an item without a record and SHALL NOT create or change a record.

#### Scenario: Hold starts and ends
- **WHEN** HO-20261025-pq34 starts waiting for HO-20261025-mn12 and later `backend` finishes it
- **THEN** the console shows one line saying HO-20261025-pq34 waits for HO-20261025-mn12 (`backend`, pending), and later one line saying it is selectable again; further loop iterations print nothing more about it

#### Scenario: Dry run
- **WHEN** the owner runs `dry-run` while HO-20261025-pq34 is held
- **THEN** the output names HO-20261025-pq34, HO-20261025-mn12, `backend` and the part's state, and HO-20261025-pq34 is not offered as the next step

#### Scenario: Delegated wait
- **WHEN** HO-20261201-ab12 of `product` starts being held because its acknowledgement names HO-20261201-cd34, whose `app` part is pending
- **THEN** the console shows one line saying HO-20261201-ab12 (`product`) waits for HO-20261201-cd34 (delegated, `app`, pending) and is not selected until it is finished, and `dry-run` shows the same wait

#### Scenario: Delegated hold on a fresh run directory
- **WHEN** the run directory has no state file, `product` acknowledged HO-20261201-ab12 naming HO-20261201-cd34 (to `app`, pending, created without a reference), and the owner runs `dry-run`
- **THEN** it exits 0 and shows that HO-20261201-ab12 (`product`) waits for HO-20261201-cd34 (delegated, `app`, pending), and no state file is written

### Requirement: Waiting for a condition
A work-item session SHALL be able to report that it only waits by ending its final message with one line `WAITING: <condition>` (keyword case-insensitive; leading spaces, Markdown list or emphasis marks and backticks around the condition ignored); only the last such line of the session's final result counts. The line SHALL be read only when the session's outcome is `finished`; when the same message has a `BLOCKED: owner` line, the owner escalation applies and the wait is ignored. A valid condition that does not hold at the end of the session SHALL be stored for the item with the waiting team and the time it started, and from then on the dispatcher SHALL NOT start any session of that team for that item — no new phase session, no review, no resume after a time limit, an interruption or a sleep, no denial retry — until the wait ends. Sessions of other teams on the same handover are not affected. The wait SHALL end when its condition holds, when the item's sender returns the item to the team after the wait started, or when the item is closed; the item is then selected as before. A held item SHALL get no sessions without progress for the wait, its count of sessions without progress SHALL NOT change, and the wait itself SHALL NOT lead to STALLED or an escalation. When a hub call needed to decide a wait fails, the stored wait SHALL be kept for that check. The wait is kept in the dispatcher's state; no `ho` change is needed.

#### Scenario: Waiting for another team's handover to close
- **WHEN** `product` did its part of HO-20261203-ab12, keeps it open on purpose and its act session ends with `WAITING: HO-20261203-cd34 closed`, where HO-20261203-cd34 is `app`'s open build handover created by another team
- **THEN** HO-20261203-ab12 gets no further session of `product` while HO-20261203-cd34 is open, no session is counted as no progress, nothing is stalled or escalated, and after HO-20261203-cd34 is closed HO-20261203-ab12 is selected and runs once

#### Scenario: Waiting for a time
- **WHEN** a session for HO-20261203-ab12 ends with `WAITING: time 2026-12-04T09:00` at 2026-12-03 18:00 local time
- **THEN** HO-20261203-ab12 is not selected before 09:00 local time on 2026-12-04 and is selectable from then on

#### Scenario: Waiting for the next goal check
- **WHEN** in a goal run a session for HO-20261203-ab12 ends with `WAITING: goal check`
- **THEN** HO-20261203-ab12 is not selected until a goal check session has ended after that session, and is selectable after it

#### Scenario: Returned while waiting
- **WHEN** the sender of HO-20261203-ab12 returns it to `product` while `product` waits for `HO-20261203-cd34 closed`
- **THEN** the wait ends and HO-20261203-ab12 is selected as before

#### Scenario: Condition already true
- **WHEN** a session ends with `WAITING: HO-20261203-cd34 finished` and every part of HO-20261203-cd34 is already finished
- **THEN** the item is not held and is selected as before

#### Scenario: Blocked line wins
- **WHEN** a session's final message has both `BLOCKED: owner — credentials` and `WAITING: HO-20261203-cd34 closed`
- **THEN** the item is escalated to the owner as for a `BLOCKED` line and no wait is stored

### Requirement: Wait conditions
The dispatcher SHALL accept exactly these conditions, documented with examples in the engine docs and reusable after `until` by later rules:
- `<handover ID> closed`: holds when the handover is closed and every recipient's part is finished;
- `<handover ID> finished` (alias `<handover ID> done`): holds when every recipient's part is finished as `ho` defines it per `expects` (`ack` acknowledged, `done` done, `response` answered), whether the handover is open or closed;
- `time <YYYY-MM-DD>T<HH:MM>` (a space instead of `T` accepted): holds when the local time of the dispatcher's computer has reached that minute;
- `goal check`: in a goal run, holds when a goal check session has ended after the wait started.
Keywords SHALL be case-insensitive. Handover IDs SHALL be full IDs; short IDs are invalid. Every console line, run-log event and view SHALL show a condition in its canonical form (`HO-20261203-cd34 closed`, `HO-20261203-cd34 finished`, `time 2026-12-04T09:00`, `goal check`).

#### Scenario: Alias done
- **WHEN** a session ends with `WAITING: HO-20261203-cd34 done`
- **THEN** the wait is shown as `HO-20261203-cd34 finished` and holds when every part of HO-20261203-cd34 is finished

#### Scenario: Space in the time
- **WHEN** a session ends with `WAITING: Time 2026-12-04 09:00`
- **THEN** the wait is shown as `time 2026-12-04T09:00`

### Requirement: A wait that goes wrong
A wait for a handover SHALL go wrong when a recipient's part of the awaited handover is declined, or when the awaited handover is closed while a recipient's part is not finished (a forced close). The dispatcher SHALL then end the wait and escalate the item to the owner with the reason `wait went wrong: <condition>: <what happened>`. A time or goal-check wait cannot go wrong. This is the only case in which a wait reaches the owner.

#### Scenario: Awaited handover declined
- **WHEN** `product` waits for `HO-20261203-cd34 closed` and `app` declines HO-20261203-cd34
- **THEN** the wait ends and HO-20261203-ab12 is escalated to the owner with the reason `wait went wrong: HO-20261203-cd34 closed: declined by app`

#### Scenario: Awaited handover force-closed
- **WHEN** `product` waits for `HO-20261203-cd34 finished` and its sender closes it with `--force` while `app`'s part is pending
- **THEN** the wait ends and HO-20261203-ab12 is escalated to the owner, the reason naming the close with an unfinished part

### Requirement: Invalid wait
A `WAITING:` line SHALL be invalid when its condition does not match the grammar, names a short or unknown handover ID (the hub does not know it), names the item itself, or is `goal check` outside a goal run. An invalid wait SHALL NOT hold the item: the session counts as it would without the line (as progress or as no progress), and the dispatcher SHALL print one console line naming the item, its team, the line and the reason, and write an `invalid_wait` run-log event.

#### Scenario: Bad grammar
- **WHEN** a session for HO-20261203-ab12 ends with `WAITING: until app is ready`
- **THEN** the console says the wait is invalid and HO-20261203-ab12 is not held, and the session counts as without the line

#### Scenario: Unknown handover
- **WHEN** a session ends with `WAITING: HO-20261203-zz99 closed` and the hub does not know HO-20261203-zz99
- **THEN** the wait is reported as invalid (unknown handover) and the item is not held

#### Scenario: Goal check outside a goal run
- **WHEN** in a run without a goal a session ends with `WAITING: goal check`
- **THEN** the wait is reported as invalid and the item is not held

### Requirement: Reporting a waiting item
When an item starts being held by a wait the dispatcher SHALL print one console line `<item> (<team>) held: waits for <condition>` and write a `waiting_on_condition` run-log event; the end line of the session that set it SHALL say `held: waits for <condition>`. When the wait ends because its condition holds or the item was returned, it SHALL print one line saying the item is selectable again and write `wait_lifted`; when it went wrong it SHALL print one line naming the reason and that the item was escalated, and write `wait_went_wrong`. Further loop iterations SHALL print nothing more about the wait. `dry-run`, `run --dry-run` and `status` SHALL list every item held by a wait with its team, its condition and when it started, without creating or changing a record. The plan mode SHALL treat a handover condition as holding after a predicted step that finishes or closes that handover, and SHALL keep time and goal-check waits held with a note.

#### Scenario: Hold starts and lifts
- **WHEN** HO-20261203-ab12 of `product` starts waiting for `HO-20261203-cd34 closed` and later HO-20261203-cd34 is closed
- **THEN** the console shows one line `HO-20261203-ab12 (product) held: waits for HO-20261203-cd34 closed`, later one line saying it is selectable again, and nothing more about it in between

#### Scenario: Dry run
- **WHEN** the owner runs `dry-run` while HO-20261203-ab12 waits for `time 2026-12-04T09:00`
- **THEN** the output names HO-20261203-ab12, `product` and `time 2026-12-04T09:00` as a held item, HO-20261203-ab12 is not offered as the next step, and no state file is changed

### Requirement: Wait line in work prompts
The apply (new and returned), act and review prompts SHALL tell the session that, if it only waits for something else, it ends its final message with one line `WAITING: <condition>`, list the four condition forms, state that time is local, and say that the dispatcher then holds the handover until the condition holds and does not count the wait as no progress. The sentence is owned by the dispatcher, not by profile templates.

#### Scenario: Apply prompt names the wait line
- **WHEN** the dispatcher builds an apply prompt for `app`
- **THEN** it contains `WAITING: <condition>` and the forms `<handover ID> closed`, `<handover ID> finished`, `time <YYYY-MM-DD>T<HH:MM>` and `goal check`

### Requirement: Asking the sender for a decision
A worker SHALL ask the sender of a handover for a decision (acceptance of a part, a choice, an answer) with a `ho comment` on that handover whose first non-empty line starts with `Decision needed:` (case-insensitive; leading spaces and Markdown list, quote or emphasis marks ignored). Such a comment is a *decision request*; a comment without that first line is not, and SHALL NOT change the picking. A decision request SHALL stay open until the sender team records any event other than `seen` on the handover after it (a comment, a return, a close or another action); the worker's own `done` or `decline` ends its part as before. A handover a team sent to itself has no decision request. The prompts of the propose, apply (new and returned) and act phases SHALL tell the worker how to ask, that it then ends the session, and that a finished result is reported with `ho done` instead, the sender's review being the acceptance. The dispatcher reads decision requests from the events of `ho show --json`; no `ho` change is needed.

#### Scenario: Request with the marker
- **WHEN** `app` runs `ho comment HO-20261201-ab12 -m "Decision needed: accept the API draft or keep v1?"` on a handover from `product`
- **THEN** the dispatcher treats it as an open decision request of `app` to `product` on HO-20261201-ab12

#### Scenario: Progress note
- **WHEN** `app` comments `Progress: endpoints done, tests next` on HO-20261201-ab12
- **THEN** the picking is the same as without the comment

#### Scenario: Prompt tells the worker how to ask
- **WHEN** the dispatcher builds an apply prompt for `app`
- **THEN** it contains the `Decision needed:` form of `ho comment`, says to end the session after it, and says that a finished result is reported with `ho done`

### Requirement: Sender's turn for a decision request
For each handover in a worker's `action_required` list with an open decision request whose sender is a configured team, the dispatcher SHALL offer the sender a `decision` candidate for that handover, with the time of the request as its hub activity. Its session SHALL get a prompt that names the asking team, quotes the open requests, and asks the sender to answer on the handover with `ho comment`, `ho return` to the worker, or `ho close` only if the work is finished and accepted, and not to do the worker's work. The session SHALL count as complete, and as progress, when the sender team records an event on the handover after the session started; otherwise it counts as a session without progress for that handover. Escalated or stalled items, escalation handovers and items paused in a goal run yield no decision candidate; in a goal run a decision candidate of goal work is goal work.

#### Scenario: Sender answers by comment
- **WHEN** `product`'s decision session runs `ho comment HO-20261201-ab12 -m "Keep v1"`
- **THEN** the session is complete, the request is closed, and `app`'s item HO-20261201-ab12 is selectable again if its part is unfinished

#### Scenario: Sender returns or closes
- **WHEN** `product` returns HO-20261201-ab12 to `app` or closes it
- **THEN** the request is closed and the dispatcher continues as after any return or close

#### Scenario: Sender session without an answer
- **WHEN** `product`'s decision session ends without any event on HO-20261201-ab12
- **THEN** it counts as a session without progress for HO-20261201-ab12 and `product` is offered the decision again

### Requirement: Worker held while it waits for its sender
While a worker has an open decision request on a handover, the dispatcher SHALL NOT start any session of that worker for that handover: no new phase session, no session released by a return, no resume after a time limit or an interruption. Such a held worker SHALL NOT get sessions without progress for that wait, its count of sessions without progress SHALL NOT change, and the wait SHALL NOT lead to STALLED or an escalation. When the request is closed the worker's item SHALL be selected as before, including a pending resume. If the sender is not a configured team, the worker SHALL still be held and there SHALL be no decision candidate.

#### Scenario: Worker not picked again
- **WHEN** `app`'s session ends right after its decision request on HO-20261201-ab12 and the request is the newest hub activity
- **THEN** the next pick for HO-20261201-ab12 is `product`, and `app` gets no session for it until `product` acts

#### Scenario: No stall while waiting for the sender
- **WHEN** `app`'s item stays held for its sender's decision for several loop iterations
- **THEN** no session of `app` runs for it, its count of sessions without progress does not change, and it is not marked STALLED

#### Scenario: Sender not run by this dispatcher
- **WHEN** the sender of HO-20261201-ab12 is not a configured team and `app` asks it for a decision
- **THEN** `app` is held for that handover, no decision session runs, and the console says the sender is not run by this dispatcher

### Requirement: Reporting a decision request
When a worker starts waiting for its sender's decision the dispatcher SHALL print one console line naming the handover, the worker and the sender and saying the worker is not selected until the sender answers (or that the sender is not run by this dispatcher), and write a `waiting_for_sender` run-log event; when the request is closed it SHALL print one line and write `sender_answered`. The line that starts a decision session SHALL say that the sender asked for a decision and name the asking team. `dry-run` and `status` SHALL list each worker held for its sender's decision; the plan mode SHALL assume that a decision step ends with the sender's answer.

#### Scenario: Hold starts and ends
- **WHEN** `app` asks `product` for a decision on HO-20261201-ab12 and later `product` answers
- **THEN** the console shows one line saying HO-20261201-ab12 (`app`) waits for the sender's decision (`product`), the decision session's start line says `sender asked for a decision`, and after the answer one line says HO-20261201-ab12 is selectable again; further iterations print nothing more about it

#### Scenario: Dry run
- **WHEN** the owner runs `dry-run` while `app` waits for `product`'s decision on HO-20261201-ab12
- **THEN** the output names HO-20261201-ab12, `app` and `product` as a held item, and the next step is `product`'s decision session

### Requirement: Owner answer resumes the work
On every loop iteration the dispatcher SHALL check the escalation handovers it sent. When the owner has responded, it SHALL clear the item's escalated or stalled mark, record the answer in the run log and resume the escalated agent session with a message that quotes the question and the owner's answer, as it does after product triage. When the owner has declined, it SHALL clear the mark and resume the session with the refusal and its reason, telling the agent to continue without that part. If the session cannot be resumed, it SHALL start a fresh session of the item's phase whose prompt includes the owner's answer. Progress of the resumed (or fresh) session SHALL be counted from the start of the escalated session, so hub activity of the session that asked counts. An answer on an escalation that the owner already cleared by hand MUST be ignored.

#### Scenario: Owner says yes
- **WHEN** the owner runs `ho respond` on the escalation handover for `HO-1` with "yes, push to the feature branch"
- **THEN** in its next loop the dispatcher resumes the escalated `app` session with that answer, `HO-1` is no longer listed by `escalations`, and the escalation handover is closed

#### Scenario: Owner declines
- **WHEN** the owner runs `ho decline` on the escalation handover with a reason
- **THEN** the escalated session is resumed with the refusal and the reason

#### Scenario: Work before the question counts as progress
- **WHEN** the escalated session acknowledged `HO-1` before asking, and the session resumed with the owner's answer writes nothing to the hub
- **THEN** the item's count of sessions without progress does not grow

#### Scenario: Already cleared by hand
- **WHEN** the owner cleared `HO-1` with the `clear` command and later responds to its escalation handover
- **THEN** the dispatcher does not resume the session again

### Requirement: Answer resume carries the work context
When the dispatcher resumes a session with an answer to its question — the owner's answer or refusal on an escalation, or a product-triage answer — the message SHALL carry, after the answer, a short work context: the handover ID and title, the phase, what is still undone, a pointer to the run's goal when the run has one, and a line that the answer resolves the question only and the session must continue the phase to its end, followed by how the phase ends. What is still undone SHALL be the unchecked tasks of the item's `tasks.md` when the item's workflow profile has an artefact directory and the file exists (a bounded number of lines, the rest counted); otherwise the message SHALL tell the session to re-read the handover and its history and finish the phase. The goal pointer SHALL name the goal file, not its text; a run without a goal SHALL get no goal pointer. The same context SHALL be added to the fresh session started when the escalated session cannot be resumed. Resumes after a time limit or an interruption and wrap-up resumes SHALL keep their own messages.

#### Scenario: Owner answers an apply session
- **WHEN** an `app` session in the apply phase of `HO-1` escalated, its change `retry-button` has tasks 2.1 and 3.1 unchecked, the run has a goal file, and the owner runs `ho respond` with "yes, push to the feature branch"
- **THEN** the resumed session's message contains the answer, `HO-1`, the phase `apply`, the unchecked tasks 2.1 and 3.1, the goal file's path, and the line to continue the phase to its end

#### Scenario: Run without a goal
- **WHEN** the same answer arrives in a run started without a goal
- **THEN** the message carries the handover, the phase and the undone tasks, no goal pointer, and the resume works as usual

#### Scenario: Phase without tasks.md
- **WHEN** the escalated session worked in a phase or profile without a `tasks.md` (the `plain` profile, or propose before the change exists)
- **THEN** the message tells the session to re-read the handover and its history (`ho show HO-1`) and finish the phase

#### Scenario: Owner declines
- **WHEN** the owner declines with a reason
- **THEN** the message carries the refusal, the same work context, and the line to continue the rest of the phase without that part

#### Scenario: Fresh session after a failed resume
- **WHEN** the escalated session cannot be resumed
- **THEN** the fresh phase session's prompt carries the owner's answer and the same work context

#### Scenario: Product-triage answer
- **WHEN** product triage answers a question of `app` in the apply phase of `HO-1`
- **THEN** the resumed session's message carries the answer and the same work context

#### Scenario: Time-limit resume unchanged
- **WHEN** a session is resumed after a time limit or an interruption
- **THEN** its message is the time-limit or interruption message as before, without the answer context

### Requirement: Observable and stoppable
The dispatcher SHALL append one JSON line per event to a run log: session start (team, repository, handover ID, phase, prompt, time) and end (time, exit code, outcome, session ID, auto-answers, denials, escalations). Between sessions it SHALL check for a `PAUSE` file (wait while it exists) and a `STOP` file (exit cleanly). On Ctrl+C during a session it SHALL let the owner choose between finishing the running session and ending it, and in both cases start no new session. It SHALL offer a dry-run mode that reads the hub and prints the candidates and the session it would start, without starting a session or writing to the hub, and a once mode that runs a single session and exits.

The console SHALL let the owner follow a run without the run log. When a session starts, the console SHALL show at most two lines with the local start time, the team, the phase and what the session works on: for a handover its ID and its title (shortened to fit one line), otherwise the kind of step (goal check, idle ask, triage consultation, resume with the owner's answer, resume after a time limit). When the session ends, the console SHALL show one line with the local time, the outcome and the duration. Problems SHALL be printed when they happen, each as one short line marked with a leading `!`: a session that ended with an error together with its cause (exit code, no result, time limit, hooks not loaded), a session without progress with the count against the stall limit, a question with where it went (product triage and its verdict, or the owner), a permission denial, a failed hub command, and a goal check or idle ask without a valid verdict; escalations, stalls and usage waits SHALL carry the same mark. Times on the console SHALL be local, as `HH:MM` with the date added when it is not today; the run log keeps UTC times. In run and once mode the dispatcher SHALL also append everything it writes to the console (standard output and standard error, including the goal report and error tracebacks) to a UTF-8 file `console.log` in the run directory, with one header line per start giving the local time, the process ID and the arguments, so that a session watching the run sees the same text as the owner's window; characters the console cannot show are replaced on the console only. In run and once mode on Windows the dispatcher SHALL turn off QuickEdit of its console window at start, so that a click in the window does not start a selection that blocks console output and with it the run; when standard input is not a console it SHALL leave the mode alone.

#### Scenario: Owner reviews a run
- **WHEN** the owner reads the run log after an unattended run
- **THEN** they see each session in order with its outcome and every automatic answer

#### Scenario: Pause between sessions
- **WHEN** the owner creates the `PAUSE` file while a session runs
- **THEN** the running session finishes and no new one starts until the file is removed

#### Scenario: Dry run against the real hub
- **WHEN** the owner runs the dispatcher in dry-run mode with the real hub configured
- **THEN** it prints the selected candidate, phase and prompt, starts no Claude Code session and changes nothing in the hub or any repository

#### Scenario: Owner sees what is being worked on
- **WHEN** the dispatcher starts an `apply` session of team `app` for handover `HO-20261024-jk90` titled "Add a health check endpoint to the backend API server (BL-11)" at 22:24 local time
- **THEN** the console shows at most two lines naming 22:24, `app`, `apply`, `HO-20261024-jk90` and the title, shortened if it does not fit one line

#### Scenario: Owner sees how a session ended
- **WHEN** that session finishes after 36 minutes
- **THEN** the console shows one line with the local end time, the outcome `finished` and the duration 36 min

#### Scenario: A step without a handover
- **WHEN** a goal run starts a goal check of the product team
- **THEN** the start line names the local time, the product team and "goal check"

#### Scenario: A problem is visible on the console
- **WHEN** a session ends with outcome `error` because its time limit was reached, and the item made no progress
- **THEN** the console shows a `!` line with the error and the cause "time limit", and a `!` line saying the item made no progress, with the count against the stall limit

#### Scenario: A question goes to triage
- **WHEN** a session ends with a question and the product triage answers `technical`
- **THEN** the console shows a `!` line that the question went to product triage with verdict `technical`, and the start line of the resumed session

#### Scenario: The run log is unchanged
- **WHEN** a run prints the new console lines
- **THEN** the run log has the same events and fields as before, with UTC times

#### Scenario: Watching session sees the console
- **WHEN** the owner starts a goal run in a console window of its own and the run prints a start line, an end line and the goal report
- **THEN** `console.log` in the run directory has a header line for this start followed by the same lines in the same order, with `·` and `→` intact even if the window showed replacements

#### Scenario: A click in the window does not stop the run
- **WHEN** the owner starts a goal run in a console window of its own on Windows and clicks in the window while a session runs
- **THEN** no selection starts, and when the session ends its end line is printed and the next step starts without the owner pressing a key

### Requirement: Predicting the next steps
The dispatcher SHALL offer a read-only plan mode that prints, in order, the next steps it would take if every step succeeded, each with its team, phase, handover ID and title. The number of steps SHALL default to 5 and be settable by the owner. The mode SHALL start from the same hub and state snapshot as dry-run and pick every step with the rule of *Selecting the next work item*. It MUST NOT start a session or write to the hub, the state, the goal file, its goal record or the run log.

#### Scenario: Five steps ahead
- **WHEN** `backend` has a proposed change for handover `HO-20261026-tu78` sent by `product`, `app` has a closed handover `HO-20261025-pq34` waiting for archive, and the owner asks for the plan of a goal run
- **THEN** the steps are: `backend` apply `HO-20261026-tu78`, `product` review `HO-20261026-tu78`, `backend` archive `HO-20261026-tu78`, `app` archive `HO-20261025-pq34`, `product` goal check

#### Scenario: First step agrees with dry-run
- **WHEN** the owner runs dry-run and plan on the same hub and state
- **THEN** the first step of the plan is the session dry-run says it would start

#### Scenario: Nothing changes
- **WHEN** the owner runs plan mode
- **THEN** no Claude Code session starts, and the hub, the state file, `goal.json`, the run log and `console.log` are unchanged

### Requirement: Assumed outcome of a predicted step
After each predicted step the plan SHALL assume that step's successful outcome and pick the next step from the result: a propose makes the next step of that handover apply; an apply, or a product team's act, finishes the team's part as the handover's `expects` asks, and once every recipient's part is finished the author's review is a candidate. Each assumed outcome SHALL count as the newest hub activity at that point.

#### Scenario: Propose then apply
- **WHEN** the first step is `app` propose on a new handover
- **THEN** a later step is `app` apply on the same handover, ordered by the activity of the propose

#### Scenario: Review by a team the dispatcher does not run
- **WHEN** an apply finishes a handover whose author is not a configured team
- **THEN** no review step follows for it, and the plan says the handover waits for that author

#### Scenario: Item released from a hold
- **WHEN** an item is held while it waits for a handover to another configured team, and a predicted step finishes that team's part
- **THEN** the held item can be picked in a later step

#### Scenario: Several recipients
- **WHEN** a handover has two configured recipients and only one of them has a predicted apply
- **THEN** no review step follows for that handover until the other recipient's part is also finished

### Requirement: Assumed review and archive in a prediction
A predicted review SHALL be assumed to accept the work and close the handover; a technical handover reported done then becomes an archive candidate under *Archive gate*. A predicted archive SHALL end the handover, so it is not picked again.

#### Scenario: Apply, review, archive
- **WHEN** the first step is `app` apply on a handover sent by `product`, and nothing newer is in the hub
- **THEN** the next steps are `product` review and then `app` archive of that handover

#### Scenario: Archived handover not picked again
- **WHEN** a predicted step archives a handover
- **THEN** no later step names that handover

### Requirement: End of a prediction
The plan SHALL stop before the requested number of steps when the next outcome cannot be known from the hub and state: in a goal run the first step SHALL be the opening goal check of the product team and the plan SHALL stop there, because the next steps depend on its verdict; without a goal, when nothing is left to pick it SHALL name the idle state (with the idle ask when it is enabled), and a pending owner answer SHALL be the first step and end the prediction. It SHALL print why it stopped.

#### Scenario: Goal check ends the prediction
- **WHEN** the owner asks for a plan of a goal run while work items are waiting
- **THEN** the only step is the opening goal check of the product team, the plan stops and says the next steps depend on its verdict

#### Scenario: Idle without a goal
- **WHEN** a plan without a goal file has no candidate left after two steps
- **THEN** the plan stops after two steps and says the dispatcher would be idle

#### Scenario: Carried guidance first
- **WHEN** the previous goal run on the same goal file ended with guidance the product team has not received
- **THEN** the only step is a goal check of the product team, and the plan says why it stopped

### Requirement: Limits and assumptions in a prediction
In a goal-run plan the dispatcher SHALL mark the step after which the session limit (`--max-sessions`, or the configured `[goal] max_sessions` when the flag is not given) would end the run, when that step is among the predicted steps: a goal check counts as a session, so with a limit of 1 the plan SHALL print `--max-sessions 1 ends the run here` directly after the opening goal check, and with a larger limit, or with no session limit (none configured, or `--max-sessions 0`), it SHALL print no marker. A plan without a goal file has no session limit: `--max-sessions` without `--goal` SHALL be refused with exit code 2 before any step is predicted, writing nothing. The plan SHALL end with a short list of what it assumes and cannot check: reviews accept the work, no question escalates or goes to triage, no permission is denied, checks pass, sessions send no new handovers, and goal checks hand over unknown work.

#### Scenario: Session limit inside the plan
- **WHEN** the owner asks for the plan of a goal run with `--max-sessions 1`
- **THEN** the plan shows the opening goal check, then the line `--max-sessions 1 ends the run here`, and writes nothing

#### Scenario: Configured limit of one
- **WHEN** `[goal] max_sessions` is 1 and the owner asks for the plan of a goal run without `--max-sessions`
- **THEN** the plan marks that the run ends after the opening goal check

#### Scenario: Flag zero lifts the configured limit of one
- **WHEN** `[goal] max_sessions` is 1 and the owner asks for the plan of a goal run with `--max-sessions 0`
- **THEN** the plan shows the opening goal check and no session-limit line

#### Scenario: No session limit
- **WHEN** no session limit is configured and the owner asks for the plan of a goal run without `--max-sessions`
- **THEN** the plan shows the opening goal check and no session-limit line

#### Scenario: Limit beyond the predicted steps
- **WHEN** the owner asks for the plan of a goal run with `--max-sessions 2`
- **THEN** the plan shows the opening goal check and no session-limit line

#### Scenario: Session limit without a goal refused
- **WHEN** the owner runs `plan --max-sessions 2` without `--goal`
- **THEN** the command exits with code 2, says that `--max-sessions` needs `--goal`, and writes nothing

#### Scenario: Assumptions printed
- **WHEN** the plan prints any steps
- **THEN** it ends with the list of assumptions it cannot check

### Requirement: Goal run
The owner SHALL be able to start a goal run by giving the dispatcher a goal file: plain text written by the owner that states the scope of the work, what counts as done, and any guidelines for the run. During a goal run the dispatcher SHALL select and run work items exactly as in a normal run, and MUST NOT poll an idle hub indefinitely: the run ends under the conditions in "End of a goal run". By default a goal run SHALL have no maximum number of sessions and no maximum duration. The owner MAY set either limit in the configuration (`[goal] max_sessions`, `[goal] max_hours`) and MAY set or override either one when starting the run (`--max-sessions`, `--max-hours`); a value given when starting the run replaces the configured one. A value of `0`, in the configuration or when starting the run, SHALL mean "no limit", so `--max-sessions 0` lifts a configured session limit for one run. A negative value MUST be refused with a message naming the setting: in the configuration at start and by `check`, when starting the run with exit code 2 before any session starts. `--max-sessions` without a goal file SHALL stay refused. The run's state and log records SHALL record a limit that is not set as no value (`null`), never as a stand-in number, and the dispatcher SHALL still read run state written by earlier versions with numeric limits. Without a goal file the dispatcher's behaviour is unchanged. A missing or empty goal file MUST be refused before any session starts.

#### Scenario: Start a goal run
- **WHEN** the owner starts the dispatcher with a goal file that names three backlog items
- **THEN** the dispatcher logs the start of a goal run with the goal text and its limits, and begins its loop

#### Scenario: No limit by default
- **WHEN** the owner starts a goal run without `--max-sessions` or `--max-hours` and the configuration has no `[goal]` keys
- **THEN** the start line says `no session limit` and `no duration limit`, the run state records both limits as `null`, and the run does not end after 40 sessions or 12 hours of awake time but only under the other conditions of "End of a goal run"

#### Scenario: Limit set on the command line
- **WHEN** the owner starts a goal run with `--max-sessions 3`
- **THEN** the start line says `at most 3 sessions` and the run ends with status `limit` once 3 sessions have run

#### Scenario: Limit set in the configuration
- **WHEN** the configuration has `[goal] max_sessions = 3` and `max_hours = 2`, and the owner starts a goal run without flags
- **THEN** the run ends with status `limit` once 3 sessions have run or 2 hours of awake time have passed, whichever comes first

#### Scenario: Zero lifts a configured limit
- **WHEN** the configuration has `[goal] max_sessions = 3` and the owner starts a goal run with `--max-sessions 0`
- **THEN** the run has no session limit

#### Scenario: Zero in the configuration
- **WHEN** the configuration has `[goal] max_hours = 0`
- **THEN** the configuration is valid and a goal run started without `--max-hours` has no duration limit

#### Scenario: Negative limit refused
- **WHEN** the owner starts a goal run with `--max-hours -1`, or the configuration has `[goal] max_sessions = -5`
- **THEN** the dispatcher refuses with a message naming the setting and saying it must be 0 (no limit) or more, and starts no session

#### Scenario: Older run state with numeric limits
- **WHEN** the run directory holds a `goal.json` written by an earlier version with `max_sessions` 40 and `max_hours` 12
- **THEN** a new goal run on the same goal file, `status` and the cockpit read it as before

#### Scenario: Empty goal refused
- **WHEN** the goal file does not exist or contains only whitespace
- **THEN** the dispatcher exits with a non-zero code naming the file, and starts no session

#### Scenario: Normal run unchanged
- **WHEN** the owner starts the dispatcher without a goal file
- **THEN** it loops and polls as before and never runs a goal check

### Requirement: Goal check
In a goal run, at the start of the run as described in *Opening goal check*, whenever no candidate remains, when goal work is done as described in *Goal work first and a goal check when it is done*, and when a pause condition went wrong as described in *Invalid or failed pause condition*, the dispatcher SHALL run one session in the product team instead of the idle ask. The prompt SHALL give the goal text and ask the team to compare it with the hub, the backlog and the results so far, and then either hand over the next piece of work toward the goal through the hub (one backlog item per handover, bundling only strongly linked items with a stated reason) or report that the goal is complete or blocked. The prompt SHALL state that only this run's goal sets the order of work and that goals of earlier runs have ended. The prompt SHALL also explain the `paused` and `goal_work` lists and the pause syntax (`<handover IDs> until <condition>`, `team <team> until <condition>` with the team's goal work still running, and the conditions of *Wait conditions*), list the pauses currently active (by the goal file or the last verdict) with their conditions, the pauses lifted in this run, invalid pauses and pauses whose condition went wrong with the reason, the handovers named as goal work, and those held because the owner wrapped them up, and ask the team to return the complete lists. The session SHALL end with a structured verdict: `complete` (the goal is met), `continue` (work toward the goal was handed over or is still in progress), or `blocked` (what is left cannot proceed without the owner), with a reason, a list of what was done and a list of what is left or blocked, and optionally the lists `paused` (strings in the pause syntax; a plain handover ID pauses it for the whole run) and `goal_work` of handover IDs. A missing or malformed verdict SHALL be treated as `continue` without new work.

#### Scenario: Next piece handed over
- **WHEN** no candidate remains and the goal names items not yet started
- **THEN** the product team hands over one of them, returns `continue`, and the dispatcher picks the new handover in its next loop

#### Scenario: Only this run's goal counts
- **WHEN** a goal run starts on a new goal file while the product team's backlog still records the order of an earlier goal
- **THEN** the goal check prompt states that only this run's goal sets the order of work and that earlier goals have ended

#### Scenario: Goal met
- **WHEN** every item in the goal has been closed by its author and the product team finds nothing left
- **THEN** the verdict is `complete` and the goal run ends

#### Scenario: Only owner-dependent work left
- **WHEN** the remaining items are escalated or need a decision only the owner can make
- **THEN** the verdict is `blocked`, lists those items, and the goal run ends

#### Scenario: Continue without new work
- **WHEN** two consecutive goal checks other than the opening check return `continue` (or no valid verdict) and neither produced a new handover or any other hub activity
- **THEN** the goal run ends with status `stalled`

#### Scenario: Prompt lists paused work
- **WHEN** a goal check starts while the goal file pauses `HO-20261130-cd34`, pauses `team app until HO-20261203-cd34 closed`, and the last verdict named `HO-20261201-gh78` as goal work
- **THEN** the prompt names all three with the team pause's condition, explains `paused`, `goal_work` and the `until` syntax, and asks for the complete lists in the verdict

#### Scenario: Verdict without the new lists
- **WHEN** a goal check returns a verdict with status, reason, done and left only
- **THEN** the verdict is valid and the earlier `paused` and `goal_work` lists are kept

#### Scenario: Verdict with plain IDs
- **WHEN** a goal check returns `paused: ["HO-20261129-ef56"]`
- **THEN** HO-20261129-ef56 is paused for the whole goal run, as before

### Requirement: Marking work paused in a goal run
The owner SHALL be able to mark work paused for a goal run with a line in the goal file that starts with `Paused:` (optionally after a Markdown list mark, any case), followed by either one or more full handover IDs or the word `team` and one or more configured team ids (comma-separated, optionally followed by `except goal work`), and optionally `until <condition>` (see *Pause lifted by its condition*). Every ID before `until` on such lines is paused; IDs after `until` belong to the condition and are neither paused nor goal work because of that line. A team pause SHALL pause every item of that team that is not goal work; goal work of the team SHALL still run (with or without the words `except goal work`). Removing the line removes the pause before the next step. The product team SHALL be able to mark work paused, and name handovers as goal work, in its goal-check verdict with the optional lists `paused` (strings in the same syntax without the `Paused:` prefix; a plain handover ID means that handover for the whole run) and `goal_work` of handover IDs; the latest valid verdict SHALL replace the product team's earlier lists, and a verdict without a list SHALL keep the earlier one. A handover SHALL count as goal work when its ID appears in the goal text outside `Paused:` lines, is in the `goal_work` list or in an element of the latest verdict's `done` or `left` list, or is a handover the product team sent during the run. A handover paused by an item pause SHALL NOT count as goal work. In a run without a goal file nothing is paused.

#### Scenario: Owner pauses an item in the goal file
- **WHEN** the goal file has the line `Paused: HO-20261130-cd34` and the goal run starts
- **THEN** `HO-20261130-cd34` is paused for the run

#### Scenario: Owner removes the pause
- **WHEN** during the goal run the owner deletes that line from the goal file
- **THEN** from the next step on `HO-20261130-cd34` is selected as usual

#### Scenario: Product pauses an item
- **WHEN** a goal check returns `continue` with `paused: ["HO-20261129-ef56"]`
- **THEN** `HO-20261129-ef56` is paused until a later valid verdict leaves it out of its `paused` list

#### Scenario: Pause wins over a mention
- **WHEN** the goal text names `HO-20261130-cd34` in its scope and also on a `Paused:` line
- **THEN** the item is paused, not goal work

#### Scenario: Team pause lets goal work run
- **WHEN** the goal file has `Paused: team app until HO-20261203-cd34 closed`, the goal text names `app`'s HO-20261203-gh78, and `app` also has HO-20261203-ef56 that is not goal work
- **THEN** HO-20261203-gh78 runs while HO-20261203-cd34 is open, and HO-20261203-ef56 does not

#### Scenario: Explicit except goal work
- **WHEN** the goal file has `Paused: team app except goal work until HO-20261203-cd34 closed`
- **THEN** it holds exactly like the same line without `except goal work`

### Requirement: Paused work gets no session in a goal run
In a goal run the dispatcher SHALL NOT start any session for a paused handover while its pause is active: no new phase session, no review, no archive, no decision turn, no resume after a time limit, an interruption, a wrap-up or a sleep, no denial retry and no resume with an owner answer; an owner answer to it SHALL be kept and delivered by a later run or once the pause is lifted or removed. A handover is paused when an active item pause names it, or when an active team pause names the team of its candidate and the handover is not goal work. A session of the item already running when the pause appears SHALL NOT be cut, and no further step of the item SHALL follow it while the pause is active. Paused handovers SHALL NOT count as candidates, so a goal check runs when only paused work is left. The goal's own items SHALL run as usual. Goal checks, triage consultations and idle asks of the product team SHALL NOT be affected by a team pause.

#### Scenario: Paused item with a pending timeout resume
- **WHEN** `app` has `HO-20261130-cd34` paused by the goal file, its last apply session was cut by the time limit with progress, and the goal's item `HO-20261201-gh78` of `backend` is a candidate
- **THEN** the dispatcher runs `backend` on `HO-20261201-gh78` and never starts or resumes a session for `HO-20261130-cd34` while the goal runs

#### Scenario: Only paused work left
- **WHEN** the only candidates left are paused
- **THEN** the next step is a goal check of the product team

#### Scenario: Owner answer to a paused item
- **WHEN** the owner answers the escalation of a paused item during the goal run
- **THEN** the escalated session is not resumed while the pause is active, and the answer is delivered once the pause is lifted or by the next run in which the item is not paused

#### Scenario: Team pause holds a resume
- **WHEN** `app`'s HO-20261203-ef56 (not goal work) has a pending resume after a time limit and the goal file has `Paused: team app until HO-20261203-cd34 closed` with HO-20261203-cd34 open
- **THEN** the resume does not start until the pause is lifted

### Requirement: Wrapped-up work in a goal run
In a goal run, an item whose last session was stopped by a wrap-up on demand, in this run or an earlier one, SHALL NOT be resumed or started while the goal runs unless it is goal work. In a run without a goal it SHALL be resumed as before.

#### Scenario: Wrapped-up item held
- **WHEN** an apply session of `app` for `HO-20261130-cd34` was wrapped up on demand, the owner starts a goal run whose goal does not name it, and no goal check names it as goal work
- **THEN** no session for `HO-20261130-cd34` starts while the goal runs

#### Scenario: Wrapped-up item that is goal work
- **WHEN** the same item is named in the goal text
- **THEN** it is resumed with the wrap-up message as before

#### Scenario: No goal
- **WHEN** the owner starts a run without a goal after that wrap-up
- **THEN** the item is resumed with the wrap-up message as before

### Requirement: Goal work first and a goal check when it is done
In a goal run the dispatcher SHALL pick goal-work candidates before other candidates, keeping the usual order within each group. When a goal-work session has ended since the last goal check and no goal-work candidate is selectable, the next step SHALL be a goal check, before any other candidate. A verdict `complete` or `blocked` SHALL end the run under the rules of *End of a goal run* and *Goal check while sessions run*, so that no paused or other item starts after it; a verdict `continue` SHALL let the other candidates run. In a run without a goal the selection is unchanged.

#### Scenario: Goal complete ends the run
- **WHEN** in a goal run the last goal item's archive session ends, `app` still has a non-goal candidate, and the goal check that follows returns `complete`
- **THEN** the run ends with status `complete` and no session for the `app` candidate starts

#### Scenario: Goal continues
- **WHEN** the goal check after a goal-work session returns `continue` without new goal work
- **THEN** the other, non-paused candidates run as usual

#### Scenario: Goal work first
- **WHEN** a goal run has a goal-work candidate of `backend` and a newer non-goal candidate of `app`
- **THEN** the dispatcher runs `backend` first

#### Scenario: Unchanged without a goal
- **WHEN** a run without a goal has the same candidates and the hub text mentions `Paused:`
- **THEN** the dispatcher picks the newest candidate first, as before

### Requirement: Reporting paused work
When the dispatcher skips an item because it is paused or held as wrapped-up work, the console SHALL show one line with the local time, the team, the handover ID and the reason (`paused by goal`, `paused by goal until <condition>`, or `wrapped up by the owner, not goal work`), once per item until it has been runnable again, and the run log SHALL get a `goal_paused_skip` event with the team, the handover, the phase, the reason, the source of the pause, its condition (`until`, when it has one) and, for a team pause, the paused team. A goal check started because goal work is done or because a pause condition went wrong SHALL say so on the console and in its `goal_check` event. The plan mode and dry-run SHALL leave paused and held items out of their steps and list them after the steps as paused, with their team, reason and condition (for an item without a record, its team as for a held item without a record), and list each team pause with its condition; they SHALL NOT change any record. `status` SHALL show the paused items and the pauses with their conditions for a running goal run; the goal record SHALL hold the paused and goal-work lists and every pause with its condition, source, start and state (active, lifted, invalid, gone wrong), and the goal report SHALL list the items that were not run because they were paused, with their condition, and the pauses lifted during the run.

#### Scenario: Skip line
- **WHEN** a goal run skips `app` `HO-20261130-cd34` because the goal file pauses it
- **THEN** the console shows one line naming `app`, `HO-20261130-cd34` and `paused by goal`, and the run log has one `goal_paused_skip` event, however often the dispatcher selects in the meantime

#### Scenario: Skip line with a condition
- **WHEN** a goal run skips `app` `HO-20261203-ef56` because of `Paused: team app until HO-20261203-cd34 closed`
- **THEN** the console line says `paused by goal until HO-20261203-cd34 closed`, and the event has `until` and the paused team

#### Scenario: Plan shows paused items
- **WHEN** the owner asks for the plan of a goal run in which `HO-20261130-cd34` is paused
- **THEN** no step names `HO-20261130-cd34`, and the plan lists it after the steps as paused by goal

#### Scenario: Paused item without a record
- **WHEN** a goal run's dry-run has `app`'s HO-20261130-cd34 paused by the goal file and no session has run for it yet
- **THEN** the paused list names `app` and HO-20261130-cd34, not `?`, and the command exits 0

#### Scenario: Status shows a team pause
- **WHEN** a goal run is running with `Paused: team app until HO-20261203-cd34 closed` in force
- **THEN** `status` shows the team pause with its condition and the time it started

### Requirement: No active goal in a run without a goal
In a run started without a goal, every session prompt of the product team (idle ask, review, act, triage consultation) SHALL state that no owner goal is active, that goals of earlier runs have ended and set no order of work, and that the next task is chosen by the team's usual task-choice rule. Prompts of a goal run and prompts of technical teams SHALL NOT carry this statement. A session resumed with a follow-up message (limit check, wrap-up, owner answer) SHALL NOT get it again.

#### Scenario: Idle ask without a goal
- **WHEN** the owner starts `run --until 17:00` without a goal and the product team is asked for the next task
- **THEN** the prompt says no owner goal is active, earlier goals have ended, and the team's usual task-choice rule applies

#### Scenario: Technical prompts untouched
- **WHEN** a technical team gets an apply prompt in a run without a goal
- **THEN** the prompt does not contain the no-goal statement

#### Scenario: Goal run keeps its goal
- **WHEN** the owner starts a run with a goal file
- **THEN** the product team's prompts carry the goal and not the no-goal statement

### Requirement: Ended goal removed from the backlog
In a run without a goal, the first product-team session after a goal run has ended SHALL also name that goal (goal file, end status, local end time) and ask the team to remove the order of work it set from the team's backlog files, keeping its unfinished parts as ordinary backlog items. The request SHALL be given once per ended goal run, identified by its goal file and start time; a session that ended `interrupted` or at a usage limit SHALL NOT count.

#### Scenario: First run after a goal run
- **WHEN** the goal run on `goal-release.md` ended with `limit` at 17:00 and the next run has no goal
- **THEN** the first product-team prompt of that run names the goal, `limit` and 17:00, and asks to remove its order of work from the backlog, keeping unfinished parts as ordinary items

#### Scenario: Note appended after the goal run
- **WHEN** the owner appends a note to the goal file of an ended goal run whose request was already given
- **THEN** the request is not given again

#### Scenario: Interrupted session does not count
- **WHEN** the first product-team session carrying the request ends `interrupted` because the computer slept
- **THEN** the next product-team prompt carries the request again

#### Scenario: Asked only once
- **WHEN** a product-team session of a run without a goal has finished after carrying the request for that ended goal
- **THEN** later product-team prompts, in this run or the next one without a goal, carry only the no-goal statement

### Requirement: Goal run ended without a report
In a run without a goal, a previous goal run whose record still shows it running SHALL be treated as ended: the ended-goal request SHALL name it as ended without a report, with no end time.

#### Scenario: Goal run ended without a report
- **WHEN** the previous goal run's record still shows it running and the next run has no goal
- **THEN** the first product-team prompt names that goal as ended without a report, gives no end time, and asks for the same cleanup

### Requirement: Owner guidance during a goal run
During a goal run the dispatcher SHALL include the current goal text, marked as the owner's goal and guidelines for this run, in every prompt it sends to the product team (act, review, triage consultation and goal check); prompts to technical teams are unchanged. The dispatcher SHALL re-read the goal file between sessions. When its content has changed since the last product session, the dispatcher SHALL log the change and make the next session a goal check — before any other candidate — whose prompt says the owner's guidance changed and asks the team to adjust work in flight where needed (comment on or return its handovers, send a follow-up handover) or to keep the guidance for later work. The owner SHALL be able to append a timestamped note to the goal file through a dispatcher command while the run is in progress.

#### Scenario: Guidelines reach the product team
- **WHEN** the goal file says "do not change the pricing page" and the product team reviews a finished handover
- **THEN** the review prompt contains the goal text including that guideline

#### Scenario: Guidance changed mid-run
- **WHEN** the owner appends a note while a technical team's session is running
- **THEN** after that session ends, the next session is a goal check that shows the updated goal and says the guidance changed

#### Scenario: Technical prompts untouched
- **WHEN** a technical team gets an apply prompt during a goal run
- **THEN** the prompt does not contain the goal text

### Requirement: Owner guidance carried to the next goal run
The dispatcher SHALL keep, across goal runs, the goal text the product team last received. When a goal run starts on the same goal file as the previous goal run and the file's content differs from that text, the first session SHALL be a goal check that says the owner's guidance changed, quotes the added text when the change is an addition, and comes before any other candidate. A run on another goal file, or the first run on a goal file, SHALL NOT count as changed guidance.

#### Scenario: Note added between runs
- **WHEN** a goal run ends with the session limit, the owner appends a note with the dispatcher command, and starts a new run on the same goal file while a technical item is waiting
- **THEN** the first session of the new run is a goal check whose prompt says the owner added the note and quotes it, and the technical item runs after it

#### Scenario: Note added late in a run
- **WHEN** the owner appends a note during a goal run and the run reaches its session limit before any product-team session
- **THEN** the next goal run on that file starts with a goal check that passes the note on

#### Scenario: Nothing new
- **WHEN** the previous run's product team received the current text and the file is unchanged
- **THEN** the new run starts with the normal selection and no goal check is added

#### Scenario: Other goal file
- **WHEN** the previous goal run used another goal file
- **THEN** the new run starts with the normal selection

#### Scenario: State from an older dispatcher
- **WHEN** the stored state of the previous run has no saved text but a hash of the goal file, and the current file is that text with a note appended
- **THEN** the first session is a goal check that quotes the appended note; when the seen text cannot be recovered but the stored hash differs or guidance was still pending, the goal check says the owner edited the goal text

### Requirement: End of a goal run
A goal run SHALL end when a goal check returns `complete` or `blocked`, when it is `stalled` as defined in "Goal check" and "Back-to-back goal checks", when the `STOP` file is found, when its maximum number of sessions or its maximum duration (in awake time) is reached — only when that limit is set —, when a usage budget of the run is reached, or when the end time of the run is reached (checked between sessions; a running session is not cut by these limits). At the end the dispatcher SHALL write a `goal_result` record to the run log (status `complete | blocked | stalled | stopped | limit`, reason, done and left lists from the last verdict, escalated and stalled items, number of sessions, duration in awake time, time slept), write the same as a Markdown report in the run directory together with one line per session of the run (local end time, team, phase or step kind, handover ID, outcome, duration), print it, and exit with a code that distinguishes `complete` from the other statuses. The report SHALL give each limit next to the number of sessions and the duration, or say `no limit` when it is not set. When the run had no goal check of its own, the done and left lists SHALL come from the last goal check of an earlier run on the same goal file, and the report SHALL say so and give that check's time. When the dispatcher runs in an interactive console it SHALL then wait for a key press with the message "Press any key to exit", unless the owner asked not to wait.

#### Scenario: Complete run
- **WHEN** a goal check returns `complete`
- **THEN** the run log has a `goal_result` with status `complete`, the report is printed and saved, the console shows "Press any key to exit", and the exit code is 0

#### Scenario: Session limit
- **WHEN** a run with a session limit reaches it while candidates remain
- **THEN** no new session starts and the run ends with status `limit` and a non-zero exit code

#### Scenario: No session limit
- **WHEN** a run without a session limit has run 41 sessions while candidates remain and no other end condition holds
- **THEN** the next session starts

#### Scenario: Report without limits
- **WHEN** a goal run without limits ends
- **THEN** the report's sessions line says `no limit` for the sessions and for the duration

#### Scenario: Usage budget reached
- **WHEN** a goal run with a seven-day budget of 80 % finishes a session with the seven-day window at 80 % while candidates remain
- **THEN** no new session starts and the run ends with status `limit`, a reason naming the seven-day window and the budget, and a non-zero exit code

#### Scenario: End time reached
- **WHEN** a goal run with an end time of 07:00 finishes a session at 07:05 while candidates remain
- **THEN** no new session starts and the run ends with status `limit`, a reason naming the end time, and a non-zero exit code

#### Scenario: Not interactive
- **WHEN** the dispatcher's standard input is not a console, or the owner passed the no-wait option
- **THEN** it exits right after printing the report, without waiting for a key

#### Scenario: Short run reports what it did
- **WHEN** a goal run with a maximum of one session runs one `apply` session and an earlier run on the same goal file ended with a goal check
- **THEN** the report lists that `apply` session with its handover and outcome, and shows done and left from the earlier goal check, marked as earlier with its time

#### Scenario: A night's sleep does not end the run
- **WHEN** a goal run with a maximum of 12 hours and no end time has worked 2 hours, the computer sleeps for 8 hours and wakes
- **THEN** the run goes on, and its report gives the awake duration and the time slept

### Requirement: Back-to-back goal checks
A goal run SHALL end with status `stalled` after 3 goal checks in a row with no other session started between them (the opening check counts), whatever their verdicts and hub activity. Any other session resets the count; a goal check that ran while other sessions were running is not counted. The rule applies with or without limits.

#### Scenario: Goal checks that only comment
- **WHEN** in a goal run without limits each goal check returns `continue`, writes a comment in the hub and hands over nothing, so no other session starts
- **THEN** after the third goal check in a row the run ends with status `stalled` and the reason names the 3 goal checks with no other session between them

#### Scenario: Work between goal checks
- **WHEN** a goal check hands over a task, the task's session runs, and the next goal check hands over another task
- **THEN** the count starts again after the task's session and the run goes on

#### Scenario: Check next to running work
- **WHEN** with parallel sessions a goal check runs while a work session of another team is running
- **THEN** that goal check is not counted

### Requirement: Usage reading
The dispatcher SHALL read the plan's usage reports from every session's event stream and keep, per usage window (such as five-hour and seven-day), the latest used share, reset time and status. The latest reading MUST be stored in the dispatcher's state so it survives a restart. A window whose reset time has passed SHALL be treated as reset (nothing used).

#### Scenario: Reading recorded from a session
- **WHEN** a session's stream reports the five-hour window at 61 % used with reset at 15:30 and the seven-day window at 34 % used
- **THEN** after the session the dispatcher's state holds both windows with those shares and reset times

#### Scenario: Reading survives a restart
- **WHEN** the dispatcher is restarted after a session that reported the five-hour window at 92 %
- **THEN** the restarted dispatcher uses the stored 92 % reading for its next decision

#### Scenario: Window already reset
- **WHEN** the stored reading shows the five-hour window at 95 % but its reset time is in the past
- **THEN** the window counts as reset and does not hold new steps

#### Scenario: No usage reports
- **WHEN** no session has reported usage yet
- **THEN** the guard does not hold any step and behaviour is as before

### Requirement: Holding new steps near the usage limit
Before starting a new step (a work item session, a resume with an owner's answer, an idle ask) the dispatcher SHALL check the latest reading. If any window that has not reset is used at or above `usage_pause_percent` (default 90), it MUST NOT start the step and SHALL wait until that window's reset time plus a short margin; with several such windows it waits for the latest reset. A window that has a usage budget for the current run is not held by this check (see "Run budget overrides the configured threshold"). A session already running is never stopped by this check.

#### Scenario: Five-hour window almost used up
- **WHEN** the latest reading shows the five-hour window at 91 % used with reset in 40 minutes and a work item is waiting
- **THEN** no session starts, the dispatcher waits about 40 minutes and then starts the work item

#### Scenario: Below the threshold
- **WHEN** the latest reading shows the five-hour window at 89 % used
- **THEN** the next step starts as usual

#### Scenario: Running session not interrupted
- **WHEN** the five-hour window crosses 90 % while a session is running
- **THEN** the session runs to its end and only the following step is held

#### Scenario: Threshold configured
- **WHEN** the configuration sets `usage_pause_percent = 80` and the reading shows 82 %
- **THEN** the next step is held until the window resets

#### Scenario: One-shot run while held
- **WHEN** `run --once` is started while the guard holds new steps
- **THEN** no session starts and the dispatcher prints the window, its used share and reset time, and exits

#### Scenario: Budgeted window not held
- **WHEN** a run has a seven-day budget of 95 %, the threshold is 90 % and the seven-day window is at 91 %
- **THEN** the next step starts without waiting for the seven-day reset

### Requirement: Waiting for the known reset after a usage-limit hit
After a session ends with outcome `usage_limit`, the dispatcher SHALL start no new session until the reset time of the exhausted window reported in that session's stream (or the latest stored reading) plus a short margin. Only when no future reset time is known SHALL it fall back to the configured back-off (`usage_backoff_minutes`, doubling up to `usage_backoff_max_minutes`).

#### Scenario: Reset time known
- **WHEN** a session hits the limit and its stream reported the five-hour window with reset at 15:30
- **THEN** the dispatcher starts no session before 15:30 and starts the next step shortly after it

#### Scenario: Reset time unknown
- **WHEN** a session hits the limit and no usage report with a future reset time exists
- **THEN** the dispatcher waits the configured back-off as before

### Requirement: Reporting usage waits
The dispatcher SHALL print to the console, and write to the run log: when a running session's usage report first crosses the threshold (window, used share); when it starts holding new steps or waiting after a hit (window, used share, reset time in local time, wait length, cause `threshold` or `limit_hit`); when it drops a stored threshold wait because the current run's threshold is no longer reached (window, used share, the threshold that now applies); and when it resumes. `dry-run` SHALL print the latest reading per window and whether the guard would hold the next step.

#### Scenario: Wait announced
- **WHEN** the guard holds new steps because the five-hour window is at 93 % with reset at 15:30
- **THEN** the console shows one line naming the five-hour window, 93 %, 15:30 local time and the remaining minutes, and the run log has a matching event with cause `threshold`

#### Scenario: Crossing announced during a session
- **WHEN** a running session's stream reports the five-hour window going from 89 % to 90 %
- **THEN** the console shows once for that session that the window is at 90 % and no new step will start after this session

#### Scenario: Resume announced
- **WHEN** the reset time of the held window passes
- **THEN** the console shows that the usage window has reset and work resumes, and the run log records the resume

#### Scenario: Dry run shows usage
- **WHEN** `dry-run` is run with a stored reading of five-hour 72 % and seven-day 40 %
- **THEN** it prints both windows with their shares and reset times and states that the next step would start

#### Scenario: Dropped threshold wait announced
- **WHEN** a run with a seven-day budget of 95 % drops a stored threshold wait on the seven-day window at 90 %
- **THEN** the console shows one line naming the seven-day window, 90 % and the 95 % budget and saying the stored wait no longer applies, and the run log has a matching `usage_wait_dropped` event

#### Scenario: Dry run shows a stored wait
- **WHEN** `dry-run` is run while the state holds a usage wait that has not ended
- **THEN** it prints the wait's cause and until-time in local time, and for a threshold wait that the current thresholds no longer reach it says the wait would be dropped and the next step would start

### Requirement: Usage budget of a run
When starting a run (plain, one-shot or goal run) the owner SHALL be able to give a usage budget per window: a used share from 1 to 100 % for the five-hour window, the seven-day window, or both. The budget SHALL apply to that run only and MUST NOT be stored for later runs. A budget outside 1–100 MUST be refused before any session starts.

#### Scenario: Weekly budget given
- **WHEN** the owner starts a run with a seven-day budget of 80 %
- **THEN** the run starts and prints that it will end once the seven-day window is used 80 % or more

#### Scenario: Budget not carried over
- **WHEN** a run with a seven-day budget of 80 % has ended and the owner starts a new run without a budget
- **THEN** the new run has no budget and uses only the configured threshold

#### Scenario: Invalid budget
- **WHEN** the owner gives a five-hour budget of 0 or 120
- **THEN** the dispatcher exits with a non-zero code and a message naming the option, and starts no session

### Requirement: Ending a run at its usage budget
Before every new step the dispatcher SHALL compare the latest reading of each budgeted window that has not reset with its budget. When a window is used at or above its budget, or reports a rejected status, the dispatcher MUST NOT start the step and SHALL end the run instead of waiting for the reset. A running session is never stopped by this check; a reset window counts as unused.

#### Scenario: Budget reached after a session
- **WHEN** a run has a seven-day budget of 80 %, a session ends with the seven-day window at 81 % and a work item is waiting
- **THEN** no new session starts and the run ends

#### Scenario: Budget already reached at start
- **WHEN** the stored reading shows the seven-day window at 82 %, not reset, and the owner starts a run with a seven-day budget of 80 %
- **THEN** the run ends before any session starts

#### Scenario: Below the budget
- **WHEN** a run has a seven-day budget of 80 % and the reading shows 78 %
- **THEN** the next step starts as usual

#### Scenario: Plain run ends with success
- **WHEN** a run without a goal ends because a budget is reached
- **THEN** the exit code is 0

### Requirement: Run budget overrides the configured threshold
For a window with a run budget, the configured `usage_pause_percent` (default 90, set in the configuration file) SHALL NOT hold or wait during that run; the budget decides instead, whether it is lower or higher. Windows without a budget SHALL keep the configured threshold. When a budget is higher than the configured threshold, the dispatcher SHALL print a warning at the start of the run and write it to the run log.

#### Scenario: Budget above the threshold
- **WHEN** the configured threshold is 90 %, the owner starts a run with a seven-day budget of 95 % and the seven-day window reaches 92 %
- **THEN** the start of the run printed a warning naming the seven-day window, 95 % and 90 %, and the next step starts

#### Scenario: Unbudgeted window still waits
- **WHEN** a run has only a seven-day budget of 80 % and the five-hour window reaches 91 % with the configured threshold at 90 %
- **THEN** the dispatcher holds new steps until the five-hour window resets, as without a budget, and the run goes on

#### Scenario: Budget below the threshold gives no warning
- **WHEN** the configured threshold is 90 % and the owner gives a seven-day budget of 80 %
- **THEN** no warning is printed

### Requirement: Stored threshold wait follows the current run's thresholds
A threshold wait stored by an earlier run or step SHALL be re-checked before every new step, so also at run start, against the current run's thresholds: the run budget for a budgeted window, else `usage_pause_percent`, with the latest reading. When its window no longer holds, the dispatcher SHALL drop the wait from the state and start the step; otherwise the wait stays. A `limit_hit` wait and another pipeline's hold SHALL NOT be dropped this way.

#### Scenario: Higher run budget drops a stored threshold wait
- **WHEN** the state holds a threshold wait on the seven-day window (stored at 90 % with `usage_pause_percent` 90, reset tomorrow), and a new run starts with a seven-day budget of 95 % while the seven-day window is at 90 % and a work item is waiting
- **THEN** the dispatcher does not wait, the wait is removed from the state, and the work item's session starts

#### Scenario: Raised threshold drops a stored threshold wait
- **WHEN** the state holds a threshold wait on the five-hour window stored at 90 %, and a new run starts with `usage_pause_percent = 95` and the five-hour window at 91 %
- **THEN** the dispatcher does not wait, the wait is removed from the state, and the next step starts

#### Scenario: Threshold still reached
- **WHEN** the state holds a threshold wait on the seven-day window, and a new run starts with a seven-day budget of 95 % while the seven-day window is at 95 % or above
- **THEN** the wait is not dropped and the run ends at its budget as for any budget reached, without starting a step

#### Scenario: Unbudgeted window still at the threshold
- **WHEN** the state holds a threshold wait on the five-hour window at 92 %, `usage_pause_percent` is 90, and a new run has only a seven-day budget
- **THEN** the wait stays and the dispatcher waits for the five-hour reset as before

#### Scenario: Usage-limit wait not dropped
- **WHEN** the state holds a wait with cause `limit_hit` on the seven-day window, and a new run starts with a seven-day budget of 95 % while the reading shows 90 %
- **THEN** the wait stays and no step starts before its until-time

#### Scenario: Another pipeline's hold not dropped
- **WHEN** another pipeline's usage-limit hold is in force, and this instance starts a run with a higher budget while the reading is below it
- **THEN** the hold stays and no step starts before it ends

### Requirement: Reporting a usage budget
At the start of a run with a budget the dispatcher SHALL print and log each budget with the window's latest stored share. When the budget ends the run it SHALL print and log the window, its used share and the budget. When a running session's report first reaches a budget, the console SHALL say that no new step will start after this session. `dry-run` given a budget SHALL say whether the budget would end the run now.

#### Scenario: Start line
- **WHEN** a run starts with a seven-day budget of 80 % and the stored reading shows 77 %
- **THEN** the console shows the seven-day budget 80 % with the current 77 %, and the run log records the budget

#### Scenario: End line
- **WHEN** the run ends because the seven-day window is at 81 % with a budget of 80 %
- **THEN** the console and the run log name the seven-day window, 81 % and 80 %

#### Scenario: Dry run with a budget
- **WHEN** `dry-run` is given a seven-day budget of 75 % and the stored reading shows 77 %, not reset
- **THEN** it prints that the budget is reached and the run would end without starting a step

### Requirement: End time of a run
When starting a run (plain, one-shot or goal run) the owner SHALL be able to give an end time in local wall-clock time, either as a time of day (the next such moment: today, or tomorrow if it has passed) or as a full date and time. The end time SHALL apply to that run only and MUST NOT be stored for later runs. An unreadable end time, or a full date and time already in the past, MUST be refused before any session starts.

#### Scenario: Time of day later today
- **WHEN** at 22:10 the owner starts a run with an end time of `07:00`
- **THEN** the run ends at 07:00 the next morning

#### Scenario: Time of day still ahead today
- **WHEN** at 09:00 the owner starts a run with an end time of `17:30`
- **THEN** the run ends at 17:30 the same day

#### Scenario: Full date and time
- **WHEN** the owner starts a run with an end time of `2026-10-31 08:00`
- **THEN** the run ends at 08:00 on 31 October 2026

#### Scenario: Invalid or past end time
- **WHEN** the owner gives an end time of `25:00`, `tomorrow`, or a full date and time that has already passed
- **THEN** the dispatcher exits with a non-zero code and a message naming the option and the accepted forms, and starts no session

#### Scenario: End time not carried over
- **WHEN** a run with an end time has ended and the owner starts a new run without one
- **THEN** the new run has no end time

### Requirement: Ending a run at its end time
Before every new step the dispatcher SHALL compare the current time with the run's end time. When the end time is reached, it MUST NOT start the step and SHALL end the run. Without a strict end time a running session is never stopped by this check; with a strict end time running sessions are stopped as described in *Stopping sessions at a strict end time*. Time the computer sleeps SHALL count towards the end time. When the run also has a maximum duration or other limits, whichever is reached first ends the run.

#### Scenario: End time reached after a session
- **WHEN** a run has an end time of 07:00, a session ends at 07:12 and a work item is waiting
- **THEN** no new session starts and the run ends

#### Scenario: Session running at the end time
- **WHEN** a session is running at the end time and the run has no strict end time
- **THEN** the session runs to its end and the run ends after it

#### Scenario: End time passed while the computer slept
- **WHEN** a run has an end time of 07:00 and the computer sleeps from 02:00 to 08:00
- **THEN** after waking the dispatcher starts no new step and the run ends

#### Scenario: Plain run ends with success
- **WHEN** a run without a goal ends because its end time is reached
- **THEN** the exit code is 0

#### Scenario: Earlier maximum duration wins
- **WHEN** a goal run has a maximum of 2 hours of awake time and an end time 5 hours ahead
- **THEN** the run ends with the maximum duration after 2 hours of awake time

### Requirement: Waits end at the end time
While a run with an end time waits without a session (polling an idle hub, a `PAUSE` file, a usage-limit wait or back-off, or a wait for a handover's result), the wait SHALL NOT go past the end time: the dispatcher SHALL end the run within a minute of the end time.

#### Scenario: Idle hub
- **WHEN** a plain run with an end time of 07:00 polls an idle hub every 2 minutes and the clock reaches 07:00 between two polls
- **THEN** the run ends at about 07:00 without waiting for the next poll

#### Scenario: Usage wait beyond the end time
- **WHEN** a run with an end time of 07:00 waits for a usage window that resets at 09:00
- **THEN** the run ends at about 07:00 and starts no session

### Requirement: Reporting an end time
At the start of a run with an end time the dispatcher SHALL print and log the end time as a local date and time with the time left, and whether it is strict: with a strict end time, when running sessions are asked to wrap up and by when they are stopped; without, that running sessions finish first. When the moment by which sessions are stopped falls on a different calendar day than the end time, it SHALL name its day (`tomorrow`, or the date when that day is not tomorrow); on the same day it SHALL be shown as a clock time only. When the end time ends the run it SHALL print and log that the end time was reached. `dry-run` given an end time SHALL print when the run would end, with the same mode.

#### Scenario: Start line
- **WHEN** at 22:10 a run starts with an end time of `07:00`
- **THEN** the console shows that the run ends at 07:00 the next day, in 8 h 50 min, that running sessions finish first, and the run log records the end time with `strict` false

#### Scenario: Start line of a strict end time
- **WHEN** at 10:02 a run starts with an end time of `12:00`, a strict end time and the default wrap-up grace period of 15 minutes
- **THEN** the console shows `Run ends at 12:00 today, in 118 min (strict: running sessions wrap up at 12:00, stopped by 12:15)` and the run log records the end time with `strict` true

#### Scenario: End line
- **WHEN** the run ends because its end time of 07:00 is reached
- **THEN** the console and the run log say that the end time 07:00 was reached

#### Scenario: Dry run with an end time
- **WHEN** `dry-run` is given an end time of `07:00` at 22:10
- **THEN** it prints that the run would end at 07:00 the next day, in 8 h 50 min, and that running sessions finish first

#### Scenario: Dry run with a strict end time
- **WHEN** `dry-run` is given an end time of `12:00` and the strict option at 10:02
- **THEN** it prints that the run would end at 12:00 today, in 118 min, and that running sessions wrap up at 12:00 and are stopped by 12:15

#### Scenario: Strict grace period passes midnight
- **WHEN** at 22:10 a run starts with an end time of `23:59`, a strict end time and a wrap-up grace period of 15 minutes
- **THEN** the console shows `Run ends at 23:59 today, in 109 min (strict: running sessions wrap up at 23:59, stopped by 00:14 tomorrow)`

#### Scenario: Strict grace period passes midnight on a later date
- **WHEN** on 2026-11-18 a run starts with an end time of 23:59 on 2026-11-19, a strict end time and a wrap-up grace period of 15 minutes
- **THEN** the strict-mode text says that running sessions wrap up at 23:59 and are stopped by `00:14 on 2026-11-20`

### Requirement: Strict end time
The owner SHALL be able to make a run's end time strict, for one run with a command-line option (and to turn a configured default off for one run), or as the default in the `[loop]` configuration. Without either the end time SHALL NOT be strict. The setting SHALL apply to that run only and MUST NOT be stored.

#### Scenario: Option turns strict mode on
- **WHEN** the owner starts `run --until 12:00 --until-strict` with no `until_strict` in the configuration
- **THEN** the run's end time is strict

#### Scenario: Configured default and its override
- **WHEN** the configuration sets `until_strict = true` and the owner starts `run --until 12:00 --no-until-strict`
- **THEN** the run's end time is not strict

### Requirement: Validating the strict end time option
The command-line option given without an end time MUST be refused before any session starts, with a message naming the option and `--until`; the configuration default without an end time SHALL have no effect. A configured value that is not a boolean MUST be refused before any session starts.

#### Scenario: Configured default without an end time
- **WHEN** the configuration sets `until_strict = true` and the owner starts `run` without `--until`
- **THEN** the run starts as without an end time and prints nothing about strict mode

#### Scenario: Option without an end time
- **WHEN** the owner starts `run --until-strict` without `--until`
- **THEN** the dispatcher exits with a non-zero code and a message that `--until-strict` needs `--until`, and starts no session

#### Scenario: Invalid configured value
- **WHEN** the configuration sets `until_strict = "yes"`
- **THEN** the dispatcher refuses the configuration with a message naming `loop.until_strict`, and starts no session

### Requirement: Stopping sessions at a strict end time
With a strict end time, every running session of the run SHALL end by the end time plus the wrap-up grace period. A work session that is not a wrap-up SHALL be stopped at the end time and, with a grace period above 0, resumed at once in the same step with an end-time wrap-up prompt, limited to the grace period, without a limit check or a second wrap-up. Other sessions SHALL be stopped at the end time plus the grace period. The run then ends.

#### Scenario: Strict end time with a work session running
- **WHEN** a run with a strict end time of 12:00 and a grace period of 15 minutes has an apply session running at 12:00
- **THEN** at 12:00 the session is stopped and resumed with the end-time wrap-up prompt, no limit check runs and no extension is given, the wrap-up session is stopped by 12:15 if it still runs, no new session starts and the run ends

#### Scenario: Grace period turned off
- **WHEN** a strict run has `wrap_up_minutes = 0` and a work session runs at the end time
- **THEN** the session is stopped at the end time, without a wrap-up, as `interrupted` with the cause `end_time`

#### Scenario: Parallel sessions at a strict end time
- **WHEN** two work sessions of different teams run at a strict end time
- **THEN** both are stopped at the end time and wrap up, and the run ends after both

### Requirement: No extension after a strict end time
With a strict end time, no limit check SHALL run and no extension SHALL be given after the end time. Without a strict end time limit checks and extensions SHALL work as before.

#### Scenario: Deadline after the end time
- **WHEN** a strict run's end time is 12:00 and a running apply session's limit-check deadline falls at 12:05
- **THEN** no limit check runs for that deadline and the session gets no extension

#### Scenario: Default mode unchanged
- **WHEN** a run with an end time that is not strict has a work session running at the end time whose limit check later finds it progressing
- **THEN** the session is not stopped and gets its extension, as before

### Requirement: End-time wrap-up prompt
The end-time wrap-up prompt SHALL name the end time and the grace period, say the running step was cut off, and ask the session to check `git status`, start no new work and commit what works. For apply it SHALL ask to check off finished tasks, write the open ones in `tasks.md`, and not report the handover done unless the phase is complete.

#### Scenario: Wrap-up prompt at the end time
- **WHEN** an apply session for HO-20261028-vw90 is stopped at a strict end time of 12:00 with the default grace period
- **THEN** the resumed session's prompt names the end time and the 15-minute grace period, asks to check `git status`, start no new work, commit what works, check off finished tasks and write the open ones in `tasks.md`, and not to report the handover done unless the phase is complete

### Requirement: Outcome of a session stopped at a strict end time
A session stopped at a strict end time SHALL be classified `interrupted` with the cause `end_time` and MUST NOT count as an error or as no progress; the item's next session SHALL resume it in its own context with a message that the previous run reached its end time. An end-time wrap-up that completes its phase SHALL keep its normal outcome. Each stop SHALL be logged as `end_time_stop` and shown on the console, each end-time wrap-up logged as `end_time_wrap_up` with its outcome.

#### Scenario: Unfinished work resumed by the next run
- **WHEN** the end-time wrap-up session is stopped at 12:15 without completing its phase
- **THEN** the step's outcome is `interrupted` with the cause `end_time`, not `error`, and the next run's session for that item resumes the same session with a message that the previous run reached its end time

### Requirement: Hint when a session runs past a non-strict end time
When the end time of a run that is not strict passes while a session is running, the dispatcher SHALL print once per run, on the console and so in `console.log`, a line that the end time has passed, the running session finishes, and that `--until-strict` ends on time, and SHALL log it as `end_time_passed`. A run with a strict end time or without an end time SHALL NOT print it.

#### Scenario: Hint printed once
- **WHEN** a run with a non-strict end time of 12:00 has a session running at 12:00, and a second session (its wrap-up) runs after it
- **THEN** the console shows `Note: the end time 12:00 has passed; the running session finishes. To end on time, use --until-strict.` exactly once and the run log has one `end_time_passed` event

#### Scenario: No hint when nothing runs
- **WHEN** a run with a non-strict end time of 12:00 is idle at 12:00
- **THEN** no hint is printed and the run ends at the end time

### Requirement: Wrap-up on demand
While a run is running, the owner SHALL be able to ask it to wrap up now, without an end time fixed at its start. Once the dispatcher sees the request it SHALL start no new step, end a running wait at once, ask every running work session of the run to wrap up, and end the run after the last running session has ended, with exit code 0 (a goal run ends as `stopped`). `STOP`, `PAUSE`, `--until` and `--until-strict` SHALL keep their behaviour.

#### Scenario: Request while idle
- **WHEN** the owner asks a run to wrap up while it waits for work and no session runs
- **THEN** the wait ends, no session starts and the run ends with exit code 0

#### Scenario: Request with two sessions running
- **WHEN** a run with parallel sessions has apply sessions of teams `app` and `backend` running when the owner asks it to wrap up
- **THEN** both sessions are asked to wrap up, no new session starts, and the run ends after both have ended

### Requirement: Requesting a wrap-up on demand
The owner SHALL request the wrap-up with the command `wrap-up` for a configuration, optionally with `--within MIN` (a number above 0), or by creating a `WRAP_UP` file in the run directory (a request without a limit). The command SHALL write that file and say what happens. A request already pending SHALL be kept and the command SHALL say when it was made.

#### Scenario: Command while a run runs
- **WHEN** the owner runs `wrap-up --within 30` while a dispatcher of that configuration runs
- **THEN** a `WRAP_UP` file with the request time and 30 minutes is written, the command prints that running sessions finish their current tool call, save their work and stop, and exits with code 0

#### Scenario: Request already pending
- **WHEN** the owner runs `wrap-up` while an earlier request of 14:05 is pending
- **THEN** the file is left as it is and the command says a wrap-up was already requested at 14:05

#### Scenario: Invalid limit
- **WHEN** the owner runs `wrap-up --within 0`
- **THEN** the command is refused with a non-zero exit code and no file is written

### Requirement: Wrap-up request without a running run
Without a running dispatcher for the configuration the `wrap-up` command MUST NOT write the file and SHALL exit with a non-zero code and a message that no run is running. The run SHALL remove the `WRAP_UP` file when it ends after a wrap-up; a `WRAP_UP` file found when a run starts SHALL be handled as a stop signal left from an earlier run: named with its request time and how to clear it, left in place, and the run ends before its first step.

#### Scenario: Command without a running run
- **WHEN** the owner runs `wrap-up` and no dispatcher of that configuration runs
- **THEN** no file is written and the command exits with a non-zero code and a message that no run is running

#### Scenario: Stale file at start
- **WHEN** a run starts and a `WRAP_UP` file from an earlier run exists
- **THEN** the file is left in place, the start output names it with its request time and how to clear it, and the run ends before its first step with exit code 0

### Requirement: Stop signal used up once obeyed
When a run ends because of a `STOP` file or after a wrap-up on demand requested by a `WRAP_UP` file, the dispatcher SHALL remove that file before the process exits, say so on the console and record it in the run log, so that a stop the owner asked for ends exactly one run. While running sessions still finish, the file SHALL stay in place. When the file cannot be removed, the dispatcher SHALL print a problem line and the run SHALL still end as asked.

#### Scenario: STOP removed after the run ends on it
- **WHEN** the owner creates the `STOP` file while a session runs
- **THEN** the session finishes, no new one starts, the dispatcher removes `STOP`, prints that it found and removed it, logs the `stop` event as consumed and exits with code 0

#### Scenario: STOP with two sessions running is removed after the last one
- **WHEN** the owner creates the `STOP` file while a `app` and a `backend` session run
- **THEN** the file stays until both sessions have finished and been processed, and is removed when the run ends

#### Scenario: Next run after a stop
- **WHEN** a run has ended because of `STOP` and the owner starts the next run
- **THEN** no `STOP` file is present and the next run works as usual

#### Scenario: WRAP_UP removed after the wrap-up
- **WHEN** the owner requests a wrap-up on demand and the run ends after the last session has wrapped up
- **THEN** the `WRAP_UP` file is gone when the process exits

#### Scenario: STOP cannot be removed
- **WHEN** the run ends because of `STOP` and removing the file fails
- **THEN** the console shows a problem line naming the file, the run still ends with code 0, and the next start names the file as left over

### Requirement: Stop signal left from an earlier run
A `STOP` or `WRAP_UP` file present when a run starts MUST NOT be removed by the dispatcher and MUST NOT be obeyed silently. After taking the run lock, the start SHALL name each such file with its local date and time, ask whether it is left from an earlier run, say to delete the file (with its path) to clear it, and log `stop_signal_left`. The run SHALL then end before its first step with exit code 0, leaving the file in place.

#### Scenario: Left-over STOP at start
- **WHEN** a `STOP` file last changed on 2026-11-27 at 22:09 is in the run directory and the owner starts `run`
- **THEN** the start output names `STOP from 2026-11-27 22:09`, asks whether it is left from an earlier run, says to delete the file (with its path) to run, no step starts, the run exits with code 0 and the file is still there

#### Scenario: Left-over WRAP_UP at start
- **WHEN** a `WRAP_UP` file with a request time of 2026-11-27 22:09 is in the run directory and the owner starts `run --once`
- **THEN** the start output names `WRAP_UP from 2026-11-27 22:09` with the same question and how to clear it, no step starts, the run exits with code 0 and the file is still there

#### Scenario: Cleared by deleting the file
- **WHEN** the owner deletes the named file and starts `run` again
- **THEN** the run starts its steps as usual

#### Scenario: Second start against a running run
- **WHEN** a run of the configuration is running with a pending `STOP` file and the owner starts another run of it
- **THEN** the second start is refused as already running, without the left-over line, and the file is left for the running run

### Requirement: Left-over stop signal in dry-run and status
`dry-run` SHALL name a left-over `STOP` or `WRAP_UP` file as a start does, say that a run would not start, and then print its usual output, changing nothing. The `status` command SHALL name such a file found without a running run with its time and say that the next run will not start until the file is deleted, and SHALL show a `STOP` file of a running run as a pending stop.

#### Scenario: Dry run with a left-over signal
- **WHEN** a `STOP` file is in the run directory and the owner runs `dry-run`
- **THEN** the output names the file with its time and how to clear it, says that a run would not start, and then shows the candidates as usual, and the file, the hub, the state and the run log are unchanged

#### Scenario: Status names a left-over signal
- **WHEN** a `STOP` file is in the run directory, no run of that configuration is running, and the owner runs `status`
- **THEN** it names the `STOP` file with its time and says that the next run will not start until the file is deleted

#### Scenario: Status with a pending stop
- **WHEN** a run of the configuration is running and the owner has created the `STOP` file
- **THEN** `status` shows that a stop was requested at its time and that the run ends after the running sessions

### Requirement: Delivering a wrap-up on demand between tool calls
A running work session MUST NOT be stopped by the request while a tool call runs. The request SHALL reach the session in its own context, once per session, right after the tool call it is in has returned, or at the end of its turn instead of the usual "continue" nudge when no tool call comes first. After the delivery the session SHALL be allowed to end its turn without a nudge. Sessions that are not work sessions, and sessions already in a wrap-up, SHALL get no request.

#### Scenario: Request during a long tool call
- **WHEN** the owner asks for the wrap-up while an apply session for HO-20261120-ab12 runs a long test command
- **THEN** the command runs to its end and is not killed, the wrap-up text is added to the session's context right after it, and the session ends its turn without a nudge

#### Scenario: Request while the session writes its answer
- **WHEN** the session makes no further tool call after the request and ends its turn
- **THEN** the wrap-up text is given at the end of the turn instead of the nudge, and the session ends after its wrap-up

### Requirement: Wrap-up on demand text
The delivered text SHALL name the handover and the minutes left, and ask the session to start no new work, to wait for a command it started (also in the background) and use its result, and to commit what works. For apply it SHALL ask to check off finished tasks and write the open ones under `Left for a later run` in `tasks.md`; for other phases to say what is left. It SHALL ask not to report the handover done unless the phase is complete.

#### Scenario: Wrap-up text for apply
- **WHEN** the wrap-up text is delivered to an apply session for HO-20261120-ab12
- **THEN** it names the handover and the minutes left, asks to start no new work, wait for running commands, commit what works, check off finished tasks, write the open ones under `Left for a later run` in `tasks.md` and not report the handover done unless the phase is complete

### Requirement: Safety limits of a wrap-up on demand
After the request no limit check SHALL start and no extension SHALL be given. A session that received the request SHALL be stopped `wrap_up_minutes` after the delivery if it still runs (at once with `wrap_up_minutes = 0`). The inactivity limit and the maximum duration SHALL keep applying.

#### Scenario: Grace after delivery
- **WHEN** a session received the wrap-up text and still runs 15 minutes later with `wrap_up_minutes = 15`
- **THEN** it is stopped with the cause `owner_wrap_up`

#### Scenario: No extension after the request
- **WHEN** an apply session's limit-check deadline falls after the request and the session has not received the text
- **THEN** no limit check runs, and the session is stopped and resumed with the wrap-up prompt

### Requirement: Limit for reaching the sessions
With `--within MIN`, a work session that has not received the request MIN minutes after it SHALL be stopped and resumed in the same step with the wrap-up prompt, limited to `wrap_up_minutes` (only stopped with `wrap_up_minutes = 0`); any other running session SHALL be stopped. A work session that reaches its maximum duration after the request without having received it SHALL be handled the same way.

#### Scenario: Limit for a session not reached
- **WHEN** the owner requested `wrap-up --within 30` and a session's tool call is still running 30 minutes later
- **THEN** the session is stopped and resumed with the wrap-up prompt for at most `wrap_up_minutes`, then the run ends

### Requirement: Outcome of a session wrapped up on demand
A work session ended by a wrap-up on demand SHALL keep its normal outcome when it ended normally with its phase complete, or ended in a usage limit or an owner wait. Otherwise the step SHALL be `interrupted` with the cause `owner_wrap_up`, MUST NOT count as an error or as no progress, and a question from it SHALL NOT be triaged. The item's next session SHALL resume the same session with a message that the owner asked the previous run to wrap up.

#### Scenario: Next run resumes the item
- **WHEN** an apply session wrapped up on demand ended without completing its phase and a new run starts
- **THEN** the step's outcome was `interrupted` with the cause `owner_wrap_up`, and the new run's session for that item resumes the same session with a message that the owner asked the previous run to wrap up

#### Scenario: Phase completed during the wrap-up
- **WHEN** a session asked to wrap up completes its phase and reports the handover done
- **THEN** its outcome stays `finished`

### Requirement: Reporting a wrap-up on demand
The console, and so `console.log`, SHALL show when the request is seen with the sessions asked, each delivery, each session's end with the cause `owner wrap-up`, and the run's end. The run log SHALL get the events `owner_wrap_up_requested`, `owner_wrap_up_delivered`, `owner_wrap_up_stop` (with its reason) and `owner_wrap_up_done`. The `status` command SHALL show a pending wrap-up with its request time and limit.

#### Scenario: Lines and events of a wrap-up
- **WHEN** the owner asks a run with one apply session to wrap up and the session ends after its wrap-up
- **THEN** the console shows the request with that session, the delivery, the session's end with `owner wrap-up` and the run's end, and the run log has `owner_wrap_up_requested`, `owner_wrap_up_delivered` and `owner_wrap_up_done`

#### Scenario: Status while pending
- **WHEN** the owner runs `status` while a requested wrap-up is pending
- **THEN** it shows that a wrap-up was requested at its time, with its limit if any, and that the run ends after the running sessions

### Requirement: Keeping the computer awake
The owner SHALL be able to set, for a run (plain, one-shot or goal run), when the dispatcher keeps the computer from going to sleep on its own: never, for the whole run, until a moment, or every day within a time range. Without the option the configured default SHALL apply; with neither, the dispatcher SHALL keep the computer awake for the whole run. With `off` the dispatcher MUST NOT keep the computer awake. An unreadable value MUST be refused before any session starts. When the run has an end time and the keeping-awake moment is at or after that end time, the dispatcher SHALL keep the computer awake for the whole run, until the run ends, including a session that finishes after the end time; a moment before the end time SHALL keep its meaning.

#### Scenario: Default keeps awake for the whole run
- **WHEN** the owner starts a run without the option and the configuration does not set a default
- **THEN** the computer does not go to sleep on its own while the run lasts, also after the display turns off as the power plan says

#### Scenario: Default does not keep awake
- **WHEN** the configuration sets the default to `off` and the owner starts a run without the option
- **THEN** the dispatcher does not keep the computer awake, and Windows may put it to sleep as its power plan says

#### Scenario: Whole run
- **WHEN** the owner starts a run with keeping awake `on`
- **THEN** the computer does not go to sleep on its own while the run lasts

#### Scenario: Until a moment
- **WHEN** at 14:00 the owner starts a run with keeping awake until `23:00`
- **THEN** the computer is kept awake until 23:00 and may sleep after it, while the run goes on

#### Scenario: Moment forms as for the end time
- **WHEN** the owner gives `07:00` at 22:10, or `2026-11-01 08:00`
- **THEN** keeping awake lasts until 07:00 the next morning, or until 08:00 on 1 November 2026

#### Scenario: Moment equal to the end time
- **WHEN** the owner starts a run with end time `12:00` and keeping awake until `12:00`, and a session started at 11:25 is still running at 12:00
- **THEN** the computer is kept awake until that session finishes and the run ends, and no "Keep awake ended" line is printed at 12:00

#### Scenario: Moment after the end time
- **WHEN** the owner starts a run with end time `12:00` and keeping awake until `13:00`, and the last session finishes at 13:20
- **THEN** the computer is kept awake until the run ends at 13:20

#### Scenario: Moment before the end time
- **WHEN** the owner starts a run with end time `12:00` and keeping awake until `07:00`
- **THEN** the computer is kept awake until 07:00 and may sleep after it, while the run goes on until 12:00

#### Scenario: Option overrides the configured default
- **WHEN** the configuration sets keeping awake to `on` and the owner starts a run with `off`
- **THEN** the dispatcher does not keep the computer awake in that run

#### Scenario: Invalid value
- **WHEN** the owner gives `25:00`, `soon`, `23:00-23:00`, or a full date and time already in the past
- **THEN** the dispatcher exits with a non-zero code and a message naming the option and the accepted forms, and starts no session

### Requirement: Daily time range for keeping awake
With a time range the dispatcher SHALL keep the computer awake only while the local time is within the range, every day of the run, and SHALL start and stop doing so at the range's edges on its own. A range whose end is earlier than its start SHALL cross midnight. The dispatcher cannot wake a sleeping computer: a range that starts while the computer sleeps takes effect after the next wake.

#### Scenario: Day range over two days
- **WHEN** a run with the range `08:00-23:00` starts at 20:00 and lasts until 10:00 the next day
- **THEN** the computer is kept awake from 20:00 to 23:00, may sleep from 23:00 to 08:00, and is kept awake again from 08:00

#### Scenario: Range across midnight
- **WHEN** a run has the range `22:00-02:00` and the clock is 01:30
- **THEN** the computer is kept awake

#### Scenario: Range starts during a sleep
- **WHEN** a run has the range `08:00-23:00` and the computer sleeps from 23:30 to 09:15
- **THEN** keeping awake starts after the wake at 09:15

### Requirement: What keeping awake blocks
Keeping the computer awake SHALL block the sleep that the system starts on its own after a period of no user input, and the standby that turning off the screen starts (by the display timeout or with the project's screen-off script). Sleep the owner asks for, or that the power plan starts on closing the lid or on a low battery, MUST still happen. When the run ends in any way (end of the work, a limit, `STOP`, Ctrl+C, a closed window), keeping awake SHALL end with it.

#### Scenario: Owner puts the computer to sleep
- **WHEN** keeping awake is on and the owner chooses Sleep in the Start menu
- **THEN** the computer sleeps, and the dispatcher handles the sleep as without the option

#### Scenario: Owner turns the screen off for the night
- **WHEN** keeping awake is on and the owner runs the screen-off script on a computer with Modern Standby
- **THEN** the screen goes dark, the computer does not enter standby, the session goes on and no sleep line is printed

#### Scenario: Display timeout
- **WHEN** keeping awake is on and the display turns off after the power plan's display timeout
- **THEN** the computer does not enter standby and no sleep line is printed

#### Scenario: Screen off without keeping awake
- **WHEN** no run keeps the computer awake and the owner runs the screen-off script
- **THEN** the computer may enter standby as its power plan says

#### Scenario: Run ends
- **WHEN** a run with keeping awake `on` ends because its end time was reached
- **THEN** the computer may again sleep as its power plan says

#### Scenario: Window closed
- **WHEN** the owner closes the dispatcher's window while keeping awake is on
- **THEN** the computer is no longer kept awake

### Requirement: Keeping awake not available
On a system where the dispatcher cannot keep the computer awake, a run with keeping awake set by the option or the configuration SHALL print one `!` console line saying the computer is not kept awake, and SHALL otherwise go on as without the option. When keeping awake comes only from the default, such a run SHALL print no such line and SHALL go on as with `off`.

#### Scenario: Not Windows
- **WHEN** a run with keeping awake `on` given by the option or the configuration starts on a system without the Windows power API
- **THEN** the console shows one `!` line that the computer is not kept awake, and the run continues

#### Scenario: Not Windows with the default
- **WHEN** a run without the option, and without a configured default, starts on a system without the Windows power API
- **THEN** the console shows no keep-awake line and no `!` line about it, the run log has no keep-awake record, and the run continues

### Requirement: Reporting keeping awake
When keeping awake is set for a run, the start of the run SHALL print and log the setting with its moment or range, and the goal run's start record SHALL include it; this SHALL hold also when the setting comes from the default without the option or the configuration, and then the start line SHALL say that it is the default and how to let the computer sleep. When a moment at or after the end time is turned into the whole run, the start line and the log record SHALL say so and name the given moment. Each time keeping awake starts or stops during the run, the dispatcher SHALL print one console line with the local time and write a run-log event. `dry-run` SHALL accept the option and print the setting and whether the computer would be kept awake now.

#### Scenario: Start line without the option
- **WHEN** the owner starts a run without the option and the configuration does not set a default
- **THEN** the start shows "Keep awake: whole run (default; --keep-awake off lets the computer sleep)" and the run log has a record of the setting with the mode of the whole run

#### Scenario: Start line until a moment
- **WHEN** at 14:00 the owner starts a run with keeping awake until `23:00`
- **THEN** the start shows "Keep awake: until 23:00 today, in 9 h 00 min" and the run log has a record of the setting

#### Scenario: Start line for a moment covered by the end time
- **WHEN** the owner starts a run with end time `12:00` and keeping awake until `12:00`
- **THEN** the start shows "Keep awake: whole run (until 12:00 given, the run ends at 12:00)" and the run-log record has the mode of the whole run and the given moment

#### Scenario: Stop at the moment
- **WHEN** a run keeps the computer awake until 23:00 and the clock reaches 23:00
- **THEN** the console shows "23:00  Keep awake ended; the computer may sleep." and the run log has an event with the change

#### Scenario: Dry run without the option
- **WHEN** the owner runs `dry-run` without the option and the configuration does not set a default
- **THEN** the output says "Would keep awake: whole run (default; --keep-awake off lets the computer sleep)"

#### Scenario: Dry run with a range
- **WHEN** at 23:30 the owner runs `dry-run` with keeping awake `08:00-23:00`
- **THEN** the output names the range and says the computer would not be kept awake now, until 08:00

#### Scenario: Dry run with a moment covered by the end time
- **WHEN** the owner runs `dry-run` with end time `12:00` and keeping awake until `12:00`
- **THEN** the output says the computer would be kept awake for the whole run, naming the given moment

#### Scenario: Whole run set explicitly
- **WHEN** the owner starts a run with `--keep-awake` or the configuration sets `keep_awake = "on"`
- **THEN** the start shows "Keep awake: whole run" without the default note

#### Scenario: End time alone with the default
- **WHEN** the owner starts a run with end time `12:00`, without the option, and the configuration does not set a default
- **THEN** the start shows "Keep awake: whole run (default; --keep-awake off lets the computer sleep)", and the computer is kept awake until the run ends, including a session that finishes after 12:00

#### Scenario: Not set
- **WHEN** a run starts with keeping awake `off`
- **THEN** the start shows no keep-awake line and the run log has no keep-awake event

### Requirement: Hub command across a sleep
The time limit of a hub command SHALL count awake time only. When the computer sleeps while a hub command runs and the command has not finished at the wake, the dispatcher SHALL wait for it or run it once more, and SHALL NOT treat the sleep as the command's failure.

#### Scenario: Sleep during a hub read after a session
- **WHEN** the dispatcher reads a handover from the hub after a session, the computer sleeps for 5 minutes during the read, and the read finishes after the wake
- **THEN** the result of the read is used as without the sleep, the sleep line is printed, and the run goes on

#### Scenario: Command left hanging by the sleep
- **WHEN** a hub command is still running after the wake and does not finish within its limit counted in awake time, and the same command run once more finishes in time
- **THEN** the dispatcher uses the result of the second run, and no problem line is printed

### Requirement: Hub command that does not answer
A hub command that does not finish within its time limit (counted in awake time, after any repeat for a sleep) SHALL be handled as a failed hub command: the dispatcher prints a problem line naming the command and the limit and goes on as for other hub errors. The run MUST NOT end with a traceback because of it.

#### Scenario: Hub hangs
- **WHEN** `ho show` of a handover does not finish within its limit while the dispatcher checks a session's progress
- **THEN** the console shows a problem line "ho show <ID> failed: no answer within 120 s", the progress check goes on without the hub, and the run continues with its next step

### Requirement: Package and command name
The dispatcher SHALL be installed as the Python package `radark` and started with `python -m radark <command>` or the `radark` console script. Its hook scripts and the sandbox script SHALL be resolved inside the installed `radark` package. Texts the dispatcher writes that name a command (help, escalation hints, error hints, sandbox hints) SHALL name `python -m radark`.

#### Scenario: Starting by the new name
- **WHEN** the owner runs `python -m radark --help` or `radark --help` after installing the release
- **THEN** the dispatcher's help is printed, naming `python -m radark` as the program, and the exit code is 0

#### Scenario: Hooks come from the installed package
- **WHEN** the dispatcher starts a Claude Code session
- **THEN** every hook command it passes to the session points to a script inside the `radark` package's `hooks` directory

#### Scenario: Escalation hint names the new command
- **WHEN** the dispatcher writes an escalation that tells the owner how to clear the item `HO-1`
- **THEN** the hint names `python -m radark clear HO-1`

### Requirement: Deprecated alias harness
For at least one release after the rename, `python -m harness <arguments>` SHALL run the same dispatcher as `python -m radark <arguments>`, with the same standard output and the same exit code; it MAY add one deprecation line to standard error naming `python -m radark`. Importing `harness` or `harness.<module>` SHALL give the same module objects as `radark` and `radark.<module>`.

#### Scenario: Old command, same result
- **WHEN** the owner runs `python -m harness dry-run` and `python -m radark dry-run` with the same configuration
- **THEN** both print the same standard output and end with the same exit code, and the first also prints one deprecation line to standard error

#### Scenario: Old command with a bad argument
- **WHEN** the owner runs `python -m harness` with an unknown command
- **THEN** the exit code is the same as for `python -m radark` with that command

#### Scenario: Old import
- **WHEN** existing code runs `from harness.state import GoalRun`
- **THEN** the import succeeds and `GoalRun` is the same object as `radark.state.GoalRun`

### Requirement: Configuration file name
Without `--config` the dispatcher SHALL read `radark.toml` in the current directory if it exists, else the legacy `harness.toml` there if it exists. If both exist it MUST stop before any hub command and any session with exit code 2 and a message naming both files. An explicit `--config <path>` SHALL be used as given, whatever its name. Configuration keys are unchanged.

#### Scenario: New names only
- **WHEN** the dispatcher is started without `--config` in a directory with `radark.toml` that does not set `run_dir`
- **THEN** it reads `radark.toml`, keeps its run files in `.radark/` next to it and prints no legacy line

#### Scenario: Both configuration files present
- **WHEN** the dispatcher is started without `--config` in a directory with both `radark.toml` and `harness.toml`
- **THEN** it exits with code 2 and a message naming both files, and runs no hub command and starts no session

#### Scenario: Explicit old configuration file
- **WHEN** the dispatcher is started with `--config harness.toml`
- **THEN** it reads that file and prints no legacy line for the configuration file

#### Scenario: No configuration file
- **WHEN** the dispatcher is started without `--config` in a directory with neither file
- **THEN** it exits with code 2 and a message naming `radark.toml`

### Requirement: Run directory name
An explicit `run_dir` in the configuration SHALL always be used as given. Without `run_dir` the run directory SHALL be `.radark/` next to the configuration file, or the legacy `.harness/` there if `.radark/` does not exist and `.harness/` does. If both exist the dispatcher MUST stop with exit code 2 and a message naming both directories.

#### Scenario: Both run directories present
- **WHEN** the configuration does not set `run_dir` and both `.radark/` and `.harness/` exist next to it
- **THEN** the dispatcher exits with code 2 and a message naming both directories, and starts no session

#### Scenario: Explicit old run directory
- **WHEN** the configuration sets `run_dir = ".harness"`
- **THEN** the run directory is `.harness/` next to the configuration file, there is no legacy line for it, and the session prompts are the same as before this change

### Requirement: Legacy names are reported, never migrated
When a fallback picks a legacy name, the start lines of `run` and `once` and the output of `dry-run` and `plan` SHALL contain one line saying so and naming the new name; there SHALL be no such line when the legacy name is set explicitly. The dispatcher MUST NOT move, rename or delete a configuration file or run directory of either name.

#### Scenario: Old names only
- **WHEN** the dispatcher is started without `--config` in a directory with only `harness.toml`, which does not set `run_dir`, and only `.harness/` exists there
- **THEN** it reads `harness.toml`, keeps its run files in `.harness/`, and its start lines contain one legacy line for the file and one for the run directory, each naming the new name

#### Scenario: Nothing is migrated
- **WHEN** the dispatcher runs with the legacy names picked by the fallback
- **THEN** `harness.toml` and `.harness/` are still in place under the same names after it exits

### Requirement: Compatibility of ho
At the start of `run`, `once`, `dry-run` and `plan`, before any other hub command and before any session, the dispatcher SHALL run the configured `ho` with `--version --json` (without `HO_TEAM`, with a time limit) and read its package version and JSON contract version. The supported contract versions SHALL be one constant in the code. The commands that do not use the hub (`escalations`, `clear`, `keep`, `note`) do not run the check.

#### Scenario: Compatible ho
- **WHEN** the owner runs `dry-run` and `ho --version --json` reports version `0.2.0` and contract `1`, which the engine supports
- **THEN** the dry run continues as before

#### Scenario: Local commands skip the check
- **WHEN** the owner runs `escalations` with an incompatible `ho`
- **THEN** the command works as before

### Requirement: Stopping on an incompatible ho
When `ho` cannot be started, exits non-zero or gives no usable version answer (too old to have `--version`), does not answer in time, or reports an unsupported contract, the dispatcher MUST exit with code 2 before any session and without taking the run lock. It SHALL print one message naming the `ho` command, the found versions (or none), the needed contract version(s) and what to install.

#### Scenario: ho missing
- **WHEN** the configured `ho` command cannot be started
- **THEN** the dispatcher exits with code 2, names the `ho` command, says no `ho` was found and which contract it needs, and starts no session

#### Scenario: ho too old
- **WHEN** `ho --version --json` exits with a non-zero code or prints no version answer
- **THEN** the dispatcher exits with code 2, says this `ho` has no `--version` (older than the engine needs), names the needed contract and says to install a matching `radark-handover`, and starts no session

#### Scenario: Unsupported contract
- **WHEN** `ho --version --json` reports version `0.9.0` and contract `2`, and the engine supports only contract `1`
- **THEN** the dispatcher exits with code 2 with a message naming `ho 0.9.0`, contract `2` found, contract `1` needed, and to install a `radark-handover` with contract `1` or a `radark-factory` that supports contract `2`

#### Scenario: Check before the loop
- **WHEN** `run` is started with an incompatible `ho`
- **THEN** no other hub command runs, no run lock is taken, no `dispatcher_start` event is written and no Claude Code session is started

#### Scenario: Plan checks too
- **WHEN** the owner runs `plan` with an `ho` that reports an unsupported contract
- **THEN** it exits with code 2 with the same message and prints no prediction

### Requirement: Reporting the ho version
With a compatible `ho`, the start summary of `run`, `once` and `dry-run` SHALL include one line `ho: <version> (contract <n>)`, right after the Claude Code version.

#### Scenario: Start line
- **WHEN** `ho --version --json` reports version `0.2.0` and contract `1`
- **THEN** the start summary contains the line `ho: 0.2.0 (contract 1)`

### Requirement: Session temp directory
For every session it starts, new or resumed, the dispatcher SHALL create the directory `<run_dir>/tmp/<team>/` if missing, add it to the session's working directories, and set `TEMP`, `TMP` and `TMPDIR` in the session's environment to it. The dispatcher MUST NOT delete files in it. Team repositories are not changed.

#### Scenario: Temp directory of a session
- **WHEN** the dispatcher starts an apply session of `app`
- **THEN** `<run_dir>/tmp/app/` exists, the Claude Code command adds it as a working directory, and the session's `TEMP`, `TMP` and `TMPDIR` name it

#### Scenario: Resumed session
- **WHEN** the dispatcher resumes a session of `backend` with the owner's answer
- **THEN** the resumed session gets `<run_dir>/tmp/backend/` the same way

### Requirement: Discarding working-tree edits
The dispatcher's hooks SHALL allow, in a session's shell tool, a `git restore` (no `--source`) or `git checkout --` whose every path names an existing file inside the session's repository. A form with `.`, a directory, a wildcard, pathspec magic, a path outside the repository or `--source` SHALL be denied with a reason naming the allowed ways: name the files, or re-write each file. Any other command is not decided by this rule.

#### Scenario: Named file is restored
- **WHEN** a session in `app` runs `git restore -- src/cache.py` and `src/cache.py` is a file of the repository
- **THEN** the hook allows the command and no permission denial is recorded

#### Scenario: Whole tree is not restored
- **WHEN** a session runs `git checkout -- .`
- **THEN** the hook denies it and the reason tells the session to name the files (`git restore -- <file>`) or re-write each file

#### Scenario: Path outside the repository
- **WHEN** a session runs `git restore ../backend/src/api.py`
- **THEN** the hook denies it with the same reason

### Requirement: Stopping the session's own processes
The dispatcher's hooks SHALL allow, in a session's shell tool, stopping processes by ID (`Stop-Process -Id`, `taskkill /PID`, `kill <pid>`) when every ID is a process descended from the session's own Claude Code process. Stopping by name or image, or a process outside that tree, SHALL be denied with a reason naming the allowed ways: stop the processes the session started by ID, or run servers as background tasks and stop them with the task tool.

#### Scenario: Own test server is stopped
- **WHEN** a session started a test server as a child process with ID 4242 and runs `Stop-Process -Id 4242`
- **THEN** the hook allows the command

#### Scenario: Stop by name
- **WHEN** a session runs `Stop-Process -Name node`
- **THEN** the hook denies it and the reason tells the session to stop only the processes it started, by ID, or to stop a background task with the task tool

#### Scenario: Foreign process
- **WHEN** a session runs `taskkill /PID 1234 /F` and 1234 is not descended from the session's Claude Code process
- **THEN** the hook denies it with the same reason

### Requirement: Temporary files go to the session temp directory
The dispatcher's hooks SHALL deny a file write or edit tool call, and a shell command, that targets the system temporary directory (the session's original `TEMP` / `TMP`, or `/tmp`), with a reason naming the session temp directory as the place for temporary files. Paths in the session temp directory and in the repository are not decided by this rule. A shell command SHALL NOT be denied for the system temporary directory appearing only inside a heredoc body or in the text of a `-m` / `--message` argument.

#### Scenario: Script written to the system temp directory
- **WHEN** a session writes `check.ps1` to the system temporary directory
- **THEN** the hook denies it and the reason names `<run_dir>/tmp/<team>/` as the place for temporary files

#### Scenario: Script in the session temp directory
- **WHEN** a session writes `check.ps1` to `<run_dir>/tmp/<team>/`
- **THEN** the hook does not deny it

#### Scenario: Temp path only mentioned in text
- **WHEN** a session runs `cat > <run_dir>/tmp/app/note.md <<'EOF'` with a body line "the earlier write to /tmp was denied", or `git commit -m "note: no /tmp scratch files"`
- **THEN** the temp rule does not deny it

#### Scenario: Redirect to the system temp directory still denied
- **WHEN** a session runs `cat > /tmp/note.md <<'EOF'`
- **THEN** the hook denies it with the temp-directory reason

### Requirement: Nothing outward becomes allowed
The hooks' allow decisions SHALL cover only the narrow forms named in "Discarding working-tree edits" and "Stopping the session's own processes". A command that pushes, publishes, tags, deletes outside the session's repository and temp directory, or spends money MUST NOT be allowed by a hook; such commands, and every command the hook rules do not name, stay with the configured permission mode.

#### Scenario: Push stays with the permission mode
- **WHEN** a session runs `git push origin main`
- **THEN** the hooks make no decision and the permission mode decides as before

#### Scenario: Restore combined with another command
- **WHEN** a session runs `git restore -- src/cache.py; git push`
- **THEN** the hooks do not allow it, and the permission mode decides

### Requirement: Denial rule in the system prompt
Every session the dispatcher starts, new or resumed, SHALL carry in its system prompt, after the long-wait rule, the denial rule: when a command is denied, do the same another allowed way (temp files in the session temp directory; discard edits by naming the files or re-writing them; stop only its own processes by ID); if the phase cannot be completed without it, end with one line `BLOCKED: owner — denied: <command>; needed for: <why>; suggestion: <proposal>`.

#### Scenario: Rule names the temp directory
- **WHEN** the dispatcher starts a session of `app`
- **THEN** its system prompt carries the denial rule naming `<run_dir>/tmp/app/` and the `BLOCKED: owner — denied: …` line format

### Requirement: One clear question for a denial
A work session that ends with a permission denial and is escalated (it did not complete its phase, see "Permission denial in a completed phase", and no denial retry applies or the retried session was denied again, see "One retry for a denial with a named allowed way") SHALL produce exactly one escalation handover for the item, in every work phase. Its reason SHALL keep `permission denied: <tool>`; its body SHALL list each denied tool with its shortened command or input, of both sessions after a retry; its question SHALL be the session's last `BLOCKED: owner — …` text when the session gave one, otherwise a question naming the denied commands and, after a retry, saying that one retry was made.

#### Scenario: Denied command with the team's suggestion
- **WHEN** an apply session of `backend` has `Remove-Item C:\cache -Recurse` denied, does not mark its part `done`, and ends with `BLOCKED: owner — denied: Remove-Item C:\cache -Recurse; needed for: a clean benchmark; suggestion: allow it once or run the benchmark without a clean cache`
- **THEN** the owner receives one escalation handover whose body names the denied PowerShell command and whose question is that text

#### Scenario: Denial without a blocked line
- **WHEN** a propose session has one Bash denial, no change is created, and its final message has no `BLOCKED:` line
- **THEN** the owner receives one escalation handover whose question names the denied Bash command and asks how the team should go on

#### Scenario: Several denials in one session
- **WHEN** an apply session has three denials and ends without completing its phase
- **THEN** exactly one escalation handover is sent, listing all three

#### Scenario: Escalation after a retry
- **WHEN** a session with a hook denial was retried once and the retried session ends with another denial
- **THEN** exactly one escalation handover is sent, its body lists the denials of both sessions and its question says one retry was made

### Requirement: One retry for a denial with a named allowed way
A work session that would be escalated only for permission denials (no escalation or question marker, no `BLOCKED: owner` line other than the `denied:` form), each denial made by the dispatcher's hook with a reason naming the allowed way, SHALL be resumed once instead: the message names the denied commands, tells the session to retry the allowed way given by the reasons and carries the work context of an answer resume. No escalation SHALL be sent for that end.

#### Scenario: Retry succeeds
- **WHEN** an apply session of `app` for `HO-1` has `sed -n 1,20p notes.md > /tmp/n.md` denied by the hook with the temp-directory reason and ends without marking its part `done`
- **THEN** the session is resumed once with a message naming the denied command, the session temp directory as the allowed way, `HO-1`, the phase `apply` and the undone tasks; when the resumed session marks its part `done` without a new denial, no escalation handover is sent

#### Scenario: Retried session denied again
- **WHEN** the resumed session again ends with a permission denial and without completing its phase
- **THEN** exactly one escalation handover is sent for the item, listing the denials of both sessions and saying one retry was made, and no further retry is started

#### Scenario: Denial without an allowed way
- **WHEN** a session ends on a denial the permission mode made (no hook decision for that tool call), alone or next to a hook denial
- **THEN** the item is escalated as before, without a retry

#### Scenario: Session asked or blocked on something else
- **WHEN** a session with a hook denial also has an escalation marker, or ends with `BLOCKED: owner — go-ahead for a paid benchmark`
- **THEN** the item is escalated as before, without a retry

#### Scenario: Resume fails
- **WHEN** the session to retry cannot be resumed
- **THEN** the item is escalated once, as without the retry

### Requirement: Visibility and limits of a denial retry
A denial retry SHALL print one console line naming the item and the denied tools and saying the session is resumed once to retry the allowed way, SHALL log `denial_retry` (team, handover, phase, session, denials with their reasons), and the resumed session's end line SHALL carry the step `denial retry`. There SHALL be at most one retry per session end; the resumed session's end SHALL follow the usual outcome rules, including the no-progress count toward `no_progress_limit`.

#### Scenario: Retry shown and logged
- **WHEN** a denial retry starts for `app` `HO-1`
- **THEN** the console shows a line naming `app`, `HO-1` and `Bash` and the one retry, the run log has `denial_retry`, and the resumed session's end line says `denial retry`

#### Scenario: Retry without progress counts
- **WHEN** the resumed session ends without a denial and without progress
- **THEN** the item's no-progress count grows by one, as for any session without progress

### Requirement: Hook decisions matched to denials
The dispatcher's hook SHALL record, for each allow or deny decision, the tool call's ID when the tool call carries one, the tool, the shortened input, the rule and the reason. The dispatcher SHALL match a session's permission denials to these records by tool call ID, or else by tool and shortened input; a denial without a matching hook deny counts as a denial without a named allowed way.

#### Scenario: Denial matched by ID
- **WHEN** the hook denies tool call `toolu_1` with the temp-directory reason and the session result lists a denial of `toolu_1`
- **THEN** that denial counts as made by the hook, with that reason as its allowed way

### Requirement: Team decision notice
When a `technical` or `product` triage verdict carries a non-empty `note_for_owner`, the dispatcher SHALL send the owner one handover from the triage team, expecting an acknowledgement, auto-closing, tagged `team-decision`, referencing no handover, naming the asking team, the item, the question, the decision and the note. It MUST NOT hold or escalate any item; the asking session is resumed as for the verdict. A failed send is logged and shown only.

#### Scenario: Failed notice
- **WHEN** sending the team-decision handover fails
- **THEN** the run log and the console show the failure, and the asking session is still resumed with the verdict

#### Scenario: Product decides and informs the owner
- **WHEN** triage answers `product` with "use the recommended cache option" and a `note_for_owner`
- **THEN** the asking session is resumed with that answer, and the owner's inbox shows a `team-decision` handover from `product` naming the question, the decision and the note, expecting only an acknowledgement

#### Scenario: No note, no notice
- **WHEN** triage answers `technical` with an empty `note_for_owner`
- **THEN** no handover is sent to the owner, as before

### Requirement: Number of parallel sessions
The configuration SHALL set how many sessions may run at once (`[loop] parallel_sessions`, an integer of at least 1, default 1); limit checks and triage consultations do not count. With 1 it SHALL run one session at a time. With more, while a place is free, it SHALL start the next owner-answer resume or candidate (by *Selecting the next work item*) whose repository and handover have no running session. A value below 1 or not an integer MUST be refused at start.

#### Scenario: App and backend at once
- **WHEN** `parallel_sessions` is 2, `app` has an `apply` candidate and `backend` has an unrelated `propose` candidate
- **THEN** both sessions run at the same time

#### Scenario: Start records of sessions started together
- **WHEN** `parallel_sessions` is 2 and the `app` and `backend` sessions are started at the same time
- **THEN** both `session_start` records are written before either session's `session_end`, in either order

#### Scenario: Default keeps one session
- **WHEN** the configuration does not set `parallel_sessions` and two teams have candidates
- **THEN** the dispatcher runs one of them and starts the other only after the first has ended

#### Scenario: Dependent work does not run in parallel
- **WHEN** `app`'s item is held while it waits for `backend`'s result on a handover that references it
- **THEN** only the `backend` session runs, and `app`'s item is selected after the hold ends

#### Scenario: Same handover
- **WHEN** `parallel_sessions` is 2 and one handover addressed to both `app` and `backend` is the only candidate of each team
- **THEN** only one of them runs, and the other starts after it has ended

#### Scenario: Invalid value
- **WHEN** the configuration sets `parallel_sessions = 0` or `parallel_sessions = "two"`
- **THEN** the dispatcher exits with a non-zero code naming the key, and starts no session

### Requirement: Number of parallel sessions in the environment
Every session SHALL get the configured number of parallel sessions in its environment as `HARNESS_PARALLEL_SESSIONS`, also when it is 1.

#### Scenario: Environment of a session
- **WHEN** `parallel_sessions` is 2 and a session of `backend` starts
- **THEN** its environment has `HARNESS_PARALLEL_SESSIONS=2`

### Requirement: Run control with parallel sessions
`PAUSE`, `STOP`, the end time, the usage budget, the usage hold, a usage-limit back-off, the maximum number of sessions and a goal run's limits SHALL stop the dispatcher from starting new sessions, while running sessions finish and are processed as usual (triage, wrap-up, escalation, review hand-off); the run SHALL end only after the last of them. Keeping the computer awake, the usage readings and the usage budget SHALL be shared by all sessions of the run.

#### Scenario: End time with two sessions running
- **WHEN** the end time 12:00 passes while a `app` and a `backend` session run
- **THEN** no new session starts, both sessions finish, and the run ends after the later of them

#### Scenario: Usage limit hit by one session
- **WHEN** one of two running sessions ends with a usage-limit hit
- **THEN** the other session goes on, and no new session starts until the back-off or the known reset is over

#### Scenario: STOP with two sessions running
- **WHEN** the owner creates the `STOP` file while a `app` and a `backend` session run
- **THEN** no new session starts, both sessions finish and are processed, and the dispatcher exits

#### Scenario: Wrap-up of one session
- **WHEN** a `backend` session reaches its last time limit while a `app` session runs
- **THEN** only the `backend` session is stopped and resumed for its wrap-up with its own grace period, and the `app` session goes on

### Requirement: Ctrl+C with parallel sessions
On the first Ctrl+C every running session SHALL finish and be processed and no new one start; on the second every running session and its consultation SHALL be ended with outcome `interrupted` (cause owner).

#### Scenario: Owner finishes everything
- **WHEN** the owner presses Ctrl+C once while two sessions run
- **THEN** both sessions finish and are processed, no new session starts, and the dispatcher exits

#### Scenario: Owner ends everything
- **WHEN** the owner presses Ctrl+C twice while two sessions run
- **THEN** both sessions end with outcome `interrupted` and cause owner, and the dispatcher exits

### Requirement: Whole-hub steps while sessions run
When a place is free, no owner answer or candidate can use it and the product team's repository has no running session, the idle ask and, in a goal run, the goal check MAY run while other sessions run, each when it is due by its own rule. Their prompt SHALL name the work in progress (team, handover, title, phase) and ask to hand over or start only work that does not depend on it and does not touch those handovers or their changes. Work in progress SHALL include every other work already started by the dispatcher until it has been processed, also before its session has begun and between two of its sessions, independent of the order in which the parallel workers run.

#### Scenario: Idle ask next to a long apply
- **WHEN** `app` runs an `apply` session, `parallel_sessions` is 2, the idle ask is due and no other candidate exists
- **THEN** the idle ask runs in the product team's repository, and its prompt names the running `app` handover as work in progress

#### Scenario: Work started but its session not yet begun
- **WHEN** the dispatcher has started `app`'s work, `parallel_sessions` is 2, the idle ask is due, and the idle ask's prompt is built before `app`'s session has begun
- **THEN** the prompt still names the `app` handover as work in progress

#### Scenario: Nothing running
- **WHEN** no session runs and the idle ask is due
- **THEN** its prompt has no work-in-progress section, as before

### Requirement: Goal check while sessions run
In a goal run, a goal check SHALL NOT be repeated while sessions run and the hub has not changed since the last goal check. A goal verdict `complete` or `blocked` SHALL stop new starts and end the run only after the running sessions are processed.

#### Scenario: Goal complete while a session runs
- **WHEN** a goal check returns `complete` while a `backend` session still runs
- **THEN** no new session starts and the goal run ends with status `complete` after the `backend` session is processed

#### Scenario: No repeated goal check while waiting
- **WHEN** in a goal run a goal check found nothing new to start while a `backend` session runs, and the hub has not changed since
- **THEN** no further goal check starts until the hub changes or the `backend` session has been processed

### Requirement: Console with parallel sessions
Every end line SHALL name the team, the phase or step and the handover (or the kind of step without a handover). With more than one session allowed, the start line SHALL show how many sessions run, including the new one, when that is more than one. Lines of different sessions SHALL never be mixed within one line.

#### Scenario: Interleaved end lines
- **WHEN** a `backend` session ends while a `app` session still runs
- **THEN** the end line names `backend` and its handover ID, and the next line from `app` names `app` and its own

#### Scenario: Running count
- **WHEN** `parallel_sessions` is 2 and a `backend` session starts while a `app` session runs
- **THEN** the `backend` start line shows `(2 running)`

### Requirement: Recovery of parallel sessions
The state SHALL keep one record per running session; a single record written by an earlier version SHALL be read as one. When `run` or `once` starts and finds such records left by a dispatcher that is no longer running, it SHALL handle each of them as *Recovery of an interrupted session* says.

#### Scenario: Window closed with two sessions
- **WHEN** the owner closes the dispatcher's window while a `app` and a `backend` session run, and starts `run` again
- **THEN** both sessions are reported and logged as `interrupted`, and each item's next session resumes its own session

#### Scenario: State of an earlier version
- **WHEN** `run` starts with a state that has one running record in the earlier format
- **THEN** that session is recovered as before

### Requirement: A session's processes end with it
When a session ends in any way (normal end, time limit, wrap-up stop, sleep, owner, dispatcher stop), every process it started SHALL end with it, including processes started in the background or detached from their parent; they MUST NOT outlive the session. Processes of another session and of the dispatcher MUST NOT be affected. When this cannot be ensured on the computer, the dispatcher SHALL fall back to ending the session's process tree and log it once.

#### Scenario: Background test run after a time limit
- **WHEN** a session started a full test run in the background, its parent shell exited, and the dispatcher ends the session at the inactivity limit
- **THEN** the test run and its browser and server processes end too, and the resumed session starts with no process of the old one left

#### Scenario: Leftover after a normal end
- **WHEN** a session ends normally while a server it started in the background still runs
- **THEN** the server ends with the session

#### Scenario: The other session is untouched
- **WHEN** a `backend` session is ended while a `app` session runs its tests
- **THEN** the `app` session's processes go on

### Requirement: Parallel note in the work prompt
With more than one session allowed, every work prompt (phase prompt, resume after a time limit or an interruption, resume with the owner's answer) SHALL say that another team may work on the same computer at the same time: stop only processes the session started itself, by their ID; use no fixed shared ports or paths outside the repository and the session temp directory; expect slower runs. With one session allowed the prompts SHALL be as before.

#### Scenario: Parallel note in the prompt
- **WHEN** `parallel_sessions` is 2 and a work session starts
- **THEN** its prompt includes the note about another team on the same computer

#### Scenario: No note with one session
- **WHEN** `parallel_sessions` is 1 and a work session starts
- **THEN** its prompt has no such note

### Requirement: Hub lock required for parallel sessions
With `parallel_sessions` above 1, the start check of `ho` (see *Compatibility of ho*) for `run`, `once` and `dry-run` SHALL also require the installed `ho` to report that it serialises hub writes and `sync` (`"hub-lock"` in the `features` of `ho --version --json`). When it does not, the dispatcher MUST stop as *Stopping on an incompatible ho* says, with a message that names the `ho` version and says to install a radark-handover with the hub lock or to set `parallel_sessions = 1`. Otherwise the check is as before.

#### Scenario: ho without the lock
- **WHEN** `parallel_sessions` is 2 and `ho --version --json` reports a supported contract but no hub lock
- **THEN** `run` exits with code 2 with that message, takes no run lock and starts no session

#### Scenario: ho with the lock
- **WHEN** `parallel_sessions` is 2 and `ho --version --json` reports the hub lock
- **THEN** the run starts as usual

#### Scenario: One session needs no lock
- **WHEN** `parallel_sessions` is 1 and `ho` reports no hub lock
- **THEN** the run starts as before

### Requirement: Dry run with parallel sessions
With more than one session allowed, dry-run SHALL print, after the session it would start, the further sessions it would start at the same time by *Number of parallel sessions*, or that nothing else could start and why. With one session allowed its output SHALL be as before. The plan mode SHALL stay a sequential prediction.

The prompt dry-run prints for the session it would start SHALL be exactly the prompt that session would receive when started now: the phase prompt (or the resume message after a time limit) followed by the parallel note when more than one session is allowed, and by the test-slot note whenever the real prompt would carry it. With one session allowed and no other session running on the computer, the prompt SHALL carry no note, as before. Building the printed prompt MUST NOT change the state.

#### Scenario: Two teams in a dry run
- **WHEN** `parallel_sessions` is 2 and `app` and `backend` have unrelated candidates
- **THEN** dry-run names the `app` session it would start and a line naming the `backend` session it would start in parallel

#### Scenario: Parallel note in the printed prompt
- **WHEN** `parallel_sessions` is 2 and `app` has a candidate HO-20261117-ab12 in phase `propose`
- **THEN** the prompt dry-run prints ends with the parallel note, and it is the same text a real start of that session passes to Claude Code

#### Scenario: One session, no note
- **WHEN** `parallel_sessions` is 1, no other dispatcher's session runs on the computer, and `app` has a candidate
- **THEN** the prompt dry-run prints carries no parallel note and no test-slot note, and equals the prompt a real start passes

#### Scenario: Resume after a time limit
- **WHEN** `parallel_sessions` is 2 and the next candidate resumes a session after its time limit
- **THEN** dry-run prints the resume message followed by the parallel note, the same text the real resume passes

#### Scenario: Dry run leaves the state unchanged
- **WHEN** dry-run prints the prompt of a review candidate whose record holds denials that were not escalated
- **THEN** the state file is unchanged afterwards and a later real review session still gets those denials

### Requirement: Machine directory
The dispatcher SHALL keep everything it shares with other dispatcher instances of the same OS user on one computer in one machine directory: `RADARK_MACHINE_DIR` when set, otherwise `%LOCALAPPDATA%\radark\machine` on Windows and `$XDG_STATE_HOME/radark/machine` (or `~/.local/state/radark/machine`) elsewhere. It SHALL create the directory when missing. A machine directory that cannot be created or written, or that lies inside the run directory or a configured team repository, MUST be refused by `run`, `once` and `dry-run` with exit code 2 and a message naming the directory, before any session starts. Nothing in the machine directory SHALL depend on the hub or the `ho` install, so instances with different hubs share it.

#### Scenario: Override for a sandbox
- **WHEN** `RADARK_MACHINE_DIR` points to a temporary directory and two instances are started with it
- **THEN** both use that directory and nothing is written to the default machine directory

#### Scenario: Machine directory inside a repository
- **WHEN** `RADARK_MACHINE_DIR` points inside the `app` repository
- **THEN** `run` exits with code 2 naming the directory and starts no session

### Requirement: Machine limits
The owner SHALL set the machine limits once, in `machine.toml` in the machine directory: `[machine] sessions` (concurrent work sessions of all instances, default 2) and `test_runs` (concurrent full test runs through the test slot, default 1). A missing file or key SHALL use the default. A value that is not an integer of at least 1 MUST be refused by `run`, `once` and `dry-run` with exit code 2 and a message naming the file and key. A change of the file while instances run SHALL apply at their next slot request; an invalid value read later SHALL keep the last valid limits and be reported once.

#### Scenario: Defaults without a file
- **WHEN** the machine directory has no `machine.toml`
- **THEN** the limits are 2 sessions and 1 test run

#### Scenario: Invalid limit
- **WHEN** `machine.toml` sets `sessions = 0`
- **THEN** `run` exits with code 2 naming `machine.toml` and `sessions`

### Requirement: Shared usage across instances
Every usage reading (window, used share, reset time, status) from a session of any instance SHALL also be written to one machine-wide usage record, under a short OS lock, as soon as it is read from the stream. Every decision on usage — holding new steps near the limit, the run budget check and the reports of `dry-run` and `status` — SHALL use, per window, the newest reading of the machine record and the instance's own stored reading. Run budgets (`--budget-5h`, `--budget-7d`) stay per run and are measured against these readings.

#### Scenario: Other instance's reading holds new starts
- **WHEN** a session of `pipeline-a` reports the five-hour window at 92 % and `pipeline-b` (threshold 90 %) has a work item to start
- **THEN** `pipeline-b` starts no session and waits for the five-hour reset as for its own reading

#### Scenario: Budget against the shared reading
- **WHEN** `pipeline-b` runs with `--budget-5h 70` and a session of `pipeline-a` reports the five-hour window at 72 %
- **THEN** `pipeline-b` ends at its budget as if its own session had reported 72 %

#### Scenario: Single instance
- **WHEN** one instance runs alone
- **THEN** its usage decisions are the same as before, and its readings are also in the machine record

### Requirement: Usage-limit hit holds all instances
When a session of any instance ends with outcome `usage_limit`, the instance SHALL write the hold (the exhausted window's reset time plus the margin, or the back-off end when no reset is known) to the machine usage record. Every instance SHALL start no new step until the latest such hold has passed, and its wait line SHALL say when the hold was seen by another pipeline. Running sessions are not stopped.

#### Scenario: Limit hit in another pipeline
- **WHEN** a session of `pipeline-a` hits the usage limit with the five-hour reset at 15:30 and `pipeline-b` has a candidate
- **THEN** `pipeline-b` starts nothing before 15:30, prints that the limit was hit in another pipeline, and starts after the reset

### Requirement: Machine session limit
Before starting a work session, an owner-answer resume or a whole-hub step (idle ask, goal check), an instance SHALL take a free machine session slot in addition to its own place under `parallel_sessions`, and SHALL hold it until the session or step has been processed. Limit checks and triage consultations do not take a slot. When no slot is free, the instance MUST NOT start the step, fail or count the wait as a stall: it SHALL print one console line naming the reason (for example `machine limit: 2 sessions running in other pipelines`), write a `machine_wait` run-log event, wait (checking at least every 30 seconds and still honouring STOP, PAUSE, `--until` and Ctrl+C) and start when a slot frees, printing one line and writing `machine_wait_end`.

#### Scenario: Second pipeline waits
- **WHEN** the machine limit is 2, `pipeline-a` runs 2 sessions and `pipeline-b` has a candidate
- **THEN** `pipeline-b` prints `machine limit: 2 sessions running in other pipelines`, starts nothing and starts its candidate after one of `pipeline-a`'s sessions has ended

#### Scenario: Limit caps the sum
- **WHEN** the machine limit is 2, `pipeline-a` has `parallel_sessions = 2` and runs 1 session, and `pipeline-b` runs 1 session
- **THEN** `pipeline-a` starts no second session until one of the two ends

#### Scenario: Single instance with defaults
- **WHEN** one instance with `parallel_sessions = 1` runs alone with the default machine limit
- **THEN** it never waits for a machine slot and behaves as before

### Requirement: Machine test-run limit
The dispatcher SHALL provide a command `python -m radark test-slot [--] <command> [args...]` that waits for a free machine test-run slot, runs the command with the slot held, releases the slot when the command ends and exits with the command's exit code. While it waits it SHALL print a line at the start and at least every minute naming how many test runs are in progress. Inside a command run through it (`HARNESS_TEST_SLOT_HELD` set) a nested `test-slot` SHALL run its command at once. Without a machine directory override it SHALL use the default machine directory, so it also works outside a pipeline. Every session SHALL get `RADARK_MACHINE_DIR`, `HARNESS_TEST_SLOT` (the path of a `radark-test-slot` wrapper in the run directory that calls this command with the dispatcher's Python) and that wrapper's directory at the front of `PATH`.

#### Scenario: Second test run waits
- **WHEN** the test-run limit is 1 and a session of `pipeline-a` runs `radark-test-slot python -m pytest`
- **THEN** a `radark-test-slot` call of a session of `pipeline-b` waits, printing that 1 test run is in progress, and runs its command after the first has ended

#### Scenario: Exit code passed through
- **WHEN** the command run through `test-slot` exits with code 1
- **THEN** `test-slot` exits with code 1 and the slot is free

### Requirement: Test-slot note in the work prompt
Work prompts (phase prompts and resumes) SHALL carry a note telling the agent to run a full test suite through `radark-test-slot <command>` and that it may wait for another session's test run, when more than one session can run on the computer at that moment: `parallel_sessions` is above 1 or another instance is running when the session starts. Otherwise the prompt is as before.

#### Scenario: Another pipeline running
- **WHEN** `pipeline-b` with `parallel_sessions = 1` starts a session while `pipeline-a` is running
- **THEN** the prompt carries the test-slot note

#### Scenario: Alone with one session
- **WHEN** one instance with `parallel_sessions = 1` runs alone
- **THEN** the prompt has no test-slot note

### Requirement: One repository, one instance
A team repository (resolved path, compared case-insensitively on Windows) SHALL belong to at most one running instance. `run` and `once` SHALL claim every configured team repository after taking the run lock and before any session; when a repository is already claimed by a running instance, the instance MUST release what it claimed, start no session and exit with code 2 and a message naming the repository and the other instance's configuration path. `dry-run` and `status` SHALL NOT claim repositories and SHALL show such a conflict.

#### Scenario: Shared repository refused
- **WHEN** `pipeline-a` is running with the `app` repository and `pipeline-b`'s configuration also lists it
- **THEN** `pipeline-b run` exits with code 2 naming the `app` repository path and `pipeline-a`'s configuration path

#### Scenario: Dry run shows the conflict
- **WHEN** the owner runs `pipeline-b dry-run` in the same situation
- **THEN** the output names the conflict and the session it would start, and the exit code is as before

#### Scenario: Same path in another spelling
- **WHEN** on Windows `pipeline-b` lists the repository with different letter case or through a relative path
- **THEN** it is refused as the same repository

### Requirement: Machine layer released on crash
Every claim in the machine directory (instance, repository, session slot, test-run slot, usage record update) SHALL be an OS file lock held by the claiming process, so the OS releases it when the process ends in any way. A record next to a lock (PID, process start time, configuration path, sessions running) SHALL be treated as stale when its lock is free, ignored for every decision and may be removed by any instance or by `status`. A killed instance MUST never block another one.

#### Scenario: Killed instance
- **WHEN** `pipeline-a` is killed while it runs a session and its instance record is left behind
- **THEN** `pipeline-b` can claim `pipeline-a`'s repositories and slots at once, and `status` does not list `pipeline-a`

### Requirement: Keeping awake with several instances
Each instance SHALL keep its own keep-awake request as before; the dispatcher SHALL rely on Windows combining the requests of all processes, so the computer stays awake while any instance wants it awake, and one instance ending or leaving its keep-awake range does not end another instance's request. Each instance's sleep watch and wake grace SHALL work as before with other instances running.

#### Scenario: One instance ends
- **WHEN** `pipeline-a` and `pipeline-b` both keep the computer awake and `pipeline-a` ends
- **THEN** the computer stays awake while `pipeline-b` runs

### Requirement: Machine status
The dispatcher SHALL provide a read-only command `status` that is not blocked by the run lock or by other instances and prints: the machine directory, the machine limits (or the error in `machine.toml`), every other running instance (configuration path, PID, start time, sessions running), the session and test-run slots in use, the shared usage reading per window, and the repository conflicts of the given configuration. `run` and `once` SHALL print at start one line with the machine limits and one line per other running instance; `dry-run` SHALL print the same lines and whether a machine slot is free for the session it would start. Another instance's details MUST be limited to its configuration path, PID, start time and number of running sessions.

#### Scenario: Status with another instance
- **WHEN** `pipeline-a` runs one session and the owner runs `pipeline-b status`
- **THEN** the output lists `pipeline-a`'s configuration path with 1 session running, the limits 2 sessions and 1 test run, and the shared usage reading

#### Scenario: Start line
- **WHEN** `pipeline-b run` starts while `pipeline-a` runs
- **THEN** a start line names `pipeline-a`'s configuration path and its running sessions

### Requirement: Workflow profile setting
The dispatcher SHALL run every team through a workflow profile. `[workflow] profile` in the configuration SHALL name the pipeline-wide default profile (default `openspec`), and `profile` in a `[[teams]]` entry SHALL override it for that team. A profile name SHALL be a built-in profile (`openspec`, `plain`) or a user-defined profile found in the profile directory (`[workflow] dir`, relative to the configuration file, default `workflows`). An unknown profile name, a profile directory named in the configuration that does not exist, or a profile whose files are invalid (a missing prompt template, a template variable that is not documented, an invalid `profile.toml`) MUST be refused by `run`, `once` and `dry-run` with exit code 2 and a message naming the team, the profile and the problem, before any session starts.

#### Scenario: No workflow setting
- **WHEN** the configuration has no `[workflow]` section and no team sets `profile`
- **THEN** every team runs on the `openspec` profile

#### Scenario: Per-team override
- **WHEN** `[workflow] profile = "openspec"` and the `[[teams]]` entry of `backend` sets `profile = "plain"`
- **THEN** `backend` runs on `plain` and every other team on `openspec`

#### Scenario: Unknown profile
- **WHEN** the `[[teams]]` entry of `app` sets `profile = "kanban"` and no profile `kanban` exists in the profile directory
- **THEN** `run` and `dry-run` exit with code 2 with a message naming `app`, `kanban` and the built-in and found profile names, and no session starts

### Requirement: Profile shown at start
`dry-run` and the start lines of `run` and `once` SHALL show each team's workflow profile next to the team, and, when a user-defined profile or a prompt override is in use, the profile directory and the overridden prompt files.

#### Scenario: Dry run with two profiles
- **WHEN** `dry-run` runs with `app` on `openspec` and `backend` on `plain`
- **THEN** the team list shows `openspec` for `app` and `plain` for `backend`

### Requirement: Built-in openspec profile
The built-in `openspec` profile SHALL be the behaviour that the other requirements of this specification describe in terms of OpenSpec (phases propose → apply → review → archive, the propose, apply, archive and act prompts, the `CHANGE:` line, the change recorded for a handover, progress by checked tasks and by commits outside the change's directory, archive done when the change's directory is gone). For a team on `openspec` every prompt the dispatcher sends SHALL be identical to the prompt sent before workflow profiles existed, and every check SHALL give the same result.

#### Scenario: Existing pipeline unchanged
- **WHEN** a configuration without any workflow setting runs a new handover of `app` through propose, apply, review and archive
- **THEN** the sessions, their prompts, the recorded change, the progress decisions and the console lines are the same as before this change

### Requirement: Built-in plain profile
The built-in `plain` profile SHALL run a technical team's handover without a spec-driven process: its only work phase is apply (shown as `apply`), started directly for a new handover; the prompt asks the team to read and acknowledge the handover, do the task, test it, commit locally and report with `ho done`; it names no change, no `tasks.md` and no OpenSpec workflow. There is no propose and no archive session. A session SHALL count as progress when the team's repository has new commits since the item's work began or the team acted on the handover in the hub (or sent a new handover); commits are not filtered by any folder. The team's part SHALL be done when it reaches `done` in the hub; after the author closes the handover the dispatcher SHALL finish the item without a session and log it. A handover returned to the team SHALL get an apply session in the same profile with the return comment. The no-progress limit, the stall escalation, the one-session-per-return rule, time limits, wrap-up, owner answers and parallel sessions SHALL work as for `openspec`.

#### Scenario: New handover on plain
- **WHEN** `backend` runs on `plain` and has a new `action_required` handover `HO-20261114-ab12`
- **THEN** the dispatcher starts an apply session whose prompt asks to read and acknowledge `HO-20261114-ab12`, do and test the task, commit locally and report with `ho done`, and no propose session runs

#### Scenario: Progress by commits
- **WHEN** a `plain` apply session ends without `ho done` but with a new commit in the `backend` repository
- **THEN** the session counts as progress and the no-progress counter is reset

#### Scenario: No progress on plain
- **WHEN** two consecutive `plain` apply sessions for the same handover end with no commit and no hub activity of the team
- **THEN** the item is marked stalled and escalated to the owner

#### Scenario: Closed without archive
- **WHEN** `backend` on `plain` reported `done` and the author closed the handover
- **THEN** no archive session starts; the item is finished and the console and the run log say it was closed without an archive phase

#### Scenario: Return on plain
- **WHEN** the author returns a `plain` handover to `backend` with a comment
- **THEN** the next session of `backend` for it is an apply session in the `plain` profile whose prompt quotes the return comment

### Requirement: Phase prompts from template files
Every profile SHALL take its phase prompts from template files: `propose`, `apply`, `apply-returned`, `review`, `archive`, `act`, the apply wrap-up text and the standing rule. The built-in profiles SHALL ship their templates in the installed package. Templates SHALL use `$name` variables; the dispatcher SHALL substitute the documented variables (at least the handover ID, its title, the phase, the team, the expected action, the item's artefact name and reference, the quoted return comment and the shared rule texts used today by the prompts) and SHALL refuse at start a template that uses an undocumented variable. Parts of a prompt that do not depend on the profile (the review's denial and time-limit notes, the goal or no-goal block, the long-wait and denial rules, the parallel and test-slot notes) SHALL be added by the dispatcher as today.

#### Scenario: Built-in templates render today's prompts
- **WHEN** the propose, apply (new and returned), review, archive, act and wrap-up prompts are rendered for a team on `openspec`
- **THEN** each is identical, character for character, to the prompt the dispatcher produced before this change for the same input

### Requirement: Overriding a profile's prompts
A file `<profile directory>/<profile>/<template>.md` SHALL replace that template of the built-in profile `<profile>` for every team on it; templates not present in the directory SHALL stay the built-in ones.

#### Scenario: Override the apply prompt of plain
- **WHEN** `workflows/plain/apply.md` exists next to the configuration and `backend` runs on `plain`
- **THEN** the apply prompt of `backend` is rendered from that file, and its other prompts are the built-in `plain` ones

### Requirement: User-defined profile
A directory `<profile directory>/<name>/` with a `profile.toml` SHALL define a profile `<name>` that is not a built-in name. `profile.toml` SHALL declare the profile's phases (apply is required; propose and archive are optional), its wording (the noun for its artefact, e.g. `change` or `task`) and optionally `artifact_dir`, a repository-relative path pattern containing `{name}`. The profile SHALL provide a template file for every phase it declares plus `review`, `act` and the standing rule; a missing template MAY be taken from the profile named in `based_on` (a built-in profile). Its checks SHALL be:
- with `artifact_dir`: the propose phase produced its artefact when the session named it with a `CHANGE:` line or a directory matching the pattern cites the handover ID; archive is done when that directory is gone; commits in apply count as progress only when they change a file outside that directory;
- without `artifact_dir`: the `plain` checks (progress by commits or hub activity, done by `ho done`), and a profile without `artifact_dir` MUST NOT declare propose or archive.

#### Scenario: Another spec tool
- **WHEN** `workflows/spec-kit/profile.toml` declares phases propose, apply and archive with `artifact_dir = "specs/{name}"` and `app` runs on `spec-kit`
- **THEN** a new handover of `app` goes to propose with the profile's propose prompt, the recorded artefact is the `specs/<name>` directory that cites the handover, and the archive phase is done when that directory is gone

#### Scenario: Propose without artefact_dir
- **WHEN** a user-defined `profile.toml` declares a propose phase and no `artifact_dir`
- **THEN** `run` exits with code 2 naming the profile and the missing `artifact_dir`

### Requirement: Core loop independent of OpenSpec
Selection, sessions, time limits, wrap-up, escalation, product triage, parallel sessions, predictions and the machine layer SHALL take every phase sequence, artefact check, progress check and archive check from the team's profile. A prediction (`dry-run`) SHALL predict the phases of each team's profile: no propose and no archive step for a team on `plain`.

#### Scenario: Prediction for plain
- **WHEN** `dry-run` predicts a new handover for `backend` on `plain`
- **THEN** the predicted steps are apply, then the author's review, and no propose or archive step

### Requirement: Profile wording in shared texts
The consult prompt, the escalation handover, the wrap-up text and the goal-check prompt SHALL name the item's artefact with the profile's wording (`OpenSpec change` for `openspec`; nothing for `plain`, which has no artefact). The goal-check prompt SHALL name the finished work of the profiles in use; with only `openspec` teams it SHALL be identical to the text before this change.

#### Scenario: Escalation from a plain team
- **WHEN** a session of `backend` on `plain` stops for the owner
- **THEN** the escalation handover names the team, the handover and the phase, and does not mention an OpenSpec change

### Requirement: Documentation of workflow profiles
The README's configuration reference and the team `CLAUDE.md` template SHALL describe the `[workflow]` setting and the per-team `profile`, both built-in profiles, when to choose `plain` (small or routine tasks; a team without a spec-driven process), how to override prompt templates, how to define a profile, and every template variable.

#### Scenario: Template variables documented
- **WHEN** a user writes a prompt override using a variable listed in the README
- **THEN** the dispatcher accepts it at start and substitutes it in the prompt

### Requirement: Public repository holds only invented example data
The repository's tracked files SHALL use only invented example data (neutral team names, invented handover IDs,
neutral item IDs and titles) and MUST NOT contain IDs or titles from a private product hub, owner paths, user names,
or product or company names. Radark-hub IDs cited as a change's provenance MAY stay.

#### Scenario: Change that removes private data does not quote it
- **WHEN** a change removes private data from the repository
- **THEN** its proposal, design, specs, tasks and commit messages describe that data without quoting it

#### Scenario: Grep for known private data finds nothing
- **WHEN** the repository's tracked files are searched (outside `.git`) for the real IDs, item IDs and titles from
  a private hub that a handover names, and for owner paths
- **THEN** the search has no hits

#### Scenario: README examples are invented
- **WHEN** a reader looks at the `dry-run` / goal-plan example and the console example in `radark/README.md`
- **THEN** every handover ID in them is invented and every item text is a neutral task (for example "Add a health
  check endpoint"), not an item of a real product

#### Scenario: Spec scenario and its test agree
- **WHEN** an example ID or title in a spec scenario is replaced with an invented one
- **THEN** the test that checks that scenario uses the same invented ID or title, and the full test suite passes

#### Scenario: Provenance IDs stay
- **WHEN** an archived change of this repository names the radark hub handover it was made for
- **THEN** that ID stays unchanged

### Requirement: Machine-wide pipeline registry
The dispatcher SHALL keep a registry of known pipelines in the machine directory (`pipelines.json`, changed under an OS file lock and written atomically). `run`, `once` and `dry-run` SHALL record, before any session, the resolved configuration path, the pipeline name and the last-seen time, updating an existing entry with the same resolved path (case-insensitive on Windows). The registry SHALL hold configuration paths only, no hub path. `plan`, `status` and the other commands SHALL NOT record.

#### Scenario: Recorded by dry-run
- **WHEN** the owner runs `dry-run` with a configuration that has `name = "alpha"`
- **THEN** the registry has one entry with that configuration's resolved path, name `alpha` and the current time

#### Scenario: Plan does not record
- **WHEN** the owner runs `plan` with a configuration that is not registered
- **THEN** the registry is unchanged

### Requirement: Registered pipeline name and registry errors
The recorded pipeline name SHALL be the configuration's optional top-level `name` key when set, otherwise the name of the run directory's parent folder. A registry that cannot be read or written SHALL be reported with one line and MUST NOT stop the run.

#### Scenario: Name from the folder
- **WHEN** a configuration has no `name` and its run directory is `<dir>/beta/.harness`
- **THEN** the recorded name is `beta`

#### Scenario: Corrupt registry
- **WHEN** `pipelines.json` is not valid JSON and the owner runs `once`
- **THEN** one line reports the registry problem, the session still runs, and the registry is rewritten with this pipeline

### Requirement: Pipeline name setting
The configuration file SHALL accept an optional top-level `name`, a non-empty string naming the pipeline in the registry and in the cockpit. Another value MUST be refused as a configuration error (exit 2) naming the key.

#### Scenario: Empty name
- **WHEN** `radark.toml` sets `name = ""`
- **THEN** `dry-run` exits with code 2 naming `name`

### Requirement: Cockpit port in machine configuration
`machine.toml` SHALL accept an optional `[cockpit] port`, an integer from 1 to 65535, used by the `cockpit` command when no `--port` is given. The key SHALL NOT affect `run`, `once`, `dry-run` or `status`, and an invalid value SHALL be refused only by `cockpit`.

#### Scenario: Invalid cockpit port does not stop a run
- **WHEN** `machine.toml` sets `[cockpit] port = 0` and the owner runs `dry-run`
- **THEN** `dry-run` runs as usual, while `cockpit` exits with code 2 naming `cockpit.port`

### Requirement: Start banner
When the dispatcher starts in run, once or dry-run mode (also `run --once` and `run --dry-run`), it SHALL print a static banner once, on standard output, immediately before the configuration summary that begins the start output. The start output after the banner SHALL be the same lines in the same order as without it. In run and once mode the banner SHALL reach `console.log` like every other console line; dry-run writes no `console.log`, as before.

#### Scenario: Banner at the start of a run
- **WHEN** the owner starts `run` with a valid configuration and a compatible `ho`
- **THEN** standard output begins with the banner, followed by the configuration summary and the same lines in the same order as without the banner

#### Scenario: Banner in dry-run
- **WHEN** the owner runs `dry-run`
- **THEN** its output begins with the banner once, followed by the summary and the dry-run lines as before, and the hub, the state, the run log and `console.log` are unchanged

#### Scenario: Banner in console.log
- **WHEN** the owner starts `once` and the session ends
- **THEN** `console.log` has the header line of this start followed by the banner lines and then the summary, the same text as the window

### Requirement: Form of the start banner
The banner SHALL show the lettering `RA DARK FACTORY` in big block letters, with the space between `RA` and `DARK`, and a drawing of a factory building with chimneys and smoke coming out of them. Every line SHALL consist of printable ASCII characters only (0x20 to 0x7E), be at most 80 characters long and not end with a space; the banner SHALL have at most 25 lines and use no colours and no cursor control.

#### Scenario: Banner renders in any console
- **WHEN** the banner is printed in Windows PowerShell 5.1 with a legacy code page, or `console.log` is read with any editor
- **THEN** it shows the same characters, since every line is printable ASCII of at most 80 characters without trailing spaces

### Requirement: Banner only at a start
The banner SHALL NOT be printed by any other command (`plan`, `status`, `cockpit`, `escalations`, `clear`, `keep`, `note`, `test-slot`), nor when a start ends before the configuration summary (configuration error, incompatible `ho`, machine error). There SHALL be no option to turn it off.

#### Scenario: No banner for other commands
- **WHEN** the owner runs `plan`, `status`, `cockpit` or `escalations`
- **THEN** the output has no banner line

#### Scenario: No banner on a refused start
- **WHEN** the owner starts `run` and the configuration file has an error
- **THEN** only the configuration error is printed, without the banner

### Requirement: Pinned ho matches the supported contract
The engine SHALL keep one table, next to the supported contract constant, mapping each radark-handover release tag it knows to its `ho` JSON contract. A new pin SHALL add its tag to the table; earlier known tags SHALL stay in it. An offline test SHALL read the `radark-handover` pin in `pyproject.toml` and fail when the pin or its tag is missing, the tag is not in the table, or the tag's contract is not supported; the message SHALL name the pin, the tag, the found contract and the supported contracts.

#### Scenario: Current pin is compatible
- **WHEN** `pyproject.toml` pins `radark-handover @ git+...@v0.2.1`, the table maps `v0.2.1` to contract `1`, and the engine supports contract `1`
- **THEN** the pin test passes

#### Scenario: Earlier tag stays known
- **WHEN** the pin moves from `v0.2.0` to `v0.2.1`
- **THEN** the table still maps `v0.2.0` to contract `1`, and a pin naming `v0.2.0` would also pass the test

#### Scenario: Pin to a tag with an unsupported contract
- **WHEN** the pin names a tag the table maps to contract `2` and the engine supports only contract `1`
- **THEN** the pin test fails with a message naming the tag, contract `2` found and contract `1` supported

#### Scenario: Pin to an unknown tag
- **WHEN** the pin names a tag that is not in the table
- **THEN** the pin test fails with a message naming the tag and saying it is not in the table, so the table must be updated together with the pin

#### Scenario: Pin without a tag
- **WHEN** the `radark-handover` dependency has no `@<tag>` or is missing from `pyproject.toml`
- **THEN** the pin test fails with a message saying the release must pin a radark-handover tag

#### Scenario: Offline
- **WHEN** the pin test runs on a machine without network and without an installed `ho`
- **THEN** it gives the same result

### Requirement: Release step for the ho pin
The release steps in the README SHALL say that when the required `ho` contract changes, the `radark-handover` pin in `pyproject.toml`, the tag table and the supported contracts are updated together, and that the full test suite must pass before a release.

#### Scenario: Release step documented
- **WHEN** the owner reads the release steps in the README
- **THEN** they say to bump the `radark-handover` pin, the tag table and the supported contracts together when the required contract changes, and to run the full test suite before a release

### Requirement: Version flag
`radark --version` and `python -m radark --version` SHALL print two lines on standard output, `radark <version>` and `ho: needs contract <n>; <found>`, and exit with code 0. The flag needs no subcommand and MUST NOT read a configuration file, take a lock, run a hub command other than the `ho` version probe, or start a session. `python -m harness --version` SHALL print the same standard output with the same exit code.

#### Scenario: Installed release with a compatible ho
- **WHEN** the owner runs `radark --version` with radark-factory 0.6.0 installed and an `ho` on `PATH` that reports version `0.2.0` and contract `1`
- **THEN** the output is `radark 0.6.0` and `ho: needs contract 1; found ho 0.2.0 (contract 1)`, and the exit code is 0

#### Scenario: No configuration in the current directory
- **WHEN** the owner runs `python -m radark --version` in an empty directory
- **THEN** it prints the two lines and exits with code 0, with no configuration error

#### Scenario: Deprecated alias
- **WHEN** the owner runs `python -m harness --version`
- **THEN** standard output is the same as for `python -m radark --version`, the exit code is 0, and standard error has the one deprecation line

### Requirement: Engine version source
The version on the first line of `--version` SHALL come from the `pyproject.toml` next to the imported package when that file belongs to radark-factory, marked `(source checkout)`; otherwise from the installed `radark-factory` package metadata; otherwise it SHALL be `unknown`.

#### Scenario: Installed release
- **WHEN** no radark-factory `pyproject.toml` is next to the package and the installed metadata says `0.6.0`
- **THEN** the first line is `radark 0.6.0`

#### Scenario: Source checkout
- **WHEN** the imported `radark` package sits in a radark-factory source checkout whose `pyproject.toml` has version `0.6.0`
- **THEN** the first line is `radark 0.6.0 (source checkout)`

### Requirement: The ho line of the version flag
The second line of `--version` SHALL name the supported `ho` JSON contract versions and describe the `ho` on `PATH`, probed once with `--version --json` under a short time limit. A missing, too old, silent or incompatible `ho` SHALL be described on that line and MUST NOT change the exit code 0.

#### Scenario: ho missing
- **WHEN** no `ho` can be found on `PATH`
- **THEN** the second line is `ho: needs contract 1; no ho found on PATH` and the exit code is 0

#### Scenario: Incompatible ho
- **WHEN** the `ho` on `PATH` reports version `0.9.0` and contract `2`, and the engine supports only contract `1`
- **THEN** the second line is `ho: needs contract 1; found ho 0.9.0 (contract 2), not supported` and the exit code is 0

### Requirement: Reporting the Claude Code login state
The start summary of `run`, `once` and `dry-run` (also `run --once` and `run --dry-run`) SHALL append the Claude Code login state to the Claude Code version line, after `; `. A status with `loggedIn` true SHALL give `logged in`; with `loggedIn` false, `` NOT logged in - run `claude` and log in (sessions would fail) ``; any other outcome SHALL give `login state unknown (<reason>)`, the reason saying that the status command is not available, timed out, or gave no readable answer.

#### Scenario: Logged in
- **WHEN** `dry-run` starts and `claude auth status --json` prints `{"loggedIn": true, ...}`
- **THEN** the start summary has the line `Claude Code: <version>; logged in`

#### Scenario: Not logged in
- **WHEN** `run` starts and the status command prints `{"loggedIn": false}` and exits 1
- **THEN** the start summary has `` Claude Code: <version>; NOT logged in - run `claude` and log in (sessions would fail) ``

#### Scenario: Status command missing
- **WHEN** the installed Claude Code rejects `auth status` with an error and a non-zero exit code
- **THEN** the line ends with `` login state unknown (`claude auth status` not available) ``

#### Scenario: Status command hangs
- **WHEN** the status command does not answer within the limit
- **THEN** it is stopped and the line ends with `` login state unknown (`claude auth status` timed out) ``

#### Scenario: Unreadable answer
- **WHEN** the status command exits 0 but its output is not a JSON object with a boolean `loggedIn`
- **THEN** the line ends with `` login state unknown (`claude auth status` gave no readable answer) ``

### Requirement: Login probe
The dispatcher SHALL learn the login state from one read-only probe per start, `claude auth status --json` with the configured `claude` command and a 10-second limit, run in the process environment without `ANTHROPIC_API_KEY` and `ANTHROPIC_AUTH_TOKEN`. The probe starts no session and spends no tokens. The dispatcher MUST NOT probe again during the run, and MUST NOT print, log or store any field of the status output other than the login state.

#### Scenario: One probe per start
- **WHEN** `run` starts and then runs several sessions
- **THEN** `claude auth status` was called exactly once

#### Scenario: Account details stay private
- **WHEN** the status output also has an e-mail address and an organisation name
- **THEN** neither appears in the start summary, `console.log`, the run log or the state

### Requirement: Login state is a warning
The login state SHALL be a warning only: it MUST NOT change any exit code, and `run` and `once` SHALL go on to start sessions when not logged in or when the state is unknown.

#### Scenario: Dry run exit code
- **WHEN** `dry-run` reports `NOT logged in` or `login state unknown (...)`
- **THEN** it exits with the same code as when logged in, and no Claude Code session is started

#### Scenario: Run goes on
- **WHEN** `once` starts with work waiting and the summary says `NOT logged in`
- **THEN** it still starts the session for that work

### Requirement: Example configurations are package data
The example configuration files `radark.toml.example` and `machine.toml.example` SHALL be installed with the `radark` package and read from the installed package, never from a repository path. The repository SHALL keep exactly one copy of each, the packaged one.

#### Scenario: Installed without the repository
- **WHEN** the `radark` package is run from a directory that holds only the package (no repository) and the owner asks for an example file
- **THEN** its content comes from the package's own copy

#### Scenario: One copy in the repository
- **WHEN** a reader follows a documentation link to an example file
- **THEN** the link points to the packaged copy, and no other copy of that file exists in the repository

### Requirement: Example configuration command
`radark example-config` SHALL print the example `radark.toml` unchanged on standard output and exit with code 0; with `--machine` it SHALL print the example `machine.toml` instead; with `--path` it SHALL print the path of the installed example file instead of its content. The command MUST NOT read a configuration file, take a lock, run a hub command or start a session. `python -m harness example-config` SHALL give the same standard output and exit code.

#### Scenario: Printing the example
- **WHEN** the owner runs `radark example-config` in an empty directory
- **THEN** standard output is the content of the packaged `radark.toml.example`, the exit code is 0, and no file is created

#### Scenario: Machine example
- **WHEN** the owner runs `radark example-config --machine`
- **THEN** standard output is the content of the packaged `machine.toml.example`

#### Scenario: Installed path
- **WHEN** the owner runs `radark example-config --machine --path`
- **THEN** standard output is the path of `machine.toml.example` inside the installed `radark` package

### Requirement: Writing an example file
`radark example-config -o FILE` SHALL write the example to `FILE`. When `FILE` already exists it MUST NOT change it and SHALL exit with code 2 and a message naming the file and `--force`, unless `--force` is given, which replaces the file.

#### Scenario: Writing a new file
- **WHEN** the owner runs `radark example-config -o radark.toml` and `radark.toml` does not exist
- **THEN** `radark.toml` is created with the content of the example, and the exit code is 0

#### Scenario: Existing file is not overwritten
- **WHEN** the owner runs `radark example-config -o radark.toml` and `radark.toml` exists
- **THEN** the file is unchanged, the exit code is 2, and the message names `radark.toml` and `--force`

#### Scenario: Replacing on request
- **WHEN** the owner runs `radark example-config -o radark.toml --force` and `radark.toml` exists
- **THEN** the file is replaced by the example, and the exit code is 0

### Requirement: Linking delegated work in work prompts
The apply prompts (new and returned) and the act prompt of every workflow profile SHALL carry one dispatcher-owned sentence: when the team hands work of this handover to another team with `ho new`, it passes `--ref <this handover's ID>` and names the new handover's ID in its acknowledgement or comment on this handover, so the handover is held until that work is finished. Propose, review and archive prompts SHALL NOT carry it. Profile template files are not changed by this sentence.

#### Scenario: Act prompt asks for the reference
- **WHEN** the dispatcher renders the act prompt for `product` on HO-20261201-ab12
- **THEN** the prompt tells the team to pass `--ref HO-20261201-ab12` to `ho new` when it delegates the work and to name the new handover's ID on HO-20261201-ab12

#### Scenario: Not in review
- **WHEN** the dispatcher renders a review or archive prompt
- **THEN** the prompt does not carry the delegation sentence

### Requirement: Unexpected error of a command
An exception that no command handles SHALL NOT end a `radark` command silently: the command SHALL print one line `radark: internal error in <command>: <exception type>: <message>` and the traceback to stderr, and exit with code 1. Errors the commands already report (configuration, `ho`, machine errors, interruption, argument errors) SHALL keep their messages and exit codes.

#### Scenario: Crash of a read-only command
- **WHEN** an unexpected exception occurs while `dry-run` runs
- **THEN** stderr shows `radark: internal error in dry-run:` with the exception type and message, followed by the traceback, and the exit code is 1

#### Scenario: Handled error unchanged
- **WHEN** the configuration file is invalid
- **THEN** the command prints its `Configuration error:` line and exits 2, as before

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
A reviewer team's `action_required` handovers SHALL become its work candidates like any team's: a review request from a team it reviews gets the verdict phase, any other handover addressed to it (for example one expecting a response) gets the act phase. The verdict prompt MUST name the review request, the task, the repository path, the commit range and the instructions file, and MUST tell the agent to read the reviewed repository with read-only commands only, to run a check its instructions allow in a clone inside its own folder or the session temp directory (for a reviewer in `checks` mode: except the commands of its `readonly_allow`, which it may run in the reviewed repository itself, listed in the prompt), to commit nothing in the reviewed repository, not to act on the task's handover, and to answer with `ho respond <request>` whose first non-empty line is `Verdict: accepted` or `Verdict: rejected`, followed by the reasons. The verdict prompt MUST tell the agent to review the work against the task and the rules it had to follow, and MUST quote the reviewer team's focus when one is configured: its `review_focus` text, the content of its `review_focus_file` as read when the prompt is built, or else its workflow profile's `review-focus` template. Apart from the quoted focus, the verdict prompt MUST NOT name a subject of review (such as tests, quality assurance, user interface or security). Reviewer sessions follow the existing session limits, no-progress, stall and escalation rules on the review request.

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

#### Scenario: Prompt of a reviewer in checks mode
- **WHEN** `qa` has `readonly = "checks"` and `readonly_allow = ["python tools/ledger.py --check"]` and an open review request
- **THEN** its verdict prompt lists `python tools/ledger.py --check` as a command it may run in the reviewed repository and still says that any change voids the verdict

#### Scenario: Prompt of a strict reviewer
- **WHEN** `security` sets no read-only mode
- **THEN** its verdict prompt has the same read-only paragraph as before the read-only mode existed

### Requirement: Reviewer verdict
The dispatcher SHALL process an answered, still open review request: the first non-empty line of the reviewer's answer (after spaces and Markdown list, quote or emphasis marks, any case) is `Verdict: accepted` or `Verdict: rejected`. For either verdict it MUST comment the verdict with its round, the reviewer and the reasons on the task's handover in the technical team's name, close the review request and record the verdict in the run log, so the product team and the owner see it on the hub. An answer without a verdict line SHALL be returned to the reviewer once with the format; a second answer without one, or a decline of the request by the reviewer, escalates the review request to the owner and lets nothing through.

#### Scenario: Accepted verdict
- **WHEN** `qa` answers the review request with `Verdict: accepted` and reasons
- **THEN** the task's handover gets a comment with `qa`'s accepted verdict and reasons, and the review request is closed

#### Scenario: Answer without a verdict
- **WHEN** `qa` answers the review request without a verdict line
- **THEN** the dispatcher returns the request to `qa` with the expected format, and the sender's review stays held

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

### Requirement: Read-only reviewer sessions
A reviewer session SHALL run in the reviewer team's own folder and MUST NOT change a repository it reviews. The session's hooks MUST deny a file write or edit outside the reviewer's folder and the session temp directory, and a shell command that works in or names a reviewed repository unless every command of it is a read-only command (reading history, diffs and files, cloning the repository to a place outside it, or copying from it with `cp`, `Copy-Item` or `mkdir` whose every written path lies in the reviewer's folder or the session temp directory) or, for a reviewer in `checks` mode, a command of its `readonly_allow`, with a reason that names the allowed way. A pipeline SHALL be judged command by command, a separator or redirection inside quotes being text; output redirection (Bash `>`, `>>`, `>|`, `1>`, `2>`, `&>`, `&>>`; PowerShell `>`, `>>`, `2>`, `*>`) and `Out-File`, `Set-Content` or `Add-Content` count as a write into the reviewer's own places, and do not deny the command, only when every written path resolves into the reviewer's folder or the session temp directory from every directory the command may run in, and not into a reviewed repository; any other output redirection, a target that cannot be resolved (an unknown variable, a command substitution, a wildcard), `tee` / `Tee-Object`, or a command substitution in the pipeline denies it. Input redirection and heredocs are reading. In the PowerShell tool the read-only commands SHALL also include the reading cmdlets and their aliases (`Get-ChildItem` / `gci` / `ls` / `dir`, `Get-Content` / `gc` / `cat` / `type`, `Select-String` / `sls`, `Test-Path`, `Get-Item`, `Resolve-Path`, `Measure-Object`, `Select-Object`, `Where-Object` / `?`, `ForEach-Object` / `%`, `Sort-Object`, `Group-Object`, `Get-Member`, the `Format-*` cmdlets, `Out-String`, `Out-Host`, `Out-Null`, `ConvertTo-Json`, `ConvertFrom-Json`), a statement that only reads a value (`$x`, `$x.Prop`, `$x[0]`, `$_`, a literal, and comparisons of them), also at the head of a pipeline, and the assignment of a read-only pipeline to a variable (`$x = Get-ChildItem …`), after which the variable's value is not known as a path. A script block (`{ … }`) given to any command SHALL be judged like a line of its own, separators inside it not cutting the outer line: a command is read-only only when every command in its script blocks is read-only and every redirection in them writes into the reviewer's own places. A method call, a grouping `( … )`, a type literal, `&` or `.` invocation, an assignment operator other than a plain `=` of a read-only pipeline, `New-Item` (also a junction or symbolic link), `Remove-Item`, `Move-Item`, `Rename-Item`, `Set-Item`, `Clear-Content`, `Invoke-Expression`, `Start-Process` and any command the guard cannot classify deny a command that touches a reviewed repository, in every read-only mode. Before and after each reviewer session, in every read-only mode, the dispatcher SHALL compare each reviewed repository's branch heads and working-tree status; a difference is a violation: it is logged and reported, the session's verdict does not count, and the review request is escalated to the owner. A reviewer session and a session in a repository it reviews MUST NOT run at the same time, and two reviewer sessions that review the same repository MUST NOT run at the same time, so a violation is always attributed to the session that caused it.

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

#### Scenario: Read-only pipeline of a strict reviewer
- **WHEN** a strict reviewer runs `git status --porcelain | wc -l` or `git diff --name-only HEAD~1 | grep spec` in `app`'s repository
- **THEN** the command is not denied

#### Scenario: Separators inside quotes
- **WHEN** a strict reviewer runs `git show a1 b2 --format="== %h" -- ':/*.test.ts' | grep -E "^-|^==" | grep -v "^---"` in `app`'s repository, or `cd <session temp>/qa/r1 && grep -n "a|b" tests/e2e/package.json; ls ..` in its own clone
- **THEN** the command is not denied

#### Scenario: Copy into the session temp directory
- **WHEN** a strict reviewer runs `mkdir -p <session temp>/r1/node_modules && cp -rL <app>/node_modules/typescript <session temp>/r1/node_modules/`
- **THEN** the command is not denied; `cp` into `app`'s repository, `cp -l` and `cp -s` from it are denied

#### Scenario: Command substitution in the reviewed repository
- **WHEN** a reviewer runs `git show "$(rm -rf src)"` in `app`'s repository
- **THEN** the command is denied

#### Scenario: Heredoc into the session temp directory from the reviewed repository
- **WHEN** a reviewer whose shell is in `app`'s repository runs `F=<session temp>/verdict.md; cat > "$F" <<'EOF2'` followed by the text and `EOF2`
- **THEN** the command is not denied

#### Scenario: Redirect of a read-only command that names the reviewed repository
- **WHEN** a reviewer runs `git -C <app> show a1 -- src/x.py > <session temp>/diff.txt; wc -l <session temp>/diff.txt` from its own folder or from `app`'s repository
- **THEN** the command is not denied

#### Scenario: Redirect into the reviewed repository
- **WHEN** a reviewer whose shell is in `app`'s repository runs `git show a1 > out.txt`, or from any directory `git show a1 > <app>/out.txt`
- **THEN** the command is denied with the reason naming the read-only commands and the clone

#### Scenario: Unresolved redirect target
- **WHEN** a reviewer whose shell is in `app`'s repository runs `git log -1 > "$UNKNOWN/x.txt"` or `git log -1 > $(echo x)`
- **THEN** the command is denied

#### Scenario: PowerShell output cmdlets
- **WHEN** a reviewer whose shell is in `app`'s repository runs `git show a1 | Out-File <session temp>\x.txt`
- **THEN** the command is not denied; `git show a1 | Out-File <app>\x.txt` and `git show a1 | Set-Content x.txt` are denied

#### Scenario: PowerShell listing assigned to a variable
- **WHEN** a strict reviewer runs `$src = Get-ChildItem <app>\node_modules\.pnpm -Directory -Filter "typescript@*" | Select-Object -First 3; $src.FullName; Test-Path <app>\node_modules\typescript` with its shell in `app`'s repository, in its own folder or elsewhere
- **THEN** the command is not denied

#### Scenario: PowerShell reading cmdlets on the reviewed repository
- **WHEN** a strict reviewer runs `Get-Content <app>\src\x.py | Select-String TODO`, `Get-ChildItem <app> -Recurse | Where-Object { $_.Length -gt 0 } | ForEach-Object { $_.FullName } | Sort-Object | Format-Wide`, or `Get-Item <app>\package.json | Format-List`
- **THEN** the command is not denied

#### Scenario: Writing script block denied
- **WHEN** a reviewer runs `Get-ChildItem <app> | ForEach-Object { Set-Content $_.FullName x }` or `Get-ChildItem <app> | Where-Object { Remove-Item $_ }`
- **THEN** the command is denied with the reason naming the read-only commands and the clone

#### Scenario: PowerShell writers denied
- **WHEN** a reviewer runs `New-Item <app>\x.txt`, `Remove-Item <app>\x.txt`, `Move-Item <app>\x.txt <session temp>\x.txt`, `Copy-Item <session temp>\x.txt <app>\x.txt`, `Set-Content <app>\x.txt y` or `New-Item -ItemType Junction -Path <session temp>\l -Value <app>`
- **THEN** the command is denied

#### Scenario: Write to a variable holding a pipeline result
- **WHEN** a reviewer whose shell is in `app`'s repository runs `$f = Get-ChildItem . -Filter *.md | Select-Object -First 1; Set-Content $f x`
- **THEN** the command is denied

### Requirement: Reporting and predicting the review step
`check`, the start summary, `dry-run`, `status` and plan mode SHALL show reviewer teams and the teams they review; the start summary and `dry-run` SHALL show, per reviewed team, every reviewer with the source of its focus (the focus file's path, inline text, the profile template, or no focus), its rounds limit and its read-only mode (`strict`, or `checks` with the number of allowed commands); `check` SHALL show the same. A task held by the review gate SHALL be shown as waiting for the reviewers' verdicts with, for every reviewer that has not accepted, the reviewer, the review request and its state. A prediction SHALL treat a reviewed team's `done` as starting a review request for each of its reviewers, assume each reviewer's verdict step accepts, and only then predict the sender's review.

#### Scenario: Plan with a reviewer
- **WHEN** plan mode predicts the steps of a task that `app`, reviewed by `qa`, will finish
- **THEN** the predicted steps are `app` apply, `qa` verdict (assumed accepted), then `product` review

#### Scenario: Plan with two reviewers
- **WHEN** plan mode predicts the steps of a task that `app`, reviewed by `qa` and `security`, will finish
- **THEN** the predicted steps are `app` apply, `qa` verdict and `security` verdict (both assumed accepted), then `product` review

#### Scenario: Two reviewers with different read-only modes
- **WHEN** `qa` (focus file `qa-focus.md`, `readonly = "checks"` with two allowed commands) and `security` (inline focus, no read-only mode) review `app`
- **THEN** the start summary and `dry-run` show `Review: app -> qa (focus: qa-focus.md, up to 3 rounds, readonly: checks, 2 allowed), security (focus: inline, up to 3 rounds, readonly: strict)`

### Requirement: Pipeline without a reviewer unchanged
A configuration without a reviewer team, or a technical team that no reviewer reviews, SHALL behave exactly as before this requirement: no review request, no review gate and no read-only rule in its sessions.

#### Scenario: No reviewer configured
- **WHEN** the configuration has only `product` and `app`
- **THEN** `app`'s `done` leads straight to `product`'s review, as before

### Requirement: Read-only mode per reviewer
A `[[teams]]` entry of kind `reviewer` MAY set `readonly`, `"strict"` (the default) or `"checks"`, and with `"checks"` MUST set `readonly_allow`, a non-empty list of command prefixes that the reviewer may also run in a repository it reviews. A reviewer without `readonly` SHALL be strict and behave exactly as before this requirement. The dispatcher MUST refuse to start, naming the team and the key, and `check` SHALL report the same problem, when either key is set on a team that is not a reviewer, when `readonly` is neither `"strict"` nor `"checks"`, when `readonly_allow` is set with `"strict"`, when `"checks"` has no non-empty `readonly_allow`, or when an entry is empty or contains a shell operator (`;`, `&`, `|`, `<`, `>`, a backtick, `$(`, a newline). In `checks` mode a command SHALL count as allowed when its words start with all words of an entry, word by word (the program compared by its name without directory, case and `.exe` suffix); a command whose words differ from or only extend a word of the entry is not allowed. The allow list SHALL only add to the read-only commands: output redirection outside the reviewer's folder and the session temp directory, file writes outside them, and every other command in a reviewed repository stay denied; output redirection into the reviewer's own places is judged the same way in both modes. Each reviewer's mode SHALL apply to all of its sessions, independently of other reviewers. A missing or unreadable mode in a session's environment SHALL be treated as strict.

#### Scenario: Default is strict
- **WHEN** `qa` sets no `readonly` and runs `python tools/ledger.py --check` in `app`'s repository
- **THEN** the command is denied with the reason naming the read-only commands and the clone, as before

#### Scenario: Allowed command runs in place
- **WHEN** `qa` has `readonly = "checks"` and `readonly_allow = ["python tools/ledger.py --check"]` and runs `python tools/ledger.py --check --verbose` in `app`'s repository
- **THEN** the command is not denied

#### Scenario: Near miss denied
- **WHEN** the same `qa` runs `python tools/ledger.py --checkall` or `python tools/ledger.py` in `app`'s repository
- **THEN** the command is denied with a reason naming the allowed command

#### Scenario: Writing command denied in checks mode
- **WHEN** the same `qa` runs `git commit -am x` or `python tools/ledger.py --check > out.txt` in `app`'s repository
- **THEN** the command is denied

#### Scenario: Allowed command redirected into the session temp directory
- **WHEN** the same `qa` runs `python tools/ledger.py --check > <session temp>/ledger.txt` in `app`'s repository
- **THEN** the command is not denied, while `python tools/ledger.py > <session temp>/ledger.txt` is still denied

#### Scenario: A change still voids the verdict
- **WHEN** an allowed command of `qa` changes `app`'s working tree during the session
- **THEN** the dispatcher reports a read-only violation and does not process that session's verdict

#### Scenario: Two reviewers with different modes
- **WHEN** `qa` is in `checks` mode with `python tools/ledger.py --check` allowed and `security` is strict, both reviewing `app`
- **THEN** that command is allowed in `qa`'s sessions and denied in `security`'s

#### Scenario: Invalid read-only setting
- **WHEN** `qa` has `readonly = "checks"` without `readonly_allow`, or `app` (kind technical) sets `readonly`
- **THEN** the dispatcher exits with code 2 naming the team and the key, and `check` reports the same

### Requirement: Opening goal check
Every goal run SHALL start with a goal check of the product team before any other step — before owner-answer resumes, work items, reviews, decision turns and archives — even when work is waiting, so that the product team can return `paused` and `goal_work` for the order the goal states before any work starts. When guidance carried from an earlier run is pending, the same single goal check SHALL carry it. The prompt SHALL say that this is the run's first goal check and that the order of work is set before work starts. The `goal_check` event SHALL have `cause: "opening"`. The opening check SHALL count toward the run's sessions and SHALL NOT count toward the `stalled` rule. When it ends without a valid verdict, it SHALL count as `continue` without new work and the run SHALL go on with the goal file's pauses in force; when it is cut by the usage limit or interrupted, it SHALL run again before other work. A goal run without a product team remains refused before any session.

#### Scenario: Goal check before waiting work
- **WHEN** a goal run starts while `app` has an `action_required` item that is not goal work
- **THEN** the first session is a goal check of `product`, and no session of `app` starts before it ends

#### Scenario: Opening check sets the order
- **WHEN** the opening goal check returns `continue` with `paused: ["team app until HO-20261203-cd34 closed"]` and HO-20261203-cd34 is open
- **THEN** no session of `app` for an item that is not goal work starts after the check

#### Scenario: Opening check without a verdict
- **WHEN** the opening goal check ends without a valid verdict and the goal file has `Paused: team app until HO-20261203-cd34 closed`
- **THEN** the run goes on with other work, `app` gets no session for non-goal work while HO-20261203-cd34 is open, and the check does not count toward `stalled`

#### Scenario: Carried guidance in the same check
- **WHEN** a goal run starts on a goal file with guidance the product team has not received
- **THEN** exactly one goal check runs first, and its prompt carries the guidance notice

#### Scenario: Plan shows the opening check
- **WHEN** the owner runs `plan --goal goal.md` before a goal run while work items are waiting
- **THEN** the first step is the goal check of the product team and the plan stops there

### Requirement: Pause lifted by its condition
A pause in a goal run (a goal-file `Paused:` line or an entry of the verdict's `paused` list) MAY end with `until <condition>`, where the condition uses the wait grammar of *Wait conditions* (`<handover ID> closed`, `<handover ID> finished` or `done`, `time <YYYY-MM-DD>T<HH:MM>`, `goal check`). Before each selection the dispatcher SHALL evaluate the condition of every active pause and, when it holds, lift the pause for the rest of the run: the console SHALL show one line `pause lifted: <what> (<condition>)` with the local time and the run log SHALL get a `goal_pause_lifted` event; the items it held SHALL be selected as usual from that step on. A condition that already holds when the pause first appears SHALL lift it at once in the same way. A goal-file pause SHALL start when its line is first seen and stay lifted while its line is unchanged; a verdict pause SHALL start when the goal check that returned it ended and stay lifted until a later valid verdict replaces the list. A `goal check` condition SHALL hold when a goal check session has ended after the pause started. When a hub call needed to decide a condition fails, the pause SHALL be kept for that check. A pause without `until` SHALL keep its meaning: it holds for the whole goal run. Pauses and their state are kept in the goal record; no `ho` change is needed.

#### Scenario: Team pause lifts when the build handover closes
- **WHEN** the goal file has `Paused: team app until HO-20261203-cd34 closed`, HO-20261203-cd34 is `backend`'s open build handover, and `app` has an item HO-20261203-ef56 that is not goal work
- **THEN** no session of `app` for HO-20261203-ef56 starts while HO-20261203-cd34 is open; after HO-20261203-cd34 is closed the console shows `pause lifted: team app (HO-20261203-cd34 closed)` once and HO-20261203-ef56 runs

#### Scenario: Item pause with a time from the goal file
- **WHEN** the goal file has `Paused: HO-20261203-ef56 until time 2026-12-04T09:00`
- **THEN** HO-20261203-ef56 gets no session before 09:00 local time on 2026-12-04, and from then on it is selected as usual

#### Scenario: Item pause from a verdict
- **WHEN** a goal check returns `paused: ["HO-20261203-ef56 until HO-20261203-cd34 finished"]`
- **THEN** HO-20261203-ef56 is paused until every part of HO-20261203-cd34 is finished, then the pause lifts with one console line

#### Scenario: Until the next goal check
- **WHEN** a goal check returns `paused: ["HO-20261203-ef56 until goal check"]`
- **THEN** HO-20261203-ef56 is paused until the next goal check session ends

#### Scenario: Plain pause unchanged
- **WHEN** the goal file has `Paused: HO-20261130-cd34` without `until`
- **THEN** HO-20261130-cd34 stays paused for the whole goal run, as before

#### Scenario: Condition IDs are not paused
- **WHEN** the goal file has `Paused: HO-20261203-ef56 until HO-20261203-cd34 closed`
- **THEN** only HO-20261203-ef56 is paused, and HO-20261203-cd34 is neither paused nor goal work because of that line

### Requirement: Invalid or failed pause condition
A pause condition SHALL be invalid when it does not match the wait grammar, names a short or unknown handover ID, or names a handover the same pause holds; a team pause naming a team that is not configured SHALL be invalid. An item pause or a pause of a configured team with an invalid condition SHALL hold as a pause without `until`; a pause of an unknown team SHALL hold nothing. The dispatcher SHALL print one console line per invalid pause naming its source, the pause text and the reason, write a `goal_pause_invalid` run-log event, and list it with the reason in every goal-check prompt until it is fixed. A pause condition SHALL go wrong when a recipient's part of the awaited handover is declined or the awaited handover is closed with an unfinished part. Such a pause SHALL NOT be lifted: the dispatcher SHALL mark it as gone wrong, print one console line `pause went wrong: <what> (<condition>): <what happened>`, write a `goal_pause_wrong` event, and make the next step a goal check before other work (`cause: "pause_wrong"`), once per pause, whose prompt names the pause and what happened; for a goal-file pause the prompt SHALL say that only the owner can change the line and that the team may report `blocked`. A time or goal-check condition cannot go wrong.

#### Scenario: Bad condition from the goal file
- **WHEN** the goal file has `Paused: HO-20261203-ef56 until app is ready`
- **THEN** the console reports the invalid condition once, HO-20261203-ef56 stays paused without an end, and the next goal-check prompt names the line and the reason

#### Scenario: Unknown team
- **WHEN** the goal file has `Paused: team mobile until HO-20261203-cd34 closed` and no team `mobile` is configured
- **THEN** the console reports the pause as invalid and nothing is held by it

#### Scenario: Awaited handover declined
- **WHEN** the goal file has `Paused: team app until HO-20261203-cd34 closed` and `backend` declines HO-20261203-cd34
- **THEN** the pause is not lifted, the console shows `pause went wrong`, and the next step is a goal check whose prompt names the pause and says only the owner can change the line

#### Scenario: Verdict pause force-closed
- **WHEN** a verdict pause `HO-20261203-ef56 until HO-20261203-cd34 finished` is in force and HO-20261203-cd34 is closed with `--force` while a part is pending
- **THEN** the pause is not lifted and the next step is a goal check that asks the product team for a new `paused` list
