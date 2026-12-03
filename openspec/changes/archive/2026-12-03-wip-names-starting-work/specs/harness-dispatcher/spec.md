## MODIFIED Requirements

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
