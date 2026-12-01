## MODIFIED Requirements

### Requirement: Selecting the next work item
The dispatcher SHALL query `ho inbox --json` for every configured team (with `HO_TEAM` set to that team and `HO_HUB` to the configured hub) and build one candidate list from: each team's `action_required` items, each team's `to_review` items, the sender's turn for each open decision request (see *Sender's turn for a decision request*), and approved changes waiting to be archived (see *Archive gate*). It SHALL pick the candidate with the most recent hub activity first; ties are broken by the order of teams in the configuration. Items marked escalated or stalled MUST be skipped, and so MUST items held while they wait for a handover's result (see *Waiting for a handover's result*) and a worker's items held while it waits for its sender's decision (see *Worker held while it waits for its sender*). Escalation handovers (those the dispatcher sent to the owner) MUST NOT become candidates for any team. The dispatcher MUST NOT edit the teams' handovers or carry task content between repositories itself; its only hub writes are the escalation handovers described in *Escalation to the owner* and `ho sync`.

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

## ADDED Requirements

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
