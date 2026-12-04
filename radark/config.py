"""Load and validate the configuration file: radark.toml, or the legacy harness.toml (spec: Configuration;
radark-config-names D1-D4)."""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import shlex
import shutil
import subprocess
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from . import owner_items, workflow
from .awake import DEFAULT as KEEP_AWAKE_DEFAULT, KeepAwake, parse_keep_awake

DEFAULT_ANSWER = (
    "No user is available. Choose the best variant yourself, record the assumption "
    "in the change's design/tasks notes, and continue."
)
DEFAULT_KEYWORDS = ["push", "deploy", "payment", "delete", "secret", "production",
                    # agents often ask in Russian; word stems, matched at a word start (design E9)
                    "пуш", "запуш", "депло", "задепло", "выкат", "развертыв", "развернуть", "оплат", "платеж",
                    "заплат", "удал", "секрет", "парол", "продакш", "боев"]
KINDS = ("technical", "product", "reviewer")
DEFAULT_REVIEW_ROUNDS = 3  # rejected verdicts per task before the owner is asked (reviewer-team-kind R1)
CONFIG_NAME, LEGACY_CONFIG_NAME = "radark.toml", "harness.toml"  # radark-config-names D1
RUN_DIR_NAME, LEGACY_RUN_DIR_NAME = ".radark", ".harness"  # radark-config-names D2
LEGACY_CONFIG_NOTE = (f"Legacy name: {LEGACY_CONFIG_NAME} was used because there is no {CONFIG_NAME}; "
                      f"rename it to {CONFIG_NAME} (nothing else changes).")
LEGACY_RUN_DIR_NOTE = (f"Legacy name: run directory {LEGACY_RUN_DIR_NAME}/ was used because run_dir is not set and "
                       f"there is no {RUN_DIR_NAME}/; rename it to {RUN_DIR_NAME}/ or set run_dir = "
                       f'"{LEGACY_RUN_DIR_NAME}".')


class ConfigError(Exception):
    pass


@dataclass
class Team:
    id: str
    repo: Path
    kind: str
    profile: str = workflow.DEFAULT_PROFILE  # the team's workflow profile (workflow-profiles D1)
    reviews: list[str] = field(default_factory=list)  # a reviewer: the technical teams it reviews (reviewer R1)
    review_rounds: int = DEFAULT_REVIEW_ROUNDS
    review_focus: str | None = None  # a reviewer: inline focus text (generic-reviewer-team G1)
    review_focus_file: Path | None = None  # a reviewer: the focus file, resolved against the configuration file
    review_focus_name: str | None = None  # the focus file as written in the configuration, for display
    review_focus_loaded: str | None = None  # the focus file's text read at load: the fallback of a failed re-read
    readonly_mode: str = "strict"  # a reviewer: "strict" or "checks" (reviewer-readonly-mode M1)
    readonly_allow: tuple[str, ...] = ()  # a reviewer in checks mode: command prefixes allowed in place (M1, M2)
    on_early_close: str = "hold"  # a reviewer: hold | escalate | warn (early-close-waits-for-review D2)


@dataclass
class Triage:
    team: str
    teams: list[str]
    max_per_handover: int = 3


@dataclass
class Config:
    path: Path
    hub: Path
    teams: list[Team]
    run_dir: Path
    ho: list[str]
    claude: list[str]
    permission_mode: str = "auto"
    extra_args: list[str] = field(default_factory=list)
    default_answer: str = DEFAULT_ANSWER
    escalation_keywords: list[str] = field(default_factory=lambda: list(DEFAULT_KEYWORDS))
    triage: Triage | None = None
    poll_seconds: int = 120
    session_idle_minutes: float = 20  # no stream event for this long ends the session (design T1)
    session_max_minutes: float = 180  # cap even for an active session; a checkpoint for a work session (T2, D8)
    limit_check_minutes: float = 60  # extension when the limit check finds the session progressing (D7)
    limit_checks: int = 3  # limit checks per session; 0 turns them off (D7)
    wrap_up_minutes: float = 15  # grace for a wrap-up at the last time limit; 0 turns it off (wrap-up W7)
    until_strict: bool = False  # default of `--until-strict`: running sessions end by the end time + wrap-up grace
    # (strict-end-time D1); no effect without `--until`
    wake_grace_minutes: float = 3  # after a wake, a silent session is ended as interrupted (sleep-aware D3)
    no_progress_limit: int = 2
    usage_backoff_minutes: int = 30
    usage_backoff_max_minutes: int = 300
    usage_pause_percent: int = 90  # no new step while a window is used at or above this share (usage-limit-guard)
    idle_ask: bool = False
    idle_reask_minutes: int = 60  # awake minutes without hub activity before the idle ask is repeated; 0: only on
    # hub activity (goal-ends-with-run D4)
    keep_awake: KeepAwake = KEEP_AWAKE_DEFAULT  # default of `--keep-awake`: off, on or a daily range (keep-awake D2);
    # without `[loop] keep_awake` the whole run (keep-awake-by-default D1)
    owner_team: str = "owner"
    backlog_prefixes: tuple[str, ...] | None = None  # top-level `backlog_prefixes`, upper-cased; None: the default
    # backlog-ID rule of `owner_items` (backlog-id-prefixes D1)
    goal_max_sessions: int | None = None  # optional limits of a goal run; None: no limit (goal-run-no-default-cap D1)
    goal_max_hours: float | None = None
    parallel_sessions: int = 1  # sessions at once, one per repository and handover (parallel-sessions D1)
    workflow_default: str = workflow.DEFAULT_PROFILE  # `[workflow] profile` (workflow-profiles D1)
    workflow_dir: Path | None = None  # `[workflow] dir`, resolved; None when the default directory is absent
    profiles: dict[str, workflow.Profile] = field(default_factory=dict)  # loaded profiles by name
    notes: tuple[str, ...] = ()  # legacy-name lines for the start lines, dry-run and plan (radark-config-names D3)
    name: str | None = None  # optional top-level `name`: the pipeline's name in the registry and cockpit (cockpit D3)

    def pipeline_name(self) -> str:
        """`name`, else the name of the run directory's parent folder (usually `<pipeline>/.harness`)."""
        return self.name or self.run_dir.parent.name or str(self.run_dir)

    def team(self, team_id: str) -> Team:
        for t in self.teams:
            if t.id == team_id:
                return t
        raise KeyError(team_id)

    def team_ids(self) -> list[str]:
        return [t.id for t in self.teams]

    def reviewers_of(self, team_id: str) -> list[Team]:
        """The reviewer teams whose `reviews` lists `team_id`, in configuration order (generic-reviewer-team G3)."""
        return [t for t in self.teams if t.kind == "reviewer" and team_id in t.reviews]

    def review_map(self) -> dict[str, list[str]]:
        """Reviewed technical team -> its reviewer teams in configuration order; empty without a reviewer (G3)."""
        out: dict[str, list[str]] = {}
        for t in self.teams:
            if t.kind == "reviewer":
                for w in t.reviews:
                    out.setdefault(w, []).append(t.id)
        return out

    def readonly_repos(self, team_id: str) -> list[Path]:
        """The repositories a reviewer session may only read: those of the teams it reviews (reviewer R9)."""
        try:
            team = self.team(team_id)
        except KeyError:
            return []
        return [self.team(w).repo for w in team.reviews if w in self.team_ids()] if team.kind == "reviewer" else []

    def profile_of(self, team_id: str) -> workflow.Profile:
        """The workflow profile of a configured team; `openspec` for a team not configured."""
        try:
            name = self.team(team_id).profile
        except KeyError:
            name = self.workflow_default
        return self.profiles.get(name) or workflow.builtin(name if name in workflow.BUILTINS
                                                           else workflow.DEFAULT_PROFILE)

    def team_phases(self) -> dict[str, tuple[str, ...]]:
        """team -> the work phases of its profile, for selection and predictions (workflow-profiles D6)."""
        return {t.id: self.profile_of(t.id).phases for t in self.teams}

    def profiles_in_use(self) -> list[workflow.Profile]:
        """The profiles of the configured teams, deduplicated, in configuration order."""
        return [self.profiles_by_name()[n] for n in dict.fromkeys(t.profile for t in self.teams)]

    def profiles_by_name(self) -> dict[str, workflow.Profile]:
        return {t.profile: self.profile_of(t.id) for t in self.teams}


def _missing_hint(name: str, config_file: str = "the configuration file") -> str:
    """For a missing `ho`: the contract this engine needs and what to do (ho-contract-check D3)."""
    if name != "ho":
        return ""
    from .hub import contracts_text
    needed = contracts_text()
    return (f". This radark-factory needs an ho with JSON contract {needed}: install radark-handover with that "
            f"contract, or fix 'ho' in {config_file}")


def _command(value, name: str, config_file: str = "the configuration file") -> list[str]:
    """A command is a string (looked up on PATH) or a list (used as given)."""
    if isinstance(value, str):
        found = shutil.which(value)
        if not found:
            raise ConfigError(f"'{value}' ({name}) was not found on PATH{_missing_hint(name, config_file)}")
        return [found]
    if isinstance(value, list) and value and all(isinstance(v, str) for v in value):
        if not (shutil.which(value[0]) or Path(value[0]).is_file()):
            raise ConfigError(f"'{value[0]}' ({name}) was not found{_missing_hint(name, config_file)}")
        return list(value)
    raise ConfigError(f"'{name}' must be a command name or a non-empty list of strings")


def _req(data: dict, key: str, where: str = ""):
    if key not in data or data[key] in ("", None):
        raise ConfigError(f"missing required value '{where}{key}'")
    return data[key]


def _goal_limit(goal: dict, key: str, kind: type):
    """`[goal] max_sessions` / `max_hours`: missing or 0 is no limit (None), a positive number is kept, anything
    else is refused naming the key (goal-run-no-default-cap D1)."""
    value = goal.get(key, 0)
    allowed = (int,) if kind is int else (int, float)
    if isinstance(value, bool) or not isinstance(value, allowed) or value < 0:
        raise ConfigError(f"goal.{key} must be 0 (no limit) or more, not {value!r}")
    return kind(value) if value else None


def _keep_awake(value) -> KeepAwake:
    """`[loop] keep_awake`: a moment applies to one run only, so only `off`, `on` and a range (design D2)."""
    setting = parse_keep_awake(value, dt.datetime.now()) if isinstance(value, str) else None
    if setting is None or setting.mode == "until":
        raise ConfigError(f"loop.keep_awake must be off, on or HH:MM-HH:MM (local time), not {value!r}")
    return setting


def resolve_path(arg: str | Path | None, cwd: Path | None = None) -> tuple[Path, str | None]:
    """The configuration file to read and an optional legacy note (radark-config-names D1). An explicit path is used
    as given, whatever its name; otherwise radark.toml in `cwd`, else the legacy harness.toml; both: an error."""
    cwd = Path.cwd() if cwd is None else Path(cwd)
    if arg is not None:
        return cwd / arg, None
    new, old = cwd / CONFIG_NAME, cwd / LEGACY_CONFIG_NAME
    if new.is_file() and old.is_file():
        raise ConfigError(f"both {new} and the legacy {old} exist; remove or rename one of them, or pass --config")
    if new.is_file():
        return new, None
    if old.is_file():
        return old, LEGACY_CONFIG_NOTE
    raise ConfigError(f"configuration file not found: {new} (no legacy {LEGACY_CONFIG_NAME} either)")


def _run_dir(data: dict, base: Path) -> tuple[Path, str | None]:
    """An explicit `run_dir` as given; else .radark, or the legacy .harness when only it exists; both: an error
    (radark-config-names D2). A file of either name counts, so the other is never picked silently."""
    if "run_dir" in data:
        return (base / data["run_dir"]).resolve(), None
    new, old = base / RUN_DIR_NAME, base / LEGACY_RUN_DIR_NAME
    if new.exists() and old.exists():
        raise ConfigError(f"run_dir is not set and both {new} and the legacy {old} exist; remove or rename one of "
                          f"them, or set run_dir in the configuration")
    if not new.exists() and old.exists():
        return old.resolve(), LEGACY_RUN_DIR_NOTE
    return new.resolve(), None


def load(path: str | Path, legacy_note: str | None = None) -> Config:
    """`legacy_note`: the configuration-file note from `resolve_path`, kept in `Config.notes` (D3)."""
    path = Path(path).resolve()
    if not path.is_file():
        raise ConfigError(f"configuration file not found: {path}")
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"{path}: {exc}") from exc
    base = path.parent
    name = data.get("name")
    if name is not None and (not isinstance(name, str) or not name.strip()):
        raise ConfigError(f"name must be a non-empty string naming the pipeline, not {name!r}")

    hub = Path(_req(data, "hub"))
    if not (hub / "hub.json").is_file():
        raise ConfigError(f"hub path has no hub.json: {hub}")

    raw_teams = _req(data, "teams")
    if not isinstance(raw_teams, list):
        raise ConfigError("'teams' must be a list of [[teams]] tables")
    teams = []
    for i, t in enumerate(raw_teams):
        tid = _req(t, "id", f"teams[{i}].")
        repo = Path(_req(t, "repo", f"teams[{i}]."))
        kind = _req(t, "kind", f"teams[{i}].")
        if kind not in KINDS:
            raise ConfigError(f"team '{tid}': kind must be one of {', '.join(KINDS)}, not '{kind}'")
        if not repo.is_dir():
            raise ConfigError(f"team '{tid}': repository path does not exist: {repo}")
        if any(x.id == tid for x in teams):
            raise ConfigError(f"team '{tid}' is listed twice")
        profile = t.get("profile")
        if profile is not None and (not isinstance(profile, str) or not profile):
            raise ConfigError(f"team '{tid}': profile must be a workflow profile name, not {profile!r}")
        teams.append(Team(tid, repo, kind, profile or "", *_review_keys(t, tid, kind),
                          *_focus_keys(t, tid, kind, base), *_readonly_keys(t, tid, kind),
                          _early_close_key(t, tid, kind)))

    _check_reviews(teams)

    launch = data.get("launch", {})
    answers = data.get("answers", {})
    loop = data.get("loop", {})
    goal = data.get("goal", {})
    run_dir, run_dir_note = _run_dir(data, base)
    cfg = Config(
        path=path,
        hub=hub,
        teams=teams,
        run_dir=run_dir,
        ho=_command(data.get("ho", "ho"), "ho", path.name),
        claude=_command(data.get("claude", "claude"), "claude"),
        permission_mode=launch.get("permission_mode", "auto"),
        extra_args=list(launch.get("extra_args", [])),
        default_answer=answers.get("default", DEFAULT_ANSWER),
        escalation_keywords=[k.lower() for k in answers.get("escalation_keywords", DEFAULT_KEYWORDS)],
        poll_seconds=int(loop.get("poll_seconds", 120)),
        session_idle_minutes=float(loop.get("session_idle_minutes", 20)),
        # the former single `session_timeout_minutes` is accepted as the maximum (design T2)
        session_max_minutes=float(loop.get("session_max_minutes", loop.get("session_timeout_minutes", 180))),
        limit_check_minutes=float(loop.get("limit_check_minutes", 60)),
        limit_checks=loop.get("limit_checks", 3),
        wrap_up_minutes=float(loop.get("wrap_up_minutes", 15)),
        until_strict=loop.get("until_strict", False),
        wake_grace_minutes=float(loop.get("wake_grace_minutes", 3)),
        no_progress_limit=int(loop.get("no_progress_limit", 2)),
        usage_backoff_minutes=int(loop.get("usage_backoff_minutes", 30)),
        usage_backoff_max_minutes=int(loop.get("usage_backoff_max_minutes", 300)),
        usage_pause_percent=loop.get("usage_pause_percent", 90),
        idle_ask=bool(loop.get("idle_ask", False)),
        idle_reask_minutes=loop.get("idle_reask_minutes", 60),
        keep_awake=_keep_awake(loop["keep_awake"]) if "keep_awake" in loop else KEEP_AWAKE_DEFAULT,
        owner_team=str(data.get("owner_team", "owner")),
        backlog_prefixes=_backlog_prefixes(data["backlog_prefixes"]) if "backlog_prefixes" in data else None,
        goal_max_sessions=_goal_limit(goal, "max_sessions", int),
        goal_max_hours=_goal_limit(goal, "max_hours", float),
        parallel_sessions=loop.get("parallel_sessions", 1),
        notes=tuple(n for n in (legacy_note, run_dir_note) if n),
        name=name.strip() if name else None,
    )
    _workflow(cfg, data.get("workflow", {}), base)
    if cfg.owner_team in cfg.team_ids():
        raise ConfigError(f"owner_team '{cfg.owner_team}' is the human owner and must not be listed in [[teams]]")
    if cfg.session_idle_minutes <= 0 or cfg.session_max_minutes <= 0:
        raise ConfigError("loop.session_idle_minutes and loop.session_max_minutes must be positive")
    if cfg.limit_check_minutes <= 0:
        raise ConfigError("loop.limit_check_minutes must be positive")
    n = cfg.limit_checks
    if isinstance(n, bool) or not isinstance(n, int) or n < 0:
        raise ConfigError(f"loop.limit_checks must be an integer of 0 or more, not {n!r}")
    if cfg.wrap_up_minutes < 0:
        raise ConfigError("loop.wrap_up_minutes must be 0 or more (0 turns the wrap-up off)")
    if not isinstance(cfg.until_strict, bool):
        raise ConfigError(f"loop.until_strict must be true or false, not {cfg.until_strict!r}")
    m = cfg.idle_reask_minutes
    if isinstance(m, bool) or not isinstance(m, int) or m < 0:
        raise ConfigError(f"loop.idle_reask_minutes must be an integer of 0 or more (0: only on hub activity), not {m!r}")
    if cfg.wake_grace_minutes <= 0:
        raise ConfigError("loop.wake_grace_minutes must be positive")
    ps = cfg.parallel_sessions
    if isinstance(ps, bool) or not isinstance(ps, int) or ps < 1:
        raise ConfigError(f"loop.parallel_sessions must be an integer of 1 or more, not {ps!r}")
    pct = cfg.usage_pause_percent
    if isinstance(pct, bool) or not isinstance(pct, int) or not 1 <= pct <= 100:
        raise ConfigError(f"loop.usage_pause_percent must be an integer from 1 to 100, not {pct!r}")
    if cfg.permission_mode == "bypassPermissions":
        raise ConfigError("launch.permission_mode 'bypassPermissions' is not allowed")
    if "--bare" in cfg.extra_args:
        raise ConfigError("launch.extra_args must not contain --bare (it skips the repository settings and login)")

    tri = data.get("triage")
    if tri:
        triage = Triage(
            team=_req(tri, "team", "triage."),
            teams=list(tri.get("teams", cfg.team_ids())),  # default: every team, the product team included
            max_per_handover=int(tri.get("max_per_handover", 3)),
        )
        for tid in [triage.team, *triage.teams]:
            if tid not in cfg.team_ids():
                raise ConfigError(f"triage: team '{tid}' is not configured in [[teams]]")
        if cfg.team(triage.team).kind != "product":
            raise ConfigError(f"triage: team '{triage.team}' must be a product team")
        cfg.triage = triage
    return cfg


def _review_keys(t: dict, tid: str, kind: str) -> tuple[list[str], int]:
    """`reviews` and `review_rounds` of a `[[teams]]` entry; only a reviewer may have them (reviewer-team-kind R1)."""
    for key in ("reviews", "review_rounds"):
        if key in t and kind != "reviewer":
            raise ConfigError(f"team '{tid}': {key} is a setting of a reviewer team (kind = \"reviewer\"), "
                              f"not of a {kind} team")
    reviews = t.get("reviews", [])
    if not isinstance(reviews, list) or not all(isinstance(r, str) and r for r in reviews):
        raise ConfigError(f"team '{tid}': reviews must be a list of team ids, not {reviews!r}")
    rounds = t.get("review_rounds", DEFAULT_REVIEW_ROUNDS)
    if isinstance(rounds, bool) or not isinstance(rounds, int) or rounds < 1:
        raise ConfigError(f"team '{tid}': review_rounds must be an integer of 1 or more, not {rounds!r}")
    return list(dict.fromkeys(reviews)), rounds


def _read_focus(path: Path) -> str:
    """The text of a focus file; OSError / UnicodeDecodeError / ValueError (empty) for the caller to report."""
    text = path.read_text(encoding="utf-8").strip()
    if not text:
        raise ValueError("is empty")
    return text


def _focus_keys(t: dict, tid: str, kind: str, base: Path) -> tuple[str | None, Path | None, str | None, str | None]:
    """`review_focus` or `review_focus_file` of a reviewer entry, one of the two (generic-reviewer-team G1)."""
    for key in ("review_focus", "review_focus_file"):
        if key in t and kind != "reviewer":
            raise ConfigError(f"team '{tid}': {key} is a setting of a reviewer team (kind = \"reviewer\"), "
                              f"not of a {kind} team")
    if "review_focus" in t and "review_focus_file" in t:
        raise ConfigError(f"team '{tid}': set review_focus or review_focus_file, not both (only one of the two may "
                          "be set)")
    if "review_focus" in t:
        text = t["review_focus"]
        if not isinstance(text, str) or not text.strip():
            raise ConfigError(f"team '{tid}': review_focus must be a non-empty string, not {text!r}")
        return text.strip(), None, None, None
    if "review_focus_file" in t:
        name = t["review_focus_file"]
        if not isinstance(name, str) or not name.strip():
            raise ConfigError(f"team '{tid}': review_focus_file must be a path to a UTF-8 text file, not {name!r}")
        path = (base / name).resolve()
        if not path.is_file():
            raise ConfigError(f"team '{tid}': review_focus_file '{path}' does not exist")
        try:
            text = _read_focus(path)
        except UnicodeDecodeError:
            raise ConfigError(f"team '{tid}': review_focus_file '{path}' cannot be read as UTF-8") from None
        except ValueError:
            raise ConfigError(f"team '{tid}': review_focus_file '{path}' is empty") from None
        except OSError as exc:
            raise ConfigError(f"team '{tid}': review_focus_file '{path}' cannot be read: {exc}") from None
        return None, path, name, text
    return None, None, None, None


READONLY_MODES = ("strict", "checks")
ALLOW_FORBIDDEN = (";", "&", "|", "<", ">", "`", "$(", "\n", "\r")


def _readonly_keys(t: dict, tid: str, kind: str) -> tuple[str, tuple[str, ...]]:
    """`readonly` and `readonly_allow` of a reviewer entry (reviewer-readonly-mode M1): missing means strict;
    checks needs a non-empty list of plain command prefixes; strict takes no list."""
    for key in ("readonly", "readonly_allow"):
        if key in t and kind != "reviewer":
            raise ConfigError(f"team '{tid}': {key} is a setting of a reviewer team (kind = \"reviewer\"), "
                              f"not of a {kind} team")
    mode = t.get("readonly", "strict")
    if mode not in READONLY_MODES:
        raise ConfigError(f"team '{tid}': readonly must be \"strict\" or \"checks\", not {mode!r}")
    if "readonly_allow" not in t:
        if mode == "checks":
            raise ConfigError(f"team '{tid}': readonly = \"checks\" needs readonly_allow, a non-empty list of "
                              "commands the reviewer may run in the reviewed repository")
        return mode, ()
    if mode != "checks":
        raise ConfigError(f"team '{tid}': readonly_allow is only valid with readonly = \"checks\" (the strict mode "
                          "allows no extra command)")
    allow = t["readonly_allow"]
    if not isinstance(allow, list) or not allow:
        raise ConfigError(f"team '{tid}': readonly_allow must be a non-empty list of command prefixes, not {allow!r}")
    for entry in allow:
        if not isinstance(entry, str) or not entry.strip():
            raise ConfigError(f"team '{tid}': readonly_allow entries must be non-empty strings, not {entry!r}")
        bad = next((op for op in ALLOW_FORBIDDEN if op in entry), None)
        if bad is not None:
            raise ConfigError(f"team '{tid}': readonly_allow entry {entry!r} contains the shell operator "
                              f"{bad!r}; an entry is one plain command prefix")
        try:
            words = shlex.split(entry, posix=False)
        except ValueError:
            words = None
        if not words or any(not w.strip("'\"") for w in words):
            raise ConfigError(f"team '{tid}': readonly_allow entry {entry!r} has an empty or unbalanced word")
    return mode, tuple(dict.fromkeys(e.strip() for e in allow))


EARLY_CLOSE_MODES = ("hold", "escalate", "warn")  # strictest first (early-close-waits-for-review D3)


def _early_close_key(t: dict, tid: str, kind: str) -> str:
    """`on_early_close` of a reviewer entry: `hold` (default), `escalate` or `warn` (early-close D2)."""
    allowed = ", ".join(f'"{m}"' for m in EARLY_CLOSE_MODES)
    if "on_early_close" in t and kind != "reviewer":
        raise ConfigError(f"team '{tid}': on_early_close is a setting of a reviewer team (kind = \"reviewer\"), "
                          f"not of a {kind} team; allowed values: {allowed}")
    mode = t.get("on_early_close", "hold")
    if mode not in EARLY_CLOSE_MODES:
        raise ConfigError(f"team '{tid}': on_early_close must be one of {allowed}, not {mode!r}")
    return mode


def strictest_early_close(modes) -> str:
    """`escalate` > `hold` > `warn` (D3); `hold` when none is given."""
    order = {"escalate": 0, "hold": 1, "warn": 2}
    found = sorted(set(modes), key=lambda m: order.get(m, 1))
    return found[0] if found else "hold"


def readonly_label(team: Team) -> str:
    """`readonly: strict` or `readonly: checks, 2 allowed` (reviewer-readonly-mode M6)."""
    if team.readonly_mode == "checks":
        return f"readonly: checks, {len(team.readonly_allow)} allowed"
    return "readonly: strict"


def _check_reviews(teams: list[Team]) -> None:
    """Every reviewed team is a configured technical team; several reviewers per team are allowed (G3)."""
    kinds = {t.id: t.kind for t in teams}
    for t in teams:
        for w in t.reviews:
            if w not in kinds:
                raise ConfigError(f"team '{t.id}': reviews '{w}', which is not configured in [[teams]]")
            if kinds[w] != "technical":
                raise ConfigError(f"team '{t.id}': reviews '{w}', which is a {kinds[w]} team; a reviewer reviews "
                                  "technical teams only")


def focus_source(cfg: Config, team: Team) -> str | None:
    """Where a reviewer's focus comes from, for display: the file as configured, `inline`, `profile <name>`, or None
    without a focus (generic-reviewer-team G4)."""
    if team.review_focus_file is not None:
        return team.review_focus_name or str(team.review_focus_file)
    if team.review_focus:
        return "inline"
    if "review-focus" in cfg.profile_of(team.id).templates:
        return f"profile {cfg.profile_of(team.id).name}"
    return None


def review_focus(cfg: Config, team_id: str, values: dict[str, str] | None = None,
                 problem=None) -> tuple[str, str] | None:
    """The reviewer's focus as (text, source) when a verdict prompt is built: its `review_focus`, its
    `review_focus_file` read now (the load-time text and a `problem` call when the re-read fails), else its
    profile's `review-focus` template rendered with `values`; None without a focus (G1)."""
    try:
        team = cfg.team(team_id)
    except KeyError:
        return None
    if team.kind != "reviewer":
        return None
    if team.review_focus_file is not None:
        try:
            text = _read_focus(team.review_focus_file)
        except (OSError, ValueError) as exc:
            if problem:
                problem(f"team '{team_id}': review_focus_file '{team.review_focus_file}' could not be read again "
                        f"({exc}); the text read at start is used")
            text = team.review_focus_loaded or ""
        return (text, focus_source(cfg, team)) if text else None
    if team.review_focus:
        return team.review_focus, "inline"
    profile = cfg.profile_of(team_id)
    if "review-focus" in profile.templates:
        try:
            text = profile.render("review-focus", values or {}).strip()
        except (KeyError, ValueError, workflow.ProfileError) as exc:
            if problem:
                problem(f"team '{team_id}': the review-focus template of profile '{profile.name}' failed: {exc}")
            return None
        return (text, f"profile {profile.name}") if text else None
    return None


def review_notes(cfg: Config) -> list[str]:
    """Notes of `check`, `dry-run` and the start summary that are not errors: a reviewer that reviews no team
    (reviewer-team-kind R10), a reviewer without a review focus (generic-reviewer-team G4)."""
    notes = [f"Note: reviewer team '{t.id}' reviews no team (reviews is empty); it only handles handovers addressed "
             "to it" for t in cfg.teams if t.kind == "reviewer" and not t.reviews]
    notes += [f"Warning: reviewer team '{t.id}' has no review focus (review_focus, review_focus_file or a "
              "review-focus template in its profile); it reviews only against the task and the rules the work had "
              "to follow" for t in cfg.teams if t.kind == "reviewer" and t.reviews and focus_source(cfg, t) is None]
    return notes


def review_lines(cfg: Config) -> list[str]:
    """`Review: app -> qa (focus: qa-focus.md, up to 3 rounds, readonly: checks, 2 allowed), security (focus: inline,
    up to 2 rounds, readonly: strict)` per reviewed team, for `check`, the start summary and dry-run
    (generic-reviewer-team G4, reviewer-readonly-mode M6)."""
    lines = []
    for worker, reviewers in cfg.review_map().items():
        parts = []
        for rid in reviewers:
            t = cfg.team(rid)
            src = focus_source(cfg, t)
            rounds = f"up to {t.review_rounds} round{'' if t.review_rounds == 1 else 's'}"
            parts.append(f"{rid} ({f'focus: {src}' if src else 'no focus'}, {rounds}, {readonly_label(t)}, "
                         f"on early close: {t.on_early_close})")
        lines.append(f"Review: {worker} -> {', '.join(parts)}")
    return lines


def _workflow(cfg: Config, section, base: Path) -> None:
    """`[workflow]` and the per-team `profile`: resolve every team's profile and load each one used, so a broken
    profile fails at start with exit 2 (workflow-profiles D1)."""
    if not isinstance(section, dict):
        raise ConfigError("[workflow] must be a table")
    unknown = sorted(set(section) - {"profile", "dir"})
    if unknown:
        raise ConfigError(f"workflow.{unknown[0]} is not a setting (allowed: profile, dir)")
    default = section.get("profile", workflow.DEFAULT_PROFILE)
    if not isinstance(default, str) or not default:
        raise ConfigError(f"workflow.profile must be a workflow profile name, not {default!r}")
    raw_dir = section.get("dir")
    if raw_dir is not None and (not isinstance(raw_dir, str) or not raw_dir):
        raise ConfigError(f"workflow.dir must be a path, not {raw_dir!r}")
    directory = (base / (raw_dir or workflow.DEFAULT_DIR)).resolve()
    if raw_dir is not None and not directory.is_dir():
        raise ConfigError(f"workflow.dir: the profile directory does not exist: {directory}")
    cfg.workflow_default = default
    cfg.workflow_dir = directory if directory.is_dir() else None
    for t in cfg.teams:
        t.profile = t.profile or default
        if t.profile in cfg.profiles:
            continue
        try:
            cfg.profiles[t.profile] = workflow.load_profile(t.profile, cfg.workflow_dir)
        except workflow.ProfileError as exc:
            raise ConfigError(f"team '{t.id}', workflow profile '{t.profile}': {exc}") from exc


def check_owner(cfg: Config, hub_teams: list[str]) -> None:
    """The owner must be a hub team (added to hub.json by hand), or escalation handovers cannot be sent."""
    if cfg.owner_team not in hub_teams:
        raise ConfigError(f"owner_team '{cfg.owner_team}' is not a team of the hub {cfg.hub} (`ho teams`); "
                          "add it to hub.json, run `ho validate` and `ho sync`")


def claude_version(cfg: Config) -> str:
    try:
        out = subprocess.run(cfg.claude + ["--version"], capture_output=True, text=True, timeout=60)
        return (out.stdout or out.stderr).strip() or f"unknown (exit {out.returncode})"
    except (OSError, subprocess.SubprocessError) as exc:
        return f"unknown ({exc})"


CLAUDE_LOGIN_TIMEOUT = 10  # seconds (claude-login-state D1); tests lower it
LOGGED_IN = "logged in"
NOT_LOGGED_IN = "NOT logged in - run `claude` and log in (sessions would fail)"


def claude_login(cfg: Config) -> str:
    """The login state from one read-only `claude auth status --json` (claude-login-state D1, D2, D6): no session,
    no tokens. Only the boolean `loggedIn` field is read; nothing else of the output is returned or kept."""
    env = {k: v for k, v in os.environ.items() if k not in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")}
    unknown = "login state unknown (`claude auth status` {})"
    try:
        out = subprocess.run(cfg.claude + ["auth", "status", "--json"], capture_output=True, text=True,
                             encoding="utf-8", errors="replace", timeout=CLAUDE_LOGIN_TIMEOUT, env=env,
                             stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return unknown.format("timed out")
    except (OSError, subprocess.SubprocessError):
        return unknown.format("not available")
    try:
        answer = json.loads(out.stdout or "")
    except ValueError:
        answer = None
    state = answer.get("loggedIn") if isinstance(answer, dict) else None
    if isinstance(state, bool):
        return LOGGED_IN if state else NOT_LOGGED_IN
    return unknown.format("gave no readable answer" if out.returncode == 0 else "not available")


def _backlog_prefixes(value) -> tuple[str, ...]:
    """Top-level `backlog_prefixes`: a list of prefixes (letters and digits, starting with a letter), upper-cased and
    de-duplicated in order (backlog-id-prefixes D1)."""
    if not isinstance(value, list):
        raise ConfigError(f"backlog_prefixes must be a list of prefixes such as [\"BL\", \"RB\"], not {value!r}")
    out = []
    for p in value:
        if not isinstance(p, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9]*", p):
            raise ConfigError(f"backlog_prefixes: {p!r} is no prefix (letters and digits, starting with a letter)")
        if p.upper() not in out:
            out.append(p.upper())
    return tuple(out)


def backlog_rule(cfg: Config) -> str:
    """The backlog-ID rule in use, for the start summary and `dry-run` (backlog-id-prefixes D5)."""
    if cfg.backlog_prefixes is None:
        return owner_items.default_rule_text()
    return ", ".join(cfg.backlog_prefixes) or "none"


def summary(cfg: Config, version: str, ho: str | None = None, login: str | None = None) -> str:
    """`ho`: the `ho` version line text, e.g. `0.2.0 (contract 1)` (ho-contract-check D4); `login`: the Claude Code
    login state, appended to the Claude Code line after `; ` (claude-login-state D3)."""
    lines = [*cfg.notes, f"Hub: {cfg.hub}", "Teams (in priority order):"]
    for t in cfg.teams:
        lines.append(f"  {t.id:<22} {t.kind:<9} {t.profile:<9} {t.repo}"
                     + (f"  (reviews {', '.join(t.reviews)})" if t.kind == "reviewer" and t.reviews else ""))
    lines += review_lines(cfg)
    lines += [n for n in review_notes(cfg) if n.startswith("Warning:")]
    if cfg.triage:
        lines.append(f"Triage: questions of {', '.join(cfg.triage.teams)} -> {cfg.triage.team}")
    custom = [n for n in dict.fromkeys(t.profile for t in cfg.teams) if n not in workflow.BUILTINS]
    overrides = [o for p in cfg.profiles_in_use() for o in p.overrides()]
    if cfg.workflow_dir and (custom or overrides):  # workflow-profiles D9
        parts = ([f"overrides: {', '.join(overrides)}"] if overrides else []) + (
            [f"user-defined: {', '.join(custom)}"] if custom else [])
        lines.append(f"Workflow profiles: {cfg.workflow_dir} ({'; '.join(parts)})")
    lines.append(f"Owner (escalations): {cfg.owner_team}")
    lines.append(f"Backlog IDs (owner questions): {backlog_rule(cfg)}")
    lines.append(f"Claude Code: {version}; {login}" if login else f"Claude Code: {version}")
    if ho:
        lines.append(f"ho: {ho}")
    if cfg.parallel_sessions > 1:
        lines.append(f"Parallel sessions: up to {cfg.parallel_sessions} (one per repository)")
    lines.append(f"Run directory: {cfg.run_dir}")
    return "\n".join(lines)
