# Tasks

Handover: HO-20261129-ryxg (RB-038). Archiving the change and syncing its specs are a separate phase after the author
closes the handover; they are not tasks of this change.

Constraint from the handover: running pipelines must not be disturbed — no reinstall, no change to the installed
version, no writes to any real run directory or hub; tests run in temporary folders only, with the fake `ho` and
`claude`. Commits stay local (no push, tag or release). Nothing private lands in the repository (no owner paths,
pipeline or product names, hub or run excerpts); examples use `product`, `app`, `backend`.

## 1. Guard hook

- [x] 1.1 In `radark/hooks/guard.py` `main()`, add `tool_use_id` (from the hook input, when present) and `reason` to the
      `guard` marker (design D2); verify in `radark/tests/test_guard.py` that a deny marker carries both and a missing
      ID is simply absent
- [x] 1.2 In `temp_rule`, drop heredoc bodies (`<<`, `<<-`, quoted or not), PowerShell here-string bodies and the value
      of `-m` / `--message` before matching (design D7); tests: body mentioning `/tmp` written to the session temp dir
      → no decision; `git commit -m "… /tmp …"` → no decision; `cat > /tmp/x <<'EOF'` → deny; existing guard tests pass

## 2. Retry decision and message

- [x] 2.1 Add a helper in `radark/__main__.py` that matches `r.denials` to guard deny markers (by `tool_use_id`, else
      tool + input prefix) and returns each denial with its reason, or None when any denial has no hook deny (design
      D2); unit-test both match forms and the mixed case in `radark/tests/test_denial.py`
- [x] 2.2 Add `prompts.denial_retry_message(denied, context)` (design D3): one `Denied:` line per denial, each distinct
      reason once as `Allowed way:`, the retry-or-go-on line, then the work-context block; test in
      `radark/tests/test_prompts.py`
- [x] 2.3 Add `retried` to `denial_question` (design D5) with the "resumed once … denied again" sentence; test

## 3. Dispatcher wiring

- [x] 3.1 In `Dispatcher.after_session`, before the escalation of a `waiting_for_owner` end, apply the D1 conditions and,
      when they hold, call a new `Dispatcher.denial_retry(cand, rec, r, since)` instead of escalating (design D1, D3)
- [x] 3.2 `denial_retry`: log `denial_retry`, print the `!` line (design D6), resume with `step="denial retry"`; on a
      failed resume escalate the original end as today; otherwise run triage for a question outcome as `finish()` does
      and call `after_session(..., retried_from=r)` (design D3, D4)
- [x] 3.3 With `retried_from`, never retry again; an escalation then lists both sessions' denials and uses
      `denial_question(..., retried=True)` when there is no BLOCKED text (design D5)

## 4. Tests (fake `ho` and `claude`, temporary folders only)

- [x] 4.1 `radark/tests/test_denial.py`: apply session with a real guard PreToolUse step denying `… > /tmp/x` and a
      matching `permission_denials` entry, no `done` → the second fake `claude` call is a `--resume` of that session
      whose prompt names the denied command, the session temp dir and the undone tasks; it marks `done` → no
      escalation handover; console has the retry line; run log has `denial_retry`; end line says `denial retry`
- [x] 4.2 The retried session ends on a denial again → exactly one escalation handover listing both denials and saying
      one retry was made; no third session
- [x] 4.3 A denial with no guard marker (permission mode) → escalation as today, no retry; mixed hook + permission-mode
      denials → escalation, no retry; escalation marker or a non-`denied:` BLOCKED line → escalation, no retry
- [x] 4.4 Resume fails on the retry → one escalation; the retried session without progress → `no_progress` grows by one
- [x] 4.5 Run the full suite `python -m pytest radark/tests`; all pass; a failing or flaky test is handled per hub
      `AGENTS.md` §10 and reported in the `ho done` message

## 5. Docs and report

- [x] 5.1 `radark/README.md`: under *Routine denials* and the escalation section, describe the one retry (when it
      happens, the message, the console/log line, when the owner is asked) and the temp rule's heredoc / message
      exception; neutral examples only
- [x] 5.2 Check the diff holds nothing private; commit locally citing HO-20261129-ryxg
- [x] 5.3 `ho done HO-20261129-ryxg -m "..."` with: the finding on why RB-014 did not prevent the stop (proposal), what
      the retry does, the change name, the commits and the test counts; then `ho sync`

## Workflow follow-up

- Archive the change and sync the `harness-dispatcher` spec in the archive phase, after the author closes the handover.

## Notes (assumptions taken without an owner to ask)

- Mixed hook and permission-mode denials escalate without a retry (design D1).
- A `BLOCKED: owner — denied: …` line does not prevent the retry; any other BLOCKED reason does (design D1).
- A failed retry resume escalates; no fresh session is started for the retry (design D3).
- Sessions without a work item are not changed (design, Non-goals).
- The temp-rule fix covers heredoc bodies, here-strings and `-m` / `--message` only (design D7).

## Implementation notes

- "The run is being wound down" (D1.5) is `Dispatcher.ending(False)` plus a pending wrap-up: a `STOP` file, a
  wrap-up on demand, the end time, a goal limit, the usage budget, an error or Ctrl+C. `--once` alone does not stop
  the retry: it belongs to the handling of the session that already ran.
- An older `guard` marker without `reason` gets the session's denial rule (`prompts.denial_rule`, which names every
  allowed way with the session temp dir) as its reason, instead of re-deriving the hook's text in the dispatcher
  (design Migration; the guard module is a plain hook script, not importable from the package).
- `work_context(..., retry=True)` ends with "Continue the <phase> phase of <ID> to its end." instead of "The answer
  resolves your question only; …", which would be wrong in a retry that answers no question.
- The escalation path of `after_session` moved into `Dispatcher.escalate_wait()` (unchanged for sessions without a
  retry), so the failed-resume path escalates the first end without re-running the BLOCKED triage.
- The fake `claude` now runs a hook group only when its `matcher` matches the tool (as Claude Code does); before, a
  Bash `PreToolUse` step also ran the AskUserQuestion hook and each guard group, which a real guard step needed.
- Heredoc terminators are compared stripped, so a body whose terminator has stray whitespace does not hide the rest
  of the command from the rule.
