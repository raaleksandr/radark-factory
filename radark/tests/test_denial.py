"""A permission denial in a session that completed its phase is not escalated (change
escalate-denial-only-if-phase-incomplete)."""
import json

import pytest

from radark import prompts
from radark.__main__ import Dispatcher, denial_question, goal_report, hook_denials
from radark.runner import SessionResult
from radark.select import Candidate
from radark.state import GoalRun
from radark.tests.conftest import START, item, show

A = "HO-20261016-aaaa"
BEFORE = "2026-10-16T09:30:00.000Z"
LATER = "2099-01-01T00:00:00.000Z"
SINCE = "2026-10-16T10:00:00.000Z"
STOP = {"tool_name": "PowerShell", "tool_use_id": "t1",
        "tool_input": {"command": "Get-CimInstance Win32_Process | Stop-Process -Force"}}
DONE = [(LATER, "app", "done", "All tasks finished.")]


def disp(env, lines=None):
    return Dispatcher(env.cfg(), out=(lines.append if lines is not None else (lambda *a: None)))


def log_events(env, kind=None):
    events = [json.loads(x) for x in (env.root / "run" / "runs.jsonl").read_text(encoding="utf-8").splitlines()]
    return [e for e in events if kind is None or e["event"] == kind]


def new_calls(env):
    return [c for c in env.ho_calls() if c["args"][0] == "new"]


def prompt_of(call) -> str:
    return call["argv"][call["argv"].index("-p") + 1] if "-p" in call["argv"] else call["argv"][1]


def apply_item(env, events=(), lines=None):
    env.set_hub({"inbox:app": {"action_required": [item(A, my_state="acknowledged")]},
                 f"show:{A}": show(A, events)})
    d = disp(env, lines)
    d.state.ensure(A, "app").update(change="add-x", phase="propose")
    d.state.save()
    return d


def denied(*steps, result="Done; stopped the test run with TaskStop instead.", denials=(STOP,)):
    return {"steps": [START, *steps], "result": {"result": result, "permission_denials": list(denials)}}


def result(phase="apply", **kw):
    base = dict(run_id="run-1", session_id="sess-1", team="app", handover=A, phase=phase, started=SINCE,
                outcome="waiting_for_owner", exit_code=0, has_result=True, hooks_loaded=True, denials=[STOP])
    base.update(kw)
    return SessionResult(**base)


def cand_for(d, phase, team="app"):
    return Candidate(kind=phase if phase in ("review", "archive") else "work", team=team, handover=A, title="Task",
                     phase=phase, recency="", team_index=0, change="add-x")


# ---- the completion check (task 1.1)

@pytest.mark.parametrize("phase, events, complete", [
    ("apply", DONE, True),
    ("apply", [(LATER, "app", "decline", "Not possible.")], True),
    ("apply", [(LATER, "app", "comment", "Half way.")], False),
    ("apply", [(BEFORE, "app", "done", "An earlier round.")], False),
    ("act", DONE, True),
    ("review", [(LATER, "product", "close", "")], True),
    ("review", [(LATER, "product", "return", "Add a header.", "app")], True),
    ("review", [(LATER, "product", "comment", "Looking.")], False),
    ("review", [(BEFORE, "product", "close", "")], False),
])
def test_phase_complete_from_hub_events(env, phase, events, complete):
    env.set_hub({f"show:{A}": show(A, events)})
    d = disp(env)
    team = "product" if phase == "review" else "app"
    rec = d.state.ensure(A, "app")
    assert d.phase_complete(cand_for(d, phase, team), rec, result(phase), SINCE) is complete


def test_phase_complete_when_ho_show_fails(env):
    env.set_hub({f"show:{A}": {"exit": 1, "error": {"code": "io", "message": "hub unreadable"}}})
    d = disp(env)
    assert d.phase_complete(cand_for(d, "apply"), d.state.ensure(A, "app"), result(), SINCE) is False


def test_phase_complete_propose_and_archive(env):
    env.set_hub({})
    d = disp(env)
    rec = d.state.ensure(A, "app")
    assert d.phase_complete(cand_for(d, "propose"), rec, result("propose", result_text="CHANGE: add-x"), SINCE)
    assert not d.phase_complete(cand_for(d, "propose"), rec, result("propose", result_text="No change."), SINCE)
    rec["change"] = "add-x"
    changes = env.root / "repos" / "app" / "openspec" / "changes"
    (changes / "add-x").mkdir()
    assert not d.phase_complete(cand_for(d, "archive"), rec, result("archive"), SINCE)
    (changes / "add-x").rmdir()
    assert d.phase_complete(cand_for(d, "archive"), rec, result("archive"), SINCE)
    rec["change"] = None
    assert not d.phase_complete(cand_for(d, "archive"), rec, result("archive"), SINCE)


# ---- the outcome (task 1.2)

def test_denial_in_completed_apply_is_not_escalated(env):
    d = apply_item(env, DONE)
    env.set_claude([denied()])
    d.loop(once=True)
    rec = d.state.get(A)
    assert new_calls(env) == [] and not d.state.blocked(A)
    assert rec["phase"] == "done" and rec["no_progress"] == 0
    data = json.loads(env.ho_data.read_text())
    data.pop("inbox:app")
    data["inbox:product"] = {"to_review": [item(A, sender="product")]}
    env.set_hub(data)
    (cand,) = d.plan()
    assert (cand.kind, cand.team, cand.phase) == ("review", "product", "review")


def test_denial_without_done_escalates(env):
    d = apply_item(env)
    env.set_claude([denied(result="Could not stop the test run.")])
    d.loop(once=True)
    assert d.state.blocked(A) and "permission denied: PowerShell" in d.state.get(A)["reason"]
    [call] = new_calls(env)
    assert "permission denied: PowerShell" in call["stdin"]
    assert log_events(env, "denial_not_escalated") == []


def test_denial_and_escalation_marker_escalate_with_both_reasons(env):
    d = apply_item(env, DONE)
    risky = {"hook": "PreToolUse", "input": {"tool_name": "AskUserQuestion",
                                             "tool_input": {"questions": [{"question": "Push to the remote?"}]}}}
    env.set_claude([denied(risky)])
    d.loop(once=True)
    reason = d.state.get(A)["reason"]
    assert d.state.blocked(A) and "asked:" in reason and "permission denied: PowerShell" in reason


def test_denial_in_session_cut_by_max_time_escalates(env):
    env.set_hub({f"show:{A}": show(A, DONE)})
    d = disp(env)
    rec = d.state.ensure(A, "app")
    r = result(exit_code=None, has_result=False, timed_out=True, timeout_reason="max_time", killed=True)
    d.after_session(cand_for(d, "apply"), rec, r, SINCE)
    assert r.outcome == "waiting_for_owner" and d.state.blocked(A)
    assert "permission denied: PowerShell" in rec["reason"]


def test_denial_in_propose_that_created_its_change(env):
    env.set_hub({"inbox:app": {"action_required": [item(A)]}, f"show:{A}": show(A)})
    env.set_claude([denied(result="Created the change.\nCHANGE: add-x")])
    d = disp(env)
    d.loop(once=True)
    rec = d.state.get(A)
    assert not d.state.blocked(A) and (rec["change"], rec["phase"]) == ("add-x", "propose")


# ---- visibility (tasks 2.1, 2.2)

def test_console_and_run_log(env, monkeypatch):
    monkeypatch.setattr("radark.__main__.utf8_console", lambda: True)
    lines = []
    d = apply_item(env, DONE, lines)
    env.set_claude([denied()])
    d.loop(once=True)
    marked = [x[9:] for x in lines if x[5:9] == "  ! "]
    assert marked == [f"app {A}: permission denied: PowerShell",
                      f"app {A}: phase completed despite the permission denial (PowerShell); not escalated"]
    assert [e["event"] for e in log_events(env) if e["event"].startswith("denial")] == [
        "denial", "denial_not_escalated"]
    [event] = log_events(env, "denial_not_escalated")
    session = log_events(env, "session_end")[0]["session"]
    assert (event["team"], event["handover"], event["phase"], event["session"]) == ("app", A, "apply", session)
    [x] = event["denials"]
    assert (x["tool"], x["input"], x["phase"], x["session"]) == (
        "PowerShell", STOP["tool_input"]["command"], "apply", session)
    [end] = log_events(env, "session_end")  # decided before it is reported (finished-outcome-after-denial D1)
    assert (end["outcome"], end["denials"], end["unescalated_denials"]) == ("finished", 1, 1)


# ---- the reported outcome (change finished-outcome-after-denial)

def end_lines(lines):
    return [x for x in lines if f" {A} → " in x]


def test_finished_end_line_with_one_denial(env, monkeypatch):
    monkeypatch.setattr("radark.__main__.utf8_console", lambda: True)
    lines = []
    d = apply_item(env, DONE, lines)
    env.set_claude([denied()])
    d.loop(once=True)
    [line] = end_lines(lines)
    assert line[7:].startswith(f"app · apply · {A} → finished (")
    assert line.endswith("; 1 permission denial, not escalated)")
    [end] = log_events(env, "session_end")
    assert (end["outcome"], end["denials"], end["unescalated_denials"]) == ("finished", 1, 1)
    [entry] = d.state.get(A)["sessions"]
    assert (entry["outcome"], entry["unescalated_denials"]) == ("finished", 1)
    assert not [x for x in lines if "waiting_for_owner" in x]
    assert "waiting_for_owner" not in json.dumps(d.state.get(A))
    first = next(i for i, x in enumerate(lines) if "permission denied: PowerShell" in x)
    last = next(i for i, x in enumerate(lines) if "phase completed despite" in x)
    assert first < lines.index(line) < last  # the same order as before, with the right word (design D2)


def test_finished_end_line_with_two_denials(env, monkeypatch):
    monkeypatch.setattr("radark.__main__.utf8_console", lambda: True)
    lines = []
    d = apply_item(env, DONE, lines)
    env.set_claude([denied(denials=[STOP, {"tool_name": "Bash", "tool_input": {"command": "kill 1"}}])])
    d.loop(once=True)
    [line] = end_lines(lines)
    assert " → finished (" in line and line.endswith("; 2 permission denials, not escalated)")
    [end] = log_events(env, "session_end")
    assert (end["outcome"], end["denials"], end["unescalated_denials"]) == ("finished", 2, 2)


@pytest.mark.parametrize("case", ["marker", "not_done"])
def test_escalated_denial_still_waits_for_the_owner(env, monkeypatch, case):
    monkeypatch.setattr("radark.__main__.utf8_console", lambda: True)
    lines = []
    if case == "marker":
        d = apply_item(env, DONE, lines)
        risky = {"hook": "PreToolUse", "input": {"tool_name": "AskUserQuestion",
                                                 "tool_input": {"questions": [{"question": "Push to the remote?"}]}}}
        env.set_claude([denied(risky)])
    else:
        d = apply_item(env, (), lines)
        env.set_claude([denied(result="Could not stop the test run.")])
    d.loop(once=True)
    [line] = end_lines(lines)
    assert " → waiting_for_owner (" in line and "not escalated" not in line
    [end] = log_events(env, "session_end")
    assert end["outcome"] == "waiting_for_owner" and "unescalated_denials" not in end
    [entry] = d.state.get(A)["sessions"]
    assert entry["outcome"] == "waiting_for_owner" and "unescalated_denials" not in entry
    assert d.state.blocked(A) and log_events(env, "denial_not_escalated") == []


def test_review_prompt_names_denials():
    c = Candidate(kind="review", team="product", handover=A, title="Task", phase="review", recency="",
                  team_index=0)
    text = prompts.phase_prompt(c, denials=[{"tool": "PowerShell", "input": "Stop-Process -Force"}])
    assert "were denied by the permission mode" in text and "- PowerShell: `Stop-Process -Force`" in text
    assert "if something was, return the handover" in text
    assert "denied" not in prompts.phase_prompt(c) and prompts.phase_prompt(c) == prompts.phase_prompt(c, denials=[])


def test_long_input_is_shortened(env):
    d = apply_item(env, DONE)
    env.set_claude([denied(denials=[{"tool_name": "Bash", "tool_input": {"command": "x" * 500}},
                                    {"tool_name": "WebFetch", "tool_input": {"url": "https://example.org"}}])])
    d.loop(once=True)
    first, second = d.state.get(A)["unescalated_denials"]
    assert len(first["input"]) == 200 and first["input"].startswith("xxx")
    assert second["input"] == '{"url": "https://example.org"}'


def test_review_after_not_escalated_denial(env):
    d = apply_item(env, DONE)
    env.set_claude([denied(), {"steps": [START], "result": {"result": "Returned."}},
                    {"steps": [START], "result": {"result": "Fixed."}}])
    d.loop(once=True)
    assert d.state.get(A)["unescalated_denials"][0]["tool"] == "PowerShell"
    data = json.loads(env.ho_data.read_text())
    data.pop("inbox:app")
    data["inbox:product"] = {"to_review": [item(A, sender="product")]}
    env.set_hub(data)
    d.loop(once=True)
    review = prompt_of(env.claude_calls()[1])
    assert "Phase: review" in review and "- PowerShell: `Get-CimInstance Win32_Process | Stop-Process -Force`" in review
    assert "unescalated_denials" not in d.state.get(A)
    data = json.loads(env.ho_data.read_text())  # returned to the worker: a fresh apply
    data.pop("inbox:product")
    data["inbox:app"] = {"action_required": [item(A, my_state="returned")]}
    data[f"show:{A}"]["events"].append({"at": LATER, "team": "product", "action": "return",
                                        "body": "Add a header.", "target": "app"})
    env.set_hub(data)
    d.loop(once=True)
    apply = prompt_of(env.claude_calls()[2])
    assert "Phase: apply" in apply and "denied" not in apply and "unescalated_denials" not in d.state.get(A)


# ---- the goal report (task 2.3)

def test_goal_report_lists_denials_not_escalated(env):
    path = env.root / "goal.md"
    path.write_text("Finish B-1.", encoding="utf-8")
    d = apply_item(env, DONE)
    d.start_goal(GoalRun(path, "Finish B-1.", 1, 12))
    d.goal.opening = False  # the opening goal check is not under test here (goal-ordering-holds-and-lifts D1)
    env.set_claude([denied()])
    assert d.loop() == 6  # the session limit ends the run
    [x] = log_events(env, "goal_result")[0]["unescalated_denials"]
    assert (x["handover"], x["team"], x["phase"], x["tool"]) == (A, "app", "apply", "PowerShell")
    report = goal_report(d.goal, "product")
    assert "## Permission denials not escalated" in report
    [step] = [x for x in d.goal.steps if f" {A} " in x]
    assert " finished (" in step and step.endswith("; 1 permission denial, not escalated)")
    assert step in report and "waiting_for_owner" not in report
    assert (f"- {A} (app, apply): PowerShell `Get-CimInstance Win32_Process | Stop-Process -Force`"
            in report)


def test_goal_report_without_denials(env):
    path = env.root / "goal.md"
    path.write_text("Finish B-1.", encoding="utf-8")
    d = apply_item(env, DONE)
    d.start_goal(GoalRun(path, "Finish B-1.", 1, 12))
    d.goal.opening = False  # the opening goal check is not under test here (goal-ordering-holds-and-lifts D1)
    env.set_claude([{"steps": [START], "result": {"result": "Done."}}])
    assert d.loop() == 6
    assert log_events(env, "goal_result")[0]["unescalated_denials"] == []
    assert "Permission denials not escalated" not in goal_report(d.goal, "product")


# ---- one retry of a denial with a named allowed way (change denial-with-allowed-way-retried-once)

SYS_TMP = "/" + "tmp"
TEMP_CMD = f"sed -n 1,20p notes.md > {SYS_TMP}/n.md"
TEMP_DENIAL = {"tool_name": "Bash", "tool_use_id": "toolu_1", "tool_input": {"command": TEMP_CMD}}
MODE_DENIAL = {"tool_name": "Bash", "tool_use_id": "toolu_9", "tool_input": {"command": "git push"}}


def guard_step(command=TEMP_CMD, tid="toolu_1"):
    """A real PreToolUse call: the guard hook denies it and writes its marker."""
    return {"hook": "PreToolUse", "input": {"tool_name": "Bash", "tool_use_id": tid,
                                            "tool_input": {"command": command}}}


def retry_item(env, lines=None):
    d = apply_item(env, (), lines)
    data = json.loads(env.ho_data.read_text())
    data[f"show:{A}"]["from"] = "product"  # for the fake `ho done`
    env.set_hub(data)
    tasks = env.root / "repos" / "app" / "openspec" / "changes" / "add-x" / "tasks.md"
    tasks.parent.mkdir(parents=True, exist_ok=True)
    tasks.write_text("# Tasks\n\n- [x] 1.1 Read the notes\n- [ ] 1.2 Write the summary\n", encoding="utf-8")
    return d


def denied_by_guard(*steps, result="Could not write the notes.", denials=(TEMP_DENIAL,)):
    return denied(guard_step(), *steps, result=result, denials=denials)


RESUMED_DONE = {"steps": [START, {"ho": ["done", A, "-m", "Finished."]}], "result": {"result": "Done."}}


def test_hook_denial_is_retried_once_and_not_escalated(env, monkeypatch):
    monkeypatch.setattr("radark.__main__.utf8_console", lambda: True)
    lines = []
    d = retry_item(env, lines)
    env.set_claude([denied_by_guard(), RESUMED_DONE])
    d.loop(once=True)
    first, second = env.claude_calls()
    session = first["argv"][first["argv"].index("--session-id") + 1]
    assert second["argv"][second["argv"].index("--resume") + 1] == session
    message = prompt_of(second)
    assert message.startswith("Your session ended after a denied command; it is resumed once")
    assert f"Denied: Bash `{TEMP_CMD}`" in message
    temp = str(env.root / "run" / "tmp" / "app")
    assert f"Allowed way: Temporary files go to `{temp}`" in message
    assert f"handover {A}" in message and "apply phase" in message and "- [ ] 1.2 Write the summary" in message
    assert "The answer resolves" not in message and f"Continue the apply phase of {A} to its end." in message
    assert new_calls(env) == [] and not d.state.blocked(A)
    assert [x[9:] for x in lines if "named allowed way" in x] == [
        f"app {A}: permission denial with a named allowed way (Bash); resuming the session once to retry it"]
    [event] = log_events(env, "denial_retry")
    assert (event["team"], event["handover"], event["phase"], event["session"]) == ("app", A, "apply", session)
    [x] = event["denials"]
    assert (x["tool"], x["input"]) == ("Bash", TEMP_CMD) and x["reason"].startswith("Temporary files go to")
    assert [x for x in end_lines(lines) if "denial retry" in x]
    rec = d.state.get(A)
    assert len(rec["sessions"]) == 2 and rec["no_progress"] == 0 and rec["phase"] == "done"


def test_retried_session_denied_again_escalates_once(env):
    d = retry_item(env)
    second = f"cp notes.md {SYS_TMP}/m.md"
    again = denied(guard_step(second, "toolu_2"), result="Still could not write.",
                   denials=[{"tool_name": "Bash", "tool_use_id": "toolu_2", "tool_input": {"command": second}}])
    env.set_claude([denied_by_guard(), again, RESUMED_DONE])
    d.loop(once=True)
    assert len(env.claude_calls()) == 2  # no third session
    [call] = new_calls(env)
    assert f"- Bash: `{TEMP_CMD}`" in call["stdin"] and f"- Bash: `{second}`" in call["stdin"]
    assert "resumed once to retry the allowed way and was denied again" in call["stdin"]
    assert d.state.blocked(A) and "permission denied: Bash" in d.state.get(A)["reason"]
    assert len(log_events(env, "denial_retry")) == 1


@pytest.mark.parametrize("case", ["mode", "mixed", "marker", "blocked"])
def test_no_retry_without_a_named_allowed_way(env, case):
    d = retry_item(env)
    risky = {"hook": "PreToolUse", "input": {"tool_name": "AskUserQuestion",
                                             "tool_input": {"questions": [{"question": "Push to the remote?"}]}}}
    scenario = {
        "mode": denied(result="Could not push.", denials=[MODE_DENIAL]),
        "mixed": denied_by_guard(result="Could not push.", denials=[TEMP_DENIAL, MODE_DENIAL]),
        "marker": denied_by_guard(risky),
        "blocked": denied_by_guard(result="Stopped.\nBLOCKED: owner — go-ahead for a paid benchmark"),
    }[case]
    env.set_claude([scenario, RESUMED_DONE])
    d.loop(once=True)
    assert len(env.claude_calls()) == 1 and log_events(env, "denial_retry") == []
    assert len(new_calls(env)) == 1 and d.state.blocked(A)


def test_denied_blocked_line_does_not_prevent_the_retry(env):
    d = retry_item(env)
    line = f"BLOCKED: owner — denied: {TEMP_CMD}; needed for: notes; suggestion: allow it"
    env.set_claude([denied_by_guard(result="Stopped.\n" + line), RESUMED_DONE])
    d.loop(once=True)
    assert len(env.claude_calls()) == 2 and new_calls(env) == [] and not d.state.blocked(A)


def test_failed_retry_resume_escalates_once(env):
    d = retry_item(env)
    env.set_claude([denied_by_guard(), {"steps": [START], "result": None, "exit": 1}, RESUMED_DONE])
    d.loop(once=True)
    assert len(env.claude_calls()) == 2  # no fresh session for the retry
    [call] = new_calls(env)
    assert f"- Bash: `{TEMP_CMD}`" in call["stdin"] and "denied again" not in call["stdin"]
    assert d.state.blocked(A)


def test_retry_without_progress_counts(env):
    d = retry_item(env)
    env.set_claude([denied_by_guard(), {"steps": [START], "result": {"result": "Nothing more to do."}}])
    d.loop(once=True)
    rec = d.state.get(A)
    assert new_calls(env) == [] and not d.state.blocked(A)
    assert rec["no_progress"] == 1 and len(rec["sessions"]) == 2


GUARD_MARK = {"event": "guard", "decision": "deny", "rule": "temp", "tool": "Bash", "tool_use_id": "toolu_1",
              "input": TEMP_CMD, "reason": "Temporary files go to `x`."}


def with_marks(denials, markers):
    return result(denials=list(denials), markers=list(markers))


def test_hook_denials_match_by_id_input_and_mixed():
    [found] = hook_denials(with_marks([TEMP_DENIAL], [GUARD_MARK]), "fallback")
    assert found["reason"] == "Temporary files go to `x`." and found["tool_use_id"] == "toolu_1"
    assert hook_denials(with_marks([TEMP_DENIAL], [{**GUARD_MARK, "tool_use_id": "toolu_7"}]), "fallback") is None
    old = {k: v for k, v in GUARD_MARK.items() if k not in ("tool_use_id", "reason")}  # an older hook's marker
    [found] = hook_denials(with_marks([TEMP_DENIAL], [old]), "fallback")
    assert found["reason"] == "fallback"
    assert hook_denials(with_marks([{**TEMP_DENIAL, "tool_input": {"command": "cp a b"}}], [old]), "x") is None
    assert hook_denials(with_marks([TEMP_DENIAL, MODE_DENIAL], [GUARD_MARK]), "fallback") is None
    assert hook_denials(with_marks([TEMP_DENIAL], [{**GUARD_MARK, "decision": "allow"}]), "fallback") is None
    assert hook_denials(with_marks([], [GUARD_MARK]), "fallback") is None


def test_denial_question_after_a_retry():
    denied_ = [{"tool": "Bash", "input": "cp a b"}]
    assert "resumed once" not in denial_question(denied_, "apply")
    text = denial_question(denied_, "apply", retried=True)
    assert "Bash `cp a b`" in text and "resumed once to retry the allowed way and was denied again." in text
    assert text.endswith("How should the team go on?")
