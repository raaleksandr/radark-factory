# Proposal

Handover: **HO-20261129-c3sm** (backlog item RB-037, from `radark-product`): a session resumed after an owner answer
gets the handover, the phase, what is still undone and the goal.

## Why

When a session escalated to the owner and the owner answers (`ho respond` / `ho decline`), the dispatcher resumes that
session with little more than the answer. A resumed session can then read the narrow answer as the end of its work
and stop, although later steps of its phase are still ahead; the owner has to answer a second time with an explicit
"continue". One answer must be enough.

**Today's resume path (checked first, as the handover asks).** The owner-answer prompt is built in
`Dispatcher.resume_with_answer` (`radark/__main__.py`, around line 1077) by `prompts.owner_resume_message`
(`radark/prompts.py`, around line 724), followed by the parallel note. It contains only:

- `You stopped to wait for the owner (<escalation reason>).` and, when the session asked one, `Your question: <JSON>`;
- for an answer: `The owner answered:` with the answer quoted, then `Record it in the change as the owner's decision
  and continue.`;
- for a refusal: `The owner declined:` with the reason quoted, then `Do not do that part. Record the refusal in the
  change (design or tasks notes) and continue with the rest of the phase without it.`;
- the parallel-sessions note when other sessions run.

It names neither the handover ID, nor the phase, nor what is left, nor the goal. When the session cannot be resumed,
the fallback is a fresh phase prompt (`work_prompt`, which names handover and phase) plus `prompts.owner_fresh_note`
(the reason, the question and the answer, `Take this into account`).

Other resume paths and whether they share it:

- **Product-triage answer** (`Dispatcher.triage` with `prompts.resume_message`, around lines 1362 and 621): a
  separate builder with the same gap (the question and the product answer or the default answer, `continue`,
  nothing else). Same risk, so it gets the same context (design D5).
- **After a time limit or an interruption** (sleep, crash, dispatcher stopped, owner stop;
  `prompts.timeout_resume_message`): a separate builder that already names the handover and the phase, tells the
  session to continue the phase and repeats the phase's closing. Unchanged (design D5).
- **Wrap-up resumes** (last time limit, end time, owner wrap-up): they ask the session to save and stop; they must
  not get a "continue to the end" line. Unchanged.
- **Usage limit:** not a resume; the item starts again with the full phase prompt. Unchanged.

## What Changes

- The prompt of a session resumed after an **owner answer or refusal** carries, after the answer, a short work-context
  block:
  1. the handover ID and its title;
  2. the phase (e.g. `apply`);
  3. what is still undone: the unchecked tasks of the change's `tasks.md` when the item's profile has an artefact
     directory and the file exists (a bounded number of lines, the rest counted), otherwise a short instruction to
     re-read the handover and its history (`ho show <ID>`) and finish the phase;
  4. a pointer to the run's goal file when the run has a goal (its path only, not the text);
  5. a clear line that the answer resolves the question only and the session must continue the phase to its end,
     followed by the phase's usual closing (e.g. `ho done` for apply).
- The fresh session started when the escalated session cannot be resumed gets the same block after its owner note.
- A session resumed with a **product-triage answer** gets the same block.
- A run without a goal gets no goal pointer and no error; a phase without `tasks.md` gets the re-read instruction.
- Docs (`radark/README.md`, owner workflow) describe what the resumed session is told.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `harness-dispatcher`: a new requirement for the work context of a session resumed with an answer (owner answer,
  owner refusal, product-triage answer).

## Impact

- `radark/prompts.py`: a new block builder used by the owner-answer, owner-fresh and triage-answer prompts.
- `radark/__main__.py`: `resume_with_answer` and `triage` pass the candidate, the undone tasks and the goal path.
- `radark/workflow.py`: reading the unchecked tasks of an artefact's `tasks.md` (next to the existing checked count).
- Tests: `radark/tests/test_escalation.py`, `radark/tests/test_prompts.py`, `radark/tests/test_workflow.py`; fake
  `ho` and `claude`, temporary folders only.
- `radark/README.md`. No configuration, CLI, state or run-log format change.
