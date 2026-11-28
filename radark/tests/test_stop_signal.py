"""A stop signal (STOP / WRAP_UP) is used up once obeyed; one present at start is named and left in place
(openspec change stop-signal-used-up-once-obeyed)."""

import datetime as dt
import json
import os
import time
from pathlib import Path

import radark.__main__ as hm
from radark.__main__ import Dispatcher, main
from radark.tests.conftest import START, item, show
from radark.tests.test_parallel import DONE, f, parallel, two_teams

A = "HO-20261127-aaaa"


def run_dir(env) -> Path:
    return env.root / "run"


def log_events(env, kind=None):
    path = run_dir(env) / "runs.jsonl"
    events = [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []
    return [e for e in events if kind is None or e["event"] == kind]


def cli(env, *args):
    return main(["--config", str(env.config_path), *args])


def with_task(env):
    env.set_hub({"inbox:app": {"action_required": [item(A)]}, f"show:{A}": show(A)})


def touch_stop(env):
    return {"touch": str(run_dir(env) / "STOP")}


def sessions(env):
    return [c for c in env.claude_calls() if c["argv"] != ["--version"]]


AT = dt.datetime(2026, 11, 27, 22, 9).timestamp()


def left_stop(env, at=AT):
    run_dir(env).mkdir(exist_ok=True)
    (run_dir(env) / "STOP").write_text("")
    os.utime(run_dir(env) / "STOP", (at, at))


def left_wrap_up(env, at=AT):
    run_dir(env).mkdir(exist_ok=True)
    requested = dt.datetime.fromtimestamp(at, dt.timezone.utc).isoformat(timespec="seconds")
    (run_dir(env) / "WRAP_UP").write_text(json.dumps({"requested": requested, "within_minutes": None}))


def live_lock(env):
    run_dir(env).mkdir(exist_ok=True)
    (run_dir(env) / "lock").write_text(str(os.getpid()))


# ---- STOP used up once obeyed (tasks 3.1-3.4)

def test_stop_during_a_serial_run_is_removed_and_the_next_run_works(env, capsys):
    with_task(env)
    env.set_claude([{"steps": [START, touch_stop(env)], "result": DONE}, {"steps": [START], "result": DONE}])
    assert cli(env, "run") == 0
    assert "STOP file found; removed it, exiting." in capsys.readouterr().out
    assert not (run_dir(env) / "STOP").exists()
    assert [e.get("consumed") for e in log_events(env, "stop")] == [True]
    assert len(sessions(env)) == 1
    assert cli(env, "run", "--once") == 0
    assert len(sessions(env)) == 2 and not log_events(env, "stop_signal_left")


def test_stop_with_two_sessions_stays_until_the_last_one_ends(env):
    parallel(env)
    two_teams(env)
    seen = []
    env.set_claude({"app": [{"steps": [START, {"wait_for": f(env, "backend.started")}, touch_stop(env),
                                       {"touch": f(env, "app.stopped")}], "result": DONE}],
                    "backend": [{"steps": [START, {"touch": f(env, "backend.started")},
                                           {"wait_for": f(env, "app.stopped")}, {"sleep": 1}], "result": DONE}]})
    d = Dispatcher(env.cfg(), out=lambda *a: None)
    real_reap = d.reap

    def reap():  # the file is still there while a session runs
        if d.workers and (run_dir(env) / "STOP").exists():
            seen.append(True)
        return real_reap()
    d.reap = reap
    assert d.loop() == 0
    assert seen and not (run_dir(env) / "STOP").exists()
    assert len([e for e in log_events(env, "session_end")]) == 2
    assert [e.get("consumed") for e in log_events(env, "stop")] == [True]


def test_stop_that_cannot_be_removed_is_a_problem_line(env, monkeypatch):
    run_dir(env).mkdir(exist_ok=True)
    env.set_hub({})
    (run_dir(env) / "STOP").write_text("")
    real = Path.unlink

    def unlink(self, *a, **kw):
        if self.name == "STOP":
            raise OSError("access denied")
        return real(self, *a, **kw)
    monkeypatch.setattr(Path, "unlink", unlink)
    lines = []
    assert Dispatcher(env.cfg(), out=lines.append).loop() == 0
    assert any("! could not remove STOP: access denied" in x for x in lines)
    assert "STOP file found; exiting." in lines
    assert [e.get("consumed") for e in log_events(env, "stop")] == [False]
    assert (run_dir(env) / "STOP").exists()


def test_wrap_up_removed_after_the_wrap_up(env):
    env.set_hub({})
    left_wrap_up(env, time.time())
    assert Dispatcher(env.cfg(), out=lambda *a: None).loop() == 0
    assert log_events(env, "owner_wrap_up_done") and not (run_dir(env) / "WRAP_UP").exists()


# ---- a signal present at start (task 3.6)

def test_left_over_stop_at_start_is_named_and_left(env, capsys):
    with_task(env)
    left_stop(env)
    assert cli(env, "run") == 0
    out = capsys.readouterr().out
    path = run_dir(env) / "STOP"
    assert (f"STOP from 2026-11-27 22:09 found - left from an earlier run? Not starting; the file stays. "
            f"Delete {path} to run.") in out
    assert sessions(env) == [] and path.exists()
    (left,) = log_events(env, "stop_signal_left")
    assert left["files"] == [{"name": "STOP", "time": "2026-11-27T22:09"}]
    assert not log_events(env, "stop")
    path.unlink()  # cleared by deleting the file
    env.set_claude([{"steps": [START], "result": DONE}])
    assert cli(env, "run", "--once") == 0 and len(sessions(env)) == 1


def test_left_over_wrap_up_at_start_of_run_once(env, capsys):
    with_task(env)
    left_wrap_up(env)
    assert cli(env, "run", "--once") == 0
    out = capsys.readouterr().out
    assert "WRAP_UP from 2026-11-27 22:09 found - left from an earlier run? Not starting; the file stays." in out
    assert sessions(env) == [] and (run_dir(env) / "WRAP_UP").exists()


def test_both_signals_at_start_stop_first(env, capsys):
    with_task(env)
    left_stop(env)
    left_wrap_up(env)
    assert cli(env, "once") == 0
    lines = [x for x in capsys.readouterr().out.splitlines() if "left from an earlier run?" in x]
    assert [x.split()[0] for x in lines] == ["STOP", "WRAP_UP"]
    assert [x["name"] for x in log_events(env, "stop_signal_left")[0]["files"]] == ["STOP", "WRAP_UP"]


def test_left_over_stop_at_start_of_a_goal_run(env, capsys):
    with_task(env)
    left_stop(env)
    goal = env.root / "goal.md"
    goal.write_text("Finish it.", encoding="utf-8")
    assert cli(env, "run", "--goal", str(goal), "--no-wait") == 0
    assert "Not starting; the file stays." in capsys.readouterr().out
    assert sessions(env) == [] and not log_events(env, "goal_start") and not log_events(env, "goal_result")


# ---- dry-run and status (tasks 3.7, 3.8)

def test_dry_run_names_the_signal_and_changes_nothing(env, capsys):
    with_task(env)
    left_stop(env)
    before = sorted(p.name for p in run_dir(env).iterdir())
    assert cli(env, "dry-run") == 0
    out = capsys.readouterr().out
    assert "STOP from 2026-11-27 22:09 found - left from an earlier run? Would not start: the file stays." in out
    assert "Would start: app" in out
    assert (run_dir(env) / "STOP").exists() and not log_events(env, "stop_signal_left")
    assert sorted(p.name for p in run_dir(env).iterdir()) == before


def test_status_names_a_left_over_signal(env, capsys):
    left_stop(env)
    left_wrap_up(env)
    assert cli(env, "status") == 0
    out = capsys.readouterr().out
    assert ("A STOP file from 2026-11-27 22:09 exists but no run is running; the next run will not start until you "
            "delete it.") in out
    assert "A WRAP_UP file from 2026-11-27 22:09 exists but no run is running" in out


def test_status_with_a_pending_stop(env, capsys):
    live_lock(env)
    left_stop(env)
    assert cli(env, "status") == 0
    assert ("STOP requested at 22:09: no new step starts; the run ends after the running sessions."
            in capsys.readouterr().out)


def test_left_signals_helper(tmp_path):
    assert hm.left_signals(tmp_path) == []
    (tmp_path / "WRAP_UP").write_text("by hand")
    (tmp_path / "STOP").write_text("")
    assert [n for n, _ in hm.left_signals(tmp_path)] == ["STOP", "WRAP_UP"]
    line = hm.left_signal_line(tmp_path, "STOP", AT, "Not starting;")
    assert line.isascii() and line.startswith("STOP from 2026-11-27 22:09 found")
