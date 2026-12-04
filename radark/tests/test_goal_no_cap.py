"""Goal runs without a default session or duration limit; optional caps; back-to-back goal checks
(change goal-run-no-default-cap)."""
import argparse
import json
import re

import pytest

import radark.__main__ as hm
from radark.__main__ import Dispatcher, main
from radark.state import GoalRun
from radark.tests.conftest import START, goal_verdict, hand_over, write_config
from radark.tests.test_goal import goal_disp, goal_file, log_events, reports

FINISH = {"steps": [START, {"ho": ["close", "HO-FAKE-0001"]}], "result": {"result": "CHANGE: b-1"}}


def run_args(env, *extra):
    return ["--config", str(env.config_path), "run", "--goal", str(goal_file(env)), "--no-wait", *extra]


def configure_goal(env, text):
    env.config_path.write_text(env.config_path.read_text(encoding="utf-8") + "\n[goal]\n" + text + "\n",
                               encoding="utf-8")


def new_goal(env, *extra):
    """The goal run `run` would start with these flags (D1), or the refusal."""
    args = argparse.Namespace(goal=str(goal_file(env)), once=False, max_sessions=None, max_hours=None)
    it = iter(extra)
    for flag in it:
        setattr(args, flag[2:].replace("-", "_"), (int if flag == "--max-sessions" else float)(next(it)))
    return hm.new_goal(Dispatcher(env.cfg(), out=lambda *a: None), args)


# ---- no cap by default (D1, D2; tasks 4.2, 4.4)

def test_no_limit_by_default(env):
    goal, error = new_goal(env)
    assert error is None and (goal.max_sessions, goal.max_hours) == (None, None)


def test_run_without_limits_goes_past_40_sessions_and_12_hours(env):
    """41 sessions and 13 h of awake time already behind it: the run still starts sessions and ends only when the
    goal is complete (the counters are set instead of running 41 fake sessions)."""
    env.set_claude([{"steps": [START, hand_over(title="B-1")], "result": goal_verdict("continue", "handed over B-1")},
                    FINISH,
                    {"steps": [START], "result": goal_verdict("complete", "done", done=["HO-FAKE-0001 closed"])}])
    d = goal_disp(env, max_sessions=None, max_hours=None, opening=True)
    d.goal.sessions, d.goal.started = 41, d.goal.started - 13 * 3600
    assert d.loop() == 0
    result = log_events(env, "goal_result")[0]
    assert result["status"] == "complete" and result["sessions"] == 44
    text = reports(env)[0].read_text(encoding="utf-8")
    assert "- Sessions: 44 (no limit); duration 13 h" in text and "(no limit)" in text.split("duration")[1]
    assert not any("maximum" in (e.get("reason") or "") for e in log_events(env))


@pytest.mark.parametrize("conf", ["max_sessions = 0\nmax_hours = 0", ""])
def test_zero_or_missing_in_config_is_no_limit(env, conf):
    configure_goal(env, conf)
    goal, error = new_goal(env)
    assert error is None and (goal.max_sessions, goal.max_hours) == (None, None)


def test_zero_flag_lifts_configured_limits(env):
    configure_goal(env, "max_sessions = 3\nmax_hours = 2")
    goal, _ = new_goal(env)
    assert (goal.max_sessions, goal.max_hours) == (3, 2)
    goal, error = new_goal(env, "--max-sessions", "0", "--max-hours", "0")
    assert error is None and (goal.max_sessions, goal.max_hours) == (None, None)
    goal, _ = new_goal(env, "--max-sessions", "5")
    assert (goal.max_sessions, goal.max_hours) == (5, 2)


# ---- caps when set (task 4.3)

def three_continues(env):
    """A goal check that hands over work and two work sessions, so the run goes on until a limit ends it."""
    env.set_claude([{"steps": [START, hand_over(title="B-1"), hand_over(title="B-2")],
                     "result": goal_verdict("continue", "handed over")},
                    {"steps": [START], "result": {"result": "working"}},
                    {"steps": [START], "result": {"result": "working"}},
                    {"steps": [START], "result": {"result": "working"}}])


@pytest.mark.parametrize("source", ["flag", "config"])
def test_session_limit_when_set(env, capsys, source):
    three_continues(env)
    if source == "config":
        configure_goal(env, "max_sessions = 3")
    assert main(run_args(env, *(["--max-sessions", "3"] if source == "flag" else []))) == hm.GOAL_EXIT["limit"]
    result = log_events(env, "goal_result")[0]
    assert result["status"] == "limit" and result["sessions"] == 3
    assert result["reason"] == "the maximum of 3 sessions is reached"
    assert "Goal run: " in capsys.readouterr().out
    assert "(at most 3 sessions, no duration limit)" in (env.root / "run" / "console.log").read_text(encoding="utf-8")


@pytest.mark.parametrize("source", ["flag", "config"])
def test_duration_limit_when_set(env, source):
    if source == "config":
        configure_goal(env, "max_hours = 2")
    goal, _ = new_goal(env, *(["--max-hours", "2"] if source == "flag" else []))
    assert (goal.max_sessions, goal.max_hours) == (None, 2)
    d = Dispatcher(env.cfg(), out=lambda *a: None)
    d.start_goal(goal)
    d.goal.opening = False
    d.goal.started -= 2 * 3600 + 1  # awake time past the limit
    assert d.loop() == hm.GOAL_EXIT["limit"]
    assert log_events(env, "goal_result")[0]["reason"] == "the maximum duration of 2 h is reached"
    assert env.claude_calls() == []


# ---- negative values refused (task 4.5)

@pytest.mark.parametrize("flag", ["--max-sessions", "--max-hours"])
def test_negative_flag_refused(env, capsys, flag):
    assert main(run_args(env, flag, "-1")) == 2
    assert "--max-sessions and --max-hours must be 0 (no limit) or more." in capsys.readouterr().err
    assert env.claude_calls() == [] and not (env.root / "run" / "goal.json").exists()


@pytest.mark.parametrize("line, key", [("max_sessions = -5", "goal.max_sessions"), ("max_hours = -1", "goal.max_hours")])
def test_negative_config_refused_in_run_and_check(env, capsys, line, key):
    configure_goal(env, line)
    assert main(run_args(env)) != 0
    assert f"{key} must be 0 (no limit) or more" in capsys.readouterr().err
    assert main(["--config", str(env.config_path), "check"]) != 0
    assert key in capsys.readouterr().err
    assert env.claude_calls() == [] and not (env.root / "run" / "goal.json").exists()


# ---- texts (D3, D6; task 4.6)

@pytest.mark.parametrize("sessions, hours, text", [
    (None, None, "no session limit, no duration limit"), (3, 2, "at most 3 sessions, 2 h"),
    (3, None, "at most 3 sessions, no duration limit"), (None, 2, "no session limit, at most 2 h"),
    (None, 1.5, "no session limit, at most 1.5 h")])
def test_goal_limits_text(sessions, hours, text):
    assert hm.goal_limits_text(sessions, hours) == text


@pytest.mark.parametrize("extra, text", [([], "(no session limit, no duration limit)"),
                                         (["--max-sessions", "3", "--max-hours", "2"], "(at most 3 sessions, 2 h)"),
                                         (["--max-hours", "2"], "(no session limit, at most 2 h)")])
def test_dry_run_and_start_line(env, capsys, extra, text):
    assert main(["--config", str(env.config_path), "run", "--dry-run", "--goal", str(goal_file(env)), *extra]) == 0
    assert f"Goal run: {goal_file(env)} {text}" in capsys.readouterr().out
    lines = []
    d = Dispatcher(env.cfg(), out=lines.append)
    goal, _ = new_goal(env, *extra)
    d.start_goal(goal)
    assert f"Goal run: {goal.path} {text}" in lines


@pytest.mark.parametrize("sessions, hours, line", [(None, None, r"\(no limit\); duration [^(]+ \(no limit\)$"),
                                                   (3, 2, r"\(limit 3\); duration [^(]+ \(limit 2 h\)$")])
def test_report_limits(env, sessions, hours, line):
    env.set_claude([{"steps": [START], "result": goal_verdict("complete", "done")}])
    assert goal_disp(env, max_sessions=sessions, max_hours=hours).loop() == 0
    assert re.search(r"^- Sessions: 1 " + line, reports(env)[0].read_text(encoding="utf-8"), re.M)


def plan_marker(env, capsys, *extra) -> bool:
    goal = goal_file(env)
    assert main(["--config", str(env.config_path), "plan", "--goal", str(goal), *extra]) == 0
    return any("ends the run here" in x for x in capsys.readouterr().out.splitlines())


def test_plan_marker_follows_the_effective_limit(env, capsys):
    assert not plan_marker(env, capsys)  # no limit: no marker
    write_config(env.root, extra="[goal]\nmax_sessions = 1\n")
    assert plan_marker(env, capsys)  # configured 1
    assert not plan_marker(env, capsys, "--max-sessions", "0")  # 0 lifts the configured 1
    assert env.claude_calls() == []


def test_plan_refuses_a_negative_limit(env, capsys):
    assert main(["--config", str(env.config_path), "plan", "--goal", str(goal_file(env)), "--max-sessions", "-1"]) == 2
    assert "must be 0 (no limit) or more" in capsys.readouterr().err


# ---- state (D4; task 4.7)

def test_state_records_null_limits(env):
    goal_disp(env, max_sessions=None, max_hours=None)
    start = log_events(env, "goal_start")[0]
    assert (start["max_sessions"], start["max_hours"]) == (None, None)
    mirror = json.loads((env.root / "run" / "goal.json").read_text(encoding="utf-8"))
    assert (mirror["max_sessions"], mirror["max_hours"], mirror["checks_in_row"]) == (None, None, 0)


def test_older_goal_json_with_numeric_limits_still_loads(env, capsys):
    path = goal_file(env)
    run = env.root / "run"
    run.mkdir(exist_ok=True)
    old = GoalRun(path, path.read_text(encoding="utf-8"), 40, 12)
    info = {k: v for k, v in old.to_json().items() if k != "checks_in_row"}
    info.update(status="limit", last_verdict={"status": "continue", "reason": "r", "done": ["B-1"], "left": ["B-2"]},
                last_verdict_at="2026-12-01T10:00:00.000Z", pid=0)
    (run / "goal.json").write_text(json.dumps(info), encoding="utf-8")
    d = Dispatcher(env.cfg(), out=lambda *a: None)
    assert d.previous_goal(old)["max_sessions"] == 40
    assert d.ended_goal() is not None
    assert main(["--config", str(env.config_path), "status"]) == 0
    goal, _ = new_goal(env)
    d.start_goal(goal)  # carries the earlier verdict as before
    assert d.goal.last_verdict["done"] == ["B-1"] and d.goal.max_sessions is None


# ---- back-to-back goal checks (D5; task 4.8)

def test_goal_checks_that_only_move_the_hub_end_stalled(env):
    """Each check returns `continue` and moves the hub (a new handover kept out of selection), so the older
    `stalled` rule never fires; the third check in a row ends the run."""
    env.set_claude([{"steps": [START, hand_over(title=f"B-{n}")], "result": goal_verdict("continue", "handed over")}
                    for n in range(5)])
    d = goal_disp(env, max_sessions=None, max_hours=None, opening=True)
    d.plan = lambda held=None: []  # keep the new handovers out of selection: no other session starts
    assert d.loop() == hm.GOAL_EXIT["stalled"]
    assert len(env.claude_calls()) == 3 and d.goal.empty_continues == 0
    result = log_events(env, "goal_result")[0]
    assert result["status"] == "stalled"
    assert result["reason"] == "3 goal checks in a row ran with no other session between them"


def test_work_between_goal_checks_resets_the_count(env):
    env.set_claude([{"steps": [START, hand_over(title="B-1")], "result": goal_verdict("continue", "B-1")},
                    FINISH,
                    {"steps": [START, hand_over(title="B-2")], "result": goal_verdict("continue", "B-2")},
                    {"steps": [START, {"ho": ["close", "HO-FAKE-0002"]}], "result": {"result": "CHANGE: b-2"}},
                    {"steps": [START, hand_over(title="B-3")], "result": goal_verdict("continue", "B-3")},
                    {"steps": [START, {"ho": ["close", "HO-FAKE-0003"]}], "result": {"result": "CHANGE: b-3"}},
                    {"steps": [START], "result": goal_verdict("complete", "done")}])
    d = goal_disp(env, max_sessions=None, max_hours=None, opening=True)
    assert d.loop() == 0
    # four goal checks, never two in a row: without the reset the third check would have ended the run stalled
    assert log_events(env, "goal_result")[0]["status"] == "complete" and len(env.claude_calls()) == 7


def test_count_reset_by_any_other_session(env):
    d = goal_disp(env, max_sessions=None, max_hours=None)
    d.goal.checks_in_row = 2
    env.set_claude([{"steps": [START], "result": {"result": "ok"}}])
    d.session("app", "do it", "apply", None)
    assert d.goal.checks_in_row == 0
