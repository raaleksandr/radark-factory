# Proposal

Handover: **HO-20261129-ryxg** (backlog item RB-038, from `radark-product`): a session that ends on a denied shell
write whose denial names an allowed way is resumed once to retry that way before the owner is asked.

## Why

The guard hook (change fewer-owner-waits, RB-014) denies a shell write to the system temporary directory with a reason
that names the allowed way (the session temp directory `<run_dir>/tmp/<team>/`, or the Write/Edit tools). Still, two
apply sessions of one item in a real pipeline each became an owner escalation right after such a denial, and the
owner's answer both times was only "use the session temp dir / Write/Edit" — something the engine can say itself.

**Finding: why the RB-014 reason did not prevent the escalation** (checked first, as the handover asks; read-only
look at the run log, the session streams and the hook markers of that run — nothing of them is copied here).

1. **The denial came from our hook, not from the permission mode.** Each of the two runs has a `guard` marker with
   `decision: deny`, `rule: temp` (written by `radark/hooks/guard.py`, `main()`, from `temp_rule()`). The denial then
   appears in the result event's `permission_denials` (read in `radark/runner.py`, `_on_event`, `kind == "result"`,
   around line 569).
2. **The reason reached the session.** The denied tool call's result in the session stream is
   `PreToolUse:Bash hook error: Temporary files go to `<run_dir>/tmp/<team>` (it is also `$TEMP`/`$TMP` in this
   session); write them there.` — the RB-014 text, shown to the agent (Claude Code labels a hook's deny reason
   "hook error", but the text is there).
3. **The session did not stop because of the denial; the dispatcher classified the end as an escalation.**
   - First session: the denial happened about two hours before the end; the session worked on, and ended on its own
     stop path (it reported with `ho comment` and left its part acknowledged, waiting for another team's decision).
     `runner.classify()` (`radark/runner.py`, around line 160) returns `waiting_for_owner` for **any** session whose
     result lists a permission denial; `Dispatcher.session()` (`radark/__main__.py`, around line 532) turns that back
     into `finished` only when the phase signal appeared (apply: `done` / `decline` / `respond`). A legitimate stop
     with `ho comment` is not that signal, so `Dispatcher.after_session()` (around line 1152) escalated it with
     `denial_question()`.
   - Second session (resumed with the owner's answer): the guard denied a command that wrote **to the session temp
     directory** — a false positive. `temp_rule()` matches `/tmp` anywhere in the command text; here `/tmp` appeared
     only inside a heredoc body and a commit message (text that mentioned the earlier denial), not as a path. The
     session ended about half a minute later, again on its stop path, and was escalated a second time the same way.

So nothing in the reason's delivery is broken. What is broken: (a) a denial whose reason names an allowed way still
goes straight to the owner when the phase signal is missing, and (b) the temp rule denies commands that only *mention*
`/tmp` in heredoc text or a message argument. Both are fixed by this change; (b) is small.

## What Changes

- **One retry instead of an escalation.** When a work session would be escalated only because of permission denials
  (no escalation or question marker, no `BLOCKED: owner` line other than the `BLOCKED: owner — denied: …` form), and
  **every** denial was made by the guard hook with a reason that names the allowed way, the dispatcher resumes that
  session once with a short message: the denied command, "retry it the allowed way: <reason>", and the RB-037 work
  context (handover, phase, undone tasks, goal pointer, continue to the end). No escalation handover is sent.
- **The owner is asked only** when the retried session ends on a denial again, or when any denial names no allowed way
  (a permission-mode / classifier denial), or when the retry resume fails — **exactly one** escalation for the item,
  listing the denials of both sessions and saying that one retry was made.
- **Visible and bounded.** The retry has its own console line and run-log event (`denial_retry`), and its end line
  carries the step `denial retry`. It is at most one retry per session end; the retried session's end goes through the
  normal outcome rules, including the no-progress counter and `no_progress_limit`, so it cannot loop.
- **Guard marker carries what the dispatcher needs.** The `guard` marker gains the tool call's `tool_use_id` and the
  reason, so the dispatcher can match each `permission_denials` entry to the hook decision that made it.
- **Temp rule false positive fixed.** The temp rule no longer looks at heredoc bodies or at the text of a `-m` /
  `--message` argument; a redirect or a path argument naming the system temp directory is still denied.
- Docs (`radark/README.md`: routine denials, escalation) describe the retry.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `harness-dispatcher`: a new requirement for the one retry of a denial with a named allowed way; "One clear question
  for a denial" says when it applies after a retry; "Temporary files go to the session temp directory" no longer
  matches heredoc text or message arguments.

## Impact

- `radark/hooks/guard.py`: `tool_use_id` and `reason` in the marker; heredoc bodies and message arguments ignored by the
  temp rule.
- `radark/__main__.py`: `after_session` decides the retry and runs it (a resumed session, like the owner-answer path);
  the escalation after a retry lists both sessions' denials.
- `radark/prompts.py`: the retry message (reusing `work_context`).
- Tests: `radark/tests/test_denial.py`, `radark/tests/test_guard.py`, `radark/tests/test_prompts.py`; fake `ho` and
  `claude`, temporary folders only.
- `radark/README.md`. No configuration, CLI or state format change; the run log gains the `denial_retry` event and two
  marker fields.
