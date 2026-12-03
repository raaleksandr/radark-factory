"""A session with permission denials that ends with a decision request is not escalated to the owner (change
decision-request-after-denial-not-escalated)."""
import json

from radark.__main__ import Dispatcher, goal_report
from radark.state import GoalRun
from radark.tests.conftest import START, item, show

H = "HO-20261201-ab12"  # product -> app
T0, T1 = "2026-12-01T09:00:00.000Z", "2026-12-01T10:00:00.000Z"
ASK = "Decision needed: keep v1 or move to v2?"
SYS_TMP = "/" + "tmp"
TEMP_CMD = f"sed -n 1,20p notes.md > {SYS_TMP}/n.md"
HOOK = {"tool_name": "Bash", "tool_use_id": "toolu_1", "tool_input": {"command": TEMP_CMD}}
MODE = {"tool_name": "PowerShell", "tool_use_id": "toolu_9",
        "tool_input": {"command": "Get-CimInstance Win32_Process | Stop-Process -Force"}}
LINE = (f"app {H}: session ended with a decision request despite the permission denials (Bash, PowerShell); "
        "not escalated")


def hshow(events=()):
    s = show(H, events, created=T0, title="API draft")
    s.update({"from": "product", "to": ["app"], "expects": "done", "recipients": {"app": "acknowledged"}})
    return s


def setup(env, events=((T0, "product", "seen", ""),), monkeypatch=None):
    if monkeypatch is not None:
        monkeypatch.setattr("radark.__main__.utf8_console", lambda: True)
    env.set_hub({f"show:{H}": hshow(events),
                 "inbox:app": {"action_required": [item(H, title="API draft", my_state="acknowledged", last=T0)],
                               "to_review": [], "updates": []}})
    lines = []
    d = Dispatcher(env.cfg(), out=lines.append)
    d.state.ensure(H, "app").update(change="add-api-draft", phase="propose", title="API draft")
    d.state.save()
    return d, lines


def guard_step(command=TEMP_CMD, tid="toolu_1"):
    return {"hook": "PreToolUse", "input": {"tool_name": "Bash", "tool_use_id": tid,
                                            "tool_input": {"command": command}}}


def session(*steps, result="Asked the sender.", denials=(HOOK, MODE, HOOK)):
    return {"steps": [START, *steps], "result": {"result": result, "permission_denials": list(denials)}}


def comment(text):
    return {"ho": ["comment", H, "-m", text]}


def log_events(env, kind=None):
    events = [json.loads(x) for x in (env.root / "run" / "runs.jsonl").read_text(encoding="utf-8").splitlines()]
    return [e for e in events if kind is None or e["event"] == kind]


def new_calls(env):
    return [c for c in env.ho_calls() if c["args"][0] == "new"]


def prompt_of(call):
    return "\n".join(call["argv"])


def test_denials_then_decision_request_is_not_escalated(env, monkeypatch):
    d, lines = setup(env, monkeypatch=monkeypatch)
    env.set_claude([session(guard_step(), guard_step(tid="toolu_2"), comment(ASK))])
    d.loop(once=True)
    assert len(env.claude_calls()) == 1  # no denial retry
    assert new_calls(env) == [] and not d.state.blocked(H)
    assert log_events(env, "denial_retry") == [] and log_events(env, "escalation") == []
    assert len(log_events(env, "denial")) == 3
    [event] = log_events(env, "denial_not_escalated")
    assert (event["team"], event["handover"], event["phase"], event["ended_by"]) == ("app", H, "apply",
                                                                                      "decision_request")
    assert [x["tool"] for x in event["denials"]] == ["Bash", "PowerShell", "Bash"]
    assert LINE in [x[9:] for x in lines if x[5:9] == "  ! "]
    [end] = log_events(env, "session_end")
    assert (end["outcome"], end["denials"], end["unescalated_denials"]) == ("finished", 3, 3)
    [line] = [x for x in lines if f" {H} → " in x]
    assert " → finished (" in line and line.endswith("; 3 permission denials, not escalated)")
    rec = d.state.get(H)
    assert rec["no_progress"] == 0 and rec["phase"] == "apply" and len(rec["unescalated_denials"]) == 3
    assert [(c.kind, c.team, c.handover) for c in d.plan()] == [("decision", "product", H)]


def test_denials_without_decision_request_escalate(env):
    d, _ = setup(env)
    env.set_claude([session(comment("Progress: half done"), result="Could not stop the test run.",
                            denials=[MODE])])
    d.loop(once=True)
    assert d.state.blocked(H) and "permission denied: PowerShell" in d.state.get(H)["reason"]
    [call] = new_calls(env)
    assert "permission denied: PowerShell" in call["stdin"]
    assert log_events(env, "denial_not_escalated") == []
    assert log_events(env, "session_end")[0]["outcome"] == "waiting_for_owner"


def test_decision_request_and_owner_question_for_money_escalate(env):
    d, _ = setup(env)
    env.set_claude([session(comment(ASK), denials=[MODE],
                            result="Asked.\nBLOCKED: owner — go-ahead for a paid benchmark (up to $0.30)")])
    d.loop(once=True)
    assert d.state.blocked(H) and "paid benchmark" in d.state.get(H)["reason"]
    [call] = new_calls(env)
    assert "paid benchmark" in call["stdin"]
    assert log_events(env, "denial_not_escalated") == []
    assert log_events(env, "session_end")[0]["outcome"] == "waiting_for_owner"


def test_older_decision_request_does_not_count(env):
    d, _ = setup(env, events=[(T0, "product", "seen", ""), (T1, "app", "comment", ASK),
                              (T1, "product", "comment", "Keep v1.")])
    env.set_claude([session(result="Could not stop the test run.", denials=[MODE])])
    d.loop(once=True)
    assert d.state.blocked(H) and new_calls(env)
    assert log_events(env, "denial_not_escalated") == []


def test_denied_blocked_line_with_decision_request_is_not_escalated(env):
    d, _ = setup(env)
    env.set_claude([session(comment(ASK), denials=[MODE],
                            result="Asked.\nBLOCKED: owner — denied: Stop-Process; needed for: the test run")])
    d.loop(once=True)
    assert new_calls(env) == [] and not d.state.blocked(H)
    [event] = log_events(env, "denial_not_escalated")
    assert event["ended_by"] == "decision_request"
    assert log_events(env, "blocked_on_owner") == []


def test_denials_survive_the_decision_session_and_reach_the_review(env):
    d, _ = setup(env)
    env.set_claude([session(comment(ASK), denials=[MODE]),
                    {"steps": [START, comment("Keep v1.")], "result": {"result": "Answered."}},
                    {"steps": [START], "result": {"result": "Done."}}])
    d.loop(once=True)
    d.loop(once=True)  # the sender's decision session
    calls = env.claude_calls()
    assert len(calls) == 2 and "Phase: review (decision request)" in prompt_of(calls[1])
    assert "Get-CimInstance" not in prompt_of(calls[1])
    assert d.state.get(H)["unescalated_denials"][0]["tool"] == "PowerShell"
    data = json.loads(env.ho_data.read_text())
    data["inbox:app"] = {"action_required": [], "to_review": [], "updates": []}
    data["inbox:product"] = {"action_required": [], "to_review": [item(H, title="API draft", sender="product")],
                             "updates": []}
    data[f"show:{H}"]["events"].append({"at": "2099-01-01T00:00:00.000Z", "team": "app", "action": "done",
                                        "body": "Finished."})
    env.set_hub(data)
    d.loop(once=True)
    review = prompt_of(env.claude_calls()[2])
    assert "Phase: review" in review and "(decision request)" not in review
    assert "- PowerShell: `Get-CimInstance Win32_Process | Stop-Process -Force`" in review
    assert "unescalated_denials" not in d.state.get(H)


def test_goal_report_lists_denials_of_a_decision_request_session(env):
    path = env.root / "goal.md"
    path.write_text("Finish B-1.", encoding="utf-8")
    d, _ = setup(env)
    d.start_goal(GoalRun(path, "Finish B-1.", 1, 12))
    d.goal.opening = False  # the opening goal check is not under test here (goal-ordering-holds-and-lifts D1)
    env.set_claude([session(comment(ASK), denials=[MODE])])
    d.loop()
    [x] = log_events(env, "goal_result")[0]["unescalated_denials"]
    assert (x["handover"], x["team"], x["phase"], x["tool"]) == (H, "app", "apply", "PowerShell")
    report = goal_report(d.goal, "product")
    assert "## Permission denials not escalated" in report
    assert f"- {H} (app, apply): PowerShell `Get-CimInstance Win32_Process | Stop-Process -Force`" in report
