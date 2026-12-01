# Design

Handover: HO-20261201-ivi6 (RB-041). No one is available to ask; every unclear detail below is decided here and
listed under *Assumptions*.

## Context

- `select.held_items(sent, records, links)` holds an item when its team has an open, non-escalation handover in
  `ho list --from <team>` whose `refs` contain the item and which has a recipient whose part is not finished
  (`part_finished`). `Dispatcher.update_holds` stores the waits in the record (`waiting_for`), prints one line and
  writes `waiting_for_handover` / `wait_ended` when a hold starts or ends; a team whose `ho list` failed keeps its
  stored holds (design H2 of wait-for-handover-result).
- `select.handovers_to_show()` already fetches `ho show --json` for every `action_required` item, so the events of
  the item O (with `team`, `action`, `body`, `at`) are available at selection time. `ho list --from <team> --status
  all` already returns every handover the team created, open or closed, with `status`, `to`, `recipients`, `expects`.
- A held item gets no candidate, so no session, so no change of `no_progress` and no STALLED (scenario *No stall
  while waiting*).

## Goals / Non-Goals

Goals: an item whose work its team delegated to another open handover is held until that handover is finished or
closed, with or without `--ref`; no "no progress" count, STALLED or escalation for it while held; the reason visible.

Non-goals: a new hub state or `ho` command; guessing delegation from text without a full handover ID; holding an
item on handovers created by other teams; releasing a hold on mere activity on H (H moving is not H finished).

## Decisions

### D1. Both forms: the prompt asks for `--ref`, the dispatcher also reads named IDs

(a) alone depends on every session following the prompt; the observed failure was exactly a missing `--ref`.
(b) alone works but leaves the hub without the link that `ho` tools and humans see. Both are cheap, so both are done:
(a) makes the normal case use the existing hold, (b) catches a missing `--ref`.

### D2. What counts as a delegation named in an event

For an item O in team T's `action_required` (T's part not finished):

- every event on O by T whose action is not `seen` (ack, comment, or any other) is scanned for full handover IDs
  (`HO-` + 8 digits + `-` + 4 or more lowercase letters/digits, the `ho` ID form; short IDs are not matched);
- a named ID H counts when H is in T's own `ho list --from T` result, `status` is `open`, H is not O, H is not an
  escalation handover (tag or dispatcher link, `is_escalation`), and at least one recipient's part of H is not
  finished per `part_finished`;
- every counting H yields wait entries `{handover, team (recipient), state, title}` for each unfinished recipient, as
  the ref hold does, marked `via: "delegated"`; an H that also references O is reported once, as a ref hold (no
  `via`), so existing output does not change.

Unknown, closed, finished, escalation or other teams' IDs yield nothing, so they never hold O (handover check 3).

### D3. Release and exceptions are those of the existing hold

The delegated waits join the same `held` map that selection already reads, so release (all named H finished or
closed), the one-session release after a return by O's sender (no-loop N1) and the resume of a cut session apply
without new rules. O can therefore not be held forever: once its H is finished or closed, O is selectable again.

### D4. Where it is computed

The delegated waits need O's `ho show` events; they are computed from the same `ho show` results the selection step
fetches (no second `ho show` per item per iteration) and the same `ho list --from` scan, and merged into `held` before
candidates are built, in the loop, `dry-run`, `status` and the plan mode alike. The record bookkeeping (`waiting_for`,
console lines, run-log events) is shared with the ref holds. When `ho show` of O fails, or `ho list --from T` fails,
the delegated waits stored in O's record are kept for that iteration (same rule as H2: a failing call neither releases
nor creates a hold).

### D5. Visibility

`waits_text` prints a delegated entry as `H (delegated, <recipient>, <state>)`; the start line stays
`O (<team>) waits for <waits>; not selected until it is finished`, the end line stays
`O (<team>): H finished; selectable again`. `waiting_for` entries keep `via` so `status` and `dry-run`
(`Held (waits for a handover's result): ...`) show the same text. The run-log event `waiting_for_handover` carries the
entries with `via`.

### D6. The prompt sentence (core-owned)

Appended by the dispatcher (not by profile templates) to apply, apply-returned and act prompts, next to the decision
note: "If you hand work of this handover to another team with `ho new`, pass `--ref <ID>` and name the new handover's
ID in your ack or comment on this handover; the dispatcher then holds this handover until that one is finished." The
golden template test strips this core-owned sentence as it does for the decision note; template files are unchanged.
Propose and review prompts do not get it (they do not delegate the item's work).

## Risks / Trade-offs

- A team mentions an unrelated open handover it created in a comment on O: O is held until that handover is finished.
  Accepted: the mention is the team's own statement on O, the hold is visible on the console and ends with H; the
  owner can still act on O (a return by O's sender releases one session).
- H sent to a team the dispatcher does not run without `--ref`: the unconfigured-team escalation is sent standalone
  (it finds the item only through refs), while O is held. Accepted; the prompt asks for `--ref`, which links them.

## Assumptions

- A1. "Acknowledged" in the handover is read as "T's part is not finished" (pending, acknowledged or returned): a
  pending item whose comment names a delegation is held the same way.
- A2. Only full IDs are matched; short IDs (`ab3x`) are too ambiguous in free text.
- A3. "New activity for the team" on H does not release O; only H finished/closed (or O returned by its sender, as
  today) does, as the handover's own checks state.
- A4. Items already STALLED or escalated before this change stay so until the owner clears them.
