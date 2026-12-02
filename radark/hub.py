"""Wrapper around the `ho` CLI. The dispatcher's hub writes are escalation handovers to the owner (`new`, `close` of
those), `sync` and, with a reviewer team, the review cycle (reviewer-team-kind R2-R5: a review request `new`, the
verdict `comment`, `close` of the answered request, `return`); other team handovers are never changed. The owner cockpit
answers as the owner team (`act`, owner-cockpit D5)."""
from __future__ import annotations

import json
import os
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

from . import clock
from .runner import kill_tree

TIMEOUT_S = 120  # awake time per hub command (harness-survive-sleep D3)
SLICE_S = 5  # one wait; timing out of a slice only means "not yet"
OWNER_ACTIONS = ("respond", "done", "ack", "decline")  # answers the owner cockpit can give (owner-cockpit D5)
READS = ("inbox", "show", "list")  # re-run once when killed by a sleep (D4); writes never are


class HoError(Exception):
    exit_code = 1

    def __init__(self, message: str, code: str = ""):
        super().__init__(message)
        self.code = code


class HoUsageError(HoError):
    exit_code = 1


class HoNotFound(HoError):
    exit_code = 2


class HoLifecycleError(HoError):
    exit_code = 3


class HoIntegrityError(HoError):
    exit_code = 4


class HoTimeout(HoError):
    """No answer within the awake-time limit; the process tree was killed (D5)."""


SUPPORTED_HO_CONTRACTS = (1,)  # JSON contract versions of `ho` this engine reads (ho-contract-check D2)
# radark-handover release tags this engine knows -> the JSON contract of their `ho` (pin-ho-contract-check D1).
# Update together with the `radark-handover` pin in pyproject.toml; radark/tests/test_ho_pin.py checks that the
# pinned tag is listed here with a contract in SUPPORTED_HO_CONTRACTS. The start check does not read it.
HO_RELEASE_CONTRACTS = {"v0.2.0": 1, "v0.2.1": 1}
VERSION_TIMEOUT_S = 60  # time limit of the start probe `ho --version --json`


HUB_LOCK = "hub-lock"  # `features` entry of an ho that serialises hub writes and sync (parallel-sessions D6)


@dataclass(frozen=True)
class HoVersion:
    version: str
    contract: int
    features: tuple = ()

    def line(self) -> str:
        return f"{self.version} (contract {self.contract})"

    @property
    def hub_lock(self) -> bool:
        return HUB_LOCK in self.features


def hub_lock_message(ho: HoVersion, sessions: int) -> str:
    """Why an ho without the hub lock cannot run parallel sessions (parallel-sessions D6)."""
    return (f"ho {ho.line()} does not report the hub lock (no \"{HUB_LOCK}\" in the features of "
            f"'ho --version --json'); parallel_sessions = {sessions} needs it, so that several sessions and the "
            "dispatcher can write to the hub at the same time. Install a radark-handover release with the hub lock, "
            "or set [loop] parallel_sessions = 1.")


def contracts_text(supported=SUPPORTED_HO_CONTRACTS) -> str:
    return " or ".join(str(c) for c in supported)


@dataclass(frozen=True)
class HoProbe:
    """One answer of `ho --version --json` (version-flag D3). kind: ok / missing / timeout / old / unsupported."""
    kind: str
    version: str | None = None
    contract: int | None = None
    features: tuple = ()
    exit_code: int | None = None
    error: str = ""


def probe_ho(cmd: list[str], hub: Path | None, timeout: float = VERSION_TIMEOUT_S,
             supported=SUPPORTED_HO_CONTRACTS) -> HoProbe:
    """Run `ho --version --json` once and classify the answer. With `hub=None`, HO_HUB is left as the environment
    has it (the version flag reads no configuration); HO_TEAM is always dropped."""
    env = dict(os.environ)
    if hub is not None:
        env["HO_HUB"] = str(hub)
    env.pop("HO_TEAM", None)
    try:
        proc = subprocess.run(list(cmd) + ["--version", "--json"], capture_output=True, env=env, timeout=timeout,
                              stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return HoProbe("timeout")
    except OSError as exc:
        return HoProbe("missing", error=str(exc))
    data = _json(proc.stdout.decode("utf-8", errors="replace"))
    version = data.get("version") if isinstance(data, dict) else None
    contract = data.get("contract", data.get("schema_version")) if isinstance(data, dict) else None
    if (proc.returncode != 0 or not isinstance(version, str) or not version
            or not isinstance(contract, int) or isinstance(contract, bool)):
        return HoProbe("old", exit_code=proc.returncode)
    features = data.get("features")
    features = tuple(f for f in features if isinstance(f, str)) if isinstance(features, list) else ()
    kind = "ok" if contract in supported else "unsupported"
    return HoProbe(kind, version, contract, features, proc.returncode)


def check_ho(cmd: list[str], hub: Path | None, timeout: float = VERSION_TIMEOUT_S,
             supported=SUPPORTED_HO_CONTRACTS, config_file: str = "the configuration file") -> HoVersion | str:
    """Probe `ho --version --json` once at start (ho-contract-check D1-D3). Returns the found version, or the one
    message that stops the dispatcher: missing, no answer, too old (no usable --version) or unsupported contract."""
    shown, needed = " ".join(cmd), contracts_text(supported)
    probe = probe_ho(cmd, hub, timeout, supported)
    if probe.kind == "timeout":
        return (f"ho '{shown}' did not answer '--version --json' within {timeout:g} s. "
                f"This radark-factory needs an ho with JSON contract {needed}.")
    if probe.kind == "missing":
        return (f"ho not found: cannot start '{shown}' ({probe.error}). This radark-factory needs an ho with JSON "
                f"contract {needed}: install radark-handover with that contract, or fix 'ho' in {config_file}.")
    if probe.kind == "old":
        how = f"exit {probe.exit_code}" if probe.exit_code != 0 else "no version in its answer"
        return (f"ho '{shown}' has no --version ({how}): it is older than this radark-factory supports. "
                f"Found: no version; needed: JSON contract {needed}. "
                f"Install a radark-handover release that has 'ho --version' with contract {needed}.")
    if probe.kind == "unsupported":
        return (f"ho '{shown}' is version {probe.version} with JSON contract {probe.contract}; this radark-factory "
                f"needs contract {needed}. Install a radark-handover release with contract {needed}, "
                f"or a radark-factory release that supports contract {probe.contract}.")
    return HoVersion(probe.version, probe.contract, probe.features)


_BY_EXIT = {1: HoUsageError, 2: HoNotFound, 3: HoLifecycleError, 4: HoIntegrityError}


def _json(stdout: str):
    try:
        return json.loads(stdout) if stdout.strip() else {}
    except ValueError:
        return {}


class Hub:
    def __init__(self, ho: list[str], hub: Path, *, awake=clock.awake, wall=time.time, timeout: float = TIMEOUT_S,
                 slice_s: float = SLICE_S):
        self.ho = list(ho)
        self.hub = Path(hub)
        self.awake, self.wall, self.timeout, self.slice_s = awake, wall, timeout, slice_s

    def _run(self, args: list[str], team: str | None = None, stdin: str | None = None) -> dict:
        env = dict(os.environ, HO_HUB=str(self.hub))
        env.pop("HO_TEAM", None)
        if team:
            env["HO_TEAM"] = team
        code, out, err, slept = self._call(args, env, stdin)
        stdout = out.decode("utf-8", errors="replace")
        data = _json(stdout)
        if slept and args[0] in READS and (code is None or (code != 0 and not data)):
            # killed or left hanging by a sleep: a read is safe to run once more (D4)
            code, out, err, slept = self._call(args, env, stdin)
            stdout = out.decode("utf-8", errors="replace")
            data = _json(stdout)
        if code is None:
            raise HoTimeout(f"no answer within {self.timeout:g} s")
        if code != 0:
            e = data.get("error", {}) if isinstance(data, dict) else {}
            message = (e.get("message") or err.decode("utf-8", errors="replace").strip()
                       or f"ho {' '.join(args)} failed")
            raise _BY_EXIT.get(code, HoError)(message, e.get("code", ""))
        if not isinstance(data, dict) or not data:
            raise HoError(f"ho {' '.join(args)} printed no JSON: {stdout[:200]!r}")
        return data

    def _call(self, args: list[str], env: dict, stdin: str | None) -> tuple[int | None, bytes, bytes, bool]:
        """Run `ho` once, waiting in slices until `timeout` seconds of awake time have passed, so a sleep in the
        middle adds no time (D3). Returns (exit code, or None after a timeout kill; stdout; stderr; whether the
        computer slept during the call)."""
        wall0, awake0 = self.wall(), self.awake()
        proc = subprocess.Popen(  # bytes: text mode would turn the body's LF into CRLF on Windows
            self.ho + args + ["--json"], stdin=subprocess.PIPE if stdin is not None else None,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env,
        )
        data = stdin.encode("utf-8") if stdin is not None else None
        code = None
        while True:
            try:
                out, err = proc.communicate(data, timeout=self.slice_s)
                code = proc.returncode
                break
            except subprocess.TimeoutExpired:
                data = None  # sent with the first wait only
                if self.awake() - awake0 >= self.timeout:
                    kill_tree(proc)
                    try:
                        out, err = proc.communicate(timeout=self.slice_s)
                    except subprocess.TimeoutExpired:
                        out, err = b"", b""
                    break
        gap = (self.wall() - wall0) - (self.awake() - awake0)
        return code, out or b"", err or b"", gap >= clock.SLEEP_MIN_S


    def inbox(self, team: str) -> dict:
        return self._run(["inbox"], team=team)

    def show(self, handover_id: str, team: str | None = None) -> dict:
        return self._run(["show", handover_id], team=team)

    def sent_by(self, team: str) -> list[dict]:
        """Handovers created by `team` (used to see new handovers after a session)."""
        return self._run(["list", "--from", team, "--status", "all"]).get("items", [])

    def teams(self) -> list[str]:
        return [t["id"] for t in self._run(["teams"]).get("teams", [])]

    # ---- writes (escalation handovers only, design E7)

    def new(self, team: str, to: str, title: str, body: str, *, expects: str = "response",
            tags: list[str] = (), refs: list[str] = (), auto_close: bool = True) -> dict:
        """Create a handover from `team`; the body goes through stdin. Returns the summary (with `id`)."""
        args = ["new", "--to", to, "--expects", expects, "--title", title, "--body", "-"]
        for tag in tags:
            args += ["--tag", tag]
        for ref in refs:
            args += ["--ref", ref]
        if auto_close:
            args.append("--auto-close")
        return self._run(args, team=team, stdin=body)

    def close(self, handover_id: str, team: str, message: str, force: bool = False) -> dict:
        return self._run(["close", handover_id, "-m", message] + (["--force"] if force else []), team=team)

    def comment(self, handover_id: str, team: str, body: str) -> dict:
        """`ho comment <ID> --body -` as `team` (reviewer-team-kind R3: the verdict on the task)."""
        return self._run(["comment", handover_id, "--body", "-"], team=team, stdin=body)

    def return_part(self, handover_id: str, to: str, team: str, body: str) -> dict:
        """`ho return <ID> --to <team> --body -` as the sender `team` (reviewer-team-kind R3, R5)."""
        return self._run(["return", handover_id, "--to", to, "--body", "-"], team=team, stdin=body)

    # ---- the owner cockpit (owner-cockpit D4, D5): reads and answers as the owner team

    def addressed_to(self, team: str) -> list[dict]:
        """Every handover addressed to `team`, any status, with `my_state` for `team`."""
        return self._run(["list", "--to", team, "--status", "all"], team=team).get("items", [])

    def all_handovers(self, team: str) -> list[dict]:
        """Every handover of the hub, any status, listed as `team` (any registered team may list)."""
        return self._run(["list", "--status", "all"], team=team).get("items", [])

    def act(self, action: str, handover_id: str, team: str, body: str = "") -> dict:
        """`ho respond|done|ack|decline <ID> --body -` as `team`; an empty body for `done` / `ack` sends none."""
        if action not in OWNER_ACTIONS:
            raise HoUsageError(f"not an owner action: {action}")
        args = [action, handover_id]
        if body:
            return self._run(args + ["--body", "-"], team=team, stdin=body)
        return self._run(args, team=team)

    def sync(self) -> dict:
        return self._run(["sync"])
