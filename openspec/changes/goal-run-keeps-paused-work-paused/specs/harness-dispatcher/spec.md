## ADDED Requirements

### Requirement: Marking work paused in a goal run
The owner SHALL be able to mark handovers paused for a goal run with a line in the goal file that starts with `Paused:` (optionally after a Markdown list mark), followed by one or more full handover IDs; every ID on such lines is paused, and removing the line removes the pause before the next step. The product team SHALL be able to mark handovers paused, and name handovers as goal work, in its goal-check verdict with the optional lists `paused` and `goal_work` of handover IDs; the latest valid verdict SHALL replace the product team's earlier lists, and a verdict without a list SHALL keep the earlier one. A handover SHALL count as goal work when its ID appears in the goal text outside `Paused:` lines, is in the `goal_work` list or in an element of the latest verdict's `done` or `left` list, or is a handover the product team sent during the run. A paused handover SHALL NOT count as goal work. In a run without a goal file nothing is paused.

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

### Requirement: Paused work gets no session in a goal run
In a goal run the dispatcher SHALL NOT start any session for a paused handover while the goal runs: no new phase session, no review, no archive, no resume after a time limit, an interruption, a wrap-up or a sleep, no denial retry and no resume with an owner answer; an owner answer to it SHALL be kept and delivered by a later run or once the pause is removed. A session of the item already running when the pause appears SHALL NOT be cut, and no further step of the item SHALL follow it. Paused handovers SHALL NOT count as candidates, so a goal check runs when only paused work is left. The goal's own items SHALL run as usual.

#### Scenario: Paused item with a pending timeout resume
- **WHEN** `app` has `HO-20261130-cd34` paused by the goal file, its last apply session was cut by the time limit with progress, and the goal's item `HO-20261201-gh78` of `backend` is a candidate
- **THEN** the dispatcher runs `backend` on `HO-20261201-gh78` and never starts or resumes a session for `HO-20261130-cd34` while the goal runs

#### Scenario: Only paused work left
- **WHEN** the only candidates left are paused
- **THEN** the next step is a goal check of the product team

#### Scenario: Owner answer to a paused item
- **WHEN** the owner answers the escalation of a paused item during the goal run
- **THEN** the escalated session is not resumed while the goal runs, and the answer is delivered by the next run in which the item is not paused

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
When the dispatcher skips an item because it is paused or held as wrapped-up work, the console SHALL show one line with the local time, the team, the handover ID and the reason (`paused by goal`, or `wrapped up by the owner, not goal work`), once per item until it has been runnable again, and the run log SHALL get a `goal_paused_skip` event with the team, the handover, the phase, the reason and the source of the pause. A goal check started because goal work is done SHALL say so on the console and in its `goal_check` event. The plan mode and dry-run SHALL leave paused and held items out of their steps and list them after the steps as paused, with their reason; `status` SHALL show them for a running goal run; the goal record SHALL hold the paused and goal-work lists, and the goal report SHALL list the items that were not run because they were paused.

#### Scenario: Skip line
- **WHEN** a goal run skips `app` `HO-20261130-cd34` because the goal file pauses it
- **THEN** the console shows one line naming `app`, `HO-20261130-cd34` and `paused by goal`, and the run log has one `goal_paused_skip` event, however often the dispatcher selects in the meantime

#### Scenario: Plan shows paused items
- **WHEN** the owner asks for the plan of a goal run in which `HO-20261130-cd34` is paused
- **THEN** no step names `HO-20261130-cd34`, and the plan lists it after the steps as paused by goal

## MODIFIED Requirements

### Requirement: Goal check
In a goal run, whenever no candidate remains, and when goal work is done as described in *Goal work first and a goal check when it is done*, the dispatcher SHALL run one session in the product team instead of the idle ask. The prompt SHALL give the goal text and ask the team to compare it with the hub, the backlog and the results so far, and then either hand over the next piece of work toward the goal through the hub (one backlog item per handover, bundling only strongly linked items with a stated reason) or report that the goal is complete or blocked. The prompt SHALL state that only this run's goal sets the order of work and that goals of earlier runs have ended. The prompt SHALL also explain the `paused` and `goal_work` lists, list the handovers currently paused (by the goal file or the last verdict), named as goal work, or held because the owner wrapped them up, and ask the team to return the complete lists. The session SHALL end with a structured verdict: `complete` (the goal is met), `continue` (work toward the goal was handed over or is still in progress), or `blocked` (what is left cannot proceed without the owner), with a reason, a list of what was done and a list of what is left or blocked, and optionally the lists `paused` and `goal_work` of handover IDs. A missing or malformed verdict SHALL be treated as `continue` without new work.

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
- **WHEN** two consecutive goal checks return `continue` (or no valid verdict) and neither produced a new handover or any other hub activity
- **THEN** the goal run ends with status `stalled`

#### Scenario: Prompt lists paused work
- **WHEN** a goal check starts while the goal file pauses `HO-20261130-cd34` and the last verdict named `HO-20261201-gh78` as goal work
- **THEN** the prompt names both, explains `paused` and `goal_work`, and asks for the complete lists in the verdict

#### Scenario: Verdict without the new lists
- **WHEN** a goal check returns a verdict with status, reason, done and left only
- **THEN** the verdict is valid and the earlier `paused` and `goal_work` lists are kept
