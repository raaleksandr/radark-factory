"""Which owner question an owner-waiting item or a new owner handover is about (one-owner-question-per-item D2).

Pure: no hub call. The hub has no "about item" field, so the rule uses what a handover already has: its title,
refs, tags and body. An item's *keys* are backlog IDs (`RB-7`, `pub-12`: letters and digits, a hyphen, digits;
compared upper-cased; never a handover ID) and handover IDs (`HO-20261203-abcd`). Two things are about the same item
when their keys intersect; when one side has no key, when their normalized texts are equal.
"""
from __future__ import annotations

import re

HANDOVER_ID = re.compile(r"\bHO-\d{8}-[a-z0-9]+\b", re.IGNORECASE)
BACKLOG_ID = re.compile(r"\b[A-Za-z][A-Za-z0-9]*-\d+\b")
ITEMS_HEADING = "## Waiting for your decision"  # the item section of a dispatcher idle escalation
ITEM_LINE = re.compile(r"^- (.+?): ")


def handover_ids(text: str | None) -> set[str]:
    """Handover IDs in `text`, with the `HO` prefix upper-cased and the suffix lower-cased (as `waits.parse`)."""
    return {"HO-" + m.group(0)[3:].lower() for m in HANDOVER_ID.finditer(text or "")}


def backlog_ids(text: str | None) -> set[str]:
    """Backlog IDs in `text`, upper-cased; the parts of handover IDs are left out."""
    rest = HANDOVER_ID.sub(" ", text or "")
    return {m.group(0).upper() for m in BACKLOG_ID.finditer(rest)}


def ids(text: str | None) -> set[str]:
    return backlog_ids(text) | handover_ids(text)


def normalize(text: str | None) -> str:
    """Case-folded, every run of characters that are not letters or digits collapsed to one space, trimmed."""
    return re.sub(r"[\W_]+", " ", (text or "").casefold()).strip()


def _ref_keys(summary: dict) -> set[str]:
    keys = set()
    for ref in summary.get("refs") or []:
        keys |= handover_ids(ref) or {str(ref)}
    for tag in summary.get("tags") or []:
        if BACKLOG_ID.fullmatch(str(tag)) and not HANDOVER_ID.fullmatch(str(tag)):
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


def question_keys(summary: dict, body: str | None = None) -> tuple[set[str], set[str]]:
    """(keys, texts) of an open owner question: its own ID, the IDs in its title, its refs, its backlog-ID tags and,
    for a dispatcher idle escalation, the backlog IDs of each item line; texts: its normalized title and item texts."""
    keys = ids(summary.get("title")) | _ref_keys(summary)
    if summary.get("id"):
        keys |= handover_ids(summary["id"]) or {summary["id"]}
    texts = {normalize(summary.get("title"))}
    if "escalation" in (summary.get("tags") or []):
        for item in escalation_items(body):
            keys |= backlog_ids(item)
            texts.add(normalize(item))
    texts.discard("")
    return keys, texts


def item_keys(entry: dict) -> set[str]:
    """Keys of an idle verdict's `waiting_for_owner` entry: the IDs in its `item` and its `asked_in`."""
    keys = ids(entry.get("item"))
    if entry.get("asked_in"):
        keys |= handover_ids(entry["asked_in"]) or {entry["asked_in"].strip()}
    return keys


def new_handover_keys(summary: dict, body: str | None = None) -> set[str]:
    """Keys of a new owner handover: the IDs in its title, its refs, its backlog-ID tags and the handover IDs in its
    body (a body that says "already asked in HO-..."). Backlog IDs in the body are not keys: bodies give context and
    often name neighbouring items."""
    keys = ids(summary.get("title")) | _ref_keys(summary) | handover_ids(body)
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


def item_covering(entry: dict, questions: list[dict]) -> dict | None:
    return covering(item_keys(entry), entry.get("item") or "", questions)


def new_covering(summary: dict, body: str | None, questions: list[dict]) -> dict | None:
    return covering(new_handover_keys(summary, body), summary.get("title") or "", questions, lines=False)


def shared(a: set[str], b: set[str]) -> list[str]:
    return sorted(a & b)
