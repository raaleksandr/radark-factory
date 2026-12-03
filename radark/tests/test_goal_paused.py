"""A goal run keeps paused work paused and ends with a goal check (change goal-run-keeps-paused-work-paused)."""
import json

from radark import prompts
from radark import select as sel
from radark.__main__ import Dispatcher, main, parse_goal_verdict
from radark.runner import SessionResult
from radark.tests.conftest import START, item, show
from radark.tests.test_goal import goal_disp as goal_run, goal_file, log_events, prompt_of
from radark.tests.test_parallel import parallel

X = "HO-20261130-cd34"  # app, not goal work
Y = "HO-20261201-gh78"  # backend, the goal's item
Z = "HO-20261129-ef56"  # backend, not goal work
OLD, MID, NEW = "2026-10-16T08:00:00.000Z", "2026-10-16T09:00:00.000Z", "2026-10-16T10:00:00.000Z"
GOAL = f"Finish {Y}.\nPause the other work.\n"
PAUSE_X = GOAL + f"- Paused: {X}\n"


def goal_disp(env, lines=None, text=GOAL):
    return goal_run(env, lines, text=text)


def hub(env, *items):
    """items: (handover, team, last activity); every item new work for its team."""
    data = {}
    for hid, team, last in items:
        data.setdefault(f"inbox:{team}", {"action_required": []})["action_required"].append(
            item(hid, title=f"Task {hid[-4:]}", last=last))
        data[f"show:{hid}"] = {**show(hid, created=last, title=f"Task {hid[-4:]}"), "from": "product", "to": [team]}
    env.set_hub(data)


def closes(hid, change="c-1"):
    """A work session that finishes its item (it leaves the inbox) and names a change."""
    return {"steps": [START, {"ho": ["close", hid]}], "result": {"result": f"CHANGE: {change}"}}


def verdict(status, reason="r", **lists):
    return {"steps": [START], "result": {"structured_output": {"status": status, "reason": reason, "done": [],
                                                               "left": [], **lists}}}


def teams_of(env):
    return [c["cwd"].replace("\\", "/").rsplit("/", 1)[-1] for c in env.claude_calls()]


def timed_out(d, hid, team, reason="max_time"):
    rec = d.state.ensure(hid, team)
    rec.update(change="c-x", phase="apply")
    rec["resume_after_timeout"] = {"session": f"sess-{hid[-4:]}", "team": team, "phase": "apply", "reason": reason,
                                   "duration_s": 600}
    d.state.save()
    return rec


# ---- 1.1 parsing

def test_paused_lines_and_goal_ids():
    text = (f"Goal: {Y} and the B-1 item.\n"
            f"- Paused: {X}, HO-20261128-ab12\n"
            f"* PAUSED: (until later) {Z}.\n"
            f"  paused:HO-20261127-zz99\n"
            "Paused: nothing named here\n"
            f"Keep HO-20261126-kk11 paused as well\n")
    assert sel.paused_ids(text) == [X, "HO-20261128-ab12", Z, "HO-20261127-zz99"]
    assert sel.goal_text_ids(text) == [Y, "HO-20261126-kk11"]  # the last line is no `Paused:` line
    assert sel.paused_ids("no IDs at all") == [] and sel.goal_text_ids("") == []
    assert sel.handover_ids("short ab12 and HO-FAKE-0001 are no full IDs") == []


# ---- 1.2 verdict lists

def test_verdict_keeps_valid_lists_only():
    def parsed(**data):
        return parse_goal_verdict(SessionResult("r", "s", "product", None, "goal", "", structured={"status": "continue", "reason": "r", "done": [],
                                                            "left": [], **data}))
    assert parsed(paused=[X], goal_work=[Y]) == {"status": "continue", "reason": "r", "done": [], "left": [],
                                                 "paused": [X], "goal_work": [Y]}
    assert "paused" not in parsed() and "goal_work" not in parsed()
    assert "paused" not in parsed(paused="x") and "goal_work" not in parsed(goal_work=[1])
    assert set(prompts.GOAL_SCHEMA["properties"]) >= {"paused", "goal_work"}
    assert "paused" not in prompts.GOAL_SCHEMA["required"]


# ---- 4.1 the goal file pauses an item with a pending timeout resume

def test_paused_item_gets_no_session(env):
    hub(env, (X, "app", NEW), (Y, "backend", OLD))
    lines = []
    d = goal_disp(env, lines, text=PAUSE_X)
    timed_out(d, X, "app")
    env.set_claude([closes(Y), verdict("complete", "done")])
    assert d.loop() == 0
    assert teams_of(env) == ["backend", "product"]
    assert not any("--resume" in c["argv"] for c in env.claude_calls())
    skips = log_events(env, "goal_paused_skip")
    assert [(s["team"], s["handover"], s["phase"], s["reason"], s["source"]) for s in skips] == [
        ("app", X, "apply", "paused by goal", "goal file")]
    assert len([x for x in lines if f"skip app {X} (apply): paused by goal" in x]) == 1
    check = prompt_of(env.claude_calls()[1])
    assert f"Paused by the goal file: {X}" in check and "complete `paused` and `goal_work` lists" in check
    mirror = json.loads((env.root / "run" / "goal.json").read_text(encoding="utf-8"))
    assert mirror["paused"] == {X: "goal file"} and Y in mirror["goal_work"]
    result = log_events(env, "goal_result")[0]
    assert result["paused"][0]["handover"] == X
    report = sorted((env.root / "run").glob("goal-report-*.md"))[0].read_text(encoding="utf-8")
    assert "## Paused (not run)" in report and f"- {X} (app, apply): paused by goal" in report


def test_removing_the_pause_line_releases_the_item(env):
    hub(env, (X, "app", NEW))
    d = goal_disp(env, text=PAUSE_X)
    assert d.plan() == []
    goal_file(env, GOAL)
    d.goal_refresh()
    assert [c.handover for c in d.plan()] == [X]


def test_skip_line_again_after_the_item_was_runnable(env):
    hub(env, (X, "app", NEW))
    lines = []
    d = goal_disp(env, lines, text=PAUSE_X)
    d.plan(), d.plan()
    goal_file(env, GOAL)
    d.goal_refresh()
    d.plan()
    goal_file(env, PAUSE_X)
    d.goal_refresh()
    d.plan()
    assert len(log_events(env, "goal_paused_skip")) == 2
    assert len([x for x in lines if "skip app" in x]) == 2


# ---- 4.2 product pauses an item in its verdict

def test_verdict_pauses_and_releases(env):
    hub(env, (X, "app", NEW))
    d = goal_disp(env)
    env.set_claude([verdict("continue", paused=[X], goal_work=[Z]), verdict("continue"),
                    verdict("continue", paused=[]), verdict("continue", paused=[X], goal_work=[X])])
    d.goal_check()
    assert d.plan() == [] and d.goal.product_goal_work == [Z]
    mirror = json.loads((env.root / "run" / "goal.json").read_text(encoding="utf-8"))
    assert mirror["paused"] == {X: "goal check"} and Z in mirror["goal_work"]
    d.goal_check()  # a verdict without the lists keeps them
    assert d.plan() == [] and d.goal.product_goal_work == [Z]
    d.goal_check()
    assert [c.handover for c in d.plan()] == [X]
    d.goal_check()  # a pause wins over a goal-work mention
    assert d.plan() == [] and X not in d.goal_work_ids()


def test_pause_wins_over_the_goal_text(env):
    d = goal_disp(env, text=f"Scope: {X}.\nPaused: {X}\n")
    assert d.goal_paused() == {X: "goal file"} and X not in d.goal_work_ids()


def test_prompt_lists_paused_and_goal_work():
    text = prompts.goal_check_prompt("the goal", pauses=prompts.paused_block({X: "goal file", Z: "goal check"}, [Y],
                                                                             ["HO-20261128-ab12"]))
    assert f"Paused by the goal file: {X}" in text and f"Paused by your last verdict: {Z}" in text
    assert f"Goal work: {Y}" in text and "wrapped them up (not goal work): HO-20261128-ab12" in text
    assert "`paused` and `goal_work`: the complete lists" in text
    assert "Paused work" not in prompts.goal_check_prompt("the goal")


# ---- 4.3 wrapped-up items

def test_wrapped_up_item_is_held_unless_goal_work(env):
    hub(env, (X, "app", NEW))
    d = goal_disp(env)
    timed_out(d, X, "app", reason="owner_wrap_up")
    assert d.plan() == []
    assert d.goal_skips()[0] == {X: (sel.WRAPPED_REASON, "wrap-up")}
    assert log_events(env, "goal_paused_skip")[0]["reason"] == "wrapped up by the owner, not goal work"

    named = goal_disp(env, text=f"Finish {X}.")
    (cand,) = named.plan()
    assert cand.handover == X and cand.goal_work and cand.timeout_resume["reason"] == "owner_wrap_up"
    env.set_claude([{"steps": [START], "result": {"result": "Done."}}])
    named.run_candidate(cand)
    call = env.claude_calls()[0]
    assert call["argv"][call["argv"].index("--resume") + 1] == "sess-cd34"
    assert prompt_of(call).startswith(prompts.INTERRUPT_LABELS["owner_wrap_up"])


def test_wrapped_up_item_resumed_without_a_goal(env):
    hub(env, (X, "app", NEW))
    d = Dispatcher(env.cfg(), out=lambda *a: None)
    timed_out(d, X, "app", reason="owner_wrap_up")
    (cand,) = d.plan()
    assert cand.handover == X and cand.timeout_resume["reason"] == "owner_wrap_up" and not cand.goal_work


def test_product_handover_of_the_run_is_goal_work(env):
    hub(env, (X, "app", NEW))
    d = goal_disp(env)
    timed_out(d, X, "app", reason="owner_wrap_up")
    data = json.loads(env.ho_data.read_text())
    data["list:product"] = {"items": [{"id": X, "title": "t", "status": "open", "to": ["app"],
                                       "created": "2999-01-01T00:00:00.000Z", "last_activity": NEW}]}
    env.ho_data.write_text(json.dumps(data))
    assert X in d.goal_work_ids() and [c.handover for c in d.plan()] == [X]


# ---- 4.4 a goal check when goal work is done

def test_goal_complete_ends_the_run_before_other_work(env):
    hub(env, (X, "app", NEW), (Y, "backend", OLD))
    lines = []
    d = goal_disp(env, lines)
    env.set_claude([closes(Y), verdict("complete", "the goal is met")])
    assert d.loop() == 0
    assert teams_of(env) == ["backend", "product"]
    assert log_events(env, "goal_check")[0]["cause"] == "goal_work_done"
    assert "    goal work done: goal check before other work" in lines
    assert log_events(env, "goal_result")[0]["status"] == "complete"


def test_goal_continue_lets_other_work_run(env):
    hub(env, (X, "app", NEW), (Y, "backend", OLD))
    d = goal_disp(env)
    env.set_claude([closes(Y), verdict("continue", "nothing new"), closes(X, "c-2"), verdict("complete")])
    assert d.loop() == 0
    assert teams_of(env) == ["backend", "product", "app", "product"]
    assert [e.get("cause") for e in log_events(env, "goal_check")] == ["goal_work_done", None]


# ---- 4.5 goal work first; parallel

def test_goal_work_first(env):
    hub(env, (X, "app", NEW), (Y, "backend", OLD))
    d = goal_disp(env)
    assert [(c.handover, c.goal_work) for c in d.plan()] == [(Y, True), (X, False)]
    plain = Dispatcher(env.cfg(), out=lambda *a: None)
    assert [c.handover for c in plain.plan()] == [X, Y]


def test_parallel_goal_check_before_other_work(env):
    parallel(env, 2)
    hub(env, (X, "app", NEW), (Y, "backend", OLD), (Z, "backend", MID))
    runs = str(env.root / "run" / "runs.jsonl")
    env.set_claude({
        "backend": [closes(Y)],
        "app": [{"steps": [START, {"wait_for_event": runs, "event": "goal_verdict", "team": "product"},
                           {"ho": ["close", X]}], "result": {"result": "CHANGE: c-2"}}],
        "product": [verdict("complete", "the goal is met")],
    })
    d = goal_disp(env)
    assert d.loop() == 0
    assert sorted(teams_of(env)) == ["app", "backend", "product"]  # Z never starts
    assert log_events(env, "goal_check")[0]["cause"] == "goal_work_done"


# ---- 4.6 owner answers

def escalated(env, d):
    rec = d.state.escalate(X, "app", "asked: push?")
    rec["sessions"].append({"id": "sess-esc", "team": "app", "phase": "apply"})
    rec["escalation"] = {"handover": "HO-20261130-esc1", "team": "app", "session": "sess-esc", "phase": "apply",
                         "answered": False}
    d.state.save()
    data = json.loads(env.ho_data.read_text())
    data["show:HO-20261130-esc1"] = show("HO-20261130-esc1", events=[(NEW, "owner", "respond", "Yes, push.")],
                                         status="closed")
    env.ho_data.write_text(json.dumps(data))


def test_owner_answer_to_a_paused_item_is_kept(env):
    lines = []
    d = goal_disp(env, lines, text=PAUSE_X)
    escalated(env, d)
    assert d.owner_answers(notify=True) == []
    assert d.state.open_escalation(X) is not None  # kept for a later run
    assert any(f"skip app {X} (apply): paused by goal" in x for x in lines)
    plain = Dispatcher(env.cfg(), out=lambda *a: None)
    assert [a[0] for a in plain.owner_answers()] == [X]


def test_denial_retry_skipped_for_a_paused_item(env):
    d = goal_disp(env, text=PAUSE_X)
    assert d.goal_paused_now(X) == (sel.PAUSED_REASON, "goal file") and d.goal_paused_now(Y) is None


# ---- 4.7 no goal: unchanged

def test_no_goal_ignores_paused_text(env):
    hub(env, (X, "app", NEW), (Y, "backend", OLD))
    data = json.loads(env.ho_data.read_text())
    data[f"show:{X}"]["body"] = f"Paused: {X}\n"
    env.ho_data.write_text(json.dumps(data))
    d = Dispatcher(env.cfg(), out=lambda *a: None)
    assert [c.handover for c in d.plan()] == [X, Y]
    assert log_events(env, "goal_paused_skip") == []


# ---- 3.3 / 3.4 plan, dry-run, status

def test_plan_lists_paused_items(env, capsys):
    hub(env, (X, "app", NEW), (Y, "backend", OLD))
    path = goal_file(env, PAUSE_X)
    assert main(["--config", str(env.config_path), "plan", "--goal", str(path)]) == 0
    out = capsys.readouterr().out
    steps = [x for x in out.splitlines() if x.lstrip()[:2].rstrip(".").isdigit()]
    assert steps and not any(X in x for x in steps)
    assert len(steps) == 1 and "goal check" in steps[0]  # a goal run opens with a goal check (goal-ordering D1)
    assert "Paused by goal:" in out and f"{X}" in out.split("Paused by goal:")[1]
    assert env.claude_calls() == []


def test_dry_run_lists_paused_items_and_writes_no_goal_record(env, capsys):
    hub(env, (X, "app", NEW), (Y, "backend", OLD))
    path = goal_file(env, PAUSE_X)
    assert main(["--config", str(env.config_path), "run", "--dry-run", "--goal", str(path)]) == 0
    out = capsys.readouterr().out
    assert "Paused by goal:" in out and f"{X}" in out and "(paused by goal; goal file)" in out
    assert "Would start: the opening goal check in product" in out  # goal-ordering-holds-and-lifts D1
    assert not (env.root / "run" / "goal.json").exists() and log_events(env, "goal_paused_skip") == []


def test_status_shows_paused_items_of_a_running_goal_run(env, capsys):
    hub(env, (X, "app", NEW))
    d = goal_disp(env, text=PAUSE_X)
    d.plan()
    assert main(["--config", str(env.config_path), "status"]) == 0
    out = capsys.readouterr().out
    assert "Goal run: running" in out and f"{X}: paused by goal (goal file)" in out
