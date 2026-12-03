# Tasks

Handover: HO-20261203-dnbo (RB-057). Decisions and assumptions: see design.md (D1–D5, A1–A3). Tests use the fake
`ho` and `claude` and temporary folders only — never a real hub or `pipelines/*/.harness`. Archiving the change and
syncing its specs are not part of this work (a separate phase after the author closes the handover).

## 1. Matching rule (`radark/owner_items.py`)

- [x] 1.1 Add `TECH_PREFIXES` and `backlog_pattern(prefixes)`: configured prefixes → case-insensitive
  `\b(?:…)-\d+\b` (escaped, longest first; empty tuple matches nothing); `None` → case-sensitive
  `\b[A-Z]{2,}[A-Z0-9]*-\d+\b` filtered by `TECH_PREFIXES` (prefix or prefix without trailing digits) (D1, D2).
  Update the module docstring (no `pub-12` example under the default).
- [x] 1.2 Thread a keyword `prefixes=None` through `backlog_ids`, `ids`, `_ref_keys` (tags by full match),
  `question_keys`, `item_keys`, `new_handover_keys`, `item_covering`, `new_covering` (D3). Handover-ID handling
  unchanged. Verify: the existing RB-052 tests with capital IDs pass unchanged.

## 2. Configuration (`radark/config.py`) and dispatcher (`radark/__main__.py`)

- [x] 2.1 `Config.backlog_prefixes: tuple[str, ...] | None = None`, read from top-level `backlog_prefixes`; a
  non-list or an item not matching `[A-Za-z][A-Za-z0-9]*` raises `ConfigError` naming the key; stored upper-cased,
  de-duplicated in order (D1).
- [x] 2.2 `config.summary`: one line `Backlog IDs (owner questions): …` (configured list, `none`, or the default
  rule) (D5).
- [x] 2.3 Pass `self.cfg.backlog_prefixes` at the `owner_items` call sites (`item_covering`, `question_keys`,
  `new_covering`, `new_handover_keys`).

## 3. Tests

- [x] 3.1 `test_owner_question.py`, default rule: two questions sharing only `UTF-8` in the title are not matched
  (idle item and new handover); sharing only `SHA-256` as a tag or in an escalation item line, not matched;
  `phase-2`, `v-1`, `SHA3-256`, `ISO-8601` give no backlog ID; `RB-7`, `BL-12` still do.
- [x] 3.2 Configured prefixes: `prefixes=("BL",)` — `BL-12` and `bl-12` link two questions; `RB-7` is no key
  (the list replaces the default); `prefixes=()` gives no backlog-ID keys while handover IDs still link.
- [x] 3.3 Move the two lower-case-ID assertions (`pub-7`, `rb-7`) to `prefixes=("RB", "PUB")` and assert the default
  does not read `pub-7` (D4).
- [x] 3.4 Dispatcher level, fake `ho`: with `backlog_prefixes = ["BL"]` in the test config, an idle `none` verdict item
  `BL-12 …` is covered by an open question `BL-12: …` (no escalation); without the key, an idle item sharing only
  `UTF-8` with an open question is escalated.
- [x] 3.5 Config tests: valid list loads upper-cased; `"BL"` (a string) and `["B-L"]` stop with exit 2 naming
  `backlog_prefixes`; the summary line in each of the three forms.

## 4. Docs

- [x] 4.1 `radark/README.md`: `backlog_prefixes` row in the configuration table; the *same item* rule describes the
  configured and the default rule with the technical-token list; neutral prefixes `BL`, `RB`.

## 5. Check and report

- [x] 5.1 Full suite `python -m pytest radark/tests` passes; report failing or flaky tests per `$HO_HUB/AGENTS.md`
  §10, never hidden with retries or skips.
- [x] 5.2 Commit locally (no push, tag, release or reinstall) citing HO-20261203-dnbo; nothing private in the
  public repository.
- [x] 5.3 `ho done HO-20261203-dnbo -m "..."` listing the commits, the change name `backlog-id-prefixes`, the chosen
  default (D2) and the test count.
