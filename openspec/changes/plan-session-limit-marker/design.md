# Design

Handover HO-20261203-yali (RB-056). Small change; decisions taken unattended are recorded as assumptions.

## Context

`plan_run` (`radark/__main__.py`) has two paths:

1. A *first* step that ends the prediction: in a goal run always the opening goal check (goal-ordering-holds-and-lifts
   D1), otherwise a resume with the owner's answer. It prints that step, the goal run's paused lines, `Stops: …`
   and the assumptions, then returns.
2. The forecast loop (`forecast.simulate`), reached only without a goal. It computed
   `limit = (max_sessions or cfg.goal_max_sessions) if goal else None` and printed the marker after step `limit`
   when more steps followed. With path 1 taking every goal plan, `limit` is always `None` here.

`main` refuses `plan --max-sessions` without `--goal` (exit 2). A goal check is a session of the goal run
(`goal.sessions += 1` for every session, goal checks included; `goal_limit` ends the run between sessions once
`sessions >= max_sessions`).

## Decisions

### D1 — The marker follows the opening goal check when the limit is 1

In a goal plan, print `  --max-sessions {limit} ends the run here` directly after the goal-check step line (before
paused lines and `Stops:`) when `limit == 1`, where `limit = max_sessions or cfg.goal_max_sessions`. That is the
only plan shape in which the limit is reached inside the predicted steps; the line is then true (the run ends after
the check, whatever its verdict). With `limit >= 2` no marker: the plan stops before the limit.

The old condition "and more steps follow" is dropped for this case: the plan stops at the check because the next
steps are unknown, not because the run ends; the marker tells the owner that this run would end regardless.

### D2 — Remove the unreachable loop marker

The marker in the forecast loop is deleted, with its `limit` variable. Keeping dead code that a test cannot reach
would leave the regression the handover is about.

### D3 — "Outside a goal run" is answered by the refusal test

The handover asks for a plan test "outside a goal run with `--max-sessions N`". That plan does not exist: a run
without a goal has no session limit, and `plan` refuses the flag without `--goal` (existing behaviour, kept). The
change tests that refusal (exit 2, message, nothing written) and tests the marker in the one shape where it is
reachable (D1). This is reported to the sender in `ho done` as the "unreachable, fixed, said so" case the handover
allows.

### D4 — Spec scenarios brought in line

*Limits and assumptions in a prediction*: the scenario "five steps of a goal run with `--max-sessions 3`" keeps its name
("Session limit inside the plan") with the D1 content, and D1 / D3 scenarios are added. *End of a prediction*: the scenario "goal check after three steps" describes a plan shape that
RB-054 removed (a goal plan stops at its opening check); it is replaced by one stating that, so the spec matches the
behaviour. Spec text only; no behaviour change beyond D1.

## Assumptions (unattended, no owner available)

- A1: Showing the marker for a limit of 1 is a "fix" within the handover's allowance, not a new feature; the
  alternative (dropping the marker and the plan's `--max-sessions` flag) would remove a documented option.
- A2: The configured default `[goal] max_sessions` counts like the flag (as the help text says); a test covers it.
- A3: The README example is replaced by a goal plan with `--max-sessions 1` (neutral team names) rather than kept as
  a non-goal plan with a marker, which cannot occur.

## Risks

- A plan with `--max-sessions 1` is rare; the value of the line is mostly that the documented option is honest.
  Low risk: output-only change in `plan`, which writes nothing.
