# Proposal

Handover: **HO-20261201-o356** (backlog item RB-042, from `radark-product`; follow-up of HO-20261201-ivi6, change
`delegated-work-holds-item`): `dry-run` must not crash on an item held for delegated work that has no state yet.

## Why

Since `delegated-work-holds-item` an item can be held before the dispatcher ever ran a session for it: a team
acknowledges O and names the handover H it delegated the work to. The loop is fine (`update_holds` creates the
record with `state.ensure`), but the read-only views are not: on a fresh run directory (no `state.json`), or for any
held item without a record, `dry-run` and `run --dry-run` crash in the held line on
`d.state.get(hid).get('team')` (`AttributeError: 'NoneType' object has no attribute 'get'`). With that patched, the
held line shows the team as `None`, and the `Paused by goal:` line of `dry-run` shows `?` for a paused item without a
record. Worse, through the `radark` console script the crash ended with exit code 1 and **no message at all**, so the
owner could not even see that the command had failed rather than finished. This blocks the release of RB-039..RB-041.

## What Changes

- **Item team without a record:** the read-only views (`dry-run`, `run --dry-run`, `plan`, `status`) name an item's
  team from its record when it has one, otherwise from what the dispatcher read from the hub in that same call: the
  team in whose `action_required` list the item is (the team that delegated the work, as `delegating_team` already
  finds it), else the item's first recipient that is a configured team. `?` is printed only when none of these is
  known. The held line and the `Paused by goal:` line use it; the read-only views never create or change a record.
- **Never crash on a missing record:** every place on those paths that reads `state.get(hid)` without a fallback
  treats a missing record as an empty one.
- **An unexpected error of a command is never silent:** an exception that escapes a command prints one line
  `radark: internal error in <command>: <type>: <message>` and the traceback to stderr, and the command exits 1. The
  apply phase first finds out why the console script showed nothing (design D4) and states the cause in the result.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `harness-dispatcher`: *Reporting a held item* (a held item without a record is listed with its team, without a
  crash); *Reporting paused work* (a paused item without a record is listed with its recipient team); new
  requirement *Unexpected error of a command*.

## Impact

- `radark/__main__.py`: a helper for an item's team (record, then hub data of the same call), used in `dry_run`,
  `paused_lines` and any other read-only line that reads a record; a top-level guard in `main` for an unexpected
  exception.
- Tests: new `radark/tests/test_read_only_views.py` (fake `ho` and `claude`, temporary folders only).
- `radark/README.md` only if it describes these lines. No new configuration, CLI option or `ho` change.
