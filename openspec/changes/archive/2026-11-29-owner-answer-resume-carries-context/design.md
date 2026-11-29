# Design

## Context

See proposal.md (Why) for the current resume path and the other resume paths. Relevant facts:

- `resume_with_answer` already builds a `Candidate` (`answer_candidate`: handover, title, phase, change) and has the
  item record (`rec["change"]`).
- The item's workflow profile decides whether there is an artefact directory (`DirChecks`, `openspec/changes/{name}`
  for `openspec`); the `plain` profile has none and no `tasks.md`.
- The goal is known as `self.goal` (with `.path`) during a goal run; `goal_for(team)` gives its text to the product
  team only.
- `prompts._closing(c, profile)` renders how the phase ends; the time-limit resume already repeats it.

## Goals / Non-Goals

**Goals:** one owner answer is enough to finish the phase; the resumed prompt stays short (pointers and the undone
list, not whole documents); the same block on every resume that answers a question.

**Non-Goals:** changing the time-limit, interruption or wrap-up resume prompts; changing escalation, triage or
progress rules; showing the full resume prompt in dry-run (dry-run keeps its one-line summary).

## Decisions

### D1 — One block builder, `prompts.work_context(...)`

A pure function in `radark/prompts.py` takes the candidate (handover, title, phase), the undone task lines (or None),
the goal path (or None), whether the answer was a refusal, and the profile, and returns the block, e.g.:

```
You are working on handover HO-1 "Show the retry button" in the apply phase.
Still undone in tasks.md of change `retry-button`:
- [ ] 2.1 ...
- [ ] 3.1 ...
Owner's goal for this run: `<goal file path>` (read it if you need the context; your handover sets your task).
The answer resolves your question only; it is not the end of the work. Continue the apply phase of HO-1 to its
end. <closing of the phase>
```

It is appended to `owner_resume_message`, to the fresh fallback (after `owner_fresh_note`) and to `resume_message`
(triage). One builder keeps the three paths the same. Alternative — extend each message separately: rejected, the
paths would drift.

### D2 — Undone list from `tasks.md`

A new `DirChecks.undone(repo, artefact) -> list[str] | None` next to `tasks()` returns the unchecked checkbox lines,
stripped (the same checkbox rule as the checked count: a box holding only `x`, any case and spacing, is done;
everything else is open). `PlainChecks.undone` returns None. None (no artefact directory, no change name, no file,
unreadable) or an empty list gives the instruction "Re-read the handover and its history (`ho show HO-1`) and finish
the phase." instead of a list (an empty list: every box is checked but the phase is still not reported). At most 15
lines are listed, then `... and N more unchecked tasks in tasks.md`; each line is cut at 200 characters. The heading
uses the profile's artefact label (`change` for `openspec`).

Assumption (no owner to ask): "undone" means unchecked boxes only; notes under the tasks are not shown.

### D3 — Goal pointer for every team, path only

When the run has a goal, the block names the goal file's path for every team, with the note that the handover sets
the task. Reason: the observed case was an apply session of a team whose prompts carry no goal text; a path is short
and lets the session check the larger goal (e.g. the steps after the answered question) without pasting the goal into
every resume. Alternative — product team only (as `goal_for`): rejected, it would miss the observed case. Without a
goal there is no goal line, and the no-goal notice is not repeated either (the existing rule: a session resumed with a
follow-up message does not get it again).

### D4 — "Continue to the end" line with the phase's closing

The last line states that the answer resolves the question only and asks to continue the phase to its end, then the
phase's closing from the profile (`_closing`), so the session knows what "the end" is (`ho done` for apply, a
`CHANGE:` line for propose). For a refusal it says to continue the rest of the phase without that part.

### D5 — Which resume paths get the block

- Owner answer and owner refusal (resumed or fresh fallback): yes (the handover's case).
- Product-triage answer: yes. It is the same situation — a narrow answer resumes a session in the middle of its
  phase — and the handover asks to decide this for paths that share the problem.
- Time-limit and interruption resume: no. It already names handover and phase, says continue the phase and repeats
  the closing; it answers no question, so it does not invite stopping after the answer.
- Wrap-up resumes: no; they ask to stop.
- Usage limit: not a resume (fresh phase prompt).

### D6 — Where the data comes from

`resume_with_answer` passes `cand` (from `answer_candidate`, with `rec["change"]`), the undone lines from the team's
profile checks on the team's repository, and `self.goal.path` when `self.goal` is set. `triage` does the same with
its `cand` and `rec`. `tasks.md` is read at resume time, so the list is current.

## Risks / Trade-offs

- [The prompt grows] → only pointers and at most 15 short lines.
- [A stale or wrong change name in the record] → the file is not found and the re-read instruction is used; no error.
- [A team acts on the goal beyond its handover] → the goal line says the handover sets the task.
- [Golden prompt files in tests change] → update them in the same change (`radark/tests/golden`).
