## 1. Configuration (design G1, G3, G4)

- [x] 1.1 `radark/config.py`: `Team.review_focus` / `review_focus_file` (path resolved against the configuration file's
      directory, the configured spelling kept for display); load errors: either key on a non-reviewer, `review_focus`
      not a non-empty string, both keys set, file missing / not UTF-8 / empty — each naming the team, the key and the
      path (exit 2, also from `check`)
- [x] 1.2 Drop the "reviewed by two reviewers" error from `_check_reviews`; `Config.reviewers_of(team) -> list[Team]`
      (configuration order) replaces `reviewer_of`; `review_map()` returns `{worker: [reviewer, …]}`; move every caller
- [x] 1.3 Focus resolution `config.review_focus(cfg, team) -> (text, source) | None`: team key, else the profile's
      `review-focus` template, else None; the file is re-read on each call, with the load-time text and a printed
      problem as the fallback when the re-read fails
- [x] 1.4 `review_lines`: one line per reviewed team listing every reviewer with its focus source and rounds limit
      (`Review: app -> qa (focus: <file>, up to 3 rounds), security (focus: inline, up to 2 rounds)`, `no focus`);
      `review_notes`: the no-focus warning; shown by `check`, `dry-run` and the start summary

## 2. Workflow profile template (G1)

- [x] 2.1 `radark/workflow.py`: optional template `review-focus` (accepted as an override / user-profile file, never
      required, not shipped by the built-in profiles), validated with the usual variables

## 3. Prompts (G2)

- [x] 3.1 `prompts.verdict_prompt(..., focus)`: generic sentence "against the task and the rules it had to follow",
      the quoted focus with its source when given, the `CLAUDE.md` sentence; remove the test-quality question
- [x] 3.2 `review_return_body(rejections)`: one return listing every rejecting reviewer with its round and reasons
- [x] 3.3 Check `review_request_body`, `VERDICT_FORMAT_REMINDER`, `READONLY_RULES` and the reviewer's act prompt name no
      subject of review

## 4. Several reviewers in the review cycle (G3)

- [x] 4.1 `request_reviews`: one request per reviewer per `done`, checked per reviewer on the hub (restart-safe);
      round and previous reasons per reviewer
- [x] 4.2 State `rec["reviews"] = {reviewer: {...}}`; read an RB-044 `rec["review"]` as `{reviewer: review}`
- [x] 4.3 `process_verdicts` / `record_verdict` over every (worker, reviewer) pair; recording no longer returns the task
- [x] 4.4 New `settle_reviews`: when every reviewer has a verdict for the latest `done` and one rejected — one return in
      the sender's name (skipped when a return newer than the `done` exists or the task is escalated), the rounds
      limit per reviewer counted as its rejections (escalation quoting every rejection), closed task / unconfigured
      sender: comments only and the `status` text naming every rejecting reviewer
- [x] 4.5 `select.review_gates` / `review_state`: one entry per reviewer that has not accepted the latest `done`
- [x] 4.6 `forecast`: one review request and one assumed-accepted verdict step per reviewer; the sender's review after
      the last one
- [x] 4.7 Verdict prompt call site passes the resolved focus

## 5. Tests (`radark/tests/test_reviewer.py`, fakes only)

- [x] 5.1 Focus from `review_focus`, from `review_focus_file` (edited between two prompts → the new text), from a
      profile `review-focus` template; precedence team key over template; config errors of 1.1
- [x] 5.2 No focus: generic sentence, no subject words in the verdict prompt (no focus), request body and return body
      (whole-word check for test, QA, security, UI, UX); the warning in `check`, `dry-run` and the start summary
- [x] 5.3 Two reviewers `qa` and `security` on `app`: both requested per `done`; `product` gated until both accepted and
      its prompt quotes both; one rejection waits for the other verdict, then exactly one return naming the
      rejection(s); both reject → one return with both reasons; rounds per reviewer (`qa` accepts, `security` with
      `review_rounds = 2` rejects twice → escalation); verdict sessions of the two run one at a time
- [x] 5.4 Restart: stopped after `qa`'s request and before `security`'s → only `security`'s is sent; restart after the
      return → no second return
- [x] 5.5 `dry-run` / start summary line with two reviewers and their focus sources; plan with two verdict steps
- [x] 5.6 Adjust only the RB-044 tests that assert the changed behaviour, and name them in the `ho done` result:
      `test_valid_reviewer_config` (`reviewers_of`, list-valued `review_map`),
      `test_review_keys_on_other_kinds_and_two_reviewers` (two reviewers are now valid),
      `test_check_command_shows_the_review_cycle` and `test_dry_run_and_plan_show_the_review_step` (the `Review:`
      line now shows the focus source); every other RB-044 test stays unchanged and green

## 6. Docs and sandbox (G5; public repository: neutral names only)

- [x] 6.1 `radark/README.md` "Reviewer team" with `qa` and `security` reviewing `app` with different focus, focus
      precedence, warning, one return per `done`, rounds per reviewer; configuration table and template table updated
- [x] 6.2 `README.md`: the reviewer kind is generic and its focus is configured
- [x] 6.3 `radark/sandbox/make_sandbox.py --reviewer`: `qa` gets a `review_focus_file`; its `CLAUDE.md` loses the
      duplicated test wording

## 7. Verify and report

- [x] 7.1 Full suite `python -m pytest radark/tests` through `radark-test-slot`, all green; failing or flaky tests per
      `$HO_HUB/AGENTS.md` §10, reported in the result
- [x] 7.2 Sandbox check: `make_sandbox.py <dir> --reviewer`, a second reviewer added by hand, `dry-run` shows both with
      their focus sources
- [ ] 7.3 Commit locally (no push, tag, release or reinstall); `ho done HO-20261202-vhaw -m "<summary, adjusted tests,
      assumptions of design G1–G3>"`, then `ho sync`

## Implementation notes (apply)

- 1.4: the no-focus warning is printed only for a reviewer that reviews at least one team (a reviewer with an empty
  `reviews` only handles handovers addressed to it and has no verdict sessions; it keeps its RB-044 note). `dry-run`
  prints the warning once, in the start summary it begins with.
- 4.4: a settled `done` is remembered in the record (`review_settled`, the `done` time) so the comments-only case
  (closed task, unconfigured sender) prints its line once; the hub check (a return to the worker newer than the
  `done`) is what makes the one return restart-safe.
- 4.6: predicted review requests are named `<task>/review/<reviewer>`.
- 5.6: besides the four tests named there, `test_rejected_verdict_returns_the_task_and_the_next_done_is_reviewed_again`
  reads the round from the renamed state key (`reviews["qa"]` instead of `review`, design G3); the module constant
  `REVIEWS` of the test file became list-valued.
