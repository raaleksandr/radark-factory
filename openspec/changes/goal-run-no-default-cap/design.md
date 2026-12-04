# Design

Handover: HO-20261204-sfyn (RB-058). Product decisions quoted from the handover are marked *(product)*; the rest are
this team's decisions or assumptions (A1…), made without asking because the session runs unattended.

## Context

Today a goal run always has two caps: `GoalRun.max_sessions` / `max_hours`, from `--max-sessions` / `--max-hours` or
`[goal] max_sessions = 40` / `max_hours = 12` (`radark/config.py`); both must be positive (`config.validate`,
`new_goal`). `Dispatcher.goal_limit()` checks them between sessions in three places (serial loop, `ending()` and
`end_run()` of the parallel loop). The caps show up in the start line (`start_goal`), `dry-run`
(`Goal run: … (at most N sessions, H h)`), the goal report (`- Sessions: n (limit N); duration … (limit H h)`),
`goal_start` and `goal.json` (`to_json`), and in `plan_run`'s marker (`max_sessions or d.cfg.goal_max_sessions`).

## Decisions

### D1. "No limit" is `None` inside, `0` outside *(product: 0 = no limit)*

- `Config.goal_max_sessions: int | None = None`, `goal_max_hours: float | None = None`. Reading `[goal]`: a missing
  key or `0` gives `None`; a positive value is kept (`int` / `float` as today); a negative value, a boolean or a
  non-number is a `ConfigError` naming the key: `goal.max_sessions must be 0 (no limit) or more, not -5`. `check`
  reports the same through the existing config path.
- Flags: `--max-sessions` / `--max-hours` keep `type=int` / `type=float` and default `None` ("not given"). In
  `new_goal`: a given value replaces the configured one; `0` → `None`; negative → refused, exit code 2 as today, with
  `--max-sessions and --max-hours must be 0 (no limit) or more.`
- `GoalRun.max_sessions: int | None`, `max_hours: float | None` (dataclass fields stay positional, same order).
- Rejected: a sentinel like `-1` or `math.inf` — the handover forbids a fake large number in state, and `inf` is not
  valid JSON.

### D2. `goal_limit` checks a limit only when set

`if g.max_sessions is not None and g.sessions >= g.max_sessions` and likewise for hours. Messages unchanged when a
limit is set. No other caller depends on the caps (checked: `--until`, the wrap-up, the usage guard and the forecast
do not read them).

### D3. Texts *(product: say "no session limit" / "no duration limit")*

One helper, `goal_limits_text(max_sessions, max_hours)`, used by the start line and `dry-run`:

| sessions | hours | text |
|---|---|---|
| None | None | `no session limit, no duration limit` |
| 3 | 2 | `at most 3 sessions, 2 h` (as today) |
| 3 | None | `at most 3 sessions, no duration limit` |
| None | 2 | `no session limit, at most 2 h` |

So `Goal run: goal.md (no session limit, no duration limit)`. Goal report: `- Sessions: 7 (no limit); duration
1 h 05 min (no limit)`; with limits unchanged (`(limit 3)`, `(limit 2 h)`). The `--max-sessions` / `--max-hours`
help texts say `default [goal] max_sessions; none when not set; 0: no limit`.

### D4. State and records

`to_json` and the `goal_start` record write `null` for an unset limit. Nothing reads the limits back from
`goal.json` (`previous_goal`, `ended_goal`, `cockpit_now` read other keys), so an older file with numbers keeps
loading; a test pins this. `goal_result` gains no new field (the limits are in `goal_start` and `goal.json`).

### D5. Loop-guard audit and the one backstop the cap provided

Guards checked, and whether a goal run without caps still ends:

- **Per item:** no-progress → stalled escalation (`no_progress_limit`), per-item session limit, review rounds
  (`review_rounds` → owner), triage limit per handover, denial retries — all count per handover, independent of the
  goal caps. Unchanged.
- **Usage:** usage hold / known-reset wait / run budget — bounded by the reset time or end the run. Unchanged.
- **Goal `stalled`** (`GOAL_STALL_LIMIT = 2`): ends the run after 2 non-opening goal checks with no valid verdict or
  no hub activity. **Gap:** "hub activity" is anything that moves the hub, including the goal check's own comment or
  note. A product session that returns `continue` and writes something each time but hands over no work resets the
  count forever. With a cap, 40 sessions ended it; without a cap the run would repeat goal checks until `--until`,
  STOP or the usage guard — possibly for days.
- **Waiting next to running work** (D3 of parallel goal checks): bounded by the running sessions, which are bounded
  by their own limits.

Fix (in this change, as the handover asks): a second, attribution-free counter `GoalRun.checks_in_row` — goal checks
with no other session started between them. Every session started by the dispatcher other than a goal check (work,
triage consultation, review, sender-answer, act) resets it to 0; a goal check increments it, except one that ran
next to other running sessions (`wip()` non-empty at its end — the same case that today does not count toward
`stalled`). At `GOAL_IDLE_CHECKS_LIMIT = 3` (constant, not configured; A2) the goal check returns
`("stalled", "3 goal checks in a row ran with no other session between them")`. The opening check counts (A3).
`goal.json` gains `checks_in_row` for observability. The existing `stalled` rule is unchanged.

Why 3 and not 2: the opening check plus one more check that legitimately finds nothing to hand over yet (for example
work still under review elsewhere) must not end the run; the existing rule already ends a quiet hub after 2 empty
checks, so 3 only bites when the checks keep moving the hub without producing work.

### D6. `plan` marker

`plan_run` takes the effective limit like `new_goal`: `limit = d.cfg.goal_max_sessions if max_sessions is None else
(max_sessions or None)`, marker only when `limit == 1`. The current `max_sessions or d.cfg.goal_max_sessions` would
wrongly fall back to the configured limit for `--max-sessions 0`. A negative flag in `plan` is refused like in `run`
(same `new_goal` path, exit 2).

## Assumptions

- **A1.** "Start summary" in the handover is the `Goal run: …` line printed at start and in `dry-run` (the
  configuration summary does not list goal caps today); both use the D3 text.
- **A2.** The back-to-back limit is a constant (3), not a `[goal]` key: it is a safety guard, not a budget, and a new
  key would add a way to switch it off.
- **A3.** The opening goal check counts toward D5; a run whose first three steps are all goal checks did nothing.
- **A4.** `max_hours` stays a float; `0.0` is "no limit" like `0`.
- **A5.** Owners who relied on the implicit 40 sessions / 12 h get no warning at start; the start line now says
  `no session limit, no duration limit`, which is visible enough, and README states the change.

## Risks

- A run without caps and without `--until` can run long by design *(product)*; bounded by the loop guards above, the
  usage guard and STOP / wrap-up.
- Tests that relied on the default caps to end a fake run (e.g. a goal run with a fake `claude` that never completes)
  would hang instead of failing: the apply phase sets explicit caps in such tests, and every new no-cap test ends by
  a real end condition with a short test timeout.
