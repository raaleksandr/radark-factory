# Tasks

Handover: HO-20261129-c3sm (RB-037). Archiving the change and syncing its specs are a separate phase after the author
closes the handover; they are not tasks of this change.

Constraint from the handover: running pipelines must not be disturbed — no reinstall, no change to the installed
version, no writes to any real run directory or hub; tests run in temporary folders only, with the fake `ho` and
`claude`. Commits stay local (no push, tag or release).

## 1. Undone tasks

- [x] 1.1 Add `undone(repo, artefact) -> list[str] | None` to `PlainChecks` (None) and `DirChecks` (unchecked checkbox
      lines of `tasks.md`, same checkbox rule as `tasks()`, None when missing or unreadable) in `radark/workflow.py`
      (design D2); verify with unit tests in `radark/tests/test_workflow.py` (mixed boxes, `- [ x]` done, missing file)

## 2. Work-context block

- [x] 2.1 Add `prompts.work_context(...)` in `radark/prompts.py` (design D1–D4): handover ID and title, phase, undone
      list (at most 15 lines of at most 200 characters, then `... and N more`) or the re-read instruction, the goal
      path line only when given, the continue-to-the-end line (refusal wording when declined) and `_closing`; verify
      with `radark/tests/test_prompts.py` (with/without goal, with/without tasks, over 15 tasks, decline wording)
- [x] 2.2 Append it in `owner_resume_message`, after `owner_fresh_note` in the fresh fallback, and in `resume_message`
      (triage), passing the needed values; update the existing `test_owner_resume_messages` and any golden prompt
      files in `radark/tests/golden`; `python -m pytest radark/tests/test_prompts.py` passes

## 3. Dispatcher wiring

- [x] 3.1 In `Dispatcher.resume_with_answer` and `Dispatcher.triage` (`radark/__main__.py`) compute the undone lines
      from the team's profile checks and the record's change, and the goal path from `self.goal` (design D6); verified
      by the tests in group 4
- [x] 3.2 Leave `timeout_resume_message` and the wrap-up messages unchanged (design D5); verify an existing
      time-limit resume test still passes unchanged

## 4. Tests (fake `ho` and `claude`, temporary folders only)

- [x] 4.1 In `radark/tests/test_escalation.py`: an escalated apply session with a change whose `tasks.md` has two
      unchecked tasks, in a goal run; the owner responds; assert the resume prompt (from the fake `claude` call)
      contains the answer, the handover ID, `apply`, both unchecked tasks, the goal file path and the continue line
- [x] 4.2 The same without a goal: no goal line, no error; and a `plain`-profile item (no `tasks.md`): the re-read
      instruction with `ho show <ID>`
- [x] 4.3 Decline and the fresh fallback (`test_failed_resume_falls_back_to_fresh_session`) carry the block; a
      triage-answer resume carries the block
- [x] 4.4 Run the full suite `python -m pytest radark/tests`; all pass; a failing or flaky test is handled per hub
      `AGENTS.md` §10 and reported in the `ho done` message

## 5. Docs and report

- [x] 5.1 `radark/README.md`, owner workflow section: say what the resumed session is told (answer, handover, phase,
      undone tasks, goal pointer, continue to the end), and the same for a triage answer; neutral examples only
- [x] 5.2 Check the diff holds nothing private (no owner paths, pipeline or product names, hub or run excerpts);
      commit locally citing HO-20261129-c3sm
- [ ] 5.3 `ho done HO-20261129-c3sm -m "..."` naming today's resume-path finding (proposal), what the new prompt
      contains, the change name, the commits and the test counts; then `ho sync`

## Workflow follow-up

- Archive the change and sync the `harness-dispatcher` spec in the archive phase, after the author closes the handover.

## Implementation notes

- `undone()` treats a box as done only when it holds `x` (any case, surrounding spaces allowed, so `- [ x]` is done);
  every other box (`[ ]`, `[]`, `[~]`) is open. The existing checked count (`CHECKED_RE`, progress detection) is
  left as it was: changing it is outside this change.
- No golden prompt file covers the answer-resume messages (`radark/tests/golden` holds the phase prompts only), so
  none needed an update.
- The triage path takes the change name from the item record when the candidate has none, so a triage answer in
  apply lists the undone tasks too.
