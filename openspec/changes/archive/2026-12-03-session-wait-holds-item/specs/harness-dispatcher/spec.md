## MODIFIED Requirements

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


## ADDED Requirements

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
