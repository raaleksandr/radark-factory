"""The guard hook for routine denials (change fewer-owner-waits, task 3.3): narrow forms are allowed, broad forms are
denied with a reason naming the allowed way, everything else is left to the permission mode."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

HOOKS = Path(__file__).resolve().parents[1] / "hooks"
sys.path.insert(0, str(HOOKS))
import guard  # noqa: E402  (a plain script module, imported like the hooks import hookcommon)


@pytest.fixture
def setup(tmp_path):
    repo = tmp_path / "repos" / "app"
    (repo / "src").mkdir(parents=True)
    (repo / "src" / "cache.py").write_text("x = 1\n")
    (repo / "README.md").write_text("hi\n")
    temp = tmp_path / "run" / "tmp" / "app"
    temp.mkdir(parents=True)
    system = tmp_path / "systemp"
    system.mkdir()
    env = {"HARNESS_REPO": str(repo), "HARNESS_TEMP": str(temp), "HARNESS_SYSTEM_TEMP": str(system),
           "HARNESS_RUN_DIR": str(tmp_path / "run"), "HARNESS_RUN_ID": "run-1", "HARNESS_SESSION": "sess-1",
           "HARNESS_TEAM": "app", "HARNESS_HANDOVER": "HO-20261016-ab12", "HARNESS_PHASE": "apply"}
    return {"repo": repo, "temp": temp, "system": system, "env": env, "run": tmp_path / "run"}


def shell(command, tool="Bash"):
    return {"tool_name": tool, "tool_input": {"command": command}}


def decide(s, data, table=None, root=None):
    data = {"cwd": str(s["repo"]), **data}
    return guard.decide(data, s["env"], table_fn=table, root=root)


def tree(*pairs):
    """A fake process table: (pid, ppid) pairs."""
    return lambda: {pid: {"ppid": ppid, "name": "x", "created": 0} for pid, ppid in pairs}


TABLE = tree((100, 1), (200, 100), (300, 200), (400, 1), (os.getpid(), 100))


# ---- discarding working-tree edits

@pytest.mark.parametrize("command", [
    "git restore -- src/cache.py",
    "git restore src/cache.py",
    "git restore --staged --worktree -- src/cache.py README.md",
    'git restore -- "src/cache.py"',
    "git checkout -- src/cache.py",
])
def test_named_file_discard_is_allowed(setup, command):
    decision, reason, rule = decide(setup, shell(command))
    assert (decision, rule) == ("allow", "discard")


@pytest.mark.parametrize("command", [
    "git checkout -- .",
    "git checkout .",
    "git restore .",
    "git restore -- src",
    "git restore ../x",
    "git restore '*.py'",
    "git restore -- :/src/cache.py",
    "git restore --source HEAD~1 src/cache.py",
    "git restore -s HEAD src/cache.py",
])
def test_broad_discard_is_denied_with_the_allowed_way(setup, command):
    decision, reason, rule = decide(setup, shell(command))
    assert (decision, rule) == ("deny", "discard")
    assert "git restore -- <file>" in reason and "re-write each file" in reason


def test_discard_outside_the_repository_by_absolute_path(setup):
    other = setup["repo"].parent / "backend"
    other.mkdir()
    (other / "api.py").write_text("")
    assert decide(setup, shell(f"git restore {other / 'api.py'}"))[0] == "deny"


@pytest.mark.parametrize("command", [
    "git push origin main",
    "git status",
    "git restore -- src/cache.py; git push",
    "git restore -- src/cache.py && git push",
    "git restore -p src/cache.py",
    "git restore -- src/missing.py",
    "git checkout main",
    "git reset --hard",
    "ls -la",
])
def test_other_commands_are_left_to_the_permission_mode(setup, command):
    assert decide(setup, shell(command)) is None


def test_broad_discard_inside_a_compound_command_is_denied(setup):
    assert decide(setup, shell("git status; git checkout -- ."))[:2] == ("deny", guard.DISCARD_REASON)


# ---- stopping processes

def test_own_process_by_id_is_allowed(setup):
    for command, tool in (("Stop-Process -Id 300", "PowerShell"), ("Stop-Process -Id 200,300 -Force", "PowerShell"),
                          ("taskkill /PID 300 /T /F", "Bash"), ("kill -9 300", "Bash"), ("kill 200 300", "Bash")):
        assert decide(setup, shell(command, tool), TABLE, root=100)[:1] == ("allow",), command


@pytest.mark.parametrize("command", [
    "Stop-Process -Name node",
    "taskkill /IM node.exe /F",
    "taskkill /PID 400 /F",
    "Stop-Process -Id 400",
    "Stop-Process -Id 100",
    f"Stop-Process -Id {os.getpid()}",
    "kill 999999",
    "pkill node",
    "killall node",
    "Stop-Process -Id $serverPid",
    "Get-Process node | Stop-Process -Force",
])
def test_foreign_or_named_process_is_denied_with_the_allowed_way(setup, command):
    decision, reason, rule = decide(setup, shell(command, "PowerShell"), TABLE, root=100)
    assert (decision, rule) == ("deny", "stop")
    assert "Stop-Process -Id <pid>" in reason and "task tool" in reason


def test_stop_without_a_process_table_is_denied(setup):
    def broken():
        raise OSError("no table")
    assert decide(setup, shell("Stop-Process -Id 300", "PowerShell"), broken, root=100)[0] == "deny"


def test_compound_stop_is_never_allowed(setup):
    assert decide(setup, shell("Stop-Process -Id 300; git push", "PowerShell"), TABLE, root=100) is None


def test_reused_parent_id_is_not_a_descendant():
    table = {100: {"ppid": 1, "name": "claude", "created": 50},
             200: {"ppid": 100, "name": "x", "created": 10}}  # created before its "parent": a reused ID
    assert guard.session_tree(table, root=100) == set()


def test_python_launcher_is_skipped_to_find_the_session_root():
    table = {10: {"ppid": 1, "name": "claude.exe", "created": 0},
             11: {"ppid": 10, "name": "python.exe", "created": 0},
             12: {"ppid": 11, "name": "python.exe", "created": 0}}
    assert guard.session_root(table, 11) == 10


def test_real_child_of_the_hooks_parent_is_allowed(setup):
    """The real hook script and the real process table: a process started by the hook's parent (this test) may be
    stopped by ID; the test process itself (the hook's parent) may not."""
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        out = run_hook(setup, shell(f"Stop-Process -Id {child.pid}", "PowerShell"))
        assert out["hookSpecificOutput"]["permissionDecision"] == "allow"
        out = run_hook(setup, shell(f"Stop-Process -Id {os.getpid()}", "PowerShell"))
        assert out["hookSpecificOutput"]["permissionDecision"] == "deny"
    finally:
        child.kill()
        child.wait()


# ---- temporary files

def test_write_to_system_temp_is_denied_with_the_session_temp_dir(setup):
    decision, reason, rule = decide(setup, {"tool_name": "Write",
                                            "tool_input": {"file_path": str(setup["system"] / "check.ps1")}})
    assert (decision, rule) == ("deny", "temp") and str(setup["temp"]) in reason


def test_powershell_writing_to_system_temp_is_denied(setup):
    command = f'Set-Content -Path "{setup["system"]}\\check.ps1" -Value "x"'
    decision, reason, rule = decide(setup, shell(command, "PowerShell"))
    assert (decision, rule) == ("deny", "temp") and str(setup["temp"]) in reason


def test_bash_writing_to_slash_tmp_is_denied(setup):
    assert decide(setup, shell("echo x > /tmp/check.sh"))[2] == "temp"


@pytest.mark.parametrize("target", ["temp", "repo"])
def test_writes_to_session_temp_or_repository_are_not_decided(setup, target):
    path = setup[target] / "check.ps1"
    assert decide(setup, {"tool_name": "Write", "tool_input": {"file_path": str(path)}}) is None
    assert decide(setup, {"tool_name": "Edit", "tool_input": {"file_path": str(path)}}) is None
    assert decide(setup, shell(f'Set-Content -Path "{path}" -Value x', "PowerShell")) is None


def test_session_temp_under_the_system_temp_is_not_decided(setup):
    nested = setup["system"] / "run" / "tmp" / "app"
    nested.mkdir(parents=True)
    setup["env"]["HARNESS_TEMP"] = str(nested)
    assert decide(setup, {"tool_name": "Write", "tool_input": {"file_path": str(nested / "a.txt")}}) is None
    assert decide(setup, shell(f"cat {nested / 'a.txt'}")) is None
    assert decide(setup, {"tool_name": "Write",
                          "tool_input": {"file_path": str(setup["system"] / "b.txt")}})[2] == "temp"


def test_other_tools_are_not_decided(setup):
    assert decide(setup, {"tool_name": "Read", "tool_input": {"file_path": str(setup["system"] / "x")}}) is None


# ---- the script

def run_hook(s, payload):
    env = {**{k: v for k, v in os.environ.items() if k in ("SYSTEMROOT", "PATH", "WINDIR", "COMSPEC")},
           **s["env"]}
    p = subprocess.run([sys.executable, str(HOOKS / "guard.py")], input=json.dumps({"cwd": str(s["repo"]),
                                                                                    **payload}).encode(),
                       capture_output=True, env=env, timeout=60)
    assert p.returncode == 0, p.stderr.decode()
    text = p.stdout.decode().strip()
    return json.loads(text) if text else None


def test_script_denies_with_reason_and_writes_a_marker(setup):
    out = run_hook(setup, shell("git checkout -- ."))
    assert out == {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                          "permissionDecisionReason": guard.DISCARD_REASON}}
    marker = json.loads((setup["run"] / "markers" / "run-1.jsonl").read_text(encoding="utf-8").splitlines()[0])
    assert (marker["event"], marker["decision"], marker["rule"]) == ("guard", "deny", "discard")


def test_script_prints_nothing_when_nothing_matches(setup):
    assert run_hook(setup, shell("git push origin main")) is None
    assert run_hook(setup, {"tool_name": "AskUserQuestion", "tool_input": {"questions": []}}) is None
    assert not (setup["run"] / "markers").exists()


def test_script_survives_unparsable_input(setup):
    p = subprocess.run([sys.executable, str(HOOKS / "guard.py")], input=b"not json", capture_output=True,
                       env={**os.environ, **setup["env"]}, timeout=60)
    assert p.returncode == 0 and p.stdout == b""


# ---- text that only mentions a temp path (change denial-with-allowed-way-retried-once, task 1.2)

def test_heredoc_body_mentioning_slash_tmp_is_not_decided(setup):
    note = setup["temp"] / "note.md"
    assert decide(setup, shell(f"cat > {note} <<'EOF'\nthe earlier write to /tmp was denied\nEOF")) is None
    assert decide(setup, shell(f"cat > {note} <<-EOF\n\tsee /tmp/x\n\tEOF")) is None
    assert decide(setup, shell(f'cat > {note} << "END"\n/tmp\nEND')) is None


def test_message_argument_mentioning_slash_tmp_is_not_decided(setup):
    assert decide(setup, shell('git commit -m "note: no /tmp scratch files"')) is None
    assert decide(setup, shell("git commit --message='no /tmp files'")) is None
    assert decide(setup, shell("ho comment HO-1 -m /tmp/x")) is None
    assert decide(setup, shell("git commit -m \"$(cat <<'EOF'\nfix: no /tmp files\nEOF\n)\"")) is None


def test_powershell_here_string_body_is_not_decided(setup):
    note = setup["temp"] / "note.md"
    assert decide(setup, shell(f"@'\nthe write to /tmp was denied\n'@ | Set-Content {note}", "PowerShell")) is None


@pytest.mark.parametrize("command", [
    "cat > /tmp/note.md <<'EOF'\nx\nEOF",
    "cat <<'EOF' > /tmp/note.md\nx\nEOF",
    "cat > x <<'EOF'\nx\nEOF\ncp x /tmp/y",
    "git commit -m \"fix\" && cp a /tmp/b",
    "@'\nx\n'@ | Set-Content /tmp/x",
    "echo \"/tmp\"",
])
def test_temp_path_outside_text_is_still_denied(setup, command):
    assert decide(setup, shell(command))[2] == "temp"


def test_script_marker_carries_tool_use_id_and_reason(setup):
    run_hook(setup, {**shell("echo x > /tmp/check.sh"), "tool_use_id": "toolu_1"})
    run_hook(setup, shell("git checkout -- ."))
    first, second = [json.loads(x) for x in
                     (setup["run"] / "markers" / "run-1.jsonl").read_text(encoding="utf-8").splitlines()]
    assert (first["tool_use_id"], first["tool"], first["input"]) == ("toolu_1", "Bash", "echo x > /tmp/check.sh")
    assert first["reason"] == guard.temp_reason(str(setup["temp"]))
    assert "tool_use_id" not in second and second["reason"] == guard.DISCARD_REASON


# ---- reviewer sessions: the reviewed repository is read-only (reviewer-team-kind R9, task 5.3)

@pytest.fixture
def review(tmp_path):
    qa = tmp_path / "repos" / "qa"
    qa.mkdir(parents=True)
    app = tmp_path / "repos" / "app"
    (app / "src").mkdir(parents=True)
    (app / "src" / "cache.py").write_text("x = 1\n")
    temp = tmp_path / "run" / "tmp" / "qa"
    temp.mkdir(parents=True)
    env = {"HARNESS_REPO": str(qa), "HARNESS_TEMP": str(temp), "HARNESS_SYSTEM_TEMP": str(tmp_path / "systemp"),
           "HARNESS_READONLY": str(app), "HARNESS_TEAM": "qa", "HARNESS_RUN_DIR": str(tmp_path / "run")}
    return {"qa": qa, "app": app, "temp": temp, "env": env}


def ro(s, data, cwd=None):
    return guard.decide({"cwd": str(cwd or s["qa"]), **data}, s["env"])


def edit(tool, path):
    key = "notebook_path" if tool == "NotebookEdit" else "file_path"
    return {"tool_name": tool, "tool_input": {key: str(path), "content": "x"}}


@pytest.mark.parametrize("tool", ["Write", "Edit", "NotebookEdit"])
def test_reviewer_edits_in_the_reviewed_repo_are_denied(review, tool):
    decision, reason, rule = ro(review, edit(tool, review["app"] / "src" / "cache.py"))
    assert (decision, rule) == ("deny", "readonly")
    assert "read-only" in reason and "git clone" in reason and str(review["temp"]) in reason
    assert ro(review, edit(tool, review["qa"] / "notes.md")) is None
    assert ro(review, edit(tool, review["temp"] / "x" / "f.py")) is None


@pytest.mark.parametrize("command", [
    "git commit -am fix",
    "git -C {app} commit -m x",
    "rm {app}/src/cache.py",
    "echo x > {app}/f",
    "sed -i s/1/2/ {app}/src/cache.py",
    "cd {app} && git reset --hard",
    "git -C {app} checkout -- src/cache.py",
    "python -m pytest {app}",
    "cat {app}/src/cache.py | tee {app}/copy.py",
    "git clone {app} {app}/inner",
])
def test_reviewer_writes_in_the_reviewed_repo_are_denied(review, command):
    cwd = review["app"] if "{app}" not in command else None
    decision, _, rule = ro(review, shell(command.format(app=review["app"])), cwd=cwd)
    assert (decision, rule) == ("deny", "readonly"), command


def test_reviewer_spellings_and_relative_paths(review):
    app = str(review["app"])
    for spelled in (app.replace("\\", "/"), app.replace("/", "\\")):
        assert ro(review, shell(f"rm -rf {spelled}/src"))[0] == "deny", spelled
    assert ro(review, shell("rm ../app/src/cache.py"))[0] == "deny"
    assert ro(review, shell("Set-Content ../app/src/cache.py 'y'", tool="PowerShell"))[0] == "deny"
    if os.name == "nt":
        assert ro(review, shell(f"rm {app.upper()}/src/cache.py"))[0] == "deny"
        msys = guard._msys(app)
        assert ro(review, shell(f"touch {msys}/x"))[0] == "deny"


@pytest.mark.parametrize("command", [
    "git -C {app} log --oneline -5",
    "git -C {app} show HEAD",
    "git -C {app} diff abc..def",
    "cat {app}/src/cache.py",
    "rg cache {app}",
    "git clone {app} {temp}/app",
    "cd {app}",
    "git -C {app} status --porcelain 2>&1",
    "Get-Content {app}/src/cache.py | Select-String x",
])
def test_reviewer_reads_are_not_denied(review, command):
    text = command.format(app=review["app"], temp=review["temp"])
    assert ro(review, shell(text, tool="PowerShell" if text.startswith("Get-") else "Bash")) is None, text
    assert ro(review, shell("git log -3"), cwd=review["app"]) is None


def test_no_readonly_env_changes_nothing(review):
    env = {k: v for k, v in review["env"].items() if k != "HARNESS_READONLY"}
    data = {"cwd": str(review["qa"]), **edit("Write", review["app"] / "src" / "cache.py")}
    assert guard.decide(data, env) is None
    assert guard.decide({"cwd": str(review["qa"]), **edit("NotebookEdit", review["app"] / "n.ipynb")}, env) is None
    assert guard.decide({"cwd": str(review["qa"]), **shell(f"git -C {review['app']} commit -m x")}, env) is None


# ---- product review of the readonly rule: effective cwd, clone-and-test, assignments, `git branch <name>`

def test_reviewer_cd_out_of_the_reviewed_repo_sets_the_cwd(review):
    """Claude Code keeps the shell cwd: after a `cd <app>` the reviewer's next line starts inside the repository."""
    clone = review["temp"] / "app-r2"
    clone.mkdir()
    assert ro(review, shell(f'cd "{clone}" && python -m pytest -q'), cwd=review["app"]) is None
    assert ro(review, shell(f'Set-Location "{clone}"; python -m pytest -q', tool="PowerShell"),
              cwd=review["app"]) is None
    assert ro(review, shell(f'sl "{clone}"; python -m pytest -q', tool="PowerShell"), cwd=review["app"]) is None
    assert ro(review, shell(f'pushd "{clone}" && python -m pytest -q && popd'), cwd=review["app"]) is None
    # without a cd the inherited cwd still counts
    assert ro(review, shell("python -m pytest -q"), cwd=review["app"])[0] == "deny"


def test_reviewer_cd_that_may_not_happen_keeps_the_old_cwd(review):
    missing = review["temp"] / "not-there"
    # `;` after a cd into a missing directory: the next command may run in the repository
    assert ro(review, shell(f'cd "{missing}"; rm -rf src'), cwd=review["app"])[0] == "deny"
    # in a pipeline or after `||` the cd may not apply to what follows
    assert ro(review, shell(f'cd "{review["temp"]}" | cat; rm -rf src'), cwd=review["app"])[0] == "deny"
    assert ro(review, shell(f'cd "{review["temp"]}" || rm -rf src'), cwd=review["app"])[0] == "deny"
    # `cd -` or a variable: unknown directory, the line names the repository
    assert ro(review, shell(f'cd {review["app"]} && cd - && rm -rf src'))[0] == "deny"
    assert ro(review, shell(f'Set-Location {review["app"]} | Out-Null; Remove-Item x', tool="PowerShell"))[0] == "deny"


def test_reviewer_clone_and_test_in_one_line(review):
    qa_temp, app = review["temp"], review["app"]
    line = f'cd "{qa_temp}" && git clone -q "{app}" app-clone && cd app-clone && python -m pytest -q'
    assert ro(review, shell(line)) is None
    assert ro(review, shell(line), cwd=app) is None
    # the clone's destination relative to a cwd inside the repository is inside it
    assert ro(review, shell(f'git clone -q "{app}" app-clone && cd app-clone && python -m pytest -q'),
              cwd=app)[0] == "deny"


def test_reviewer_write_after_cd_back_into_the_repo_is_denied(review):
    qa_temp, app = review["temp"], review["app"]
    assert ro(review, shell(f'cd "{qa_temp}" && python -m pytest -q && cd "{app}" && git commit -am x'))[0] == "deny"
    assert ro(review, shell(f'cd "{qa_temp}"; cd ../../../repos/app; touch x'))[0] == "deny"
    assert ro(review, shell(f'cd "{qa_temp}"; rm "{app}/src/cache.py"'))[0] == "deny"
    assert ro(review, shell(f'Set-Location "{qa_temp}"; Set-Location "{app}"; Remove-Item src/cache.py',
                            tool="PowerShell"))[0] == "deny"


def test_reviewer_powershell_assignment_is_read_only(review):
    app = review["app"]
    line = f'$r = "{app}"; git -C $r --no-pager log --oneline -5; git -C $r --no-pager diff HEAD~1'
    assert ro(review, shell(line, tool="PowerShell")) is None
    assert ro(review, shell(f"$r = '{app}'; $env:GIT_PAGER = 'cat'; git -C $r log -3", tool="PowerShell")) is None
    assert ro(review, shell(f'r="{app}"; git -C "$r" log -3')) is None
    # the variable names the repository: a write through it is denied
    assert ro(review, shell(f'$r = "{app}"; git -C $r commit -am x', tool="PowerShell"))[0] == "deny"
    assert ro(review, shell(f'$r = "{app}"; Remove-Item "$r/src/cache.py"', tool="PowerShell"))[0] == "deny"
    assert ro(review, shell(f'r={app}; rm -rf ${{r}}/src'))[0] == "deny"
    # an unresolved target on a line that names the repository is denied
    assert ro(review, shell(f'$r = Get-Item "{app}"; Remove-Item $r', tool="PowerShell"))[0] == "deny"
    assert ro(review, shell(f'git -C {app} log -1; rm -rf $(echo {app})/src'))[0] == "deny"


@pytest.mark.parametrize("args, readonly", [
    ("", True), ("-a", True), ("-r", True), ("-vv", True), ("--show-current", True), ("--list 'feat*'", True),
    ("--contains HEAD", True), ("--merged main", True), ("--format %(refname) --sort -committerdate", True),
    ("feature", False), ("feature HEAD~1", False), ("-a feature", False), ("-f feature", False), ("-d old", False),
    ("--track feature origin/main", False),
])
def test_reviewer_git_branch(review, args, readonly):
    found = ro(review, shell(f"git -C {review['app']} branch {args}".rstrip()))
    assert (found is None) == readonly, (args, found)


def test_readonly_reason_names_the_temp_path_once(review):
    reason = guard.readonly_reason(str(review["temp"]))
    assert f"`git clone <repository> {review['temp']}/<name>`" in reason
    assert "``" not in reason and reason.count("`") % 2 == 0
    assert "separate commands" in reason
    assert "<session temp directory>" in guard.readonly_reason(None)


# ---- read-only mode per reviewer (reviewer-readonly-mode M2-M5, tasks 5.2, 5.3)

LEDGER = "python tools/ledger.py --check"


def checks(review, allow=(LEDGER,)):
    return {**review["env"], "HARNESS_READONLY_MODE": "checks", "HARNESS_READONLY_ALLOW": json.dumps(list(allow))}


def ro_env(review, env, command, tool="Bash", cwd=None):
    return guard.decide({"cwd": str(cwd or review["app"]), **shell(command, tool=tool)}, env)


@pytest.mark.parametrize("mode", [None, "strict"])
def test_strict_reviewer_cannot_run_a_check_in_place(review, mode):
    env = dict(review["env"], **({"HARNESS_READONLY_MODE": mode} if mode else {}))
    decision, reason, rule = ro_env(review, env, LEDGER)
    assert (decision, rule) == ("deny", "readonly")
    assert reason == guard.readonly_reason(str(review["temp"]))  # the v0.11.0 reason
    assert "allowed for this reviewer" not in reason


@pytest.mark.parametrize("command, tool", [
    ("git status --porcelain | wc -l", "Bash"),
    ("git diff --name-only HEAD~1 | grep spec; git status --porcelain | wc -l", "Bash"),
    ("git status --porcelain | Measure-Object -Line", "PowerShell"),
    ("git status --porcelain 2>/dev/null || true", "Bash"),
])
def test_strict_reviewer_read_only_pipelines_pass(review, command, tool):  # design M7: per-segment judgement
    assert ro_env(review, review["env"], command, tool=tool) is None, command


@pytest.mark.parametrize("command", [
    LEDGER,
    LEDGER + " --verbose",
    "python.exe tools/ledger.py --check",
    "C:/Python312/python.exe tools/ledger.py --check",
    r"/usr/bin/python tools\ledger.py --check",
    "python ./tools/ledger.py --check",
    LEDGER + " | head -20",
    LEDGER + " 2>&1 | head -20",
    "X=1 " + LEDGER,
])
def test_checks_reviewer_runs_an_allowed_command_in_place(review, command):
    assert ro_env(review, checks(review), command) is None, command
    assert ro_env(review, checks(review), f'cd "{review["app"]}" && {command}', cwd=review["qa"]) is None, command
    assert ro_env(review, checks(review), f"git -C {review['app']} log -1; {command}", cwd=review["app"]) is None


@pytest.mark.parametrize("command", [
    "python tools/ledger.py --checkall",
    "python tools/ledger.py",
    "python tools/other.py --check",
    "python3x tools/ledger.py --check",
    "Python tools/Ledger.py --check",
])
def test_checks_reviewer_near_misses_are_denied(review, command):
    decision, reason, rule = ro_env(review, checks(review), command)
    assert (decision, rule) == ("deny", "readonly"), command
    assert "one of the commands allowed for this reviewer: `python tools/ledger.py --check`" in reason


@pytest.mark.parametrize("command", [
    "git commit -am x",
    LEDGER + " > out.txt",
    LEDGER + " | tee x",
    LEDGER + " | Out-File x",
    LEDGER + "; rm -rf src",
    "git ls-files | xargs rm",
    "make drift-summary",
    LEDGER + " $(cat flags)",
])
def test_checks_reviewer_writes_stay_denied(review, command):
    assert ro_env(review, checks(review), command)[0] == "deny", command


def test_checks_reviewer_xargs_and_edits(review):
    assert ro_env(review, checks(review), "git ls-files | xargs " + LEDGER) is None
    data = {"cwd": str(review["qa"]), **edit("Write", review["app"] / "src" / "cache.py")}
    decision, _, rule = guard.decide(data, checks(review))
    assert (decision, rule) == ("deny", "readonly")


@pytest.mark.parametrize("mode, allow", [
    ("checks", "not json"), ("checks", '{"a": 1}'), ("checks", "[]"), ("checks", '[3]'), ("checks", '[""]'),
    ("checks", None), ("lenient", json.dumps([LEDGER])), ("", json.dumps([LEDGER])),
])
def test_unreadable_mode_or_allow_list_is_strict(review, mode, allow):
    env = {**review["env"], "HARNESS_READONLY_MODE": mode}
    if allow is not None:
        env["HARNESS_READONLY_ALLOW"] = allow
    decision, reason, _ = ro_env(review, env, LEDGER)
    assert decision == "deny" and reason == guard.readonly_reason(str(review["temp"]))


def test_reason_lists_long_allow_lists_cut(review):
    many = [f"make target-{i:03d}" for i in range(40)]
    _, reason, _ = ro_env(review, checks(review, many), "make other")
    listed = reason.split("allowed for this reviewer: ", 1)[1].split("; to run a check", 1)[0]
    assert len(listed) <= guard.REASON_ALLOW_MAX + 1 and listed.endswith("…")
    assert ro_env(review, checks(review, many), "make target-039 -n") is None


# ---- live line shapes of a strict reviewer (reviewer-readonly-mode M8-M10, product return of HO-20261202-liws)

TWO_B = ('git show a1 b2 c3 --format="== %h" -- \':/*.test.ts\' \':/*.spec.ts\' | grep -E "^-|^==" '
         '| grep -v "^---"')


def shapes(review, clone):
    qa, app = review["qa"], review["app"]
    return {
        "1": (f'cd {clone} && grep -n "x" tests/e2e/package.json; ls ..', qa),
        "2a": ('git show HEAD:docs/x.md | grep -n "y" | head -20', app),
        "2b": (TWO_B, app),
        "3": (f'grep -h -i "x" {qa}/verdicts/*.md; git log --format="%h %s" A..HEAD -- f.json | cut -c1-80; '
              'git show HEAD:p/f', app),
        "4": (f'mkdir -p {clone}/node_modules && cp -rL {app}/node_modules/typescript {clone}/node_modules/', app),
    }


@pytest.mark.parametrize("key", ["1", "2a", "2b", "3", "4"])
def test_strict_reviewer_live_line_shapes_pass(review, key):
    clone = review["temp"] / "r1"
    (clone / "tests" / "e2e").mkdir(parents=True)
    command, cwd = shapes(review, clone)[key]
    assert ro(review, shell(command), cwd=cwd) is None, command


def real_layout(tmp_path):
    """The layout of a live run: the session temp `<run>/tmp/<team>`, the clone `<session temp>/qa/r1` with its own
    `.git` whose `origin` is the reviewed repository."""
    app = tmp_path / "work" / "app"
    (app / "docs").mkdir(parents=True)
    (app / "node_modules" / "typescript").mkdir(parents=True)
    (app / ".git").mkdir()
    qa = tmp_path / "work" / "qa"
    (qa / "verdicts").mkdir(parents=True)
    run = tmp_path / "pipelines" / "p" / ".radark"
    temp = run / "tmp" / "qa"
    clone = temp / "qa" / "r1"
    (clone / "tests" / "e2e").mkdir(parents=True)
    (clone / ".git").mkdir()
    (clone / ".git" / "config").write_text(f'[remote "origin"]\n\turl = {app}\n')
    env = {"HARNESS_REPO": str(qa), "HARNESS_TEMP": str(temp), "HARNESS_SYSTEM_TEMP": str(tmp_path / "systemp"),
           "HARNESS_READONLY": str(app), "HARNESS_TEAM": "qa", "HARNESS_RUN_DIR": str(run),
           "HARNESS_READONLY_MODE": "strict"}
    return {"qa": qa, "app": app, "temp": temp, "env": env}, clone


@pytest.mark.parametrize("key", ["1", "2a", "2b", "3", "4"])
@pytest.mark.parametrize("slashes", ["native", "forward"])
def test_strict_reviewer_live_line_shapes_pass_on_the_real_layout(tmp_path, key, slashes):
    review, clone = real_layout(tmp_path)
    command, cwd = shapes(review, clone)[key]
    if slashes == "forward":
        command = command.replace("\\", "/")
    assert ro(review, shell(command), cwd=cwd) is None, command


@pytest.mark.parametrize("pattern", ['"vitest|jest"', '"a;b"', '"a&&b"', "'x|y'", '"=>"', '"<script"'])
def test_separators_and_redirects_inside_quotes_are_text(tmp_path, pattern):
    """The cause of the live denials of shapes 1 and 2a (design M8): v0.11.0 split a line at a `|` / `;` / `&` inside
    quotes, and the cut segment, not readable, counted as touching the reviewed repository."""
    review, clone = real_layout(tmp_path)
    assert ro(review, shell(f"cd {clone} && grep -n {pattern} tests/e2e/package.json; ls .."), cwd=review["qa"]) is None
    assert ro(review, shell(f"git show HEAD:docs/x.md | grep -n {pattern} | head -20"), cwd=review["app"]) is None


@pytest.mark.parametrize("command, tool", [
    ('echo \\"; rm -rf src; echo \\"', "Bash"),            # escaped quotes: the separators are real
    ('git log -1 "unclosed; rm -rf src', "Bash"),          # unbalanced: split as before
    ('cd "{app}\\"; Remove-Item src -Recurse', "PowerShell"),  # PowerShell: a backslash escapes nothing
    ('grep "x" f > "out|x"', "Bash"),                      # an unquoted redirect stays a write
    ('git show "HEAD" "$(rm -rf src)"', "Bash"),           # a substitution inside double quotes
    ('Write-Output "x" | Out-File "a|b"', "PowerShell"),
])
def test_quotes_do_not_hide_a_write(review, command, tool):
    text = command.format(app=review["app"])
    assert ro(review, shell(text, tool=tool), cwd=review["app"])[0] == "deny", text


def test_copy_from_the_reviewed_repo_into_own_places(review):
    app, temp, qa = review["app"], review["temp"], review["qa"]
    (temp / "r1").mkdir()
    for line, tool in ((f"cp -r {app}/src {temp}/r1/", "Bash"),
                       (f"cp -a --parents src/cache.py {qa}/copy", "Bash"),
                       (f"cp -t {temp}/r1 src/cache.py", "Bash"),
                       (f"git ls-files | xargs cp --target-directory={temp}/r1", "Bash"),
                       (f"mkdir {temp}/a {qa}/b", "Bash"),
                       (f'Copy-Item -Recurse "{app}/src" -Destination "{temp}/r1"', "PowerShell"),
                       (f'Copy-Item src/cache.py "{temp}/r1/c.py"', "PowerShell"),
                       (f'cpi -Path src -Dest:"{temp}/r1" -Recurse', "PowerShell")):
        assert ro(review, shell(line, tool=tool), cwd=app) is None, line


@pytest.mark.parametrize("command, tool", [
    ("cp {temp}/x {app}/src/cache.py", "Bash"),
    ("cp src/cache.py copy.py", "Bash"),                  # relative destination in the reviewed repository
    ("cp -l {app}/src/cache.py {temp}/c.py", "Bash"),     # a hard link: a later write reaches the source
    ("cp -rs {app}/src {temp}/s", "Bash"),
    ("cp --link {app}/src/cache.py {temp}/c.py", "Bash"),
    ("cp -rt {app} {temp}/x", "Bash"),                    # the target in a cluster
    ("cp {app}/src/cache.py", "Bash"),
    ("mkdir -p {app}/new", "Bash"),
    ("mkdir new", "Bash"),
    ("cp {app}/src/cache.py {temp}/../../../repos/app/x", "Bash"),
    ("cp -r {app}/src /elsewhere/x", "Bash"),             # outside the reviewer's places
    ("cp -r {app}/src $DEST", "Bash"),
    ('Copy-Item "{temp}/x" -Destination "{app}/src"', "PowerShell"),
    ('Copy-Item src -ToSession $s -Destination "{temp}/x"', "PowerShell"),
    ("mv {app}/src {temp}/src", "Bash"),
])
def test_copy_that_writes_outside_own_places_is_denied(review, command, tool):
    text = command.format(app=review["app"], temp=review["temp"])
    assert ro(review, shell(text, tool=tool), cwd=review["app"])[0] == "deny", text


def test_copy_through_a_symlink_into_the_reviewed_repo_is_denied(review):
    link = review["temp"] / "link"
    try:
        os.symlink(review["app"], link, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks not available")
    assert ro(review, shell(f"cp {review['app']}/src/cache.py {link}/x.py"), cwd=review["app"])[0] == "deny"


# ---- redirect into the reviewer's own places from any directory (reviewer-redirect-own-places W1-W7, tasks 2.1-2.7)

VERDICT = "F={temp}/verdict.md; cat > \"$F\" <<'EOF2'\n# Verdict\nok > fine; rm -rf src\nEOF2"


@pytest.mark.parametrize("where", ["app", "qa"])
def test_heredoc_into_the_session_temp_from_any_cwd(review, where):
    line = VERDICT.format(temp=review["temp"])
    assert ro(review, shell(line), cwd=review[where]) is None, line


@pytest.mark.parametrize("slashes", ["native", "forward"])
def test_heredoc_into_the_session_temp_on_the_real_layout(tmp_path, slashes):
    review, _ = real_layout(tmp_path)
    line = VERDICT.format(temp=review["temp"])
    if slashes == "forward":
        line = line.replace("\\", "/")
    assert ro(review, shell(line), cwd=review["app"]) is None, line


@pytest.mark.parametrize("redirect", ["> {t}/diff.txt", ">> {t}/diff.txt", "2> {t}/err.txt", ">{t}/diff.txt",
                                      '> "{t}/diff.txt"', "&> {t}/all.txt", ">| {t}/diff.txt", "1>{t}/diff.txt"])
@pytest.mark.parametrize("where", ["app", "qa"])
def test_redirect_of_a_command_naming_the_reviewed_repo(review, redirect, where):
    t = review["temp"]
    line = f"git -C {review['app']} show a1 -- src/cache.py {redirect.format(t=t)}; wc -l {t}/diff.txt"
    assert ro(review, shell(line), cwd=review[where]) is None, line


def test_redirect_into_the_reviewers_folder_and_input_redirection(review):
    qa, app = review["qa"], review["app"]
    assert ro(review, shell(f"git log -1 > {qa}/notes.md"), cwd=app) is None
    assert ro(review, shell(f"wc -l < src/cache.py > {qa}/n.txt"), cwd=app) is None
    assert ro(review, shell("grep x <<< \"$(echo y)\""), cwd=app)[0] == "deny"  # a substitution stays denied
    assert ro(review, shell("grep -c x <<< 'a x b'"), cwd=app) is None


@pytest.mark.parametrize("command", [
    "git show a1 > out.txt",
    "git show a1 > ./sub/out.txt",
    "git show a1 > {app}/out.txt",
    "git show a1 >{app}/out.txt",
    'git log -1 > "$UNKNOWN/x.txt"',
    "git log -1 > $(echo x)",
    "git log -1 > `echo x`",
    "git log -1 > {temp}/*.txt",
    "git log -1 >",
    "git log -1 | tee {temp}/x",
    "git log -1 >&file",
    "git log -1 <> {temp}/x",
    "git log -1>{temp}/x.txt",                        # a redirection glued to a word: not understood
    "git log -1 > {temp}/../../../repos/app/x.txt",
    "git commit -am x > {temp}/x.txt",                # the command itself writes
])
def test_redirect_outside_own_places_is_denied(review, command):
    text = command.format(app=review["app"], temp=review["temp"])
    decision, reason, rule = ro(review, shell(text), cwd=review["app"])
    assert (decision, rule) == ("deny", "readonly"), text
    assert "git clone" in reason


def test_redirect_named_from_elsewhere_is_denied(review):
    """A target in the reviewed repository makes the line touch it, also glued to the `>` (W5)."""
    for line in (f"cd {review['temp']}; echo x > {review['app']}/f", f"echo x >{review['app']}/f",
                 f"echo x 2>>{review['app']}/f"):
        assert ro(review, shell(line))[0] == "deny", line


def test_redirect_through_a_symlink_into_the_reviewed_repo_is_denied(review):
    link = review["temp"] / "link"
    try:
        os.symlink(review["app"], link, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks not available")
    assert ro(review, shell(f"git log -1 > {link}/x.txt"), cwd=review["app"])[0] == "deny"
    assert ro(review, shell(f"git log -1 | Out-File {link}/x.txt", tool="PowerShell"), cwd=review["app"])[0] == "deny"


def test_redirect_after_a_cd_to_an_unknown_directory(review):
    t = review["temp"]
    assert ro(review, shell(f"cd {review['app']} && cd - && git log -1 > x.txt"))[0] == "deny"
    assert ro(review, shell(f"cd {review['app']} && cd - && git log -1 > {t}/x.txt")) is None


@pytest.mark.parametrize("command", [
    "git show a1 | Out-File {t}\\x.txt",
    "git show a1 | Out-File -FilePath {t}\\x.txt -Encoding utf8",
    "git show a1 | Out-File -FilePath:{t}\\x.txt -Append",
    "git show a1 | out-file -fi {t}\\x.txt -Width 200 -NoNewline",
    "Set-Content -Path {t}\\x.txt -Value y",
    "Set-Content -LiteralPath {t}\\x.txt y -Force",
    "Add-Content {qa}\\notes.md y",
    "git log -1 | sc {t}\\x.txt",
    "git log -1 | ac -LP {t}\\x.txt -Confirm:$false",
    "Set-Content -Path {t}\\a.txt, {t}\\b.txt -Value y",
    "git log -1 > {t}\\x.txt",
    "git log -1 *> {t}\\x.txt",
    "$f = '{t}\\x.txt'; git log -1 | Out-File $f",
])
def test_powershell_output_into_own_places(review, command):
    text = command.format(t=review["temp"], qa=review["qa"])
    assert ro(review, shell(text, tool="PowerShell"), cwd=review["app"]) is None, text


@pytest.mark.parametrize("command", [
    "git show a1 | Out-File {app}\\x.txt",
    "git show a1 | Set-Content x.txt",
    "Set-Content -Path {t}\\x -Filter *",
    "Set-Content -Path {t}\\x -Credential c -Value y",
    "Set-Content -Path {t}\\x -ErrorAction Stop -Value y",       # common parameters are not known: fail closed
    "Set-Content -P {t}\\x -Value y",                            # ambiguous prefix
    "Set-Content -Path {t}\\x.txt, {app}\\y.txt -Value y",
    "Set-Content {t}\\x.txt y z",
    "git show a1 | Out-File",
    "git show a1 | Out-File -FilePath",
    "git show a1 | Out-File $other",
    "git show a1 | Tee-Object {t}\\x.txt",
    "git show a1 | Out-File {t}\\*.txt",
    "git log -1 > {app}\\x.txt",
])
def test_powershell_output_outside_own_places_is_denied(review, command):
    text = command.format(t=review["temp"], app=review["app"])
    assert ro(review, shell(text, tool="PowerShell"), cwd=review["app"])[0] == "deny", text


def test_sc_is_set_content_only_in_powershell(review):
    assert ro(review, shell(f"sc {review['temp']}/x.txt y"), cwd=review["app"])[0] == "deny"


def test_checks_reviewer_redirects_only_into_own_places(review):
    env, t = checks(review), review["temp"]
    assert ro_env(review, env, f"{LEDGER} > {t}/l.txt") is None
    assert ro_env(review, env, f"{LEDGER} --verbose 2>&1 >> {t}/l.txt") is None
    assert ro_env(review, env, f"{LEDGER} > out.txt")[0] == "deny"
    assert ro_env(review, env, f"python tools/ledger.py > {t}/l.txt")[0] == "deny"
    assert ro_env(review, env, f"{LEDGER} | tee {t}/l.txt")[0] == "deny"
    # strict mode judges the same redirect of a read-only command the same way
    assert ro_env(review, review["env"], f"git log -1 > {t}/l.txt") is None


def test_multi_line_loop_naming_the_reviewed_repo_stays_denied(review):
    script = (f"for f in a b; do\n  git -C {review['app']} show HEAD:$f > {review['temp']}/$f.txt\ndone")
    assert ro(review, shell(script))[0] == "deny"


def test_non_reviewer_redirect_into_system_temp_is_still_the_temp_rule(setup):
    found = decide(setup, shell(f"git log -1 > {setup['system']}/x.txt"))
    assert found[0] == "deny" and found[2] == "temp"
    assert decide(setup, shell(f"git log -1 > {setup['temp']}/x.txt")) is None


# ---- read-only PowerShell cmdlets on a reviewed repository (reviewer-readonly-powershell-cmdlets, HO-20261202-7siw)

def ps(review, command, cwd=None, env=None):
    text = command  # braces of script blocks stay: no str.format
    for key, value in (("{app}", review["app"]), ("{t}", review["temp"]), ("{qa}", review["qa"])):
        text = text.replace(key, str(value))
    return guard.decide({"cwd": str(cwd or review["qa"]), **shell(text, tool="PowerShell")}, env or review["env"])


LIVE = ('$src = Get-ChildItem {app}\\node_modules\\.pnpm -Directory -Filter "typescript@*" | Select-Object -First 3; '
        '$src.FullName; Test-Path {app}\\node_modules\\typescript')


@pytest.mark.parametrize("where", ["app", "qa", "elsewhere"])
@pytest.mark.parametrize("slashes", ["native", "forward"])
def test_live_powershell_line_passes_from_any_cwd(review, tmp_path, where, slashes):
    (review["app"] / "node_modules" / ".pnpm").mkdir(parents=True)
    cwd = {"app": review["app"], "qa": review["qa"], "elsewhere": tmp_path}[where]
    line = LIVE.replace("\\", "/") if slashes == "forward" else LIVE
    assert ps(review, line, cwd=cwd) is None
    assert ps(review, line, cwd=cwd, env=checks(review)) is None  # design P7: the same in checks mode


@pytest.mark.parametrize("command", [
    "Get-ChildItem {app}\\src", "gci {app}", "ls {app}", "dir {app}",
    "Get-Content {app}\\src\\cache.py", "gc {app}\\src\\cache.py", "cat {app}\\src\\cache.py",
    "type {app}\\src\\cache.py", "Select-String x {app}\\src\\cache.py", "sls x {app}\\src\\cache.py",
    "Test-Path {app}\\src", "Get-Item {app}\\src", "Resolve-Path {app}\\src",
    "Get-ChildItem {app} | Measure-Object", "Get-ChildItem {app} | Select-Object -First 1",
    "Get-ChildItem {app} | Where-Object { $_.Length -gt 0 }", "Get-ChildItem {app} | ? { $_.Name -like '*.py' }",
    "Get-ChildItem {app} | ForEach-Object { $_.FullName }", "Get-ChildItem {app} | % { $_.Name, $_.Length }",
    "Get-ChildItem {app} | ForEach-Object -Process { $_.FullName }",
    "Get-ChildItem {app} | Sort-Object Length", "Get-ChildItem {app} | Format-Table", "Get-ChildItem {app} | ft",
    "Get-ChildItem {app} | Format-List", "Get-ChildItem {app} | Format-Wide", "Get-ChildItem {app} | Format-Custom",
    "Get-ChildItem {app} | Out-String", "Get-ChildItem {app} | Group-Object Extension",
    "Get-ChildItem {app} | Get-Member", "Get-Content {app}\\src\\cache.py | Format-Hex",
    "Get-ChildItem {app} | Out-Null", "Get-ChildItem {app} | Out-Host", "Get-Item {app} | ConvertTo-Json",
    "Get-ChildItem {app} | Where-Object { -not $_.PSIsContainer }",
])
@pytest.mark.parametrize("mode", ["strict", "checks"])
def test_powershell_readers_on_the_reviewed_repo(review, command, mode):
    env = checks(review) if mode == "checks" else review["env"]
    assert ps(review, command, env=env) is None, command
    assert ps(review, command.replace("\\", "/"), cwd=review["app"], env=env) is None, command


@pytest.mark.parametrize("command", [
    "Get-ChildItem {app} | Out-File {app}\\x", "Set-Content {app}\\x y", "Add-Content {app}\\x y",
    "New-Item {app}\\x", "ni {app}\\x", "Remove-Item {app}\\x", "Copy-Item {t}\\x {app}\\x",
    "Move-Item {app}\\x {t}\\x", "Rename-Item {app}\\src old", "Clear-Content {app}\\src\\cache.py",
    "Set-Item {app}\\x y", "Invoke-Expression 'Remove-Item {app}\\x'", "Start-Process cmd {app}",
    "New-Item -ItemType Junction -Path {t}\\l -Value {app}",
    "New-Item -ItemType SymbolicLink -Path {t}\\l -Target {app}\\src",
    "Get-ChildItem {app} | Format-Foo", "Get-ChildItem {app} | Tee-Object {t}\\x",
    "Get-Content ({app}\\x; Remove-Item {app}\\x)",
])
@pytest.mark.parametrize("mode", ["strict", "checks"])
def test_powershell_writers_on_the_reviewed_repo_stay_denied(review, command, mode):
    env = checks(review) if mode == "checks" else review["env"]
    assert ps(review, command, env=env)[0] == "deny", command
    assert ps(review, command, cwd=review["app"], env=env)[0] == "deny", command


def test_powershell_variables_and_value_reads(review):
    assert ps(review, "$x = Get-ChildItem {app} | Select-Object -First 1; $x.FullName; $x | Select-Object Name") is None
    assert ps(review, "$x = Get-ChildItem {app}; $x[0].Name; $x.Count -gt 0; 'done'; 3") is None
    assert ps(review, "${y} = Get-Item {app}; ${y}.FullName -eq $null") is None
    app = review["app"]
    # the variable of a pipeline assignment is unknown afterwards: a write through it is denied
    assert ps(review, "$f = Get-ChildItem . -Filter *.md | Select-Object -First 1; Set-Content $f x",
              cwd=app)[0] == "deny"
    assert ps(review, "$f = '{t}\\x.txt'; $f = Get-Item {app}; Set-Content $f x")[0] == "deny"
    for denied in ("$x += Get-ChildItem {app}", "[int]$n = Get-ChildItem {app} | Measure-Object",
                   "$x = Get-Item {app}; $x.Delete()", "[IO.File]::WriteAllText('{app}\\x', 'y')",
                   "$x = Get-Item {app}; & $x", "$x = Get-Item {app}; . $x", "$x = Get-Item {app}; $x == 1",
                   "$x = Get-Item {app}; $x.Name Remove-Item", "$x = ", "$x = Get-Item {app}; $x = $x + 1"):
        assert ps(review, denied)[0] == "deny", denied
    assert ro(review, shell(f"x=$(ls {app})"))[0] == "deny"  # Bash: still a command substitution (M10)


@pytest.mark.parametrize("command", [
    "Get-ChildItem {app} | ForEach-Object { Set-Content $_.FullName x }",
    "Get-ChildItem {app} | Where-Object { Remove-Item $_ }",
    "Get-ChildItem {app} | Sort-Object { Remove-Item $_.FullName }",
    "Get-ChildItem {app} | ForEach-Object { $_.Name; Remove-Item $_ }",
    "Get-ChildItem {app} | ForEach-Object { $_.Name | Remove-Item }",
    "Get-ChildItem {app} | ForEach-Object { Get-Item $_ | % { Remove-Item $_ } }",
    "Get-ChildItem {app} | ForEach-Object -Begin { Remove-Item {app}\\x } -Process { $_ }",
    "Get-ChildItem {app} | Select-Object @{n='p'; e={ Remove-Item $_ }}",
    "Get-ChildItem {app} | Select-Object @{n='p'; e=(Remove-Item x)}",
    "Get-ChildItem {app} | ForEach-Object { & $_ }",
    "Get-ChildItem {app} | ForEach-Object { cd {t}; Remove-Item x }",
    "Get-ChildItem {app} | ForEach-Object { $_.Name ",
    "Get-ChildItem {app} | ForEach-Object { $_.Name } }",
])
def test_powershell_writing_script_blocks_are_denied(review, command):
    assert ps(review, command)[0] == "deny", command


def test_powershell_script_block_redirects(review):
    app = review["app"]
    assert ps(review, "Get-ChildItem . | ForEach-Object { $_ > out.txt }", cwd=app)[0] == "deny"
    assert ps(review, "Get-ChildItem {app} | ForEach-Object { $_.Name > {t}\\n.txt }") is None
    assert ps(review, "Get-ChildItem {app} | Select-Object @{n='p'; e={ $_.FullName }}") is None
    calculated = "Get-ChildItem {app} | Select-Object @{Name = 'p'; Expression = { $_.Length }; Width = 4}"
    assert ps(review, calculated) is None
    # a separator inside a block does not cut the line (design P2)
    assert ps(review, "Get-ChildItem {app} | ForEach-Object { $_.Name; $_.Length } | Out-String") is None


def test_checks_reviewer_allow_list_inside_a_script_block(review):
    env = checks(review)
    assert ps(review, LIVE.replace("\\", "/"), cwd=review["app"], env=env) is None
    assert ps(review, f"Get-ChildItem {{app}} | ForEach-Object {{ {LEDGER} }}", env=env) is None
    assert ps(review, "Get-ChildItem {app} | ForEach-Object { python tools/ledger.py }", env=env)[0] == "deny"
    assert ps(review, f"Get-ChildItem {{app}} | ForEach-Object {{ {LEDGER} }}")[0] == "deny"  # strict


def test_bash_braces_and_powershell_only_aliases_are_unchanged(review):
    app = review["app"]
    assert guard.split_line("{ ls; rm x; }", "Bash") == ["{ ls", ";", " rm x", ";", " }"]
    assert guard.split_line("% { a; b } | c", "PowerShell") == ["% { a; b } ", "|", " c"]
    assert guard.split_line("% { a; b | c", "PowerShell") == guard.SEPARATOR.split("% { a; b | c")
    assert ro(review, shell(f"{{ ls {app}; rm -rf {app}/src; }}"))[0] == "deny"
    for alias in ("fc", "%", "?", "gm", "group"):
        assert ro(review, shell(f"ls {app} | {alias}"))[0] == "deny", alias
    # a non-reviewer session is not judged by the readonly rule
    env = {k: v for k, v in review["env"].items() if k != "HARNESS_READONLY"}
    data = {"cwd": str(review["qa"]), **shell(f"Get-ChildItem {app} | Where-Object {{ Remove-Item $_ }}",
                                              tool="PowerShell")}
    assert guard.decide(data, env) is None
