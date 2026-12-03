"""A task closed by its author before its reviewer's verdict (change early-close-waits-for-review, RB-055)."""
import json

import pytest

from radark import config as config_mod
from radark import prompts
from radark import select as sel
from radark.__main__ import Dispatcher, main
from radark.state import GoalRun
from radark.tests.conftest import START, goal_verdict, item
from radark.tests.test_reviewer import (DONE, H, REVIEWS, T0, T1, T2, T3, TEAMS, TEAMS2, answer, by_reviewer, hub,
                                        log_events, prompt_of, rec, request, requests_sent, reviewer_config, setup,
                                        step, task_returns, task_show, team_config, team_of, verdict_event)


@pytest.fixture
def renv(env):
    env.config_path = reviewer_config(env.root)
    return env


def with_qa(env, *extra):
    env.config_path = team_config(env.root, TEAMS, {"qa": list(extra)})
    return env


def close_task(env, team="product"):
    """The author closes the task in the fake hub (as `ho close` in a session would)."""
    data = hub(env)
    s = data[f"show:{H}"]
    s["events"].append({"at": now(), "team": team, "action": "close", "body": "Accepted.\n"})
    s["status"] = "closed"
    data["inbox:product"]["to_review"] = []
    env.set_hub(data)


def now():
    from radark.state import now_ts
    return now_ts()


def archive_cands(d):
    return [c for c in d.plan() if c.kind == "archive"]


def comments_on(env, hid):
    return [e for e in hub(env)[f"show:{hid}"]["events"] if e["action"] == "comment"]


def reworks(env):
    return [h for h in hub(env).get("list:product", {}).get("items", []) if sel.REWORK_TAG in (h.get("tags") or [])]


def escalations(env):
    return [h for h in hub(env).get("list:app", {}).get("items", []) if "escalation" in (h.get("tags") or [])]


def early(env):
    """`app` done -> request to `qa` -> `product` closes the task before the verdict; the next review step."""
    d, lines = setup(env)
    d.review_step()
    [r1] = requests_sent(env)
    close_task(env)
    step(d)
    return d, lines, r1


# ---- 1. configuration

@pytest.mark.parametrize("value", ["hold", "escalate", "warn"])
def test_on_early_close_values(tmp_path, env, value):
    with_qa(env, f'on_early_close = "{value}"')
    cfg = env.cfg()
    assert cfg.team("qa").on_early_close == value
    assert f"on early close: {value})" in config_mod.review_lines(cfg)[0]


def test_on_early_close_default_is_hold(renv):
    assert renv.cfg().team("qa").on_early_close == "hold"
    assert config_mod.strictest_early_close(["warn", "hold"]) == "hold"
    assert config_mod.strictest_early_close(["hold", "escalate", "warn"]) == "escalate"
    assert config_mod.strictest_early_close(["warn"]) == "warn"


def test_on_early_close_invalid_value_and_kind(env, capsys):
    with_qa(env, 'on_early_close = "ignore"')
    assert main(["--config", str(env.config_path), "dry-run"]) == 2
    err = capsys.readouterr().err
    assert "team 'qa': on_early_close must be one of" in err and '"hold", "escalate", "warn"' in err
    path = reviewer_config(env.root)
    path.write_text(path.read_text(encoding="utf-8").replace('kind = "technical"',
                                                             'kind = "technical"\non_early_close = "hold"'),
                    encoding="utf-8")
    assert main(["--config", str(path), "check"]) == 2
    err = capsys.readouterr().err
    assert "team 'app': on_early_close is a setting of a reviewer team" in err and '"warn"' in err


# ---- 2. selection

def test_open_reviews_states():
    s = {**task_show([DONE]), "id": H}
    records = {H: rec()}
    assert sel.open_reviews(s, "app", ["qa"], [], records) == []  # no request: not an early close (A3)
    assert sel.open_reviews(s, "app", ["qa"], [request()], records) == [
        {"reviewer": "qa", "request": "HO-20261202-rq01", "state": "requested"}]
    assert sel.open_reviews(s, "app", ["qa"], [request(part="answered")], records)[0]["state"] == "answered"
    assert sel.open_reviews(s, "app", ["qa"], [request(status="closed")], records) == []
    assert sel.open_reviews(s, "app", ["qa"], [request(part="declined")], records) == []
    accepted = {**task_show([DONE, verdict_event(T3, "accepted")]), "id": H}
    assert sel.open_reviews(accepted, "app", ["qa"], [request(status="closed")], records) == []


def test_archive_candidate_held_and_released():
    closed = task_show([DONE, (T3, "product", "close", "ok")], status="closed")
    r = rec(early_close={"done": T1, "mode": "hold", "requests": {"qa": "R"}})
    teams = TEAMS
    assert sel.candidates(teams, {}, {H: closed}, {H: r}, reviews=REVIEWS) == []
    r["early_close"]["settled"] = T3
    assert [c.kind for c in sel.candidates(teams, {}, {H: closed}, {H: r}, reviews=REVIEWS)] == ["archive"]
    warn = rec(early_close={"done": T1, "mode": "warn", "settled": T2, "requests": {"qa": "R"}})
    assert [c.kind for c in sel.candidates(teams, {}, {H: closed}, {H: warn}, reviews=REVIEWS)] == ["archive"]


# ---- 3. detection and hold (fake `ho`)

def test_the_reported_case(renv, capsys):
    d, lines, r1 = early(renv)
    [line] = [x for x in lines if "before the verdict" in x]
    assert f"{H} (app) closed by product before the verdict of qa ({r1['id']}); held: awaiting review" in line
    [ev] = log_events(renv, "review_early_close")
    assert (ev["handover"], ev["author"], ev["mode"]) == (H, "product", "hold")
    assert ev["reviews"] == [{"reviewer": "qa", "request": r1["id"], "state": "requested"}]
    [c] = comments_on(renv, r1["id"])
    assert "closed" in c["body"] and "verdict is still needed" in c["body"] and c["team"] == "app"
    assert archive_cands(d) == []
    assert main(["--config", str(renv.config_path), "status"]) == 0
    out = capsys.readouterr().out
    assert f"Held (closed early, awaiting review): {H} (app) closed early, awaiting review (qa, {r1['id']})" in out
    assert "on early close: hold" in out
    d2 = Dispatcher(renv.cfg(), out=lines.append)  # a restart: detected once per done
    d2.review_step()
    assert len(log_events(renv, "review_early_close")) == 1 and len(comments_on(renv, r1["id"])) == 1
    assert len([x for x in lines if "before the verdict" in x]) == 1


def test_reviewer_session_runs_on_the_held_request(renv):
    d, lines, r1 = early(renv)
    renv.set_claude({"qa": [{"steps": [START], "result": {"result": "Reviewing."}}]})
    assert d.loop(once=True) == 0
    [call] = renv.claude_calls()
    assert team_of(call) == "qa" and "Phase: verdict" in prompt_of(call)


def test_close_after_the_verdict_is_no_early_close(renv):
    d, lines = setup(renv)
    d.review_step()
    [r1] = requests_sent(renv)
    answer(renv, r1["id"], "qa", "Verdict: accepted\nFine.")
    step(d)  # verdict recorded on the open task
    close_task(renv)
    step(d)
    assert log_events(renv, "review_early_close") == []
    assert [c.kind for c in archive_cands(d)] == ["archive"]


def test_accepted_after_an_early_close_the_close_stands(renv):
    d, lines, r1 = early(renv)
    answer(renv, r1["id"], "qa", "Verdict: accepted\nThe tests test the change.")
    step(d)
    assert hub(renv)[f"show:{r1['id']}"]["status"] == "closed"  # the request is closed although the task takes
    assert comments_on(renv, H) == []  # no comment (ho refuses one on a closed handover, A2)
    assert any("is closed and takes no comment" in x for x in lines)
    assert any("review accepted after the early close; the close stands" in x for x in lines)
    [ev] = log_events(renv, "review_early_close_settled")
    assert ev["outcome"] == "accepted"
    assert [c.kind for c in archive_cands(d)] == ["archive"]
    step(d)
    assert len(log_events(renv, "review_early_close_settled")) == 1


def test_rejected_after_an_early_close_sends_one_rework(renv):
    d, lines, r1 = early(renv)
    answer(renv, r1["id"], "qa", "Verdict: rejected\nThe tests were weakened.")
    step(d)
    [rw] = reworks(renv)
    assert (rw["title"], rw["from"], rw["to"], rw["expects"], rw["refs"]) == (
        "Rework: API draft", "product", ["app"], "done", [H])
    body = hub(renv)[f"show:{rw['id']}"]["body"]
    assert "The tests were weakened." in body and "closed before its independent review" in body
    assert task_returns(renv) == []  # no return on the closed task
    [ev] = log_events(renv, "review_rework_sent")
    assert ev["rework"] == rw["id"]
    assert log_events(renv, "review_early_close_settled")[0]["outcome"] == "rework"
    assert [c.kind for c in archive_cands(d)] == ["archive"]  # the hold lifts
    rec_ = d.state.get(H)  # as if the dispatcher stopped before it saved the settlement
    rec_["early_close"].pop("settled")
    rec_.pop("review_settled")
    d.state.save()
    d2 = Dispatcher(renv.cfg(), out=lines.append)
    d2.review_step()
    assert len(reworks(renv)) == 1


def test_rejected_at_review_rounds_after_an_early_close_escalates(env):
    with_qa(env, "review_rounds = 1")
    d, lines, r1 = early(env)
    answer(env, r1["id"], "qa", "Verdict: rejected\nNo tests.")
    step(d)
    assert reworks(env) == []
    rec_ = d.state.get(H)
    assert rec_["flags"]["escalated"] and rec_["reason"] == "reviewer qa rejected 1 times"
    [esc] = escalations(env)
    assert "No tests." in hub(env)[f"show:{esc['id']}"]["body"]
    assert archive_cands(d) == []


def test_request_closed_without_a_verdict_lifts_the_hold(renv):
    d, lines, r1 = early(renv)
    data = hub(renv)
    for h in [data[f"show:{r1['id']}"], *data["list:app"]["items"]]:
        if h["id"] == r1["id"]:
            h["status"] = "closed"
    renv.set_hub(data)
    step(d)
    assert log_events(renv, "review_early_close_settled")[0]["outcome"] == "accepted"
    assert [c.kind for c in archive_cands(d)] == ["archive"]


def test_escalate_mode(env):
    with_qa(env, 'on_early_close = "escalate"')
    d, lines, r1 = early(env)
    [esc] = escalations(env)
    body = hub(env)[f"show:{esc['id']}"]["body"]
    assert H in body and "product" in body and r1["id"] in body
    assert d.state.get(H)["flags"]["escalated"] and d.state.get(H)["reason"] == "closed before the review"
    assert comments_on(env, r1["id"]) == []
    assert archive_cands(d) == []
    step(d)
    assert len(escalations(env)) == 1


def test_warn_mode_archives_and_names_the_task_to_product(env):
    with_qa(env, 'on_early_close = "warn"')
    d, lines, r1 = early(env)
    assert any("before the verdict" in x and "warn only" in x for x in lines)
    assert [c.kind for c in archive_cands(d)] == ["archive"]
    rule = d.review_rule("product")
    assert "Closed before their review" in rule and f"- {H} (app)" in rule
    assert f"{r1['id']}" in rule  # the review is still open
    assert "Closed before their review" not in d.review_rule("product")  # named once


def test_strictest_of_two_reviewers_holds(env):
    env.config_path = team_config(env.root, TEAMS2, {"qa": ['on_early_close = "warn"'], "security": []})
    d, lines = setup(env)
    d.review_step()
    assert sorted(by_reviewer(env)) == ["qa", "security"]
    close_task(env)
    step(d)
    [ev] = log_events(env, "review_early_close")
    assert ev["mode"] == "hold" and len(ev["reviews"]) == 2
    assert archive_cands(d) == []


# ---- 4. goal guard

def goal_disp(env, lines):
    d = Dispatcher(env.cfg(), out=lines.append)
    path = env.root / "goal.md"
    path.write_text(f"Finish {H}.", encoding="utf-8")
    d.start_goal(GoalRun(path, path.read_text(encoding="utf-8"), 40, 12))
    d.goal.opening = False
    return d


def test_goal_complete_refused_while_a_review_is_open(renv):
    d0, lines = setup(renv)
    d0.review_step()
    [r1] = requests_sent(renv)
    d = goal_disp(renv, lines)
    assert r1["id"] in d.goal_work_ids()  # the review request is goal work
    renv.set_claude({"product": [{"steps": [START], "result": goal_verdict("complete")}]})
    assert d.goal_check() is None  # not ended
    [call] = renv.claude_calls()
    p = prompt_of(call)
    assert "Open reviews of goal tasks:" in p and f"- {H} (app): qa {r1['id']} requested" in p
    assert "The goal is not complete while any of them is open" in p
    assert f"`WAITING: {r1['id']} closed`" in p  # the open-review rule (D7)
    [ev] = log_events(renv, "goal_complete_refused")
    assert ev["reviews"][0]["request"] == r1["id"]
    assert any("goal: complete not accepted - open review" in x for x in lines)
    assert d.goal.last_verdict["status"] == "continue"


def test_goal_complete_accepted_after_the_verdict(renv):
    d0, lines = setup(renv)
    d0.review_step()
    [r1] = requests_sent(renv)
    answer(renv, r1["id"], "qa", "Verdict: accepted\nOk.")
    step(d0)
    d = goal_disp(renv, lines)
    renv.set_claude({"product": [{"steps": [START], "result": goal_verdict("complete")}]})
    assert d.goal_check() == ("complete", "r")
    assert "Open reviews of goal tasks" not in prompt_of(renv.claude_calls()[0])
    assert log_events(renv, "goal_complete_refused") == []


def test_goal_guard_applies_under_warn(env):
    with_qa(env, 'on_early_close = "warn"')
    d0, lines, r1 = early(env)
    d = goal_disp(env, lines)
    env.set_claude({"product": [{"steps": [START], "result": goal_verdict("complete")}]})
    assert d.goal_check() is None
    assert len(log_events(env, "goal_complete_refused")) == 1


# ---- 5. prompt rule

def test_open_review_rule_in_product_prompts(renv):
    d, lines = setup(renv)
    d.review_step()
    [r1] = requests_sent(renv)
    rule = d.review_rule("product")
    assert "do not close a task whose review request is open" in rule
    assert f"- {H} (app): qa {r1['id']} - `WAITING: {r1['id']} closed`" in rule
    assert d.review_rule("app") == "" and d.review_rule("qa") == ""
    c = sel.Candidate(kind="review", team="product", handover="HO-20261202-zz99", title="Other", phase="review", team_index=0,
                      recency="")
    assert "WAITING: " + r1["id"] in d.start_prompt(c, d.state.ensure(c.handover, "app"), None, lock=False,
                                                    dry=True)


def test_no_reviewer_no_rule(env):
    d, lines = setup(env)
    d.review_step()
    assert d.review_rule("product") == ""
    assert prompts.open_review_rule([], [{"task": H, "team": "app"}]).startswith("Independent review:")


def test_auto_closed_task_is_reviewed_without_an_early_close(renv):
    d, lines = setup(renv)
    data = hub(renv)
    data[f"show:{H}"]["events"].append({"at": T1, "team": "product", "action": "close",
                                        "body": "Auto-closed: all recipients are satisfied.\n"})
    data[f"show:{H}"].update(status="closed", auto_close=True)
    renv.set_hub(data)
    d.review_step()
    [r1] = requests_sent(renv)  # still reviewed (R2)
    step(d)
    assert log_events(renv, "review_early_close") == []
