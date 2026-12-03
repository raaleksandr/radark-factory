"""A session that only waits reports `WAITING: <condition>`; the item is held, not counted as no progress (change
session-wait-holds-item, HO-20261203-sjqi). Fake `ho` and `claude`, temporary folders only."""
import datetime as dt
import hashlib
import json
import types

import radark.__main__ as main_mod
from radark import forecast, prompts
from radark import select as sel
from radark import waits
from radark.__main__ import Dispatcher, main
from radark.tests.conftest import START, item, show

A = "HO-20261203-ab12"  # product's item, kept open on purpose
B = "HO-20261203-cd34"  # app's build handover the item waits for
Z = "HO-20261203-zz99"  # unknown to the hub
OLD, NEW = "2026-12-03T09:00:00.000Z", "2026-12-03T11:00:00.000Z"


# ---- 1.1 grammar

def parsed(line):
    return waits.parse(waits.parse_wait_line(line))


def test_every_form_and_its_canonical_text():
    assert parsed(f"Done for now.\nWAITING: {B} closed").text() == f"{B} closed"
    assert parsed(f"WAITING: {B} finished").text() == f"{B} finished"
    assert parsed(f"waiting: {B.upper()} DONE").text() == f"{B} finished"  # alias, case-insensitive (A1)
    assert parsed("WAITING: time 2026-12-04T09:00").text() == "time 2026-12-04T09:00"
    assert parsed("WAITING: Time 2026-12-04 09:00").text() == "time 2026-12-04T09:00"  # space form
    assert parsed("WAITING: Goal Check").text() == "goal check"


def test_marks_and_backticks_are_ignored_and_the_last_line_counts():
    assert parsed(f"- **WAITING:** `{B} closed`").text() == f"{B} closed"
    assert parsed(f"`WAITING: {B} closed`").text() == f"{B} closed"
    assert waits.parse_wait_line(f"WAITING: {Z} closed\nmore\nWAITING: goal check") == "goal check"
    assert waits.parse_wait_line("Nothing to wait for.") is None


def test_invalid_forms():
    for line in ("WAITING: until app is ready", "WAITING: cd34 closed", f"WAITING: {B} merged",
                 "WAITING: time 2026-13-04T09:00", "WAITING: time tomorrow"):
        assert isinstance(parsed(line), waits.Invalid), line
    assert "full handover ID" in parsed("WAITING: cd34 closed").reason


# ---- 1.2 evaluation

def awaited(status="open", recipients=None, to=("app",), expects="done"):
    return {"id": B, "title": "Build", "from": "backend", "to": list(to), "expects": expects, "status": status,
            "recipients": recipients or {t: "pending" for t in to}, "events": []}


def judge(text, h=None, now=dt.datetime(2026, 12, 3, 18, 0), ended=None, since=OLD):
    ctx = waits.Context(show=lambda _id: h, now=now, goal_check_ended=ended)
    return waits.evaluate(waits.parse(text), ctx, since)


def test_handover_conditions():
    assert judge(f"{B} closed", awaited())[0] == "unmet"
    assert judge(f"{B} closed", awaited(recipients={"app": "done"}))[0] == "unmet"  # finished, not closed
    assert judge(f"{B} finished", awaited(recipients={"app": "done"}))[0] == "met"
    assert judge(f"{B} closed", awaited("closed", {"app": "done"}))[0] == "met"
    assert judge(f"{B} finished", awaited(expects="ack", recipients={"app": "acknowledged"}))[0] == "met"


def test_handover_conditions_that_go_wrong():
    assert judge(f"{B} closed", awaited(recipients={"app": "declined"})) == ("wrong", "declined by app")
    state, detail = judge(f"{B} finished", awaited("closed", {"app": "pending"}))
    assert state == "wrong" and "closed while the part of app was not finished" == detail


def test_time_and_goal_check():
    assert judge("time 2026-12-04T09:00")[0] == "unmet"
    assert judge("time 2026-12-04T09:00", now=dt.datetime(2026, 12, 4, 9, 0))[0] == "met"
    assert judge("goal check")[0] == "unmet"
    assert judge("goal check", ended="2026-12-03T08:00:00.000Z")[0] == "unmet"  # before the wait began
    assert judge("goal check", ended=NEW)[0] == "met"


# ---- 2.x loop, fake ho and claude

def setup(env, b=None, result=None, n=1):
    """A in product's inbox (acknowledged); B is app's open build handover; claude sessions end with `result`."""
    env.set_hub({f"show:{A}": {**show(A, [(OLD, "product", "ack", "On it.")], title="Ship"), "from": "app"},
                 f"show:{B}": awaited() if b is None else b,
                 "inbox:product": {"action_required": [item(A, title="Ship", sender="app", my_state="acknowledged",
                                                            last=NEW)]},
                 "inbox:app": {"action_required": []}, "inbox:backend": {"action_required": []}})
    env.set_claude([{"steps": [START], "result": {"result": r}}
                    for r in (result if isinstance(result, list) else [result or f"Waiting.\nWAITING: {B} closed"] * n)])
    lines = []
    return Dispatcher(env.cfg(), out=lines.append), lines


def update_hub(env, fn):
    data = json.loads(env.ho_data.read_text())
    fn(data)
    env.ho_data.write_text(json.dumps(data))


def log_events(env, kind):
    path = env.root / "run" / "runs.jsonl"
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    return [e for e in map(json.loads, lines) if e["event"] == kind]


def escalations(env):
    return [c for c in env.ho_calls() if c["args"][0] == "new"]


def test_reported_case_holds_until_the_awaited_handover_closes(env):  # task 2.6
    d, lines = setup(env, result=[f"Nothing to do yet.\nWAITING: {B} closed", "Closed my part."])
    for _ in range(4):
        assert d.loop(once=True) == 0
    assert len(env.claude_calls()) == 1
    rec = d.state.get(A)
    assert rec["wait"]["condition"] == f"{B} closed" and rec["wait"]["team"] == "product"
    assert rec["no_progress"] == 0 and not rec["flags"]["stalled"] and not rec["flags"]["escalated"]
    assert escalations(env) == []
    assert [x for x in lines if f"{A} " in x and "finished (" in x and x.endswith(f"); held: waits for {B} closed")]
    assert [x for x in lines if x.endswith(f"{A} (product) held: waits for {B} closed")]
    [event] = log_events(env, "waiting_on_condition")
    assert event["condition"] == f"{B} closed" and event["team"] == "product"
    assert not [x for x in lines if "no progress" in x]

    update_hub(env, lambda data: data[f"show:{B}"].update(status="closed", recipients={"app": "done"}))
    assert d.loop(once=True) == 0
    assert len(env.claude_calls()) == 2  # runs exactly once after the close
    assert "wait" not in d.state.get(A)
    assert len([x for x in lines if x.endswith(f"{A} (product): {B} closed holds; selectable again")]) == 1
    assert len(log_events(env, "wait_lifted")) == 1


def test_finished_wait_lifts_when_every_part_is_finished(env):
    d, lines = setup(env, result=f"WAITING: {B} done")
    d.loop(once=True)
    assert d.state.get(A)["wait"]["condition"] == f"{B} finished"
    update_hub(env, lambda data: data[f"show:{B}"].update(recipients={"app": "done"}))
    assert [c.handover for c in d.plan()] == [A]
    assert "wait" not in d.state.get(A)


def test_time_wait_with_a_fake_clock(env, monkeypatch):
    clock = {"now": dt.datetime(2026, 12, 3, 18, 0)}
    monkeypatch.setattr(main_mod, "local_now", lambda: clock["now"])
    d, lines = setup(env, result="WAITING: time 2026-12-04T09:00")
    d.loop(once=True)
    assert d.state.get(A)["wait"]["condition"] == "time 2026-12-04T09:00"
    clock["now"] = dt.datetime(2026, 12, 4, 8, 59)
    assert d.plan() == []
    clock["now"] = dt.datetime(2026, 12, 4, 9, 0)
    assert [c.handover for c in d.plan()] == [A]
    assert lines[-1].endswith(f"{A} (product): time 2026-12-04T09:00 holds; selectable again")


def test_time_already_past_does_not_hold(env, monkeypatch):
    monkeypatch.setattr(main_mod, "local_now", lambda: dt.datetime(2026, 12, 5, 0, 0))
    d, lines = setup(env, result="WAITING: time 2026-12-04T09:00")
    d.loop(once=True)
    rec = d.state.get(A)
    assert "wait" not in rec and rec["no_progress"] == 1  # counts as usual


def test_goal_check_wait_lifts_after_a_goal_check(env):
    d, lines = setup(env)
    d.goal = types.SimpleNamespace(check_ended=None)
    d.state.ensure(A, "product")["wait"] = {"condition": "goal check", "since": OLD, "team": "product",
                                            "phase": "act"}
    inboxes, shows = d.fetch()
    assert d.condition_waits(inboxes, shows) == {A: "product"}
    d.goal.check_ended = NEW
    assert d.condition_waits(inboxes, shows) == {} and "wait" not in d.state.get(A)


def test_condition_already_true_is_not_held(env):
    d, lines = setup(env, b=awaited(recipients={"app": "done"}), result=f"WAITING: {B} finished")
    d.loop(once=True)
    rec = d.state.get(A)
    assert "wait" not in rec and rec["no_progress"] == 1


def test_returned_by_the_sender_lifts(env):
    d, lines = setup(env)
    d.loop(once=True)
    since = d.state.get(A)["wait"]["since"]

    def returned(data):
        data["inbox:product"]["action_required"][0]["my_state"] = "returned"
        data[f"show:{A}"]["events"].append({"at": "2999-01-01T00:00:00.000Z", "team": "app", "action": "return",
                                            "body": "Please go on now.", "target": "product"})
    update_hub(env, returned)
    assert since < "2999"
    assert [c.handover for c in d.plan()] == [A]
    assert "wait" not in d.state.get(A)
    assert lines[-1].endswith(f"{A} (product): returned by app; selectable again")
    assert log_events(env, "wait_lifted")[0]["reason"] == "returned"


def test_closed_item_drops_the_wait(env):
    d, lines = setup(env)
    d.loop(once=True)
    update_hub(env, lambda data: data.update({"inbox:product": {"action_required": []}}))
    d.plan()
    assert "wait" not in d.state.get(A) and log_events(env, "wait_dropped")


def test_failing_show_keeps_the_wait(env):
    d, lines = setup(env)
    d.loop(once=True)
    update_hub(env, lambda data: data.update({f"show:{B}": {"exit": 1, "error": {"code": "usage", "message": "x"}}}))
    assert d.plan() == []
    assert d.state.get(A)["wait"]["condition"] == f"{B} closed"


def test_declined_awaited_handover_escalates(env):
    d, lines = setup(env)
    d.loop(once=True)
    update_hub(env, lambda data: data[f"show:{B}"].update(recipients={"app": "declined"}))
    assert d.plan() == []
    rec = d.state.get(A)
    assert "wait" not in rec and rec["flags"]["escalated"]
    assert rec["escalation"]["reason"] == f"wait went wrong: {B} closed: declined by app"
    assert [x for x in lines if f"{A} (product): wait went wrong: {B} closed: declined by app; escalated" in x]
    assert len(log_events(env, "wait_went_wrong")) == 1 and len(escalations(env)) == 1


def test_force_closed_awaited_handover_escalates(env):
    d, lines = setup(env, result=f"WAITING: {B} finished")
    d.loop(once=True)
    update_hub(env, lambda data: data[f"show:{B}"].update(status="closed"))
    d.plan()
    reason = d.state.get(A)["escalation"]["reason"]
    assert reason == f"wait went wrong: {B} finished: closed while the part of app was not finished"


def test_blocked_line_wins(env):
    d, lines = setup(env, result=f"BLOCKED: owner — credentials\nWAITING: {B} closed")
    d.loop(once=True)
    rec = d.state.get(A)
    assert "wait" not in rec and rec["flags"]["escalated"]
    assert log_events(env, "wait_ignored")


def invalid_case(env, result):
    d, lines = setup(env, result=result, n=3)
    for _ in range(3):
        d.loop(once=True)
    rec = d.state.get(A)
    assert "wait" not in rec
    assert len(env.claude_calls()) == 2 and rec["flags"]["stalled"]  # counted as without the line (A5)
    return lines, log_events(env, "invalid_wait")


def test_bad_grammar_is_invalid(env):
    lines, events = invalid_case(env, "WAITING: until app is ready")
    assert events[0]["line"] == "until app is ready"
    assert [x for x in lines if f'{A} (product): invalid wait "until app is ready"' in x and "not held" in x]


def test_unknown_handover_is_invalid(env):
    lines, events = invalid_case(env, f"WAITING: {Z} closed")
    assert events[0]["reason"] == "unknown handover"


def test_goal_check_outside_a_goal_run_is_invalid(env):
    lines, events = invalid_case(env, "WAITING: goal check")
    assert events[0]["reason"] == "goal check outside a goal run"


def test_the_item_itself_is_invalid(env):
    lines, events = invalid_case(env, f"WAITING: {A} closed")
    assert events[0]["reason"] == "names the item itself"


def test_other_teams_candidates_on_the_item_are_kept():
    inboxes = {"product": {"action_required": [item(A, sender="app")]}, "app": {"to_review": [item(A)]}}
    shows = {A: show(A)}
    teams = [("product", "product"), ("app", "technical")]
    found = sel.candidates(teams, inboxes, shows, {}, waits={A: "product"})
    assert [(c.team, c.kind) for c in found] == [("app", "review")]


# ---- 3.x views, plan mode, prompts

def state_sum(env):
    return hashlib.sha256((env.root / "run" / "state.json").read_bytes()).hexdigest()


def test_dry_run_and_status_list_the_wait(env, capsys, monkeypatch):
    monkeypatch.setattr(main_mod, "local_now", lambda: dt.datetime(2026, 12, 3, 18, 0))
    d, _ = setup(env, result="WAITING: time 2026-12-04T09:00")
    d.loop(once=True)
    since = d.state.get(A)["wait"]["since"]
    before = state_sum(env)
    capsys.readouterr()
    line = f"Held (waits for a condition): {A} (product) waits for time 2026-12-04T09:00 since {since}"
    for args in (["dry-run"], ["status"], ["run", "--dry-run"]):
        assert main(["--config", str(env.config_path), *args]) == 0
        out = capsys.readouterr().out
        assert line in out, args
        assert f"Would start: product" not in out
    assert state_sum(env) == before


def test_plan_mode_lifts_a_handover_wait_after_the_predicted_step():
    inboxes = {"product": {"action_required": [item(A, sender="app", last=OLD)]},
               "app": {"action_required": [{**item(B, sender="backend", last=NEW), "my_state": "pending"}]}}
    shows = {A: show(A), B: awaited()}
    teams = [("product", "product"), ("app", "technical")]
    f = forecast.simulate(teams, inboxes, shows, {}, {}, 3, NEW,
                          waits={A: {"team": "product", "condition": f"{B} finished", "since": OLD}})
    assert [(s.team, s.phase, s.handover) for s in f.steps] == [("app", "propose", B), ("app", "apply", B),
                                                                ("product", "act", A)]


def test_plan_mode_keeps_time_waits_held_with_a_note():
    inboxes = {"product": {"action_required": [item(A, sender="app")]}}
    f = forecast.simulate([("product", "product")], inboxes, {A: show(A)}, {}, {}, 2, NEW,
                          waits={A: {"team": "product", "condition": "time 2026-12-04T09:00", "since": OLD}})
    assert f.steps == [] and f"{A} waits for time 2026-12-04T09:00: not predicted" in f.notes


def test_work_prompts_name_the_wait_line():
    def cand(phase, **kw):
        return sel.Candidate(**{**dict(kind="work", team="app", handover=A, title="T", phase=phase, recency="",
                                       team_index=0), **kw})
    for c in (cand("apply", change="x"), cand("apply", change="x", return_comment="Fix."),
              cand("act", team="product"), cand("review", kind="review")):
        text = prompts.phase_prompt(c)
        for part in ("WAITING: <condition>", "<handover ID> closed", "<handover ID> finished",
                     "time <YYYY-MM-DD>T<HH:MM>", "`goal check`", "local time"):
            assert part in text, (c.phase, part)
    for c in (cand("propose"), cand("archive", kind="archive", change="x")):
        assert "WAITING:" not in prompts.phase_prompt(c), c.phase
