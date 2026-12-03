# Design

Handover HO-20261203-dnbo (RB-057). Run unattended: the choices the handover left open are recorded here as
decisions and assumptions.

## Context

`owner_items` (one-owner-question-per-item, RB-052) is pure: it takes handover summaries and bodies and returns
*item keys*. Backlog IDs come from one module-level regex `BACKLOG_ID` used in `backlog_ids` (titles, escalation item
lines, idle items) and in `_ref_keys` (tags, by `fullmatch`). Handover IDs are removed from the text before backlog
IDs are searched. The dispatcher calls `question_keys`, `item_covering`, `new_covering` and `new_handover_keys`
(`radark/__main__.py`, idle escalation and duplicate folding).

## Decisions

### D1 — Key `backlog_prefixes`, top level

`backlog_prefixes = ["BL", "RB"]` at the top level of `radark.toml`, beside `owner_team`: it describes the owner's
backlog naming, not loop timing, and is read only by owner-question matching. Validation (exit 2, `ConfigError`):
the value must be a list of strings, each matching `[A-Za-z][A-Za-z0-9]*`. Prefixes are stored upper-cased and
de-duplicated as `Config.backlog_prefixes: tuple[str, ...] | None` (`None`: not configured). An empty list is
allowed and means "no backlog-ID keys" (only handover IDs and the text fallback link questions).

With prefixes configured, a backlog ID is `\b(?:P1|P2|…)-\d+\b` matched without case (prefixes `re.escape`d,
longest first), upper-cased as today. This keeps RB-052's case-insensitive behaviour for real IDs (`rb-7` = `RB-7`).

### D2 — Default without the key: capital prefix of 2+ letters, minus common technical tokens

The engine does not read the product team's backlog file (it is the team's own file, named only in its own
instructions), so prefixes cannot be derived from it. Default rule:

- the token is `\b[A-Z]{2,}[A-Z0-9]*-\d+\b`, **case-sensitive** (prefix written in capitals, starting with at least
  two letters): `RB-7`, `BL-12`, `APP2-3` match; `phase-2`, `v-1`, `pub-7`, `X-1` do not;
- the prefix is not a backlog prefix when it, or it with its trailing digits removed, is in
  `TECH_PREFIXES = {UTF, UCS, SHA, MD, CRC, AES, RSA, ISO, IEC, RFC, CVE, PEP, ECMA, TLS, SSL, HTTP, IPV}`: so
  `UTF-8`, `SHA-256`, `SHA3-256`, `ISO-8601`, `RFC-9110`, `CVE-2024` are not keys.

Why this over a lower-case-accepting stop list: lower-case words before a number (`phase-2`, `step-3`, `round-4`)
are open-ended and cannot be listed; backlog IDs are conventionally written in capitals. The stop list covers the
capitalized technical tokens that appear in engineering text. A team whose IDs are lower-case or collide with the
list configures `backlog_prefixes`.

### D3 — Plumbing: a `prefixes` argument, no global state

`owner_items` gains `backlog_pattern(prefixes)` (cached compiled pattern plus the default filter) and every public
function that reads backlog IDs takes a keyword `prefixes: tuple[str, ...] | None = None` (`None`: default rule):
`backlog_ids`, `ids`, `question_keys`, `item_keys`, `new_handover_keys`, `item_covering`, `new_covering`; `_ref_keys`
uses the same matcher for tags (`fullmatch`). The dispatcher passes `self.cfg.backlog_prefixes` at its call sites.
The module stays pure and the default keeps old call sites (tests) working. Handover-ID handling is untouched.

### D4 — Existing tests with lower-case IDs

Two RB-052 assertions rely on lower-case backlog IDs under the old default: `backlog_ids("…pub-7…") == {…"PUB-7"}`
and `item_covering({"item": "rb-7 publication"})`. Under D2 these are no longer keys by default. They are kept as
assertions with `prefixes=("RB", "PUB")` (the configured case, where the RB-052 behaviour holds), and a new
assertion states that the default does not read `pub-7`. All other RB-052 tests use capital IDs and stay unchanged.

### D5 — Visible rule

`config.summary` (start lines and `dry-run`) adds one line: `Backlog IDs (owner questions): BL, RB` when configured,
`… none` for an empty list, and `… default rule (capital prefix of 2+ letters; not UTF, SHA, …)` otherwise.

## Assumptions

- A1: the key name `backlog_prefixes` and its top-level place (handover: "pick the name and place that fit").
- A2: the default stop list is the short list in D2; it is a constant in `owner_items`, documented in the README, not
  configurable on its own (configuring `backlog_prefixes` replaces the whole default rule).
- A3: the prompts do not define backlog IDs, so no prompt text changes.

## Risks

- A pipeline whose product backlog uses lower-case or one-letter prefixes loses backlog-ID linking until it sets
  `backlog_prefixes`; the text fallback and handover IDs still link. Mitigated by the README note and the summary
  line (D5).
