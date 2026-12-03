# Design

Handover: HO-20261203-sjqi (RB-053). The dispatcher runs unattended; every unclear detail is decided here and listed
under *Assumptions*.

## Context

- Holds today: `select.held_items` (an open handover of the team that references the item) and
  `select.delegated_items` (a handover the team created and named in its own event on the item) fill one `held` map;
  `Dispatcher.update_holds` keeps `waiting_for` in the record, prints the start/end lines and writes
  `waiting_for_handover` / `wait_ended`. The worker-decision hold (`Decision needed:`) is a second, separate hold.
- A held item gets no candidate, so no session and no change of `no_progress`. But the session that *decided* to wait
  still ended "without progress" and was counted, and with no recognised hold the next iterations select it again.
- The session's final result text is already parsed for `BLOCKED: owner — …` (`prompts.parse_blocked`) and
  `CHANGE: …` (`workflow.parse_change`).
- `ho show --json` returns `status`, `expects`, `recipients` (team → state) and `events`; a closed handover with an
  unfinished part can only come from `ho close --force` (ho's lifecycle requires force to close an open handover).
  `ho show` of an unknown ID fails with exit code 2.

## Goals / Non-Goals

Goals: a session can say "I only wait for X" in a fixed form; the item is then held until X, without no-progress
counts, STALLED or escalation; the owner hears only of a wait that went wrong; an invalid wait is visible and never
holds; the condition grammar is a module RB-054 can reuse.

Non-goals: a `ho` field for recorded waits (not needed, see D6); combined conditions (`and`/`or`) or deadlines on a
handover wait (`… closed by <time>`); waits set by the owner by hand; waits in goal-check, idle-ask or archive
sessions.

## Decisions

### D1. The wait is a fixed final line `WAITING: <condition>`

Same mechanism as `BLOCKED:` and `CHANGE:`: the last line of the session's final result that matches
`^\s*WAITING:\s*(.+?)\s*$` (case-insensitive keyword; leading Markdown list/emphasis marks and backticks around the
condition are ignored). Only the last such line counts; one condition per session. Alternatives: structured output
(a JSON verdict) — work sessions have no structured output today, and adding one for every profile is larger; a hub
comment — it would be a hub write that counts as progress and is visible to other teams as noise.

### D2. Grammar (module `radark/waits.py`)

```
condition := <ID> ("closed" | "finished" | "done")
           | "time" <YYYY-MM-DD>("T"|" ")<HH:MM>
           | "goal check"
```

- `parse(text) -> Condition | Invalid(reason)`; `Condition` has `kind` (`handover`, `time`, `goal_check`),
  `handover`, `state` (`closed`/`finished`; `done` normalised to `finished`), `at` (naive local datetime), and
  `text()` giving the canonical form used in every line (e.g. `HO-20261203-ab12 closed`, `time 2026-12-04T09:00`,
  `goal check`).
- `evaluate(cond, ctx) -> ("met" | "unmet" | "wrong", detail)` where `ctx` gives `show(id)` results, `now` and the
  time of the last goal check end; it does no hub call itself (callers fetch), so RB-054 can reuse it with its own
  context.
- Handover rules: `closed` met when `status == closed` and every part finished; `finished` met when every recipient's
  part is finished per `select.part_finished` (or the handover is closed with every part finished). Either goes
  **wrong** when any recipient's state is `declined`, or the handover is closed while a part is unfinished (force
  close). Otherwise unmet.
- Time: local time (the dispatcher's clock, as `--until` uses); met when `now >= at`. A time already past at the end of
  the session is met at once (no hold, no error) — the session simply runs again next time.
- `goal check`: met when a goal check session has ended after the wait started.

### D3. When the wait is read and stored

After every work-item session (any phase that has an item: propose, apply, act, review, decision) that ended
`finished` (exit 0, final result; not error, interrupted, usage limit, waiting for the owner), the dispatcher parses
the line. A valid condition is validated against the hub once (`ho show` of a named handover: exit 2 → invalid
"unknown handover"; another failure → stored and re-checked next iteration, as H2: a failing call neither creates nor
releases). It is invalid also when it names the item itself, or is `goal check` outside a goal run. A valid,
unmet condition is stored in the record as `wait = {condition, since, team, phase}`; the session's no-progress
evaluation is skipped (the counter is unchanged, neither reset nor incremented) and the console end line says
`held: waits for <condition>`. A `BLOCKED: owner` line in the same message wins (the owner escalation is the stronger
signal); the wait is then ignored with a note in the run log.

### D4. Hold, lift, return

Each loop iteration (and `dry-run`, `status`, plan mode, read-only) evaluates stored waits before candidates are
built. While unmet, the item yields no candidate of the waiting team (phase, review, resume after time limit,
interruption or sleep, denial retry). Other teams' candidates on the same handover (e.g. the sender's decision turn,
the sender's review) are unaffected. The wait is removed and the item selectable again when: the condition is met
(`wait_lifted`), the item's sender returned it to the team after `since` (`wait_lifted`, reason `returned`), the item is
closed or no longer in the team's lists (silently dropped), or the wait went wrong (D5). Read-only views evaluate but
never change records (read-only-views rule).

### D5. A wait that goes wrong is escalated

The owner wanted to hear only of a wait that goes wrong. On `wrong`, the dispatcher removes the wait, writes
`wait_went_wrong` and escalates the item with the existing escalation path and the reason
`wait went wrong: <condition>: <detail>` (e.g. `HO-20261203-cd34 closed: declined by app`). Alternative considered:
lift and let the team decide in a new session — rejected: the team may wait again, and the owner asked to be told.

### D6. No `ho` change

The wait lives in the dispatcher's state (`state.json` record). All conditions are decided from existing `ho show`
fields (status, recipients, expects) and the dispatcher's own clock and goal-check log, so no handover to
`radark-handover` is needed.

### D7. Prompt sentence (core-owned)

Added by the dispatcher next to the BLOCKED note in apply, apply-returned, act and review prompts (not in templates; the
golden template test strips it like the decision note): "If you only wait for something else, end your final message
with one line `WAITING: <condition>`, where the condition is `<handover ID> closed`, `<handover ID> finished`,
`time <YYYY-MM-DD>T<HH:MM>` (local time) or `goal check`; the dispatcher then holds this handover until the condition
holds and does not count the wait as no progress." The existing sentence "If you only wait for another team's result,
stop; do not commit or comment just to record that you are still waiting." stays.

### D8. Visibility

- Hold start (once): `<stamp>  <item> (<team>) held: waits for <condition>`; run log `waiting_on_condition`.
- Lift: `<stamp>  <item> (<team>): <condition> holds; selectable again` (or `… returned by <sender>; selectable
  again`); run log `wait_lifted`.
- Wrong: `<stamp>  <item> (<team>): wait went wrong: <condition>: <detail>; escalated`; run log `wait_went_wrong`.
- Invalid: `<stamp>  <item> (<team>): invalid wait "<line>": <reason>; not held`; run log `invalid_wait`.
- `dry-run` / `status`: `Held (waits for a condition): <item> (<team>) waits for <condition> since <time>`.
- Plan mode: a handover condition lifts on a predicted step that finishes/closes the handover; time and goal-check
  waits stay held, with a note `<item> waits for <condition>: not predicted`.

## Risks / Trade-offs

- [A session waits on a handover that never moves] → the item is held as long as the awaited handover is open, like
  a `--ref` hold; the hold is visible in `status`, and in a goal run a goal check runs when only held work is left.
- [A team abuses `WAITING:` to avoid the stall rule] → the condition must name something concrete and checkable;
  every hold is on the console and in `status`; a return by the sender lifts it.
- [Clock change / sleep across a time wait] → time is compared at each iteration; a wake simply finds it met.
- [Several waits wanted at once] → one condition only (last line); RB-054 or a later change may add combinators.

## Migration Plan

New record key `wait`; old state files have none, so nothing to migrate. Rollback: an older engine ignores the key.

## Assumptions

- A1. `done` is an alias of `finished` (the owner's example `HO-… done`); there is no per-recipient condition.
- A2. Time is local time of the dispatcher's computer, minute precision, no time zone suffix.
- A3. `goal check` lifts when a goal check *session ends* after the wait started; outside a goal run it is invalid
  (it would never come).
- A4. "Goes wrong" = a declined part of the awaited handover or a force close (closed with an unfinished part). A named
  time cannot go wrong; deadlines on handover waits are left to a later change.
- A5. A session ending with an invalid wait counts exactly as without the line (progress or no progress).
- A6. The wait line is honoured only on a `finished` session outcome; error, interrupted, usage-limit and
  owner-wait outcomes keep their current handling.
- A7 (apply). An awaited handover that the hub no longer knows during a wait (`ho show` exit 2 after the wait was
  stored) goes wrong ("the hub no longer knows it") instead of holding forever; other failing calls keep the wait.
- A8 (apply). A `BLOCKED: owner` line anywhere in the final result makes the dispatcher ignore the wait line, in every
  phase (run log `wait_ignored`); a condition already true at the end of the session is logged as `wait_already_met`
  and the session counts as usual.
- A9 (apply). The goal check end time is a new `GoalRun.check_ended` (UTC), set when a goal check session ends with
  any outcome other than usage limit or interrupted; it is not written to `goal.json`.
