# Design: the reviewer team kind is generic

Handover: HO-20261202-vhaw (RB-045). Builds on `reviewer-team-kind` (RB-044, HO-20261202-c4gq, archived, not
released); both ship in one release, so the run-time state written by RB-044 never reached an installed pipeline.

## Context

- `prompts.verdict_prompt` is core-owned (no profile template) and asks a test-quality question;
  `prompts.review_request_body` is already subject-free ("Review its work read-only and answer with a verdict").
- `config._check_reviews` rejects a technical team listed by two reviewers; `Config.reviewer_of(team) -> Team | None`
  and `Config.review_map() -> {worker: reviewer}` carry the one-reviewer assumption into `select.review_gates`,
  `Dispatcher.request_reviews`, `process_verdicts`, `reject` and `forecast`.
- Per-task state caches one `rec["review"] = {request, reviewer, round, range, sent, verdict, waits}`.
- The hub is the source of truth for the cycle: review requests (`ho list --from <worker>`, tag `review`, ref the
  task, `to` the reviewer) and verdict comments on the task (`Reviewer <V> verdict (round <n>, <request>): …`), each
  already filtered by reviewer. So most of the multi-reviewer logic is iterating a list instead of a single value.
- The scheduler already marks every repository a running reviewer session reads as busy and skips a reviewer
  candidate whose read-only repositories are busy, so two reviewers of one repository never run together.

## Goals / Non-Goals

Goals: focus from configuration (inline text, file, profile template), a generic verdict prompt, a warning for a
reviewer without focus, several reviewers per technical team (requests, gate, one return per `done`, rounds per
reviewer, restart safety), reporting of every reviewer with its focus source, docs and sandbox.

Non-goals: a reviewer of `product` teams; per-task choice of reviewers (every reviewer of the team reviews every
`done`); ordering or dependencies between reviewers (they review the same `done` independently); any change to `ho`.

## Decisions

### G1. Where the focus is configured

On the reviewer `[[teams]]` entry, one of:

```toml
review_focus = "Check that every new behaviour has a test that fails without it, and that no test was weakened."
# or
review_focus_file = "reviewers/security-focus.md"   # relative to the configuration file; UTF-8, non-empty
```

Fallback when neither key is set: an optional `review-focus` prompt template of the reviewer team's workflow profile
(`<profile dir>/<profile>/review-focus.md`, an override file of a built-in profile or a file of a user profile). The
built-in profiles ship no `review-focus` template, so a reviewer without either key has **no focus**.

Two keys instead of one key "text or path" (the handover's example): a value that happens to look like a path would
be ambiguous, and a missing file must be an error, not silently used as text. Errors (exit 2, also from `check`):
either key on a non-reviewer team; `review_focus` not a non-empty string; both keys set; the file missing, unreadable
as UTF-8 or empty (`team 'security': review_focus_file '<path>' does not exist`).

The file is read at load (validation) and again each time a verdict prompt is built, so the owner can sharpen the
focus during a run; if the second read fails, the text read at load is used and a problem is printed. A focus file
is plain text, not a template (`$` needs no escaping). The profile template is a `string.Template` with the usual
variables (`$handover`, `$title`, `$team`, …) and is validated like every template.

**Alternative considered: a `verdict` template in workflow profiles** (the whole verdict prompt or the review request
as a profile template). Not chosen as the primary mechanism: a profile describes a work process and is often shared
by teams, while the focus belongs to one reviewer — two reviewers (`qa`, `security`) would need two profiles that
differ only in one paragraph, and an overridable full verdict prompt would let a configuration drop the read-only
rules or the verdict format that the dispatcher's mechanics rely on. The `review-focus` template keeps that door
open in a safe form: a profile supplies only the focus paragraph, the engine keeps the mechanics. Precedence: team key
before profile template, because the team entry is the more specific setting.

### G2. Generic verdict prompt

`prompts.verdict_prompt(c, *, task, repo, focus: Focus | None, …)` where `Focus = (text, source)`:

- Always: "Check the work against the task and the rules it had to follow (the instructions named in the request)."
- With a focus: "What this review checks (your review focus, from <source>):" followed by the focus quoted
  (`> ` lines), then "Your own instructions (`CLAUDE.md` in your folder) add detail."
- Without a focus: only the first sentence and the `CLAUDE.md` sentence.
- Read-only rules, "do not act on the task's handover", the answer format and the decision-request line stay as
  today. The removed sentence is "does it do what the task asks, do the tests really test it (not weakened or
  rewritten to pass), is anything skipped or left out?".
- `review_request_body` and `review_return_body` keep naming no subject; the request does **not** carry the focus
  (each reviewer's request goes to that reviewer only, and its prompt has the focus; keeping the hub text free of the
  configuration avoids stale copies when a focus file changes).
- A test asserts that the verdict prompt without a focus, the request body and the return body contain none of the
  words `test`, `QA`, `security`, `UI`, `UX` (case-insensitive, whole words; `ho` command text excluded).

### G3. Several reviewers

- `Config.reviewers_of(team) -> list[Team]` in configuration order; `Config.review_map() -> {worker: [reviewer, …]}`.
  `reviewer_of` is removed (internal; all callers move to the list). `_check_reviews` drops the two-reviewer error and
  keeps the others.
- **Requests** (`request_reviews`): for each record whose worker has reviewers and phase `done`, for **each** reviewer
  `V` without a request (from the worker, to `V`, tag `review`, ref the task) created after the worker's latest
  `done`, send one. The check is per reviewer, so a crash after `qa`'s request and before `security`'s sends only
  `security`'s on restart. `round` for `V` = 1 + the number of earlier requests to `V` for the task; `previous` =
  `V`'s own last request range and `V`'s own last verdict reasons.
- **State cache**: `rec["reviews"] = {reviewer: {request, round, range, sent, verdict, waits}}` replaces
  `rec["review"]`. A record that still has the RB-044 key is read as `{review["reviewer"]: review}` (only sandbox runs
  can have it; cheap to keep, removed in a later release).
- **Verdict processing** (`process_verdicts`, `record_verdict`) loops over every (worker, reviewer) pair; each verdict
  is commented on the task and the request closed exactly as today. It no longer returns the task itself.
- **Settling a round** (new step `settle_reviews`, after `process_verdicts`, each loop iteration and after a reviewer
  session): for a task whose worker's latest `done` at `t` has, for **every** reviewer, a verdict comment newer than
  `t`, and at least one is `rejected`:
  - nothing to do when a `return` to the worker newer than `t` is already on the task, or the task is escalated
    (both read from the hub / records — restart-safe, one return per `done`);
  - the task is closed or its sender is not a configured team: verdict comments only, `status` shows
    `rejected by qa, security; waits for <sender>` (as RB-044 for one reviewer);
  - any rejecting reviewer `V` whose rejected verdicts on the task (all rounds) reach `V.review_rounds`: escalate
    the task to the owner (reason `reviewer security rejected 2 times`; question quotes every rejecting reviewer's
    last reasons);
  - otherwise one `ho return <task> --to <worker> --team <sender>` with `review_return_body(rejections)`, which lists
    each rejecting reviewer with its round and reasons; record phase → `apply`; log `review_return` with the list.
- **Rounds limit per reviewer counts rejections, not requests**: with several reviewers a reviewer that accepted is
  asked again after another reviewer's rejection, so its round number grows without it rejecting. For a single
  reviewer this equals RB-044's rule (each round after the first exists only because the previous one was rejected).
- **Waiting for all before the return** (the handover: "the task goes to the sender's review only when every reviewer
  has answered … one return naming all rejections"): a rejected reviewer does not short-circuit an open review. If
  the other reviewer stalls or is escalated, the task stays gated and is not returned until that review resolves;
  this is the "no pass-through" rule of RB-044 applied to every reviewer. Assumption recorded; the alternative
  (return at the first rejection, cancel the other requests) wastes no reviewer time but gives the technical team
  incomplete feedback and costs a round per reviewer.
- **Gate** (`select.review_gates`): one entry per reviewer that has not accepted the latest `done`; the task is gated
  while any entry exists. `gate_text` already joins entries with `; ` — e.g. `waits for the reviewer's verdict (qa,
  HO-…, requested; security, missing)`. The sender's prompt quotes every verdict of every reviewer (already so).
- **Concurrency**: unchanged code; the existing busy-repository rule already runs two reviewers of one repository one
  after the other, which keeps the read-only backstop attributable. A test pins it.

### G4. Reporting

- `config.review_lines(cfg)` → one line per reviewed team:
  `Review: app -> qa (focus: reviewers/qa-focus.md, up to 3 rounds), security (focus: inline, up to 2 rounds)`;
  sources: `focus: <review_focus_file as written in the configuration>`, `focus: inline`, `focus: profile <name>`,
  `no focus`.
- `config.review_notes(cfg)` (printed by `check`, `dry-run`, the start summary) gains
  `Warning: reviewer team 'qa' has no review focus (review_focus, review_focus_file or a review-focus template in its
  profile); it reviews only against the task and the rules the work had to follow`.
- Forecast: a reviewed team's `done` adds one review request per reviewer; each verdict step is assumed accepted; the
  sender's `to_review` is added after the last reviewer's predicted verdict (`accepted; product reviews` on the last,
  `accepted; waits for security` on the others).

### G5. Docs and sandbox

- `radark/README.md` "Reviewer team": an example with `qa` (`review_focus_file`) and `security` (`review_focus`) both
  reviewing `app`, the precedence of focus sources, the warning, one return per `done`, rounds per reviewer; the
  configuration table lists `review_focus`, `review_focus_file`, drops "one reviewer per technical team" and "a team
  reviewed twice"; the template table lists the optional `review-focus` template. README.md's short paragraph says the
  reviewer is generic and the focus is configured.
- Sandbox `--reviewer`: `qa` gets `review_focus_file = "qa-focus.md"` next to the sandbox configuration (neutral text
  about tests of `app`); `qa`'s `CLAUDE.md` loses the duplicated test wording.

## Risks / Trade-offs

- **Waiting for every reviewer** can delay a return when one reviewer is slow → accepted (see G3); `status` shows
  which reviewer the task waits for.
- **More reviewer sessions per `done`** (one per reviewer, sequential per repository) → the owner chose several
  reviewers; each is configured explicitly.
- **Focus file edited mid-run** changes later prompts only; the hub keeps no copy (G2), so a verdict's basis is the
  focus at the time of its session — acceptable, documented.
- **State key rename** (`review` → `reviews`) → read fallback for RB-044 sandbox state (G3).

## Migration Plan

None for released pipelines (RB-044 is unreleased). RB-044 configurations stay valid: no focus → a warning and the
generic prompt. Rollback: remove the extra reviewer or the focus keys.

## Open Questions

None blocking. Assumptions recorded: two keys instead of "text or path" (G1); the request does not carry the focus
(G2); the return waits for every reviewer (G3); the rounds limit counts rejections (G3).
