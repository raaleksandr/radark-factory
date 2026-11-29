## ADDED Requirements

### Requirement: Answer resume carries the work context
When the dispatcher resumes a session with an answer to its question — the owner's answer or refusal on an escalation, or a product-triage answer — the message SHALL carry, after the answer, a short work context: the handover ID and title, the phase, what is still undone, a pointer to the run's goal when the run has one, and a line that the answer resolves the question only and the session must continue the phase to its end, followed by how the phase ends. What is still undone SHALL be the unchecked tasks of the item's `tasks.md` when the item's workflow profile has an artefact directory and the file exists (a bounded number of lines, the rest counted); otherwise the message SHALL tell the session to re-read the handover and its history and finish the phase. The goal pointer SHALL name the goal file, not its text; a run without a goal SHALL get no goal pointer. The same context SHALL be added to the fresh session started when the escalated session cannot be resumed. Resumes after a time limit or an interruption and wrap-up resumes SHALL keep their own messages.

#### Scenario: Owner answers an apply session
- **WHEN** an `app` session in the apply phase of `HO-1` escalated, its change `retry-button` has tasks 2.1 and 3.1 unchecked, the run has a goal file, and the owner runs `ho respond` with "yes, push to the feature branch"
- **THEN** the resumed session's message contains the answer, `HO-1`, the phase `apply`, the unchecked tasks 2.1 and 3.1, the goal file's path, and the line to continue the phase to its end

#### Scenario: Run without a goal
- **WHEN** the same answer arrives in a run started without a goal
- **THEN** the message carries the handover, the phase and the undone tasks, no goal pointer, and the resume works as usual

#### Scenario: Phase without tasks.md
- **WHEN** the escalated session worked in a phase or profile without a `tasks.md` (the `plain` profile, or propose before the change exists)
- **THEN** the message tells the session to re-read the handover and its history (`ho show HO-1`) and finish the phase

#### Scenario: Owner declines
- **WHEN** the owner declines with a reason
- **THEN** the message carries the refusal, the same work context, and the line to continue the rest of the phase without that part

#### Scenario: Fresh session after a failed resume
- **WHEN** the escalated session cannot be resumed
- **THEN** the fresh phase session's prompt carries the owner's answer and the same work context

#### Scenario: Product-triage answer
- **WHEN** product triage answers a question of `app` in the apply phase of `HO-1`
- **THEN** the resumed session's message carries the answer and the same work context

#### Scenario: Time-limit resume unchanged
- **WHEN** a session is resumed after a time limit or an interruption
- **THEN** its message is the time-limit or interruption message as before, without the answer context
