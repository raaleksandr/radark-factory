"""A goal's order of work holds from the first session and lifts by itself (change goal-ordering-holds-and-lifts)."""
import datetime as dt
import json

import radark.__main__ as main_mod
from radark import prompts
from radark import select as sel
from radark.__main__ import main
from radark.tests.conftest import START
from radark.tests.test_goal import goal_disp as goal_run, goal_file, log_events, prompt_of
from radark.tests.test_goal_paused import closes, hub, teams_of, timed_out, verdict
from radark.tests.test_parallel import parallel

B = "HO-20261203-cd34"  # backend's build handover the order waits for
E = "HO-20261203-ef56"  # app, not goal work
G = "HO-20261203-gh78"  # app, the goal's item
OLD, MID, NEW = "2026-10-16T08:00:00.000Z", "2026-10-16T09:00:00.000Z", "2026-10-16T10:00:00.000Z"
TEAM_PAUSE = f"Finish the build.\n- Paused: team app until {B} closed\n"


def goal_disp(env, lines=None, text=TEAM_PAUSE, opening=False):
    return goal_run(env, lines, text=text, opening=opening)


def awaited(env, status="open", recipients=None, expects="done"):
    """The handover a condition waits for: backend's build task."""
    data = json.loads(env.ho_data.read_text())
    data[f"show:{B}"] = {"id": B, "title": "Build", "status": status, "from": "product", "to": ["backend"],
                         "expects": expects, "recipients": recipients or {"backend": "pending"},
                         "created": OLD, "events": []}
    env.ho_data.write_text(json.dumps(data))


def picked(d):
    return [c.handover for c in d.plan()]


# ---- 1.1 the pause grammar

def test_item_and_team_pauses_parse():
    p = sel.parse_pause(f"Paused: {E}, HO-20261203-ab12 until {B} closed")
    assert p.ids == (E, "HO-20261203-ab12") and p.cond.kind == "handover" and p.key == f"{E}, HO-20261203-ab12 until {B} closed"
    t = sel.parse_pause(f"- PAUSED: Team app, backend except goal work UNTIL {B} done")
    assert t.teams == ("app", "backend") and t.except_goal and t.until_text == f"{B} finished"
    assert t.key == f"team app, backend until {B} finished"
    assert sel.parse_pause(f"team app until {B} closed").key == sel.parse_pause(
        f"team app except goal work until {B} closed").key  # the same pause
    assert sel.parse_pause("team app").until is None and sel.parse_pause("team app").teams == ("app",)
    assert sel.parse_pause(f"{E} until time 2026-12-04T09:00").until_text == "time 2026-12-04T09:00"
    assert sel.parse_pause(f"{E} until time 2026-12-04 09:00.").until_text == "time 2026-12-04T09:00"
    assert sel.parse_pause(f"{E} until goal check").cond.kind == "goal_check"
    assert sel.parse_pause(E).until is None and sel.parse_pause(E).key == E  # a plain ID: as before
    assert sel.parse_pause("Paused: nothing named here") is None and sel.parse_pause("team ") is None


def test_condition_ids_are_neither_paused_nor_goal_work():
    text = f"Goal.\nPaused: {E} until {B} closed\n"
    assert sel.paused_ids(text) == [E] and sel.goal_text_ids(text) == []
    assert sel.paused_ids(f"Paused: team app until {B} closed") == []


def test_invalid_conditions_parse_as_invalid():
    bad = sel.parse_pause(f"{E} until app is ready")
    assert bad.ids == (E,) and bad.until_text == "app is ready" and bad.cond.reason.startswith("not a known condition")
    assert "full handover ID" in sel.parse_pause(f"{E} until cd34 closed").cond.reason
    assert sel.parse_pause(f"Paused: (until later) {E}.").ids == (E,)  # prose before the target: a plain pause


# ---- 2.1 the opening goal check

def test_opening_goal_check_before_waiting_work(env):
    hub(env, (E, "app", NEW))
    lines = []
    d = goal_disp(env, lines, text="Finish the build.\n", opening=True)
    env.set_claude([verdict("continue", "order set"), closes(E), verdict("complete")])
    assert d.loop() == 0
    assert teams_of(env) == ["product", "app", "product"]
    checks = log_events(env, "goal_check")
    assert checks[0]["cause"] == "opening" and checks[1].get("cause") is None
    first = prompt_of(env.claude_calls()[0])
    assert prompts.OPENING_CHECK.strip() in first and "no team has work waiting now" not in first
    assert "    opening goal check: the order of work is set before work starts" in lines
    assert d.goal.opening is False and d.goal.sessions == 3


def test_opening_verdict_sets_a_team_pause(env):
    hub(env, (E, "app", NEW))
    awaited(env)
    d = goal_disp(env, text="Finish the build.\n", opening=True)
    env.set_claude([verdict("continue", paused=[f"team app until {B} closed"]), verdict("complete")])
    assert d.loop() == 0
    assert teams_of(env) == ["product", "product"]  # app never starts E
    skip = log_events(env, "goal_paused_skip")[0]
    assert (skip["team"], skip["handover"], skip["source"], skip["until"], skip["pause"]) == (
        "app", E, "goal check", f"{B} closed", "team app")


def test_opening_check_without_verdict_keeps_the_file_pauses_and_no_stall(env):
    hub(env, (E, "app", NEW))
    awaited(env)
    d = goal_disp(env, opening=True)
    env.set_claude([{"steps": [START], "result": {"result": "no verdict"}}])
    assert d.goal_check() is None
    assert d.goal.empty_continues == 0 and d.goal.opening is False
    assert picked(d) == []  # E: app's non-goal work, held by the goal file's pause


def test_opening_check_runs_again_after_a_usage_limit(env):
    hub(env, (E, "app", NEW))
    d = goal_disp(env, text="Finish the build.\n", opening=True)
    env.set_claude([{"steps": [START], "result": {"result": "x"}}])
    d.session = lambda *a, **k: main_mod.SessionResult("r", "s", "product", None, "goal", "", outcome="usage_limit")
    assert d.goal_check() is None and d.goal.opening and d.goal_first()


def test_carried_guidance_and_opening_are_one_check(env):
    hub(env, (E, "app", NEW))
    d = goal_disp(env, text="Finish the build.\n", opening=True)
    d.goal.given_text, d.goal.pending = "Old goal.\n", True
    env.set_claude([verdict("complete")])
    assert d.loop() == 0
    assert teams_of(env) == ["product"]
    (check,) = log_events(env, "goal_check")
    assert check["cause"] == "opening" and check["guidance_changed"]


def test_parallel_opening_check_before_other_work(env):
    parallel(env, 2)
    hub(env, (E, "app", NEW), (G, "backend", OLD))
    runs = str(env.root / "run" / "runs.jsonl")
    env.set_claude({
        "product": [{"steps": [START, {"wait_for_event": runs, "event": "goal_check", "team": "product"}],
                     "result": verdict("complete")["result"]}],
        "app": [closes(E)], "backend": [closes(G)],
    })
    d = goal_disp(env, text="Finish the build.\n", opening=True)
    assert d.loop() == 0
    assert teams_of(env) == ["product"]  # the opening check ended the run before any work started


# ---- 2.2 plan and dry-run stop at the opening check

def test_plan_shows_the_opening_check_and_the_pauses(env, capsys):
    hub(env, (E, "app", NEW))
    path = goal_file(env, TEAM_PAUSE + f"Paused: {G} until time 2026-12-04T09:00\n")
    assert main(["--config", str(env.config_path), "plan", "--goal", str(path)]) == 0
    out = capsys.readouterr().out
    steps = [x for x in out.splitlines() if x.lstrip()[:2].rstrip(".").isdigit()]
    assert len(steps) == 1 and "product" in steps[0] and "goal check" in steps[0]
    assert "Stops: every goal run opens with a goal check" in out
    assert f"pause team app (except goal work) until {B} closed since" in out
    assert f"{G}" in out.split("Paused by goal:")[1] and "paused by goal until time 2026-12-04T09:00" in out
    assert env.claude_calls() == [] and not (env.root / "run" / "goal.json").exists()


def test_dry_run_stops_at_the_opening_check(env, capsys):
    hub(env, (E, "app", NEW))
    path = goal_file(env, TEAM_PAUSE)
    assert main(["--config", str(env.config_path), "run", "--dry-run", "--goal", str(path)]) == 0
    out = capsys.readouterr().out
    assert "Would start: the opening goal check in product" in out and prompts.OPENING_CHECK.strip() in out
    assert f"team app until {B} closed" in out
    assert not (env.root / "run" / "goal.json").exists() and env.claude_calls() == []


# ---- 3.2 / 3.3 team pauses hold and lift

def test_team_pause_holds_until_the_build_closes(env):
    hub(env, (E, "app", NEW), (G, "app", OLD))
    awaited(env)
    lines = []
    d = goal_disp(env, lines, text=TEAM_PAUSE + f"Also do {G}.\n")
    assert picked(d) == [G]  # goal work of the paused team runs
    assert picked(d) == [G]
    skips = log_events(env, "goal_paused_skip")
    assert len(skips) == 1 and skips[0]["reason"] == f"paused by goal until {B} closed"
    assert len([x for x in lines if f"skip app {E} (propose): paused by goal until {B} closed" in x]) == 1
    awaited(env, status="closed", recipients={"backend": "done"})
    assert picked(d) == [G, E]  # goal work first
    lifted = [x for x in lines if "pause lifted" in x]
    assert len(lifted) == 1 and lifted[0].endswith(f"pause lifted: team app ({B} closed)")
    (event,) = log_events(env, "goal_pause_lifted")
    assert (event["source"], event["target"], event["condition"]) == ("goal file", "team app", f"{B} closed")
    picked(d)
    assert len(log_events(env, "goal_pause_lifted")) == 1
    mirror = json.loads((env.root / "run" / "goal.json").read_text(encoding="utf-8"))
    assert [(e["key"], e["state"]) for e in mirror["pauses"]] == [(f"team app until {B} closed", "lifted")]


def test_team_pause_holds_a_resume_and_spares_other_teams(env):
    hub(env, (E, "app", NEW), ("HO-20261203-zz99", "backend", OLD))
    awaited(env)
    d = goal_disp(env, text=f"Goal.\nPaused: team app except goal work until {B} closed\n")
    timed_out(d, E, "app")
    assert picked(d) == ["HO-20261203-zz99"]
    assert d.goal_paused_now(E, "app") == (f"paused by goal until {B} closed", "goal file")
    assert d.goal_paused_now(E, "backend") is None and d.goal_paused_now(E) is None


def test_item_pause_wins_over_goal_work_of_a_paused_team(env):
    hub(env, (G, "app", NEW))
    awaited(env)
    d = goal_disp(env, text=TEAM_PAUSE + f"Do {G}.\nPaused: {G}\n")
    assert picked(d) == []


def test_already_true_condition_lifts_at_once(env):
    hub(env, (E, "app", NEW))
    awaited(env, status="closed", recipients={"backend": "done"})
    lines = []
    d = goal_disp(env, lines)
    assert picked(d) == [E]
    assert any(f"pause lifted: team app ({B} closed)" in x for x in lines)
    assert log_events(env, "goal_paused_skip") == []


def test_failing_hub_call_keeps_the_pause(env):
    hub(env, (E, "app", NEW))
    data = json.loads(env.ho_data.read_text())
    data[f"show:{B}"] = {"exit": 1, "error": {"code": "io", "message": "hub busy"}}
    env.ho_data.write_text(json.dumps(data))
    d = goal_disp(env)
    assert picked(d) == [] and d.goal.pauses[0]["state"] == "active"


# ---- 3.3 item pauses: time, verdict `finished`, `goal check`

def test_item_pause_until_a_time(env, monkeypatch):
    clock = {"now": dt.datetime(2026, 12, 4, 8, 59)}
    monkeypatch.setattr(main_mod, "local_now", lambda: clock["now"])
    hub(env, (E, "app", NEW))
    lines = []
    d = goal_disp(env, lines, text=f"Goal.\nPaused: {E} until time 2026-12-04T09:00\n")
    assert picked(d) == []
    clock["now"] = dt.datetime(2026, 12, 4, 9, 0)
    assert picked(d) == [E]
    assert any(x.endswith(f"pause lifted: {E} (time 2026-12-04T09:00)") for x in lines)


def test_verdict_pause_until_finished(env):
    hub(env, (E, "app", NEW))
    awaited(env, recipients={"backend": "pending"})
    lines = []
    d = goal_disp(env, lines, text="Goal.\n")
    env.set_claude([verdict("continue", paused=[f"{E} until {B} finished"])])
    d.goal_check()
    assert picked(d) == []
    assert d.goal.pauses[0]["source"] == "goal check" and d.goal.pauses[0]["since"] == d.goal.check_ended
    awaited(env, recipients={"backend": "done"})
    assert picked(d) == [E]
    assert len([x for x in lines if f"pause lifted: {E} ({B} finished)" in x]) == 1


def test_verdict_pause_until_the_next_goal_check(env):
    hub(env, (E, "app", NEW))
    d = goal_disp(env, text="Goal.\n")
    env.set_claude([verdict("continue", paused=[f"{E} until goal check"]), verdict("continue")])
    d.goal_check()
    assert picked(d) == []
    d.goal_check()  # a verdict without `paused` keeps the list; the pause lifts after this check ended
    assert picked(d) == [E]
    assert log_events(env, "goal_pause_lifted")[0]["condition"] == "goal check"


def test_plain_pause_unchanged(env):
    hub(env, (E, "app", NEW))
    d = goal_disp(env, text=f"Goal.\nPaused: {E}\n")
    assert picked(d) == [] and d.goal_skips()[0] == {E: (sel.PAUSED_REASON, "goal file")}
    assert log_events(env, "goal_paused_skip")[0].get("until") is None


def test_pauses_carry_to_the_next_run_on_the_same_goal_file(env):
    hub(env, (E, "app", NEW))
    awaited(env, status="closed", recipients={"backend": "done"})
    d = goal_disp(env)
    picked(d)
    assert d.goal.pauses[0]["state"] == "lifted"
    again = goal_disp(env)
    assert again.goal.pauses[0]["state"] == "lifted" and again.goal.pauses[0]["since"] == d.goal.pauses[0]["since"]


def test_older_goal_json_without_pauses(env):
    (env.root / "run").mkdir(exist_ok=True)
    goal_file(env, TEAM_PAUSE)
    (env.root / "run" / "goal.json").write_text(json.dumps({
        "path": str(env.root / "goal.md"), "status": "limit", "last_verdict": None, "given_text": TEAM_PAUSE}))
    hub(env, (E, "app", NEW))
    awaited(env)
    d = goal_disp(env)
    assert picked(d) == [] and d.goal.pauses[0]["state"] == "active"


# ---- 3.4 invalid conditions

def test_bad_condition_holds_as_a_plain_pause_and_is_reported_once(env):
    hub(env, (E, "app", NEW))
    lines = []
    d = goal_disp(env, lines, text=f"Goal.\nPaused: {E} until app is ready\n")
    picked(d), picked(d)
    assert picked(d) == []
    bad = [x for x in lines if "invalid pause condition" in x]
    assert len(bad) == 1 and f"(goal file): {E} until app is ready: not a known condition" in bad[0]
    assert bad[0].endswith("held without an end until it is fixed")
    assert log_events(env, "goal_paused_skip")[0]["reason"] == "paused by goal"
    (event,) = log_events(env, "goal_pause_invalid")
    assert event["held"] and event["source"] == "goal file"
    env.set_claude([verdict("continue")])
    d.goal_check()
    check = prompt_of(env.claude_calls()[0])
    assert f"`{E} until app is ready` (goal file): not a known condition" in check


def test_unknown_handover_and_self_reference_are_invalid(env):
    hub(env, (E, "app", NEW))
    lines = []
    d = goal_disp(env, lines, text=f"Goal.\nPaused: {E} until HO-20261203-nope closed\nPaused: {G} until {G} closed\n")
    assert picked(d) == []
    reasons = {e["pause"]: e["reason"] for e in log_events(env, "goal_pause_invalid")}
    assert reasons == {f"{E} until HO-20261203-nope closed": "unknown handover HO-20261203-nope",
                       f"{G} until {G} closed": "the condition names a handover this pause holds"}


def test_short_id_is_invalid(env):
    hub(env, (E, "app", NEW))
    d = goal_disp(env, text=f"Goal.\nPaused: {E} until cd34 closed\n")
    assert picked(d) == [] and "full handover ID" in d.goal.pauses[0]["detail"]


def test_unknown_team_holds_nothing(env):
    hub(env, (E, "app", NEW))
    lines = []
    d = goal_disp(env, lines, text=f"Goal.\nPaused: team mobile until {B} closed\n")
    assert picked(d) == [E]
    (bad,) = [x for x in lines if "invalid pause condition" in x]
    assert "unknown team mobile" in bad and bad.endswith("ignored")
    assert log_events(env, "goal_pause_invalid")[0]["held"] is False


# ---- 3.5 a condition that goes wrong

def test_declined_build_makes_the_next_step_a_goal_check(env):
    hub(env, (E, "app", NEW))
    awaited(env, status="closed", recipients={"backend": "declined"})
    lines = []
    d = goal_disp(env, lines)
    env.set_claude([verdict("blocked", "the build was declined")])
    assert d.loop() == 4  # blocked
    assert teams_of(env) == ["product"]
    assert any(f"pause went wrong: team app ({B} closed): declined by backend" in x for x in lines)
    assert log_events(env, "goal_pause_wrong")[0]["detail"] == "declined by backend"
    assert log_events(env, "goal_check")[0]["cause"] == "pause_wrong"
    check = prompt_of(env.claude_calls()[0])
    assert "only the owner can change" in check and f"`team app until {B} closed` (goal file): declined" in check
    assert d.goal.pauses[0]["state"] == "wrong" and d.goal.wrong_pending == []


def test_force_closed_verdict_pause_goes_wrong_once(env):
    hub(env, (E, "app", NEW))
    awaited(env, recipients={"backend": "pending"})
    d = goal_disp(env, text="Goal.\n")
    env.set_claude([verdict("continue", paused=[f"{E} until {B} finished"]), verdict("continue")])
    d.goal_check()
    awaited(env, status="closed", recipients={"backend": "pending"})
    assert picked(d) == []  # a pause gone wrong still holds
    assert d.goal.wrong_pending == [f"{E} until {B} finished"] and d.goal_first()
    assert d.goal_skips()[0][E][0] == f"paused by goal until {B} finished"  # still held
    d.goal_check()
    assert log_events(env, "goal_check")[1]["cause"] == "pause_wrong"
    assert "return a new `paused` list" in prompt_of(env.claude_calls()[1])
    picked(d)
    assert len(log_events(env, "goal_pause_wrong")) == 1 and not d.goal_first()


# ---- 4.2 / 4.4 status and report

def test_status_shows_a_team_pause(env, capsys):
    hub(env, (E, "app", NEW))
    awaited(env)
    d = goal_disp(env)
    d.plan()
    before = (env.root / "run" / "goal.json").read_bytes()
    assert main(["--config", str(env.config_path), "status"]) == 0
    out = capsys.readouterr().out
    assert f"pause team app (except goal work) until {B} closed since" in out and "(goal file)" in out
    assert (env.root / "run" / "goal.json").read_bytes() == before


def test_report_lists_paused_with_condition_and_lifted_pauses(env):
    hub(env, (E, "app", NEW), (G, "backend", OLD))
    awaited(env)
    d = goal_disp(env, text=f"Do {G}.\nPaused: {E} until {B} closed\n")
    env.set_claude([closes(G), verdict("complete", "done")])
    assert d.loop() == 0
    report = sorted((env.root / "run").glob("goal-report-*.md"))[0].read_text(encoding="utf-8")
    assert f"- {E} (app, propose): paused by goal until {B} closed" in report
    awaited(env, status="closed", recipients={"backend": "done"})
    d2 = goal_disp(env, text=f"Do {G}.\nPaused: team app until {B} closed\n")
    picked(d2)
    d2.goal.last_verdict = None
    d2.end_goal("complete", "done")
    report = sorted((env.root / "run").glob("goal-report-*.md"))[-1].read_text(encoding="utf-8")
    assert "## Pauses lifted during the run" in report and f"- team app ({B} closed; goal file) at" in report
