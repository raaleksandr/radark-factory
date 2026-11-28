## ADDED Requirements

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

## MODIFIED Requirements

### Requirement: Wrap-up request without a running run
Without a running dispatcher for the configuration the `wrap-up` command MUST NOT write the file and SHALL exit with a non-zero code and a message that no run is running. The run SHALL remove the `WRAP_UP` file when it ends after a wrap-up; a `WRAP_UP` file found when a run starts SHALL be handled as a stop signal left from an earlier run: named with its request time and how to clear it, left in place, and the run ends before its first step.

#### Scenario: Command without a running run
- **WHEN** the owner runs `wrap-up` and no dispatcher of that configuration runs
- **THEN** no file is written and the command exits with a non-zero code and a message that no run is running

#### Scenario: Stale file at start
- **WHEN** a run starts and a `WRAP_UP` file from an earlier run exists
- **THEN** the file is left in place, the start output names it with its request time and how to clear it, and the run ends before its first step with exit code 0
