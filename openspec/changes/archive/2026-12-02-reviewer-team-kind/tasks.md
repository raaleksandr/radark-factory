# Tasks

Handover: HO-20261202-c4gq (RB-044). Archiving the change and syncing its specs are a separate phase after the author
closes the handover; they are not tasks of this change. `ho done` is the last step of apply.

Constraints from the handover: tests use the fake `ho` and `claude` and temporary folders only; commits stay local
(no push, tag, release or reinstall); nothing private lands in the repository (no owner paths, product names, hub or
run excerpts or real handover IDs); examples use `product`, `app`, `backend`, `qa`. No `ho` change is needed (design
R2); if apply finds one is (for example `ho return` refused on a done part, design Risks), send a handover to
`radark-handover` and say so in the result.

## 1. Configuration

- [x] 1.1 `config.py`: `KINDS` gains `reviewer`; `Team.reviews: list[str]`, `Team.review_rounds: int = 3`; validation
      of design R1 (unknown / non-technical reviewed team, two reviewers of one team, keys on a non-reviewer,
      `review_rounds` < 1 or not an integer); `Config.reviewer_of(team)`; start summary shows `reviews ...` and a
      `Review: app -> qa (up to 3 rounds)` line
- [x] 1.2 `check` reports the same errors (it already loads the configuration; add a test that it names the key);
      a reviewer with empty `reviews` is a note
- [x] 1.3 Unit tests `radark/tests/test_config.py` (or a new `test_reviewer_config.py`): valid `product`/`app`/`qa`
      config; each error of 1.1 with exit 2 and the message naming team and key; pipeline without a reviewer loads
      as before

## 2. Review request (dispatcher step)

- [x] 2.1 `prompts.review_request_body` and title `Review: <task title>` (design R2, R4); commit range from the
      record's first snapshot `base` (fallback rules of R4); round > 1 adds the range since the previous round and the
      previous rejection's reasons
- [x] 2.2 `Dispatcher.request_reviews()`: for each record of a reviewed team in phase `done` whose latest `done` has no
      later review request from that team referencing the task (from `ho list --from`), `ho new --team W --to V
      --expects response --tag review --ref <task>` (no `--auto-close`), `ho sync`, record cache `rec["review"]`, log
      `review_requested`; called before selection in the loop, in `--once`, and after a worker session's `hub_phase`
- [x] 2.3 `hub.py`: `comment(id, team, body)` and `return_part(id, to, team, body)` wrappers; fake `ho` gains
      `return` (state `returned` for the target, a `return` event with `target`, item back in its `action_required`,
      `to_review` dropped for the sender)

## 3. Selection

- [x] 3.1 `select.work_phase`: kind `reviewer` → `verdict` for a review request from a team it reviews, else `act`;
      `Candidate.phase` and `prompts.phase_prompt` accept `verdict`
- [x] 3.2 `select.is_review_request(item/show, records)` (tag `review` + ref to a task whose record team is the
      sender); such handovers yield no `review` candidate for the sender team
- [x] 3.3 `select.review_gates(...)` (design R6) and gating of the sender's `review` candidate; states `missing`,
      `requested`, `answered`, `rejected`, `escalated`; computed in the loop, `dry-run`, `status` and plan from the
      shows and `ho list --from` results already fetched
- [x] 3.4 Unit tests in `radark/tests/test_review_gate.py`: gate shut for each state; open after an accepted verdict
      newer than the latest done; an accepted verdict older than a later done does not open it; recipients without a
      reviewer never gated; a review request answered by `qa` is not a `review` candidate of `app`

## 4. Verdict and return

- [x] 4.1 `select.parse_verdict(body)` (first non-empty line, marks as `DECISION_LINE`, any case) → `accepted` /
      `rejected` / None; unit tests
- [x] 4.2 `Dispatcher.process_verdicts()`: for each open review request answered by its reviewer: verdict comment on
      the task as W (skipped if a comment for this request ID exists), close the request as W, `ho sync`, log
      `review_verdict`; missing verdict → `ho return` to V once, second time escalate (`review without a verdict`);
      reviewer `decline` → escalate (`reviewer declined the review`)
- [x] 4.3 Rejected (design R5): configured sender and task not closed → `ho return <task> --to W --team <sender>` with
      the reasons; round = `review_rounds` → escalate the task to the owner instead; unconfigured sender or closed task
      → comment only; status line
- [x] 4.4 Sender's review prompt: `Independent review` block quoting every verdict of the task (reviewer, round,
      reasons); `prompts.verdict_prompt` (design R8); act prompt for a reviewer adds the read-only rules

## 5. Read-only enforcement

- [x] 5.1 `runner.py`: for a reviewer session set `HARNESS_READONLY` (reviewed repositories) and `--add-dir` each;
      `NotebookEdit` joins `GUARDED_TOOLS`
- [x] 5.2 `hooks/guard.py`: `readonly` rule of design R9 (writes outside own folder/temp denied; shell commands in or
      naming a reviewed repository denied unless every segment is on the read-only allowlist without redirection;
      `git clone <ro> <outside>` allowed); deny only, never allow; reason names the allowed way; marker `rule:
      readonly`
- [x] 5.3 Guard unit tests in `radark/tests/test_guard.py`: Edit/Write/NotebookEdit into the reviewed repo denied,
      into own folder/temp not denied; `git commit`, `git -C <ro> commit`, `rm`, `echo x > <ro>/f`, `sed -i`,
      `Set-Content` on a ro path, relative `../app/x` denied; `git log/show/diff`, `cat`, `rg`, `git clone <ro>
      <temp>` not denied; Git Bash and backslash spellings; no `HARNESS_READONLY` → no decision (unchanged)
- [x] 5.4 Integrity backstop: snapshot heads + `git status --porcelain` of each reviewed repository before a reviewer
      session, compare after; difference → `readonly_violation` log + console line, the session's verdict is not
      processed, the review request is escalated; reviewer sessions and sessions of the reviewed repositories are
      mutually exclusive (repository keys busy)

## 6. Reporting and prediction

- [x] 6.1 `status` / `dry-run` / plan / loop lines: `waits for the reviewer's verdict (qa, <request>, <state>)`,
      printed once per state change in the loop; rejected verdicts waiting for an unconfigured author shown
- [x] 6.2 `forecast.apply_outcome`: reviewed `done` → review request in V's `action_required` (`finished; qa reviews
      (verdict)`); V's `verdict` step assumes accepted and adds the task to the sender's `to_review`; tests in
      `test_forecast.py`
- [x] 6.3 Cockpit and `escalations` need no change beyond existing views; verify `escalations` lists an escalated
      review request with its reason

## 7. Loop tests (fake `ho` / `claude`)

- [x] 7.1 done → review request sent once (restart does not duplicate) → `qa` session (verdict prompt, run in `qa`'s
      folder, `HARNESS_READONLY` set) → `Verdict: accepted` → comment on the task, request closed → `product` review
      with the verdict in its prompt
- [x] 7.2 `Verdict: rejected` → task returned to `app` with the reasons → `app` apply on the return → `done` → second
      request (range since round 1) → accepted → `product` review
- [x] 7.3 Rejections up to `review_rounds` → escalation of the task, no further return
- [x] 7.4 Reviewer stall: `qa` sessions without progress → stalled/escalated review request; `product` never gets a
      review session for the task
- [x] 7.5 Answer without a verdict → returned to `qa` once; second time escalated
- [x] 7.6 Reviewer changes the reviewed repository (fake claude commits there) → `readonly_violation`, verdict ignored,
      escalation
- [x] 7.7 Direct handover to `qa` expecting a response → `qa` act session
- [x] 7.8 Pipeline without a reviewer: existing loop tests pass unchanged; one explicit test that `app`'s done leads
      straight to `product` review with no review request

## 8. Docs and sandbox

- [x] 8.1 `radark/README.md` (configuration reference, the review cycle, read-only rules, status lines) and README.md
      (short mention) with a neutral `product` / `app` / `qa` example; `radark/examples` config gets a commented
      reviewer team; setup guide links instead of repeating
- [x] 8.2 `radark/sandbox/make_sandbox.py --reviewer`: adds a `qa` reviewer folder with a tiny `CLAUDE.md` and
      `reviews = ["app"]`; `dry-run` on it shows the reviewer
- [x] 8.3 Manual sandbox check with the real `ho`: verify `ho return --to app --team product` on a done part is
      accepted (design Risks); record the result in the `ho done` summary

## 9. Finish

- [x] 9.1 Full suite: `radark-test-slot python -m pytest radark/tests`; failing / flaky tests per hub AGENTS.md §10
      (the known RB-043 `test_cockpit_now.py::test_probe_readonly_held_free_and_missing` under a Windows venv Python is
      only reported)
- [x] 9.2 Check the diff for private data (paths, names, hub excerpts); commit locally (no push, tag, release or
      reinstall)
- [x] 9.3 `ho done HO-20261202-c4gq -m "<summary: change name, what was built, test result, ho return check, no ho
      change needed or the handover sent>"`, `ho sync`

## 10. Product review fix (returned 2026-12-02)

- [x] 10.1 `guard.readonly_rule`: effective cwd from a leading `cd`/`pushd`/`Set-Location`/`sl`/`Push-Location` for
      the following segments (existing directory or `&&`-chained; else both directories count); touched-ness per
      pipeline
- [x] 10.2 Clone-and-test in one line: `cd <temp>/qa && git clone -q <app> app-clone && cd app-clone && python -m
      pytest -q` passes; the clone destination is resolved against the effective cwd
- [x] 10.3 PowerShell `$r = "<literal>"`, `$env:X = '...'` and Bash `r=<literal>` are read-only and expanded in later
      segments; an unresolved variable on a line naming the repository counts as touching it
- [x] 10.4 `git branch <name>` denied; read-only only without a name or with list flags
- [x] 10.5 Deny reason without nested backticks; names separate clone and check commands
- [x] 10.6 Tests in `test_guard.py` for 10.1-10.5 (the product's command lines with neutral paths) and a write after a
      `cd` back into the reviewed repository on the same line
- [x] 10.7 Sandbox warning and README note: the sandbox must not lie inside `$TEMP`
- [x] 10.8 Full suite via `radark-test-slot` (1357 passed); commit locally; `ho done`

## Apply notes

- Tests of 1.3, 3.4, 4.1, 6.2 and 7.x are in one file, `radark/tests/test_reviewer.py`; the guard tests of 5.3 are in
  `radark/tests/test_guard.py`.
- 1.2: the dispatcher had no `check` command; every command reports configuration errors with exit 2 when it loads
  the configuration. Added `python -m radark check` (reads the configuration only, no hub, no lock: problems exit 2,
  otherwise teams, `Review:` lines and notes), as the handover and the spec name it.
- 8.3: checked with the real `ho` (0.2.x, contract 1) in a temporary hub and in the `--reviewer` sandbox, without
  Claude sessions: `ho return <task> --to app` as `product` on a `done` part, `ho return <request> --to qa` as `app` on
  an `answered` part, `ho comment <task>` as `app` on a resolved handover (no state change) and `ho close` of an
  answered request are accepted; the full cycle rejected → return → `done` → round 2 → accepted → `product` review ran
  through `Dispatcher.review_step` and selection. No `ho` change is needed.
