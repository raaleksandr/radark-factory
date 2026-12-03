## MODIFIED Requirements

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
In a goal-run plan the dispatcher SHALL mark the step after which the session limit (`--max-sessions` or the configured default `[goal] max_sessions`) would end the run, when that step is among the predicted steps: a goal check counts as a session, so with a limit of 1 the plan SHALL print `--max-sessions 1 ends the run here` directly after the opening goal check, and with a larger limit it SHALL print no marker. A plan without a goal file has no session limit: `--max-sessions` without `--goal` SHALL be refused with exit code 2 before any step is predicted, writing nothing. The plan SHALL end with a short list of what it assumes and cannot check: reviews accept the work, no question escalates or goes to triage, no permission is denied, checks pass, sessions send no new handovers, and goal checks hand over unknown work.

#### Scenario: Session limit ends the run at the goal check
- **WHEN** the owner asks for the plan of a goal run with `--max-sessions 1`
- **THEN** the plan shows the opening goal check, then the line `--max-sessions 1 ends the run here`, and writes nothing

#### Scenario: Configured limit of one
- **WHEN** `[goal] max_sessions` is 1 and the owner asks for the plan of a goal run without `--max-sessions`
- **THEN** the plan marks that the run ends after the opening goal check

#### Scenario: Limit beyond the predicted steps
- **WHEN** the owner asks for the plan of a goal run with `--max-sessions 2`
- **THEN** the plan shows the opening goal check and no session-limit line

#### Scenario: Session limit without a goal refused
- **WHEN** the owner runs `plan --max-sessions 2` without `--goal`
- **THEN** the command exits with code 2, says that `--max-sessions` needs `--goal`, and writes nothing

#### Scenario: Assumptions printed
- **WHEN** the plan prints any steps
- **THEN** it ends with the list of assumptions it cannot check
