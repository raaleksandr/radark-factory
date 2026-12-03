# Tasks

Handover: HO-20261203-vbrn (RB-052). Decisions and assumptions: see design.md (D1–D7, A1–A4). Tests use the fake
`ho` and `claude` and temporary folders only — never a real hub or `pipelines/*/.harness`. Archiving the change and
syncing its specs are not part of this work (a separate phase after the author closes the handover).

## 1. Matching rule

- [x] 1.1 New pure module `radark/owner_items.py`: backlog-ID and handover-ID extraction, `normalize(text)`,
  `question_keys(summary, body)` (own ID, title, refs, backlog-ID tags, item lines of a dispatcher idle escalation),
  `item_keys(entry)` (`item`, `asked_in`), `new_handover_keys(summary, body)` (title, refs, tags, handover IDs in the
  body), `covering(keys, text, questions)` → oldest matching question or None, with the text fallback (D2). Verify:
  unit tests — ID in title, ref overlap, `asked_in`, "already escalated in HO-…" in a body, backlog IDs in a body not
  keys, case-insensitive IDs, text fallback equal / not equal, oldest of two matches, different item no match.

## 2. Open owner questions and prompts

- [x] 2.1 `Dispatcher.open_owner_questions(team)` (D1): `sent_by` + `ho show` of each open question whose owner
  part is unfinished; None on `ho list` failure (problem line); a failed `ho show` keeps the question with title-only
  keys. Verify: tests with the fake `ho` — open/pending listed; responded, declined, closed and acked-`ack` not listed.
- [x] 2.2 `prompts.open_owner_questions_block` (D3) in `idle_prompt` and `goal_check_prompt`; optional `asked_in`
  in `IDLE_SCHEMA` and `parse_idle_verdict`. Verify: prompt tests — block lists ID, title, local created time, "still
  unanswered" and the comment rule; absent with no question; `asked_in` parsed when given, verdict valid without it;
  existing prompt and golden tests unchanged when there is no open question.

## 3. Idle escalation per item

- [x] 3.1 `idle_escalation` per D4: covered/uncovered; all covered → nothing sent, `idle_escalation_skipped` with
  `open` and `waiting`, console `idle: waiting: <ID> closed …`; partly covered → one escalation of the uncovered items,
  body names the open questions of the others; hub read failure → today's same-set fallback. Verify: the reported
  case — open escalation about `RB-7`, idle ask on hub activity and a later re-ask by time → no second open owner
  handover about `RB-7`, the prompt named the open one; item `RB-9` → its escalation goes out; after the owner
  responds to the first, a new escalation about `RB-7` is sent; `ho list` failure → same-set rule.

## 4. Duplicate guard

- [x] 4.1 Snapshot before and fold after idle-ask and goal-check sessions (D5): comment then `ho close --force` in
  the team's name, console line, `owner_duplicate_folded`; failures → `owner_duplicate_kept` and a problem line; runs
  before the dispatcher's own idle escalation. Check `ho close --force` by the sender with the fake and the installed
  `ho` (CLI flags only, no import). Verify: tests — idle session creates a duplicate about `RB-7` (title ID, and a
  body naming the open ID) → folded, console line shown; goal-check session duplicate → folded; a new question about
  `RB-9` → untouched; comment failure → kept; close failure → kept with `commented`; after the owner answered → not
  folded; an interrupted session → guard still runs on what it created.

## 5. Dry run and docs

- [x] 5.1 `idle_dry_run` lists the open owner questions (D6). Verify: dry-run test.
- [x] 5.2 `radark/README.md`: idle ask / escalation paragraph rewritten for the per-item rule, the item keys with a
  neutral example (`product`, `app`, `owner`, `RB-7`), the fold, the new and changed run-log events. Verify: docs
  read through; no private names, paths or hub excerpts (public repository).

## 6. Check and report

- [x] 6.1 Run the full suite `python -m pytest radark/tests`; all pass; existing idle-ask and goal-check tests stay
  green; failing or flaky tests reported per `$HO_HUB/AGENTS.md` §10, never hidden with retries or skips.
- [x] 6.2 Commit locally (no push, tag, release or reinstall), then `ho done HO-20261203-vbrn -m "<summary>"`
  listing the commits, the change name, the test count and the decisions D2, D4, D5 and assumptions A1–A4; `ho sync`.

## Notes (apply)

- The guard does not fold handovers tagged `escalation` or `team-decision` (the dispatcher's own; design D5, A5).
- A partly covered idle escalation records the covered items as `open` on its `escalation_sent` event (D4 step 4).
- `ho close --force -m` and `ho comment --body -` checked against the installed `ho --help` (flags only).
