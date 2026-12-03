# Proposal

Handover: **HO-20261203-vbrn** (backlog item RB-052, from `radark-product`): an idle ask does not escalate the same
owner-waiting item again while an earlier escalation about it is open. Part 4 of the owner's goal of 2026-12-03;
builds on RB-053 (HO-20261203-sjqi, change `session-wait-holds-item`, wait grammar in `radark/waits.py`).

## Why

In one pipeline, idle asks to the product team produced three separate escalations to `owner` about the same
backlog item (a task waiting for an owner decision), over two days, while the first one was still open; the second
one's body even said it had been escalated already. The owner got three questions instead of one.

Two gaps allow this today:

- The dispatcher's own idle escalation (goal-ends-with-run D5) skips only when the verdict names *exactly the same
  set* of items as its *last* idle escalation. A set that grows or shrinks by one item, an item named in other words,
  or an escalation sent by another path re-asks every item of the set.
- The idle-ask and goal-check sessions themselves may `ho new --to owner`, and nothing tells them which owner
  questions are already open, nor catches a duplicate they create.

## What Changes

- **Open owner questions named in the prompt.** The idle-ask and goal-check prompts list the product team's open
  handovers to `owner` whose owner part is not finished (ID, title, created, "still unanswered"), and state the rule:
  do not open a new owner handover about something already asked there; with genuinely new information,
  `ho comment` the open one. The idle verdict's `waiting_for_owner` entries get an optional `asked_in` (the open owner
  handover the item is already asked in).
- **Item matching rule** (documented, engine-side, no hub field needed): an owner handover and an item are about
  the same item when their *item keys* intersect — backlog IDs (`RB-052`-style tokens) and handover IDs in titles,
  refs, tags, the item lines of a dispatcher idle escalation and `asked_in`; with no key on one side, when their
  normalized texts are equal.
- **Idle escalation per item, not per set.** On a `none` verdict, an owner-waiting item already covered by an open
  owner question of the team is not escalated again; only uncovered items go into a new escalation (whose body names
  the open questions of the others). When every item is covered, nothing is sent: the console line reads
  `idle: waiting: <ID> closed …` (RB-053 grammar) and the run log gets `idle_escalation_skipped` with the covering
  handovers. The time re-ask keeps running (regular tasks can come due) but never re-escalates a covered item. Once
  the owner answers or the question is closed, the item can be escalated again.
- **Duplicate guard after idle-ask and goal-check sessions.** A handover to `owner` that such a session created
  while the team already had an open owner question about the same item is *folded*: its title and body are
  commented on the open one, then it is closed (`--force`) with a message naming the open one; one console line and
  an `owner_duplicate_folded` event. If the comment fails, the duplicate is kept (`owner_duplicate_kept`, problem
  line) — nothing is lost. Owner handovers about different items are not touched.
- `dry-run` shows the open owner questions the next idle ask would name.
- Docs: `radark/README.md` (idle ask / escalation section, run-log events) with neutral names.

## Non-goals

- No `ho` change: the rule uses title, refs, tags and body, which `ho list` / `ho show` already give. No handover to
  radark-handover (design D7).
- No change to work-item escalations (one per item already) or to unconfigured-team escalations; they count as open
  owner questions for the rule, but they are not folded.
- Owner handovers of other teams are not considered (the rule is per team).

## Capabilities

### New Capabilities

(none)

### Modified Capabilities

- `harness-dispatcher`: modified *Asking for the next task when idle* (escalation per item against open owner
  questions); new requirements *Open owner questions named to the product team*, *Same owner-waiting item*,
  *Duplicate owner question from an idle ask or goal check*.

## Impact

- `radark/__main__.py` (open owner questions, `idle_escalation`, guard after idle ask / goal check, `dry-run`),
  a new pure module `radark/owner_items.py` (item keys and matching), `radark/prompts.py` (prompt block, `asked_in`
  in `IDLE_SCHEMA`, escalation body), docs, tests with the fake `ho` / `claude`.
- Run log: new events `owner_duplicate_folded`, `owner_duplicate_kept`; `idle_escalation_skipped` gains `open` and
  `waiting` fields.
