# Proposal: the reviewer team kind is generic — what a reviewer checks comes from the configuration

Handover: **HO-20261202-vhaw** (product backlog item RB-045, owner's request of 2026-12-02). Builds on the unreleased
change `reviewer-team-kind` (RB-044, HO-20261202-c4gq) and ships in the same release.

## Why

The owner wants the reviewer kind to be *any* reviewer — QA today, UI/UX or security later: a team that does not do
the work itself but reviews the job done, with what it reviews set up in settings and prompts. Today the engine
hard-codes the subject of review: `prompts.verdict_prompt` asks "does it do what the task asks, do the tests really
test it (not weakened or rewritten to pass), is anything skipped or left out?", workflow profiles have no reviewer
template, and the configuration forbids two reviewers of one technical team. A pipeline cannot say what its reviewer
checks, and a second reviewer would get the same test question.

## What Changes

- **The engine keeps only the mechanics of review**: read-only rules, the review request (task, repository, commit
  range, round, previous reasons, the rules the work had to follow), the verdict format `Verdict: accepted|rejected`,
  the return on rejection and the rounds limit. No subject (tests, QA, UI, security) is named by engine texts.
- **Review focus from the configuration.** A reviewer `[[teams]]` entry may set `review_focus` (inline text) or
  `review_focus_file` (a UTF-8 file, relative to the configuration file) — one of the two. Without one, the reviewer
  team's workflow profile may supply a `review-focus` prompt template. The verdict prompt quotes the focus; the team's
  own `CLAUDE.md` adds detail. With no focus the prompt only says "review the work against the task and the rules it
  had to follow", and `check`, `dry-run` and the start summary warn that the reviewer has no focus.
- **Several reviewers per technical team.** `check` no longer rejects a technical team listed by two reviewers. Every
  reviewer of a team gets its own review request per `done`; the task reaches the sender's review only when every
  reviewer has accepted the latest `done`; every verdict is commented on the task and quoted to the sender; when any
  reviewer rejects, the task is returned **once**, after every reviewer of that `done` has answered, naming all
  rejections; rounds and the rejection limit are counted per reviewer. A restart neither loses nor repeats a request
  of any reviewer.
- **Reporting.** `dry-run` and the start summary show every reviewer of a team with the source of its focus, e.g.
  `Review: app -> qa (focus: qa-focus.md, up to 3 rounds), security (focus: inline, up to 3 rounds)`; the forecast
  predicts one verdict step per reviewer.
- **Docs**: README "Reviewer team" and `radark/README.md` show two reviewers (`qa`, `security`) with different focus;
  the configuration reference lists the new keys and the `review-focus` template; the sandbox's `qa` team gets a
  focus file.
- A pipeline without a reviewer behaves exactly as today; a pipeline with one reviewer and no focus behaves as RB-044
  except the verdict prompt's wording (generic instead of the test question) and the warning.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `harness-dispatcher`: Configuration (focus keys, several reviewers allowed, warning), Review request after a
  finished task (one request per reviewer), Reviewer sessions (generic verdict prompt with the configured focus),
  Review gate (every reviewer), Rejected verdict (one return after all answered, rounds per reviewer), Read-only
  reviewer sessions (reviewer sessions of one repository one at a time), Reporting and predicting the review step
  (every reviewer and its focus source).

## Impact

- Code: `radark/config.py` (keys, validation, `reviewers_of`, review map to lists, summary/warnings),
  `radark/workflow.py` (optional `review-focus` template), `radark/prompts.py` (generic verdict prompt with focus,
  subject-free request body, one return body for several rejections), `radark/select.py` (gates per reviewer),
  `radark/__main__.py` (requests per reviewer, verdict processing, one return per round, dry-run/status lines),
  `radark/forecast.py` (one verdict step per reviewer), `radark/sandbox/make_sandbox.py`, README, `radark/README.md`.
- Hub: only existing `ho` commands; nothing is asked of `radark-handover`.
- Tests: new tests per the handover's checks; RB-044 tests that assert the hard-coded test question or the
  "reviewed by two reviewers" error are adjusted (named in tasks).
