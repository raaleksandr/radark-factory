"""One open owner question per waiting item (change one-owner-question-per-item, HO-20261203-vbrn)."""
import json

import pytest

from radark import owner_items as oi
from radark import prompts
from radark.__main__ import Dispatcher, main, parse_idle_verdict
from radark.hub import HoError
from radark.state import GoalRun
from radark.tests.conftest import START, goal_verdict

A = "HO-20261016-aaaa"   # an open escalation about RB-7
B = "HO-20261016-bbbb"   # another open owner question, about RB-9
OLD = "2026-10-16T09:00:00.000Z"


class Clock:
    def __init__(self):
        self.t = 1000.0

    def clock(self):
        return self.t

    def check(self):
        return None


def log_events(env, kind=None):
    path = env.root / "run" / "runs.jsonl"
    events = [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []
    return [e for e in events if kind is None or e["event"] == kind]


def prompt_of(call) -> str:
    return call["argv"][call["argv"].index("-p") + 1] if "-p" in call["argv"] else call["argv"][1]


def calls(env, cmd):
    return [c for c in env.ho_calls() if c["args"][0] == cmd]


def q(hid=A, title="RB-7: choose the store price", created=OLD, state="pending", status="open", expects="response",
      tags=("escalation",), refs=(), body="Which price?", to="owner"):
    return {"id": hid, "title": title, "from": "product", "to": [to], "expects": expects, "status": status,
            "tags": list(tags), "refs": list(refs), "created": created, "last_activity": created,
            "recipients": {to: state}, "body": body, "events": []}


def summary(h):
    return {k: v for k, v in h.items() if k not in ("body", "events")}


def hub(env, *questions):
    data = {"list:product": {"items": [summary(h) for h in questions]}}
    data.update({f"show:{h['id']}": h for h in questions})
    env.set_hub(data)


def hub_data(env):
    return json.loads(env.ho_data.read_text(encoding="utf-8"))


def idle_verdict(*items, asked_in=None):
    return {"steps": [START], "result": {"structured_output": {
        "verdict": "none", "reason": "needs the owner", "waiting_for_owner": [
            {"item": i, "why": "owner decides", **({"asked_in": asked_in} if asked_in else {})} for i in items]}}}


def idle_env(env, scenarios, *questions):
    env.config_path.write_text(env.config_path.read_text().replace("[loop]", "[loop]\nidle_ask = true"))
    hub(env, *questions)
    env.set_claude(scenarios)


def disp(env, lines=None, watch=None):
    return Dispatcher(env.cfg(), out=(lines.append if lines is not None else (lambda *a: None)), watch=watch or Clock())


def new_owner(title, body="Still waiting."):
    return {"ho": ["new", "--to", "owner", "--title", title, "--expects", "response", "-m", body]}


def questions(*hs, prefixes=None):
    out = []
    for h in hs:
        keys, texts = oi.question_keys(summary(h), h.get("body"), prefixes=prefixes)
        out.append({"id": h["id"], "title": h["title"], "created": h["created"], "keys": keys, "texts": texts})
    return out


# ---- the matching rule (task 1.1)

def test_ids_and_normalize():
    assert oi.backlog_ids("RB-052: x; pub-7 and HO-20261203-AbCd", prefixes=("RB", "PUB")) == {"RB-052", "PUB-7"}
    assert oi.backlog_ids("RB-052: x; pub-7 and HO-20261203-AbCd") == {"RB-052"}  # default: capital prefixes only
    assert oi.handover_ids("see ho-20261203-AbCd") == {"HO-20261203-abcd"}
    assert oi.normalize("  The  Publication-task! ") == "the publication task"


def test_backlog_id_in_the_title_covers_an_item():
    qs = questions(q())
    assert oi.item_covering({"item": "RB-7 publication"}, qs)["id"] == A
    qs = questions(q(), prefixes=("RB", "PUB"))
    assert oi.item_covering({"item": "rb-7 publication"}, qs, prefixes=("RB", "PUB"))["id"] == A  # without case


def test_different_item_not_covered():
    assert oi.item_covering({"item": "RB-9 terms"}, questions(q())) is None


def test_asked_in_covers_an_item_without_an_id():
    qs = questions(q(title="A question about prices"))
    assert oi.item_covering({"item": "the publication task", "asked_in": A}, qs)["id"] == A


def test_items_of_a_dispatcher_idle_escalation_are_keys():
    body = prompts.idle_escalation_body("product", {"reason": "r", "waiting_for_owner": [
        {"item": "RB-3 Pricing page", "why": "price"}, {"item": "the terms page", "why": "legal"}]})
    qs = questions(q(title="product: 2 backlog items wait for the owner", body=body))
    assert oi.item_covering({"item": "RB-3"}, qs)["id"] == A
    assert oi.item_covering({"item": "The terms page"}, qs)["id"] == A  # text fallback: no key on the item
    assert oi.item_covering({"item": "the terms"}, qs) is None


def test_text_fallback_only_without_keys():
    qs = questions(q(title="Choose the store price"))
    assert oi.item_covering({"item": "choose the store price!"}, qs)["id"] == A
    assert oi.item_covering({"item": "choose a store price"}, qs) is None
    assert oi.item_covering({"item": "RB-4 choose the store price"}, qs) is None  # has a key that does not match


def test_ref_overlap_and_body_handover_ids_of_a_new_handover():
    qs = questions(q())
    assert oi.new_covering({"title": "Price, again", "refs": [A]}, "", qs)["id"] == A
    assert oi.new_covering({"title": "Price, again"}, f"Already escalated in {A.upper()}.", qs)["id"] == A
    assert oi.new_covering({"title": "RB-7: still waiting"}, "", qs)["id"] == A


def test_backlog_ids_in_a_new_handovers_body_are_not_keys():
    assert oi.new_covering({"title": "RB-9: the terms"}, "Unlike RB-7, this needs legal advice.", questions(q())) is None


def test_oldest_of_two_matches_covers():
    later = q(B, created="2026-10-17T09:00:00.000Z")
    assert oi.item_covering({"item": "RB-7"}, questions(later, q()))["id"] == A


# ---- backlog-ID prefixes (backlog-id-prefixes, HO-20261203-dnbo)

def test_default_rule_reads_no_technical_tokens():
    text = "UTF-8, SHA-256, SHA3-256, ISO-8601, RFC-9110, phase-2, v-1, X-1, md-5 and HO-20261203-abcd"
    assert oi.backlog_ids(text) == set()
    assert oi.backlog_ids("RB-7 and BL-12, APP2-3") == {"RB-7", "BL-12", "APP2-3"}
    assert not oi.is_backlog_id("HO-20261203-abcd") and oi.is_backlog_id("RB-7") and not oi.is_backlog_id("SHA-256")


def test_questions_sharing_only_a_technical_token_are_not_matched():
    qs = questions(q(title="Export files as UTF-8", tags=("escalation", "SHA-256")))
    assert qs[0]["keys"] == {A}
    assert oi.item_covering({"item": "Store logs as UTF-8 with a SHA-256 checksum"}, qs) is None
    assert oi.new_covering({"title": "UTF-8 in the import"}, "", questions(q(title="UTF-8 in the export"))) is None
    body = prompts.idle_escalation_body("product", {"reason": "r", "waiting_for_owner": [
        {"item": "SHA-256 checksums", "why": "w"}]})
    qs = questions(q(title="product: 1 backlog item waits for the owner", body=body))
    assert oi.item_covering({"item": "SHA-256 of the logs"}, qs) is None
    assert oi.new_covering({"title": "Checksums", "tags": ["SHA-256"]}, "", qs) is None


def test_configured_prefixes_replace_the_default():
    bl = ("BL",)
    qs = questions(q(title="BL-12: choose the price"), prefixes=bl)
    assert oi.item_covering({"item": "bl-12 publication"}, qs, prefixes=bl)["id"] == A
    assert oi.new_covering({"title": "x", "tags": ["bl-12"]}, "", qs, prefixes=bl)["id"] == A
    qs = questions(q(), prefixes=bl)  # titled RB-7
    assert oi.item_covering({"item": "RB-7 publication"}, qs, prefixes=bl) is None
    assert oi.backlog_ids("UTF-8 and BL-1", prefixes=("UTF", "BL")) == {"UTF-8", "BL-1"}  # the owner's list rules
    none = ()
    qs = questions(q(), prefixes=none)
    assert qs[0]["keys"] == {A} and oi.backlog_ids("RB-7 BL-12", prefixes=none) == set()
    assert oi.item_covering({"item": "RB-7 publication", "asked_in": A}, qs, prefixes=none)["id"] == A
    assert oi.new_covering({"title": "x", "refs": [A]}, "", qs, prefixes=none)["id"] == A


def test_dispatcher_uses_the_configured_prefixes(env):
    idle_env(env, [idle_verdict("BL-12 publication")], q(title="BL-12: choose the price"))
    env.config_path.write_text('backlog_prefixes = ["bl"]\n' + env.config_path.read_text())
    assert env.cfg().backlog_prefixes == ("BL",)
    disp(env).loop(once=True)
    assert calls(env, "new") == [] and len(log_events(env, "idle_escalation_skipped")) == 1


def test_dispatcher_default_escalates_an_item_sharing_only_utf8(env):
    idle_env(env, [idle_verdict("Store logs as UTF-8")], q(title="Export files as UTF-8"))
    disp(env).loop(once=True)
    assert len(calls(env, "new")) == 1 and log_events(env, "idle_escalation_skipped") == []


# ---- open owner questions and prompts (tasks 2.1, 2.2)

def test_open_owner_questions_only_unfinished(env):
    hub(env, q(A), q(B, title="RB-9", state="pending"),
        q("HO-20261016-cccc", title="RB-1", state="answered"),
        q("HO-20261016-dddd", title="RB-2", state="declined"),
        q("HO-20261016-eeee", title="RB-3", status="closed"),
        q("HO-20261016-ffff", title="RB-4", expects="ack", state="acknowledged"),
        q("HO-20261016-gggg", title="RB-5", to="app"))
    assert [x["id"] for x in disp(env).open_owner_questions("product")] == [A, B]


def test_failed_show_keeps_the_question_with_its_summary_keys(env):
    hub(env, q())
    data = hub_data(env)
    data.pop(f"show:{A}")
    env.set_hub(data)
    (found,) = disp(env).open_owner_questions("product")
    assert A in found["keys"] and "RB-7" in found["keys"]


def test_block_text_and_absent_without_questions():
    block = prompts.open_owner_questions_block([{"id": A, "title": "RB-7: price", "created": "2026-10-16 11:00"}],
                                               "owner", idle=True)
    assert f'- {A} "RB-7: price" (created 2026-10-16 11:00)' in block and "still unanswered" in block
    assert "ho comment <ID>" in block and "asked_in" in block
    assert "asked_in" not in prompts.open_owner_questions_block([{"id": A, "title": "t", "created": "c"}])
    assert prompts.open_owner_questions_block([]) == ""
    assert prompts.idle_prompt() == prompts.idle_prompt(owner_questions="")


def test_asked_in_parsed_and_optional():
    r = type("R", (), {"structured": {"verdict": "none", "reason": "r", "waiting_for_owner": [
        {"item": "x", "why": "y", "asked_in": f" {A} "}, {"item": "z", "why": "w"}, {"item": "v", "why": "u",
                                                                                     "asked_in": ""}]}})()
    assert parse_idle_verdict(r)["waiting_for_owner"] == [{"item": "x", "why": "y", "asked_in": A},
                                                          {"item": "z", "why": "w"}, {"item": "v", "why": "u"}]
    assert "asked_in" in prompts.IDLE_SCHEMA["properties"]["waiting_for_owner"]["items"]["properties"]
    assert "asked_in" not in prompts.IDLE_SCHEMA["properties"]["waiting_for_owner"]["items"]["required"]


# ---- idle escalation per item (task 3.1)

def test_reported_case_no_second_question_on_hub_activity_and_by_time(env):
    idle_env(env, [idle_verdict("RB-7 publication")] * 2, q())
    lines, c = [], Clock()
    d = disp(env, lines, c)
    d.loop(once=True)
    text = prompt_of(env.claude_calls()[0])
    assert f'- {A} "RB-7: choose the store price" (created ' in text and "still unanswered" in text
    assert calls(env, "new") == []
    skipped = log_events(env, "idle_escalation_skipped")[0]
    assert skipped["open"] == {"RB-7 publication": A} and skipped["waiting"] == [f"{A} closed"]
    assert any(f"idle: waiting: {A} closed - every owner item is already asked there" in x for x in lines)
    c.t += 3600  # the re-ask by time still runs (A1) but does not re-escalate
    d.loop(once=True)
    assert len(env.claude_calls()) == 2 and log_events(env, "idle_ask")[1]["cause"] == "time"
    assert calls(env, "new") == [] and len(log_events(env, "idle_escalation_skipped")) == 2


def test_uncovered_item_is_escalated_and_body_names_the_open_one(env):
    idle_env(env, [idle_verdict("RB-7 publication", "RB-9 terms")], q())
    disp(env).loop(once=True)
    (new,) = calls(env, "new")
    assert "1 backlog item wait" in new["args"][new["args"].index("--title") + 1]
    assert "- RB-9 terms: owner decides" in new["stdin"]
    assert f"Already asked and still open: RB-7 publication in {A}" in new["stdin"]
    assert "- RB-7 publication:" not in new["stdin"]
    assert log_events(env, "escalation_sent")[0]["open"] == {"RB-7 publication": A}


def test_escalated_again_after_the_owner_answered(env):
    idle_env(env, [idle_verdict("RB-7 publication")], q(state="answered"))
    disp(env).loop(once=True)
    assert len(calls(env, "new")) == 1


def test_hub_not_readable_falls_back_to_the_same_set(env, monkeypatch):
    hub(env)
    d = disp(env)
    monkeypatch.setattr(d.hub, "sent_by", lambda team: (_ for _ in ()).throw(HoError("down")))
    d.state.meta["idle_escalated_items"] = ["RB-7"]
    v = {"verdict": "none", "reason": "r", "waiting_for_owner": [{"item": "RB-7", "why": "w"}]}
    assert d.idle_escalation("product", v) == []
    assert calls(env, "new") == [] and log_events(env, "idle_escalation_skipped")[0]["items"] == ["RB-7"]
    d.state.meta["idle_escalated_items"] = ["RB-6"]
    d.idle_escalation("product", v)
    assert len(calls(env, "new")) == 1


# ---- the duplicate guard (task 4.1)

def test_idle_session_duplicate_is_folded(env):
    idle_env(env, [{"steps": [START, new_owner("RB-7: still waiting for the price", f"Already asked in {A}.")],
                    "result": {"structured_output": {"verdict": "none", "reason": "r", "waiting_for_owner": []}}}],
             q())
    lines = []
    disp(env, lines).loop(once=True)
    data = hub_data(env)
    dup = next(k[5:] for k in data if k.startswith("show:") and k != f"show:{A}")
    (comment,) = [e for e in data[f"show:{A}"]["events"] if e["action"] == "comment"]
    assert comment["team"] == "product" and dup in comment["body"] and "RB-7: still waiting" in comment["body"]
    assert f"> Already asked in {A}." in comment["body"]
    assert data[f"show:{dup}"]["status"] == "closed"
    (close,) = calls(env, "close")
    assert close["team"] == "product" and "--force" in close["args"] and A in " ".join(close["args"])
    assert any(f"owner question {dup} is about the same item as open {A}: folded into it" in x for x in lines)
    (event,) = log_events(env, "owner_duplicate_folded")
    assert (event["into"], event["session"], event["step"]) == (A, "idle ask", "idle")


def test_body_naming_the_open_id_is_enough(env):
    idle_env(env, [{"steps": [START, new_owner("The price question", f"Escalated already in {A}.")],
                    "result": {"structured_output": {"verdict": "none", "reason": "r", "waiting_for_owner": []}}}],
             q())
    disp(env).loop(once=True)
    assert len(log_events(env, "owner_duplicate_folded")) == 1


def test_question_about_another_item_untouched(env):
    idle_env(env, [{"steps": [START, new_owner("RB-9: the terms page", "Unlike RB-7, legal.")],
                    "result": {"structured_output": {"verdict": "none", "reason": "r", "waiting_for_owner": []}}}],
             q())
    disp(env).loop(once=True)
    assert calls(env, "close") == [] and calls(env, "comment") == []
    assert log_events(env, "owner_duplicate_folded") == []


def test_comment_failure_keeps_the_duplicate(env):
    idle_env(env, [{"steps": [START, new_owner("RB-7: again")],
                    "result": {"structured_output": {"verdict": "none", "reason": "r", "waiting_for_owner": []}}}],
             q())
    data = hub_data(env)
    data["comment"] = {"exit": 1, "error": {"code": "io", "message": "disk full"}}
    env.set_hub(data)
    lines = []
    disp(env, lines).loop(once=True)
    assert calls(env, "close") == []
    (kept,) = log_events(env, "owner_duplicate_kept")
    assert kept["commented"] is False and "disk full" in kept["error"]
    assert any("! owner question" in x and "kept" in x for x in lines)


def test_close_failure_after_the_comment_keeps_it_with_commented(env):
    idle_env(env, [{"steps": [START, new_owner("RB-7: again")],
                    "result": {"structured_output": {"verdict": "none", "reason": "r", "waiting_for_owner": []}}}],
             q())
    data = hub_data(env)
    data["close"] = {"exit": 1, "error": {"code": "io", "message": "locked"}}
    env.set_hub(data)
    disp(env).loop(once=True)
    (kept,) = log_events(env, "owner_duplicate_kept")
    assert kept["commented"] is True and len(calls(env, "comment")) == 1


def test_not_folded_after_the_owner_answered(env):
    idle_env(env, [{"steps": [START, new_owner("RB-7: again")],
                    "result": {"structured_output": {"verdict": "none", "reason": "r", "waiting_for_owner": []}}}],
             q(state="answered"))
    disp(env).loop(once=True)
    assert calls(env, "close") == [] and log_events(env, "owner_duplicate_folded") == []


def test_interrupted_session_still_guarded(env):
    idle_env(env, [{"steps": [START, new_owner("RB-7: again")], "result": None, "exit": 130}], q())
    d = disp(env)
    monkey = {"outcome": "interrupted"}
    real = d.session

    def session(*a, **k):
        r = real(*a, **k)
        r.outcome = monkey["outcome"]
        return r

    d.session = session
    d.loop(once=True)
    assert len(log_events(env, "owner_duplicate_folded")) == 1


def test_goal_check_duplicate_folded_and_prompt_names_the_question(env):
    hub(env, q())
    env.set_claude([{"steps": [START, new_owner("RB-7: price still open"),
                               new_owner("RB-9: the terms page")], "result": goal_verdict("continue")}])
    path = env.root / "goal.md"
    path.write_text("Finish RB-7 and RB-9.", encoding="utf-8")
    lines = []
    d = Dispatcher(env.cfg(), out=lines.append)
    d.start_goal(GoalRun(path, path.read_text(encoding="utf-8"), 40, 12))
    d.goal.opening = False
    d.goal_check()
    text = prompt_of(env.claude_calls()[0])
    assert f'- {A} "RB-7: choose the store price"' in text and "ho comment <ID>" in text and "asked_in" not in text
    (event,) = log_events(env, "owner_duplicate_folded")
    assert (event["into"], event["session"], event["step"]) == (A, "goal check", "goal")
    assert len(calls(env, "close")) == 1  # the RB-9 question stays open


# ---- dry run (task 5.1)

def test_dry_run_lists_the_open_owner_questions(env, capsys):
    env.config_path.write_text(env.config_path.read_text().replace("[loop]", "[loop]\nidle_ask = true"))
    hub(env, q())
    assert main(["--config", str(env.config_path), "dry-run"]) == 0
    out = capsys.readouterr().out
    assert f'Open owner questions the idle ask would name: {A} "RB-7: choose the store price".' in out
    assert f'- {A} "RB-7: choose the store price" (created ' in out
    assert env.claude_calls() == []
