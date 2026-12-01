"""An item held while its team's work on it is delegated to a handover it named on it (change
delegated-work-holds-item)."""
import json

from radark import prompts
from radark import select as sel
from radark.__main__ import Dispatcher, main, waits_text
from radark.tests.conftest import START, item, show

O = "HO-20261201-ab12"  # app's item, from product
H = "HO-20261201-cd34"  # app's delegation to backend
X = "HO-20261201-zz99"  # another handover
OLD, ACK, NEW = "2026-12-01T09:00:00.000Z", "2026-12-01T10:00:00.000Z", "2026-12-01T11:00:00.000Z"


def handover(hid=H, sender="app", to=("backend",), status="open", recipients=None, refs=(), tags=(),
             expects="done"):
    return {"id": hid, "title": "Build the endpoint", "from": sender, "to": list(to), "expects": expects,
            "status": status, "refs": list(refs), "tags": list(tags),
            "recipients": recipients or {t: "pending" for t in to}, "created": OLD, "last_activity": OLD}


def events(body=f"Acknowledged; the endpoint is delegated to {H}.", action="ack", team="app"):
    return [(ACK, team, action, body)]


# ---- 1.2 detection (pure)

def delegated(sent_app=(), evs=None, sent_backend=(), links=frozenset(), records=None):
    inboxes = {"app": {"action_required": [item(O, my_state="acknowledged")]}}
    shows = {O: show(O, events() if evs is None else evs)}
    return sel.delegated_items({"app": list(sent_app), "backend": list(sent_backend)}, inboxes, shows,
                               records or {}, set(links))


def test_ack_naming_an_open_handover_holds():
    assert delegated([handover()]) == {O: [{"handover": H, "team": "backend", "state": "pending",
                                            "title": "Build the endpoint", "via": "delegated"}]}


def test_comment_naming_a_handover_holds():
    assert list(delegated([handover()], events(f"Waiting for {H}.", action="comment"))) == [O]


def test_pending_item_with_a_comment_also_holds():  # assumption A1: any part not finished
    assert list(delegated([handover()], [(ACK, "app", "comment", f"See {H}")])) == [O]


def test_named_ids_that_do_not_hold():
    assert delegated([handover(status="closed")]) == {}
    assert delegated([handover(recipients={"backend": "done"})]) == {}
    assert delegated([handover(recipients={"backend": "acknowledged"}, expects="ack")]) == {}
    assert delegated([handover(hid=X)]) == {}  # unknown ID: not among app's handovers
    assert delegated([], sent_backend=[handover(sender="backend", to=("app",))]) == {}  # created by another team
    assert delegated([handover(tags=("escalation",))]) == {}
    assert delegated([handover()], links={H}) == {}  # an escalation handover the dispatcher sent
    assert delegated([handover(hid=O)], events(f"About {O}.")) == {}  # the item itself


def test_short_id_and_other_teams_events_and_seen_do_not_count():
    assert delegated([handover()], events("Delegated to cd34.")) == {}
    assert delegated([handover()], events(f"Look at {H}", team="product", action="comment")) == {}
    assert delegated([handover()], events(f"{H}", action="seen")) == {}


def test_record_of_another_team_does_not_hold():
    assert delegated([handover()], records={O: {"team": "backend"}}) == {}


def test_handover_with_ref_and_named_is_one_ref_entry():
    sent = {"app": [handover(refs=[O])]}
    assert delegated(sent["app"]) == {}
    assert sel.held_items(sent, {O: {"team": "app"}}, set()) == {
        O: [{"handover": H, "team": "backend", "state": "pending", "title": "Build the endpoint"}]}


def test_only_unfinished_recipients_are_named():
    found = delegated([handover(to=("backend", "product"), recipients={"backend": "done", "product": "pending"})])
    assert [(w["team"], w["state"]) for w in found[O]] == [("product", "pending")]


def test_waits_text_marks_delegated():
    assert waits_text([{"handover": H, "team": "backend", "state": "pending", "via": "delegated"},
                       {"handover": X, "team": "app", "state": "returned"}]) == \
        f"{H} (delegated, backend, pending), {X} (app, returned)"


# ---- 2.x loop, fake ho and claude

def setup(env, sent_items=None, evs=None, change=True):
    """O in app's inbox (acknowledged, newest activity); H from app to backend; backend's inbox empty."""
    env.set_hub({"list:app": {"items": [handover()] if sent_items is None else sent_items},
                 f"show:{O}": show(O, events() if evs is None else evs, title="Export"),
                 "inbox:app": {"action_required": [item(O, title="Export", my_state="acknowledged", last=NEW)]},
                 "inbox:backend": {"action_required": []}})
    lines = []
    d = Dispatcher(env.cfg(), out=lines.append)
    if change:
        tasks = env.root / "repos" / "app" / "openspec" / "changes" / "add-export" / "tasks.md"
        tasks.parent.mkdir(parents=True, exist_ok=True)
        tasks.write_text("- [ ] 1.1 export\n", encoding="utf-8")
        d.state.ensure(O, "app").update(phase="apply", change="add-export", title="Export")
        d.state.save()
    return d, lines


def update_hub(env, fn):
    data = json.loads(env.ho_data.read_text())
    fn(data)
    env.ho_data.write_text(json.dumps(data))


def log_events(env, kind):
    path = env.root / "run" / "runs.jsonl"
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    return [e for e in map(json.loads, lines) if e["event"] == kind]


def show_calls(env, hid):
    return [c for c in env.ho_calls() if c["args"][:2] == ["show", hid]]


def test_ref_hold_still_holds(env):
    d, lines = setup(env, sent_items=[handover(refs=[O])], evs=[])
    for _ in range(2):
        assert d.loop(once=True) == 0
    assert env.claude_calls() == []
    assert d.state.get(O)["waiting_for"] == [{"handover": H, "team": "backend", "state": "pending"}]
    assert any(x.endswith(f"waits for {H} (backend, pending); not selected until it is finished") for x in lines)


def test_named_delegation_holds_without_stall_until_closed(env):
    d, lines = setup(env)
    for _ in range(3):
        before = len(show_calls(env, O))
        assert d.loop(once=True) == 0
        assert len(show_calls(env, O)) - before == 1  # one `ho show` of the item per iteration (D4)
    assert env.claude_calls() == []
    rec = d.state.get(O)
    assert rec["waiting_for"] == [{"handover": H, "team": "backend", "state": "pending", "via": "delegated"}]
    assert rec["no_progress"] == 0 and not rec["flags"]["stalled"] and not rec["flags"]["escalated"]
    assert [c for c in env.ho_calls() if c["args"][0] == "new"] == []
    [start] = [x for x in lines if "waits for" in x]
    assert start.endswith(f"{O} (app) waits for {H} (delegated, backend, pending); not selected until it is finished")
    [event] = log_events(env, "waiting_for_handover")
    assert event["waits"] == rec["waiting_for"]

    update_hub(env, lambda data: data["list:app"]["items"][0].update(status="closed"))
    held = d.update_holds(d.scan_sent())
    assert held == {} and "waiting_for" not in d.state.get(O)
    assert lines[-1].endswith(f"{O} (app): {H} finished; selectable again")
    assert [(c.kind, c.handover) for c in d.plan(held)] == [("work", O)]


def test_named_delegation_done_releases(env):
    d, lines = setup(env)
    d.loop(once=True)
    update_hub(env, lambda data: data["list:app"]["items"][0].update(recipients={"backend": "done"}))
    assert d.update_holds(d.scan_sent()) == {}
    assert [c.handover for c in d.plan()] == [O]


def test_failed_show_keeps_the_delegated_hold(env):
    d, lines = setup(env)
    d.loop(once=True)
    update_hub(env, lambda data: data.update({f"show:{O}": {"exit": 1, "error": {"code": "usage",
                                                                                  "message": "broken"}}}))
    held = d.update_holds(d.scan_sent())
    assert held == {O: d.state.get(O)["waiting_for"]} and d.plan(held) == []
    assert log_events(env, "wait_ended") == []


def test_failed_list_keeps_the_delegated_hold(env):
    d, lines = setup(env)
    d.loop(once=True)
    update_hub(env, lambda data: data.update({"list:app": {"exit": 1, "error": {"code": "usage",
                                                                                 "message": "broken"}}}))
    held = d.update_holds(d.scan_sent())
    assert held == {O: d.state.get(O)["waiting_for"]} and d.plan(held) == []


def test_item_without_a_record_gets_one(env):
    d, lines = setup(env, change=False)
    d.update_holds(d.scan_sent())
    assert d.state.get(O)["team"] == "app" and d.state.get(O)["waiting_for"][0]["via"] == "delegated"


def no_progress_sessions(env, n):
    env.set_claude([{"steps": [START], "result": {"result": "Nothing to do."}} for _ in range(n)])


def test_ids_that_do_not_hold_leave_the_item_selectable(env):
    for sent_items in ([handover(status="closed")], [handover(hid=X)], []):
        d, lines = setup(env, sent_items=sent_items)
        assert d.plan(d.update_holds(d.scan_sent()))[0].handover == O
        assert "waiting_for" not in d.state.get(O)


def test_acknowledged_without_delegation_stalls_as_before(env):
    d, lines = setup(env, sent_items=[], evs=events("Acknowledged."))
    no_progress_sessions(env, 3)
    for _ in range(3):
        d.loop(once=True)
    rec = d.state.get(O)
    assert len(env.claude_calls()) == 2 and rec["flags"]["stalled"]
    assert not [x for x in lines if "waits for" in x]


def test_dry_run_and_status_show_the_delegated_wait(env, capsys):
    d, _ = setup(env)
    d.loop(once=True)
    capsys.readouterr()
    assert main(["--config", str(env.config_path), "dry-run"]) == 0
    out = capsys.readouterr().out
    line = f"Held (waits for a handover's result): {O} (app) waits for {H} (delegated, backend, pending)"
    assert line in out
    assert main(["--config", str(env.config_path), "status"]) == 0
    assert line in capsys.readouterr().out


def test_forecast_releases_a_delegated_hold():
    from radark import forecast
    held = {O: [{"handover": H, "team": "backend", "state": "pending", "via": "delegated"}]}
    forecast.release(held, H, "backend")
    assert held == {}


# ---- 3.1 prompts

def test_apply_and_act_prompts_ask_for_the_reference():
    def cand(phase, **kw):
        return sel.Candidate(**{**dict(kind="work", team="app", handover=O, title="T", phase=phase, recency="",
                                       team_index=0), **kw})
    note = prompts.delegate_note(O)
    assert f"`--ref {O}`" in note and "name the new handover's ID" in note
    for c in (cand("apply", change="x"), cand("apply", change="x", return_comment="Fix."),
              cand("act", team="product")):
        assert note in prompts.phase_prompt(c), c.phase
    for c in (cand("propose"), cand("review", kind="review"), cand("archive", kind="archive", change="x")):
        assert "--ref" not in prompts.phase_prompt(c), c.phase
