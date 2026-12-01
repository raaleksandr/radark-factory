## MODIFIED Requirements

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

### Requirement: Reporting paused work
When the dispatcher skips an item because it is paused or held as wrapped-up work, the console SHALL show one line with the local time, the team, the handover ID and the reason (`paused by goal`, or `wrapped up by the owner, not goal work`), once per item until it has been runnable again, and the run log SHALL get a `goal_paused_skip` event with the team, the handover, the phase, the reason and the source of the pause. A goal check started because goal work is done SHALL say so on the console and in its `goal_check` event. The plan mode and dry-run SHALL leave paused and held items out of their steps and list them after the steps as paused, with their team and reason (for an item without a record, its team as for a held item without a record); `status` SHALL show them for a running goal run; the goal record SHALL hold the paused and goal-work lists, and the goal report SHALL list the items that were not run because they were paused.

#### Scenario: Skip line
- **WHEN** a goal run skips `app` `HO-20261130-cd34` because the goal file pauses it
- **THEN** the console shows one line naming `app`, `HO-20261130-cd34` and `paused by goal`, and the run log has one `goal_paused_skip` event, however often the dispatcher selects in the meantime

#### Scenario: Plan shows paused items
- **WHEN** the owner asks for the plan of a goal run in which `HO-20261130-cd34` is paused
- **THEN** no step names `HO-20261130-cd34`, and the plan lists it after the steps as paused by goal

#### Scenario: Paused item without a record
- **WHEN** a goal run's dry-run has `app`'s HO-20261130-cd34 paused by the goal file and no session has run for it yet
- **THEN** the paused list names `app` and HO-20261130-cd34, not `?`, and the command exits 0

## ADDED Requirements

### Requirement: Unexpected error of a command
An exception that no command handles SHALL NOT end a `radark` command silently: the command SHALL print one line `radark: internal error in <command>: <exception type>: <message>` and the traceback to stderr, and exit with code 1. Errors the commands already report (configuration, `ho`, machine errors, interruption, argument errors) SHALL keep their messages and exit codes.

#### Scenario: Crash of a read-only command
- **WHEN** an unexpected exception occurs while `dry-run` runs
- **THEN** stderr shows `radark: internal error in dry-run:` with the exception type and message, followed by the traceback, and the exit code is 1

#### Scenario: Handled error unchanged
- **WHEN** the configuration file is invalid
- **THEN** the command prints its `Configuration error:` line and exits 2, as before
