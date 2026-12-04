## MODIFIED Requirements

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

## ADDED Requirements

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
