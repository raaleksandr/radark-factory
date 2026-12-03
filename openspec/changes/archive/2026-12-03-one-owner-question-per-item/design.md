# Design

Handover HO-20261203-vbrn (RB-052). The handover leaves the details to us; every decision below is recorded so the
author can accept or return it at review.

## Context

- `Dispatcher.idle_escalation` (`radark/__main__.py`) sends one escalation per *set* of owner-waiting items, compared
  only with `state.meta["idle_escalated_items"]` (the last set). It does not look at the hub.
- Idle-ask and goal-check sessions run in the product team with full `ho` access; they may create owner handovers
  themselves. The prompts do not name the open ones.
- `ho list --from <team> --status all` gives per handover `id`, `title`, `to`, `expects`, `status`, `recipients`,
  `tags`, `refs`, `created`, `last_activity`; `ho show` adds `body` and `events`. `sel.part_finished(expects, state)`
  and `sel.is_closed(show)` already define "finished" and "closed".
- RB-053 (`radark/waits.py`) gives the canonical condition text `<ID> closed`.

## Decisions

### D1 — Open owner question

An *open owner question* of team T is a handover sent by T, addressed to the owner team (`cfg.owner_team`), with
status `open` and the owner's part not finished (`sel.part_finished(expects, owner state)` is false). Any origin
counts: dispatcher escalations (work items, idle, unconfigured team) and session-created handovers. When the owner
responds, declines, does it (`done`) or acknowledges an `ack`, or the handover is closed, it is no longer open — so
a new question about the same item is possible again (the handover's "after the owner answers" check).

Read from `hub.sent_by(T)` (one `ho list`) plus one `ho show` per open owner question for its body (few per team).
Helper `Dispatcher.open_owner_questions(team) -> list[dict] | None` (None when `ho list` fails).

### D2 — Item keys and the matching rule (new pure module `radark/owner_items.py`)

The hub has no "about item" field; the rule uses what exists, so it works without a `ho` change.

- **Backlog ID**: a token `\b[A-Za-z][A-Za-z0-9]*-\d+\b` that is not a handover ID, upper-cased (`RB-052`, `pub-7` →
  `PUB-7`). **Handover ID**: `HO-\d{8}-[a-z0-9]+`, lower-cased suffix as in `waits.parse`.
- **Keys of an open owner question Q**: its own ID; backlog and handover IDs in its title; its refs; its tags that
  are backlog IDs; and, for a dispatcher idle escalation (tag `escalation`, body section `## Waiting for your
  decision`), the backlog IDs of each item line (`- <item>: <why>`) — plus each item line's normalized item text.
- **Keys of a verdict item** (`waiting_for_owner` entry): backlog and handover IDs in `item`, plus `asked_in`.
- **Keys of a new owner handover N** (guard, D5): backlog and handover IDs in its title; its refs; its backlog-ID
  tags; handover IDs in its body (this catches "already escalated in HO-…"). Backlog IDs in the body are *not* keys:
  bodies give context and often name neighbouring items.
- **Match**: the key sets intersect. Fallback when one side has no key at all: the normalized texts are equal
  (case-folded, every run of non-alphanumerics collapsed to one space, trimmed) — the item text against Q's title
  and item lines; N's title against Q's title.
- Several matches: the oldest open question (by `created`) is *the* covering one.

Why this rule: backlog IDs are how product teams name items in titles (`RB-052: …`) and in idle verdicts; refs and
handover IDs catch follow-ups of one thread; a free-text fallback that requires exact normalized equality stays
conservative. A false match only folds/skips into a question that is still open and visible to the owner, so nothing
is lost (D5); a missed match is today's behaviour.

### D3 — Prompt block

`prompts.open_owner_questions_block(questions)`: empty when none; otherwise

> Open questions to the owner from your team, still unanswered: - HO-… "title" (created <local time>) …
> Do not open a new handover to the owner about something already asked there; if you have genuinely new
> information about it, add it with `ho comment <ID> -m "..."`. In `waiting_for_owner`, give the open handover an
> item is already asked in as `asked_in`.

(The last sentence only in the idle prompt.) Added to `idle_prompt` (after `blocked_section`) and
`goal_check_prompt` (after `reviews`). The owner team's id in the text is `cfg.owner_team`. On `ho list` failure the
block is omitted (and the problem line of the failed call is shown).

`IDLE_SCHEMA` item gets an optional `"asked_in": {"type": "string"}`; `parse_idle_verdict` keeps it when it is a
non-empty string.

### D4 — Idle escalation per item

`idle_escalation(team, verdict)`:

1. `questions = open_owner_questions(team)`. If None (hub read failed): fall back to today's same-set rule with
   `idle_escalated_items` (safe: no extra question on a hub error).
2. For each item, the covering question per D2. `covered` / `uncovered`.
3. All covered → send nothing; console `    idle: waiting: HO-a closed, HO-b closed - every owner item is already
   asked there`; log `idle_escalation_skipped` with `items`, `open` ({item: ID}) and `waiting` (the RB-053 texts,
   `waits.Condition("handover", handover=ID, state="closed").text()`).
4. Some uncovered → one escalation with only the uncovered items; its body (`prompts.idle_escalation_body`) gets a
   line `Already asked and still open: <item> in HO-…` per covered item; title counts the uncovered items. Log as
   today, plus `open`.
5. `idle_escalated_items` is still stored (the fallback of step 1).

The idle verdict line shows `waiting: <conditions>` in place of the plain reason suffix when all items are covered.
The time re-ask (`idle_reask_minutes`) is **not** suspended: the product team's regular tasks can come due by time
(assumption A1); with D4 a re-ask cannot turn into a fresh escalation of a covered item. The owner's answer is hub
activity on the team's sent handover, so the next idle ask follows it anyway.

### D5 — Duplicate guard after an idle ask or a goal check (fold)

Before the session (`idle_ask`, `goal_check`): snapshot the team's open owner questions (IDs, with keys). After the
session, before the dispatcher's own idle escalation: read the team's sent handovers again; every handover to the
owner whose ID was not in the team's sent list before the session (so created by the session) and that matches
(D2) an open question of the snapshot is a duplicate. For each:

1. `ho comment <open> -m <folded text>` as the team: `Folded from <dup> "<title>" (created by the <idle ask|goal
   check> session; same item: <keys>):` followed by the duplicate's body quoted.
2. Only if the comment succeeded: `ho close <dup> --force -m "Duplicate of <open>: folded into it by the
   dispatcher; answer there."` as the team.
3. Console `    owner question <dup> is about the same item as open <open>: folded into it`; event
   `owner_duplicate_folded` {team, handover, into, keys, session, step}. A failed comment → keep the duplicate,
   `owner_duplicate_kept` {…, error} and a problem line; a failed close after a good comment → problem line,
   `owner_duplicate_kept` with `commented: true`.

Fold, not keep: the owner sees one open item, the content is on it, the duplicate's history stays in the hub
archive. Several duplicates of one open question are folded in creation order. Two new handovers of one session that
match each other but no earlier open question are both kept (only an *earlier* open escalation counts).

Scope: only owner handovers created during idle-ask and goal-check sessions (the handover's points 1–2); work
sessions escalate through the dispatcher's own one-per-item path. Handovers tagged `escalation` created by the
dispatcher itself during that time are not session-created (the dispatcher's own idle escalation runs after the
guard; work-item escalations of other teams are from other teams).

### D6 — Visibility

`dry-run` lists, under the idle ask, the open owner questions the prompt would name. README: the rule, the keys
with an example (`product`, `app`, `owner`, item `RB-7`), the events.

### D7 — No `ho` change

Title, refs, tags and body suffice; the engine-side behaviour must work without a hub field anyway. A future
`ho` field marking the item an escalation is about could be added to the keys later; we do not request it now.

## Assumptions

- **A1** The idle re-ask by time continues while every owner item is covered (regular tasks); only the escalation is
  suppressed. If the author wants the time re-ask suspended too, it is a small follow-up.
- **A2** Folding applies to every session-created owner handover that matches, whatever its `expects`; the folded
  comment keeps its `expects` wording in the quoted body.
- **A3** The guard uses the team's sent list before and after the session to find what the session created (by ID),
  not `created` timestamps (clock skew between hub and dispatcher).
- **A4** With `parallel_sessions > 1` the product team still runs one session at a time, so handovers new in its
  sent list during an idle ask or goal check come from that session.

- **A5** The guard skips handovers tagged `escalation` or `team-decision`: those are created by the dispatcher
  (escalations, product-triage team decisions), not by the session, even when they appear in the team's sent list
  during the session.

## Risks

- A false match folds a genuinely new question into an older open one: mitigated by the conservative rule (IDs or
  exact normalized text) and by the fold keeping the full text on an open question the owner sees.
- Extra `ho show` calls per idle ask / goal check: bounded by the team's open owner questions (usually 0–3).
