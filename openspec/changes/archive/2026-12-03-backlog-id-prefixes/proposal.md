# Proposal

Handover: **HO-20261203-dnbo** (backlog item RB-057, from `radark-product`): only real backlog IDs link owner
questions. Part 5 of the owner's goal of 2026-12-03; a follow-up from the review of HO-20261203-vbrn (RB-052,
change `one-owner-question-per-item`).

## Why

`radark/owner_items.py` finds backlog IDs with `\b[A-Za-z][A-Za-z0-9]*-\d+\b`. That pattern also matches ordinary
tokens such as `UTF-8`, `SHA-256`, `phase-2` or `v-1`. Two owner questions about different items that merely share
such a token get a common *item key*: the newer one is treated as a duplicate (an idle item is not escalated, or a
new owner handover is folded into the open one as a comment and closed), and the owner may miss it as a separate
question.

## What Changes

- **Configurable backlog-ID prefixes.** A new top-level configuration key `backlog_prefixes` (next to
  `owner_team`), a list of prefixes such as `["BL", "RB"]`. When set, only `<prefix>-<digits>` tokens with one of
  these prefixes are backlog IDs (compared without case, so `rb-7` still matches `RB-7`); the list replaces the
  default rule. An empty list turns backlog-ID keys off (handover IDs and the text fallback remain).
- **Stricter default.** Without `backlog_prefixes`, a backlog ID needs a prefix written in capitals that starts with
  at least two letters (`RB-7`, `BL-12`, `APP2-3`), and the prefix must not be one of a short list of common
  technical tokens (`UTF`, `SHA`, `MD`, `CRC`, `ISO`, `RFC`, `CVE`, …). `UTF-8`, `SHA-256`, `SHA3-256`, `phase-2` and
  `v-1` are no backlog IDs. The engine does not know the product team's backlog file, so prefixes cannot be derived
  from it (design D2).
- **Unchanged:** handover-ID keys, where keys are taken from (title, refs, tags, escalation items, `asked_in`, body
  handover IDs), the text fallback and the oldest-question rule of RB-052.
- **Visible setting.** The start summary and `dry-run` name the backlog-ID rule in use.
- **Docs.** `radark/README.md` documents the key (configuration table and the *same item* rule), with neutral
  prefixes `BL`, `RB`.
- **Tests.** Questions sharing only `UTF-8` (title) or `SHA-256` (body item / tag) are not merged; questions sharing a
  configured `BL-12` still are; a configured list replaces the default; config validation; existing RB-052 tests
  pass (two lowercase-ID assertions move to a configured prefix list, design D4).

## Capabilities

### Modified Capabilities

- `harness-dispatcher`: *Same owner-waiting item* (what a backlog ID is; the `backlog_prefixes` key).

## Impact

- `radark/owner_items.py`, `radark/config.py`, `radark/__main__.py` (passing the prefixes to the three call sites),
  `radark/tests/test_owner_question.py`, a config test, `radark/README.md`, `openspec/specs/harness-dispatcher/spec.md`
  (on archive).
- No `ho` change needed.
