# Tasks

Handover: HO-20261201-ivi6 (RB-041). Archiving the change and syncing its specs are a separate phase after the author
closes the handover; they are not tasks of this change. `ho done` is the last step of apply.

Constraints from the handover: tests use the fake `ho` and `claude` and temporary folders only; commits stay local
(no push, tag, release or reinstall); nothing private lands in the repository (no owner paths, pipeline or product
names, hub or run excerpts or real handover IDs); examples use `product`, `app`, `backend`. radark-handover is not
changed.

## 1. Detecting delegated work

- [x] 1.1 `select.py`: `named_ids(text)` (full `HO-<8 digits>-<4+ [a-z0-9]>` IDs) and `delegated_items(sent, inboxes,
      shows, links)` → item → wait entries `{handover, team, state, title, via: "delegated"}` for every handover named
      in a non-`seen` event of the item's team on the item that the same team created, is open, is not the item, is
      not an escalation and has an unfinished part; a handover that also references the item is left to
      `held_items` (design D2)
- [x] 1.2 Unit tests in `radark/tests/test_delegated_hold.py`: ack naming an open H → held; comment naming H → held;
      H closed / finished / unknown ID / created by another team / escalation / the item itself → not held; short ID
      not matched; H with `--ref` and named → one entry, no `via`; `seen` events ignored

## 2. Selection and bookkeeping

- [x] 2.1 Merge the delegated waits into `held` wherever selection runs (loop, `dry-run`, `status`, plan mode) from
      the same `ho show` results selection already fetches (design D4); a failed `ho show` of the item or a failed
      `ho list --from` of its team keeps the delegated waits stored in its record
- [x] 2.2 `update_holds` stores `via` in `waiting_for`; `waits_text` prints `H (delegated, <recipient>, <state>)`; the
      start and end lines and run-log events otherwise as today (design D5); `dry-run` / `status` lines use the same
      text
- [x] 2.3 `forecast.py`: a predicted step that finishes H releases a delegated hold as it releases a ref hold; test in
      `test_forecast.py`
- [x] 2.4 Loop tests with fake `ho` / `claude`: (i) team acks O and creates H with `--ref O`, H open → O not picked; H
      done → O selectable; (ii) the seen case: ack body names H, no `--ref`, H open → O held over several iterations,
      `no_progress` unchanged, no STALLED, no escalation handover; H closed → O selectable again; (iii) ack naming a
      closed / unknown / other team's ID → O picked as before; (iv) O acknowledged with no delegated open handover →
      no-progress sessions lead to STALLED as today; console line `waits for H (delegated, ...)` printed once

## 3. Prompts

- [x] 3.1 `prompts.DELEGATE_NOTE` with the handover's ID, appended by `phase_prompt` to apply (new and returned) and act
      prompts of every profile, not to propose, review, archive (design D6); the golden template test strips it like
      the decision note; prompt tests in `radark/tests/test_prompts.py`

## 4. Docs and finish

- [x] 4.1 `radark/README.md`: delegating work (`--ref`, naming the ID), the delegated hold, its release and console
      line
- [x] 4.2 Full suite `python -m pytest radark/tests` passes; failing or flaky tests handled and reported per hub
      `AGENTS.md` §10
- [ ] 4.3 Commit locally (citing HO-20261201-ivi6); `ho done HO-20261201-ivi6 -m "..."` with: the forms chosen (a and
      b), how the hold is detected and released, the change name, commits, full-suite counts

## Notes (apply)

- 1.1: the existing `select.handover_ids` (full IDs, the same pattern as the goal file's) is used instead of a new
  `named_ids`; only IDs in the team's own `ho list --from` count, so the prefix does not matter.
- 2.1: `Dispatcher.holds` now reads the inboxes and `ho show` results once (`fetch`) and `snapshot` reuses them in
  the same iteration, so the item's `ho show` still runs once per iteration. An item held through a delegation that
  has no state record yet gets one (team from the inbox), so the hold is stored and reported.
- 2.2: `status` did not list result holds before; it now prints `Held (waits for a handover's result): ...` from the
  state file for ref and delegated holds alike (same text as `dry-run`).
- 2.3: `forecast.release` already matches by handover and recipient, so no code change was needed; its test is in
  `test_delegated_hold.py` next to the other delegated-hold tests rather than in `test_forecast.py`.
- 4.2: full suite 1274 passed (618 s), no failing or flaky tests.
