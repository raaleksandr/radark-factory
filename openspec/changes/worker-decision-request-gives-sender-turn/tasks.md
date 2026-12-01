# Tasks

Handover: HO-20261201-zmgv (RB-040). Archiving the change and syncing its specs are a separate phase after the author
closes the handover; they are not tasks of this change. `ho done` is the last step of apply.

Constraints from the handover: tests use the fake `ho` and `claude` and temporary folders only; commits stay local
(no push, tag, release or reinstall); nothing private lands in the repository (no owner paths, pipeline or product
names, hub or run excerpts); examples use `product`, `app`, `backend`. radark-handover is not changed (design D1, A5).

## 1. Detecting decision requests

- [x] 1.1 `select.py`: `is_decision_request(event)` (a `comment` whose first non-empty line, after leading spaces and
      `*`, `_`, `-`, `>` marks, starts with `Decision needed:`, any case) and `open_requests(show, team)` (the team's
      requests on the handover after which the sender team has no non-`seen` event; none for a self-sent handover)
      (design D1, D2); unit tests in `radark/tests/test_decision_request.py` (marker forms, progress note, answer by
      comment / return / close, `seen` does not answer, self-sent, several recipients)

## 2. Selection

- [x] 2.1 `Candidate` gains `decision_request: str | None`; `_candidates()` yields no work candidate of a worker with
      an open request on that handover (including returned release, time-limit / interruption resume, kept session)
      and one `decision` candidate (phase `review`, recency = request time) for a configured sender, quoting every
      open request on the handover; escalated, stalled, escalation and goal-skipped handovers yield none (design D3,
      D5)
- [x] 2.2 Tests: request → next pick is the sender, not the worker; the worker gets no candidate until the sender acts;
      sender comment / return / close → the worker's candidate comes back (with a pending resume); progress note →
      same picking as without it; unconfigured sender → worker held, no decision candidate; goal run: paused item
      yields no decision candidate, goal work marks it

## 3. Decision session

- [x] 3.1 `prompts.decision_prompt()` (design D4) and its use in `Dispatcher.work_prompt` / `start_prompt` for
      `kind == "decision"`; `run_candidate` uses the worker's record for `decision` as for `review`
- [x] 3.2 `phase_complete` / progress: a sender event on the handover after the session start completes a decision
      session; a decision session without one counts as no progress on the item (design D3, Risks)
- [x] 3.3 `prompts.DECISION_NOTE` appended to the propose, apply, apply-returned and act prompts of every profile
      (core-owned, design D7); prompt tests in `radark/tests/test_prompts.py` (sentence present in those phases, absent
      in review and archive; decision prompt names the worker, quotes the request, lists comment / return / close)

## 4. Hold bookkeeping and visibility

- [x] 4.1 The loop keeps `waiting_for_sender` in the record; one console line and a `waiting_for_sender` run-log event
      when it starts (with the "not run by this dispatcher" variant), one line and `sender_answered` when it ends;
      nothing on further iterations (design D5, D6)
- [x] 4.2 The start line of a decision session says `sender asked for a decision` and names the worker; the session's
      run-log event carries `kind: "decision"`
- [x] 4.3 `dry-run` and `status` list workers held for their sender's decision; `forecast.simulate` assumes a decision
      step ends with a sender comment that releases the worker (design D6); tests in `test_forecast.py`
- [x] 4.4 Loop test with fake `ho` / `claude`: worker comments `Decision needed: ...` → next session is the sender's
      decision session; the worker's `no_progress` stays unchanged, no STALLED / escalation while held; after the
      sender's comment the worker runs again

## 5. Docs and finish

- [x] 5.1 `radark/README.md`: how a worker asks the sender for a decision, how the dispatcher routes the turn and holds
      the worker, the new console lines and run-log events
- [x] 5.2 Full suite `python -m pytest radark/tests` passes; failing or flaky tests handled and reported per hub
      `AGENTS.md` §10
- [ ] 5.3 Commit locally (citing HO-20261201-zmgv); `ho done HO-20261201-zmgv -m "..."` with: how a worker asks, how the
      dispatcher routes and holds, that radark-handover did not change, the change name, commits, full-suite counts

## Implementation notes (apply)

- `waiting_for_sender` in the record is `{"team": <sender>, "since": <earliest open request>, "askers": [<workers>]}`:
  design D5's two fields plus the asking recipients, so the console line and `status` can name them when several
  recipients ask.
- `select.sender_waits()` is the single source of open requests: `_candidates()` uses it for the hold and the decision
  candidate, the loop for `waiting_for_sender` (in `Dispatcher.plan`, not in dry-run) and dry-run for its lines.
- A decision session leaves a pending resume of the worker (`resume_after_timeout` of another team) untouched, and does
  not store its own resume over it (design D5: the resume waits through the hold).
- The work-phase note names the handover's ID in its `ho comment` command (`prompts.decision_note`). The golden prompt
  test of the `openspec` profile takes this core-owned note out before comparing, and checks it is in propose, apply
  and act prompts and not in review and archive prompts; the golden file itself is unchanged.
- The fake `ho` gained `comment` (an event of the acting team, nothing else changes) for the loop tests.
