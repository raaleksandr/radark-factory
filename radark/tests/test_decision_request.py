"""A worker's request for its sender's decision gives the sender a turn (change
worker-decision-request-gives-sender-turn)."""
import json

from radark import forecast, prompts
from radark import select as sel
from radark.__main__ import Dispatcher, main, sender_hold_status
from radark.state import new_record
from radark.tests.conftest import START, TEAMS, item, show

H = "HO-20261201-ab12"  # product -> app
T0, T1, T2, T3 = ("2026-12-01T09:00:00.000Z", "2026-12-01T10:00:00.000Z", "2026-12-01T11:00:00.000Z",
                  "2026-12-01T12:00:00.000Z")
ASK = "Decision needed: accept the API draft or keep v1?"


def hshow(hid=H, events=(), sender="product", to=("app",), title="API draft"):
    s = show(hid, events, created=T0, title=title)
    s.update({"from": sender, "to": list(to), "expects": "done", "recipients": {t: "acknowledged" for t in to}})
    return s


def inbox(ar=(), tr=()):
    return {"action_required": list(ar), "to_review": list(tr), "updates": []}


def rec(team="app", **kw):
    r = new_record(team)
    r.update(phase="apply", change="add-api-draft", **{k: v for k, v in kw.items() if k not in ("stalled",)})
    if kw.get("stalled"):
        r["flags"]["stalled"] = True
    return r


def snapshot(events, sender="product", to=("app",)):
    inboxes = {t: inbox([item(H, title="API draft", sender=sender, my_state="acknowledged", last=T1)]) for t in to}
    return inboxes, {H: hshow(events=events, sender=sender, to=to)}


def cands(inboxes, shows, records=None, **kw):
    return sel.ordered(sel.candidates(TEAMS, inboxes, shows, records if records is not None else {H: rec()}, **kw))


def kinds(found):
    return [(c.kind, c.team, c.handover) for c in found]


# ---- 1.1 detecting requests

def test_marker_forms():
    def ev(body, action="comment"):
        return {"action": action, "team": "app", "at": T1, "body": body}
    for body in ("Decision needed: A or B?", "decision NEEDED: A or B?", "\n\n  Decision needed: A?",
                 "**Decision needed:** A?", "- Decision needed: A?", "> Decision needed: A?", "_Decision needed:_ A?"):
        assert sel.is_decision_request(ev(body)), body
    for body in ("Progress: endpoints done, tests next", "Note.\nDecision needed: A?", "Decision: A", ""):
        assert not sel.is_decision_request(ev(body)), body
    assert not sel.is_decision_request(ev(ASK, action="done"))


def test_open_until_the_sender_acts():
    asked = [(T1, "app", "comment", ASK)]
    assert [e["at"] for e in sel.open_requests(hshow(events=asked), "app")] == [T1]
    assert sel.open_requests(hshow(events=asked + [(T2, "product", "seen", "")]), "app") != []  # seen answers nothing
    for answer in ((T2, "product", "comment", "Keep v1"), (T2, "product", "return", "Redo.", "app"),
                   (T2, "product", "close", "")):
        assert sel.open_requests(hshow(events=asked + [answer]), "app") == [], answer
    # a later request after an answer is open again
    again = asked + [(T2, "product", "comment", "Which part?"), (T3, "app", "comment", "Decision needed: part 2?")]
    assert [e["at"] for e in sel.open_requests(hshow(events=again), "app")] == [T3]
    assert sel.open_requests(hshow(events=asked, sender="app"), "app") == []  # self-sent
    assert sel.open_requests(hshow(events=[(T1, "app", "comment", "Progress: half done")]), "app") == []
    assert sel.open_requests(hshow(events=asked), "backend") == []  # another recipient did not ask


# ---- 2.x selection

def test_request_picks_the_sender_and_holds_the_worker():
    found = cands(*snapshot([(T1, "app", "comment", ASK)]))
    assert kinds(found) == [("decision", "product", H)]
    [c] = found
    assert (c.phase, c.recency, c.askers) == ("review", T1, ("app",))
    assert c.decision_request == "app asks:\n> " + ASK


def test_progress_note_changes_nothing():
    plain = cands(*snapshot([]))
    noted = cands(*snapshot([(T1, "app", "comment", "Progress: endpoints done, tests next")]))
    assert kinds(plain) == kinds(noted) == [("work", "app", H)]


def test_answer_gives_the_worker_its_turn_back_with_a_pending_resume():
    resume = {"session": "s-app", "team": "app", "phase": "apply", "reason": "max_time", "duration_s": 60}
    records = {H: rec(resume_after_timeout=resume)}
    assert kinds(cands(*snapshot([(T1, "app", "comment", ASK)]), records)) == [("decision", "product", H)]
    for answer in ((T2, "product", "comment", "Keep v1"), (T2, "product", "return", "Redo.", "app")):
        [c] = cands(*snapshot([(T1, "app", "comment", ASK), answer]), records)
        assert (c.kind, c.team, c.resume_session) == ("work", "app", "s-app")


def test_unconfigured_sender_holds_the_worker_without_a_decision_candidate():
    inboxes, shows = snapshot([(T1, "app", "comment", ASK)], sender="owner")
    assert cands(inboxes, shows) == []
    [w] = sel.sender_waits(TEAMS, inboxes, shows, {H: rec()})[H]
    assert (w["team"], w["sender"], w["configured"]) == ("app", "owner", False)


def test_blocked_items_and_goal_skips_yield_no_decision():
    inboxes, shows = snapshot([(T1, "app", "comment", ASK)])
    assert cands(inboxes, shows, {H: rec(stalled=True)}) == []
    skipped = []
    assert cands(inboxes, shows, skip={H}, skipped=skipped) == []
    assert kinds(skipped) == [("decision", "product", H)]


def test_several_recipients_ask_one_decision_candidate():
    inboxes, shows = snapshot([(T1, "app", "comment", ASK), (T2, "backend", "comment", "Decision needed: v2?")],
                              to=("app", "backend"))
    [c] = cands(inboxes, shows)
    assert (c.kind, c.team, c.askers, c.recency) == ("decision", "product", ("app", "backend"), T2)
    assert "app asks:" in c.decision_request and "backend asks:\n> Decision needed: v2?" in c.decision_request


def test_only_the_asking_recipient_is_held():
    inboxes, shows = snapshot([(T1, "app", "comment", ASK)], to=("app", "backend"))
    assert sorted(kinds(cands(inboxes, shows))) == [("decision", "product", H), ("work", "backend", H)]


# ---- 3.x prompts

def decision_cand(**kw):
    base = dict(kind="decision", team="product", handover=H, title="API draft", phase="review", recency=T1,
                team_index=0, askers=("app",), decision_request="app asks:\n> " + ASK)
    base.update(kw)
    return sel.Candidate(**base)


def test_decision_prompt_names_the_worker_and_the_answers():
    text = prompts.decision_prompt(decision_cand())
    assert text.startswith(f'Handover {H} ("API draft"). Phase: review (decision request).')
    assert "Start and end with `ho sync`." in text and "`app` asks your team for a decision" in text
    assert "> " + ASK in text
    assert f"`ho comment {H} -m" in text and f"`ho return {H} --to app -m" in text and f"`ho close {H}`" in text
    assert "Do not start the worker's work yourself" in text
    assert text.endswith(prompts.STANDING_RULE)
    assert prompts.DECISION_NOTE not in text


def test_work_prompts_tell_how_to_ask():
    def cand(phase, **kw):
        return sel.Candidate(**{**dict(kind="work", team="app", handover=H, title="T", phase=phase, recency="",
                                       team_index=0), **kw})
    note = prompts.decision_note(H)
    assert f'`ho comment {H} -m "Decision needed: <question>"`' in note and "end the session" in note
    assert "report it with `ho done`" in note
    for c in (cand("propose"), cand("apply", change="x"), cand("apply", change="x", return_comment="Fix."),
              cand("act", team="product")):
        assert note in prompts.phase_prompt(c), c.phase
    for c in (cand("review", kind="review"), cand("archive", kind="archive", change="x")):
        assert "Decision needed:" not in prompts.phase_prompt(c), c.phase


# ---- 4.3 plan mode

def test_forecast_assumes_the_sender_answers():
    inboxes, shows = snapshot([(T1, "app", "comment", ASK)])
    f = forecast.simulate(TEAMS, inboxes, shows, {H: rec()}, None, 2, T3)
    assert [(s.team, s.phase, s.handover) for s in f.steps] == [("product", "review", H), ("app", "apply", H)]
    assert f.steps[0].outcome == "answers the decision request; app selectable again"
    assert shows[H]["events"][-1]["action"] == "comment"  # the input is not changed


# ---- 4.x loop with fake `ho` and `claude`

def setup(env, sender="product"):
    env.set_hub({f"show:{H}": hshow(events=[(T0, sender, "seen", "")], sender=sender),
                 "inbox:app": inbox([item(H, title="API draft", sender=sender, my_state="acknowledged", last=T0)])})
    lines = []
    d = Dispatcher(env.cfg(), out=lines.append)
    d.state.records[H] = rec(title="API draft")
    d.state.save()
    return d, lines


def log_events(env, kind):
    text = (env.root / "run" / "runs.jsonl").read_text(encoding="utf-8")
    return [e for e in map(json.loads, text.splitlines()) if e["event"] == kind]


def comment(text):
    return {"ho": ["comment", H, "-m", text]}


def prompt_of(call):
    return "\n".join(call["argv"])


def test_loop_routes_the_turn_to_the_sender_and_back(env):
    d, lines = setup(env)
    env.set_claude([{"steps": [START, comment(ASK)], "result": {"result": "Asked."}},
                    {"steps": [START, comment("Keep v1")], "result": {"result": "Answered."}},
                    {"steps": [START], "result": {"result": "Done."}}])
    assert d.loop(once=True) == 0  # app asks
    assert d.state.get(H)["no_progress"] == 0
    assert d.loop(once=True) == 0  # product answers
    calls = env.claude_calls()
    assert [c["cwd"].replace("\\", "/").rsplit("/", 1)[-1] for c in calls] == ["app", "product"]
    assert "Phase: review (decision request)" in prompt_of(calls[1]) and "> " + ASK in prompt_of(calls[1])
    rec_ = d.state.get(H)
    assert rec_["no_progress"] == 0 and not rec_["flags"]["stalled"] and not rec_["flags"]["escalated"]
    assert rec_["team"] == "app" and rec_["phase"] == "apply"
    [hold] = [x for x in lines if "waits for the sender's decision" in x]
    assert hold.endswith(f"{H} (app) waits for the sender's decision (product); not selected until product answers")
    assert any("sender asked for a decision (app)" in x and H in x for x in lines)
    [event] = log_events(env, "waiting_for_sender")
    assert (event["handover"], event["team"], event["sender"]) == (H, "app", "product")
    starts = [e for e in log_events(env, "session_start") if e["team"] == "product"]
    assert [e.get("kind") for e in starts] == ["decision"]
    assert d.loop(once=True) == 0  # app works again
    assert env.claude_calls()[-1]["cwd"].replace("\\", "/").endswith("/app")
    assert "Decision needed:" in prompt_of(env.claude_calls()[-1])  # the apply prompt's note
    [released] = [x for x in lines if "selectable again" in x]
    assert released.endswith(f"{H} (app): product answered; selectable again")
    [ended] = log_events(env, "sender_answered")
    assert (ended["handover"], ended["sender"], ended["action"]) == (H, "product", "comment")
    assert "waiting_for_sender" not in d.state.get(H)


def test_sender_session_without_an_answer_counts_no_progress_and_is_offered_again(env):
    d, lines = setup(env)
    env.set_claude([{"steps": [START, comment(ASK)], "result": {"result": "Asked."}},
                    {"steps": [START], "result": {"result": "Thinking."}}])
    d.loop(once=True)
    d.loop(once=True)
    assert d.state.get(H)["no_progress"] == 1
    assert kinds(d.plan()) == [("decision", "product", H)]


def test_held_worker_gets_no_session_and_does_not_stall(env):
    d, lines = setup(env, sender="owner")
    env.set_claude([{"steps": [START, comment(ASK)], "result": {"result": "Asked."}}])
    d.loop(once=True)
    for _ in range(3):
        assert d.loop(once=True) == 0
    assert len(env.claude_calls()) == 1
    rec_ = d.state.get(H)
    assert rec_["no_progress"] == 0 and not rec_["flags"]["stalled"] and not rec_["flags"]["escalated"]
    assert [x.split("  ", 1)[1] for x in lines if "waits for the sender's decision" in x] == [
        f"{H} (app) waits for the sender's decision (owner); owner is not run by this dispatcher"]
    assert rec_["waiting_for_sender"]["team"] == "owner"
    assert [c for c in env.ho_calls() if c["args"][0] == "new"] == []  # no escalation
    assert sender_hold_status(d.cfg) == [
        f"Held (waits for the sender's decision): {H} (app) asked owner at {rec_['waiting_for_sender']['since']}"]


def test_dry_run_lists_the_held_worker_and_the_decision_step(env, capsys):
    d, _ = setup(env)
    env.set_hub({f"show:{H}": hshow(events=[(T1, "app", "comment", ASK)]),
                 "inbox:app": inbox([item(H, title="API draft", my_state="acknowledged", last=T1)])})
    capsys.readouterr()
    assert main(["--config", str(env.config_path), "dry-run"]) == 0
    out = capsys.readouterr().out
    assert f"Held (waits for the sender's decision): {H} (app) asked product at {T1}" in out
    assert f"Would start: product" in out and f"handover {H} (sender asked for a decision (app))" in out
    assert "Phase: review (decision request)" in out
    assert env.claude_calls() == []
    assert "waiting_for_sender" not in json.loads((env.root / "run" / "state.json").read_text())["handovers"][H]
