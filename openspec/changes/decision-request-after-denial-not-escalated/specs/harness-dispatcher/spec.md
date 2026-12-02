## ADDED Requirements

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

## MODIFIED Requirements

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
