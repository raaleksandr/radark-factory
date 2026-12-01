"""Read-only views on an item without a record, and an unexpected error that is never silent (change
read-only-views-item-without-record, HO-20261201-o356)."""
import json
import os
import subprocess
import sys
from pathlib import Path

import radark.__main__ as main_mod
from radark.__main__ import Dispatcher, main
from radark.tests.conftest import item, show
from radark.tests.test_goal import goal_file

O = "HO-20261201-ab12"  # product's item, acknowledged; its work is delegated to H
H = "HO-20261201-cd34"  # product's delegation to app
X = "HO-20261130-cd34"  # app's item, paused by the goal file
Y = "HO-20261201-gh78"  # backend, the goal's item
OLD, ACK, NEW = "2026-12-01T09:00:00.000Z", "2026-12-01T10:00:00.000Z", "2026-12-01T11:00:00.000Z"
HELD = f"Held (waits for a handover's result): {O} (product) waits for {H} (delegated, app, pending)"
ROOT = Path(__file__).resolve().parents[2]


def delegation():
    return {"id": H, "title": "Build the endpoint", "from": "product", "to": ["app"], "expects": "done",
            "status": "open", "refs": [], "tags": [], "recipients": {"app": "pending"}, "created": OLD,
            "last_activity": OLD}


def hub(env, paused=False):
    """O in product's inbox (acknowledged, naming H); H from product to app, pending, without a reference;
    with `paused`, X new work for app and Y for backend."""
    data = {"list:product": {"items": [delegation()]},
            f"show:{O}": show(O, [(ACK, "product", "ack", f"Acknowledged; the work is delegated to {H}.")],
                              title="Export"),
            "inbox:product": {"action_required": [item(O, title="Export", sender="owner", my_state="acknowledged",
                                                       last=NEW)]},
            "inbox:app": {"action_required": []}, "inbox:backend": {"action_required": []}}
    if paused:
        for hid, team, last in ((X, "app", NEW), (Y, "backend", OLD)):
            data[f"inbox:{team}"]["action_required"].append(item(hid, title=f"Task {hid[-4:]}", last=last))
            data[f"show:{hid}"] = {**show(hid, created=last, title=f"Task {hid[-4:]}"), "from": "product",
                                   "to": [team]}
    env.set_hub(data)


def state_file(env):
    return env.root / "run" / "state.json"


# ---- 3.1 fresh run directory

def test_dry_run_on_a_fresh_run_directory(env, capsys):
    hub(env)
    for argv in (["dry-run"], ["run", "--dry-run"]):
        assert main(["--config", str(env.config_path), *argv]) == 0
        captured = capsys.readouterr()
        assert HELD in captured.out and "internal error" not in captured.err
        assert not state_file(env).exists()
    assert env.claude_calls() == []


def test_item_team_reads_only_the_fetched_data(env):
    hub(env, paused=True)
    d = Dispatcher(env.cfg())
    assert d.item_team(O) is None  # nothing fetched yet: unknown, no hub call
    calls = len(env.ho_calls())
    d.holds(d.scan_sent())
    d.plan(dry=True)  # `snapshot` consumes the fetch; the team stays known
    assert len(env.ho_calls()) > calls
    calls = len(env.ho_calls())
    assert (d.item_team(O), d.item_team(X), d.item_team("HO-20261201-zz99")) == ("product", "app", None)
    assert len(env.ho_calls()) == calls and d.state.records == {}


def test_item_team_falls_back_to_a_configured_recipient(env):
    d = Dispatcher(env.cfg())
    d._seen = ({"app": {"action_required": []}}, {X: {"id": X, "to": ["owner", "backend"]}})
    assert d.item_team(X) == "backend"
    d.state.ensure(X, "app")
    assert d.item_team(X) == "app"


# ---- 3.2 goal run, paused item without a record

def test_goal_dry_run_names_the_team_of_a_paused_item_without_a_record(env, capsys):
    hub(env, paused=True)
    path = goal_file(env, f"Finish {Y}.\n- Paused: {X}\n")
    assert main(["--config", str(env.config_path), "run", "--dry-run", "--goal", str(path)]) == 0
    out = capsys.readouterr().out
    paused = out.split("Paused by goal:")[1].splitlines()[1]
    assert X in paused and paused.split()[0] == "app" and "?" not in paused.split()[0]
    assert HELD in out and not state_file(env).exists()


# ---- 3.3 plan and status

def test_plan_leaves_held_and_paused_items_out(env, capsys):
    hub(env, paused=True)
    path = goal_file(env, f"Finish {Y}.\n- Paused: {X}\n")
    assert main(["--config", str(env.config_path), "plan", "--goal", str(path)]) == 0
    out = capsys.readouterr().out
    steps = [x for x in out.splitlines() if x.lstrip()[:2].rstrip(".").isdigit()]
    assert steps and not any(O in x or X in x for x in steps)
    assert not state_file(env).exists()


def test_status_with_odd_records(env, capsys):
    path = state_file(env)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"handovers": {
        O: {"waiting_for": [{"handover": H, "team": "app", "state": "pending", "via": "delegated"}]},  # no team
        X: {"team": "app", "waiting_for": ["not a dict"]},
        Y: {"team": "backend", "waiting_for": {"handover": H}},
        "HO-20261201-zz99": {"waiting_for_sender": {"team": "product"}}}}), encoding="utf-8")
    assert main(["--config", str(env.config_path), "status"]) == 0
    captured = capsys.readouterr()
    assert "internal error" not in captured.err and "Traceback" not in captured.err


# ---- 3.4 an unexpected error is never silent

def boom(d):
    raise AttributeError("'NoneType' object has no attribute 'get'")


def test_unexpected_error_is_reported(env, capsys, monkeypatch):
    hub(env)
    monkeypatch.setattr(main_mod, "dry_run", boom)
    assert main(["--config", str(env.config_path), "dry-run"]) == 1
    err = capsys.readouterr().err
    assert "radark: internal error in dry-run: AttributeError: 'NoneType' object has no attribute 'get'" in err
    assert "Traceback (most recent call last)" in err and "in boom" in err


def test_unexpected_error_through_the_entry_point(env):
    hub(env)
    code = ("import sys, radark.__main__ as m\n"
            "def boom(d): raise AttributeError(\"'NoneType' object has no attribute 'get'\")\n"
            "m.dry_run = boom\n"
            f"sys.exit(m.main(['--config', {str(env.config_path)!r}, 'dry-run']))\n")
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, errors="replace", cwd=env.root,
                       env={**os.environ, "PYTHONPATH": str(ROOT)})
    assert r.returncode == 1
    assert "radark: internal error in dry-run: AttributeError:" in r.stderr
    assert "Traceback (most recent call last)" in r.stderr


def test_handled_errors_keep_their_codes(env, capsys):
    env.config_path.write_text("this is = not [valid toml\n", encoding="utf-8")
    assert main(["--config", str(env.config_path), "dry-run"]) == 2
    err = capsys.readouterr().err
    assert "Configuration error:" in err and "internal error" not in err
