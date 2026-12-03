## ADDED Requirements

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

## MODIFIED Requirements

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
