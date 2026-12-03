"""Pick the next work item from a hub snapshot and the state (design D5). Pure functions only."""
from __future__ import annotations

import re
from dataclasses import dataclass

# a full handover ID as `ho` prints it (goal-run-keeps-paused-work-paused D1); short IDs are not resolved
HANDOVER_ID = re.compile(r"(?<![A-Za-z0-9-])[A-Za-z]+-\d{8}-[a-z0-9]{4,}(?![A-Za-z0-9-])")
PAUSED_LINE = re.compile(r"^\s*(?:[-*]\s*)*paused:", re.IGNORECASE)
PAUSED_REASON = "paused by goal"
WRAPPED_REASON = "wrapped up by the owner, not goal work"
# a worker's request for its sender's decision (worker-decision-request-gives-sender-turn D1): the first non-empty
# line of a `ho comment` starts with this marker, after spaces and Markdown list, quote or emphasis marks, any case
DECISION_LINE = re.compile(r"^[\s*_>-]*decision needed:", re.IGNORECASE)
DECISION_REASON = "sender asked for a decision"
# reviewer-team-kind R2, R3: the review request's tag, the reviewer's verdict line (first non-empty line of its
# answer, after Markdown marks, any case) and the verdict comment the dispatcher posts on the task
REVIEW_TAG = "review"
REWORK_TAG = "review-rework"  # the follow-up of a task rejected after an early close (early-close D4)
VERDICT_LINE = re.compile(r"^[\s*_>-]*verdict[*_]*\s*:[\s*_]*(accepted|rejected)\b", re.IGNORECASE)
VERDICT_COMMENT = re.compile(r"^Reviewer (\S+) verdict \(round (\d+), ([^)\s]+)\): (accepted|rejected)\b")
GATE_REASON = "waits for the reviewer's verdict"


def handover_ids(text: str) -> list[str]:
    """The full handover IDs in `text`, in order, without repeats."""
    return list(dict.fromkeys(HANDOVER_ID.findall(text or "")))


def paused_ids(goal: str) -> list[str]:
    """IDs on the goal file's `Paused:` lines (after optional `-` / `*` list marks, any case) (D1), before a whole-word
    `until`: the IDs after it belong to the condition (goal-ordering-holds-and-lifts D2). `Paused: team …` lines name
    teams, not items."""
    return list(dict.fromkeys(i for p in goal_pauses(goal) for i in p.ids))


UNTIL = re.compile(r"\buntil\b", re.IGNORECASE)
TEAM_WORD = re.compile(r"^team\b", re.IGNORECASE)
EXCEPT_GOAL = re.compile(r"\bexcept\s+goal\s+work\b", re.IGNORECASE)


@dataclass(frozen=True)
class Pause:
    """One pause of a goal run (goal-ordering-holds-and-lifts D2): handover IDs or teams, optionally ending with a
    condition of the wait grammar after `until`. `cond` is a `waits.Condition`, a `waits.Invalid` or None (no
    `until`)."""
    ids: tuple[str, ...] = ()
    teams: tuple[str, ...] = ()
    except_goal: bool = False
    until: str | None = None  # the condition text as written
    cond: object = None

    @property
    def target(self) -> str:
        return ("team " + ", ".join(self.teams)) if self.teams else ", ".join(self.ids)

    @property
    def until_text(self) -> str | None:
        """The canonical condition (`Condition.text()`), the text as written when it is invalid, None without one."""
        if self.until is None:
            return None
        return self.cond.text() if hasattr(self.cond, "text") else self.until

    @property
    def key(self) -> str:
        return self.target + (f" until {self.until_text}" if self.until is not None else "")


def parse_pause(text: str) -> Pause | None:
    """A pause from the text after `Paused:` (goal file) or a verdict's `paused` string (an optional `Paused:` prefix
    is accepted); None when it names no handover and no team (D2)."""
    from . import waits  # waits imports this module
    rest = PAUSED_LINE.sub("", text or "", count=1).strip()
    m = UNTIL.search(rest)
    if m and not (handover_ids(rest[:m.start()]) or TEAM_WORD.match(rest[:m.start()].strip())):
        m = None  # `until` before any target is prose (`Paused: (until later) HO-…`): a plain pause, as before
    target, until = (rest[:m.start()], rest[m.end():].strip().rstrip(".").strip()) if m else (rest, None)
    target = target.strip()
    cond = waits.parse(until) if until is not None else None
    if TEAM_WORD.match(target):
        names = EXCEPT_GOAL.sub(" ", TEAM_WORD.sub("", target, count=1))
        teams = tuple(dict.fromkeys(t for t in re.split(r"[\s,;]+", names.strip(" .`*_")) if t))
        if not teams:
            return None
        return Pause(teams=teams, except_goal=bool(EXCEPT_GOAL.search(target)), until=until, cond=cond)
    ids = tuple(handover_ids(target))
    if not ids:
        return None
    return Pause(ids=ids, until=until, cond=cond)


def goal_pauses(goal: str) -> list[Pause]:
    """The pauses of the goal file's `Paused:` lines, in order, without repeats (D2)."""
    found = (parse_pause(line) for line in (goal or "").splitlines() if PAUSED_LINE.match(line))
    return list({p.key: p for p in found if p is not None}.values())


def goal_text_ids(goal: str) -> list[str]:
    """IDs the goal text names outside its `Paused:` lines: goal work (D2)."""
    return list(dict.fromkeys(i for line in (goal or "").splitlines() if not PAUSED_LINE.match(line)
                              for i in handover_ids(line)))


@dataclass
class Candidate:
    kind: str  # work | review | archive | decision
    team: str
    handover: str
    title: str
    phase: str  # propose | apply | review | archive | act
    recency: str
    team_index: int
    change: str | None = None
    return_comment: str | None = None
    expects: str | None = None
    resume_session: str | None = None
    timeout_resume: dict | None = None  # the record's resume_after_timeout this candidate uses (design T4)
    review_verdicts: str | None = None  # a review candidate: the reviewer's verdicts, quoted (reviewer R6)
    goal_work: bool = False  # in a goal run: the item is goal work, picked before other work (paused-work D5)
    decision_request: str | None = None  # a decision candidate: the open requests, quoted (decision-request D3)
    askers: tuple[str, ...] = ()  # a decision candidate: the recipient teams that asked, in team order


def latest_activity(show: dict) -> str:
    """Time of the newest event that is not a plain 'seen' (same rule as ho's last_activity)."""
    times = [e["at"] for e in show.get("events", []) if e.get("action") != "seen"]
    return max(times + [show.get("created", "")])


def return_comment(show: dict, team: str) -> str | None:
    returns = [e for e in show.get("events", []) if e.get("action") == "return" and e.get("target") == team]
    return returns[-1].get("body", "").strip() if returns else None


def latest_return(show: dict, team: str) -> str | None:
    """Time of the newest `return` event that targets `team`, or None."""
    times = [e.get("at", "") for e in show.get("events", []) if e.get("action") == "return" and e.get("target") == team]
    return max(times) if times else None


def return_used(show: dict, rec: dict | None, team: str) -> bool:
    """A session of `team` for this item started after the latest return to it: the return's one session is used
    (no-loop N1)."""
    at = latest_return(show, team)
    if not at or not rec:
        return False
    return any(s.get("team") == team and (s.get("started") or "") > at for s in rec.get("sessions") or [])


def is_decision_request(event: dict) -> bool:
    """A `comment` whose first non-empty line starts with `Decision needed:` (decision-request D1)."""
    if event.get("action") != "comment":
        return False
    lines = [line for line in (event.get("body") or "").splitlines() if line.strip()]
    return bool(lines) and bool(DECISION_LINE.match(lines[0]))


def open_requests(show: dict, team: str) -> list[dict]:
    """`team`'s open decision request on the handover, as a list of at most one event: its latest request, when the
    sender team has recorded no event other than `seen` after it; none for a handover a team sent to itself (D2)."""
    sender = show.get("from")
    if not sender or sender == team:
        return []
    events = show.get("events") or []
    asked = [e for e in events if e.get("team") == team and is_decision_request(e)]
    if not asked:
        return []
    last = max(asked, key=lambda e: e.get("at", ""))
    if any(e.get("team") == sender and e.get("action") != "seen" and e.get("at", "") > last.get("at", "")
           for e in events):
        return []
    return [last]


def sender_waits(teams: list[tuple[str, str]], inboxes: dict[str, dict], shows: dict[str, dict],
                 records: dict[str, dict]) -> dict[str, list[dict]]:
    """Items held while their worker waits for its sender's decision (decision-request D5): handover ID ->
    [{team, sender, since, request, configured}], one entry per asking recipient in team order; escalated or stalled
    items and escalation handovers are left out, as in `candidates`."""
    kinds = dict(teams)
    links = escalation_links(records)
    out: dict[str, list[dict]] = {}
    for tid, _ in teams:
        for item in inboxes.get(tid, {}).get("action_required", []):
            hid = item["id"]
            if _blocked(records.get(hid)) or is_escalation(item, links) or hid not in shows:
                continue
            show = shows[hid]
            for e in open_requests(show, tid):
                out.setdefault(hid, []).append({
                    "team": tid, "sender": show.get("from"), "since": e.get("at", ""),
                    "request": (e.get("body") or "").strip(), "configured": show.get("from") in kinds})
    return out


def quoted_requests(asked: list[dict]) -> str:
    """The open requests of a handover for the sender's prompt: `<team> asks:` and the request as a quote."""
    return "\n\n".join(f"{w['team']} asks:\n" + "\n".join("> " + line for line in w["request"].splitlines())
                       for w in asked)


def is_closed(show: dict) -> bool:
    return show.get("status") == "closed" or any(e.get("action") == "close" for e in show.get("events", []))


def escalation_links(records: dict[str, dict]) -> set[str]:
    return {rec["escalation"]["handover"] for rec in records.values() if rec.get("escalation")}


def is_escalation(item: dict, links: set[str]) -> bool:
    """An escalation handover the dispatcher sent to the owner: never work or review for a team (design E5)."""
    return "escalation" in (item.get("tags") or []) or item["id"] in links


# ho's SATISFIED: the states in which a recipient's part counts as finished, per `expects` (design H1)
SATISFIED = {"ack": {"acknowledged", "declined"}, "done": {"done", "declined"}, "response": {"answered", "declined"}}


def part_finished(expects: str | None, state: str | None) -> bool:
    """`pending` and `returned` are never finished; an unknown `expects` is finished only when declined."""
    return (state or "pending") in SATISFIED.get(expects, {"declined"})


def held_items(sent: dict[str, list[dict]], records: dict[str, dict], links: set[str]) -> dict[str, list[dict]]:
    """Items held while their team waits for a handover's result (design H3).
    sent: team -> `ho list --from <team>` items; returns item -> [{handover, team, state, title}]."""
    held: dict[str, list[dict]] = {}
    for tid, handovers in sent.items():
        for h in handovers:
            if h.get("status") != "open" or is_escalation(h, links):
                continue
            states = h.get("recipients") or {}
            waits = [{"handover": h["id"], "team": r, "state": states.get(r, "pending"), "title": h.get("title") or ""}
                     for r in h.get("to") or [] if not part_finished(h.get("expects"), states.get(r, "pending"))]
            for ref in h.get("refs") or []:
                if waits and (records.get(ref) or {}).get("team") == tid:
                    held.setdefault(ref, []).extend(waits)
    return held


def delegated_items(sent: dict[str, list[dict]], inboxes: dict[str, dict], shows: dict[str, dict],
                    records: dict[str, dict], links: set[str]) -> dict[str, list[dict]]:
    """Items held because their team delegated the work to a handover it named on them (delegated-work-holds-item
    D2): for an item O in team T's `action_required`, every full handover ID named in an event of T on O other
    than `seen` counts when T created it (it is in `sent[T]`), it is open, it is not O, not an escalation and has a
    recipient whose part is not finished. A handover that also references O is left to `held_items`.
    Returns item -> [{handover, team, state, title, via: "delegated"}]."""
    held: dict[str, list[dict]] = {}
    for tid, inbox in inboxes.items():
        own = {h["id"]: h for h in sent.get(tid) or []}
        for item in inbox.get("action_required", []):
            hid, rec = item["id"], records.get(item["id"])
            if hid not in shows or is_escalation(item, links) or (rec and rec.get("team") not in (None, tid)):
                continue
            named = handover_ids("\n".join(e.get("body") or "" for e in shows[hid].get("events", [])
                                           if e.get("team") == tid and e.get("action") != "seen"))
            for nid in named:
                h = own.get(nid)
                if (h is None or nid == hid or h.get("status") != "open" or is_escalation(h, links)
                        or hid in (h.get("refs") or [])):
                    continue
                states = h.get("recipients") or {}
                held.setdefault(hid, []).extend(
                    {"handover": nid, "team": r, "state": states.get(r, "pending"), "title": h.get("title") or "",
                     "via": "delegated"}
                    for r in h.get("to") or [] if not part_finished(h.get("expects"), states.get(r, "pending")))
            if hid in held and not held[hid]:
                del held[hid]
    return held


def handovers_to_show(inboxes: dict[str, dict], records: dict[str, dict]) -> set[str]:
    """IDs the caller must fetch with `ho show` before calling `candidates`."""
    ids, links = set(), escalation_links(records)
    for inbox in inboxes.values():
        for group in ("action_required", "to_review"):
            ids.update(item["id"] for item in inbox.get(group, []) if not is_escalation(item, links))
    ids.update(hid for hid, rec in records.items() if rec.get("phase") == "done")
    return ids


def _blocked(rec: dict | None) -> bool:
    return bool(rec and (rec["flags"].get("escalated") or rec["flags"].get("stalled")))


def _resume(rec: dict | None, team: str) -> str | None:
    if rec and rec["flags"].get("keep_session") and rec["sessions"]:
        last = rec["sessions"][-1]
        if last.get("team") == team:
            return last["id"]
    return None


def _timeout_resume(rec: dict | None, team: str) -> dict | None:
    """A session of `team` ended by a time limit with progress, or interrupted: the next session resumes it once
    (design T4, sleep-aware D5)."""
    found = rec.get("resume_after_timeout") if rec else None
    return found if found and found.get("team") == team and found.get("session") else None


FULL_PHASES = ("propose", "apply", "archive")  # the `openspec` profile's work phases, the default


def work_phase(kind: str, item: dict, rec: dict | None, phases: tuple[str, ...] = FULL_PHASES) -> str:
    """`phases`: the work phases of the team's workflow profile; without propose a new handover goes straight to
    apply (workflow-profiles D6). A reviewer team: `verdict` for a review request, else `act` (reviewer R7)."""
    if kind == "reviewer":
        return "verdict" if REVIEW_TAG in (item.get("tags") or []) and item.get("refs") else "act"
    if kind == "product":
        return "act"
    if "propose" not in phases:
        return "apply"
    started = rec is not None and (rec.get("change") or rec.get("phase") in ("apply", "done"))
    return "apply" if started or item.get("my_state") == "returned" else "propose"


# ---- the reviewer (reviewer-team-kind R2-R7)

def parse_verdict(body: str | None) -> str | None:
    """`accepted` / `rejected` from the first non-empty line of a reviewer's answer, else None (R3)."""
    lines = [line for line in (body or "").splitlines() if line.strip()]
    m = VERDICT_LINE.match(lines[0]) if lines else None
    return m.group(1).lower() if m else None


def verdict_reasons(body: str | None) -> str:
    """The reviewer's answer without its verdict line."""
    lines = (body or "").strip().splitlines()
    return "\n".join(lines[1:]).strip() if lines else ""


def verdict_comment(reviewer: str, rnd: int, request: str, verdict: str, reasons: str) -> str:
    """The comment the dispatcher posts on the task as the worker team; its first line is read back by `verdicts`."""
    return f"Reviewer {reviewer} verdict (round {rnd}, {request}): {verdict}" + (f"\n\n{reasons}" if reasons else "")


def latest_done(show: dict, team: str) -> str | None:
    times = [e.get("at", "") for e in show.get("events", []) if e.get("team") == team and e.get("action") == "done"]
    return max(times) if times else None


def verdicts(show: dict, team: str) -> list[dict]:
    """The verdict comments posted on the task as `team`, oldest first: {at, reviewer, round, request, verdict,
    reasons}."""
    out = []
    for e in show.get("events", []):
        if e.get("team") != team or e.get("action") != "comment":
            continue
        m = VERDICT_COMMENT.match((e.get("body") or "").strip())
        if m:
            out.append({"at": e.get("at", ""), "reviewer": m.group(1), "round": int(m.group(2)),
                        "request": m.group(3), "verdict": m.group(4),
                        "reasons": verdict_reasons(e.get("body"))})
    return sorted(out, key=lambda v: v["at"])


def review_requests(sent: list[dict], task: str, reviewer: str | None = None) -> list[dict]:
    """The review requests a worker sent for `task` (tag `review`, `--ref <task>`), oldest first."""
    found = [h for h in sent or [] if REVIEW_TAG in (h.get("tags") or []) and task in (h.get("refs") or [])
             and (reviewer is None or reviewer in (h.get("to") or []))]
    return sorted(found, key=lambda h: h.get("created", ""))


def is_review_request(h: dict, records: dict[str, dict]) -> bool:
    """A handover tagged `review` that references a task whose record's team is its sender (R7)."""
    return REVIEW_TAG in (h.get("tags") or []) and any(
        (records.get(ref) or {}).get("team") == h.get("from") for ref in h.get("refs") or [])


def review_state(show: dict, worker: str, reviewer: str, sent: list[dict], records: dict[str, dict]) -> dict | None:
    """None when the worker's latest `done` on the task has an `accepted` verdict (or the worker has no `done`),
    else {team, reviewer, state, request}: `missing` (no request yet), `requested`, `answered` (verdict not yet
    processed), `rejected`, `escalated` (R6)."""
    t = latest_done(show, worker)
    if not t:
        return None
    entry = {"team": worker, "reviewer": reviewer, "request": None}
    newer = [v for v in verdicts(show, worker) if v["at"] > t and v["reviewer"] == reviewer]
    if newer:
        if newer[-1]["verdict"] == "accepted":
            return None
        return {**entry, "state": "rejected", "request": newer[-1]["request"]}
    reqs = [h for h in review_requests(sent, show.get("id") or "", reviewer) if h.get("created", "") > t]
    if not reqs:
        return {**entry, "state": "missing"}
    h = reqs[-1]
    rec, part = records.get(h["id"]), (h.get("recipients") or {}).get(reviewer, "pending")
    if _blocked(rec) or part == "declined":
        state = "escalated"
    elif part == "answered" or h.get("status") == "closed":
        state = "answered"
    else:
        state = "requested"
    return {**entry, "state": state, "request": h["id"]}


def open_reviews(show: dict, worker: str, reviewers: list[str], sent: list[dict],
                 records: dict[str, dict]) -> list[dict]:
    """The reviews of the worker's latest `done` on the task that have no verdict yet (early-close-waits-for-review
    D1): [{reviewer, request, state}] for each reviewer with a review request created after that `done` that is not
    closed, not declined and has no verdict on the task newer than the `done`; an answered request whose verdict the
    dispatcher has not processed yet counts as open (its verdict is not on the task). A reviewer without a request
    (`missing`) is not open: a task closed before its request was sent stays unreviewed (design A3)."""
    out = []
    for reviewer in reviewers:
        entry = review_state(show, worker, reviewer, sent, records)
        if not entry or entry["state"] in ("missing", "rejected"):
            continue
        h = next((x for x in sent or [] if x.get("id") == entry["request"]), {})
        part = (h.get("recipients") or {}).get(reviewer, "pending")
        if h.get("status") == "closed" or part == "declined":
            continue
        out.append({"reviewer": reviewer, "request": entry["request"], "state": entry["state"]})
    return out


def early_close_held(rec: dict | None) -> bool:
    """A record whose task was closed before its review and is held as awaiting review (early-close D4)."""
    ec = (rec or {}).get("early_close")
    return bool(isinstance(ec, dict) and ec.get("mode") == "hold" and not ec.get("settled"))


def review_gates(teams: list[tuple[str, str]], reviews: dict[str, list[str]], inboxes: dict[str, dict],
                 shows: dict[str, dict], sent: dict[str, list[dict]], records: dict[str, dict]) -> dict[str, list[dict]]:
    """Tasks in a sender's `to_review` whose review is not open yet (R6): task -> [entries of `review_state`], one
    per reviewer of the reviewed recipient whose record is the item's that has not accepted its latest `done`
    (generic-reviewer-team G3); empty without a reviewer (R11). `reviews`: reviewed team -> its reviewer teams."""
    gates: dict[str, list[dict]] = {}
    if not reviews:
        return gates
    for tid, _ in teams:
        for item in inboxes.get(tid, {}).get("to_review", []):
            hid = item["id"]
            show, rec = shows.get(hid), records.get(hid)
            if show is None or not rec or rec.get("team") not in reviews:
                continue
            worker = rec["team"]
            if worker not in (show.get("to") or [worker]):
                continue
            for reviewer in reviews[worker]:
                entry = review_state({**show, "id": hid}, worker, reviewer, sent.get(worker) or [], records)
                if entry:
                    gates.setdefault(hid, []).append(entry)
    return gates


def gate_text(entries: list[dict]) -> str:
    """`waits for the reviewer's verdict (qa, HO-..., requested)`."""
    return GATE_REASON + " (" + "; ".join(
        ", ".join(x for x in (e["reviewer"], e.get("request"), e["state"]) if x) for e in entries) + ")"


def quoted_verdicts(show: dict, workers: list[str]) -> str | None:
    """Every verdict on the task for the sender's review prompt (R6): reviewer, round, reasons as a quote."""
    found = [v for w in workers for v in verdicts(show, w)]
    if not found:
        return None
    return "\n\n".join(
        f"Reviewer {v['reviewer']}, round {v['round']} ({v['request']}): {v['verdict']}"
        + ("\n" + "\n".join("> " + line for line in v["reasons"].splitlines()) if v["reasons"] else "")
        for v in sorted(found, key=lambda v: v["at"]))


def candidates(teams: list[tuple[str, str]], inboxes: dict[str, dict], shows: dict[str, dict],
               records: dict[str, dict], held: dict[str, list] | None = None,
               phases: dict[str, tuple[str, ...]] | None = None, skip=None,
               skipped: list[Candidate] | None = None, reviews: dict[str, list[str]] | None = None,
               gates: dict[str, list] | None = None, waits: dict[str, str] | None = None) -> list[Candidate]:
    """teams: (id, kind) in configuration order; inboxes: team -> `ho inbox --json`;
    phases: team -> the work phases of its workflow profile (default: propose, apply, archive); a team without an
    archive phase gets no archive candidate (workflow-profiles D6);
    shows: handover ID -> `ho show --json`; records: state records by handover ID;
    held: items waiting for a handover's result (`held_items`), not offered as work (design H4); exceptions: a return
    by the sender releases a held item for one session per return (no-loop N1), and a cut session resumes once;
    skip: handover IDs paused in a goal run, which yield no candidate of any kind (paused-work D3); the candidates
    they would have yielded are appended to `skipped` when given;
    reviews: reviewed team -> its reviewer teams; gates: `review_gates` (reviewer-team-kind R6, R7);
    waits: handover ID -> the team held by a wait its session reported, which gets no candidate of any kind for that
    item; other teams' candidates on it are kept (session-wait-holds-item D4)."""
    found = _candidates(teams, inboxes, shows, records, held, phases, reviews or {}, gates or {})
    if waits:
        found = [c for c in found if waits.get(c.handover) != c.team]
    if not skip:
        return found
    if skipped is not None:
        skipped.extend(c for c in found if c.handover in skip)
    return [c for c in found if c.handover not in skip]


def _candidates(teams, inboxes, shows, records, held, phases, reviews, gates) -> list[Candidate]:
    kinds = dict(teams)
    order = {tid: i for i, (tid, _) in enumerate(teams)}
    links = escalation_links(records)
    out: list[Candidate] = []
    waits = sender_waits(teams, inboxes, shows, records)
    for tid, _ in teams:
        inbox = inboxes.get(tid, {})
        for item in inbox.get("action_required", []):
            hid, rec = item["id"], records.get(item["id"])
            if _blocked(rec) or is_escalation(item, links):
                continue
            if any(w["team"] == tid for w in waits.get(hid, [])):  # held for its sender's decision (D5)
                continue
            show = shows.get(hid, {})
            phase = work_phase(kinds[tid], item, rec, (phases or {}).get(tid, FULL_PHASES))
            timed = _timeout_resume(rec, tid)
            released = item.get("my_state") == "returned" and not return_used(show, rec, tid)  # one session (N1)
            if held and held.get(hid) and not released and not timed:
                continue
            out.append(Candidate(
                kind="work", team=tid, handover=hid, title=item.get("title", ""), phase=phase,
                recency=latest_activity(show) if show else item.get("last_activity", ""),
                team_index=order[tid], change=rec.get("change") if rec else None,
                return_comment=return_comment(show, tid) if item.get("my_state") == "returned" else None,
                expects=item.get("expects"), resume_session=timed["session"] if timed else _resume(rec, tid),
                timeout_resume=timed,
            ))
        for item in inbox.get("to_review", []):
            hid, rec = item["id"], records.get(item["id"])
            if _blocked(rec) or is_escalation(item, links) or hid in gates:  # gated until the verdict (R6)
                continue
            show = shows.get(hid, {})
            if reviews and is_review_request({**item, **show}, records):  # processed by the dispatcher (R3, R7)
                continue
            timed = _timeout_resume(rec, tid)  # the record's team is the worker; a review resume names the reviewer
            out.append(Candidate(
                kind="review", team=tid, handover=hid, title=item.get("title", ""), phase="review",
                recency=latest_activity(show) if show else item.get("last_activity", ""),
                team_index=order[tid], resume_session=timed["session"] if timed else None, timeout_resume=timed,
                review_verdicts=quoted_verdicts(show, [w for w in show.get("to") or [] if w in reviews])
                if reviews and show else None,
            ))
    for hid, asked in waits.items():  # the sender's turn (decision-request D3)
        sender = asked[0]["sender"]
        if not asked[0]["configured"]:
            continue
        show, rec = shows[hid], records.get(hid)
        timed = _timeout_resume(rec, sender)
        out.append(Candidate(
            kind="decision", team=sender, handover=hid, title=show.get("title", ""), phase="review",
            recency=max(w["since"] for w in asked), team_index=order[sender], change=rec.get("change") if rec else None,
            expects=show.get("expects"), resume_session=timed["session"] if timed else None, timeout_resume=timed,
            decision_request=quoted_requests(asked),
            askers=tuple(w["team"] for w in asked),
        ))
    for hid, rec in records.items():
        tid = rec.get("team")
        if rec.get("phase") != "done" or kinds.get(tid) != "technical" or _blocked(rec):
            continue
        if early_close_held(rec):  # closed before its review: not accepted yet (early-close D4)
            continue
        if "archive" not in (phases or {}).get(tid, FULL_PHASES):  # finished by the dispatcher without a session
            continue
        show = shows.get(hid)
        if not show or not is_closed(show):
            continue
        timed = _timeout_resume(rec, tid)
        out.append(Candidate(
            kind="archive", team=tid, handover=hid, title=show.get("title", ""), phase="archive",
            recency=latest_activity(show), team_index=order[tid], change=rec.get("change"),
            resume_session=timed["session"] if timed else _resume(rec, tid), timeout_resume=timed,
        ))
    return out


def pick(cands: list[Candidate]) -> Candidate | None:
    """Newest hub activity first; ties go to the team listed first in the configuration."""
    found = ordered(cands)
    return found[0] if found else None


def pick_free(cands: list[Candidate], busy_repos: set[str], busy_handovers: set[str],
              repo_of: dict[str, str] | None = None) -> Candidate | None:
    """The first candidate in `ordered` order whose repository and handover have no running session
    (parallel-sessions D2). repo_of: team -> resolved repository path, so two teams sharing a repository count as
    one; a team missing from it is its own repository."""
    repo_of = repo_of or {}
    for c in ordered(cands):
        if repo_of.get(c.team, c.team) not in busy_repos and c.handover not in busy_handovers:
            return c
    return None


def ordered(cands: list[Candidate]) -> list[Candidate]:
    """Newest first, ties in team order; goal work before other work (only set in a goal run, paused-work D5)."""
    by_team = sorted(cands, key=lambda c: (c.team_index, c.handover))
    newest = sorted(by_team, key=lambda c: c.recency, reverse=True)  # stable: ties keep team order
    return sorted(newest, key=lambda c: not c.goal_work)  # stable: each group keeps its order
