# Design

Handover: HO-20261201-k3y5 (RB-039). No one is available to ask; every unclear detail below is decided here and
listed under *Assumptions*.

## Context

- `select.candidates()` builds the candidate list (work, review, archive) and already filters escalated, stalled and
  held items; `_timeout_resume()` turns a record's `resume_after_timeout` into a resume of the same session. A
  session ended by a wrap-up on demand leaves `resume_after_timeout` with `reason: "owner_wrap_up"`.
- `Dispatcher.plan()` returns the ordered candidates; `loop_serial()` / `_loop_parallel()` pick one, and in a goal run
  call `goal_check()` only when no candidate is left (and, in parallel, not again while the hub is unchanged,
  `_goal_wait_hub`).
- `goal_refresh()` re-reads the goal file between sessions; `GoalRun` (state.py) is mirrored to `goal.json`;
  `parse_goal_verdict()` validates the verdict against `prompts.GOAL_SCHEMA`; `goal_handovers()` lists the product
  team's handovers sent since the run started.
- `owner_answers()` yields owner answers that resume escalated sessions before new candidates.
- `forecast.simulate()` drives the plan mode from `sel.candidates()`.

## Goals / Non-Goals

Goals: an item marked paused gets no session of any kind while the goal runs; a wrapped-up item is not resumed in a
goal run unless it is goal work; a finished goal ends the run with a goal check; every skip is visible; nothing changes
without a goal.

Non-goals: pausing in a run without a goal; a wildcard "pause everything else"; a hub tag; changing the cockpit page
(it shows runs and history, not the next steps); starting a goal run with a goal check when no goal work is known yet.

## Decisions

### D1 — How "paused" is marked

Two plain-text forms, chosen because the owner and product already write them and neither needs anything new from
`ho`:

- **Owner — a line in the goal file:** a line whose text, after optional Markdown list marks (`-`, `*`) and
  whitespace, starts with `Paused:` (case-insensitive). Every handover ID on such lines is paused. Example:
  `Paused: HO-20261201-ab12, HO-20261130-cd34`. `radark note "Paused: HO-…"` appends one during a run; removing the
  line (editing the file) removes the pause. The file is re-read between sessions (`goal_refresh`), so a change
  takes effect before the next step. A changed goal file already triggers a goal check (guidance pending); that stays.
- **Product — the goal-check verdict:** `GOAL_SCHEMA` gains two optional arrays of strings, `paused` and `goal_work`
  (handover IDs). The latest valid verdict *replaces* product's previous lists; a verdict without the field, or no
  valid verdict, keeps them. The goal-check prompt lists the current paused and goal-work IDs and asks to return the
  complete lists each time.

A hub tag was not chosen: `ho` sets tags only when a handover is created (`ho new --tag`), and the items to pause
already exist.

IDs are matched as the full IDs `ho` prints (pattern `<letters>-<8 digits>-<4+ lowercase letters or digits>`), found
anywhere on the line or in a list element; other text on the line is ignored. Short IDs are not resolved (assumption).

### D2 — Goal work

An item is **goal work** when its handover ID:

1. appears in the goal text outside `Paused:` lines, or
2. is in product's `goal_work` list, or appears in a `done` / `left` element of the latest verdict, or
3. is a handover the product team sent during this run (`goal_handovers()`, already used by the report).

A paused item is never goal work: the pause wins over every other mention (to resume it, remove the pause).
Follow-up handovers between technical teams count only when product names them (rule 2) — the dispatcher does not
follow `refs` (assumption; inbox items do not carry them).

### D3 — Paused items get no session

In a goal run a paused handover is removed from the candidates of every kind (work, review, archive), including
candidates that would resume a session (time limit, interruption, wrap-up, sleep). An owner answer to an escalation
of a paused item is not delivered while the goal runs: the answer stays where it is and is delivered by a later run
or after the pause is removed (assumption: "not resumed" covers every resume; the owner can remove the pause to have
it delivered now). The denial retry happens inside the handling of a session that already ran and is not a new step;
it is skipped too when the item became paused meanwhile (checked at the retry decision).

A session of the item already running when the pause appears is not cut; it ends normally and no further step
follows. Paused items are not candidates, so "no candidate is left" — and with it the goal check — is reached when
only paused work remains.

Implementation sketch: `select.candidates()` gets `skip: dict[str, str] | None` (handover ID → reason); a skipped item
is left out and the reason collected for reporting (D6). `Dispatcher.goal_skips()` computes it once per loop iteration
from the goal state and the records.

### D4 — Wrapped-up items in a goal run

A record whose `resume_after_timeout.reason` is `owner_wrap_up` is treated, in a goal run, like a paused item with
the reason `wrapped up by the owner, not goal work` unless it is goal work (D2). The rule applies whichever run did
the wrap-up (the incident had the wrap-up end one run and the next goal run resume it). In a run without a goal the
resume happens as today. The record is not changed, so a later run without a goal resumes it with the usual wrap-up
message.

### D5 — Goal work first; a goal check when goal work is done

In a goal run the ordered candidates are split stably into goal work and other; goal work comes first (within each
group the usual newest-activity order). The goal run remembers when a goal-work session last ended
(`GoalRun.goal_work_ended`, UTC) and when the last goal check ended (`verdict_at` or a new `checked_at` for a check
without a valid verdict). When no goal-work candidate is selectable and `goal_work_ended` is later than the last
goal check, the next step is a goal check instead of an other candidate. A `complete` or `blocked` verdict ends the
run (existing rule, including "after the running sessions are processed" with parallel sessions); `continue` lets
the other candidates run, until goal work appears again.

Parallel: the same test runs before each start; while goal-work sessions run, other candidates may start as today
(the rule only decides the step after goal work is done). The existing "no repeated goal check while sessions run
and the hub is unchanged" stays.

Without a goal run, nothing of this applies.

### D6 — Visibility

- Console: when an item is first skipped in a run, one line `HH:MM  skip <team> <ID> (<phase>): paused by goal` (or
  `wrapped up by the owner, not goal work`); it is printed again only after the item was runnable in between. Run
  log: `goal_paused_skip` with team, handover, phase, reason and source (`goal file`, `goal check`, `wrap-up`).
- A goal check chosen by D5 prints `    goal work done: goal check before other work` and logs
  `goal_check` with `cause: "goal_work_done"`.
- `goal.json` gains `paused` (ID → source) and `goal_work` (list), for `status` and the cockpit's readers.
- Plan mode: skipped items are not steps; after the steps the plan prints `Paused by goal:` with one line per item
  (team, ID, title, reason). `dry-run` prints the same list.
- `status`: for a running goal run, the paused and held list from `goal.json`.
- The goal report lists `Paused (not run)` items.

### D7 — Goal-check prompt

The prompt gains a short block: what `paused` and `goal_work` mean, that items the goal or the owner names as paused
are not run, the current lists (from the goal file and the last verdict), the items held because the owner wrapped
them up, and the instruction to return complete `paused` and `goal_work` lists in the verdict. Other prompts are
unchanged.

## Risks / Trade-offs

- Extra goal checks after goal work ends cost one product session each; bounded by one per finished goal-work session
  and by the existing stall rule.
- A goal that names no IDs relies on product's handovers and lists to know goal work; documented in the README.
- An owner answer to a paused item waits; the console skip line says why.

## Migration

`goal.json` gains fields; older files without them read as empty lists. A verdict without the new lists is valid as
before.

## Assumptions

- Pause marks: goal-file `Paused:` lines and the verdict's `paused` list; no hub tag (D1).
- Full IDs only; short IDs are not resolved (D1).
- Product's latest verdict replaces its lists; the owner's lines are separate and only the owner removes them (D1).
- A pause wins over a goal-work mention (D2).
- Owner answers to paused items are held, too (D3).
- The wrap-up rule applies to a wrap-up done in any earlier run (D4).
- No goal check at the very start of a goal run when no goal work is known (Non-goals).
