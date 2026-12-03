"""Which owner question an owner-waiting item or a new owner handover is about (one-owner-question-per-item D2).

Pure: no hub call. The hub has no "about item" field, so the rule uses what a handover already has: its title,
refs, tags and body. An item's *keys* are backlog IDs (`RB-7`, `BL-12`: a prefix, a hyphen, digits; compared
upper-cased; never a handover ID) and handover IDs (`HO-20261203-abcd`). Two things are about the same item when their
keys intersect; when one side has no key, when their normalized texts are equal.

What a backlog ID is (backlog-id-prefixes D1, D2): with configured `prefixes` (`backlog_prefixes` in the
configuration), only `<prefix>-<digits>` with one of them, compared without case; an empty tuple means there are no
backlog IDs. Without (`None`), the default rule: a prefix written in capitals that starts with at least two letters
(`RB-7`, `APP2-3`; not `phase-2`, `v-1`) and is not a common technical token (`UTF-8`, `SHA-256`, `SHA3-256`).
"""
from __future__ import annotations

import re

HANDOVER_ID = re.compile(r"\bHO-\d{8}-[a-z0-9]+\b", re.IGNORECASE)
DEFAULT_BACKLOG_ID = re.compile(r"\b([A-Z]{2,}[A-Z0-9]*)-\d+\b")
TECH_PREFIXES = frozenset({"UTF", "UCS", "SHA", "MD", "CRC", "AES", "RSA", "ISO", "IEC", "RFC", "CVE", "PEP", "ECMA",
                           "TLS", "SSL", "HTTP", "IPV"})
ITEMS_HEADING = "## Waiting for your decision"  # the item section of a dispatcher idle escalation
ITEM_LINE = re.compile(r"^- (.+?): ")

_NOTHING = re.compile(r"(?!)")
_patterns: dict[tuple[str, ...], re.Pattern] = {}


def default_rule_text() -> str:
    """The default rule as one line (for the start summary and `dry-run`)."""
    return "default rule (capital prefix of 2+ letters; not " + ", ".join(sorted(TECH_PREFIXES)) + ")"


def _technical(prefix: str) -> bool:
    return prefix in TECH_PREFIXES or prefix.rstrip("0123456789") in TECH_PREFIXES


def backlog_pattern(prefixes: tuple[str, ...] | None = None) -> re.Pattern:
    """The pattern of backlog IDs: for configured `prefixes` case-insensitive `<prefix>-<digits>` (an empty tuple
    matches nothing); for `None` the default pattern, whose matches must also pass the technical-token filter."""
    if prefixes is None:
        return DEFAULT_BACKLOG_ID
    key = tuple(prefixes)
    if key not in _patterns:
        if not key:
            _patterns[key] = _NOTHING
        else:
            alts = "|".join(re.escape(p) for p in sorted(set(key), key=lambda p: (-len(p), p)))
            _patterns[key] = re.compile(rf"\b(?:{alts})-\d+\b", re.IGNORECASE)
    return _patterns[key]


def _accepted(m: re.Match, prefixes: tuple[str, ...] | None) -> bool:
    return prefixes is not None or not _technical(m.group(1))


def is_backlog_id(token: str, prefixes: tuple[str, ...] | None = None) -> bool:
    """Whether the whole `token` is a backlog ID (never a handover ID)."""
    if HANDOVER_ID.fullmatch(token):
        return False
    m = backlog_pattern(prefixes).fullmatch(token)
    return bool(m) and _accepted(m, prefixes)


def handover_ids(text: str | None) -> set[str]:
    """Handover IDs in `text`, with the `HO` prefix upper-cased and the suffix lower-cased (as `waits.parse`)."""
    return {"HO-" + m.group(0)[3:].lower() for m in HANDOVER_ID.finditer(text or "")}


def backlog_ids(text: str | None, prefixes: tuple[str, ...] | None = None) -> set[str]:
    """Backlog IDs in `text`, upper-cased; the parts of handover IDs are left out."""
    rest = HANDOVER_ID.sub(" ", text or "")
    return {m.group(0).upper() for m in backlog_pattern(prefixes).finditer(rest) if _accepted(m, prefixes)}


def ids(text: str | None, prefixes: tuple[str, ...] | None = None) -> set[str]:
    return backlog_ids(text, prefixes) | handover_ids(text)


def normalize(text: str | None) -> str:
    """Case-folded, every run of characters that are not letters or digits collapsed to one space, trimmed."""
    return re.sub(r"[\W_]+", " ", (text or "").casefold()).strip()


def _ref_keys(summary: dict, prefixes: tuple[str, ...] | None = None) -> set[str]:
    keys = set()
    for ref in summary.get("refs") or []:
        keys |= handover_ids(ref) or {str(ref)}
    for tag in summary.get("tags") or []:
        if is_backlog_id(str(tag), prefixes):
            keys.add(str(tag).upper())
    return keys


def escalation_items(body: str | None) -> list[str]:
    """The item texts of a dispatcher idle escalation (`- <item>: <why>` lines under its item heading)."""
    out, inside = [], False
    for line in (body or "").splitlines():
        if line.startswith("## "):
            inside = line.strip() == ITEMS_HEADING
            continue
        if inside and (m := ITEM_LINE.match(line)):
            out.append(m.group(1))
    return out


def question_keys(summary: dict, body: str | None = None,
                  prefixes: tuple[str, ...] | None = None) -> tuple[set[str], set[str]]:
    """(keys, texts) of an open owner question: its own ID, the IDs in its title, its refs, its backlog-ID tags and,
    for a dispatcher idle escalation, the backlog IDs of each item line; texts: its normalized title and item texts."""
    keys = ids(summary.get("title"), prefixes) | _ref_keys(summary, prefixes)
    if summary.get("id"):
        keys |= handover_ids(summary["id"]) or {summary["id"]}
    texts = {normalize(summary.get("title"))}
    if "escalation" in (summary.get("tags") or []):
        for item in escalation_items(body):
            keys |= backlog_ids(item, prefixes)
            texts.add(normalize(item))
    texts.discard("")
    return keys, texts


def item_keys(entry: dict, prefixes: tuple[str, ...] | None = None) -> set[str]:
    """Keys of an idle verdict's `waiting_for_owner` entry: the IDs in its `item` and its `asked_in`."""
    keys = ids(entry.get("item"), prefixes)
    if entry.get("asked_in"):
        keys |= handover_ids(entry["asked_in"]) or {entry["asked_in"].strip()}
    return keys


def new_handover_keys(summary: dict, body: str | None = None, prefixes: tuple[str, ...] | None = None) -> set[str]:
    """Keys of a new owner handover: the IDs in its title, its refs, its backlog-ID tags and the handover IDs in its
    body (a body that says "already asked in HO-..."). Backlog IDs in the body are not keys: bodies give context and
    often name neighbouring items."""
    keys = ids(summary.get("title"), prefixes) | _ref_keys(summary, prefixes) | handover_ids(body)
    keys.discard(summary.get("id"))
    return keys


def covering(keys: set[str], text: str, questions: list[dict], lines: bool = True) -> dict | None:
    """The oldest question (by `created`) that is about the same item: the keys intersect, or, when `keys` is empty,
    the normalized `text` equals the question's title (or, with `lines`, one of its item texts). Each question needs
    `keys` and `texts` (from `question_keys`) and `title`."""
    norm = normalize(text)
    for q in sorted(questions, key=lambda q: q.get("created") or ""):
        if keys & q["keys"]:
            return q
        if not keys and norm and (norm in q["texts"] if lines else norm == normalize(q.get("title"))):
            return q
    return None


def item_covering(entry: dict, questions: list[dict], prefixes: tuple[str, ...] | None = None) -> dict | None:
    return covering(item_keys(entry, prefixes), entry.get("item") or "", questions)


def new_covering(summary: dict, body: str | None, questions: list[dict],
                 prefixes: tuple[str, ...] | None = None) -> dict | None:
    return covering(new_handover_keys(summary, body, prefixes), summary.get("title") or "", questions, lines=False)


def shared(a: set[str], b: set[str]) -> list[str]:
    return sorted(a & b)
