# Proposal

Handover: **HO-20261201-zmgv** (backlog item RB-040, from `radark-product`): a worker's request for the reviewer's
decision gives the reviewer a turn.

## Why

A worker team that needs the sender of its handover to decide something (accept a package, choose between options,
answer a question) today can only write `ho comment`. A comment does not change the worker's state, so the item stays
in the worker's `action_required` list, and the sender's inbox shows it only under `updates`, which the dispatcher
does not read. The dispatcher therefore picks the **worker** again (its comment is the newest activity); that session
finds nothing to do and counts as "no progress", and after `no_progress_limit` such sessions the item is STALLED and
escalated. The sender gets a turn only if the owner forces one (for example with a goal note that triggers a goal
check).

## What Changes

- **How a worker asks:** a worker asks the sender for a decision with
  `ho comment <ID> -m "Decision needed: <the question or what to accept>"` (the first non-empty line of the body
  starts with `Decision needed:`, any case) and then ends its session. A worker whose result is finished and only
  needs acceptance reports it with `ho done` as before (the sender's review is the acceptance). The work-phase prompts
  (propose, apply, act, also returned apply) gain one core-owned sentence that says this, and `radark/README.md`
  documents it.
- **Open request:** a request is open while no non-`seen` event of the sender team on the handover follows it.
  Any sender action ends it: `ho comment`, `ho return`, `ho close` (or a later `done`/`decline` of the worker, which
  ends the worker's part anyway). A comment without the marker (a progress note) changes nothing.
- **The sender gets the turn:** for a handover with an open request, if the sender is a configured team, the
  dispatcher offers a new `decision` candidate for the sender (recency: the time of the request), with a core-owned
  prompt that quotes the request and asks the sender to answer on the handover with `ho comment`, `ho return` or
  `ho close`.
- **The worker is held:** while the request is open, the worker gets no session for that handover (no new phase
  session, no returned-apply release, no resume after a time limit or interruption); a held worker is not counted as
  "no progress" and causes no STALLED / escalation for that wait. When the request ends, the worker is selectable
  again as before (if its part is still unfinished).
- **Visible:** one console line and run-log event when a worker starts waiting for its sender's decision
  (`waiting_for_sender`), and when the wait ends (`sender_answered`); the pick line of a decision session says
  `sender asked for a decision`; `dry-run` lists such held items; the plan mode assumes the sender answers.
- The `ho` CLI is not changed: the dispatcher reads the existing comment events of `ho show --json`.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `harness-dispatcher`: new requirements *Asking the sender for a decision*, *Sender's turn for a decision request*,
  *Worker held while it waits for its sender*, *Reporting a decision request*; *Selecting the next work item* gains
  the decision candidate; *Phase prompts* gains the sentence on how to ask.

## Impact

- `radark/select.py`: detection of open decision requests from `ho show` events; `decision` candidates for the
  sender; the worker's candidates for that handover left out.
- `radark/__main__.py`: decision sessions (record of the worker's item, prompt, completion and progress like a
  review), console/log lines for the hold and its end, the pick reason, `dry-run` output.
- `radark/prompts.py`: the decision prompt and the work-phase sentence.
- `radark/forecast.py`: the plan mode's assumed outcome of a decision step.
- Tests: new `radark/tests/test_decision_request.py`, plus prompt and forecast tests where needed; fake `ho` and
  `claude`, temporary folders only.
- `radark/README.md`. No new configuration, CLI option or `ho` change.
