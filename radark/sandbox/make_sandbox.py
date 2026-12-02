"""Create a throw-away sandbox for end-to-end checks (task 5.1, design D9).

    python radark/sandbox/make_sandbox.py <empty-or-new-dir> [--force] [--reviewer]

Creates <dir>/hub (a hub made with `ho init`, same team ids as the real hub), three git repositories
<dir>/repos/app (technical, workflow profile `openspec`), <dir>/repos/backend (technical, workflow profile `plain`,
no OpenSpec) and <dir>/repos/product (product, with a tiny backlog), each with a minimal CLAUDE.md and
.claude/settings.json pointing at the sandbox hub (OpenSpec, `openspec init --tools claude`, except `backend`), and
<dir>/radark.toml for the dispatcher (no run_dir: the run directory is the default <dir>/.radark). With --reviewer
also <dir>/repos/qa, a reviewer team (kind `reviewer`, `reviews = ["app"]`, change reviewer-team-kind) with a tiny
CLAUDE.md and its review focus <dir>/qa-focus.md (`review_focus_file`, change generic-reviewer-team). Never touches the real hub or teams."""
from __future__ import annotations

import argparse
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

TEAMS = {
    "strategy": "Strategy (sandbox)",
    "app": "the product technical (sandbox)",
    "product": "the product product (sandbox)",
    "backend": "Backend (sandbox)",
    "games": "Games (sandbox)",
    "qa": "QA reviewer (sandbox)",
    "owner": "Owner - human (sandbox)",
}

TECH_CLAUDE = """# CLAUDE.md — app (SANDBOX)

This is a throw-away sandbox copy of a technical team, used to test the dispatcher. The code is a tiny
Python module, `greet.py`, with tests in `test_greet.py` (`python -m pytest -q`).

## Team workflow
- You are the technical team `app`. Other teams reach you only through the handover hub, with the
  `ho` CLI (`HO_HUB` and `HO_TEAM` are set in `.claude/settings.json`). Read the hub guide (`AGENTS.md`
  in the hub directory) before acting on a handover.
- Every task gets an OpenSpec change (`/opsx:propose`, then `/opsx:apply`, `/opsx:archive`), citing the
  handover ID in its proposal.
- Never push to a remote; this repository has none.
"""

PLAIN_CLAUDE = """# CLAUDE.md — backend (SANDBOX)

This is a throw-away sandbox copy of a technical team without a spec tool, used to test the `plain` workflow
profile. The code is a tiny Python module, `greet.py`, with tests in `test_greet.py` (`python -m pytest -q`).

## Work process
- You are the technical team `backend`. Other teams reach you only through the handover hub, with the
  `ho` CLI (`HO_HUB` and `HO_TEAM` are set in `.claude/settings.json`). Read the hub guide (`AGENTS.md`
  in the hub directory) before acting on a handover.
- This team runs on the `plain` workflow profile: no OpenSpec change. For a handover: read and acknowledge it,
  do the task, run the tests that cover it, commit locally, and report with `ho done <ID> -m "<summary>"`.
- Never push to a remote; this repository has none.
"""

PRODUCT_CLAUDE = """# CLAUDE.md — product (SANDBOX)

This is a throw-away sandbox copy of the product team, used to test the dispatcher. No product code here.

## Team workflow
- You are the product manager team `product`. You keep `backlog/BACKLOG.md` and hand tasks to
  the technical team `app` through the handover hub with the `ho` CLI (`HO_HUB` and `HO_TEAM` are
  set in `.claude/settings.json`; the hub guide is `AGENTS.md` in the hub directory).
- Routine work (reviewing results, closing or returning handovers) needs no OpenSpec change.
- Product goal: more weekly active users; the greeting is the first thing a new user sees.
"""

QA_CLAUDE = """# CLAUDE.md — qa (SANDBOX)

This is a throw-away sandbox reviewer team, used to test the dispatcher's reviewer kind. No code here.

## Team workflow
- You are the reviewer team `qa`. You review the finished tasks of the technical team `app` read-only: git
  log/show/diff and file reads in its repository; to run something, `git clone` it into your session temp
  directory and run it there (`python -m pytest -q`). Never change the `app` repository.
- What you check is your review focus (`qa-focus.md` next to the sandbox configuration); the dispatcher quotes it in
  your verdict prompt.
- Answer a review request with `ho respond <ID> --body-file <file>`; the first line is `Verdict: accepted` or
  `Verdict: rejected`, then your reasons.
- Notes you want to keep go into this folder only.
"""

QA_FOCUS = """Check that the change does what the task asks, that every new behaviour of `app` has a test that fails
without it, and that no existing test was weakened, skipped or rewritten to pass.
"""

BACKLOG = """# Backlog

- BL-001 (next) — `greet(name)` should greet in a friendly way and handle an empty name. Small, no human needed.
- BL-002 — Show an onboarding tour on first install (needs design work).
- BL-003 — Pricing page (needs the owner).
"""

GREET = '''def greet(name):
    return "Hello " + name
'''

TEST_GREET = '''from greet import greet


def test_greet():
    assert greet("Ann").startswith("Hello")
'''


def run(cmd, cwd=None, check=True):
    exe = shutil.which(cmd[0]) or cmd[0]
    p = subprocess.run([exe, *cmd[1:]], cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if check and p.returncode != 0:
        raise SystemExit(f"{' '.join(cmd)} failed ({p.returncode}):\n{p.stdout}\n{p.stderr}")
    return p


def git_repo(path: Path) -> None:
    run(["git", "init", "-q", "-b", "main"], cwd=path)
    run(["git", "config", "user.email", "sandbox@example.invalid"], cwd=path)
    run(["git", "config", "user.name", "Sandbox"], cwd=path)
    run(["git", "add", "-A"], cwd=path)
    run(["git", "commit", "-q", "-m", "Sandbox initial state"], cwd=path)


def team_repo(root: Path, hub: Path, team: str, claude_md: str, files: dict[str, str],
              openspec: bool = True) -> Path:
    repo = root / "repos" / team
    repo.mkdir(parents=True)
    (repo / "CLAUDE.md").write_text(claude_md, encoding="utf-8")
    for rel, text in files.items():
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo / rel).write_text(text, encoding="utf-8")
    if openspec:
        run(["openspec", "init", "--tools", "claude", "--no-animation"], cwd=repo)
    settings = {
        "env": {"HO_HUB": str(hub), "HO_TEAM": team},
        "permissions": {"allow": ["Bash(ho:*)", "Bash(openspec:*)", "Bash(python -m pytest:*)", "Bash(git status:*)",
                                  "Bash(git diff:*)", "Bash(git log:*)"]},
    }
    (repo / ".claude").mkdir(exist_ok=True)
    (repo / ".claude" / "settings.json").write_text(json.dumps(settings, indent=2), encoding="utf-8")
    git_repo(repo)
    return repo


def toml_str(p: Path) -> str:
    return "'" + str(p) + "'"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("root")
    ap.add_argument("--force", action="store_true", help="delete the directory first if it exists")
    ap.add_argument("--reviewer", action="store_true", help="add a reviewer team `qa` that reviews `app`")
    args = ap.parse_args(argv)
    root = Path(args.root).resolve()
    system_temp = Path(tempfile.gettempdir()).resolve()
    if root == system_temp or system_temp in root.parents:
        print(f"warning: {root} lies inside the system temporary directory; the guard's temp rule denies session "
              "commands that name a path there, so put the sandbox elsewhere", file=sys.stderr)
    if root.exists() and any(root.iterdir()):
        if not args.force:
            raise SystemExit(f"{root} is not empty; pass --force to recreate it")
        if not (root / "SANDBOX").is_file():
            raise SystemExit(f"{root} was not made by this script (no SANDBOX marker); refusing to delete it")
        shutil.rmtree(root, onexc=lambda fn, path, exc: (os.chmod(path, stat.S_IWRITE), fn(path)))  # git objects are read-only
    root.mkdir(parents=True, exist_ok=True)
    (root / "SANDBOX").write_text("Throw-away dispatcher sandbox; safe to delete.\n")

    hub = root / "hub"
    run(["ho", "init", str(hub), "--teams", ",".join(f"{k}={v}" for k, v in TEAMS.items())])
    git_repo(hub)
    tech = team_repo(root, hub, "app", TECH_CLAUDE, {"greet.py": GREET, "test_greet.py": TEST_GREET})
    plain = team_repo(root, hub, "backend", PLAIN_CLAUDE, {"greet.py": GREET, "test_greet.py": TEST_GREET},
                      openspec=False)
    prod = team_repo(root, hub, "product", PRODUCT_CLAUDE, {"backlog/BACKLOG.md": BACKLOG})
    qa = team_repo(root, hub, "qa", QA_CLAUDE, {}, openspec=False) if args.reviewer else None
    reviewer = f"""
[[teams]]
id = "qa"
repo = {toml_str(qa)}
kind = "reviewer"
reviews = ["app"]      # an independent read-only review of every finished task of app
review_focus_file = "qa-focus.md"   # what qa checks (generic-reviewer-team); relative to this file
# readonly = "checks"                # default "strict"; "checks" also allows the commands below in app's repository
# readonly_allow = ["git fsck --no-progress"]
""" if qa else ""
    if qa:
        (root / "qa-focus.md").write_text(QA_FOCUS, encoding="utf-8")

    package_dir = Path(__file__).resolve().parents[1]
    config = f"""# Sandbox configuration written by {Path(__file__).name}
hub = {toml_str(hub)}
ho = "ho"
claude = "claude"

[[teams]]
id = "product"
repo = {toml_str(prod)}
kind = "product"

[[teams]]
id = "app"
repo = {toml_str(tech)}
kind = "technical"

[[teams]]
id = "backend"
repo = {toml_str(plain)}
kind = "technical"
profile = "plain"      # workflow profile: one work session per handover, no OpenSpec
{reviewer}
[workflow]
profile = "openspec"

[triage]
team = "product"
max_per_handover = 3

[loop]
poll_seconds = 30
session_idle_minutes = 20
session_max_minutes = 30
"""
    (root / "radark.toml").write_text(config, encoding="utf-8")
    machine = root / "machine"  # a sandbox-local machine directory: never the real one (machine-wide-instances D1)
    machine.mkdir(exist_ok=True)
    (root / "machine-env.ps1").write_text(f"$env:RADARK_MACHINE_DIR = '{machine}'\n", encoding="utf-8")
    (root / "machine-env.sh").write_text(f"export RADARK_MACHINE_DIR='{machine}'\n", encoding="utf-8")
    print(f"Sandbox ready in {root}\n  hub: {hub}\n  repos: {tech}, {plain} (plain), {prod}"
          + (f", {qa} (reviewer)" if qa else "") + "\n"
          f"  machine directory: {machine}\n"
          f"    set it first: . {root / 'machine-env.ps1'}  (PowerShell)  or  . {root / 'machine-env.sh'}  (sh)\n"
          f"  run: python -m radark --config {root / 'radark.toml'} dry-run   (from {package_dir.parent})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
