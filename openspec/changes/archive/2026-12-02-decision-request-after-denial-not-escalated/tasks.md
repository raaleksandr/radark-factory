# Tasks

Handover: HO-20261202-6r4v (RB-049). Archiving the change and syncing its specs are a separate phase after the author
closes the handover; they are not tasks of this change. `ho done` is the last step of apply.

Constraints from the handover: tests use the fake `ho` and `claude` and temporary folders only; commits stay local
(no push, tag, release or reinstall); nothing private lands in the repository (no owner paths, product names, hub or
run excerpts); examples use `product`, `app`, `backend`. radark-handover is not changed (design A5).

## 1. Outcome of a denial session ended by a decision request

- [x] 1.1 `radark/__main__.py`: a helper (e.g. `Dispatcher.ended_by_decision_request(cand, r, since)`) — phase in
      propose / apply / act, a `select.is_decision_request` event of the session's team on the handover after `since`,
      and no final `BLOCKED: owner` line whose reason does not start with `denied:` (design D1, A1, A2)
- [x] 1.2 In `session()`, where a `denial_only` / `normal_end` work session is checked with `phase_complete`: if the
      phase is not complete but the helper holds, set `r.outcome = "finished"`, `r.unescalated_denials` and remember
      the reason `decision_request` for `after_session` (design D1, D2)
- [x] 1.3 `denial_not_escalated()` takes the reason: run-log field `ended_by` (`phase_complete` / `decision_request`)
      and, for a decision request, the `!` line `<team> <ID>: session ended with a decision request despite the
      permission denial(s) (<tools>); not escalated` (design D3)

## 2. Tests

- [x] 2.1 Loop test (fake `ho` / `claude`): an apply session with hook and classifier denials that then comments
      `Decision needed: …` and ends normally → outcome `finished` with `unescalated_denials`, no escalation handover,
      no `denial_retry`, `denial` and `denial_not_escalated` (`ended_by: decision_request`) in the run log, the
      console line of D3, and the next pick is the sender's decision session
- [x] 2.2 Denials only (no decision request, no `done`) → `waiting_for_owner` and escalation as today
- [x] 2.3 Denial + decision request + `BLOCKED: owner — go-ahead for a paid benchmark …` → `waiting_for_owner`,
      escalation with the `BLOCKED` reason as today
- [x] 2.4 A decision request older than the session start does not count; denial + `BLOCKED: owner — denied: …` +
      decision request is not escalated (A1)
- [x] 2.5 The kept denials survive the sender's decision session and are named in the item's later review prompt;
      in a goal run they appear under "Permission denials not escalated"

## 3. Docs and finish

- [x] 3.1 `radark/README.md`: a denial session that ends with a decision request is not escalated; the new console
      line and the `ended_by` field of `denial_not_escalated`
- [x] 3.2 Full suite `python -m pytest radark/tests` passes (via `radark-test-slot` where the hub asks for it);
      failing or flaky tests handled and reported per hub `AGENTS.md` §10
- [x] 3.3 Commit locally (citing HO-20261202-6r4v); `ho done HO-20261202-6r4v -m "..."` with the behaviour, the
      change name, commits and full-suite counts

## Notes (archive)

- Archived after the author closed HO-20261202-6r4v; the delta was synced into
  `openspec/specs/harness-dispatcher/spec.md` (requirement `Permission denial before a decision request` added,
  `Visibility of a denial that was not escalated` replaced with its new text and scenario).
