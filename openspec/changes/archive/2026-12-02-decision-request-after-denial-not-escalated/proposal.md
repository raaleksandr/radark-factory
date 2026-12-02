# Proposal

Handover: **HO-20261202-6r4v** (backlog item RB-049, from `radark-product`): a session ending with a decision request
is not escalated to the owner for its earlier denials.

## Why

A worker session that gets permission denials early, works around them and ends the intended way — with a decision
request (`ho comment <ID> -m "Decision needed: …"`) — is today escalated to the owner for those denials. The session
has denials and no escalation or question marker, so it counts as "denials are the only reason to wait"; it did not
complete its phase (no `done`), so the "permission denial in a completed phase" rule does not apply; the denial retry
does not apply to a classifier denial; and the dispatcher opens an owner escalation titled `permission denied: …` with
a denial question. At the same time the decision request gives the sender its turn. The owner gets two handovers for
one question, and the first one reads as a breakage. Every session with a denial before its decision request repeats
it.

## What Changes

- **A decision request ends the session, not its denials:** a work session (propose, apply, act) that ended normally,
  whose only reason to wait for the owner is permission denials, and during which the worker left a decision request
  on its handover, gets the outcome `finished` and is not escalated. No denial retry is started for it. The sender gets
  its turn and the worker is held, as for any decision request.
- **The denials stay visible**, as for a denial in a completed phase: `denial` events and their `!` lines, a
  `denial_not_escalated` event (marked as ended by a decision request), one `!` line that the session ended with a
  decision request despite the denials, the end line `→ finished (<duration>; <N> permission denial(s), not
  escalated)`, the denials named in the item's next review prompt and listed in the goal report.
- **Unchanged:** denials without a decision request are escalated (or retried) as today; a session with a decision
  request and a `BLOCKED: owner — …` line for something other than a denial (money, publishing, a decision only the
  owner takes) still reaches the owner as today — the owner's question wins; an escalation or question marker, a time
  limit or an abnormal end are escalated as today.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `harness-dispatcher`: new requirement *Permission denial before a decision request*; *Visibility of a denial that
  was not escalated* names the console line for that case.

## Impact

- `radark/__main__.py`: the outcome decision for a denial session at the end of `session()` (next to the completed
  phase check), the console line and run-log field of `denial_not_escalated`.
- `radark/select.py`: the existing decision-request marker check is reused; no change of selection.
- Tests with fake `ho` and `claude` (new cases in the denial and decision-request tests); `radark/README.md`.
- No new configuration, CLI option or `ho` change.
