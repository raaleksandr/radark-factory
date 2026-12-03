## MODIFIED Requirements

### Requirement: Same owner-waiting item
The dispatcher SHALL decide whether an owner-waiting item or a new owner handover is about the same item as an open owner question by their *item keys*, without needing a hub field. Keys are backlog IDs and handover IDs. A backlog ID is a token of a prefix, a hyphen and digits that is not a handover ID. When the configuration sets the top-level key `backlog_prefixes` (a list of prefixes of letters and digits starting with a letter, such as `["BL", "RB"]`), only tokens with one of those prefixes are backlog IDs, compared without case; an empty list means there are no backlog-ID keys; an invalid value SHALL stop the dispatcher with a configuration error. Without the key, a backlog ID SHALL have a prefix written in capital letters and digits that starts with at least two letters, such as `RB-7`, and whose prefix, with or without its trailing digits, is not one of the common technical tokens `UTF`, `UCS`, `SHA`, `MD`, `CRC`, `AES`, `RSA`, `ISO`, `IEC`, `RFC`, `CVE`, `PEP`, `ECMA`, `TLS`, `SSL`, `HTTP`, `IPV`; tokens such as `UTF-8`, `SHA-256`, `phase-2` and `v-1` SHALL NOT be backlog IDs. Backlog IDs are compared upper-cased. The keys of an open owner question SHALL be its own ID, the backlog and handover IDs in its title, its references, its tags that are backlog IDs, and for a dispatcher idle escalation the backlog IDs of each listed item. The keys of an owner-waiting item of an idle verdict SHALL be the backlog and handover IDs in its text and its `asked_in`. The keys of a new owner handover SHALL be the backlog and handover IDs in its title, its references, its tags that are backlog IDs and the handover IDs in its body. Two are about the same item when their keys intersect; when one of them has no key, when their texts are equal after case folding and collapsing everything but letters and digits to single spaces (an item's text against the question's title and listed items; a handover's title against the question's title). When several open questions match, the oldest one covers the item. The start summary and `dry-run` SHALL name the backlog-ID rule in use. The rule and the key SHALL be documented with neutral examples.

#### Scenario: Backlog ID in the title
- **WHEN** `product`'s open owner question is titled `RB-7: choose the store price` and an idle verdict lists the item `RB-7 publication`
- **THEN** the item is covered by that question

#### Scenario: Asked-in given
- **WHEN** an idle verdict lists an item `the publication task` with `asked_in` naming an open owner question of `product`
- **THEN** the item is covered by that question

#### Scenario: Different item
- **WHEN** `product`'s only open owner question is about `RB-7` and an idle verdict lists `RB-9` waiting for the owner
- **THEN** `RB-9` is not covered and is escalated

#### Scenario: Shared technical token is no key
- **WHEN** `backlog_prefixes` is not set, `product`'s open owner question is titled `Export files as UTF-8` and tagged `SHA-256`, and an idle verdict lists the item `Store logs as UTF-8 with a SHA-256 checksum`
- **THEN** the item is not covered and is escalated

#### Scenario: New handover sharing only a technical token
- **WHEN** `backlog_prefixes` is not set, `product` has an open owner question titled `UTF-8 in the export`, and its idle-ask session creates an owner handover titled `UTF-8 in the import`
- **THEN** the new handover is not folded and stays open

#### Scenario: Configured prefix links questions
- **WHEN** `backlog_prefixes = ["BL"]`, `product`'s open owner question is titled `BL-12: choose the price`, and an idle verdict lists the item `bl-12 publication`
- **THEN** the item is covered by that question

#### Scenario: Configured prefixes replace the default
- **WHEN** `backlog_prefixes = ["BL"]`, `product`'s open owner question is titled `RB-7: choose the store price`, and an idle verdict lists the item `RB-7 publication`
- **THEN** `RB-7` is no key, the texts differ, and the item is escalated

#### Scenario: Invalid prefix list
- **WHEN** the configuration sets `backlog_prefixes = "BL"` or `backlog_prefixes = ["B-L"]`
- **THEN** `run` and `dry-run` stop with exit 2 and a configuration error naming `backlog_prefixes`
