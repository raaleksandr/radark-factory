"""Team kind `reviewer`: an independent read-only review of every finished task (change reviewer-team-kind)."""
import json
import subprocess

import pytest

from radark import config as config_mod
from radark import forecast, prompts
from radark import select as sel
from radark.__main__ import Dispatcher, main
from radark.state import new_record
from radark.tests.conftest import START, item, show, write_config

H = "HO-20261202-ab12"  # product -> app
T0, T1, T2, T3 = ("2026-11-02T09:00:00.000Z", "2026-11-02T10:00:00.000Z", "2026-11-02T11:00:00.000Z",
                  "2026-11-02T12:00:00.000Z")
TEAMS = [("product", "product"), ("app", "technical"), ("qa", "reviewer")]
REVIEWS = {"app": ["qa"]}


def reviewer_config(root, reviews='["app"]', extra_team="", teams=TEAMS):
    path = write_config(root, triage=False, teams=teams)
    text = path.read_text(encoding="utf-8").replace('kind = "reviewer"', f'kind = "reviewer"\nreviews = {reviews}'
                                                    + (f"\n{extra_team}" if extra_team else ""))
    path.write_text(text, encoding="utf-8")
    return path


@pytest.fixture
def renv(env):
    env.config_path = reviewer_config(env.root)
    return env


# ---- 1. configuration

def test_valid_reviewer_config(renv):
    cfg = renv.cfg()
    qa = cfg.team("qa")
    assert (qa.kind, qa.reviews, qa.review_rounds) == ("reviewer", ["app"], 3)
    assert cfg.reviewers_of("app") == [qa] and cfg.reviewers_of("product") == []
    assert cfg.review_map() == {"app": ["qa"]}
    assert cfg.readonly_repos("qa") == [cfg.team("app").repo] and cfg.readonly_repos("app") == []
    text = config_mod.summary(cfg, "9.9.9")
    assert "reviewer" in text and "(reviews app)" in text and "Review: app -> qa (no focus, up to 3 rounds, readonly: strict, on early close: hold)" in text


@pytest.mark.parametrize("reviews, extra, message", [
    ('["web"]', "", "team 'qa': reviews 'web', which is not configured in [[teams]]"),
    ('["product"]', "", "team 'qa': reviews 'product', which is a product team"),
    ('"app"', "", "team 'qa': reviews must be a list of team ids"),
    ('["app"]', "review_rounds = 0", "team 'qa': review_rounds must be an integer of 1 or more"),
    ('["app"]', 'review_rounds = "3"', "team 'qa': review_rounds must be an integer of 1 or more"),
])
def test_reviewer_config_errors(tmp_path, reviews, extra, message, capsys):
    path = reviewer_config(tmp_path, reviews, extra)
    with pytest.raises(config_mod.ConfigError, match=message.replace("(", r"\(").replace(")", r"\)")
                       .replace("[", r"\[").replace("]", r"\]")):
        config_mod.load(path)
    assert main(["--config", str(path), "dry-run"]) == 2
    assert message in capsys.readouterr().err
    assert main(["--config", str(path), "check"]) == 2
    assert message in capsys.readouterr().err


def test_review_keys_on_other_kinds_and_two_reviewers(tmp_path):  # two reviewers are valid (generic-reviewer-team)
    path = write_config(tmp_path, triage=False, teams=TEAMS)
    text = path.read_text(encoding="utf-8")
    path.write_text(text.replace('kind = "technical"', 'kind = "technical"\nreviews = ["app"]'), encoding="utf-8")
    with pytest.raises(config_mod.ConfigError, match="team 'app': reviews is a setting of a reviewer team"):
        config_mod.load(path)
    two = TEAMS + [("qa2", "reviewer")]
    path = write_config(tmp_path, triage=False, teams=two)
    path.write_text(path.read_text(encoding="utf-8").replace('kind = "reviewer"', 'kind = "reviewer"\nreviews = ["app"]'),
                    encoding="utf-8")
    cfg = config_mod.load(path)
    assert cfg.review_map() == {"app": ["qa", "qa2"]}


def test_check_command_shows_the_review_cycle(renv, capsys):
    assert main(["--config", str(renv.config_path), "check"]) == 0
    out = capsys.readouterr().out
    assert "Configuration OK" in out and "(reviews app)" in out and "Review: app -> qa (no focus, up to 3 rounds, readonly: strict, on early close: hold)" in out
    assert renv.ho_calls() == []  # no hub


def test_reviewer_without_reviews_is_a_note(tmp_path):
    cfg = config_mod.load(write_config(tmp_path, triage=False, teams=TEAMS))
    assert cfg.review_map() == {}
    assert config_mod.review_notes(cfg) == [
        "Note: reviewer team 'qa' reviews no team (reviews is empty); it only handles handovers addressed to it"]


def test_pipeline_without_reviewer_loads_as_before(env):
    cfg = env.cfg()
    assert cfg.review_map() == {} and config_mod.review_lines(cfg) == []
    assert "Review:" not in config_mod.summary(cfg, "9.9.9")


# ---- 3. selection: the review gate

def task_show(events=(), status="resolved", title="API draft"):
    s = show(H, events, status=status, created=T0, title=title)
    s.update({"from": "product", "to": ["app"], "expects": "done", "recipients": {"app": "done"}})
    return s


def request(rid="HO-20261202-rq01", created=T2, part="pending", status="open", ref=H):
    return {"id": rid, "title": "Review: API draft", "from": "app", "to": ["qa"], "expects": "response",
            "status": status, "tags": ["review"], "refs": [ref], "created": created, "recipients": {"qa": part}}


def rec(team="app", phase="done", **kw):
    r = new_record(team)
    r.update(phase=phase, change="add-api-draft", **kw)
    return r


def gates_for(events, sent=(), records=None):
    inboxes = {"product": {"action_required": [], "to_review": [item(H, title="API draft", last=T1)]}}
    records = records if records is not None else {H: rec()}
    return sel.review_gates(TEAMS, REVIEWS, inboxes, {H: task_show(events)}, {"app": list(sent)}, records)


DONE = (T1, "app", "done", "Finished.")


def verdict_event(at, verdict, rid="HO-20261202-rq01", rnd=1, reasons="Looks right."):
    return (at, "app", "comment", sel.verdict_comment("qa", rnd, rid, verdict, reasons))


def test_gate_states():
    assert gates_for([DONE])[H][0]["state"] == "missing"
    assert gates_for([DONE], [request()])[H][0]["state"] == "requested"
    assert gates_for([DONE], [request(part="answered")])[H][0]["state"] == "answered"
    assert gates_for([DONE], [request(part="declined")])[H][0]["state"] == "escalated"
    stalled = rec(team="qa", phase="verdict")
    stalled["flags"]["stalled"] = True
    records = {H: rec(), "HO-20261202-rq01": stalled}
    assert gates_for([DONE], [request()], records)[H][0]["state"] == "escalated"
    assert gates_for([DONE, verdict_event(T3, "rejected")], [request(status="closed")])[H][0]["state"] == "rejected"
    assert gates_for([DONE], [request(created=T0)])[H][0]["state"] == "missing"  # older than the done


def test_gate_opens_only_after_an_accepted_verdict_newer_than_the_latest_done():
    assert gates_for([DONE, verdict_event(T2, "accepted")], [request(status="closed")]) == {}
    later_done = (T3, "app", "done", "Fixed.")
    old = gates_for([DONE, verdict_event(T2, "accepted"), later_done], [request(status="closed")])
    assert old[H][0]["state"] == "missing"


def test_recipients_without_a_reviewer_are_never_gated():
    inboxes = {"product": {"action_required": [], "to_review": [item(H, last=T1)]}}
    assert sel.review_gates(TEAMS, {}, inboxes, {H: task_show([DONE])}, {}, {H: rec()}) == {}
    assert sel.review_gates(TEAMS, REVIEWS, inboxes, {H: task_show([DONE])}, {}, {H: rec(team="backend")}) == {}


def test_gated_task_yields_no_review_candidate_and_the_answered_request_is_not_one():
    rid = "HO-20261202-rq01"
    inboxes = {"product": {"action_required": [], "to_review": [item(H, title="API draft", last=T1)]},
               "app": {"action_required": [], "to_review": [{**request(part="answered"), "last_activity": T2}]},
               "qa": {"action_required": [], "to_review": []}}
    shows = {H: task_show([DONE]), rid: {**request(part="answered"), "events": []}}
    records = {H: rec()}
    gates = sel.review_gates(TEAMS, REVIEWS, inboxes, shows, {"app": [request(part="answered")]}, records)
    found = sel.candidates(TEAMS, inboxes, shows, records, reviews=REVIEWS, gates=gates)
    assert found == []
    open_ = sel.candidates(TEAMS, inboxes, shows, records, reviews=REVIEWS, gates={})
    assert [(c.kind, c.team, c.handover) for c in open_] == [("review", "product", H)]


def test_reviewer_work_phase():
    assert sel.work_phase("reviewer", {"tags": ["review"], "refs": [H]}, None) == "verdict"
    assert sel.work_phase("reviewer", {"tags": [], "refs": []}, None) == "act"
    assert sel.work_phase("technical", {"tags": ["review"], "refs": [H]}, None) == "propose"


# ---- 4. verdict

def test_parse_verdict():
    for body, verdict in (("Verdict: accepted\nok", "accepted"), ("verdict: REJECTED - tests weakened", "rejected"),
                          ("\n\n**Verdict:** accepted", "accepted"), ("- Verdict: rejected", "rejected"),
                          ("**Verdict**: accepted", "accepted")):
        assert sel.parse_verdict(body) == verdict, body
    for body in ("Looks fine.\nVerdict: accepted", "", "Verdict: maybe", "Accepted"):
        assert sel.parse_verdict(body) is None, body
    assert sel.verdict_reasons("Verdict: rejected\nTests weakened.\nFix them.") == "Tests weakened.\nFix them."


def test_verdict_comment_round_trip():
    s = task_show([DONE, verdict_event(T2, "rejected", reasons="Tests weakened.")])
    [v] = sel.verdicts(s, "app")
    assert (v["reviewer"], v["round"], v["request"], v["verdict"], v["reasons"]) == (
        "qa", 1, "HO-20261202-rq01", "rejected", "Tests weakened.")
    quoted = sel.quoted_verdicts(s, ["app"])
    assert quoted == "Reviewer qa, round 1 (HO-20261202-rq01): rejected\n> Tests weakened."


def test_prompts():
    c = sel.Candidate(kind="review", team="product", handover=H, title="API draft", phase="review", recency="",
                      team_index=0, review_verdicts="Reviewer qa, round 1 (R): accepted")
    text = prompts.phase_prompt(c)
    assert "Independent review" in text and "Reviewer qa, round 1 (R): accepted" in text
    v = sel.Candidate(kind="work", team="qa", handover="HO-20261202-rq01", title="Review: API draft",
                      phase="verdict", recency="", team_index=2)
    text = prompts.verdict_prompt(v, task=H, repo="/repos/app")
    assert "Phase: verdict" in text and "Verdict: accepted" in text and "read-only" in text
    assert f"ho respond HO-20261202-rq01 --body-file" in text and f"Do not act on the task's handover {H}" in text
    body = prompts.review_request_body(task=H, title="API draft", team="app", repo="/repos/app", rnd=2,
                                       rng={"from": "aaa", "to": "ccc"},
                                       previous={"range": {"from": "aaa", "to": "bbb"}, "reasons": "Tests weakened."},
                                       instructions=["/repos/app/CLAUDE.md"])
    assert "round 2" in body and "`aaa..ccc`" in body and "`bbb..ccc`" in body and "> Tests weakened." in body
    assert "/repos/app/CLAUDE.md" in body and "Verdict: accepted" in body


# ---- 6.2 prediction

def test_forecast_predicts_the_review_step():
    inboxes = {"product": {"action_required": [], "to_review": []},
               "app": {"action_required": [item(H, title="API draft", my_state="acknowledged", last=T1)],
                       "to_review": []}, "qa": {"action_required": [], "to_review": []}}
    s = task_show([(T0, "app", "ack", "")], status="open")
    s["recipients"] = {"app": "acknowledged"}
    f = forecast.simulate(TEAMS, inboxes, {H: s}, {H: rec(phase="apply")}, None, 3, T3, reviews=REVIEWS, gates={})
    assert [(x.team, x.phase, x.outcome) for x in f.steps] == [
        ("app", "apply", "finished; qa reviews (verdict)"), ("qa", "verdict", "accepted; product reviews"),
        ("product", "review", "accepted and closed")]


def test_forecast_sends_a_missing_request_first():
    inboxes = {"product": {"action_required": [], "to_review": [item(H, title="API draft", last=T1)]}}
    gates = gates_for([DONE])
    f = forecast.simulate(TEAMS, inboxes, {H: task_show([DONE])}, {H: rec()}, None, 2, T3, reviews=REVIEWS,
                          gates=gates)
    assert [(x.team, x.phase) for x in f.steps] == [("qa", "verdict"), ("product", "review")]


# ---- 7. loop (fake `ho` / `claude`)

def hub_with_done_task(env, sender="product"):
    s = task_show([(T0, "app", "ack", ""), DONE])
    s["from"] = sender
    data = {f"show:{H}": s}
    if sender == "product":
        data["inbox:product"] = {"action_required": [], "to_review": [item(H, title="API draft", sender=sender,
                                                                          last=T1)]}
    env.set_hub(data)


def setup(env):
    hub_with_done_task(env)
    lines = []
    d = Dispatcher(env.cfg(), out=lines.append)
    d.state.records[H] = rec(title="API draft")
    d.state.save()
    return d, lines


def hub(env):
    return json.loads(env.ho_data.read_text(encoding="utf-8"))


def requests_sent(env):
    return [h for h in hub(env).get("list:app", {}).get("items", []) if "review" in (h.get("tags") or [])]


def respond(rid, text):
    return {"ho": ["respond", rid, "-m", text]}


def team_of(call):
    return call["cwd"].replace("\\", "/").rsplit("/", 1)[-1]


def prompt_of(call):
    return "\n".join(call["argv"])


def log_events(env, kind):
    text = (env.root / "run" / "runs.jsonl").read_text(encoding="utf-8")
    return [e for e in map(json.loads, text.splitlines()) if e["event"] == kind]


def test_accepted_verdict_then_product_review(renv):
    d, lines = setup(renv)
    d.review_step()  # the step the loop runs before selection: the request ID is known after it
    [r1] = requests_sent(renv)
    assert (r1["to"], r1["tags"], r1["refs"], r1["auto_close"]) == (["qa"], ["review"], [H], False)
    d.review_step()  # a restart (or the next iteration) does not duplicate it
    assert len(requests_sent(renv)) == 1
    renv.set_claude({"qa": [{"steps": [START, respond(r1["id"], "Verdict: accepted\nThe tests test the change.")],
                             "result": {"result": "Reviewed."}}],
                     "product": [{"steps": [START, {"ho": ["close", H, "-m", "Accepted."]}],
                                  "result": {"result": "Closed."}}]})
    assert d.loop(once=True) == 0  # qa's verdict session
    [call] = renv.claude_calls()
    assert team_of(call) == "qa" and "Phase: verdict" in prompt_of(call)
    assert renv.cfg().team("app").repo.name in str(call["argv"])  # --add-dir of the reviewed repository
    assert any("waits for the reviewer's verdict (qa" in x for x in lines)
    assert d.loop(once=True) == 0  # verdict recorded, then product's review
    calls = renv.claude_calls()
    assert [team_of(c) for c in calls] == ["qa", "product"]
    assert "Independent review" in prompt_of(calls[1]) and "The tests test the change." in prompt_of(calls[1])
    data = hub(renv)
    assert data[f"show:{r1['id']}"]["status"] == "closed"
    [comment] = [e for e in data[f"show:{H}"]["events"] if e["action"] == "comment"]
    assert comment["team"] == "app" and comment["body"].startswith(f"Reviewer qa verdict (round 1, {r1['id']}): accepted")
    [v] = log_events(renv, "review_verdict")
    assert (v["handover"], v["verdict"], v["round"]) == (H, "accepted", 1)


def test_rejected_verdict_returns_the_task_and_the_next_done_is_reviewed_again(renv):
    d, lines = setup(renv)
    d.review_step()
    [r1] = requests_sent(renv)
    renv.set_claude({"qa": [{"steps": [START, respond(r1["id"], "Verdict: rejected\nThe tests were weakened.")],
                             "result": {"result": "Reviewed."}}],
                     "app": [{"steps": [START, {"ho": ["done", H, "-m", "Fixed the tests."]}],
                              "result": {"result": "Done."}}]})
    assert d.loop(once=True) == 0  # qa rejects
    assert d.loop(once=True) == 0  # verdict processed: returned to app; app applies the fix
    data = hub(renv)
    returns = [e for e in data[f"show:{H}"]["events"] if e["action"] == "return"]
    assert [(e["team"], e["target"]) for e in returns] == [("product", "app")]
    assert "The tests were weakened." in returns[0]["body"] and "made by the dispatcher" in returns[0]["body"]
    calls = renv.claude_calls()
    assert [team_of(c) for c in calls] == ["qa", "app"]
    assert "The tests were weakened." in prompt_of(calls[1])
    assert d.state.get(H)["phase"] == "done"
    requests = requests_sent(renv)
    assert len(requests) == 2  # sent right after app's done
    r2 = requests[1]
    assert "round 2" in hub(renv)[f"show:{r2['id']}"]["body"]
    assert "The tests were weakened." in hub(renv)[f"show:{r2['id']}"]["body"]
    assert d.state.get(H)["reviews"]["qa"]["round"] == 2
    # the task is in product's to_review again (the fake `done` does not move it)
    data = hub(renv)
    data["inbox:product"]["to_review"] = [item(H, title="API draft", last=T3)]
    renv.set_hub(data)
    renv.set_claude({"qa": [{"steps": [START, respond(r2["id"], "Verdict: accepted\nFixed.")],
                             "result": {"result": "Reviewed."}}],
                     "product": [{"steps": [START], "result": {"result": "Looked."}}]})
    assert d.loop(once=True) == 0  # qa accepts round 2
    assert d.loop(once=True) == 0  # product reviews
    calls = renv.claude_calls()
    assert [team_of(c) for c in calls] == ["qa", "app", "qa", "product"]
    assert "round 2" in prompt_of(calls[-1]) and "rejected" in prompt_of(calls[-1])


def test_rejections_up_to_the_round_limit_escalate(tmp_path, monkeypatch, env):
    env.config_path = reviewer_config(env.root, extra_team="review_rounds = 1")
    d, lines = setup(env)
    d.review_step()
    [r1] = requests_sent(env)
    env.set_claude({"qa": [{"steps": [START, respond(r1["id"], "Verdict: rejected\nNo tests.")],
                            "result": {"result": "Reviewed."}}]})
    d.loop(once=True)
    d._sent_scan = None  # the next iteration reads the hub again
    d.review_step()
    assert d.state.get(H)["flags"]["escalated"]
    assert "reviewer qa rejected 1 times" in d.state.get(H)["reason"]
    assert not [e for e in hub(env)[f"show:{H}"]["events"] if e["action"] == "return"]
    assert [c["args"][0] for c in env.ho_calls() if c["args"][0] == "new"].count("new") == 2  # request, escalation


def test_reviewer_stall_never_lets_the_task_through(renv, capsys):
    d, lines = setup(renv)
    renv.set_claude({"qa": [{"steps": [START], "result": {"result": "Thinking."}}]})
    for _ in range(4):
        assert d.loop(once=True) == 0
    assert all(team_of(c) == "qa" for c in renv.claude_calls())
    [r1] = requests_sent(renv)
    assert d.state.get(r1["id"])["flags"]["stalled"]
    d.plan()
    assert d._review_gates[H][0]["state"] == "escalated"
    assert main(["--config", str(renv.config_path), "escalations"]) == 0
    out = capsys.readouterr().out
    assert r1["id"] in out and "stalled" in out
    assert main(["--config", str(renv.config_path), "status"]) == 0
    held = f"Held (waits for the reviewer's verdict): {H} (app) waits for the reviewer's verdict (qa, {r1['id']}, "
    assert held + "escalated)" in capsys.readouterr().out


def test_answer_without_a_verdict_is_returned_once_then_escalated(renv):
    d, lines = setup(renv)
    d.review_step()
    [r1] = requests_sent(renv)
    renv.set_claude({"qa": [{"steps": [START, respond(r1["id"], "Looks fine to me.")], "result": {"result": "x"}},
                            {"steps": [START, respond(r1["id"], "Still fine.")], "result": {"result": "x"}}]})
    d.loop(once=True)
    d.loop(once=True)  # returned to qa; qa answers again without a verdict
    returns = [e for e in hub(renv)[f"show:{r1['id']}"]["events"] if e["action"] == "return"]
    assert [(e["team"], e["target"]) for e in returns] == [("app", "qa")]
    d._sent_scan = None
    d.review_step()
    assert d.state.get(r1["id"])["flags"]["escalated"]
    assert d.state.get(r1["id"])["reason"] == "review without a verdict"


def git(repo, *args):
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


def test_reviewer_changing_the_reviewed_repository_voids_the_verdict(renv):
    app = renv.cfg().team("app").repo
    git(app, "init", "-q")
    git(app, "-c", "user.email=t@example.invalid", "-c", "user.name=t", "commit", "-q", "--allow-empty", "-m", "base")
    d, lines = setup(renv)
    d.review_step()
    [r1] = requests_sent(renv)
    write = {"cmd": ["python", "-c", f"open(r'{app / 'hack.txt'}', 'w').write('x')"]}
    renv.set_claude({"qa": [{"steps": [START, write, respond(r1["id"], "Verdict: accepted\nok")],
                             "result": {"result": "x"}}]})
    d.loop(once=True)
    [v] = log_events(renv, "readonly_violation")
    assert v["handover"] == r1["id"]
    assert d.state.get(r1["id"])["flags"]["escalated"]
    d._sent_scan = None
    d.review_step()
    assert [e for e in hub(renv)[f"show:{H}"]["events"] if e["action"] == "comment"] == []  # verdict not processed
    assert any("changed the reviewed repository" in x for x in lines)


def test_direct_handover_to_the_reviewer_is_an_act_session(renv):
    q = "HO-20261202-qq01"
    s = show(q, created=T0, title="Which checks do you run?")
    s.update({"from": "product", "to": ["qa"], "expects": "response"})
    renv.set_hub({f"show:{q}": s, "inbox:qa": {"action_required": [
        item(q, title="Which checks do you run?", expects="response", last=T0)], "to_review": []}})
    d = Dispatcher(renv.cfg(), out=[].append)
    renv.set_claude({"qa": [{"steps": [START], "result": {"result": "x"}}]})
    d.loop(once=True)
    [call] = renv.claude_calls()
    assert team_of(call) == "qa" and "Phase: act" in prompt_of(call) and "read-only" in prompt_of(call)


def test_pipeline_without_a_reviewer_goes_straight_to_product_review(env):
    d, lines = setup(env)
    env.set_claude([{"steps": [START], "result": {"result": "Looked."}}])
    assert d.loop(once=True) == 0
    assert [team_of(c) for c in env.claude_calls()] == ["product"]
    assert [c for c in env.ho_calls() if c["args"][0] == "new"] == []
    assert "Independent review" not in prompt_of(env.claude_calls()[0])


def test_dry_run_and_plan_show_the_review_step(renv, capsys):
    setup(renv)
    capsys.readouterr()
    assert main(["--config", str(renv.config_path), "dry-run"]) == 0
    out = capsys.readouterr().out
    assert "Review: app -> qa (no focus, up to 3 rounds, readonly: strict, on early close: hold)" in out
    assert f"Held (waits for the reviewer's verdict): {H} (app) waits for the reviewer's verdict (qa, missing)" in out
    assert requests_sent(renv) == []  # a dry run sends nothing
    assert main(["--config", str(renv.config_path), "plan", "--steps", "2"]) == 0
    out = capsys.readouterr().out
    assert "qa" in out and "verdict" in out


# ==== generic reviewer: focus from the configuration, several reviewers (change generic-reviewer-team)

import datetime as dt
import re
from types import SimpleNamespace

TEAMS2 = TEAMS + [("security", "reviewer")]
REVIEWS2 = {"app": ["qa", "security"]}
QA_FOCUS = "Check that every new behaviour has a check that fails without it."
SEC_FOCUS = "Look for secrets in the diff and unsafe input handling."


def team_config(root, teams=TEAMS2, extras=None, tail=""):
    """A configuration whose reviewer entries get `reviews = ["app"]` and the given extra lines per team id."""
    path = write_config(root, triage=False, teams=teams, extra=tail)
    blocks = path.read_text(encoding="utf-8").split("[[teams]]")
    out = [blocks[0]]
    for b in blocks[1:]:
        tid = re.search(r'id = "([^"]+)"', b).group(1)
        lines = (['reviews = ["app"]'] if 'kind = "reviewer"' in b else []) + list((extras or {}).get(tid, []))
        head, sep, rest = b.partition('kind = "reviewer"')
        if sep:
            b = head + sep + "".join("\n" + x for x in lines) + rest
        elif lines:
            b = b.rstrip("\n") + "\n" + "\n".join(lines) + "\n"
        out.append(b)
    path.write_text("[[teams]]".join(out), encoding="utf-8")
    return path


def verdict_cand(team="qa", rid="HO-20261202-rq01"):
    return sel.Candidate(kind="work", team=team, handover=rid, title="Review: API draft", phase="verdict",
                         recency="", team_index=2)


SUBJECT = re.compile(r"\b(tests?|QA|security|UI|UX)\b", re.I)


def subject_words(text):
    text = re.sub(r"`ho [^`]*`", "", text)  # `ho` command text excluded
    return SUBJECT.findall(text)


# ---- 5.1 focus from the configuration

def test_focus_inline_and_quoted_in_the_verdict_prompt(tmp_path):
    cfg = config_mod.load(team_config(tmp_path, TEAMS, {"qa": [f'review_focus = "{QA_FOCUS}"']}))
    assert config_mod.review_focus(cfg, "qa") == (QA_FOCUS, "inline")
    text = prompts.verdict_prompt(verdict_cand(), task=H, repo="/repos/app", focus=(QA_FOCUS, "inline"))
    assert "What this review checks (your review focus, from inline):" in text and f"> {QA_FOCUS}" in text
    assert "against the task and the rules it had to follow" in text and "`CLAUDE.md` in your folder" in text
    assert config_mod.review_notes(cfg) == []


def test_focus_file_is_read_when_each_prompt_is_built(tmp_path):
    (tmp_path / "reviewers").mkdir()
    focus = tmp_path / "reviewers" / "security-focus.md"
    focus.write_text("First focus.\n", encoding="utf-8")
    cfg = config_mod.load(team_config(tmp_path, TEAMS2, {
        "qa": [f'review_focus = "{QA_FOCUS}"'], "security": ['review_focus_file = "reviewers/security-focus.md"']}))
    assert config_mod.review_focus(cfg, "security") == ("First focus.", "reviewers/security-focus.md")
    focus.write_text("Second focus: $HOME stays literal.\n", encoding="utf-8")
    assert config_mod.review_focus(cfg, "security") == ("Second focus: $HOME stays literal.",
                                                         "reviewers/security-focus.md")
    problems = []
    focus.unlink()  # a failed re-read: the text read at load and a problem line
    assert config_mod.review_focus(cfg, "security", problem=problems.append)[0] == "First focus."
    assert problems and "could not be read again" in problems[0]


def test_focus_from_a_profile_template_and_the_team_key_first(tmp_path):
    override = tmp_path / "workflows" / "openspec"
    override.mkdir(parents=True)
    (override / "review-focus.md").write_text("Check $team's change for $handover.\n", encoding="utf-8")
    cfg = config_mod.load(team_config(tmp_path, TEAMS2, {"security": [f'review_focus = "{SEC_FOCUS}"']}))
    values = prompts.template_values(verdict_cand(), cfg.profile_of("qa"))
    assert config_mod.review_focus(cfg, "qa", values) == ("Check qa's change for HO-20261202-rq01.", "profile openspec")
    assert config_mod.review_focus(cfg, "security", values) == (SEC_FOCUS, "inline")  # team key before template
    assert "qa (focus: profile openspec, up to 3 rounds, readonly: strict, on early close: hold)" in config_mod.review_lines(cfg)[0]
    assert config_mod.review_notes(cfg) == []


def test_profile_review_focus_template_is_validated(tmp_path):
    override = tmp_path / "workflows" / "openspec"
    override.mkdir(parents=True)
    (override / "review-focus.md").write_text("Check $nothing.\n", encoding="utf-8")
    with pytest.raises(config_mod.ConfigError, match=r"unknown template variable \$nothing"):
        config_mod.load(team_config(tmp_path, TEAMS))


@pytest.mark.parametrize("extras, message", [
    ({"app": ['review_focus = "x"']}, "team 'app': review_focus is a setting of a reviewer team"),
    ({"app": ['review_focus_file = "f.md"']}, "team 'app': review_focus_file is a setting of a reviewer team"),
    ({"qa": ['review_focus = ""']}, "team 'qa': review_focus must be a non-empty string"),
    ({"qa": ["review_focus = 3"]}, "team 'qa': review_focus must be a non-empty string"),
    ({"qa": ['review_focus = "x"', 'review_focus_file = "f.md"']},
     "team 'qa': set review_focus or review_focus_file, not both"),
    ({"qa": ['review_focus_file = "missing.md"']}, "team 'qa': review_focus_file '"),
    ({"qa": ['review_focus_file = "empty.md"']}, "is empty"),
    ({"qa": ['review_focus_file = "latin.md"']}, "cannot be read as UTF-8"),
])
def test_focus_config_errors(tmp_path, extras, message, capsys):
    (tmp_path / "empty.md").write_text("  \n", encoding="utf-8")
    (tmp_path / "latin.md").write_bytes(b"caf\xe9\n")
    path = team_config(tmp_path, TEAMS, extras)
    with pytest.raises(config_mod.ConfigError, match=re.escape(message)):
        config_mod.load(path)
    assert main(["--config", str(path), "check"]) == 2
    err = capsys.readouterr().err
    assert message in err
    if "missing.md" in str(extras):
        assert "review_focus_file" in err and "missing.md" in err and "does not exist" in err


# ---- 5.2 no focus: generic wording, the warning

def test_engine_texts_name_no_subject_of_review():
    text = prompts.verdict_prompt(verdict_cand(), task=H, repo="/repos/app")
    assert "against the task and the rules it had to follow" in text and "review focus" not in text
    assert "do the tests really test it" not in text
    body = prompts.review_request_body(task=H, title="API draft", team="app", repo="/repos/app", rnd=2,
                                       rng={"from": "aaa", "to": "ccc"},
                                       previous={"range": {"from": "aaa", "to": "bbb"}, "reasons": "Fix it."},
                                       instructions=["/repos/app/CLAUDE.md"])
    one = prompts.review_return_body([{"reviewer": "r1", "round": 1, "reasons": "Fix it."}])
    two = prompts.review_return_body([{"reviewer": "r1", "round": 1, "reasons": "A."},
                                      {"reviewer": "r2", "round": 2, "reasons": "B."}])
    for t in (text, body, one, two, prompts.readonly_rules(),
              prompts.readonly_rules(config_mod.Team("qa", None, "reviewer", readonly_mode="checks",
                                                     readonly_allow=("make drift-summary",))),
              prompts.VERDICT_FORMAT_REMINDER):
        assert subject_words(t) == [], t
    assert "reviewers r1, r2" in two and "Reviewer r2 (round 2):\n> B." in two


WARNING = ("Warning: reviewer team 'qa' has no review focus (review_focus, review_focus_file or a review-focus "
           "template in its profile); it reviews only against the task and the rules the work had to follow")


def test_reviewer_without_focus_warns_in_check_dry_run_and_the_start_summary(renv, capsys):
    cfg = renv.cfg()
    assert config_mod.review_notes(cfg) == [WARNING]
    assert WARNING in config_mod.summary(cfg, "9.9.9")
    assert main(["--config", str(renv.config_path), "check"]) == 0
    assert WARNING in capsys.readouterr().out
    setup(renv)
    capsys.readouterr()
    assert main(["--config", str(renv.config_path), "dry-run"]) == 0
    assert capsys.readouterr().out.count(WARNING) == 1


# ---- 5.3 two reviewers in the loop (fake `ho` / `claude`)

def now_iso():
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def answer(env, rid, reviewer, text):
    """The reviewer answers its request in the fake hub (as `ho respond` would), without a session."""
    data = hub(env)
    h = data[f"show:{rid}"]
    h["events"].append({"at": now_iso(), "team": reviewer, "action": "respond", "body": text})
    h["recipients"][reviewer] = "answered"
    h["status"] = "resolved"
    for i in data["list:app"]["items"]:
        if i["id"] == rid:
            i.update({k: v for k, v in h.items() if k not in ("body", "events")})
    data[f"inbox:{reviewer}"]["action_required"] = [
        i for i in data[f"inbox:{reviewer}"]["action_required"] if i["id"] != rid]
    env.set_hub(data)


def done_again(env, d):
    """`app` reports the task done again (round 2): a `done` event on the task, the record back in `done`."""
    data = hub(env)
    data[f"show:{H}"]["events"].append({"at": now_iso(), "team": "app", "action": "done", "body": "Fixed."})
    data[f"show:{H}"]["recipients"]["app"] = "done"
    data["inbox:product"]["to_review"] = [item(H, title="API draft", last=now_iso())]
    env.set_hub(data)
    d.state.get(H)["phase"] = "done"
    d.state.save()


def step(d):
    d._sent_scan = None  # the next iteration reads the hub again
    d.review_step()


def by_reviewer(env):
    return {r["to"][0]: r for r in requests_sent(env)}


def task_returns(env):
    return [e for e in hub(env)[f"show:{H}"]["events"] if e["action"] == "return"]


@pytest.fixture
def two(env):
    (env.root / "qa-focus.md").write_text(QA_FOCUS + "\n", encoding="utf-8")
    env.config_path = team_config(env.root, TEAMS2, {"qa": ['review_focus_file = "qa-focus.md"'],
                                                      "security": [f'review_focus = "{SEC_FOCUS}"',
                                                                   "review_rounds = 2"]})
    return env


def test_two_reviewers_both_requested_and_product_waits_for_both(two):
    d, lines = setup(two)
    d.review_step()
    reqs = by_reviewer(two)
    assert sorted(reqs) == ["qa", "security"]
    step(d)
    assert len(requests_sent(two)) == 2  # no second request of either reviewer
    two.set_claude({"qa": [{"steps": [START, respond(reqs["qa"]["id"], "Verdict: accepted\nAll good.")],
                            "result": {"result": "Reviewed."}}],
                    "security": [{"steps": [START, respond(reqs["security"]["id"], "Verdict: accepted\nNo leaks.")],
                                  "result": {"result": "Reviewed."}}],
                    "product": [{"steps": [START], "result": {"result": "Looked."}}]})
    assert d.loop(once=True) == 0  # the first verdict session
    assert d.loop(once=True) == 0  # the first verdict recorded; the product still waits; the second session
    calls = two.claude_calls()
    assert sorted(team_of(c) for c in calls) == ["qa", "security"]
    prompts_by = {team_of(c): prompt_of(c) for c in calls}
    assert f"> {QA_FOCUS}" in prompts_by["qa"] and "from qa-focus.md" in prompts_by["qa"]
    assert f"> {SEC_FOCUS}" in prompts_by["security"] and "from inline" in prompts_by["security"]
    first = team_of(calls[0])
    other = "security" if first == "qa" else "qa"
    assert d._review_gates[H] == [{"team": "app", "reviewer": other, "request": reqs[other]["id"],
                                   "state": "requested"}]
    assert d.loop(once=True) == 0  # both accepted: product reviews
    calls = two.claude_calls()
    assert team_of(calls[-1]) == "product"
    assert "All good." in prompt_of(calls[-1]) and "No leaks." in prompt_of(calls[-1])
    assert task_returns(two) == []


def test_one_rejection_waits_for_the_other_verdict_then_one_return(two):
    d, lines = setup(two)
    d.review_step()
    reqs = by_reviewer(two)
    answer(two, reqs["security"]["id"], "security", "Verdict: rejected\nA secret is logged.")
    step(d)
    assert task_returns(two) == []  # qa has not answered: no return yet
    assert d.state.get(H)["phase"] == "done"
    d.plan()
    assert [e["reviewer"] for e in d._review_gates[H]] == ["qa", "security"]
    answer(two, reqs["qa"]["id"], "qa", "Verdict: accepted\nFine.")
    step(d)
    [ret] = task_returns(two)
    assert (ret["team"], ret["target"]) == ("product", "app")
    assert "A secret is logged." in ret["body"] and "security" in ret["body"] and "Fine." not in ret["body"]
    assert d.state.get(H)["phase"] == "apply"
    step(d)
    assert len(task_returns(two)) == 1
    [log] = log_events(two, "review_return")
    assert log["reviewers"] == ["security"]


def test_both_reviewers_reject_one_return_with_both_reasons(two):
    d, lines = setup(two)
    d.review_step()
    reqs = by_reviewer(two)
    answer(two, reqs["qa"]["id"], "qa", "Verdict: rejected\nNo check for the new path.")
    answer(two, reqs["security"]["id"], "security", "Verdict: rejected\nA secret is logged.")
    step(d)
    [ret] = task_returns(two)
    assert "No check for the new path." in ret["body"] and "A secret is logged." in ret["body"]
    assert "reviewers qa, security" in ret["body"]


def test_rounds_are_counted_per_reviewer(two):
    d, lines = setup(two)
    d.review_step()
    reqs = by_reviewer(two)
    answer(two, reqs["qa"]["id"], "qa", "Verdict: accepted\nRound 1 fine.")
    answer(two, reqs["security"]["id"], "security", "Verdict: rejected\nRound 1 leak.")
    step(d)
    assert len(task_returns(two)) == 1 and not d.state.blocked(H)
    done_again(two, d)
    step(d)
    round2 = [r for r in requests_sent(two) if r["id"] not in {x["id"] for x in reqs.values()}]
    assert sorted(r["to"][0] for r in round2) == ["qa", "security"]
    assert all("round 2" in hub(two)[f"show:{r['id']}"]["body"] for r in round2)
    r2 = {r["to"][0]: r for r in round2}
    answer(two, r2["qa"]["id"], "qa", "Verdict: accepted\nRound 2 fine.")
    answer(two, r2["security"]["id"], "security", "Verdict: rejected\nRound 2 leak.")
    step(d)
    assert len(task_returns(two)) == 1  # not returned again: escalated
    rec_ = d.state.get(H)
    assert rec_["flags"]["escalated"] and rec_["reason"] == "reviewer security rejected 2 times"
    qa_verdicts = [(v["round"], v["verdict"]) for v in sel.verdicts(hub(two)[f"show:{H}"], "app")
                   if v["reviewer"] == "qa"]
    assert qa_verdicts == [(1, "accepted"), (2, "accepted")]


def test_two_reviewers_of_one_repository_run_one_at_a_time(two):
    d = Dispatcher(two.cfg(), out=[].append)
    d.workers = [SimpleNamespace(team="qa", repo=d.path_key(two.cfg().team("qa").repo), handover="HO-R1")]
    repos, _ = d.busy()
    assert d.path_key(two.cfg().team("app").repo) in repos
    assert any(d.path_key(p) in repos for p in d.cfg.readonly_repos("security"))  # security is not started now


# ---- 5.4 restart

def test_restart_between_two_requests_sends_only_the_missing_one(two):
    d, lines = setup(two)
    data = hub(two)
    at = now_iso()
    qa_req = {"id": "HO-20261202-rq09", "title": "Review: API draft", "from": "app", "to": ["qa"],
              "expects": "response", "status": "open", "tags": ["review"], "refs": [H], "created": at,
              "last_activity": at, "recipients": {"qa": "pending"}, "auto_close": False}
    data["list:app"] = {"items": [qa_req]}
    data[f"show:{qa_req['id']}"] = {**qa_req, "body": "", "events": []}
    two.set_hub(data)
    d2 = Dispatcher(two.cfg(), out=[].append)  # a restart: no review state in the record
    d2.review_step()
    sent = requests_sent(two)
    assert [r["to"][0] for r in sent] == ["qa", "security"] and sent[0]["id"] == "HO-20261202-rq09"


def test_restart_after_the_return_makes_no_second_return(two):
    d, lines = setup(two)
    d.review_step()
    reqs = by_reviewer(two)
    answer(two, reqs["qa"]["id"], "qa", "Verdict: rejected\nNo.")
    answer(two, reqs["security"]["id"], "security", "Verdict: accepted\nOk.")
    step(d)
    assert len(task_returns(two)) == 1
    rec_ = d.state.get(H)  # as if the dispatcher stopped before it saved the record after the return
    rec_["phase"] = "done"
    rec_.pop("review_settled", None)
    d.state.save()
    d2 = Dispatcher(two.cfg(), out=[].append)
    d2.review_step()
    assert len(task_returns(two)) == 1


def test_rb044_review_state_is_read_as_one_reviewers():
    from radark.__main__ import review_entries
    old = {"review": {"request": "R", "reviewer": "qa", "round": 2, "verdict": "rejected", "waits": "x"}}
    assert review_entries(old) == {"qa": {"request": "R", "round": 2, "verdict": "rejected", "waits": "x"}}
    assert review_entries({}) == {}


# ---- 5.5 reporting and prediction

LINE2 = ("Review: app -> qa (focus: qa-focus.md, up to 3 rounds, readonly: strict, on early close: hold), security (focus: inline, up to 2 "
         "rounds, readonly: strict, on early close: hold)")


def test_check_dry_run_and_start_summary_show_every_reviewer(two, capsys):
    cfg = two.cfg()
    assert config_mod.review_lines(cfg) == [LINE2] and config_mod.review_notes(cfg) == []
    assert LINE2 in config_mod.summary(cfg, "9.9.9")
    assert main(["--config", str(two.config_path), "check"]) == 0
    assert LINE2 in capsys.readouterr().out
    setup(two)
    capsys.readouterr()
    assert main(["--config", str(two.config_path), "dry-run"]) == 0
    out = capsys.readouterr().out
    assert LINE2 in out and "Warning:" not in out
    assert f"(qa, missing; security, missing)" in out


def test_forecast_predicts_one_verdict_step_per_reviewer():
    inboxes = {"product": {"action_required": [], "to_review": []},
               "app": {"action_required": [item(H, title="API draft", my_state="acknowledged", last=T1)],
                       "to_review": []}, "qa": {"action_required": [], "to_review": []},
               "security": {"action_required": [], "to_review": []}}
    s = task_show([(T0, "app", "ack", "")], status="open")
    s["recipients"] = {"app": "acknowledged"}
    f = forecast.simulate(TEAMS2, inboxes, {H: s}, {H: rec(phase="apply")}, None, 4, T3, reviews=REVIEWS2, gates={})
    steps = [(x.team, x.phase, x.outcome) for x in f.steps]
    assert steps[0] == ("app", "apply", "finished; qa, security review (verdict)")
    assert sorted(x[0] for x in steps[1:3]) == ["qa", "security"] and {x[1] for x in steps[1:3]} == {"verdict"}
    assert steps[1][2].startswith("accepted; waits for ") and steps[2][2] == "accepted; product reviews"
    assert steps[3] == ("product", "review", "accepted and closed")


# ==== read-only mode per reviewer (change reviewer-readonly-mode)

import sys
from pathlib import Path

from radark import runner

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "hooks"))
import guard  # noqa: E402  (a plain script module, as in test_guard)

LEDGER = "python tools/ledger.py --check"
QA_CHECKS = ['readonly = "checks"', f'readonly_allow = ["{LEDGER}", "make drift-summary", "{LEDGER}"]']


# ---- 5.1 configuration

def test_readonly_mode_default_and_checks(tmp_path):
    cfg = config_mod.load(team_config(tmp_path, TEAMS2, {"qa": QA_CHECKS, "security": ['readonly = "strict"']}))
    qa, sec = cfg.team("qa"), cfg.team("security")
    assert (qa.readonly_mode, qa.readonly_allow) == ("checks", (LEDGER, "make drift-summary"))  # duplicate dropped
    assert (sec.readonly_mode, sec.readonly_allow) == ("strict", ())
    (tmp_path / "b").mkdir()
    cfg = config_mod.load(team_config(tmp_path / "b", TEAMS))
    assert (cfg.team("qa").readonly_mode, cfg.team("qa").readonly_allow) == ("strict", ())


@pytest.mark.parametrize("extras, message", [
    ({"app": ['readonly = "strict"']}, "team 'app': readonly is a setting of a reviewer team"),
    ({"product": ['readonly_allow = ["make x"]']}, "team 'product': readonly_allow is a setting of a reviewer team"),
    ({"qa": ['readonly = "off"']}, "team 'qa': readonly must be \"strict\" or \"checks\""),
    ({"qa": ['readonly = true']}, "team 'qa': readonly must be \"strict\" or \"checks\""),
    ({"qa": ['readonly = "checks"']}, "team 'qa': readonly = \"checks\" needs readonly_allow"),
    ({"qa": ['readonly = "checks"', "readonly_allow = []"]}, "team 'qa': readonly_allow must be a non-empty list"),
    ({"qa": ['readonly = "checks"', 'readonly_allow = "make x"']}, "team 'qa': readonly_allow must be a non-empty list"),
    ({"qa": ['readonly_allow = ["make x"]']}, "team 'qa': readonly_allow is only valid with readonly = \"checks\""),
    ({"qa": ['readonly = "strict"', 'readonly_allow = ["make x"]']}, "only valid with readonly = \"checks\""),
    ({"qa": ['readonly = "checks"', 'readonly_allow = [" "]']}, "readonly_allow entries must be non-empty strings"),
    ({"qa": ['readonly = "checks"', "readonly_allow = [3]"]}, "readonly_allow entries must be non-empty strings"),
    ({"qa": ['readonly = "checks"', 'readonly_allow = ["make x; rm -rf y"]']}, "contains the shell operator ';'"),
    ({"qa": ['readonly = "checks"', 'readonly_allow = ["make x && y"]']}, "contains the shell operator '&'"),
    ({"qa": ['readonly = "checks"', 'readonly_allow = ["make x | tee y"]']}, "contains the shell operator '|'"),
    ({"qa": ['readonly = "checks"', 'readonly_allow = ["make x > y"]']}, "contains the shell operator '>'"),
    ({"qa": ['readonly = "checks"', 'readonly_allow = ["make < y"]']}, "contains the shell operator '<'"),
    ({"qa": ['readonly = "checks"', 'readonly_allow = ["make `y`"]']}, "contains the shell operator '`'"),
    ({"qa": ['readonly = "checks"', 'readonly_allow = ["make $(y)"]']}, "contains the shell operator '$('"),
    ({"qa": ['readonly = "checks"', "readonly_allow = ['''make\nx''']"]}, "contains the shell operator"),
    ({"qa": ['readonly = "checks"', "readonly_allow = ['make \"\"']"]}, "has an empty or unbalanced word"),
])
def test_readonly_config_errors(tmp_path, extras, message, capsys):
    path = team_config(tmp_path, TEAMS, extras)
    with pytest.raises(config_mod.ConfigError, match=re.escape(message)):
        config_mod.load(path)
    assert main(["--config", str(path), "check"]) == 2
    assert message in capsys.readouterr().err
    assert main(["--config", str(path), "dry-run"]) == 2
    assert message in capsys.readouterr().err


# ---- 5.4 the before/after comparison in checks mode

def test_checks_reviewer_changing_the_reviewed_repository_voids_the_verdict(env):
    env.config_path = team_config(env.root, TEAMS, {"qa": QA_CHECKS})
    app = env.cfg().team("app").repo
    git(app, "init", "-q")
    git(app, "-c", "user.email=t@example.invalid", "-c", "user.name=t", "commit", "-q", "--allow-empty", "-m", "base")
    d, lines = setup(env)
    d.review_step()
    [r1] = requests_sent(env)
    write = {"cmd": ["python", "-c", f"open(r'{app / 'ledger.out'}', 'w').write('x')"]}
    env.set_claude({"qa": [{"steps": [START, write, respond(r1["id"], "Verdict: accepted\nok")],
                            "result": {"result": "x"}}]})
    d.loop(once=True)
    [call] = env.claude_calls()
    assert call["env"]["HARNESS_READONLY_MODE"] == "checks"
    [v] = log_events(env, "readonly_violation")
    assert v["handover"] == r1["id"] and d.state.get(r1["id"])["flags"]["escalated"]
    d._sent_scan = None
    d.review_step()
    assert [e for e in hub(env)[f"show:{H}"]["events"] if e["action"] == "comment"] == []  # verdict not processed
    assert any("changed the reviewed repository" in x for x in lines)


# ---- 5.5 two reviewers with different modes

LINE_MODES = ("Review: app -> qa (focus: qa-focus.md, up to 3 rounds, readonly: checks, 2 allowed, on early close: hold), security (focus: "
              "inline, up to 3 rounds, readonly: strict, on early close: hold)")


@pytest.fixture
def modes(env):
    (env.root / "qa-focus.md").write_text(QA_FOCUS + "\n", encoding="utf-8")
    env.config_path = team_config(env.root, TEAMS2, {"qa": ['review_focus_file = "qa-focus.md"', *QA_CHECKS],
                                                      "security": [f'review_focus = "{SEC_FOCUS}"']})
    return env


def test_two_reviewers_with_different_read_only_modes(modes, capsys):
    cfg = modes.cfg()
    assert config_mod.review_lines(cfg) == [LINE_MODES] and LINE_MODES in config_mod.summary(cfg, "9.9.9")
    assert main(["--config", str(modes.config_path), "check"]) == 0
    assert LINE_MODES in capsys.readouterr().out
    # each session's environment carries its own mode
    envs = {t: runner.session_env({"HARNESS_READONLY_ALLOW": "stale"}, cfg, t, "HO-R", "s", "r", "verdict",
                                  temp_dir=modes.root / "tmp" / t) for t in ("qa", "security", "app")}
    assert envs["qa"]["HARNESS_READONLY_MODE"] == "checks"
    assert json.loads(envs["qa"]["HARNESS_READONLY_ALLOW"]) == [LEDGER, "make drift-summary"]
    assert envs["security"]["HARNESS_READONLY_MODE"] == "strict" and "HARNESS_READONLY_ALLOW" not in envs["security"]
    assert not {"HARNESS_READONLY", "HARNESS_READONLY_MODE", "HARNESS_READONLY_ALLOW"} & set(envs["app"])
    # the same command: allowed for qa, denied for security
    data = {"cwd": str(cfg.team("app").repo), "tool_name": "Bash", "tool_input": {"command": LEDGER + " --verbose"}}
    assert guard.decide(data, envs["qa"]) is None
    assert guard.decide(data, envs["security"])[0] == "deny"
    # dry-run shows both modes; the verdict sessions get their own read-only paragraph
    setup(modes)
    capsys.readouterr()
    assert main(["--config", str(modes.config_path), "dry-run"]) == 0
    assert LINE_MODES in capsys.readouterr().out
    d, _ = setup(modes)
    d.review_step()
    reqs = by_reviewer(modes)
    qa_prompt = d.work_prompt(verdict_cand("qa", reqs["qa"]["id"]), {}, None)
    sec_prompt = d.work_prompt(verdict_cand("security", reqs["security"]["id"]), {}, None)
    assert "Phase: verdict" in qa_prompt and "Phase: verdict" in sec_prompt
    assert f"`{LEDGER}`, `make drift-summary`" in qa_prompt and "any change voids your verdict" in qa_prompt
    assert prompts.readonly_rules() in sec_prompt and "Besides these" not in sec_prompt


V0110_READONLY = (
    "The reviewed repository is read-only for you: read it with read-only commands only (git log/show/diff/blame/"
    "status, file reads). To run a check your instructions allow, `git clone` the repository into the session temp "
    "directory or your own folder and run it there. Never commit, edit, reset, check out or delete anything in the "
    "reviewed repository; write only in your own folder or the session temp directory. The dispatcher compares the "
    "repository before and after your session: any change voids your verdict and is escalated to the owner."
)


def test_strict_paragraph_is_the_v0110_text_and_act_prompts_follow_the_mode(tmp_path):
    cfg = config_mod.load(team_config(tmp_path, TEAMS2, {"qa": QA_CHECKS}))
    assert prompts.readonly_rules() == V0110_READONLY == prompts.readonly_rules(cfg.team("security"))
    assert V0110_READONLY in prompts.verdict_prompt(verdict_cand("security"), task=H, repo="/r",
                                                    team=cfg.team("security"))
    checks_text = prompts.readonly_rules(cfg.team("qa"))
    assert checks_text.startswith(V0110_READONLY.split(" To run a check")[0])
    assert ("Besides these, you may run the following commands in the reviewed repository itself (they must not "
            f"change it): `{LEDGER}`, `make drift-summary`. Any other check runs in a `git clone`") in checks_text
    assert checks_text.endswith("any change voids your verdict and is escalated to the owner.")
    d = Dispatcher(cfg, out=[].append)
    act = sel.Candidate(kind="work", team="qa", handover="HO-20261202-qq01", title="Question", phase="act",
                        recency="", team_index=2)
    assert d.work_prompt(act, {}, None).endswith(checks_text)
    act.team = "security"
    assert d.work_prompt(act, {}, None).endswith(V0110_READONLY)
