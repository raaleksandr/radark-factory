"""A session's reported wait: the `WAITING: <condition>` line and its condition grammar (session-wait-holds-item
D1, D2). Pure: parsing and evaluation make no hub call; callers fetch what `evaluate` reads, so later rules (RB-054,
goal ordering after `until`) can reuse the grammar with their own context.

    condition := <handover ID> ("closed" | "finished" | "done")
               | "time" <YYYY-MM-DD>("T"|" ")<HH:MM>
               | "goal check"
"""
from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass
from typing import Callable

from . import select as sel

LINE = re.compile(r"^[\s>*_\-+`]*(?:\d+[.)]\s*)?[*_]*waiting[*_]*\s*:[*_]*\s*(.+?)\s*$", re.IGNORECASE)
FULL_ID = re.compile(r"HO-\d{8}-[a-z0-9]+", re.IGNORECASE)
HANDOVER = re.compile(r"(HO-\d{8}-[a-z0-9]+)\s+(closed|finished|done)", re.IGNORECASE)
TIME = re.compile(r"time\s+(\d{4})-(\d{2})-(\d{2})[T ](\d{1,2}):(\d{2})", re.IGNORECASE)
GOAL = re.compile(r"goal\s+check", re.IGNORECASE)


@dataclass(frozen=True)
class Condition:
    kind: str  # handover | time | goal_check
    handover: str | None = None
    state: str | None = None  # closed | finished
    at: dt.datetime | None = None  # naive local time

    def text(self) -> str:
        """The canonical form shown in every line, event and view."""
        if self.kind == "handover":
            return f"{self.handover} {self.state}"
        if self.kind == "time":
            return f"time {self.at:%Y-%m-%dT%H:%M}"
        return "goal check"


@dataclass(frozen=True)
class Invalid:
    reason: str


def parse_wait_line(text: str | None) -> str | None:
    """The condition text of the last `WAITING:` line of a session's final result, or None. Leading spaces,
    Markdown list or emphasis marks and backticks around the condition are ignored."""
    found = None
    for line in (text or "").splitlines():
        m = LINE.match(line)
        if m:
            found = m.group(1).strip().strip("`*_").strip()
    return found


def parse(condition: str) -> Condition | Invalid:
    text = " ".join(condition.strip().strip("`").split())
    if m := HANDOVER.fullmatch(text):
        state = m.group(2).lower()
        return Condition("handover", handover="HO-" + m.group(1)[3:].lower(),
                         state="finished" if state == "done" else state)
    if m := TIME.fullmatch(text):
        try:
            at = dt.datetime(*(int(x) for x in m.groups()))
        except ValueError:
            return Invalid("not a valid date and time")
        return Condition("time", at=at)
    if GOAL.fullmatch(text):
        return Condition("goal_check")
    if re.match(r"(?:HO-)?[a-z0-9-]{4,}\s+(closed|finished|done)$", text, re.IGNORECASE) and not FULL_ID.match(text):
        return Invalid("a full handover ID is needed (HO-<date>-<suffix>)")
    return Invalid("not a known condition (<handover ID> closed|finished, time <YYYY-MM-DD>T<HH:MM>, goal check)")


@dataclass
class Context:
    """What `evaluate` reads: show(id) -> `ho show --json` (may raise; the caller keeps the wait then), the local
    time now, and the UTC time the last goal check session ended (None: none yet)."""
    show: Callable[[str], dict]
    now: dt.datetime
    goal_check_ended: str | None = None


def evaluate(cond: Condition, ctx: Context, since: str) -> tuple[str, str]:
    """("met" | "unmet" | "wrong", detail). since: UTC time the wait started (hub format)."""
    if cond.kind == "time":
        return ("met", "time reached") if ctx.now >= cond.at else ("unmet", "")
    if cond.kind == "goal_check":
        ended = ctx.goal_check_ended
        return ("met", "goal check ended") if ended and ended > since else ("unmet", "")
    show = ctx.show(cond.handover)
    expects = show.get("expects")
    states = show.get("recipients") or {}
    parts = {t: states.get(t, "pending") for t in show.get("to") or states}
    declined = sorted(t for t, s in parts.items() if s == "declined")
    if declined:
        return "wrong", "declined by " + ", ".join(declined)
    unfinished = sorted(t for t, s in parts.items() if not sel.part_finished(expects, s))
    closed = sel.is_closed(show)
    if closed and unfinished:
        return "wrong", "closed while the part of " + ", ".join(unfinished) + " was not finished"
    if cond.state == "closed":
        return ("met", "closed") if closed else ("unmet", "")
    return ("met", "every part finished") if not unfinished else ("unmet", "")
