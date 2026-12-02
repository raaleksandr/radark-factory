"""Fake `claude`: plays the next scenario from FAKE_CLAUDE_SCENARIOS (a JSON list) and runs the real
hooks named in the --settings file, so hook scripts and runner are tested together.

Scenario: {"steps": [{"hook": "SessionStart"} | {"hook": "PreToolUse", "input": {...}}
                     | {"hook": "PostToolUse", "input": {...}, "wait_for": path} (a long tool call that returns once
                       the test creates the file; its hook output is recorded as a `fake_hook` line)
                     | {"hook": "Stop", "input": {...}} | {"hook": "StopFailure", "input": {...}}
                     | {"emit": {...}} | {"text": "..."} | {"sleep": s} (a silent stream)
                     | {"usage": {window: [utilization, resets_at]}, "status": "allowed"} (a rate_limit_event)
                     | {"active": s, "every": i} (an assistant event every i seconds for s seconds)
                     | {"heartbeats": s, "every": i} (a tool_progress heartbeat every i seconds: a hung tool call)
                     | {"cmd": [argv...]} (run in the repository) | {"write": [relative path, text]}
                     | {"ho": [args...]} (the fake `ho` as this session's team, e.g. a `new` handover)
                     | {"touch": path} | {"wait_for": path, "within": s} (order two parallel sessions)
                     | {"wait_for_event": runs.jsonl path, "event": name, "team": team, "within": s}
                       (until the run log has a complete record of that event and team, at most 30 s)
                     | {"detach": pid file} (start a background process whose parent exits at once)],
           "result": {...} | null, "exit": 0}
FAKE_CLAUDE_SCENARIOS may also hold {team: [scenarios]}: each team (HARNESS_TEAM) plays its own list.
Any hook output (a Stop hook that blocks, PostToolUse context) is recorded in the stream as {"type": "fake_hook", ...}.
Each call (argv, cwd, selected env) is appended to FAKE_CLAUDE_SCENARIOS + ".calls".
`auth status --json` is answered first, from FAKE_CLAUDE_AUTH (claude-login-state D7): `in` (default), `out`,
`missing`, `garbage`, `sleep`; each such probe appends a line to FAKE_CLAUDE_SCENARIOS + ".auth" (not to ".calls")."""
import json
import re
import os
import subprocess
import sys
import time

argv = sys.argv[1:]
if argv[:2] == ["auth", "status"]:
    if os.environ.get("FAKE_CLAUDE_SCENARIOS"):
        with open(os.environ["FAKE_CLAUDE_SCENARIOS"] + ".auth", "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"argv": argv, "ANTHROPIC_API_KEY": os.environ.get("ANTHROPIC_API_KEY"),
                                 "ANTHROPIC_AUTH_TOKEN": os.environ.get("ANTHROPIC_AUTH_TOKEN")}) + "\n")
    mode = os.environ.get("FAKE_CLAUDE_AUTH", "in")
    if mode == "in":  # made-up account fields: they must never show up anywhere (design D6)
        print(json.dumps({"loggedIn": True, "authMethod": "claude.ai", "apiProvider": "firstParty",
                          "email": "someone@example.invalid", "orgName": "Example Org Zebra"}))
        sys.exit(0)
    if mode == "out":
        print(json.dumps({"loggedIn": False}))
        sys.exit(1)
    if mode == "missing":
        print("error: unknown command 'auth'", file=sys.stderr)
        sys.exit(1)
    if mode == "garbage":
        print("Logged in as someone@example.invalid")
        sys.exit(0)
    time.sleep(30)  # "sleep": longer than any lowered limit
    sys.exit(0)
base = os.environ["FAKE_CLAUDE_SCENARIOS"]
if argv == ["--version"]:
    print("9.9.9 (Fake Claude)")
    sys.exit(0)
with open(base + ".calls", "a", encoding="utf-8") as fh:
    fh.write(json.dumps({"argv": argv, "cwd": os.getcwd(),
                         "env": {k: os.environ.get(k) for k in ("ANTHROPIC_API_KEY", "HARNESS_TEAM", "HARNESS_HANDOVER",
                                                                "HARNESS_SESSION", "HARNESS_RUN_ID", "HO_TEAM", "TEMP", "TMP",
                                                                "TMPDIR", "HARNESS_TEMP", "HARNESS_SYSTEM_TEMP",
                                                                "HARNESS_REPO", "HARNESS_PARALLEL_SESSIONS", "HARNESS_READONLY",
                                                                "HARNESS_READONLY_MODE", "HARNESS_READONLY_ALLOW")}}) + "\n")
scenarios = json.load(open(base, encoding="utf-8"))
counter = base + ".n"
if isinstance(scenarios, dict):  # {team: [scenarios]}: each team plays its own list (parallel sessions)
    counter += "." + os.environ.get("HARNESS_TEAM", "")
    scenarios = scenarios.get(os.environ.get("HARNESS_TEAM", ""), [{}])
n = int(open(counter).read()) if os.path.exists(counter) else 0
open(counter, "w").write(str(n + 1))
scenario = scenarios[min(n, len(scenarios) - 1)]
settings = json.load(open(argv[argv.index("--settings") + 1], encoding="utf-8"))
session = argv[argv.index("--session-id") + 1] if "--session-id" in argv else argv[argv.index("--resume") + 1]


def out(event):
    sys.stdout.write(json.dumps(event) + "\n")
    sys.stdout.flush()


def rate_limit_event(windows, status="allowed"):
    """The shape Claude Code 2.1.302 writes; the first window is the top-level `rateLimitType`."""
    first = next(iter(windows))
    return {"type": "rate_limit_event", "rate_limit_info": {
        "status": status, "resetsAt": windows[first][1], "rateLimitType": first,
        "overageStatus": "rejected", "isUsingOverage": False,
        "unifiedWindows": {w: {"utilization": u, "resetsAt": t} for w, (u, t) in windows.items()}}}


def has_event(path, event, team):
    """True when the run log has a complete JSON line with this event and team; partial lines are ignored."""
    try:
        text = open(path, encoding="utf-8").read()
    except OSError:
        return False
    for line in text.split("\n")[:-1]:  # the last piece has no newline yet (or is empty)
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if isinstance(record, dict) and record.get("event") == event and record.get("team") == team:
            return True
    return False


def run_hook(name, payload):
    for group in settings["hooks"].get(name, []):
        matcher, tool = group.get("matcher"), payload.get("tool_name")
        if matcher and tool and not re.fullmatch(matcher, tool):  # as Claude Code: only the tool's own hooks run
            continue
        for h in group["hooks"]:
            p = subprocess.run([h["command"], *h["args"]], input=json.dumps(payload).encode(), capture_output=True)
            text = p.stdout.decode().strip()
            if text:
                out({"type": "fake_hook", "hook": name, "output": json.loads(text)})


out({"type": "system", "subtype": "init", "session_id": session})
for step in scenario.get("steps", []):
    if "hook" in step:
        if "wait_for" in step:  # a long tool call: the hook (e.g. PostToolUse) runs once the file exists, at most 30 s
            end = time.monotonic() + step.get("within", 30)
            while not os.path.exists(step["wait_for"]) and time.monotonic() < end:
                time.sleep(0.05)
        payload = {"session_id": session, "hook_event_name": step["hook"], **step.get("input", {})}
        run_hook(step["hook"], payload)
    elif "usage" in step:
        out(rate_limit_event(step["usage"], step.get("status", "allowed")))
    elif "emit" in step:
        out(step["emit"])
    elif "text" in step:
        out({"type": "assistant", "message": {"content": [{"type": "text", "text": step["text"]}]}})
    elif "sleep" in step:
        time.sleep(step["sleep"])
    elif "touch" in step:
        open(step["touch"], "w").close()
    elif "wait_for" in step:  # until the file exists (another session's `touch`), at most 30 s
        end = time.monotonic() + step.get("within", 30)
        while not os.path.exists(step["wait_for"]) and time.monotonic() < end:
            time.sleep(0.05)
    elif "wait_for_event" in step:  # until the run log records it (e.g. another session's end), at most 30 s
        end = time.monotonic() + step.get("within", 30)
        while not has_event(step["wait_for_event"], step["event"], step["team"]) and time.monotonic() < end:
            time.sleep(0.05)
    elif "detach" in step:  # a background process whose parent exits at once; its PID goes to the file
        code = (f"import subprocess, sys; p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'], "
                f"stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL); "
                f"open({step['detach']!r}, 'w').write(str(p.pid))")
        subprocess.run([sys.executable, "-c", code], capture_output=True, check=True)
    elif "ho" in step:
        subprocess.run([sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), "fake_ho.py"),
                        *step["ho"]], capture_output=True, check=True)
    elif "cmd" in step:
        subprocess.run(step["cmd"], capture_output=True, check=True)
    elif "write" in step:
        os.makedirs(os.path.dirname(os.path.abspath(step["write"][0])), exist_ok=True)
        with open(step["write"][0], "w", encoding="utf-8") as fh:
            fh.write(step["write"][1])
    elif "active" in step or "heartbeats" in step:
        end = time.monotonic() + step.get("active", step.get("heartbeats"))
        while time.monotonic() < end:
            if "active" in step:
                out({"type": "assistant", "message": {"content": [{"type": "text", "text": "still working"}]}})
            else:
                out({"type": "tool_progress", "tool_name": "Bash", "heartbeat": True, "elapsed_time_seconds": 30})
            time.sleep(step.get("every", 0.2))
if scenario.get("result", {}) is not None:
    out({"type": "result", "subtype": "success", "is_error": False, "session_id": session,
         "result": "", "permission_denials": [], **scenario.get("result", {})})
sys.exit(scenario.get("exit", 0))
