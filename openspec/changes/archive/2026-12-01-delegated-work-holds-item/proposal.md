# Proposal

Handover: **HO-20261201-ivi6** (backlog item RB-041, from `radark-product`): an acknowledged handover whose work is
delegated is held, not picked again.

## Why

A team that takes a handover O and hands its work on to another team creates a new handover H. When H references O
(`ho new ... --ref O`), the existing hold (*Waiting for a handover's result*) keeps O out of selection until H is
finished. When H does not carry the reference and the link is only H's ID written in the team's acknowledgement or
comment on O, nothing holds O: the dispatcher keeps giving the team sessions on O, each finds nothing to do and counts
as "no progress", and after `no_progress_limit` sessions O is STALLED and escalated to the owner, while H is open and
moving the whole time.

## What Changes

- **Prompts (form a):** the apply (new and returned) and act prompts of every profile gain one core-owned sentence:
  when the team hands work of this handover to another team with `ho new`, it passes `--ref <this ID>` and names the
  new handover's ID in its ack or comment on this handover. With the reference the existing hold applies.
- **Detection without a reference (form b):** the dispatcher also holds an item O of team T when an event of T on O
  (its ack, a comment, any event other than `seen`) names, by full `HO-…` ID, a handover H that T created, that is open,
  is not an escalation handover, is not O itself, and has a recipient whose part is not finished (the same "finished"
  rule as today). An ID that is unknown, closed, finished, an escalation, or created by another team does not hold O.
- **Release:** the hold ends when every such H is finished or closed, exactly like the existing hold; the existing
  one-session release after a return by O's sender, and the resume of a cut session, apply unchanged. So O is never
  held forever by a delegation: once H is finished or closed and O is still open, O is selectable again as today.
- **No stall while delegated:** a held O gets no session, so its "no progress" count does not change and it is not
  STALLED or escalated for that wait.
- **Visible:** the console line, run-log event (`waiting_for_handover`), `dry-run` and `status` show a delegated wait
  as `O (<team>) waits for H (delegated, <recipient>, <state>); not selected until it is finished`; the end line is the
  existing `H finished; selectable again`. Holds through `--ref` keep their current text.
- The `ho` CLI is not changed: the dispatcher reads the existing `ho show --json` events and `ho list --from` items.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `harness-dispatcher`: *Waiting for a handover's result* also holds an item whose work is delegated by an ID named in
  the team's own event on it; *Reporting a held item* names delegated waits; new requirement *Linking delegated work
  in work prompts*.

## Impact

- `radark/select.py`: detection of delegated handovers from the item's events and the team's sent handovers; wait
  entries carry how they were found.
- `radark/__main__.py`: hold bookkeeping (`waiting_for`) for both kinds, console/log text, `dry-run` and `status`
  lines; a failed `ho show` keeps a stored delegated hold.
- `radark/prompts.py`: the core-owned delegation sentence in apply, apply-returned and act prompts.
- `radark/forecast.py`: delegated holds are released by a predicted step that finishes H, as ref holds are.
- Tests: new `radark/tests/test_delegated_hold.py`, prompt tests; fake `ho` and `claude`, temporary folders only.
- `radark/README.md`. No new configuration, CLI option or `ho` change.
