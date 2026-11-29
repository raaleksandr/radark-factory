# Design

Handover: HO-20261129-ryxg (RB-038). The finding that drives this design is in the proposal: the guard's reason
reached the session, the sessions ended on their own stop paths, and the dispatcher turned "a denial anywhere in the
session + no phase signal" into an escalation; the second denial was a temp-rule false positive.

## Context

- `runner.classify()` gives `waiting_for_owner` to any session whose result lists `permission_denials`.
- `Dispatcher.session()` turns it into `finished` when the phase signal appeared (escalate-denial D1).
- `Dispatcher.after_session()` escalates every remaining `waiting_for_owner` with `denial_question()`.
- The guard hook writes a `guard` marker (`decision`, `rule`, `tool`, `input[:200]`) and emits the deny reason.
- `Dispatcher.resume_with_answer()` already resumes an escalated session (`resume=<session>`) with a message plus
  `answer_context()` (RB-037) and handles `resume_failed()`.

## Goals / Non-Goals

Goals: one automatic retry for denials the engine can explain itself; exactly one owner escalation otherwise; visible
in console and log; bounded. Fix the temp-rule false positive seen in the finding.

Non-goals: changing `classify()` (a denial still makes the session's raw outcome `waiting_for_owner`); retrying
permission-mode / classifier denials; sessions without a work item (goal check, idle ask) — they keep today's handling;
new configuration.

## Decisions

### D1 — Which ends are retried

A retry happens in `after_session()` at the point where the item would be escalated, when all hold:

1. `r.outcome == "waiting_for_owner"` and `denial_only(r)` (no escalation / question markers);
2. no `BLOCKED: owner — …` line, or the last one starts with `denied:` (the form the denial rule asks for); any other
   BLOCKED reason (money, a decision) is a real owner question;
3. every denial in `r.denials` is matched to a guard `deny` marker of the same run (D2) — so each has a named way;
4. the session is not itself a denial retry (D4);
5. the session ended normally (`normal_end(r)`) and no wrap-up, end-time stop or owner stop is pending
   (`self._wrap_req is None`, not stopping): a retry must not extend a run that is being wound down.

Otherwise the escalation is exactly as today. Assumption (no one to ask): mixed denials (one hook, one permission
mode) escalate without a retry, because the owner has to answer the permission-mode one anyway; one escalation then
covers both.

Phases: every work phase that escalates denials today (propose, apply, act, review, archive).

### D2 — Matching denials to hook decisions

The guard marker gains `tool_use_id` (from the PreToolUse input's `tool_use_id` when present) and `reason` (the text
it emitted). A denial `d` matches a marker `m` with `m.decision == "deny"` when `d.tool_use_id == m.tool_use_id`; when
the marker has no ID (an older Claude Code), when `d.tool_name == m.tool` and `str(d.tool_input.command or
file_path)[:200] == m.input`. Markers of the session's run are already read into `r.markers`. Our own `AskUserQuestion`
deny is not a permission denial (`OUR_TOOLS`) and is not involved.

### D3 — The retry message and how it runs

New `prompts.denial_retry_message(denied, context)`:

```
Your session ended after a denied command; it is resumed once to retry it the allowed way.
Denied: Bash `sed -n 1,20p notes.md > /tmp/n.md`
Allowed way: Temporary files go to `<run_dir>/tmp/app` (it is also `$TEMP`/`$TMP` in this session); write them there.
Do the denied step that way (if you already did it another way, go on), then continue the phase to its end.
<work_context block from RB-037>
```

Each denial gets its `Denied:` line (shortened as in `denial_entry`) and its reason (equal reasons once). The work
context is `answer_context(cand)` (handover, title, phase, undone tasks, goal pointer, closing). The parallel note is
appended as in the other resume paths.

`Dispatcher.denial_retry(cand, rec, r, since)` logs `denial_retry`, prints the console line, then runs
`self.session(team, message, phase, hid, resume=r.session_id, since=since, title=cand.title, step="denial retry")`.
When `resume_failed(result)` (or `session()` returned None) it escalates the original end as today — no fresh session:
a fresh phase session would lose the context the retry is about, and the owner is asked once anyway. The retried result
then goes through `finish()`-equivalent handling: question triage and `after_session(..., retried_from=r)`.

### D4 — Bounded: one retry per session end

`after_session` takes `retried_from: SessionResult | None`. When set, no further retry happens (D1.4). Recursion depth
is therefore at most two. No state field is needed: the retry runs within the handling of the first session's end; if
the dispatcher stops in between, the item's normal resume paths apply (an interrupted retried session is resumed after
an interruption as any other). The retried session counts as a session of the item: it is appended to
`rec["sessions"]` by `session()` and goes through the no-progress counter in `after_session`, with `since` = the first
session's start (progress of either session counts). The first session's end is not counted separately, as today for
an escalated end.

### D5 — Escalation after a retry

When the retried session is escalated for denials, `denied` lists the first session's denials followed by the retried
session's (each `denial_entry` carries its own session ID); the reason stays `permission denied: <tool>`; the question
is the retried session's BLOCKED text, else `denial_question(denied, phase, retried=True)`, which adds "The session was
resumed once to retry the allowed way and was denied again." Exactly one escalation is sent (the first end sent none).
If the retried session ends for another reason that escalates (a question marker, a BLOCKED line), that escalation is
the single one, and it also carries the first session's denials in `denied`.

### D6 — Console and log

- Console (`problem` line, like the other denial lines):
  `! app HO-1: permission denial with a named allowed way (Bash); resuming the session once to retry it`
- Run log: `denial_retry` with team, handover, phase, session, `denials` (denial entries with `reason`).
- The resumed session's end line carries `step="denial retry"` (as `owner answer` does today).
- `session_end` unchanged (the first end keeps its `waiting_for_owner` raw outcome in the log; its record entry stays
  as today). Assumption: the item's record is not rewritten for the first session; the console and the log show the
  retry, which is what the owner needs to see.

### D7 — Temp rule ignores text

Before matching temp paths in a shell command, `temp_rule` removes:

- heredoc bodies: after a line containing `<<[-]?\s*(['"]?)(\w+)\1`, the lines up to the line equal to the word
  (stripped, tab-stripped for `<<-`); the opening line itself (with its redirect) stays and is still checked;
- the quoted value of a `-m` / `--message` / `--message=` argument (single- or double-quoted, the first token after the
  flag), and an unquoted single token after it.

The PowerShell here-string `@' … '@` body is removed the same way. Everything else is unchanged; `cat > /tmp/x <<EOF`
is still denied by the first line. Assumption: other text-only mentions (e.g. `echo "/tmp"`) stay denied — a narrow
fix for the two forms seen, without making the rule guess at intent.

## Risks / Trade-offs

- A retry costs one more resumed session (minutes) before the owner is asked when the retry does not help. Accepted:
  that is the handover's trade, and it is bounded at one.
- A session that ended for an unrelated legitimate reason (as in the finding) is resumed once and told to retry; it
  may just report again and end. That end has no new denial, so it gets its normal outcome — no escalation, which is
  right, since the owner had nothing to decide.
- Matching by input prefix (no ID) could pair a denial with the wrong identical command; both would then be hook
  denials of the same text, so the result is the same.

## Migration

None: no configuration or state change. Older markers without `tool_use_id` / `reason` match by tool and input; the
reason then comes from the rule (`temp_reason` with the session temp dir, `DISCARD_REASON`, `STOP_REASON`).
