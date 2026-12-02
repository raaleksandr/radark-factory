# Proposal: how strict a reviewer's read-only rule is, is set per reviewer team

Handover: **HO-20261202-liws** (product backlog item RB-046, owner's request of 2026-12-02). Builds on the released
changes `reviewer-team-kind` (RB-044) and `generic-reviewer-team` (RB-045, v0.11.0).

## Why

The owner: some reviews must be strict, others need not be, and this must be set up for each team separately —
nothing about a reviewer's strictness may be hard-coded in the engine. Today (v0.11.0) every reviewer gets one fixed
read-only rule: in the reviewed repositories only git log/show/diff/blame/status and file reads; any other check only
in a `git clone` in the session temp directory or the reviewer's folder (`radark/hooks/guard.py` rule `readonly`,
`READONLY_RULES` in `radark/prompts.py`). A reviewer whose instructions name read-only checks that run in place (a
ledger `--check`, a drift summary script) is denied on every such call, several times per session, although the
before/after repository comparison would catch any write anyway.

## What Changes

- **Per-reviewer read-only mode.** A `[[teams]]` entry of kind `reviewer` may set `readonly = "strict" | "checks"`
  and, with `"checks"`, `readonly_allow = ["<command prefix>", …]`: commands that may also run **in** a reviewed
  repository. No setting means `"strict"`, which behaves exactly as v0.11.0. Configuration errors (exit 2, also from
  `check`): either key on a non-reviewer, an unknown mode, `readonly_allow` with `"strict"`, `"checks"` without a
  non-empty `readonly_allow`, an entry that is empty or contains shell operators.
- **The guard follows the mode.** In `"checks"` mode a shell segment that works in or names a reviewed repository is
  allowed when it is read-only (as today) **or** its words start with the words of an allow entry. A near miss (a
  different word, a longer word) is denied; output redirection and commands outside the list (`git commit`, an
  editor, a script not listed) stay denied; file writes (`Write`, `Edit`, `NotebookEdit`) are unchanged. The denial
  reason names the allowed commands. The before/after comparison of the reviewed repositories stays for every mode
  and still voids a verdict on any change.
- **The prompt follows the mode.** The read-only paragraph of the verdict and act prompts of a reviewer is built from
  its setting: strict — the v0.11.0 text; checks — the same rules plus the list of commands it may run in place.
- **Reporting.** `check`, `dry-run` and the start summary show each reviewer's mode:
  `Review: app -> qa (focus: qa-focus.md, up to 3 rounds, readonly: checks, 2 allowed), security (focus: inline, up to
  3 rounds, readonly: strict)`.
- **Plain read-only pipelines.** They are already judged per segment since RB-044 (`git status --porcelain | wc -l`,
  `git diff --name-only | grep …` pass in strict mode); this change keeps that and adds regression tests for it.
- **Docs**: `radark/README.md` "Reviewer team" (the two keys, two reviewers with different modes), configuration
  table; `README.md` one sentence; neutral names only.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `harness-dispatcher`: new requirement "Read-only mode per reviewer" (keys, validation, guard behaviour per mode);
  modified "Reviewer sessions" (the read-only paragraph follows the mode), "Read-only reviewer sessions" (allowed
  commands in checks mode, the comparison for every mode), "Reporting and predicting the review step" (the mode in
  the review line).

## Impact

- Code: `radark/config.py` (keys, validation, `review_lines`), `radark/runner.py` (the mode and the allow list to the
  hooks' environment), `radark/hooks/guard.py` (allow-list matching, reason), `radark/prompts.py` (`READONLY_RULES`
  becomes a function of the team's setting), `radark/__main__.py` (callers), README, `radark/README.md`, the sandbox's
  reviewer example.
- Hub: no `ho` change; nothing is asked of `radark-handover`.
- Compatibility: a configuration without the keys behaves as v0.11.0; only the `Review:` line gains
  `readonly: strict`, so the tests that assert that line exactly are adjusted (named in tasks).
