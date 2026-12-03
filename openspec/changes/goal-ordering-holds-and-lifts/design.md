# Design

Handover: HO-20261203-6ptp (RB-054). The dispatcher runs unattended; every open point of the handover is decided
here and listed under *Assumptions*.

## Context

- Goal-run pauses today (`goal-run-keeps-paused-work-paused`): `select.paused_ids(text)` collects every full ID on
  `Paused:` lines; `GoalRun.product_paused` holds the latest verdict's `paused` list; `Dispatcher.goal_paused` merges
  both (ID → source), `goal_skips` turns them into skips, `goal_skip_notice` prints `skip … paused by goal` once.
  `goal_text_ids` takes goal-work mentions from lines that are not `Paused:` lines.
- The first session of a goal run is a goal check only when carried guidance is pending (`GoalRun.pending`, set by
  `carry_guidance`); the loop then launches `goal_check` before owner answers and candidates.
- RB-053 added `radark/waits.py`: `parse(text)` → `Condition | Invalid`, `Condition.text()` canonical form,
  `evaluate(cond, Context(show, now, goal_check_ended), since)` → `met | unmet | wrong` with detail. It makes no hub
  call. `GoalRun.check_ended` is the UTC end of the last goal-check session.
- A goal run without a product team is refused in `new_goal` (exit 2) before any session.

## Goals / Non-Goals

Goals: the order a goal states holds from the first session; a pause can name when it ends and then lifts by
itself; the owner sees every lift, every invalid condition and every condition that went wrong; plain pauses keep
their meaning.

Non-goals: combined conditions (`and` / `or`); pauses outside a goal run; a `ho` field; per-phase pauses ("no apply
of X", only "no session of X"); a pause that cuts a running session (unchanged: it is not cut).

## Decisions

### D1. Every goal run opens with a goal check

`start_goal` sets a new flag `GoalRun.opening = True`; the loop treats it like `pending` (the existing "goal check
before anything else" branch in both the parallel and the serial loop, and the dry-run / plan first step), so the
first session of every goal run is a goal check of the product team, before owner answers, work items, reviews and
archives, even when work is waiting. When carried guidance is pending too, the same single check carries the
guidance notice (`goal_check` event `cause: "opening"`, plus `guidance_changed` as today). The prompt gains one
sentence: "This is the first goal check of this run: before any work starts, return `paused` / `goal_work` for the
order the goal states."

- The flag is cleared when the check *ran* (any outcome other than `usage_limit` / `interrupted`, which run it again,
  as today).
- No valid verdict: logged as today (`goal_verdict_invalid`), counts as `continue` without new work, and the run goes
  on: the goal file's own pauses (D2) hold by themselves, so the order the owner wrote stays safe even without a
  verdict.
- The opening check does not count toward `stalled` (`empty_continues` is not increased by it): it runs before any
  work could have moved the hub.
- No product team: unchanged — `run --goal` is refused before any session.
- It counts as a session toward `max_sessions` (every session counts, as today).
- `plan --goal` / `run --dry-run --goal` show `goal check` as the first step and stop there (the existing rule: the
  next steps depend on its verdict).

Alternative rejected: running the opening check only when the goal text "looks like" it states an order — no
reliable test without a model; the dispatcher stays deterministic.

### D2. Pause grammar on `Paused:` lines and in verdict entries

One pause per line (goal file) or per string (verdict `paused` list); the line prefix is unchanged
(`select.PAUSED_LINE`: optional `-` / `*` marks, `Paused:`, any case). After the prefix:

```
pause   := target [ "until" condition ]
target  := ids | "team" team-names [ "except goal work" ]
ids     := <full handover ID> { ("," | " ") <full handover ID> }
team-names := <team id> { "," <team id> }
condition := the RB-053 grammar (waits.parse): <ID> closed|finished|done | time <YYYY-MM-DD>[T ]<HH:MM> | goal check
```

- `until` is matched case-insensitively as a whole word; the text after it goes to `waits.parse` unchanged; the
  canonical form `Condition.text()` is shown everywhere.
- IDs after `until` are the condition: they are not paused and are not goal work from that line (`goal_text_ids`
  already skips `Paused:` lines; `paused_ids` stops at `until`).
- Verdict: the `paused` list stays `array of string` (schema unchanged, backward compatible); each string is a
  `pause` as above, without the `Paused:` prefix. A plain ID string means the same as today.
- Team names are the configured team ids; an unknown team makes the pause invalid (D5).
- Parsing is pure and lives in `select.py` (`goal_pauses(text) -> list[Pause]`) next to `paused_ids`; it calls
  `waits.parse` for the condition. `waits.py` is reused unchanged.

### D3. A team pause holds the team's non-goal work

`Paused: team app until HO-… closed` gives `app` no session for any item that is not goal work while the pause is
active: no phase, review, archive, decision turn, resume (time limit, interruption, wrap-up, sleep, owner answer) or
denial retry — exactly the effects of an item pause, applied to every candidate whose team is `app`. Goal work of
`app` still runs (the default; `except goal work` is accepted and means the same, so the owner can make it
explicit). A per-item pause still wins over goal work (unchanged). Sessions of other teams on the same handover are
not affected. The goal check itself, triage consultations and idle asks are not affected (they are product-team
sessions). A session already running is not cut.

Decision: goal work is exempt by default, because a goal that pauses a team almost always means "except what this
goal asks of it"; a team pause that also stopped goal work would block the goal it serves. The owner who wants an
item of the team held as well writes a per-item pause for it.

### D4. Each pause has a `since`, a state and lifts once

The goal record keeps `pauses`: a list of `{key, source, target, until, since, state, detail}`, where `key` is the
canonical pause text (`team app until HO-… closed`, `HO-… until time 2026-12-04T09:00`), `source` `goal file` or
`goal check`, `state` `active | lifted | invalid | wrong`.

- `since`: for a goal-file pause, the UTC time its key was first seen in this run; for a verdict pause, the end of the
  goal check whose verdict holds it (each valid verdict restates the complete list, so its pauses start anew — a
  repeated `until goal check` means "until the next check").
- Before each selection (`goal_refresh` / `goal_skips`), every `active` pause with a condition is evaluated with
  `waits.evaluate(cond, Context(show, now, g.check_ended), since)`; `ho show` of a handover condition is read once
  per iteration (reusing the iteration's `shows` cache); a failing hub call keeps the pause for that check.
- `met` → `state = lifted`, console `HH:MM  pause lifted: <target> (<condition>)`, run-log `goal_pause_lifted`
  (source, target, condition, detail). The items it held are selectable from that step on; their skip notices are
  reset as for an item that became runnable.
- A lifted goal-file pause stays lifted while its line is unchanged; editing the line (other key) makes a new pause;
  deleting the line removes it (as today). A lifted verdict pause stays lifted until the next valid verdict replaces
  the list.
- A condition already true when the pause first appears is lifted at once, with the same one line.
- Pauses are re-derived from the goal text and the last verdict every step; the stored list only carries `since` and
  `state` across steps and across runs on the same goal file (`carry_verdict` copies `pauses` with the other
  product lists; a pause key that is no longer present is dropped).

### D5. Invalid conditions are reported and hold as plain pauses

A pause is invalid when its condition does not parse (`waits.Invalid`), names an unknown handover (`ho show` exit 2),
names a handover it pauses itself, or names an unknown team. Then:

- an item pause with an invalid condition holds as a **plain pause** (the safe side of the order the owner wrote);
- a team pause with an unknown team holds nothing (there is nothing to hold); with a valid team and an invalid
  condition it holds as a plain team pause;
- console once per key: `HH:MM  invalid pause condition (<source>): <line>: <reason>; held without an end until it is
  fixed` (or `ignored` for an unknown team), run-log `goal_pause_invalid`;
- the goal-check prompt lists it under "Invalid pause conditions" with the reason and the syntax.

It never holds silently: it is reported at once and at every goal check, and a goal check that cannot proceed
returns `blocked` / ends `stalled` under the existing rules. Alternative rejected: ignoring the pause (the order would
be broken on a typo).

### D6. A condition that goes wrong goes to the next goal check

`evaluate` returns `wrong` (a declined part of the awaited handover, or a close with an unfinished part). The pause
is **not** lifted (lifting would start work the order forbids) and is marked `state = wrong` with the detail;
console `HH:MM  pause went wrong: <target> (<condition>): <detail>`, run-log `goal_pause_wrong`; the next step is a
goal check (cause `pause_wrong`, before other work, like `goal_work_done`), once per pause. Its prompt names the pause
and what happened: for a verdict pause the product team returns a new `paused` list (drop it, change the condition);
for a goal-file pause the prompt says only the owner can change the line and the team may report `blocked` with the
reason if the order cannot proceed. A `wrong` pause holds as a plain pause until its line or verdict changes.

Decision: no owner escalation per pause (RB-053 escalates an *item*'s wait; a pause belongs to the goal, and the
product team owns the goal's order). The owner still hears of it through the console line, the run log, the goal
report and — if the product team cannot resolve it — a `blocked` end.

### D7. Views, prompt and report

- Skip line and `goal_paused_skip` event: reason `paused by goal until <condition>` (plain: `paused by goal`, as
  today), new field `until`; for a team pause also `pause: "team app"`.
- `goal.json`: `paused` (ID → source) stays for compatibility; new `pauses` list (D4).
- `status` (running goal run), `plan --goal`, `run --dry-run --goal`: under `Paused by goal:` each item with its
  condition, and one line per team pause: `team app (except goal work) until HO-… closed since HH:MM`; lifted,
  invalid and wrong pauses are shown with their state. Read-only: nothing is evaluated into the record.
- `forecast.py`: unchanged. A plan or dry-run of a goal run stops at its first step, the opening goal check (D1), so
  no predicted step could lift a pause; the views list the pauses with their conditions after that step.
- Goal-check prompt (`prompts.paused_block`): the active pauses with their conditions and sources, the lifted ones,
  the invalid and gone-wrong ones with reasons, and the syntax in brief: `HO-… until <condition>`,
  `team <team> until <condition>` (goal work of the team still runs), conditions as in RB-053.
- Goal report: `Paused (not run)` lists items with their condition; a line per lifted pause with its time.

## Risks / Trade-offs

- One more session per goal run (the opening check) → small against a run of up to 40 sessions, and it is what
  makes the order hold; counted toward `max_sessions` like every session.
- Existing tests that expect a goal run's first session to be work → adjusted to the opening check; the paused-work
  tests keep their assertions on what runs after it.
- A team pause with a typo in the condition holds the team until fixed → reported at once and at every goal check
  (D5); preferred over breaking the order.

## Migration

`goal.json` without `pauses`: every pause starts with `since` = first seen in this run. Verdicts with plain ID lists
work unchanged. Goal files without `until` or `team` behave as today, except that the run now opens with a goal check.

## Assumptions

- A1. `except goal work` is the default for team pauses and may be written explicitly; there is no form that also
  holds a paused team's goal work (use per-item pauses).
- A2. The opening goal check runs in every goal run, also on a repeated run on the same goal file; no option to skip
  it (no new configuration).
- A3. `until` conditions are evaluated before each selection only (not while waiting between polls); a time condition
  therefore lifts at the first selection after that minute.
- A4. A goal-file pause's `since` restarts in a new run on the same goal file unless `goal.json` carries it (D4); a
  `goal check` condition then lifts at the first goal check after it was first seen — in a new run that is the
  opening check, which is intended ("until the next goal check").
- A5. Team names in `Paused: team …` are configured team ids, comma-separated; the word `team` is required so that
  item pauses keep their plain form.
- A6. No `ho` field is needed; nothing is sent to `radark-handover`.
