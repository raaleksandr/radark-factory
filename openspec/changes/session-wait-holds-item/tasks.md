# Tasks

Handover: HO-20261203-sjqi (RB-053). Decisions and assumptions: see design.md (D1–D8, A1–A6). Tests use the fake
`ho` and `claude` and temporary folders only — never a real hub or `pipelines/*/.harness`.

## 1. Wait grammar module

- [ ] 1.1 Add `radark/waits.py`: `parse_wait_line(result_text)` (last `WAITING:` line, marks and backticks ignored),
  `parse(condition)` → condition or invalid reason, canonical `text()`, `done` → `finished`, full IDs only, time
  `YYYY-MM-DD[T ]HH:MM` local (D1, D2). Verify: unit tests in `radark/tests/test_condition_wait.py` for every form,
  the alias, the space form, case-insensitivity, short ID / bad grammar → invalid.
- [ ] 1.2 Add `evaluate(cond, ctx)` → met / unmet / wrong with detail, using `select.part_finished`: `closed`,
  `finished`, declined part → wrong, closed with unfinished part → wrong, time compare, goal-check end time; no hub
  calls inside (D2). Verify: unit tests for each outcome.

## 2. Storing and holding

- [ ] 2.1 After a work-item session with outcome `finished`, read the wait line; `BLOCKED: owner` wins; validate
  (unknown handover via `ho show` exit 2, the item itself, `goal check` outside a goal run → invalid; other failure →
  keep and re-check); store `wait` in the record; skip the no-progress evaluation; end line says
  `held: waits for <condition>` (D3). Verify: tests — session with wait → `no_progress` unchanged, record has `wait`;
  BLOCKED + WAITING → escalation, no wait.
- [ ] 2.2 Evaluate stored waits each iteration before candidates are built; held items give no candidate of the
  waiting team (phase, review, resume, denial retry); other teams' candidates unaffected; a failing hub call keeps the
  wait (D4). Verify: tests — item not selected while unmet for several iterations, no STALLED, sender's decision turn
  still offered.
- [ ] 2.3 Lift on met, on a return by the item's sender after `since`, drop on close; console and run-log lines
  `waiting_on_condition` / `wait_lifted` printed once (D4, D8). Verify: tests for each kind of wait (handover closed,
  handover finished, time with a fake clock, goal check after a goal check session) — not selected while unmet,
  selected again after; the console shows `held: waits for …` and one lift line.
- [ ] 2.4 Wait that goes wrong: declined part or forced close → remove wait, `wait_went_wrong`, escalate with
  `wait went wrong: <condition>: <detail>` (D5). Verify: tests for decline and force close.
- [ ] 2.5 Invalid wait: console line and `invalid_wait` event; session counts as without the line (A5). Verify: tests
  for bad grammar, unknown handover, goal check outside a goal run — item selected again, no-progress counted as usual.
- [ ] 2.6 Reported-case test: `product` keeps HO-A open, its act session ends with `WAITING: <app's HO-B> closed` →
  no repeat sessions, no owner escalation across several iterations; after HO-B is closed HO-A runs exactly once.

## 3. Views, plan mode, prompts, docs

- [ ] 3.1 `dry-run`, `run --dry-run`, `status`: `Held (waits for a condition): <item> (<team>) waits for <condition>
  since <time>`, no record created or changed (D8). Verify: tests with state file checksum before/after.
- [ ] 3.2 `radark/forecast.py`: a handover condition lifts after a predicted step that finishes/closes that handover;
  time and goal-check waits stay held with a note (D8). Verify: plan-mode test.
- [ ] 3.3 `radark/prompts.py`: core-owned wait sentence in apply, apply-returned, act and review prompts; golden
  template test strips it (D7). Verify: prompt tests check the four forms; golden test passes.
- [ ] 3.4 `radark/README.md`: the wait line, the grammar, holding/lifting, goes-wrong and invalid rules, with neutral
  examples (`product`, `app`). Verify: read through; no private names or paths.

## 4. Verification and report

- [ ] 4.1 Run the full suite `python -m pytest radark/tests`; all pass. Report failing or flaky tests per hub
  AGENTS.md §10 (no retries, no skips). Verify: test counts recorded for the result.
- [ ] 4.2 Commit locally (no push, tag, release or reinstall), citing HO-20261203-sjqi; check the diff holds nothing
  private. Verify: `git log` shows the commits.
- [ ] 4.3 Report with `ho done HO-20261203-sjqi -m "<grammar as built, commits, test counts>"` and `ho sync`.
  Verify: `ho show HO-20261203-sjqi --json` shows radark-factory `done`.
