"""CLI and loop: python -m radark [--config FILE]
run|once|dry-run|plan|status|test-slot|escalations|clear|keep|note|wrap-up|cockpit|example-config.

Without --config the configuration file is radark.toml in the current directory, or the legacy harness.toml
(radark-config-names D1)."""
from __future__ import annotations

import argparse
import ctypes
import dataclasses
import datetime as dt
import hashlib
import json
import math
import os
import re
import signal
import subprocess
import sys
import threading
import time
import traceback
from contextlib import contextmanager
from pathlib import Path

from . import banner
from . import config as config_mod
from . import forecast
from . import machine as machine_mod
from . import owner_items
from . import prompts
from . import select as sel
from . import waits as waits_mod
from . import workflow
from .awake import FORMS as KEEP_AWAKE_FORMS, KeepAwake, Keeper, cover_end_time, parse_keep_awake, wanted
from .clock import Sleep, SleepWatch, awake, parse_until
from .hub import Hub, HoError, HoNotFound, check_ho, hub_lock_message
from .runner import (END_TIME, OWNER_HARD, OWNER_STOP, OWNER_WRAP_UP, STOP, WRAP_UP, Runner, SessionResult,
                     kill_pid_tree, read_markers, session_temp_dir)
from .state import GoalRun, RunLog, State, now_ts, read_goal, write_json_atomic
from .workflow import branch_heads, commits_outside, git_out, new_commits  # noqa: F401 (moved; kept importable)

CONSULT_TOOLS = ["Read", "Grep", "Glob"]
BUDGET_OPTIONS = {"five_hour": "--budget-5h", "seven_day": "--budget-7d"}  # run usage budget (run-usage-budget D1)
GOAL_EXIT = {"complete": 0, "stopped": 0, "blocked": 4, "stalled": 5, "limit": 6}  # goal-run design G7
IDLE_REGULAR_LIMIT = 3  # did_regular verdicts in a row before the idle ask waits as after none (goal-ends-with-run D0)
GOAL_STALL_LIMIT = 2  # consecutive goal checks without new hub activity end the run (design G4)
GOAL_IDLE_CHECKS_LIMIT = 3  # goal checks in a row with no other session end the run (goal-run-no-default-cap D5)
USAGE_MARGIN_S = 60  # after a window's reported reset: covers clock skew against the server (design D3)
USAGE_REMINDER_S = 3600  # one console reminder per hour during a long usage wait (design D6)
WRAP_UP_FILE = "WRAP_UP"  # the owner's wrap-up on demand, next to PAUSE / STOP (owner-wrap-up-on-demand D1)
WRAP_UP_REQUEST = "wrap-up-request.json"  # the texts for the hooks, per session run ID (D3)


class HooksNotLoaded(Exception):
    pass


# -- lock ---------------------------------------------------------------------------

def pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":  # os.kill(pid, 0) would terminate the process on Windows
        handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        code = ctypes.c_ulong()
        ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
        ctypes.windll.kernel32.CloseHandle(handle)
        return code.value == 259  # STILL_ACTIVE
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def process_started(pid: int) -> float | None:
    """Unix time a running process was created; None when unknown (then it is never killed by PID)."""
    if os.name != "nt" or pid <= 0:
        return None
    kernel32 = ctypes.windll.kernel32
    handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return None
    times = [ctypes.c_ulonglong() for _ in range(4)]  # FILETIMEs: creation, exit, kernel, user
    ok = kernel32.GetProcessTimes(handle, *(ctypes.byref(t) for t in times))
    kernel32.CloseHandle(handle)
    return (times[0].value - 116444736000000000) / 1e7 if ok else None


class Lock:
    def __init__(self, path: Path):
        self.path = path

    def acquire(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        for _ in range(2):
            try:
                fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            except FileExistsError:
                try:
                    pid = int(self.path.read_text().strip() or 0)
                except (OSError, ValueError):
                    pid = 0
                if pid_alive(pid):
                    raise SystemExit(f"Another dispatcher (PID {pid}) holds {self.path}; not starting.")
                print(f"{stamp()}  ! replacing stale lock {self.path} (PID {pid} is not running)")
                self.path.unlink(missing_ok=True)
                continue
            with os.fdopen(fd, "w") as fh:
                fh.write(str(os.getpid()))
            return
        raise SystemExit(f"Could not create lock {self.path}")

    def release(self) -> None:
        self.path.unlink(missing_ok=True)


# -- parallel sessions (parallel-sessions D1) -----------------------------------------------

class BigLock:
    """One re-entrant lock around all shared dispatcher state: state, run log, console, goal record, usage
    readings. Dispatcher code runs while holding it; it is released only around waits (a session, a nap, waiting
    for a worker), so a session never runs while the lock is held."""

    def __init__(self):
        self._lock = threading.RLock()
        self._depth = threading.local()

    def __enter__(self):
        self._lock.acquire()
        self._depth.n = getattr(self._depth, "n", 0) + 1
        return self

    def __exit__(self, *exc) -> None:
        self._depth.n -= 1
        self._lock.release()

    @contextmanager
    def released(self):
        """Release the lock fully for a wait, then take it back as deep as before; a no-op when not held."""
        n = getattr(self._depth, "n", 0)
        for _ in range(n):
            self._lock.release()
        self._depth.n = 0
        try:
            yield
        finally:
            for _ in range(n):
                self._lock.acquire()
            self._depth.n = n


class Work:
    """One worker: a session's path to its end (run_candidate / resume_with_answer / idle ask / goal check) with
    its own runner, limit-check runner and per-session fields (parallel-sessions D1)."""

    def __init__(self, kind: str, team: str | None = None, repo: str | None = None, handover: str | None = None,
                 runner: Runner | None = None):
        self.kind, self.team, self.repo, self.handover = kind, team, repo, handover
        self.runner, self.check_runner = runner, None
        self.cleanup_pending: str | None = None  # key of the ended goal named in the prompt being built (D2)
        self.running_id: str | None = None  # its entry in state.meta["running"]
        self.info: dict | None = None  # team, handover, phase (and title) of its session now running
        # team, handover, phase (and title) of the work it was launched for: work in progress from the launch on,
        # also before its session starts and between two of its sessions (wip-names-starting-work D1)
        self.planned: dict | None = None
        self.thread: threading.Thread | None = None
        self.done, self.result, self.error = False, None, None


# -- dispatcher -----------------------------------------------------------------------

class Dispatcher:
    def __init__(self, cfg: config_mod.Config, hub: Hub | None = None, runner: Runner | None = None, out=None,
                 watch: SleepWatch | None = None, runner_factory=None):
        self.cfg = cfg
        self.hub = hub or Hub(cfg.ho, cfg.hub)
        self.runner = runner
        self.runner_factory = runner_factory or Runner  # a runner per parallel worker (tests inject fakes)
        self.lock = BigLock()
        self._local = threading.local()
        self._serial = Work("serial")  # the context of the one-session path and of direct calls
        self._sessions: dict[int, dict] = {}  # id(work) -> team, handover, phase of its running session
        self.workers: list[Work] = []
        self.runners: dict[str, Runner] = {}  # parallel workers' runners by team
        self._wake = threading.Event()  # a worker ended
        self._sleeps = 0  # sleeps reported so far: every running session applies its own wake grace (D9)
        self._job_warned = False
        self._parallel = False  # the parallel loop runs: SIGINT is handled by it
        self._fatal: int | None = None
        self._error: BaseException | None = None
        self._goal_end: tuple[str, str] | None = None  # a goal verdict ended the run; ends after the workers (D3)
        self._goal_wait_hub: str | None = None  # hub state of the last goal check that ran next to work (D3)
        self._sent_scan: dict[str, list[dict]] | None = None  # this iteration's `ho list --from` per team
        self._fetched: tuple[dict, dict] | None = None  # inboxes and shows read by `holds`, reused by `snapshot`
        self._seen: tuple[dict, dict] | None = None  # the last fetch, kept for `item_team` (read-only views D1)
        self._sender_waits: dict[str, list[dict]] = {}  # the last selection's decision requests (decision-request D5)
        self._review_gates: dict[str, list[dict]] = {}  # the last selection's review gates (reviewer-team-kind R6)
        self._condition_waits: list[dict] = []  # the last selection's held waits (session-wait-holds-item D8)
        self.dry = False  # dry-run: reads only, writes no goal.json
        self._saved_pauses: list | None = None  # the pauses as last written to goal.json (goal-ordering D4)
        self._started_once = False
        self._drain_note = False
        self._print = out or console_print
        self.state = State(cfg.run_dir / "state.json")
        self.log = RunLog(cfg.run_dir / "runs.jsonl")
        self.stop_after_session = False
        self._interrupts = 0
        self._usage_announced = None  # (window, until) of the usage wait last printed by this process
        self._usage_note = 0.0  # time of the last usage wait line, for the hourly reminder
        self.goal: GoalRun | None = None
        self.budget: dict[str, int] = {}  # usage budget of this run per window, from the options; never stored
        self.until: float | None = None  # end time of this run (epoch seconds), from `--until`; never stored
        self.until_strict = False  # running sessions end by the end time + wrap-up grace (strict-end-time D1)
        self._end_hint = False  # the default mode's hint was printed in this run (strict-end-time D6)
        self.keep_awake: KeepAwake = cfg.keep_awake  # `--keep-awake` replaces it for the run; never stored
        self.keeper: Keeper | None = None  # the thread that holds the Windows request (keep-awake D4)
        self.watch = watch or SleepWatch()
        # idle re-ask by awake time (goal-ends-with-run D4): awake reading at the end of the last session or at start
        self._idle_mark = self.awake_now()
        self._idle_retry = False  # an interrupted idle ask runs again when the loop is idle (sleep-aware D6)
        self.machine: machine_mod.Machine | None = None  # the machine layer; set by main (machine-wide-instances)
        self._machine_wait: tuple[int, int, int] | None = None  # (own, other, limit) of the machine wait printed
        # wrap-up on demand (owner-wrap-up-on-demand D2-D8): the request once seen, the running sessions by worker,
        # the work sessions asked (by session run ID) and the last asked step's end per handover
        self._wrap_req: dict | None = None
        self._live: dict[int, dict] = {}
        self._wrap_asked: dict[str, dict] = {}
        self._wrap_ended: dict[str, dict] = {}

    # ---- per-worker context (parallel-sessions D1)

    def ctx(self) -> Work:
        return getattr(self._local, "work", None) or self._serial

    @property
    def check_runner(self) -> Runner | None:
        """The limit check next to this context's work session (check-session D2)."""
        return self.ctx().check_runner

    @check_runner.setter
    def check_runner(self, runner: Runner | None) -> None:
        self.ctx().check_runner = runner

    @property
    def _cleanup_pending(self) -> str | None:
        return self.ctx().cleanup_pending

    @_cleanup_pending.setter
    def _cleanup_pending(self, key: str | None) -> None:
        self.ctx().cleanup_pending = key

    @property
    def _running(self):
        """The running session (team, handover, phase) for `suspend`; a list when several run; None when none."""
        infos = [{k: i[k] for k in ("team", "handover", "phase")} for i in self._sessions.values()]
        return None if not infos else infos[0] if len(infos) == 1 else infos

    def wip(self) -> list[dict]:
        """Work in progress of the other workers, for the idle ask and the goal check (D3): every live worker in
        launch order with its running session, else the work it was launched for (wip-names-starting-work D2);
        sessions of no worker (the serial path) as before."""
        mine = self.ctx()
        out, seen = [], set()
        for w in list(self.workers):
            seen.add(id(w))
            if w is mine or w.done:
                continue
            info = w.info if id(w) in self._sessions else None
            if info or w.planned:
                out.append(info or w.planned)
        out += [info for key, info in self._sessions.items() if key != id(mine) and key not in seen]
        return out

    def repo_key(self, team: str) -> str:
        """A team's repository as a comparable key: two teams sharing one repository are one (D2)."""
        try:
            return os.path.normcase(str(Path(self.cfg.team(team).repo).resolve()))
        except KeyError:
            return team

    def awake_now(self) -> float:
        """Awake seconds from the sleep watch's clock (a fake one in tests)."""
        return getattr(self.watch, "clock", awake)()

    def get_runner(self) -> Runner:
        work = self.ctx()
        if work is not self._serial and work.runner is not None:
            return work.runner
        if self.runner is None:
            self.runner = Runner(self.cfg)
        return self.runner

    def get_check_runner(self) -> Runner:
        if self.check_runner is None:
            self.check_runner = Runner(self.cfg)
        return self.check_runner

    def out(self, text: str = "") -> None:
        with self.lock:  # whole lines, never mixed (parallel-sessions D4)
            self._print(text)

    def problem(self, text: str) -> None:
        """One marked console line for a problem, printed where it is logged (design D5)."""
        self.out(f"{stamp()}  ! {text}")

    def slept(self) -> Sleep | None:
        """Report a sleep of the computer once: console line, `suspend` event, goal run's slept time (design D2, D7)."""
        with self.lock:
            return self._slept()

    def _slept(self) -> Sleep | None:
        self.keep_awake_changes()  # called on every loop and runner iteration (keep-awake D6)
        s = self.watch.check()
        if s is None:
            return None
        self._sleeps += 1
        self.log.write("suspend", start=s.start, end=s.end, seconds=round(s.seconds), during=self._running)
        self.problem(f"computer slept {stamp(s.start)}{sym('–')}{stamp(s.end)} ({duration_text(s.seconds)}) "
                     "- not counted")
        if self.goal:
            self.goal.slept_s += s.seconds
            self.goal_save()
        return s

    # ---- selection

    def snapshot(self, held: dict[str, list] | None = None) -> tuple[list, dict, dict, dict]:
        """(teams, inboxes, shows, held) that selection reads; shared by the loop, dry-run and plan
        (predict-next-steps D6). held: by default the holds stored in the records (design H4)."""
        if held is None:
            held = {hid: rec["waiting_for"] for hid, rec in self.state.records.items() if rec.get("waiting_for")}
        fetched, self._fetched = self._fetched, None  # read by `holds` just before: no second `ho show` (D4)
        inboxes, shows = fetched or self.fetch()
        return [(t.id, t.kind) for t in self.cfg.teams], inboxes, shows, held

    def fetch(self) -> tuple[dict, dict]:
        """Every team's inbox and the `ho show` of every handover selection reads; a failed `ho show` is left out."""
        inboxes = {t.id: self.hub.inbox(t.id) for t in self.cfg.teams}
        shows = {}
        for hid in sorted(sel.handovers_to_show(inboxes, self.state.records)):
            try:
                shows[hid] = self.hub.show(hid)
            except HoError as exc:
                self.problem(f"ho show {hid} failed: {exc}")
        self._seen = inboxes, shows
        return inboxes, shows

    def plan(self, held: dict[str, list] | None = None, dry: bool = False) -> list[sel.Candidate]:
        """`dry`: a dry run only reports the items it would finish without an archive phase."""
        teams, inboxes, shows, held = self.snapshot(held)
        cond = self.condition_waits(inboxes, shows, dry)  # before candidates (session-wait-holds-item D4)
        self._sender_waits = sel.sender_waits(teams, inboxes, shows, self.state.records)
        reviews = self.cfg.review_map()
        gates = self.review_gates(teams, inboxes, shows, dry) if reviews else {}
        if not dry:
            self.update_sender_holds(self._sender_waits, inboxes, shows)
        for hid in self.closed_without_archive(shows):
            if dry:
                rec = self.state.get(hid) or {}
                self.out(f"Would finish: {rec.get('team')} {hid} (closed by the author; profile "
                         f"{self.profile(rec.get('team')).name} has no archive phase)")
            else:
                self.finish_without_archive(hid)
        if self.goal is None:
            return sel.ordered(sel.candidates(teams, inboxes, shows, self.state.records, held,
                                              self.cfg.team_phases(), reviews=reviews, gates=gates, waits=cond))
        self.goal_pauses_update(shows)  # lift, invalid, gone wrong before selection (goal-ordering D4-D6)
        skips, work = self.goal_skips()
        skipped: list[sel.Candidate] = []
        cands = sel.candidates(teams, inboxes, shows, self.state.records, held, self.cfg.team_phases(),
                               skip=skips, skipped=skipped, reviews=reviews, gates=gates, waits=cond)
        team_holds = self.goal_team_holds()
        if team_holds:  # a paused team's non-goal work (goal-ordering-holds-and-lifts D3)
            skipped += [c for c in cands if c.team in team_holds and c.handover not in work]
            cands = [c for c in cands if not (c.team in team_holds and c.handover not in work)]
        for c in cands:
            c.goal_work = c.handover in work
        if not dry:
            self.goal_skip_notices(skipped, skips, cands, team_holds, work)
        return sel.ordered(cands)

    # ---- the reviewer team (reviewer-team-kind)

    def sent_now(self) -> dict[str, list[dict]]:
        """This iteration's `ho list --from` per team, read now when there is none (dry-run, plan, tests)."""
        if self._sent_scan is None:
            self._sent_scan = self.scan_sent()[0]
        return self._sent_scan

    def review_gates(self, teams, inboxes, shows, dry: bool = False) -> dict[str, list[dict]]:
        """The tasks waiting for a reviewer's verdict (R6); outside a dry run one console line and run-log event per
        change of state, kept in the record for `status`."""
        gates = sel.review_gates(teams, self.cfg.review_map(), inboxes, shows, self.sent_now(), self.state.records)
        self._review_gates = gates
        if dry:
            return gates
        changed = False
        for hid, rec in self.state.records.items():
            new = gates.get(hid)
            if (rec.get("review_gate") or None) == new:
                continue
            changed = True
            if new:
                rec["review_gate"] = new
                self.log.write("review_gate", handover=hid, team=rec.get("team"), waits=new)
                self.out(f"{stamp()}  {hid} ({rec.get('team')}) {sel.gate_text(new)}; the sender's review waits")
            else:
                rec.pop("review_gate", None)
        if changed:
            self.state.save()
        return gates

    def review_step(self) -> None:
        """Process answered review requests, then send the requests for new `done`s (R2, R3); a step without a
        session, before selection. A hub write makes the next selection read the hub again."""
        reviews = self.cfg.review_map()
        if not reviews or self.dry:
            return
        sent = self.sent_now()
        wrote = self.early_closes(sent, reviews)  # before the verdicts: an unprocessed answer is still open (D1)
        wrote = self.process_verdicts(sent, reviews) or wrote
        wrote = self.settle_reviews(reviews, fresh=wrote) or wrote
        wrote = self.request_reviews(sent, reviews) or wrote
        if wrote:
            self.sync_hub()
            self._fetched = None
            for team in reviews:
                try:
                    sent[team] = self.hub.sent_by(team)
                except HoError as exc:
                    self.problem(f"ho list --from {team} failed: {exc}")

    def review_range(self, team: str, rec: dict) -> dict:
        """The task's commit range in the technical repository (R4): from the current branch head in the snapshot of
        the item's first work session (fallback: the parent of the first commit since its first session), to the
        branch head now."""
        repo = self.cfg.team(team).repo
        to = (workflow.git_out(repo, "rev-parse", "HEAD") or "").strip() or None
        frm = None
        sessions = [x for x in rec.get("sessions") or [] if x.get("team") == team]
        base = next((x.get("base") for x in sessions if x.get("base")), None)
        if to and base and base.get("heads"):
            best = None
            for h in base["heads"]:
                n = workflow.git_out(repo, "rev-list", "--count", f"{h}..HEAD")
                if n is not None and n.strip().isdigit() and workflow.git_out(
                        repo, "merge-base", "--is-ancestor", h, "HEAD") is not None:
                    if best is None or int(n) < best[0]:
                        best = (int(n), h)
            frm = best[1] if best else None
        if to and frm is None and sessions:
            first = (workflow.git_out(repo, "rev-list", "--reverse", f"--since={sessions[0].get('started')}", "HEAD")
                     or "").split()
            frm = f"{first[0]}^" if first else None
        return {"from": frm, "to": to}

    def request_reviews(self, sent: dict[str, list[dict]], reviews: dict[str, list[str]]) -> bool:
        """One review request per reviewer per `done` of a reviewed team (R2, generic-reviewer-team G3): the hub is the
        source of truth, checked per reviewer, so a restart never loses or duplicates a request of any reviewer.
        Returns whether a request was sent."""
        wrote = False
        shows = (self._fetched or ({}, {}))[1]  # this iteration's fetch; after a session: read now
        for hid, rec in list(self.state.records.items()):
            worker = rec.get("team")
            reviewers = reviews.get(worker) or []
            if not reviewers or rec.get("phase") != "done" or self.state.blocked(hid):
                continue
            show = shows.get(hid)
            if show is None:
                try:
                    show = self.hub.show(hid)
                except HoError as exc:
                    self.problem(f"ho show {hid} failed: {exc}")
                    continue
            done_at = sel.latest_done(show, worker)
            if not done_at:
                continue
            entries = review_entries(rec)
            if show.get("from") and rec.get("author") != show.get("from"):
                rec["author"] = show["from"]  # the task's author, for the open-review rule (early-close D7)
            if sel.is_closed(show) and (not show.get("auto_close") or entries):
                continue  # closed by its author: reviewed only when auto-closed at the done (R2)
            rng = None
            for reviewer in reviewers:
                earlier = sel.review_requests(sent.get(worker) or [], hid, reviewer)
                if any(h.get("created", "") > done_at for h in earlier):
                    continue
                rnd = len(earlier) + 1
                title = show.get("title") or rec.get("title") or ""
                rng = rng or self.review_range(worker, rec)
                previous = dict(entries.get(reviewer) or {})
                last = [v for v in sel.verdicts(show, worker) if v["reviewer"] == reviewer]
                if last:
                    previous["reasons"] = last[-1]["reasons"]
                repo = self.cfg.team(worker).repo
                rules = [str(repo / n) for n in ("CLAUDE.md", "AGENTS.md") if (repo / n).is_file()]
                body = prompts.review_request_body(task=hid, title=title, team=worker, repo=str(repo), rnd=rnd,
                                                   rng=rng, previous=previous if rnd > 1 else None, instructions=rules)
                try:
                    rid = self.hub.new(worker, reviewer, prompts.review_request_title(title), body,
                                       tags=[sel.REVIEW_TAG], refs=[hid], auto_close=False)["id"]
                except (HoError, KeyError) as exc:
                    self.log.write("review_request_failed", handover=hid, team=worker, reviewer=reviewer,
                                   error=str(exc))
                    self.problem(f"could not send the review request for {hid} to {reviewer}: {exc}")
                    continue
                wrote = True
                entries[reviewer] = {"request": rid, "round": rnd, "range": rng, "sent": now_ts()}
                rec["reviews"] = entries
                rec.pop("review", None)  # the RB-044 single-reviewer key, read by `review_entries`
                self.log.write("review_requested", handover=hid, team=worker, request=rid, reviewer=reviewer,
                               round=rnd, range=rng)
                self.out(f"{stamp()}  {worker} {hid}: done; review request {rid} sent to {reviewer} (round {rnd})")
                self.state.save()
        return wrote

    def process_verdicts(self, sent: dict[str, list[dict]], reviews: dict[str, list[str]]) -> bool:
        """Handle every open review request its reviewer answered or declined (R3), for every (worker, reviewer)
        pair: the verdict is commented on the task as the worker, the request closed; `settle_reviews` returns the
        task (generic-reviewer-team G3). Returns whether the hub changed."""
        wrote = False
        for worker, reviewer in ((w, r) for w, rs in reviews.items() for r in rs):
            for h in sent.get(worker) or []:
                if h.get("status") == "closed" or not sel.is_review_request(h, self.state.records):
                    continue
                if reviewer not in (h.get("to") or []):
                    continue
                task = next(r for r in h.get("refs") or [] if (self.state.get(r) or {}).get("team") == worker)
                rid, part = h["id"], (h.get("recipients") or {}).get(reviewer, "pending")
                if self.state.blocked(rid):
                    continue
                if part == "declined":
                    self.escalate(rid, reviewer, "reviewer declined the review", title=None)
                    continue
                if part != "answered":
                    continue
                try:
                    shown = self.hub.show(rid)
                except HoError as exc:
                    self.problem(f"ho show {rid} failed: {exc}")
                    continue
                answers = [e for e in shown.get("events", []) if e.get("team") == reviewer
                           and e.get("action") == "respond"]
                body = answers[-1].get("body") if answers else ""
                verdict = sel.parse_verdict(body)
                if verdict is None:
                    wrote = self.verdict_missing(rid, worker, reviewer, task, shown) or wrote
                    continue
                wrote = self.record_verdict(rid, worker, reviewer, task, verdict, body,
                                            sel.review_requests(sent.get(worker) or [], task, reviewer)) or wrote
        return wrote

    def verdict_missing(self, rid: str, worker: str, reviewer: str, task: str, shown: dict) -> bool:
        """An answer without a verdict line goes back to the reviewer once; the second is escalated (R3)."""
        returned = [e for e in shown.get("events", []) if e.get("action") == "return" and e.get("target") == reviewer]
        if returned:
            self.escalate(rid, reviewer, "review without a verdict")
            return False
        try:
            self.hub.return_part(rid, reviewer, worker, prompts.VERDICT_FORMAT_REMINDER)
        except HoError as exc:
            self.problem(f"could not return {rid} to {reviewer}: {exc}")
            return False
        self.log.write("review_without_verdict", handover=task, request=rid, reviewer=reviewer)
        self.problem(f"{reviewer} {rid}: answer without a verdict line; returned to {reviewer} once")
        return True

    def record_verdict(self, rid: str, worker: str, reviewer: str, task: str, verdict: str, body: str,
                       requests: list[dict]) -> bool:
        """Comment the verdict on the task (once per request), close the request, log it (R3); a rejection is settled
        by `settle_reviews` once every reviewer has answered (generic-reviewer-team G3)."""
        rnd = next((i for i, h in enumerate(requests, 1) if h["id"] == rid), len(requests) or 1)
        reasons = sel.verdict_reasons(body)
        try:
            task_show = self.hub.show(task)
        except HoError as exc:
            self.problem(f"ho show {task} failed: {exc}")
            return False
        on_task = True
        try:
            if not any(v["request"] == rid for v in sel.verdicts(task_show, worker)):
                try:
                    self.hub.comment(task, worker, sel.verdict_comment(reviewer, rnd, rid, verdict, reasons))
                except HoError as exc:
                    if not sel.is_closed(task_show):
                        raise
                    on_task = False  # `ho` refuses a comment on a closed handover (early-close A2)
                    self.problem(f"{task} is closed and takes no comment ({exc}); the verdict of {rid} stays in "
                                 "the review request and the run log")
            self.hub.close(rid, worker, f"Verdict {verdict}; " + (f"recorded on {task} by the dispatcher." if on_task
                           else f"{task} is closed; the verdict is kept in this request and the run log."))
        except HoError as exc:
            self.problem(f"could not record the verdict of {rid} on {task}: {exc}")
            return True
        self.log.write("review_verdict", handover=task, team=worker, request=rid, reviewer=reviewer, round=rnd,
                       verdict=verdict)
        self.out(f"{stamp()}  {reviewer} {rid}: verdict {verdict} for {task} (round {rnd})")
        rec = self.state.get(task)
        if rec is not None:
            entries = review_entries(rec)
            entry = entries.setdefault(reviewer, {"request": rid, "round": rnd})
            entry["verdict"] = verdict
            if entry.get("request") == rid:  # read by the early-close settlement when the task took no comment
                entry.update(reasons=reasons, at=now_ts(), round=rnd)
            rec["reviews"] = entries
            rec.pop("review", None)
        self.state.save()
        return True

    def settle_reviews(self, reviews: dict[str, list[str]], fresh: bool = False) -> bool:
        """Settle a round (generic-reviewer-team G3): when every reviewer of a task's worker has a verdict newer than
        the worker's latest `done` and at least one rejected, return the task once (or escalate it, or only note the
        wait for a closed task or an unconfigured sender). One return per `done`, also across a restart: a return to
        the worker newer than the `done` already settles it. `fresh`: the hub changed in this step, read it again.
        Returns whether the hub changed."""
        wrote = False
        shows = {} if fresh else (self._fetched or ({}, {}))[1]
        for hid, rec in list(self.state.records.items()):
            worker = rec.get("team")
            reviewers = reviews.get(worker) or []
            if not reviewers or rec.get("phase") != "done" or self.state.blocked(hid):
                continue
            show = shows.get(hid)
            if show is None:
                try:
                    show = self.hub.show(hid)
                except HoError as exc:
                    self.problem(f"ho show {hid} failed: {exc}")
                    continue
            done_at = sel.latest_done(show, worker)
            if not done_at or rec.get("review_settled") == done_at:
                continue
            ec = rec.get("early_close")
            if isinstance(ec, dict) and ec.get("done") == done_at:  # closed before its review (early-close D4)
                if sel.early_close_held(rec):
                    wrote = self.settle_early_close(hid, rec, show, worker, reviewers) or wrote
                continue  # escalate / warn: the verdicts are commented only (D5)
            latest = {v["reviewer"]: v for v in sel.verdicts(show, worker) if v["at"] > done_at}
            if any(r not in latest for r in reviewers):
                continue  # waits for every reviewer before a return (G3)
            rejecting = [latest[r] for r in reviewers if latest[r]["verdict"] == "rejected"]
            if not rejecting:
                continue
            if any(e.get("action") == "return" and e.get("target") == worker and e.get("at", "") > done_at
                   for e in show.get("events", [])):
                rec["review_settled"] = done_at  # returned before a restart
                self.state.save()
                continue
            wrote = self.reject(hid, worker, rejecting, show) or wrote
            if not self.state.blocked(hid):
                rec["review_settled"] = done_at
            self.state.save()
        return wrote

    # ---- a task closed before its review (early-close-waits-for-review)

    def early_closes(self, sent: dict[str, list[dict]], reviews: dict[str, list[str]]) -> bool:
        """Detect the tasks their author closed while a review of the latest `done` is open (D1): record the early
        close once per `done` (also across a restart), one console line and `review_early_close` event, then handle
        it by the strictest `on_early_close` of the open reviewers (D3): `hold` comments on each open request,
        `escalate` asks the owner, `warn` only notes it for the author's next prompt (D4, D5). Returns whether the
        hub changed."""
        wrote = False
        shows = (self._fetched or ({}, {}))[1]
        for hid, rec in list(self.state.records.items()):
            worker = rec.get("team")
            reviewers = reviews.get(worker) or []
            if not reviewers or rec.get("phase") != "done" or self.state.blocked(hid):
                continue
            show = shows.get(hid)
            if show is None:
                try:
                    show = self.hub.show(hid)
                except HoError as exc:
                    self.problem(f"ho show {hid} failed: {exc}")
                    continue
            done_at = sel.latest_done(show, worker)
            if not done_at or not sel.is_closed(show) or (rec.get("early_close") or {}).get("done") == done_at:
                continue
            opens = sel.open_reviews({**show, "id": hid}, worker, reviewers, sent.get(worker) or [],
                                     self.state.records)
            closes = [e for e in show.get("events", []) if e.get("action") == "close"]
            if closes:  # a close before the request (an auto-close at the done) is no early close (A3)
                created = {h.get("id"): h.get("created", "") for h in sent.get(worker) or []}
                opens = [o for o in opens if created.get(o["request"], "") < closes[-1].get("at", "")]
            if not opens:
                continue
            mode = config_mod.strictest_early_close(self.cfg.team(o["reviewer"]).on_early_close for o in opens)
            author = show.get("from") or rec.get("author") or "its author"
            closer = closes[-1].get("team") if closes else author
            ec = rec["early_close"] = {"done": done_at, "at": closes[-1].get("at") if closes else now_ts(),
                                       "by": author, "mode": mode,
                                       "requests": {o["reviewer"]: o["request"] for o in opens}}
            named = ", ".join(f"{o['reviewer']} ({o['request']})" for o in opens)
            label = {"hold": "held: awaiting review", "escalate": "escalated", "warn": "warn only"}[mode]
            self.log.write("review_early_close", handover=hid, team=worker, author=author, closed_by=closer,
                           mode=mode, reviews=opens)
            self.out(f"{stamp()}  {hid} ({worker}) closed by {closer} before the verdict of {named}; {label}")
            if mode == "hold":
                ec["commented"] = []
                for o in opens:
                    try:
                        self.hub.comment(o["request"], worker, prompts.early_close_request_comment(hid))
                    except HoError as exc:
                        self.problem(f"could not comment on {o['request']}: {exc}")
                        continue
                    ec["commented"].append(o["request"])
                    wrote = True
            elif mode == "escalate":
                ec["settled"] = now_ts()  # the owner owns the outcome (D5)
                self.escalate(hid, worker, "closed before the review", question=(
                    f"{author} closed {hid} ({show.get('title') or rec.get('title') or ''}) before the independent "
                    f"review of {worker}'s work: open review request(s) {named}. Decide how to go on (for example: "
                    f"wait for the verdict, have the work redone with a new handover, or accept it as is)."))
                wrote = True
            else:
                ec["settled"] = now_ts()
                ec["notice"] = True  # named in the author's next session prompt (D5, D7)
            self.state.save()
        return wrote

    def early_close_results(self, rec: dict, show: dict, worker: str, reviewers: list[str],
                            sent: list[dict]) -> dict[str, dict] | None:
        """The verdict of each reviewer for the early-closed `done`: from the task's comments, else from the record
        (a closed task takes no comment, A2); a request closed without one counts as no verdict ({}). None while any
        review is still open."""
        ec, entries = rec["early_close"], review_entries(rec)
        done_at = ec["done"]
        on_task = {v["reviewer"]: v for v in sel.verdicts(show, worker) if v["at"] > done_at}
        out: dict[str, dict] = {}
        for reviewer in reviewers:
            if reviewer in on_task:
                out[reviewer] = on_task[reviewer]
                continue
            e = entries.get(reviewer) or {}
            rid = (ec.get("requests") or {}).get(reviewer)
            if e.get("verdict") and rid and e.get("request") == rid:
                out[reviewer] = {"reviewer": reviewer, "round": e.get("round") or 1, "request": rid,
                                 "verdict": e["verdict"], "reasons": e.get("reasons") or ""}
                continue
            h = next((x for x in sent if x.get("id") == rid), None) if rid else None
            if rid is None or (h is not None and h.get("status") == "closed"):
                out[reviewer] = {}  # no request for this done, or closed without a verdict: the hold lifts for it
                continue
            return None
        return out

    def settle_early_close(self, hid: str, rec: dict, show: dict, worker: str, reviewers: list[str]) -> bool:
        """Settle a held early close once every review of the `done` is in (D4): all accepted -> the close stands;
        any rejected -> one `Rework: <title>` handover from the author to the worker, or an escalation at
        `review_rounds` or with an unconfigured author. Exactly once per `done`, also across a restart. Returns
        whether the hub changed."""
        ec = rec["early_close"]
        sent = self.sent_now()
        results = self.early_close_results(rec, show, worker, reviewers, sent.get(worker) or [])
        if results is None:
            return False
        rejecting = [v for r in reviewers if (v := results.get(r)) and v.get("verdict") == "rejected"]
        author, title = ec.get("by") or show.get("from"), show.get("title") or rec.get("title") or ""
        wrote, outcome = False, "accepted"
        if rejecting:
            every = sel.verdicts(show, worker)
            over = []
            for v in rejecting:
                n = sum(1 for x in every if x["reviewer"] == v["reviewer"] and x["verdict"] == "rejected")
                n += 0 if any(x["request"] == v["request"] for x in every) else 1
                if n >= self.cfg.team(v["reviewer"]).review_rounds:
                    over.append((v["reviewer"], n))
            reasons = "\n\n".join(f"Reviewer {v['reviewer']} (round {v['round']}):\n{v['reasons'] or '(no reasons)'}"
                                   for v in rejecting)
            earlier = [h for h in sent.get(author) or [] if sel.REWORK_TAG in (h.get("tags") or [])
                       and hid in (h.get("refs") or []) and h.get("created", "") > ec["done"]]
            if earlier:  # sent before a restart
                outcome, ec["rework"] = "rework", earlier[-1]["id"]
            elif over or author not in self.cfg.team_ids():
                outcome = "escalated"
                if over:
                    reason = f"reviewer {over[0][0]} rejected {over[0][1]} times"
                    question = f"Reviewer {over[0][0]} rejected the work {over[0][1]} times; last reasons:\n{reasons}"
                else:
                    reason = (f"review rejected after an early close; author {author} is not run by this "
                              "dispatcher")
                    question = f"{author} closed {hid} before its review; the review rejected it:\n{reasons}"
                ec["settled"] = now_ts()
                self.escalate(hid, worker, reason, question=question)
                wrote = True
            else:
                body = prompts.rework_body(hid, title, [{"reviewer": v["reviewer"], "round": v["round"],
                                                         "reasons": v["reasons"]} for v in rejecting])
                try:
                    new = self.hub.new(author, worker, prompts.rework_title(title), body, expects="done",
                                       tags=[sel.REWORK_TAG], refs=[hid], auto_close=False)["id"]
                except (HoError, KeyError) as exc:
                    self.problem(f"could not send the rework handover for {hid} to {worker}: {exc}")
                    return False
                outcome, ec["rework"], wrote = "rework", new, True
                self.log.write("review_rework_sent", handover=hid, team=worker, rework=new, author=author,
                               reviewers=[v["reviewer"] for v in rejecting])
                self.out(f"    {hid}: rejected by {', '.join(v['reviewer'] for v in rejecting)} after the early close; "
                         f"rework handover {new} sent to {worker} in {author}'s name")
        else:
            self.out(f"{stamp()}  {hid}: review accepted after the early close; the close stands")
        ec["settled"], ec["outcome"] = ec.get("settled") or now_ts(), outcome
        rec["review_settled"] = ec["done"]
        self.log.write("review_early_close_settled", handover=hid, team=worker, outcome=outcome,
                       **({"rework": ec["rework"]} if ec.get("rework") else {}))
        self.state.save()
        return wrote

    def open_review_entries(self) -> list[dict]:
        """The open reviews in the records, no hub call (D6, D7): [{task, team, author, reviewer, request, state,
        early}] for every reviewer of a reviewed task in `done` (or held after an early close) whose latest request
        has no verdict yet."""
        reviews = self.cfg.review_map()
        if not reviews:
            return []
        shows = (self._fetched or self._seen or ({}, {}))[1]
        out = []
        for hid, rec in self.state.records.items():
            worker, held = rec.get("team"), sel.early_close_held(rec)
            if worker not in reviews or (rec.get("phase") != "done" and not held):
                continue
            author = rec.get("author") or (shows.get(hid) or {}).get("from")
            entries = review_entries(rec)
            for reviewer in reviews[worker]:
                e = entries.get(reviewer) or {}
                if e.get("request") and not e.get("verdict"):
                    out.append({"task": hid, "team": worker, "author": author, "reviewer": reviewer,
                                "request": e["request"], "state": "requested", "early": held})
        return out

    def review_rule(self, team: str, consume: bool = True) -> str:
        """The open-review rule for a session prompt of `team` (D7): its tasks with an open review and, under `warn`,
        the tasks closed before their review since its previous session (dropped from the notice when `consume`).
        Empty without a reviewer or when the team has nothing to wait for."""
        if not self.cfg.review_map():
            return ""
        entries = [e for e in self.open_review_entries() if e["author"] == team]
        warned = []
        for hid, rec in self.state.records.items():
            ec = rec.get("early_close")
            if isinstance(ec, dict) and ec.get("notice") and ec.get("by") == team:
                warned.append({"task": hid, "team": rec.get("team")})
                if consume:
                    ec.pop("notice", None)
        if not entries and not warned:
            return ""
        if warned and consume:
            self.state.save()
        return "\n\n" + prompts.open_review_rule(entries, warned)

    def goal_open_reviews(self) -> list[dict]:
        """The open reviews of goal-work tasks, read from the hub now (D6): [{task, team, reviewer, request, state,
        early}]."""
        reviews = self.cfg.review_map()
        if not reviews or self.goal is None:
            return []
        out, sent = [], {}
        for hid in sorted(self.goal_work_ids()):
            rec = self.state.get(hid)
            worker = (rec or {}).get("team")
            if worker not in reviews or (rec.get("phase") != "done" and not sel.early_close_held(rec)):
                continue
            try:
                show = self.hub.show(hid)
                if worker not in sent:
                    sent[worker] = self.hub.sent_by(worker)
            except HoError as exc:
                self.problem(f"open reviews of {hid} could not be read: {exc}")
                continue
            for o in sel.open_reviews({**show, "id": hid}, worker, reviews[worker], sent[worker],
                                      self.state.records):
                out.append({"task": hid, "team": worker, **o, "early": sel.is_closed(show)})
        return out

    def reject(self, task: str, worker: str, rejecting: list[dict], task_show: dict) -> bool:
        """The rejected verdicts of one `done` (R5, generic-reviewer-team G3): the task goes back to the worker once in
        its configured sender's name with every rejection; when a rejecting reviewer has rejected the task as often as
        its `review_rounds`, it is escalated to the owner instead; an unconfigured sender or a closed task: the
        comments only. Returns whether the hub changed."""
        sender = task_show.get("from")
        names = ", ".join(v["reviewer"] for v in rejecting)
        rec = self.state.get(task)
        if sel.is_closed(task_show) or sender not in self.cfg.team_ids():
            self.log.write("review_rejected_waits", handover=task, team=worker, reviewers=[v["reviewer"] for v in
                                                                                        rejecting], sender=sender)
            if rec is not None and not sel.is_closed(task_show):
                entries = review_entries(rec)
                for v in rejecting:
                    entries.setdefault(v["reviewer"], {"request": v["request"], "round": v["round"]}).update(
                        verdict="rejected", waits=sender or "its author")
                rec["reviews"] = entries
            self.out(f"    {task}: rejected by {names}; waits for {sender or 'its author'} (not run by this "
                     "dispatcher)" if not sel.is_closed(task_show) else f"    {task}: rejected by {names}; the "
                     "task is already closed (verdict commented only)")
            return False
        every = sel.verdicts(task_show, worker)
        over = [(v["reviewer"], n) for v in rejecting
                if (n := sum(1 for x in every if x["reviewer"] == v["reviewer"] and x["verdict"] == "rejected"))
                >= self.cfg.team(v["reviewer"]).review_rounds]
        if over:
            reviewer, n = over[0]
            reasons = "\n\n".join(f"Reviewer {v['reviewer']} (round {v['round']}):\n{v['reasons'] or '(no reasons)'}"
                                   for v in rejecting)
            self.escalate(task, worker, f"reviewer {reviewer} rejected {n} times",
                          question=f"Reviewer {reviewer} rejected the work {n} times; last reasons:\n{reasons}")
            return True
        try:
            self.hub.return_part(task, worker, sender, prompts.review_return_body(
                [{"reviewer": v["reviewer"], "round": v["round"], "reasons": v["reasons"]} for v in rejecting]))
        except HoError as exc:
            self.problem(f"could not return {task} to {worker} for {names}'s rejected verdicts: {exc}")
            self.escalate(task, worker, f"reviewer {names} rejected the work; the return failed: {exc}")
            return False
        if rec is not None:
            rec["phase"] = "apply"
        self.log.write("review_return", handover=task, team=worker, reviewers=[v["reviewer"] for v in rejecting],
                       rounds={v["reviewer"]: v["round"] for v in rejecting}, sender=sender)
        self.out(f"    {task} returned to {worker} in {sender}'s name for the rejected verdicts of {names}")
        return True

    def readonly_snapshot(self, team: str) -> dict[str, list]:
        """Branch heads and `git status --porcelain` of each repository a reviewer reads (R9)."""
        return {str(repo): [workflow.branch_heads(repo), workflow.git_out(repo, "status", "--porcelain")]
                for repo in self.cfg.readonly_repos(team)}

    def readonly_check(self, cand: sel.Candidate, before: dict[str, list]) -> None:
        """After a reviewer session: a changed reviewed repository voids the verdict and escalates the request."""
        after = self.readonly_snapshot(cand.team)
        changed = [repo for repo, state in before.items() if after.get(repo) != state]
        if not changed:
            return
        self.log.write("readonly_violation", team=cand.team, handover=cand.handover, repos=changed)
        self.problem(f"{cand.team} {cand.handover}: the reviewer changed the reviewed repository "
                     f"({', '.join(changed)}); its verdict does not count")
        rec = self.state.get(cand.handover)
        if rec is not None:
            rec["readonly_violation"] = now_ts()
        try:
            shown = self.hub.show(cand.handover)
            worker = shown.get("from")
            if (shown.get("recipients") or {}).get(cand.team) == "answered" and worker:
                self.hub.return_part(cand.handover, cand.team, worker,
                                     "The verdict does not count: the reviewed repository was changed during the "
                                     "review session. The owner was asked; answer again after the owner's answer.")
                self.sync_hub()
        except HoError as exc:
            self.problem(f"could not void the verdict of {cand.handover}: {exc}")
        self.escalate(cand.handover, cand.team, "reviewer changed the reviewed repository")

    # ---- paused work in a goal run (goal-run-keeps-paused-work-paused)

    def goal_sent(self, g: GoalRun) -> list[str]:
        """Handovers the product team sent during the goal run (D2 rule 3): from this iteration's scan when there is
        one, else read now."""
        product = self.product_team()
        sent = (self._sent_scan or {}).get(product)
        if sent is None:
            try:
                sent = self.hub.sent_by(product) if product else []
            except HoError:
                sent = []
        return [h["id"] for h in sent if h.get("id") and h.get("created", "") >= g.started_ts]

    def goal_pause_list(self, g: GoalRun | None = None) -> list[tuple[sel.Pause, dict]]:
        """The run's pauses (goal-ordering-holds-and-lifts D2, D4, D5): from the goal file's `Paused:` lines and the
        latest verdict's `paused` list, each with its record (`since`, `state`, `detail`) carried from `g.pauses`;
        g.pauses is replaced by the current list (in memory; saved by the caller). No hub call."""
        g = g or self.goal
        teams = {t.id for t in self.cfg.teams}
        stored = {(e.get("source"), e.get("key")): e for e in g.pauses if isinstance(e, dict)}
        verdict = [p for x in g.product_paused if (p := sel.parse_pause(x)) is not None]
        out, seen = [], set()
        for source, pauses in (("goal file", sel.goal_pauses(g.text)), ("goal check", verdict)):
            for p in pauses:
                if (source, p.key) in seen:
                    continue
                seen.add((source, p.key))
                old = stored.get((source, p.key)) or {}
                since = old.get("since") or (now_ts() if source == "goal file" else (g.check_ended or now_ts()))
                e = {"key": p.key, "source": source, "target": p.target, "until": p.until_text, "since": since,
                     "state": old.get("state") or "active", "detail": old.get("detail") or ""}
                if old.get("lifted"):
                    e["lifted"] = old["lifted"]
                unknown = [t for t in p.teams if t not in teams]
                if isinstance(p.cond, waits_mod.Invalid):
                    e["state"], e["detail"] = "invalid", p.cond.reason
                elif p.cond is not None and p.cond.kind == "handover" and p.cond.handover in p.ids:
                    e["state"], e["detail"] = "invalid", "the condition names a handover this pause holds"
                elif unknown:
                    e["state"] = "invalid"
                    e["detail"] = ("unknown team " + ", ".join(unknown)
                                   + ("; ignored" if len(unknown) == len(p.teams) else ""))
                out.append((p, e))
        g.pauses = [e for _, e in out]
        return out

    @staticmethod
    def pause_reason(e: dict) -> str:
        """`paused by goal until <condition>` while a valid condition is awaited, else `paused by goal` (D7)."""
        if e.get("until") and e["state"] in ("active", "wrong"):
            return f"{sel.PAUSED_REASON} until {e['until']}"
        return sel.PAUSED_REASON

    def goal_paused(self, g: GoalRun | None = None) -> dict[str, str]:
        """Paused handover ID -> source (`goal file`, `goal check`) of the item pauses that hold (D1; a lifted pause
        holds nothing, goal-ordering-holds-and-lifts D4)."""
        return {i: src for i, (_, src, _, _) in self.goal_item_holds(g).items()}

    def goal_work_ids(self, g: GoalRun | None = None, paused: dict | None = None) -> set[str]:
        """Goal work (D2): the goal text outside `Paused:` lines, the verdict's `goal_work` list and the IDs in its
        `done` / `left` elements, the product team's handovers of this run; a pause wins."""
        g = g or self.goal
        paused = self.goal_paused(g) if paused is None else paused
        ids = set(sel.goal_text_ids(g.text)) | set(g.product_goal_work) | set(self.goal_sent(g))
        v = g.last_verdict or {}
        for x in list(v.get("done") or []) + list(v.get("left") or []):
            ids.update(sel.handover_ids(x))
        ids.update(e["request"] for e in self.open_review_entries() if e["task"] in ids)  # early-close D6
        return ids - set(paused)

    def goal_item_holds(self, g: GoalRun | None = None) -> dict[str, tuple[str, str, str | None, str]]:
        """Handover ID -> (reason, source, until, pause key) of the item pauses that hold; the goal file first."""
        out: dict[str, tuple[str, str, str | None, str]] = {}
        for p, e in self.goal_pause_list(g):
            if e["state"] == "lifted" or not p.ids:
                continue
            for i in p.ids:
                out.setdefault(i, (self.pause_reason(e), e["source"],
                                   e["until"] if e["state"] != "invalid" else None, e["key"]))
        return out

    def goal_team_holds(self, g: GoalRun | None = None) -> dict[str, tuple[str, str, str | None, str]]:
        """Team -> (reason, source, until, pause key) of the team pauses that hold (D3): configured teams only."""
        teams = {t.id for t in self.cfg.teams}
        out: dict[str, tuple[str, str, str | None, str]] = {}
        for p, e in self.goal_pause_list(g):
            if e["state"] == "lifted" or not p.teams:
                continue
            until = e["until"] if e["state"] != "invalid" else None
            for t in p.teams:
                if t in teams:  # an unknown team holds nothing (D5)
                    out.setdefault(t, (self.pause_reason(e), e["source"], until, e["key"]))
        return out

    def goal_hold(self, team: str, hid: str, skips: dict | None = None, work: set | None = None,
                  teams: dict | None = None) -> tuple[str, str] | None:
        """(reason, source) when the goal run gives `team` no session on `hid` now: an item pause or a wrap-up hold
        (`skips`), or a pause of the team while `hid` is not goal work (D3)."""
        if skips is None or work is None:
            skips, work = self.goal_skips()
        if hid in skips:
            return skips[hid]
        teams = self.goal_team_holds() if teams is None else teams
        if team in teams and hid not in work:
            return teams[team][:2]
        return None

    def goal_hold_fields(self, team: str, hid: str) -> dict:
        """The `until` and `pause` fields of a `goal_paused_skip` event, and the pause key (D7)."""
        if self.goal is None:
            return {}
        items = self.goal_item_holds()
        if hid in items:
            _, _, until, key = items[hid]
            return {"until": until, "key": key} if until else {"key": key}
        held = self.goal_team_holds().get(team)
        if held:
            _, _, until, key = held
            return {**({"until": until} if until else {}), "pause": f"team {team}", "key": key}
        return {}

    def goal_skips(self, g: GoalRun | None = None) -> tuple[dict[str, tuple[str, str]], set[str]]:
        """(handover ID -> (reason, source) for the items the goal run gives no session, goal-work IDs) (D3, D4);
        team pauses are applied per candidate (`goal_team_holds`); the lists are kept in goal.json."""
        g = g or self.goal
        items = self.goal_item_holds(g)
        paused = {i: src for i, (_, src, _, _) in items.items()}
        work = self.goal_work_ids(g, paused)
        skips = {i: (reason, src) for i, (reason, src, _, _) in items.items()}
        for hid, rec in self.state.records.items():
            wrapped = (rec.get("resume_after_timeout") or {}).get("reason") == "owner_wrap_up"
            if wrapped and hid not in work and hid not in skips:
                skips[hid] = (sel.WRAPPED_REASON, "wrap-up")
        view = {i: src for i, (_, src) in skips.items()}
        if g is self.goal and not self.dry and (view != g.paused or sorted(work) != g.goal_work
                                                or g.pauses != self._saved_pauses):
            g.paused, g.goal_work = view, sorted(work)
            self.goal_save()
        return skips, work

    def goal_pauses_update(self, shows: dict | None = None) -> None:
        """Evaluate every active pause's condition (D4-D6): lift it when it holds, mark it gone wrong (the next step is
        a goal check), report invalid pauses once; a failing hub call keeps the pause for this check. Not in a dry
        run (read-only views)."""
        g = self.goal
        if g is None or self.dry:
            return
        cache: dict[str, dict] = {}

        def show(hid: str) -> dict:
            if hid not in cache:
                cache[hid] = (shows or {}).get(hid) or self.hub.show(hid)
            return cache[hid]
        ctx = waits_mod.Context(show=show, now=local_now(), goal_check_ended=g.check_ended)
        changed = False
        for p, e in self.goal_pause_list(g):
            if e["state"] == "active" and isinstance(p.cond, waits_mod.Condition):
                try:
                    verdict, detail = waits_mod.evaluate(p.cond, ctx, e["since"])
                except HoNotFound:
                    e["state"], e["detail"], changed = "invalid", f"unknown handover {p.cond.handover}", True
                except HoError as exc:
                    self.problem(f"pause condition {p.cond.text()} could not be checked: {exc}; kept for now")
                    continue
                else:
                    if verdict == "met":
                        e.update(state="lifted", detail=detail, lifted=now_ts())
                        changed = True
                        self.log.write("goal_pause_lifted", source=e["source"], target=e["target"],
                                       condition=e["until"], detail=detail)
                        self.out(f"{stamp()}  pause lifted: {e['target']} ({e['until']})")
                        for hid, info in list(g.skipped.items()):  # its items: runnable, a new skip line later
                            if info.get("pause") == e["key"]:
                                g.noticed.discard(hid)
                                del g.skipped[hid]
                    elif verdict == "wrong":
                        e.update(state="wrong", detail=detail)
                        changed = True
                        self.log.write("goal_pause_wrong", source=e["source"], target=e["target"],
                                       condition=e["until"], detail=detail)
                        self.out(f"{stamp()}  pause went wrong: {e['target']} ({e['until']}): {detail}")
                        if e["key"] not in g.wrong_pending:
                            g.wrong_pending.append(e["key"])
            if e["state"] == "invalid" and (e["source"], e["key"]) not in g.pause_noticed:
                g.pause_noticed.add((e["source"], e["key"]))
                ignored = e["detail"].endswith("; ignored")
                self.log.write("goal_pause_invalid", source=e["source"], pause=e["key"], reason=e["detail"],
                               held=not ignored)
                self.out(f"{stamp()}  invalid pause condition ({e['source']}): {e['key']}: "
                         f"{e['detail'].removesuffix('; ignored')}; "
                         + ("ignored" if ignored else "held without an end until it is fixed"))
        if changed:
            self.goal_save()

    def goal_skip_notices(self, skipped: list[sel.Candidate], skips: dict, runnable: list[sel.Candidate],
                          teams: dict | None = None, work: set | None = None) -> None:
        """One console line and `goal_paused_skip` event per skipped item until it was runnable again (D6)."""
        for c in runnable:
            self.goal.noticed.discard(c.handover)
        for c in skipped:
            held = self.goal_hold(c.team, c.handover, skips, work if work is not None else set(), teams or {})
            if held:
                self.goal_skip_notice(c.team, c.handover, c.phase, *held, title=c.title)

    def goal_skip_notice(self, team: str, hid: str, phase: str, reason: str, source: str, title: str = "") -> None:
        g = self.goal
        fields = self.goal_hold_fields(team, hid) if reason != sel.WRAPPED_REASON else {}
        key = fields.pop("key", None)
        g.skipped[hid] = {"team": team, "phase": phase, "reason": reason,
                          "title": title or (self.state.get(hid) or {}).get("title") or "",
                          **({"pause": key} if key else {})}
        if hid in g.noticed:
            return
        g.noticed.add(hid)
        self.log.write("goal_paused_skip", team=team, handover=hid, phase=phase, reason=reason, source=source,
                       **fields)
        self.out(f"{stamp()}  skip {team} {hid} ({phase}): {reason}")

    def goal_paused_now(self, hid: str, team: str | None = None) -> tuple[str, str] | None:
        """(reason, source) when a goal run gives `hid` (of `team`, when given) no session now, else None."""
        if self.goal is None:
            return None
        skips, work = self.goal_skips()
        if team is None:
            return skips.get(hid)
        return self.goal_hold(team, hid, skips, work)

    def is_goal_work(self, cand: sel.Candidate) -> bool:
        return self.goal is not None and (cand.goal_work or cand.handover in self.goal_work_ids())

    def goal_work_done(self, cands: list[sel.Candidate], repos: set[str] | None = None,
                       handovers: set[str] | None = None) -> bool:
        """A goal-work session ended since the last goal check, no goal-work candidate is selectable and none runs:
        the next step is a goal check (D5)."""
        g = self.goal
        if g is None or not g.goal_work_ended or g.goal_work_ended <= (g.checked_at or ""):
            return False
        work = [c for c in cands if c.goal_work]
        if repos is None:
            return not work
        repo_of = {t.id: self.repo_key(t.id) for t in self.cfg.teams}
        if sel.pick_free(work, repos, handovers or set(), repo_of) is not None:
            return False
        ids = self.goal_work_ids()
        return not any(w.kind != "goal" and w.handover in ids for w in self.workers)

    def profile(self, team: str) -> workflow.Profile:
        """The team's workflow profile (workflow-profiles D2)."""
        return self.cfg.profile_of(team)

    def closed_without_archive(self, shows: dict[str, dict]) -> list[str]:
        """Records whose team reported `done`, whose author closed the handover, and whose team's profile has no
        archive phase: finished without a session (workflow-profiles D6)."""
        found = []
        for hid, rec in self.state.records.items():
            team = rec.get("team")
            if (rec.get("phase") != "done" or team not in self.cfg.team_ids() or self.state.blocked(hid)
                    or self.profile(team).has("archive") or sel.early_close_held(rec)):
                continue
            show = shows.get(hid)
            if show and sel.is_closed(show):
                found.append(hid)
        return found

    def finish_without_archive(self, hid: str) -> None:
        rec = self.state.get(hid)
        rec["phase"] = "archived"  # the finished phase every consumer knows (workflow-profiles D6)
        rec.pop("resume_after_timeout", None)
        name = self.profile(rec.get("team")).name
        self.log.write("closed_without_archive", team=rec.get("team"), handover=hid, profile=name)
        self.out(f"{stamp()}  {rec.get('team')} {hid}: closed by the author; finished (profile {name} has no "
                 "archive phase)")
        self.state.save()

    # ---- one work item

    def run_candidate(self, cand: sel.Candidate) -> SessionResult:
        if not self.cfg.readonly_repos(cand.team):
            return self._run_candidate(cand)
        before = self.readonly_snapshot(cand.team)  # reviewer-team-kind R9: the dispatcher-side backstop
        result = self._run_candidate(cand)
        self.readonly_check(cand, before)
        self.state.save()
        return result

    def _run_candidate(self, cand: sel.Candidate) -> SessionResult:
        rec = self.state.ensure(cand.handover, self._worker(cand) if cand.kind in ("review", "decision") else cand.team)
        if cand.title and not rec.get("title"):  # for resumes and escalations later (design D4)
            rec["title"] = cand.title
        title = cand.title or rec.get("title")
        goal = self.goal_for(cand.team)
        decision = decision_step(cand)  # the sender's turn on a decision request (decision-request D6)
        if not cand.timeout_resume:
            result = self.session(cand.team, self.start_prompt(cand, rec, goal, lock=False), cand.phase,
                                  cand.handover, resume=cand.resume_session, title=title, step=decision,
                                  kind=cand.kind)
            return self.finish(cand, rec, result)
        rec.pop("resume_after_timeout", None)  # one resume per time-limited session (design T4)
        info = cand.timeout_resume
        lock = self.cfg.team(cand.team).repo / ".git" / "index.lock"
        if lock.is_file():
            self.log.write("stale_index_lock", team=cand.team, handover=cand.handover, path=str(lock))
        self.log.write("resume_after_timeout", team=cand.team, handover=cand.handover, session=info["session"],
                       reason=info.get("reason"), duration_s=info.get("duration_s"), phase=cand.phase)
        step = "resume after time limit" if info.get("reason") in TIME_LIMIT else "resume after interruption"
        result = self.session(cand.team, self.start_prompt(cand, rec, goal, lock=lock.is_file()), cand.phase,
                              cand.handover, resume=info["session"], title=title, step=step, kind=cand.kind)
        if resume_failed(result):
            self.out(f"    session {info['session']} could not be resumed; starting a fresh {cand.phase} session")
            result = self.session(cand.team, self.work_prompt(cand, rec, goal) + self.parallel_note(), cand.phase,
                                  cand.handover, title=title, step=decision, kind=cand.kind)
        return self.finish(cand, rec, result)

    def finish(self, cand: sel.Candidate, rec: dict, result: SessionResult, since: str | None = None) -> SessionResult:
        """Triage any question, then update the record (shared by new work and owner-answer resumes)."""
        since = since or result.started  # progress counts from the first session, also across triage resumes
        if result.outcome == "question" and self._wrap_req is not None:  # no triage after a wrap-up request (D6)
            self.owner_interrupted(rec, result)
        while result.outcome == "question" and self.cfg.triage:
            resumed = self.triage(cand, result, since)
            if resumed is None:
                break
            result = resumed
        self.after_session(cand, rec, result, since)
        self.drop_running()  # its end is processed (design D6)
        self.state.save()
        if rec.get("phase") == "done" and self.cfg.reviewers_of(rec.get("team") or ""):
            self._sent_scan = None  # reviewer-team-kind R2: the request right after the worker's `done`
            self.review_step()
        if self.is_goal_work(cand):  # the next step after the goal work is done is a goal check (paused-work D5)
            self.goal.goal_work_ended = now_ts()
            self.goal_save()
        return result

    def running_records(self) -> dict[str, dict]:
        """state.meta["running"] as {session ID: record}; a single record of an earlier version is read as one
        (parallel-sessions D4)."""
        runs = self.state.meta.get("running")
        if isinstance(runs, dict) and "session" in runs and isinstance(runs.get("session"), (str, type(None))):
            runs = {str(runs.get("session")): runs}
        elif not isinstance(runs, dict):
            runs = {}
        self.state.meta["running"] = runs
        return runs

    def drop_running(self) -> None:
        """Remove this worker's running record; the key goes when none is left."""
        ctx = self.ctx()
        runs = self.running_records()
        runs.pop(ctx.running_id, None)
        ctx.running_id = None
        if not runs:
            self.state.meta.pop("running", None)

    def parallel_note(self) -> str:
        """The parallel note of a work prompt when more than one session may run (parallel-sessions D7)."""
        note = "\n\n" + prompts.PARALLEL_NOTE if self.cfg.parallel_sessions > 1 else ""
        if self.cfg.parallel_sessions > 1 or (self.machine is not None and self.machine.others_running()):
            note += "\n\n" + prompts.TEST_SLOT_NOTE  # machine-wide-instances D8
        return note

    def _worker(self, cand: sel.Candidate) -> str:
        rec = self.state.get(cand.handover)
        return rec["team"] if rec else (cand.askers[0] if cand.askers else cand.team)

    def session(self, team: str, prompt: str, phase: str, handover: str | None, *, resume: str | None = None,
                tools: list[str] | None = None, json_schema: dict | None = None,
                since: str | None = None, title: str | None = None, step: str | None = None,
                wrap_up: bool = False, kind: str | None = None) -> SessionResult:
        """`since`: start of the item's work when this session continues it (triage or owner resume); progress
        is then measured from that session's snapshot, otherwise from a snapshot taken now (design T3).
        `title` and `step` (a resume's kind) are for the console only (console-progress D1); `kind`: the candidate's
        kind, in the run log when it is `decision` (decision-request D6).
        `wrap_up`: this is the wrap-up of a session stopped at its last time limit: limited to the grace period,
        no limit check and no second wrap-up (wrap-up W4). A work session stopped for a wrap-up is resumed here
        and the wrap-up session's result is returned."""
        runner = self.get_runner()
        repo = self.cfg.team(team).repo
        work = bool(handover) and phase != "consult"
        rec = self.state.ensure(handover, team) if work else None
        base = self.profile(team).checks.snapshot(repo, rec.get("change")) if work and since is None else None
        tag = {"kind": kind} if kind == "decision" else {}
        self.log.write("session_start", team=team, repo=str(repo), handover=handover, phase=phase,
                       prompt=prompt, resume=resume, **tag)
        if handover and not title:
            title = (self.state.get(handover) or {}).get("title")
        ctx = self.ctx()
        self._sessions[id(ctx)] = ctx.info = {"team": team, "handover": handover, "phase": phase,
                                              **({"title": title} if title else {})}
        live = self._live[id(ctx)] = {"team": team, "handover": handover, "phase": phase, "title": title,
                                      "work": work and not wrap_up, "run_id": None}
        running = len(self._sessions) if self.cfg.parallel_sessions > 1 else 1
        for line in start_lines(team, phase, handover, title, step, running):
            self.out(line)
        what = f"{team} {handover}" if handover else f"{team} {STEP_KIND.get(phase, phase)}"
        if self.goal:
            self.goal.sessions += 1
            if phase != "goal":  # any other session breaks a row of goal checks (goal-run-no-default-cap D5)
                self.goal.checks_in_row = 0

        def on_start(session_id: str, run_id: str, pid: int) -> None:  # recovered by the next start (design D6)
            with self.lock:
                runs = self.running_records()
                runs.pop(ctx.running_id, None)  # a resume in the same worker replaces its record
                ctx.running_id = session_id
                live["run_id"] = run_id
                runs[session_id] = {"session": session_id, "run_id": run_id, "team": team, "handover": handover,
                                    "phase": phase, "step": step, "pid": pid, "started": now_ts()}
                self.state.save()

        seen = [self._sleeps]

        def sleep_check() -> bool:  # a sleep reported by any thread counts for every running session (D9)
            with self.lock:
                self.slept()
                new, seen[0] = self._sleeps != seen[0], self._sleeps
            return new

        on_deadline, on_abort = (self.limit_watch(team, handover, title, since, base) if work and not wrap_up
                                 else (None, None))
        end_at, on_end_at = self.end_watch(work and not wrap_up)

        def on_tick(r: SessionResult) -> str | None:  # wrap-up on demand (D5); wrap-up sessions are left alone
            if wrap_up or self.owner_wrap_up() is None:
                return None
            with self.lock:
                return self.owner_tick(live, r)
        here = threading.current_thread() is threading.main_thread() and not self._parallel
        old = signal.signal(signal.SIGINT, self._on_interrupt) if here else None
        try:
            with self.lock.released():  # the session runs without the lock (parallel-sessions D1)
                r = runner.run(team, prompt, phase=phase, handover=handover, resume=resume, tools=tools,
                               json_schema=json_schema, timeout_s=self.cfg.wrap_up_minutes * 60 if wrap_up else None,
                               on_usage=self.usage_watch(team, handover), on_start=on_start,
                               sleep_check=sleep_check, on_deadline=on_deadline, on_deadline_abort=on_abort,
                               end_at=end_at, on_end_at=on_end_at, on_tick=on_tick)
        finally:
            if here:
                signal.signal(signal.SIGINT, old)
                self._interrupts = 0
            self._sessions.pop(id(ctx), None)
            self._live.pop(id(ctx), None)
            ctx.info = None
            self._idle_mark = self.awake_now()  # quiet awake time for the idle re-ask counts from here (D4)
        if not getattr(r, "isolated", True) and not self._job_warned:  # parallel-sessions D5: logged once
            self._job_warned = True
            self.log.write("job_object_unavailable", team=team, handover=handover, session=r.session_id)
            self.problem("a session's processes could not be put in a job object; only its process tree is ended "
                         "when it ends")
        if work:  # a work session ends a run of regular tasks (goal-ends-with-run D0)
            self.state.meta.pop("idle_regular_streak", None)
        self.record_usage(r)
        for m in r.markers:
            if m.get("event") in ("auto_answer", "escalation", "question", "nudge"):
                self.log.write(m["event"], team=team, handover=handover, session=r.session_id,
                               **{k: v for k, v in m.items() if k not in ("time", "event", "team", "handover", "session")})
            if m.get("event") == "question":  # an escalation marker gets its line from escalate()
                head = f"{what}: question for product triage: "
                self.problem(head + question_text(m.get("question"), LINE_WIDTH - 11 - len(head)))
        for d in r.denials:
            self.log.write("denial", team=team, handover=handover, session=r.session_id, denial=d)
            self.problem(f"{what}: permission denied: {d.get('tool_name') if isinstance(d, dict) else d}")
        if work:
            ignored: list[str] = []
            r.progress_sources = self.made_progress(team, handover, since or r.started,
                                                    base if since is None else base_of(rec, since),
                                                    phase=phase, ignored=ignored)
            r.progress_ignored = ignored[0] if ignored else None
        if (work and r.outcome == "waiting_for_owner" and phase in PHASE_SIGNALS and denial_only(r)
                and normal_end(r)):  # decided before the end is reported (finished-outcome-after-denial D1)
            cand = sel.Candidate(kind="work", team=team, handover=handover, title=title or "", phase=phase,
                                 recency="", team_index=0, change=rec.get("change"))
            if self.phase_complete(cand, rec, r, since or r.started):
                r.outcome = "finished"
                r.unescalated_denials = len(r.denials)
            elif kind != "decision" and self.ended_by_decision_request(cand, r, since or r.started):
                r.outcome = "finished"  # the sender gets its turn, the worker is held (RB-049 D1, D2)
                r.unescalated_denials = len(r.denials)
                r.unescalated_by = "decision_request"
        if r.run_id in self._wrap_asked:  # a session that ended before the next tick saw the delivery
            self.owner_delivered(self._wrap_asked[r.run_id], r.markers)
        owner = (work and not wrap_up and self._wrap_req is not None and r.interrupt_cause not in (END_TIME, WRAP_UP)
                 and (r.run_id in self._wrap_asked or r.interrupt_cause == OWNER_WRAP_UP))
        owner_resume = owner and r.owner_hard and self.cfg.wrap_up_minutes > 0
        if owner and not owner_resume:  # the outcome rule of a wrap-up on demand (D6)
            cand = sel.Candidate(kind="work", team=team, handover=handover, title=title or "", phase=phase,
                                 recency="", team_index=0, change=rec.get("change"))
            if not self.owner_keeps(cand, rec, r, since or r.started):
                r.outcome, r.interrupt_cause = "interrupted", OWNER_WRAP_UP
        stopped = work and r.interrupt_cause == WRAP_UP
        if stopped:  # wrap-up W4 step 1
            grace, n = self.cfg.wrap_up_minutes, r.extensions_used
            self.log.write("wrap_up_start", team=team, handover=handover, phase=phase, session=r.session_id,
                           elapsed_s=r.duration_s, extensions_used=n, grace_min=grace)
            self.problem(f"{what}: time limit after {duration_text(r.duration_s)}, {n} extension"
                         f"{'' if n == 1 else 's'} used; asking the session to wrap up within {grace:g} min")
        end_stop = work and not wrap_up and r.interrupt_cause == END_TIME  # strict-end-time D4
        end_wrap = end_stop and self.cfg.wrap_up_minutes > 0 and time.time() < self.until + self.end_grace_s()
        if end_stop:
            grace = self.cfg.wrap_up_minutes
            self.log.write("end_time_stop", team=team, handover=handover, phase=phase, session=r.session_id,
                           elapsed_s=r.duration_s, until=local_iso(self.until), grace_min=grace)
            at = day_clock(self.until, time.time())
            self.problem(f"{what}: end time {at} reached; asking the session to wrap up within {grace:g} min"
                         if end_wrap else f"{what}: end time {at} reached; the session is stopped")
        stopped = stopped or end_wrap or owner_resume
        if self._cleanup_pending and not stopped:  # a wrapped-up session counts once its wrap-up ends (D2, D7)
            self.ended_goal_given(team, r)
        if work and not stopped and r.outcome == "finished" and phase != "archive":  # session-wait-holds-item D3
            r.wait = self.read_wait(team, handover, phase, r)
        self.log.write("session_end", team=team, handover=handover, phase=phase, session=r.session_id, **tag,
                       exit_code=r.exit_code, outcome=r.outcome, duration_s=r.duration_s,
                       auto_answers=len(r.markers_of("auto_answer")), denials=len(r.denials),
                       escalations=len(r.markers_of("escalation")), timed_out=r.timed_out,
                       timeout_reason=r.timeout_reason, interrupt_cause=r.interrupt_cause,
                       progress_sources=r.progress_sources,
                       **({"unescalated_denials": r.unescalated_denials} if r.unescalated_denials else {}),
                       stream=r.stream_path, result=r.result_text[-2000:])
        line = end_line(team, phase, step, r, handover)  # always with the handover (parallel-sessions D4)
        self.out(line)
        if self.goal:
            self.goal.steps.append(line)
        if r.outcome == "error":
            self.problem(f"{what}: session ended with an error: {error_cause(r)}")
        if self.goal:
            self.goal_save()
        if work:
            rec["sessions"].append({"id": r.session_id, "team": team, "phase": phase, "outcome": r.outcome,
                                    "started": r.started, "ended": r.ended, **({"base": base} if base else {}),
                                    **({"unescalated_denials": r.unescalated_denials}
                                       if r.unescalated_denials else {})})
        if not work:  # a step without a handover is handled by its caller right away
            self.drop_running()
        # a session cut by a limit before its hooks ran is a hang, not a broken hook setup
        if (not r.hooks_loaded and r.exit_code is not None and not r.killed and not r.timed_out
                and not r.interrupt_cause):
            self.drop_running()
            self.state.save()
            raise HooksNotLoaded(f"session {r.session_id}: the dispatcher's hooks did not fire")
        if r.outcome == "usage_limit":
            self.start_backoff(r)
        elif r.outcome != "error":
            self.state.meta.pop("backoff_minutes", None)
        if not work:
            self.state.save()
        if work and not wrap_up and r.timeout_reason in TIME_LIMIT:  # wrap-up W6.2: a cut work session
            self.time_limit_entry(rec, r, phase, "cut", r.timeout_reason, r.outcome)
        if work and self._wrap_req is not None and not owner_resume:  # for the run's last line (D8)
            self._wrap_ended[handover] = {"team": team, "handover": handover, "outcome": r.outcome,
                                          "cause": r.interrupt_cause}
        if owner_resume:
            return self.owner_hard_wrap_up(team, phase, handover, r, since, title)
        if end_wrap:
            return self.end_time_wrap_up(team, phase, handover, r, since, title)
        if stopped:
            return self.wrap_up(team, phase, handover, r, since, title)
        return r

    # ---- strict end time (strict-end-time)

    def end_grace_s(self) -> float:
        return self.cfg.wrap_up_minutes * 60

    def end_watch(self, first: bool):
        """`(end_at, on_end_at)` for a session (design D3, D6): strict, a work session that is not a wrap-up
        (`first`) is stopped at the end time, every other session at the end time plus the grace period; not strict,
        every session reports the end time passing (the hint). `(None, None)` without an end time."""
        if self.until is None:
            return None, None
        if not self.until_strict:
            return self.until, self.end_time_passed
        return (self.until if first else self.until + self.end_grace_s()), (lambda r: STOP)

    def end_time_passed(self, r: SessionResult) -> None:
        """The default mode's hint, once per run, when the end time passes while a session runs (design D6)."""
        with self.lock:
            if self._end_hint:
                return None
            self._end_hint = True
            running = max(1, len(self._sessions))
            self.log.write("end_time_passed", until=local_iso(self.until), sessions_running=running)
            what = "the running session finishes" if running == 1 else "the running sessions finish"
            self.out(f"Note: the end time {day_clock(self.until, time.time())} has passed; {what}. "
                     "To end on time, use --until-strict.")
        return None

    def end_time_wrap_up(self, team: str, phase: str, handover: str, r: SessionResult, since: str | None,
                         title: str | None) -> SessionResult:
        """Resume a work session stopped at a strict end time with the end-time wrap-up prompt (design D4); its
        result is the step's result: `interrupted` / `end_time` unless the wrap-up ended normally with the phase
        complete, or ended in a usage limit or an owner wait."""
        rec = self.state.get(handover) or {}
        cand = sel.Candidate(kind="work", team=team, handover=handover, title=title or rec.get("title") or "",
                             phase=phase, recency="", team_index=0, change=rec.get("change"))
        lock = self.cfg.team(team).repo / ".git" / "index.lock"
        message = prompts.end_time_wrap_up_message(cand, day_clock(self.until, time.time()), self.cfg.wrap_up_minutes,
                                                   lock.is_file(), self.goal_for(team), self.profile(team))
        w = self.resume_wrap_up(cand, rec, r, since, message, "end-time wrap-up", END_TIME, title)
        self.log.write("end_time_wrap_up", team=team, handover=handover, phase=phase, session=r.session_id,
                       elapsed_s=r.duration_s, until=local_iso(self.until), grace_min=self.cfg.wrap_up_minutes,
                       wrap_up_session=w.session_id, outcome=w.outcome, interrupt_cause=w.interrupt_cause,
                       duration_s=w.duration_s)
        return w

    def resume_wrap_up(self, cand: sel.Candidate, rec: dict, r: SessionResult, since: str | None, message: str,
                       step: str, cause: str, title: str | None) -> SessionResult:
        """Resume a stopped work session with a wrap-up `message`, shared by the end-time wrap-up and the hard wrap-up
        on demand (strict-end-time D4, owner-wrap-up-on-demand D5): the result is `interrupted` / `cause` unless the
        wrap-up ended normally with the phase complete, or ended in a usage limit or an owner wait."""
        start = since or r.started
        w = self.session(cand.team, message, cand.phase, cand.handover, resume=r.session_id, since=start,
                         title=title, step=step, wrap_up=True)
        keep = w.outcome in ("usage_limit", "waiting_for_owner") or (
            normal_end(w) and w.outcome != "error" and self.phase_complete(cand, rec, w, start))
        if not keep:
            w.outcome, w.interrupt_cause = "interrupted", cause
            self.mark_outcome(self.state.get(cand.handover) or rec, w)
        return w

    def mark_outcome(self, rec: dict, r: SessionResult) -> None:
        """Write a changed outcome into the item's session record."""
        for s in rec.get("sessions", []):
            if s.get("id") == r.session_id and s.get("started") == r.started:
                s["outcome"] = r.outcome
        self.state.save()

    # ---- wrap-up on demand (owner-wrap-up-on-demand)

    def wrap_up_path(self) -> Path:
        return self.cfg.run_dir / WRAP_UP_FILE

    def check_left_signals(self) -> bool:
        """At start (stop-signal-used-up-once-obeyed D2): a `STOP` or `WRAP_UP` file present now is left from an
        earlier run or meant for this one; it is named and left in place, and the run ends before its first step
        (True). The internal `wrap-up-request.json` is removed as before."""
        try:
            (self.cfg.run_dir / WRAP_UP_REQUEST).unlink(missing_ok=True)
        except OSError as exc:
            self.problem(f"could not remove {WRAP_UP_REQUEST}: {exc}")
        signals = left_signals(self.cfg.run_dir)
        if not signals:
            return False
        for name, ts in signals:
            self.out(left_signal_line(self.cfg.run_dir, name, ts, "Not starting;"))
        self.log.write("stop_signal_left", files=[{"name": name, "time": local_iso(ts)} for name, ts in signals])
        return True

    def obey_stop(self) -> int:
        """The run ends because of `STOP`: the file is used up (stop-signal-used-up-once-obeyed D1), the wrap-up files
        are dropped (STOP wins over a wrap-up request, owner-wrap-up-on-demand D8), and the run's code returned."""
        try:
            (self.cfg.run_dir / "STOP").unlink(missing_ok=True)
            consumed = True
        except OSError as exc:
            consumed = False
            self.problem(f"could not remove STOP: {exc}")
        self.log.write("stop", consumed=consumed)
        self.out("STOP file found; removed it, exiting." if consumed else "STOP file found; exiting.")
        self.drop_wrap_up_files()
        return self.end_goal("stopped", "STOP file found") if self.goal else 0

    def drop_wrap_up_files(self) -> None:
        for name in (WRAP_UP_FILE, WRAP_UP_REQUEST):
            try:
                (self.cfg.run_dir / name).unlink(missing_ok=True)
            except OSError as exc:
                self.problem(f"could not remove {name}: {exc}")

    def owner_wrap_up(self) -> dict | None:
        """The wrap-up on demand, or None (D2): one `stat` until the request is seen, then the request; the first
        time it is seen the dispatcher acts on it (D3)."""
        if self._wrap_req is not None:
            return self._wrap_req
        if not self.wrap_up_path().exists():
            return None
        with self.lock:
            if self._wrap_req is None:
                req = read_wrap_up(self.wrap_up_path())
                if req is not None:
                    self.act_on_wrap_up(req)
        return self._wrap_req

    def act_on_wrap_up(self, req: dict) -> None:
        """Once per run: no new step from now on; every running work session is listed for the hooks (D3)."""
        req["seen"] = time.time()
        self._wrap_req = req
        asked = [i for i in self._live.values() if i["work"]]
        for info in asked:
            if info["run_id"]:
                self.enlist(info, write=False)
        self.write_wrap_request()
        within = req.get("within")
        self.log.write("owner_wrap_up_requested", requested=local_iso(req["requested"]), within_min=within,
                       sessions=[{"team": i["team"], "handover": i["handover"], "phase": i["phase"],
                                  "session": (self._wrap_asked.get(i["run_id"]) or {}).get("session")}
                                 for i in asked])
        head = f"{stamp()}  Wrap-up requested ({hhmm(req['requested'])}"
        head += f", within {within:g} min): " if within else "): "
        if asked:
            n = len(asked)
            self.out(head + f"no new step starts; asking {n} running session{'' if n == 1 else 's'} to wrap up "
                     "after the current tool call: " + ", ".join(f"{i['team']} {i['handover']}" for i in asked))
        else:
            self.out(head + "no new step starts; nothing is running; the run ends.")

    def enlist(self, info: dict, write: bool = True) -> dict:
        """List a running work session for the hooks with its wrap-up text (D3); also one that started its process
        after the request was seen."""
        run_id = info["run_id"]
        if run_id not in self._wrap_asked:
            runs = self.running_records()
            session = next((s for s, v in runs.items() if v.get("run_id") == run_id), run_id)
            self._wrap_asked[run_id] = {"team": info["team"], "handover": info["handover"], "phase": info["phase"],
                                        "session": session, "delivered": None, "stop": None,
                                        "text": self.owner_text(info)}
            if write:
                self.write_wrap_request()
        return self._wrap_asked[run_id]

    def owner_candidate(self, info: dict) -> sel.Candidate:
        rec = self.state.get(info["handover"]) or {}
        return sel.Candidate(kind="work", team=info["team"], handover=info["handover"],
                             title=info.get("title") or rec.get("title") or "", phase=info["phase"], recency="",
                             team_index=0, change=rec.get("change"))

    def owner_text(self, info: dict, hard: str | None = None) -> str:
        lock = self.cfg.team(info["team"]).repo / ".git" / "index.lock"
        return prompts.owner_wrap_up_message(self.owner_candidate(info), self.cfg.wrap_up_minutes,
                                             self.goal_for(info["team"]), self.profile(info["team"]), hard=hard,
                                             index_lock=bool(hard) and lock.is_file())

    def write_wrap_request(self) -> None:
        data = {"run": os.getpid(), "requested": local_iso(self._wrap_req["requested"]),
                "sessions": {rid: a["text"] for rid, a in self._wrap_asked.items()}}
        path = self.cfg.run_dir / WRAP_UP_REQUEST
        for attempt in range(5):  # a hook reading the file may hold it open for a moment (Windows)
            try:
                write_json_atomic(path, data)
                return
            except OSError as exc:
                if attempt == 4:
                    self.problem(f"could not write {WRAP_UP_REQUEST}: {exc}")
                time.sleep(0.1)

    def owner_tick(self, live: dict, r: SessionResult) -> str | None:
        """The per-session watch after the request (D5): delivery from the hooks' marker, the grace after it, the
        `--within` limit; a session that is not a work session is only stopped at that limit."""
        req, now = self._wrap_req, time.time()
        within = req.get("within")
        reached = within is not None and now >= req["requested"] + within * 60
        if not live["work"]:
            if reached:
                self.log.write("owner_wrap_up_stop", team=live["team"], handover=live["handover"],
                               phase=live["phase"], session=r.session_id, reason="within")
                self.problem(f"{live['team']} {STEP_KIND.get(live['phase'], live['phase'])}: wrap-up limit "
                             f"{within:g} min reached; the session is stopped")
                return OWNER_STOP
            return None
        live["run_id"] = live["run_id"] or r.run_id
        a = self.enlist(live)
        if a["delivered"] is None:
            try:
                markers = read_markers(self.cfg.run_dir, r.run_id)
            except (OSError, ValueError):  # a marker line being written: read again at the next tick
                markers = []
            self.owner_delivered(a, markers)
        if a["delivered"] is not None:
            if now >= a["delivered"] + self.cfg.wrap_up_minutes * 60:
                return self.owner_stop(a, "grace", OWNER_STOP)
            return None
        if reached:
            return self.owner_stop(a, "within", OWNER_HARD)
        return None

    def owner_delivered(self, a: dict, markers: list[dict]) -> None:
        """Note the delivery once the hooks' marker shows it (D5): event and console line."""
        marker = next((m for m in markers if m.get("event") == "owner_wrap_up"), None)
        if marker is None or a["delivered"] is not None:
            return
        now = time.time()
        a["delivered"] = now
        tool = marker.get("tool_name") if marker.get("source") == "tool" else None
        self.log.write("owner_wrap_up_delivered", team=a["team"], handover=a["handover"], session=a["session"],
                       source=marker.get("source"), tool_name=tool, after_s=round(now - self._wrap_req["requested"]))
        self.out(f"{stamp()}  {a['team']} {a['handover']}: wrap-up request delivered "
                 + (f"after {tool or 'a tool call'}" if marker.get("source") == "tool" else "at the end of its turn")
                 + f"; wrapping up within {self.cfg.wrap_up_minutes:g} min")

    def owner_stop(self, a: dict, reason: str, answer: str) -> str:
        a["stop"] = reason
        self.log.write("owner_wrap_up_stop", team=a["team"], handover=a["handover"], phase=a["phase"],
                       session=a["session"], reason=reason)
        what, grace = f"{a['team']} {a['handover']}", self.cfg.wrap_up_minutes
        if answer == OWNER_STOP:
            self.problem(f"{what}: wrap-up time ({grace:g} min) is over; the session is stopped")
        else:
            why = "its time limit was reached" if reason == "max_time" else "the wrap-up limit was reached"
            self.problem(f"{what}: {why} before the request reached it; the session is stopped"
                         + (f" and resumed to wrap up within {grace:g} min" if grace > 0 else ""))
        return answer

    def owner_deadline(self, live: dict | None, r: SessionResult) -> str:
        """A work session's maximum duration after the request: no limit check, no extension (D5)."""
        info = dict(live or {"team": r.team, "handover": r.handover, "phase": r.phase, "title": None})
        info["run_id"] = r.run_id
        a = self.enlist(info)
        return self.owner_stop(a, "max_time", OWNER_STOP if a["delivered"] is not None else OWNER_HARD)

    def owner_keeps(self, cand: sel.Candidate, rec: dict, r: SessionResult, since: str) -> bool:
        """A session asked to wrap up keeps a completed phase, a usage limit or an owner wait (D6)."""
        return r.outcome in ("usage_limit", "waiting_for_owner") or (
            normal_end(r) and r.outcome != "error" and self.phase_complete(cand, rec, r, since))

    def owner_interrupted(self, rec: dict, r: SessionResult) -> None:
        r.outcome, r.interrupt_cause = "interrupted", OWNER_WRAP_UP
        self.mark_outcome(rec, r)
        if r.handover in self._wrap_ended:
            self._wrap_ended[r.handover].update(outcome=r.outcome, cause=r.interrupt_cause)

    def owner_hard_wrap_up(self, team: str, phase: str, handover: str, r: SessionResult, since: str | None,
                           title: str | None) -> SessionResult:
        """Resume a work session stopped before the request reached it with the hard wrap-up prompt, limited to
        `wrap_up_minutes` (D5); its result is the step's result."""
        a = self._wrap_asked.get(r.run_id) or {}
        info = {"team": team, "handover": handover, "phase": phase, "title": title}
        rec = self.state.get(handover) or {}
        cand = self.owner_candidate(info)
        w = self.resume_wrap_up(cand, rec, r, since, self.owner_text(info, hard=a.get("stop") or "within"),
                                "owner wrap-up", OWNER_WRAP_UP, title)
        self._wrap_ended[handover] = {"team": team, "handover": handover, "outcome": w.outcome,
                                      "cause": w.interrupt_cause}
        self.log.write("owner_wrap_up_resume", team=team, handover=handover, phase=phase, session=r.session_id,
                       reason=a.get("stop"), grace_min=self.cfg.wrap_up_minutes, wrap_up_session=w.session_id,
                       outcome=w.outcome, interrupt_cause=w.interrupt_cause, duration_s=w.duration_s)
        return w

    def owner_wrap_up_end(self) -> int:
        """The run's end after a wrap-up on demand (D8)."""
        ended = list(self._wrap_ended.values())
        self.log.write("owner_wrap_up_done", sessions=ended,
                       duration_s=round(time.time() - self._wrap_req["seen"]))
        n = len(ended)
        parts = ", ".join(f"{e['team']} {e['handover']} {e['outcome']}" for e in ended)
        self.out(f"{stamp()}  Wrap-up done: {n} session{'' if n == 1 else 's'} ended"
                 + (f" ({parts})" if parts else "") + "; exiting.")
        self.drop_wrap_up_files()
        return self.end_goal("stopped", "wrap-up requested") if self.goal else 0

    def wrap_up(self, team: str, phase: str, handover: str, r: SessionResult, since: str | None,
                title: str | None) -> SessionResult:
        """Resume a work session stopped at its last time limit with the wrap-up prompt (wrap-up W4 steps 3-5);
        its result is the step's result, and progress counts from the first part's start."""
        rec = self.state.get(handover) or {}
        cand = sel.Candidate(kind="work", team=team, handover=handover, title=title or rec.get("title") or "",
                             phase=phase, recency="", team_index=0, change=rec.get("change"))
        lock = self.cfg.team(team).repo / ".git" / "index.lock"
        message = prompts.wrap_up_message(cand, round(r.duration_s / 60), r.extensions_used, self.cfg.wrap_up_minutes,
                                          lock.is_file(), self.goal_for(team), self.profile(team))
        w = self.session(team, message, phase, handover, resume=r.session_id, since=since or r.started, title=title,
                         step="wrap-up", wrap_up=True)
        self.log.write("wrap_up", team=team, handover=handover, phase=phase, session=r.session_id,
                       elapsed_s=r.duration_s, extensions_used=r.extensions_used, grace_min=self.cfg.wrap_up_minutes,
                       wrap_up_session=w.session_id, outcome=w.outcome, timeout_reason=w.timeout_reason,
                       duration_s=w.duration_s)
        self.time_limit_entry(self.state.get(handover) or rec, r, phase, "wrap_up", w.timeout_reason, w.outcome)
        return w

    def time_limit_entry(self, rec: dict, r: SessionResult, phase: str, kind: str, reason: str | None,
                         outcome: str) -> None:
        """The item's history of sessions wrapped up or cut by a time limit, for its review (wrap-up W6.2)."""
        rec.setdefault("time_limits", []).append({
            "session": r.session_id, "phase": phase, "kind": kind, "reason": reason,
            "extensions": r.extensions_used, "elapsed_s": r.duration_s, "outcome": outcome})
        self.state.save()

    def _on_interrupt(self, signum, frame) -> None:
        self._interrupts += 1
        self.stop_after_session = True
        if not self._parallel:
            if self._interrupts == 1:
                self.out("\nFinishing the current session, then exiting; press Ctrl+C again to end it now.")
            else:
                self.out("\nEnding the current session.")
                self.get_runner().kill()
                if self.check_runner is not None:  # a limit check running next to it (check-session D2)
                    self.check_runner.kill()
            return
        n = len(self.workers)  # parallel-sessions D1: every running session
        if self._interrupts == 1:
            self.out(f"\nFinishing the {n} running session{'' if n == 1 else 's'}, then exiting; "
                     "press Ctrl+C again to end them now.")
            return
        self.out(f"\nEnding the {n} running session{'' if n == 1 else 's'}.")
        for w in list(self.workers):
            for runner in (w.runner, w.check_runner):
                if runner is not None:
                    runner.kill()

    def recover(self) -> None:
        """Sessions left running by a dispatcher that is gone (window closed, reboot, crash): each is handled as one
        (parallel-sessions D4)."""
        runs = self.running_records()
        self.state.meta.pop("running", None)
        for run in list(runs.values()):
            if isinstance(run, dict):
                self.recover_one(run)
        self.state.save()

    def recover_one(self, run: dict) -> None:
        """End the leftover process, and resume the session next if it worked on a handover; a short step runs
        again when due (design D6)."""
        pid, started = run.get("pid") or 0, iso_ts(run["started"]) if run.get("started") else 0
        created = process_started(pid) if pid_alive(pid) else None
        if created is not None and created <= started + 1:  # a later process only reuses the PID
            kill_pid_tree(pid)
        stream = self.cfg.run_dir / "sessions" / f"{run.get('run_id')}.jsonl"
        try:
            at = stream.stat().st_mtime
        except OSError:
            at = started or time.time()
        team, hid, phase = run.get("team"), run.get("handover"), run.get("phase")
        rec = self.state.get(hid) if hid else None
        resumable = rec is not None and phase not in STEP_KIND and run.get("step") != "owner answer"
        what = f"{team} {hid}" if hid else f"{team} {STEP_KIND.get(phase, phase)}"
        self.log.write("interrupted", team=team, handover=hid, phase=phase, session=run.get("session"),
                       cause="dispatcher_stopped", resumed=resumable)
        self.problem(f"{what}: session {run.get('session')} ({STEP_KIND.get(phase, phase)}) was interrupted at "
                     f"{stamp(at)} - dispatcher stopped; "
                     + ("it will be resumed" if resumable else "it will run again when due"))
        if resumable:
            rec["sessions"].append({"id": run.get("session"), "team": team, "phase": phase, "outcome": "interrupted",
                                    "started": run.get("started"), "ended": None})
            rec["resume_after_timeout"] = {"session": run.get("session"), "team": team, "phase": phase,
                                           "reason": "dispatcher_stopped", "duration_s": None}
        self.state.save()

    def start_backoff(self, r: SessionResult | None = None) -> None:
        """Wait for the exhausted window's reported reset; the doubling back-off only when none is known (design D4)."""
        now = time.time()
        found = exhausted_window(r.usage if r else {}, now) or exhausted_window(self.effective_usage(), now)
        if found:
            window, w = found
            self.log.write("usage_limit", window=window, resets_at=w["resets_at"])
            self.wait_for_reset(window, w, "limit_hit")
            self.state.save()
            self.share_hold(w["resets_at"] + USAGE_MARGIN_S, window)
            return
        minutes = self.state.meta.get("backoff_minutes")
        minutes = self.cfg.usage_backoff_minutes if not minutes else min(minutes * 2, self.cfg.usage_backoff_max_minutes)
        self.state.meta["backoff_minutes"] = minutes
        self.state.meta["backoff_until"] = time.time() + minutes * 60
        self.log.write("usage_limit", backoff_minutes=minutes)
        self.problem(f"Usage limit reached; no new session for {minutes} min.")
        self.state.save()
        self.share_hold(self.state.meta["backoff_until"], None)

    def escalate(self, handover: str, team: str, reason: str, stalled: bool = False, *, session: str | None = None,
                 phase: str | None = None, question=None, result_tail: str = "", title: str | None = None,
                 body: str | None = None, denied: list[dict] | None = None) -> None:
        """Mark the item and send the owner an escalation handover from `team` (the escalated session's team);
        `title` / `body` replace the generic wording."""
        rec = self.state.escalate(handover, team, reason, stalled=stalled)
        self.log.write("stalled" if stalled else "escalation", team=team, handover=handover, reason=reason)
        self.problem(f"{'STALLED' if stalled else 'ESCALATED'} {handover} ({team}): {reason}")
        open_link = self.state.open_escalation(handover)
        if open_link:  # one open escalation handover per item (design E3)
            self.out(f"    escalation handover {open_link['handover']} is still open; not sending another")
        else:
            body = body or prompts.escalation_body(team=team, handover=handover, reason=reason, phase=phase,
                                                   change=rec.get("change"), question=question,
                                                   result_tail=result_tail, session=session,
                                                   repo=str(self.cfg.team(team).repo), denied=denied,
                                                   label=self.profile(team).label)
            sent = self.send_to_owner(team, title or prompts.escalation_title(team, reason), body, handover, reason)
            if sent:
                rec["escalation"] = {"handover": sent, "team": team, "session": session, "phase": phase,
                                     "reason": reason, "question": question, "sent": now_ts(), "answered": False}
        self.state.save()

    def send_to_owner(self, team: str, title: str, body: str, handover: str | None, reason: str,
                      **extra) -> str | None:
        """`ho new` an escalation handover to the owner, then `ho sync`. Returns its ID, or None on failure."""
        try:
            hid = self.hub.new(team, self.cfg.owner_team, title, body, tags=["escalation"],
                               refs=[handover] if handover else [])["id"]
        except (HoError, KeyError) as exc:
            self.log.write("escalation_send_failed", team=team, handover=handover, reason=reason, error=str(exc))
            self.problem(f"could not send the escalation handover to {self.cfg.owner_team}: {exc} "
                         "(the item stays escalated; see `escalations`)")
            return None
        self.log.write("escalation_sent", team=team, handover=handover, escalation=hid, reason=reason, **extra)
        self.out(f"    escalation handover {hid} sent to {self.cfg.owner_team}")
        self.sync_hub()
        return hid

    def sync_hub(self) -> None:
        try:
            self.hub.sync()
        except HoError as exc:
            self.problem(f"ho sync failed: {exc}")

    # ---- owner answers (design E4)

    def owner_answers(self, notify: bool = False) -> list[tuple[str, dict, dict, dict]]:
        """(item, link, answer event, escalation handover) for every open escalation the owner answered, oldest first.
        In a goal run an answer to a paused item is kept for later (paused-work D3); `notify`: the loop's call, which
        shows the skip line."""
        found = []
        skips, work = self.goal_skips() if self.goal is not None else ({}, set())
        teams = self.goal_team_holds() if self.goal is not None else {}
        for hid in list(self.state.records):
            link = self.state.open_escalation(hid)
            if not link or not self.state.blocked(hid):  # `clear` drops the link; an answer then is ignored
                continue
            try:
                shown = self.hub.show(link["handover"])
            except HoError as exc:
                self.problem(f"ho show {link['handover']} failed: {exc}")
                continue
            event = next((e for e in shown.get("events", []) if e.get("team") == self.cfg.owner_team
                          and e.get("action") in ("respond", "decline")), None)
            hold = self.goal_hold(link["team"], hid, skips, work, teams) if self.goal is not None else None
            if event and hold:
                if notify:
                    self.goal_skip_notice(link["team"], hid, link.get("phase") or "apply", *hold)
            elif event:
                found.append((hid, link, event, shown))
        return sorted(found, key=lambda f: f[2].get("at", ""))

    def resume_with_answer(self, hid: str, link: dict, event: dict, shown: dict) -> SessionResult:
        action, answer = event["action"], (event.get("body") or "").strip()
        team, phase = link["team"], link.get("phase") or "apply"
        if action == "decline" and not sel.is_closed(shown):  # in case `--auto-close` left it open
            try:
                self.hub.close(link["handover"], team, "declined by owner", force=True)
                self.sync_hub()
            except HoError as exc:
                self.problem(f"ho close {link['handover']} failed: {exc}")
        link["answered"] = True
        self.state.clear(hid)
        rec = self.state.ensure(hid, team)
        self.log.write("owner_answer", team=team, handover=hid, escalation=link["handover"], action=action,
                       answer=answer, session=link.get("session"))
        self.out(f"{stamp()}  owner {'declined' if action == 'decline' else 'answered'} {link['handover']} "
                 f"for {hid}; resuming {team}")
        self.state.save()
        cand = self.answer_candidate(hid, team, phase, rec)
        # progress counts from the escalated session's first start: its hub activity (e.g. `ho ack`) counts (design E8)
        since = min((s["started"] for s in rec["sessions"] if s["id"] == link.get("session") and s.get("started")),
                    default=None)
        context = self.answer_context(cand, declined=action == "decline")
        result = None
        if link.get("session"):
            result = self.session(team, prompts.owner_resume_message(link, action, answer, context)
                                  + self.parallel_note(),
                                  phase, hid,
                                  resume=link["session"], since=since, title=cand.title, step="owner answer")
        if result is None or resume_failed(result):
            self.out(f"    session {link.get('session')} could not be resumed; starting a fresh {phase} session")
            result = self.session(team, self.work_prompt(cand, rec, self.goal_for(team))
                                  + prompts.owner_fresh_note(link, action, answer, context) + self.parallel_note(),
                                  phase, hid, since=since, title=cand.title, step="owner answer")
        return self.finish(cand, rec, result, since)

    def answer_context(self, cand: sel.Candidate, declined: bool = False, retry: bool = False) -> str:
        """The work context of a session resumed with an answer: the undone tasks read now from the item's
        artefact, the goal file's path in a goal run (answer-resume context D6)."""
        profile = self.profile(cand.team)
        undone = profile.checks.undone(self.cfg.team(cand.team).repo, cand.change)
        goal_path = str(self.goal.path) if self.goal else None
        return prompts.work_context(cand, undone, goal_path, declined, profile, retry=retry)

    def answer_candidate(self, hid: str, team: str, phase: str, rec: dict) -> sel.Candidate:
        try:
            shown = self.hub.show(hid)
        except HoError:
            shown = {}
        kind = phase if phase in ("review", "archive") else "work"
        if shown.get("title") and not rec.get("title"):
            rec["title"] = shown["title"]
        return sel.Candidate(kind=kind, team=team, handover=hid, title=shown.get("title") or rec.get("title") or "",
                             phase=phase, recency=now_ts(), team_index=self.cfg.team_ids().index(team),
                             change=rec.get("change"), expects=shown.get("expects"))

    # ---- after a session (spec: Session outcome, Archive gate)

    def after_session(self, cand: sel.Candidate, rec: dict, r: SessionResult, since: str | None = None,
                      retried_from: SessionResult | None = None) -> None:
        """`retried_from`: the session whose denials this resumed session retried; no second retry then, and an
        escalation lists both sessions' denials (denial-with-allowed-way-retried-once D4, D5)."""
        hid, team = cand.handover, cand.team
        blocked = None
        if cand.phase in ("apply", "act", "verdict") and r.outcome not in ("interrupted", "usage_limit"):  # N3
            blocked = prompts.parse_blocked(r.result_text) or prompts.parse_blocked(r.assistant_text)
            if blocked and (r.unescalated_denials or self.phase_complete(cand, rec, r, since or r.started)):
                blocked = None  # a completed phase is handled as before, whatever its last line says
            if blocked:
                self.log.write("blocked_on_owner", team=team, handover=hid, session=r.session_id, phase=cand.phase,
                               outcome=r.outcome, reason=blocked)
                r.outcome = "waiting_for_owner"
                for s in rec["sessions"]:
                    if s.get("id") == r.session_id:
                        s["outcome"] = r.outcome
        if r.unescalated_denials:  # decided in session() (escalate-denial D1, finished-outcome-after-denial D2)
            self.denial_not_escalated(cand, rec, r)
        if r.outcome == "waiting_for_owner":
            retry = self.retryable_denials(cand, r, blocked) if retried_from is None else None
            if retry:
                self.denial_retry(cand, rec, r, retry, blocked, since)
            else:
                self.escalate_wait(cand, r, blocked, retried_from)
            return
        if r.outcome == "usage_limit" or self.state.blocked(hid):
            return
        if cand.phase == "propose":
            change = self.session_change(team, hid, r)
            if change:
                rec["change"] = change
                rec["phase"] = "propose"
            else:  # no change to apply: the handover stays new and is proposed again (design P1)
                self.log.write("propose_without_change", team=team, handover=hid, outcome=r.outcome,
                               session=r.session_id)
                p = self.profile(team)
                self.problem(f"{team} {hid}: propose created no {p.label or p.noun}; the next session is propose "
                             "again")
        elif cand.phase == "apply":
            rec["phase"] = "apply"
        elif cand.phase in ("act", "verdict"):
            rec["phase"] = cand.phase
        self.hub_phase(hid, rec, since or r.started)
        progress = bool(r.progress_sources)
        if cand.phase == "archive":
            progress = r.outcome == "finished" and self.change_archived(team, rec)
            if progress or (r.outcome == "finished" and not rec.get("change")):
                rec["phase"] = "archived"
                progress = True
        other = rec.get("resume_after_timeout")
        keep = bool(other and other.get("team") != team and cand.kind == "decision")  # the worker's resume waits (D5)
        if r.outcome == "interrupted":  # resumed whatever it did; the counter stays (sleep-aware D4)
            if keep:
                return
            if rec.get("phase") == "archived":
                rec.pop("resume_after_timeout", None)
            else:
                rec["resume_after_timeout"] = {"session": r.session_id, "team": team, "phase": cand.phase,
                                               "reason": r.interrupt_cause, "duration_s": r.duration_s}
            return
        if keep:
            pass
        elif r.timeout_reason and progress:  # continue it in its own context next time (design T4)
            rec["resume_after_timeout"] = {"session": r.session_id, "team": team, "phase": cand.phase,
                                           "reason": r.timeout_reason, "duration_s": r.duration_s,
                                           **({"limit_reason": r.limit_reason} if r.limit_reason else {})}
        else:
            rec.pop("resume_after_timeout", None)
        if r.wait is not None:  # held, not counted: the counter neither grows nor resets (session-wait-holds-item D3)
            rec["wait"] = r.wait
            self.log.write("waiting_on_condition", team=team, handover=hid, session=r.session_id,
                           condition=r.wait["condition"], since=r.wait["since"], phase=r.wait["phase"])
            self.out(f"{stamp()}  {hid} ({team}) held: waits for {r.wait['condition']}")
            return
        if progress:
            rec["no_progress"] = 0
        else:
            rec["no_progress"] = rec.get("no_progress", 0) + 1
            notes = r.progress_ignored == "change_notes"
            self.log.write("no_progress", team=team, handover=hid, count=rec["no_progress"],
                           timeout_reason=r.timeout_reason, **({"ignored": "change_notes"} if notes else {}))
            self.problem(f"{team} {hid}: no progress in this session "
                         f"({rec['no_progress']} of {self.cfg.no_progress_limit} before the item stalls)"
                         + (f" (commits changed only the {self.profile(team).noun}'s own files)" if notes else ""))
            if rec["no_progress"] >= self.cfg.no_progress_limit:
                self.escalate(hid, team, f"stalled: {rec['no_progress']} sessions without progress", stalled=True,
                              session=r.session_id, phase=cand.phase, result_tail=tail(r))

    def escalate_wait(self, cand: sel.Candidate, r: SessionResult, blocked: str | None,
                      retried_from: SessionResult | None = None) -> None:
        """Escalate a session that waits for the owner; after a denial retry, with the first session's denials too
        (denial-with-allowed-way-retried-once D5)."""
        questions = [m.get("question") for m in r.markers_of("escalation")]
        reasons = [f"blocked on the owner: {blocked}"] if blocked else []
        reasons += [f"asked: {json.dumps(q, ensure_ascii=False)[:300]}" for q in questions]
        reasons += [f"permission denied: {d.get('tool_name')}" for d in r.denials]
        question = questions[0] if len(questions) == 1 else (questions or None)
        denied = [denial_entry(d, cand.phase, r.session_id) for d in r.denials]
        if retried_from is not None:
            denied = [denial_entry(d, cand.phase, retried_from.session_id) for d in retried_from.denials] + denied
        if denied and not questions:  # one clear question for a denial, in every work phase (fewer-owner-waits D8)
            said = blocked or prompts.parse_blocked(r.result_text) or prompts.parse_blocked(r.assistant_text)
            question = said or denial_question(denied, cand.phase, retried=retried_from is not None and bool(r.denials))
        self.escalate(cand.handover, cand.team, "; ".join(reasons) or "waiting for the owner", session=r.session_id,
                      phase=cand.phase, question=question, result_tail=tail(r), denied=denied)

    # ---- one retry of a denial with a named allowed way (denial-with-allowed-way-retried-once)

    def retryable_denials(self, cand: sel.Candidate, r: SessionResult, blocked: str | None) -> list[dict] | None:
        """The session's denials with the hook's reasons when its end is retried instead of escalated (D1), else
        None."""
        if cand.phase not in PHASE_SIGNALS or not denial_only(r) or not normal_end(r):
            return None
        said = blocked or prompts.parse_blocked(r.result_text) or prompts.parse_blocked(r.assistant_text)
        if said and not said.lower().startswith("denied:"):  # another owner question: money, a decision
            return None
        if self._wrap_req is not None or self.ending(False) is not None:  # the run is being wound down
            return None
        if self.goal_paused_now(cand.handover, cand.team):  # paused meanwhile: no further step (paused-work D3)
            return None
        fallback = prompts.denial_rule(str(session_temp_dir(self.cfg, cand.team)))
        return hook_denials(r, fallback)

    def denial_retry(self, cand: sel.Candidate, rec: dict, r: SessionResult, denials: list[dict],
                     blocked: str | None, since: str | None) -> None:
        """Resume the session once to retry the denied steps the allowed way; its end is handled as any other
        (D3, D4). A failed resume escalates the first end."""
        entries = [{**denial_entry(d, cand.phase, r.session_id), "reason": d["reason"]} for d in denials]
        self.log.write("denial_retry", team=cand.team, handover=cand.handover, phase=cand.phase,
                       session=r.session_id, denials=entries)
        tools = ", ".join(dict.fromkeys(str(e["tool"]) for e in entries))
        noun = "denial" if len(entries) == 1 else "denials"
        self.problem(f"{cand.team} {cand.handover}: permission {noun} with a named allowed way ({tools}); "
                     "resuming the session once to retry it")
        since = since or r.started
        message = prompts.denial_retry_message(entries, self.answer_context(cand, retry=True)) + self.parallel_note()
        result = self.session(cand.team, message, cand.phase, cand.handover, resume=r.session_id, since=since,
                              title=cand.title or rec.get("title"), step="denial retry")
        if result is None or resume_failed(result):
            self.out(f"    session {r.session_id} could not be resumed; asking the owner")
            self.escalate_wait(cand, r, blocked)
            return
        if result.outcome == "question" and self._wrap_req is not None:  # as finish() does
            self.owner_interrupted(rec, result)
        while result.outcome == "question" and self.cfg.triage:
            resumed = self.triage(cand, result, since)
            if resumed is None:
                break
            result = resumed
        self.after_session(cand, rec, result, since, retried_from=r)

    def session_change(self, team: str, handover: str, r: SessionResult) -> str | None:
        """The artefact a propose session named or created (the profile's check, workflow-profiles D5)."""
        return self.profile(team).checks.artefact(self.cfg.team(team).repo, handover, r.result_text, r.assistant_text)

    def change_archived(self, team: str, rec: dict) -> bool:
        """The item's artefact is known and gone from `team`'s repository (the profile's check)."""
        change = rec.get("change")
        return bool(change) and self.profile(team).checks.archived(self.cfg.team(team).repo, change)

    def phase_complete(self, cand: sel.Candidate, rec: dict, r: SessionResult, since: str) -> bool:
        """The phase's own completion signal since `since` (escalate-denial D2): propose, a change; apply or act,
        the worker's `done` / `decline` / `respond` (no-loop N3: answered); review, a close or a return to the worker;
        a decision session, any event of the sender on the handover; archive, the change archived."""
        if cand.phase == "propose":
            return bool(self.session_change(cand.team, cand.handover, r))
        if cand.phase == "archive":
            return self.change_archived(cand.team, rec)
        try:
            show = self.hub.show(cand.handover)
        except HoError as exc:
            self.problem(f"ho show {cand.handover} failed: {exc}")
            return False
        worker = rec.get("team")
        for e in show.get("events", []):
            if e.get("at", "") <= since:
                continue
            if cand.kind == "decision":  # any answer of the sender on the handover (decision-request D3)
                if e.get("team") == cand.team and e.get("action") != "seen":
                    return True
                continue
            if (cand.phase in ("apply", "act", "verdict") and e.get("team") == worker
                    and e.get("action") in ("done", "decline", "respond")):
                return True
            if cand.phase == "review" and (e.get("action") == "close" or (
                    e.get("team") == cand.team and e.get("action") == "return" and e.get("target") == worker)):
                return True
        return False

    def ended_by_decision_request(self, cand: sel.Candidate, r: SessionResult, since: str) -> bool:
        """A propose / apply / act session left a decision request of its team on its handover after `since` and
        did not end with a `BLOCKED: owner` line for something other than a denial (RB-049 D1, A1, A2)."""
        if cand.phase not in ("propose", "apply", "act"):
            return False
        said = prompts.parse_blocked(r.result_text) or prompts.parse_blocked(r.assistant_text)
        if said and not said.lower().startswith("denied:"):  # the owner's question wins (D4)
            return False
        try:
            show = self.hub.show(cand.handover)
        except HoError as exc:
            self.problem(f"ho show {cand.handover} failed: {exc}")
            return False
        return any(e.get("at", "") > since and e.get("team") == cand.team and sel.is_decision_request(e)
                   for e in show.get("events", []))

    def denial_not_escalated(self, cand: sel.Candidate, rec: dict, r: SessionResult) -> None:
        """Log and print a denial in a completed phase or in a session that ended with a decision request; keep it
        for the item's next review and the goal report (escalate-denial D3–D5, RB-049 D3)."""
        denials = [denial_entry(d, cand.phase, r.session_id) for d in r.denials]
        self.log.write("denial_not_escalated", team=cand.team, handover=cand.handover, phase=cand.phase,
                       session=r.session_id, denials=denials, ended_by=r.unescalated_by)
        tools = ", ".join(dict.fromkeys(str(d["tool"]) for d in denials))
        noun = "denial" if len(denials) == 1 else "denials"
        what = ("session ended with a decision request" if r.unescalated_by == "decision_request"
                else "phase completed")
        self.problem(f"{cand.team} {cand.handover}: {what} despite the permission {noun} ({tools}); not escalated")
        if cand.phase in ("propose", "apply", "act"):  # a review or archive has no later reviewer
            rec.setdefault("unescalated_denials", []).extend(denials)
        if self.goal:
            self.goal.unescalated_denials += [{"handover": cand.handover, "team": cand.team, **d} for d in denials]
            self.goal_save()

    def start_prompt(self, cand: sel.Candidate, rec: dict, goal: str | None, *, lock: bool,
                     dry: bool = False) -> str:
        """The full prompt of the first session of a work item: the resume message after a time limit (``lock``:
        a stale git index lock exists) or the phase prompt, followed by the parallel note. The real start and
        dry-run both use it; ``dry`` leaves the record unchanged (dry-run-exact-prompt D1, D2)."""
        if cand.timeout_resume:
            prompt = prompts.timeout_resume_message(cand, cand.timeout_resume, lock, goal, self.profile(cand.team))
        else:
            prompt = self.work_prompt(cand, rec, goal, consume=not dry)
        return prompt + self.review_rule(cand.team, consume=not dry) + self.parallel_note()

    def work_prompt(self, cand: sel.Candidate, rec: dict, goal: str | None, *, consume: bool = True) -> str:
        """The phase prompt; a review prompt names the worker's denials that were not escalated, then drops them
        (escalate-denial D3) unless ``consume`` is false (dry-run). A product-team prompt of a run without a goal
        carries the no-goal block (goal-ends-with-run D1)."""
        no_goal = None if goal else self.no_goal_for(cand.team)
        profile = self.profile(cand.team)
        if cand.kind == "decision":  # core-owned (decision-request D4)
            return prompts.decision_prompt(cand, goal, no_goal=no_goal, profile=profile)
        if cand.phase == "verdict":  # reviewer-team-kind R8
            task, repo = self.review_task(cand)
            focus = config_mod.review_focus(self.cfg, cand.team, prompts.template_values(cand, profile), self.problem)
            return prompts.verdict_prompt(cand, task=task, repo=repo, goal=goal, profile=profile, focus=focus,
                                          team=self.cfg.team(cand.team))
        if cand.phase == "act" and self.cfg.readonly_repos(cand.team):  # a reviewer's other work stays read-only
            return prompts.phase_prompt(cand, goal, no_goal=no_goal, profile=profile) + "\n\n" + prompts.readonly_rules(
                self.cfg.team(cand.team))
        if cand.phase == "review":
            denials = rec.pop("unescalated_denials", None) if consume else rec.get("unescalated_denials")
            return prompts.phase_prompt(cand, goal, denials=denials,
                                        time_limits=rec.get("time_limits"), no_goal=no_goal, profile=profile)
        return prompts.phase_prompt(cand, goal, no_goal=no_goal, profile=profile)

    def review_task(self, cand: sel.Candidate) -> tuple[str | None, str | None]:
        """The task a review request references and the reviewed repository (R8)."""
        try:
            refs = self.hub.show(cand.handover).get("refs") or []
        except HoError:
            refs = []
        reviewed = self.cfg.team(cand.team).reviews
        for ref in refs:
            team = (self.state.get(ref) or {}).get("team")
            if team in reviewed:
                return ref, str(self.cfg.team(team).repo)
        return (refs[0] if refs else None), None

    def hub_phase(self, handover: str, rec: dict, since: str) -> None:
        """Move the record's phase on the worker's `done` / `decline` or a return to the worker since `since`."""
        try:
            show = self.hub.show(handover)
        except HoError as exc:
            self.problem(f"ho show {handover} failed: {exc}")
            return
        worker = rec.get("team")
        for e in show.get("events", []):
            if e.get("at", "") <= since or e.get("action") == "seen":
                continue
            if e.get("team") == worker and e.get("action") == "done":
                rec["phase"] = "done"
            elif e.get("team") == worker and e.get("action") == "decline":
                rec["phase"] = "declined"
            elif e.get("action") == "return" and e.get("target") == worker:
                rec["phase"] = "apply"

    def made_progress(self, team: str, handover: str, since: str, base: dict | None = None, phase: str | None = None,
                      ignored: list[str] | None = None) -> list[str]:
        """Progress sources since the item's work began (spec: Session outcome; design T3): `hub` (activity of
        `team` on the handover or a new handover from it), `commits` (new commits on any branch of its repository
        since the snapshot `base`), `tasks` (more checked tasks in the change's tasks.md than in `base`).
        Hub progress is the core's; the repository sources come from the team's profile (workflow-profiles D5): for
        `openspec`, in apply and act with a known change, commits count only if they change a file outside the
        change's own directory (no-loop N2); otherwise `"change_notes"` is added to `ignored`."""
        sources = []
        try:
            show = self.hub.show(handover)
        except HoError as exc:
            self.problem(f"ho show {handover} failed: {exc}")
            show = None
        if show is not None:
            new = [e for e in show.get("events", []) if e.get("at", "") > since and e.get("action") != "seen"]
            try:
                sent = [] if any(e.get("team") == team for e in new) else self.hub.sent_by(team)
            except HoError:
                sent = []
            if any(e.get("team") == team for e in new) or any(h.get("created", "") > since for h in sent):
                sources.append("hub")
        if base:  # missing for items started before the snapshot existed: hub-only progress
            sources += self.profile(team).checks.progress(self.cfg.team(team).repo, base, phase, ignored)
        return sources

    # ---- product triage (design D10)

    def triage(self, cand: sel.Candidate, asked: SessionResult, since: str | None = None) -> SessionResult | None:
        tri = self.cfg.triage
        hid, team = cand.handover, cand.team
        rec = self.state.ensure(hid, team)
        question = asked.markers_of("question")[-1].get("question")
        owner = dict(session=asked.session_id, phase=cand.phase, question=question, result_tail=tail(asked))
        rec["triage_count"] = rec.get("triage_count", 0) + 1
        if rec["triage_count"] > tri.max_per_handover:
            self.escalate(hid, team, f"more than {tri.max_per_handover} product triages for this handover", **owner)
            return None
        goal = self.goal_for(tri.team)
        consult = self.session(tri.team, prompts.consult_prompt(question, team, hid, rec.get("change"), goal,
                                                                None if goal else self.no_goal_for(tri.team),
                                                                self.profile(team).label),
                               "consult", hid, tools=CONSULT_TOOLS, json_schema=prompts.VERDICT_SCHEMA,
                               title=rec.get("title") or cand.title)
        if consult.outcome == "interrupted":  # the asking session is resumed and asks again (sleep-aware D4)
            rec["triage_count"] -= 1
            asked.outcome, asked.interrupt_cause = "interrupted", consult.interrupt_cause
            self.log.write("triage", team=team, handover=hid, session=asked.session_id,
                           consult_session=consult.session_id, outcome=consult.outcome, verdict=None,
                           question=question, duration_s=consult.duration_s)
            return None
        verdict = parse_verdict(consult)
        self.log.write("triage", team=team, handover=hid, session=asked.session_id,
                       consult_session=consult.session_id, outcome=consult.outcome, verdict=verdict,
                       question=question, duration_s=consult.duration_s)
        self.problem(f"{team} {hid}: question went to product triage, "
                     + (f"verdict {verdict['verdict']}" if verdict else f"no valid verdict ({consult.outcome})"))
        if consult.outcome != "finished" or verdict is None:
            self.escalate(hid, team, f"product triage failed ({consult.outcome}, verdict {verdict!r}); "
                                     f"question: {json.dumps(question, ensure_ascii=False)[:300]}", **owner)
            return None
        if verdict["verdict"] == "owner":
            self.escalate(hid, team, f"product team asks for the owner: {verdict['reason']}; "
                                     f"question: {json.dumps(question, ensure_ascii=False)[:300]}", **owner)
            return None
        if verdict.get("note_for_owner"):
            self.team_decision(tri.team, team, hid, question, verdict)
        if rec.get("change") and not cand.change:  # the record knows the change once propose produced it
            cand = dataclasses.replace(cand, change=rec["change"])
        message = prompts.resume_message(verdict, question, self.cfg.default_answer, self.answer_context(cand))
        return self.session(team, message, cand.phase, hid, resume=asked.session_id, since=since or asked.started,
                            title=rec.get("title") or cand.title, step="triage answer")

    def team_decision(self, triage_team: str, team: str, handover: str, question, verdict: dict) -> None:
        """Inform the owner of a decision the triage team took, without holding anything: `--expects ack
        --auto-close`, tag `team-decision`, no `--ref` (fewer-owner-waits D10). A failure is logged and shown only."""
        title = prompts.team_decision_title(triage_team, team, handover)
        body = prompts.team_decision_body(triage_team=triage_team, team=team, handover=handover, question=question,
                                          verdict=verdict)
        try:
            sent = self.hub.new(triage_team, self.cfg.owner_team, title, body, tags=["team-decision"],
                                expects="ack", auto_close=True)["id"]
        except (HoError, KeyError) as exc:
            self.log.write("team_decision_send_failed", team=team, handover=handover, triage_team=triage_team,
                           error=str(exc))
            self.problem(f"could not send the team-decision handover to {self.cfg.owner_team}: {exc}")
            return
        self.log.write("team_decision_sent", team=team, handover=handover, triage_team=triage_team, notice=sent)
        self.out(f"    team-decision handover {sent} sent to {self.cfg.owner_team} (needs only an acknowledgement)")
        self.sync_hub()

    # ---- limit check at the maximum duration (check-session-at-time-limit)

    def limit_watch(self, team: str, handover: str, title: str | None, since: str | None, base: dict | None):
        """Runner callbacks for a work session's limit checks (design D1, D5) and its wrap-up at the last deadline
        (wrap-up W2, W3); (None, None) when checks and the wrap-up are both off."""
        check_team = self.product_team()
        checks = self.cfg.limit_checks if check_team is not None else 0
        wrap = self.cfg.wrap_up_minutes > 0
        used, aborted = [0], threading.Event()  # always callbacks: a wrap-up on demand answers at the deadline (D5)
        ctx = self.ctx()

        def on_deadline(r: SessionResult, elapsed: float) -> float | str | None:
            self._local.work = ctx  # the runner's check thread works for this session's worker (parallel D1)
            with self.lock:
                return deadline(r, elapsed)

        def deadline(r: SessionResult, elapsed: float) -> float | str | None:
            r.extensions_used = used[0]
            if self._wrap_req is not None:  # no limit check, no extension after a wrap-up request (owner D5)
                return self.owner_deadline(self._live.get(id(ctx)), r)
            if self.until_strict and self.until is not None and time.time() >= self.until:
                return WRAP_UP if wrap else None  # no limit check, no extension after a strict end time (D5)
            if used[0] >= checks:  # no extension left: wrap up, or end at the deadline without a check
                return WRAP_UP if wrap else None
            rec = self.state.get(handover)
            progress = self.made_progress(team, handover, since or r.started,
                                          base if since is None else base_of(rec, since) if rec else None)
            verdict = self.limit_check(check_team, r, elapsed, progress, used[0], title, aborted)
            if self._wrap_req is not None:  # requested while the check ran: its answer is ignored (owner D5)
                return self.owner_deadline(self._live.get(id(ctx)), r)
            if verdict is None:
                return None
            if verdict["verdict"] == "progressing":
                used[0] += 1
                r.extensions_used = used[0]
                return self.cfg.limit_check_minutes * 60
            r.limit_reason = verdict["reason"]
            return None

        def on_abort() -> None:  # the session ended while its check runs
            aborted.set()
            if ctx.check_runner is not None:
                ctx.check_runner.kill()
        return on_deadline, on_abort

    def limit_check(self, check_team: str, r: SessionResult, elapsed: float, progress: list[str], used: int,
                    title: str | None, aborted: threading.Event) -> dict | None:
        """One read-only consultation of the product team on a session at its deadline, run in the runner's check
        thread (design D3–D6). Returns the verdict, or None when there is no valid one or the session ended first."""
        what = f"{r.team} {r.handover}"
        self.log.write("limit_check_start", team=r.team, check_team=check_team, handover=r.handover,
                       session=r.session_id, elapsed_s=round(elapsed), checks_used=used)
        self.problem(f"{what}: time limit after {duration_text(elapsed)}, asking {check_team} whether it is hung")
        digest = prompts.session_digest(r, self.get_runner().clock(), progress)
        runner = self.get_check_runner()
        if aborted.is_set():
            return None
        for line in start_lines(check_team, "limit_check", r.handover, title, None):
            self.out(line)
        if self.goal:  # every session counts in a goal run; saved by the main thread after the work session
            self.goal.sessions += 1
            self.goal.checks_in_row = 0
        with self.lock.released():
            c = runner.run(check_team, prompts.limit_check_prompt(digest, self.goal.text if self.goal else None),
                           phase="limit_check", handover=r.handover, tools=CONSULT_TOOLS,
                           json_schema=prompts.LIMIT_SCHEMA, timeout_s=self.cfg.limit_check_minutes * 60,
                           **dict(zip(("end_at", "on_end_at"), self.end_watch(False))))
        ignored = aborted.is_set()
        verdict = None if ignored or c.outcome != "finished" else parse_limit_verdict(c)
        extension = (self.cfg.limit_check_minutes if verdict and verdict["verdict"] == "progressing" else None)
        self.log.write("limit_check", team=r.team, check_team=check_team, handover=r.handover, session=r.session_id,
                       check_session=c.session_id, outcome=c.outcome, verdict=verdict and verdict["verdict"],
                       reason=verdict and verdict["reason"], extension_min=extension, duration_s=c.duration_s,
                       ignored=ignored, stream=c.stream_path)
        head = f"{stamp()}  {check_team} {sym('·')} {STEP_KIND['limit_check']} {sym('→')} "
        if ignored:
            self.out(head + f"ignored, the session ended first ({duration_text(c.duration_s)})")
        elif verdict is None:
            self.out(head + f"{c.outcome} ({duration_text(c.duration_s)})")
            self.problem(f"{what}: the limit check gave no valid verdict ({c.outcome}"
                         + (f": {error_cause(c)}" if c.outcome == "error" else "") + "); ending the session")
        else:
            self.out(head + verdict["verdict"] + (f", +{extension:g} min" if extension else "")
                     + f" ({duration_text(c.duration_s)})")
            self.out(f"    {short_title(verdict['reason'], LINE_WIDTH - 4)}")
        return verdict

    # ---- idle ask (design D8)

    def product_team(self) -> str | None:
        """The team asked for work: the triage team, else the first product team."""
        return self.cfg.triage.team if self.cfg.triage else next(
            (t.id for t in self.cfg.teams if t.kind == "product"), None)

    def idle_reask_left(self) -> float | None:
        """Awake seconds until the idle ask is due by time (goal-ends-with-run D4); None when off."""
        minutes = self.cfg.idle_reask_minutes
        if minutes <= 0:
            return None
        return max(0.0, minutes * 60 - (self.awake_now() - self._idle_mark))

    def idle_due(self) -> str | None:
        """Why an idle ask is due now: `hub` (new activity since the last ask), `retry` (the last one was
        interrupted), `regular` (the last one did a regular task, fewer than IDLE_REGULAR_LIMIT in a row) or `time`
        (`idle_reask_minutes` of awake time since the last session); None when it is not due."""
        latest = self.hub_latest()
        if not latest or latest > self.state.meta.get("last_idle_ask", ""):
            return "hub"
        if self._idle_retry:
            return "retry"
        if 0 < int(self.state.meta.get("idle_regular_streak") or 0) < IDLE_REGULAR_LIMIT:
            return "regular"
        left = self.idle_reask_left()
        if left is not None and left <= 0:
            return "time"
        return None

    def idle_ask(self, cause: str | None = None) -> bool:
        """`cause`: why it is due, when the caller has checked it already (parallel loop)."""
        team = self.product_team()
        if team is None:
            return False
        cause = cause or self.idle_due()
        if cause is None:
            return False
        latest, previous = self.hub_latest(), self.state.meta.get("last_idle_ask", "")
        self._idle_retry = False
        self.state.meta["last_idle_ask"] = max(latest or now_ts(), previous)
        self.state.save()
        blocked = self.goal_blocked_items()
        self.log.write("idle_ask", team=team, cause=cause, blocked=[b["handover"] for b in blocked])
        before = self.owner_snapshot(team)  # one-owner-question-per-item D3, D5
        prompt = (prompts.idle_prompt(blocked, self.no_goal_for(team), self.wip(),
                                      self.owner_questions_text(before, idle=True)) + self.review_rule(team))
        r = self.session(team, prompt, "idle", None, json_schema=prompts.IDLE_SCHEMA)
        self.fold_owner_duplicates(team, before, "idle ask", "idle")
        if r.outcome == "interrupted":  # asked again when due (sleep-aware D6)
            self.state.meta["last_idle_ask"] = previous
            self._idle_retry = True
            self.state.save()
            return True
        verdict = parse_idle_verdict(r)
        waiting: list[str] = []
        streak = int(self.state.meta.get("idle_regular_streak") or 0)
        if verdict is not None and verdict["verdict"] == "did_regular":
            streak += 1
            self.state.meta["idle_regular_streak"] = streak
        else:
            self.state.meta.pop("idle_regular_streak", None)
        if verdict is None:
            self.log.write("idle_verdict_invalid", team=team, session=r.session_id, outcome=r.outcome,
                           structured=r.structured, result=r.result_text[-1000:])
            self.problem(f"the idle ask of {team} returned no valid verdict ({r.outcome})")
        else:
            self.log.write("idle_verdict", team=team, session=r.session_id, **verdict)
            if verdict["verdict"] == "none" and verdict["waiting_for_owner"]:
                waiting = self.idle_escalation(team, verdict)
        # the escalation handover above is hub activity too: no new idle ask until something else happens
        self.state.meta["last_idle_ask"] = max(self.hub_latest(), self.state.meta["last_idle_ask"])
        limit = verdict is not None and verdict["verdict"] == "did_regular" and streak >= IDLE_REGULAR_LIMIT
        if limit:
            self.log.write("idle_regular_limit", team=team, streak=streak)
        left = self.idle_reask_left()
        at = time.time() + left if left is not None else None
        if at is not None:
            self.state.meta["idle_reask_at"] = local_iso(at)
        else:
            self.state.meta.pop("idle_reask_at", None)
        if verdict is not None:
            if verdict["verdict"] == "did_regular" and not limit:
                nxt = "next ask now"
            else:
                nxt = "next ask on hub activity" + (f" or ~{clock(at)}" if at is not None else "")
                if limit:
                    nxt = f"{streak} regular tasks in a row; " + nxt
            if waiting:  # every owner item is already asked in an open question (one-owner-question-per-item D4)
                self.out(f"    idle: waiting: {', '.join(waiting)} - every owner item is already asked there; {nxt}")
            else:
                self.out(f"    idle: {verdict['verdict']} - {short_title(verdict['reason'], LINE_WIDTH - 60)}; {nxt}")
        self.state.save()
        return True

    def idle_escalation(self, team: str, verdict: dict) -> list[str]:
        """Escalate only the owner-waiting items that no open owner question of the team covers
        (one-owner-question-per-item D4). Returns the wait conditions (`<ID> closed`) when every item is covered
        and nothing was sent, else an empty list. When the hub cannot be read: one escalation per set of items, as
        compared with the last idle escalation (goal-ends-with-run D5)."""
        items = sorted(w["item"] for w in verdict["waiting_for_owner"])
        questions = self.open_owner_questions(team)
        if questions is None:
            if items == self.state.meta.get("idle_escalated_items"):
                self.log.write("idle_escalation_skipped", team=team, items=items)
                self.out(f"    idle: the same {len(items)} item{'s' if len(items) > 1 else ''} already wait for the "
                         "owner; no new escalation")
                return []
            uncovered, covered = verdict["waiting_for_owner"], []
        else:
            covered, uncovered = [], []
            for w in verdict["waiting_for_owner"]:
                q = owner_items.item_covering(w, questions, prefixes=self.cfg.backlog_prefixes)
                (covered if q else uncovered).append((w, q) if q else w)
        open_map = {w["item"]: q["id"] for w, q in covered}
        if not uncovered:
            ids = list(dict.fromkeys(q["id"] for _, q in covered))
            waiting = [waits_mod.Condition("handover", handover=hid, state="closed").text() for hid in ids]
            self.log.write("idle_escalation_skipped", team=team, items=items, open=open_map, waiting=waiting)
            self.state.meta["idle_escalated_items"] = items
            return waiting
        n = len(uncovered)
        sent = self.send_to_owner(team, f"{team}: {n} backlog item{'s' if n > 1 else ''} wait for the owner",
                                  prompts.idle_escalation_body(team, {**verdict, "waiting_for_owner": uncovered},
                                                               [(w["item"], q["id"]) for w, q in covered]),
                                  None, "idle: none", **({"open": open_map} if covered else {}))
        if sent:
            self.state.meta["idle_escalated_items"] = items
        return []

    # ---- one open owner question per item (one-owner-question-per-item)

    def open_owner_questions(self, team: str) -> list[dict] | None:
        """The team's open owner questions (D1): sent to the owner team, open, the owner's part not finished; each
        with `keys` and `texts` (D2). None when `ho list` fails (a problem line); a failed `ho show` keeps the
        question with the keys of its summary."""
        try:
            sent = self.hub.sent_by(team)
        except HoError as exc:
            self.problem(f"ho list --from {team} failed: {exc}")
            return None
        return self._owner_questions(sent)

    def _owner_questions(self, sent: list[dict]) -> list[dict]:
        owner, out = self.cfg.owner_team, []
        for h in sent:
            if h.get("status") != "open" or owner not in (h.get("to") or []):
                continue
            if sel.part_finished(h.get("expects"), (h.get("recipients") or {}).get(owner, "pending")):
                continue
            try:
                body = self.hub.show(h["id"]).get("body")
            except HoError:
                body = None
            keys, texts = owner_items.question_keys(h, body, prefixes=self.cfg.backlog_prefixes)
            out.append({"id": h["id"], "title": h.get("title") or "", "created": h.get("created") or "",
                        "keys": keys, "texts": texts})
        return sorted(out, key=lambda q: q["created"])

    def owner_snapshot(self, team: str) -> dict | None:
        """Before an idle ask or goal check: the IDs the team has sent and its open owner questions (D5, A3);
        None when `ho list` fails (no block in the prompt, no guard after the session)."""
        try:
            sent = self.hub.sent_by(team)
        except HoError as exc:
            self.problem(f"ho list --from {team} failed: {exc}")
            return None
        return {"ids": {h.get("id") for h in sent}, "questions": self._owner_questions(sent)}

    def owner_questions_text(self, snap: dict | None, idle: bool = False) -> str:
        if not snap:
            return ""
        return prompts.open_owner_questions_block(
            [{"id": q["id"], "title": q["title"], "created": local_time(q["created"])} for q in snap["questions"]],
            self.cfg.owner_team, idle=idle)

    def fold_owner_duplicates(self, team: str, snap: dict | None, session: str, step: str) -> None:
        """Fold every owner handover the session created that is about the same item as an open owner question of
        the snapshot: comment on the open one, then close the duplicate, both as the team (D5)."""
        if not snap or not snap["questions"]:
            return
        try:
            sent = self.hub.sent_by(team)
        except HoError as exc:
            self.problem(f"ho list --from {team} failed: {exc}")
            return
        new = [h for h in sent if h.get("id") not in snap["ids"] and self.cfg.owner_team in (h.get("to") or [])
               and h.get("status") != "closed"  # the dispatcher's own escalations and team decisions are not folded
               and not {"escalation", "team-decision"} & set(h.get("tags") or [])]
        for h in sorted(new, key=lambda h: h.get("created") or ""):
            hid = h["id"]
            try:
                body = self.hub.show(hid, team=team).get("body") or ""
            except HoError:
                body = ""
            q = owner_items.new_covering(h, body, snap["questions"], prefixes=self.cfg.backlog_prefixes)
            if q is None:
                continue
            keys = owner_items.shared(owner_items.new_handover_keys(h, body, prefixes=self.cfg.backlog_prefixes),
                                      q["keys"]) or ["same title"]
            info = dict(team=team, handover=hid, into=q["id"], keys=keys, session=session, step=step)
            text = (f"Folded from {hid} \"{h.get('title') or ''}\" (created by the {session} session; same item: "
                    f"{', '.join(keys)}):\n\n" + "\n".join("> " + line for line in (body.rstrip() or "(no body)")
                                                            .splitlines()) + "\n")
            try:
                self.hub.comment(q["id"], team, text)
            except HoError as exc:
                self.log.write("owner_duplicate_kept", **info, commented=False, error=str(exc))
                self.problem(f"owner question {hid} is about the same item as open {q['id']}, but the comment "
                             f"failed: {exc}; kept")
                continue
            try:
                self.hub.close(hid, team, f"Duplicate of {q['id']}: folded into it by the dispatcher; answer there.",
                               force=True)
            except HoError as exc:
                self.log.write("owner_duplicate_kept", **info, commented=True, error=str(exc))
                self.problem(f"owner question {hid} was folded into open {q['id']}, but closing it failed: {exc}; "
                             "kept")
                continue
            self.log.write("owner_duplicate_folded", **info)
            self.out(f"    owner question {hid} is about the same item as open {q['id']}: folded into it")

    def hub_latest(self) -> str:
        times = []
        for t in self.cfg.teams:
            times += [h.get("last_activity", "") for h in self.hub.sent_by(t.id)]
        return max(times, default="")

    # ---- handovers to a team the dispatcher does not run (unconfigured-team-escalation)

    def scan_sent(self) -> tuple[dict[str, list[dict]], set[str]]:
        """Every configured team's sent handovers, read once per loop iteration for the unconfigured-team check and
        the hold (wait-for-handover-result design H2); teams whose `ho list` failed are returned apart."""
        sent, failed = {}, set()
        for t in self.cfg.teams:
            try:
                sent[t.id] = self.hub.sent_by(t.id)
            except HoError as exc:
                self.problem(f"ho list --from {t.id} failed: {exc}")
                failed.add(t.id)
        return sent, failed

    def unconfigured_waits(self, scan=None) -> list[dict] | None:
        """Open handovers from a configured team to a hub team that is neither configured nor the owner, whose
        recipient has not finished; None when `ho list` fails, so the check is skipped this time (design U1)."""
        sent, failed = scan or self.scan_sent()
        if failed:
            return None
        configured = set(self.cfg.team_ids())
        waits = []
        for t in self.cfg.teams:
            for h in sent.get(t.id, []):
                if h.get("status") != "open":
                    continue
                for team in h.get("to") or []:
                    state = (h.get("recipients") or {}).get(team, "pending")
                    if team in configured or team == self.cfg.owner_team or sel.part_finished(h.get("expects"), state):
                        continue
                    waits.append({"handover": h["id"], "title": h.get("title") or "", "sender": t.id, "team": team,
                                  "state": state, "refs": h.get("refs") or []})
        return waits

    def waiting_item(self, w: dict) -> str | None:
        """The sender's item the waiting handover references, if it can still be escalated (design U3)."""
        return next((ref for ref in w["refs"] if (self.state.get(ref) or {}).get("team") == w["sender"]
                     and not self.state.blocked(ref)), None)

    def escalate_unconfigured(self, scan=None) -> None:
        """Escalate each new wait once; forget waits that ended (design U2–U5)."""
        waits = self.unconfigured_waits(scan)
        if waits is None:
            return
        known = self.state.meta.get("unconfigured") or {}
        current = {w["handover"] for w in waits}
        changed = [hid for hid in known if hid not in current]
        for hid in changed:
            del known[hid]
        for w in waits:
            if w["handover"] in known:  # one escalation per handover, also for a second missing recipient
                continue
            config = str(self.cfg.path)
            reason, title = prompts.unconfigured_reason(w, config), prompts.unconfigured_title(w)
            item = self.waiting_item(w)
            if item:
                last = (self.state.get(item)["sessions"] or [{}])[-1]
                body = prompts.unconfigured_body(w, config=config, item=item, session=last.get("id"),
                                                 repo=str(self.cfg.team(w["sender"]).repo))
                self.escalate(item, w["sender"], reason, session=last.get("id"), phase=last.get("phase"),
                              title=title, body=body)
                sent = (self.state.get(item).get("escalation") or {}).get("handover")
            else:
                self.problem(reason)
                body = prompts.unconfigured_body(w, config=config, item=None, session=None,
                                                 repo=str(self.cfg.team(w["sender"]).repo))
                sent = self.send_to_owner(w["sender"], title, body, w["handover"], reason)
            known[w["handover"]] = {"team": w["team"], "sender": w["sender"], "item": item, "escalation": sent,
                                    "at": now_ts()}
            self.log.write("unconfigured_team", handover=w["handover"], sender=w["sender"], team=w["team"],
                           state=w["state"], item=item, escalation=sent)
            changed.append(w["handover"])
            if sent:  # the escalation handover is no new work: no idle ask because of it (as in idle_ask)
                try:
                    self.state.meta["last_idle_ask"] = max(self.hub_latest(), self.state.meta.get("last_idle_ask", ""))
                except HoError as exc:
                    self.problem(f"ho list failed: {exc}")
        if known:
            self.state.meta["unconfigured"] = known
        else:
            self.state.meta.pop("unconfigured", None)
        if changed:
            self.state.save()

    # ---- waiting for a handover's result (wait-for-handover-result)

    def holds(self, scan) -> dict[str, list[dict]]:
        """Items held now: from the scan, and for a team whose `ho list` failed, the holds stored in its records,
        so a failing call neither releases nor creates a hold (design H2, H3)."""
        sent, failed = scan
        links = self.state.escalation_links()
        held = sel.held_items(sent, self.state.records, links)
        self._fetched = inboxes, shows = self.fetch()  # delegated work named on the item (delegated-work-holds-item D4)
        listed = {i["id"] for tid, inbox in inboxes.items() if tid not in failed
                  for i in inbox.get("action_required", [])}
        for hid, waits in sel.delegated_items({t: s for t, s in sent.items() if t not in failed},
                                              inboxes, shows, self.state.records, links).items():
            held.setdefault(hid, []).extend(waits)
        for hid, rec in self.state.records.items():
            if rec.get("team") in failed and rec.get("waiting_for"):
                held[hid] = rec["waiting_for"]
            elif hid in listed and hid not in shows:  # its `ho show` failed: keep the stored delegated waits
                kept = [w for w in rec.get("waiting_for") or [] if w.get("via") == "delegated"]
                if kept:
                    held[hid] = [w for w in held.get(hid, []) if w.get("via") != "delegated"] + kept
        return held

    def update_holds(self, scan) -> dict[str, list[dict]]:
        """Keep `waiting_for` in the records; one console line when a hold starts or ends (design H5)."""
        self._sent_scan = scan[0]  # the product team's handovers of a goal run (paused-work D2)
        held, changed = self.holds(scan), False
        for hid, waits in held.items():  # a delegated wait may be on an item without a session yet
            if hid not in self.state.records and any(w.get("via") == "delegated" for w in waits):
                self.state.ensure(hid, self.delegating_team(hid))
        for hid, rec in self.state.records.items():
            old = rec.get("waiting_for") or []
            new = [{k: w[k] for k in ("handover", "team", "state", "via") if k in w} for w in held.get(hid, [])]
            if new == old:
                continue
            changed, team = True, rec.get("team")
            if new:
                rec["waiting_for"] = new
                self.log.write("waiting_for_handover", handover=hid, team=team, waits=new)
                if not old:
                    self.out(f"{stamp()}  {hid} ({team}) waits for {waits_text(new)}; "
                             f"not selected until {'it is' if len(new) == 1 else 'they are'} finished")
            else:
                del rec["waiting_for"]
                ended = list(dict.fromkeys(w["handover"] for w in old))
                self.log.write("wait_ended", handover=hid, team=team, handovers=ended)
                self.out(f"{stamp()}  {hid} ({team}): {', '.join(ended)} finished; selectable again")
        if changed:
            self.state.save()
        return held

    # ---- a wait the session reported (session-wait-holds-item)

    def wait_context(self, shows: dict | None = None) -> waits_mod.Context:
        """What a condition is decided from: `ho show` (from `shows` when there), the local time, the goal check."""
        def show(hid: str) -> dict:
            return (shows or {}).get(hid) or self.hub.show(hid)
        return waits_mod.Context(show=show, now=local_now(),
                                 goal_check_ended=self.goal.check_ended if self.goal else None)

    def read_wait(self, team: str, hid: str, phase: str, r: SessionResult) -> dict | None:
        """The session's `WAITING:` line (D3): a valid wait that does not hold yet, to store; None otherwise. An
        invalid one is reported once and does not hold (A5); a `BLOCKED: owner` line wins."""
        line = waits_mod.parse_wait_line(r.result_text)
        if line is None:
            return None
        if prompts.parse_blocked(r.result_text) or prompts.parse_blocked(r.assistant_text):
            self.log.write("wait_ignored", team=team, handover=hid, session=r.session_id, line=line,
                           reason="BLOCKED: owner line in the same message")
            return None
        cond = waits_mod.parse(line)
        reason = cond.reason if isinstance(cond, waits_mod.Invalid) else None
        if reason is None and cond.kind == "handover" and cond.handover == hid:
            reason = "names the item itself"
        if reason is None and cond.kind == "goal_check" and self.goal is None:
            reason = "goal check outside a goal run"
        state = "unmet"
        if reason is None and cond.kind in ("handover", "time"):
            try:
                state, _ = waits_mod.evaluate(cond, self.wait_context(), now_ts())
            except HoNotFound:
                reason = "unknown handover"
            except HoError as exc:  # kept and decided at the next check (H2)
                self.problem(f"ho show {cond.handover} failed: {exc}")
        if reason:
            self.log.write("invalid_wait", team=team, handover=hid, session=r.session_id, line=line, reason=reason)
            self.problem(f'{hid} ({team}): invalid wait "{line}": {reason}; not held')
            return None
        if state == "met":  # already true: not held, the session counts as usual
            self.log.write("wait_already_met", team=team, handover=hid, session=r.session_id,
                           condition=cond.text())
            return None
        return {"condition": cond.text(), "since": now_ts(), "team": team, "phase": phase}

    def condition_waits(self, inboxes: dict[str, dict], shows: dict[str, dict], dry: bool = False) -> dict[str, str]:
        """Decide the stored waits (D4, D5): handover ID -> the team still held. Lifted when the condition holds or
        the item's sender returned it after the wait began, dropped when the item is closed or in no team's lists,
        escalated when it went wrong. A failing hub call keeps the wait. `dry` (dry-run, plan): nothing changes."""
        held: dict[str, str] = {}
        self._condition_waits = []
        listed = {i["id"] for inbox in inboxes.values() for group in ("action_required", "to_review")
                  for i in inbox.get(group, [])}
        ctx = self.wait_context(shows)
        changed = False
        for hid, rec in list(self.state.records.items()):
            w = rec.get("wait")
            if not isinstance(w, dict) or self.state.blocked(hid):
                continue
            team, text, since = w.get("team"), w.get("condition") or "", w.get("since") or ""
            show = shows.get(hid)
            cond = waits_mod.parse(text)
            mine = next((i for i in (inboxes.get(team) or {}).get("action_required", []) if i["id"] == hid), None)
            if hid not in listed or (show and sel.is_closed(show)) or not isinstance(cond, waits_mod.Condition):
                outcome, detail = "dropped", "closed" if show and sel.is_closed(show) else "not listed"
            elif mine and mine.get("my_state") == "returned" and show and (sel.latest_return(show, team) or "") > since:
                outcome, detail = "returned", f"returned by {show.get('from') or mine.get('from') or 'its sender'}"
            else:
                try:
                    outcome, detail = waits_mod.evaluate(cond, ctx, since)
                except HoNotFound:
                    outcome, detail = "wrong", "the hub no longer knows it"
                except HoError as exc:
                    self.problem(f"ho show {cond.handover} failed: {exc}")
                    outcome, detail = "unmet", ""
            if outcome == "unmet" or (dry and outcome == "wrong"):  # a dry run shows it held, escalates nothing
                held[hid] = team
                self._condition_waits.append({"handover": hid, **w})
                continue
            if dry:
                continue
            changed = True
            del rec["wait"]
            if outcome == "dropped":
                self.log.write("wait_dropped", handover=hid, team=team, condition=text, reason=detail)
            elif outcome == "wrong":
                self.log.write("wait_went_wrong", handover=hid, team=team, condition=text, detail=detail)
                self.problem(f"{hid} ({team}): wait went wrong: {text}: {detail}; escalated")
                self.escalate(hid, team, f"wait went wrong: {text}: {detail}", phase=w.get("phase"))
            else:
                self.log.write("wait_lifted", handover=hid, team=team, condition=text,
                               **({"reason": "returned"} if outcome == "returned" else {}))
                self.out(f"{stamp()}  {hid} ({team}): "
                         + (f"{detail}; selectable again" if outcome == "returned"
                            else f"{text} holds; selectable again"))
        if changed:
            self.state.save()
        return held

    def delegating_team(self, hid: str, inboxes: dict | None = None) -> str | None:
        """The team in whose inbox the item is to act (from the inboxes `holds` read)."""
        inboxes = (self._fetched or ({}, {}))[0] if inboxes is None else inboxes
        return next((tid for tid, inbox in inboxes.items()
                     if any(i["id"] == hid for i in inbox.get("action_required", []))), None)

    def item_team(self, hid: str) -> str | None:
        """An item's team for the read-only views: its record's team, else from the last fetch of this call the team
        in whose inbox it is to act, else its first recipient that is a configured team; None if none is known.
        No hub call, no record created (read-only-views-item-without-record D1)."""
        team = (self.state.get(hid) or {}).get("team")
        if team:
            return team
        inboxes, shows = self._fetched or self._seen or ({}, {})
        team = self.delegating_team(hid, inboxes)
        if team:
            return team
        configured = set(self.cfg.team_ids())
        to = (shows.get(hid) or {}).get("to")
        return next((t for t in to if t in configured), None) if isinstance(to, list) else None

    # ---- a worker waits for its sender's decision (worker-decision-request-gives-sender-turn)

    def update_sender_holds(self, waits: dict[str, list[dict]], inboxes: dict[str, dict],
                            shows: dict[str, dict]) -> None:
        """Keep `waiting_for_sender` in the records; one console line and run-log event when a hold starts or ends
        (decision-request D5, D6). Selection reads the events itself; this is only for the console, the log,
        dry-run and status. An item whose `ho show` failed, or that is escalated or stalled, keeps its old value."""
        listed = {i["id"] for inbox in inboxes.values() for i in inbox.get("action_required", [])}
        changed = False
        for hid, asked in waits.items():
            new = {"team": asked[0]["sender"], "since": min(w["since"] for w in asked),
                   "askers": [w["team"] for w in asked]}
            rec = self.state.ensure(hid, asked[0]["team"])
            old = rec.get("waiting_for_sender")
            if old == new:
                continue
            changed = True
            rec["waiting_for_sender"] = new
            if old:
                continue
            who, sender = ", ".join(new["askers"]), new["team"]
            configured = asked[0]["configured"]
            self.log.write("waiting_for_sender", handover=hid, team=who, sender=sender, since=new["since"],
                           configured=configured)
            self.out(f"{stamp()}  {hid} ({who}) waits for the sender's decision ({sender}); "
                     + (f"not selected until {sender} answers" if configured
                        else f"{sender} is not run by this dispatcher"))
        for hid, rec in self.state.records.items():
            old = rec.get("waiting_for_sender")
            if not old or hid in waits or self.state.blocked(hid) or (hid in listed and hid not in shows):
                continue
            changed = True
            del rec["waiting_for_sender"]
            answer = next((e for e in (shows.get(hid) or {}).get("events", [])
                           if e.get("team") == old["team"] and e.get("action") != "seen"
                           and e.get("at", "") > old.get("since", "")), None)
            who = ", ".join(old.get("askers") or [rec.get("team")])
            self.log.write("sender_answered", handover=hid, team=who, sender=old["team"],
                           action=answer.get("action") if answer else None)
            self.out(f"{stamp()}  {hid} ({who}): {old['team']} answered; selectable again")
        if changed:
            self.state.save()

    # ---- goal run (goal-run)

    def start_goal(self, goal: GoalRun) -> None:
        info = self.previous_goal(goal)
        self.carry_verdict(goal, info)
        carried = self.carry_guidance(goal, info)
        goal.opening = True  # every goal run opens with a goal check (goal-ordering-holds-and-lifts D1)
        self.goal = goal
        self.log.write("goal_start", path=str(goal.path), goal=goal.text, hash=goal.hash,
                       max_sessions=goal.max_sessions, max_hours=goal.max_hours, budget=self.budget,
                       until=local_iso(self.until), until_strict=self.until_strict,
                       keep_awake=self.keep_awake.text)
        self.out(f"Goal run: {goal.path} ({goal_limits_text(goal.max_sessions, goal.max_hours)})")
        if carried:
            self.log.write("goal_guidance_carried", path=str(goal.path), recovered=carried,
                           added_chars=len(goal.text) - len(goal.given_text))
            self.out("    the goal changed since the product team last saw it; the first session is a goal check")
        self.goal_save()

    def previous_goal(self, goal: GoalRun) -> dict | None:
        """goal.json of the previous goal run when it used the same goal file, None otherwise."""
        try:
            info = json.loads((self.cfg.run_dir / "goal.json").read_text(encoding="utf-8"))
            same = Path(info["path"]).resolve() == goal.path.resolve()
        except (OSError, ValueError, KeyError, TypeError):
            return None
        return info if same else None

    @staticmethod
    def carry_verdict(goal: GoalRun, info: dict | None) -> None:
        """Keep the last goal-check verdict of an earlier run on the same goal file, so a short run still reports
        what is done and left (marked as earlier in the report)."""
        if info and isinstance(info.get("last_verdict"), dict):
            goal.last_verdict, goal.verdict_carried = info["last_verdict"], True
            goal.verdict_at = info.get("last_verdict_at")
            for key in ("product_paused", "product_goal_work"):  # older files: none (paused-work Migration)
                if isinstance(info.get(key), list):
                    setattr(goal, key, [x for x in info[key] if isinstance(x, str)])
        if info and isinstance(info.get("pauses"), list):  # since and state of the pauses (goal-ordering D4)
            goal.pauses = [e for e in info["pauses"] if isinstance(e, dict) and isinstance(e.get("key"), str)]

    @staticmethod
    def carry_guidance(goal: GoalRun, info: dict | None) -> str | None:
        """Guidance the product team has not received in an earlier run on the same goal file makes the first
        session a goal check (carry-goal-guidance C3). Returns how the seen text was found when it differs:
        `stored`, `hash` (an older goal.json: cut trailing notes until the stored hash matches) or `unknown`."""
        found = Dispatcher.unseen_guidance(goal, info)
        if found is None:
            return None
        goal.given_text, goal.pending = found[0], True
        return found[1]

    @staticmethod
    def unseen_guidance(goal: GoalRun, info: dict | None) -> tuple[str, str] | None:
        """(text the product team saw, how it was found) when the goal file has guidance it has not received;
        changes nothing (used by `plan`, predict-next-steps D5)."""
        if not info:
            return None
        given = info.get("given_text")
        if isinstance(given, str):
            how = "stored"
        else:
            pending, stored = bool(info.get("guidance_pending")), info.get("hash")
            if not pending and stored == goal.hash:
                return None
            given, how, cut = "", "unknown", goal.text
            while not pending and (i := cut.rfind("\n\n## Note ")) >= 0:
                cut = cut[:i]
                if hashlib.sha256(cut.encode("utf-8")).hexdigest() == stored:
                    given, how = cut, "hash"
                    break
        return None if given == goal.text else (given, how)

    def goal_save(self) -> None:
        write_json_atomic(self.cfg.run_dir / "goal.json", self.goal.to_json())
        self._saved_pauses = json.loads(json.dumps(self.goal.pauses))  # goal_skips saves when they change

    def goal_for(self, team: str) -> str | None:
        """The goal text for a product-team prompt during a goal run, None otherwise (design G5)."""
        if self.goal is None or team != self.product_team():
            return None
        if self.goal.given_text != self.goal.text:  # saved now: a cut session still counts as received (C2)
            self.goal.given_text = self.goal.text
            self.goal_save()
        return self.goal.text

    # ---- a goal binds only its run (goal-ends-with-run D1, D2)

    def no_goal_for(self, team: str) -> str | None:
        """The no-goal block for a product-team prompt of a run without a goal, None otherwise (D1); while an ended
        goal run has not had its cleanup request, the block also carries it (D2), and the session that runs this
        prompt is noted, so its end can count the request as given."""
        if self.goal is not None or team != self.product_team():
            return None
        ended = self.ended_goal()
        self._cleanup_pending = None
        if ended is None or ended["key"] == self.state.meta.get("goal_cleanup_done"):
            return prompts.NO_GOAL_NOTICE
        self._cleanup_pending = ended["key"]
        return (prompts.NO_GOAL_NOTICE + "\n\n"
                + prompts.ended_goal_notice(ended["path"], ended["status"], ended["ended"]))

    def ended_goal(self) -> dict | None:
        """The goal run recorded in goal.json (path, status, local end time, key = path + start); None when there is
        none. In a run without a goal it has ended; one still `running` ended without its report (D2)."""
        try:
            info = json.loads((self.cfg.run_dir / "goal.json").read_text(encoding="utf-8"))
            path, started = str(info["path"]), str(info["started"])
        except (OSError, ValueError, KeyError, TypeError):
            return None
        status = info.get("status") if isinstance(info.get("status"), str) else "running"
        ended = info.get("ended") if isinstance(info.get("ended"), str) else None
        result = info.get("result") if isinstance(info.get("result"), dict) else {}
        if ended is None and status != "running" and isinstance(result.get("duration_s"), (int, float)):
            try:  # an older goal.json: start + awake duration + slept time
                ended = local_iso(iso_ts(started) + result["duration_s"] + (result.get("slept_s") or 0))
            except ValueError:
                ended = None
        return {"path": path, "started": started, "status": status, "ended": None if status == "running" else ended,
                "key": f"{path}|{started}"}

    def ended_goal_given(self, team: str, r: SessionResult) -> None:
        """A product session that carried the cleanup request ended: it counts unless it was cut off (D2)."""
        key, self._cleanup_pending = self._cleanup_pending, None
        counted = r.outcome not in ("interrupted", "usage_limit")
        self.log.write("ended_goal_notice", team=team, key=key, session=r.session_id, outcome=r.outcome,
                       counted=counted)
        if counted:
            self.state.meta["goal_cleanup_done"] = key
            self.state.save()

    def goal_first(self) -> bool:
        """The next step is a goal check before anything else: the run's opening check (goal-ordering D1), carried or
        changed guidance (design G6), a pause gone wrong (goal-ordering D6)."""
        g = self.goal
        return bool(g.opening or g.pending or g.wrong_pending)

    def goal_check_running(self) -> bool:
        return any(w.kind == "goal" for w in self.workers)

    def goal_refresh(self) -> None:
        """Re-read the goal file between sessions; a change makes the next session a goal check (design G6)."""
        g = self.goal
        text = read_goal(g.path)
        if text is None:
            if not g.unreadable:
                g.unreadable = True
                self.log.write("goal_unreadable", path=str(g.path))
                self.problem(f"the goal file {g.path} is unreadable or empty; keeping the last good text")
            return
        g.unreadable = False
        if text == g.text:
            return
        size = len(text) - len(g.text)
        g.text = text
        g.pending = text != g.given_text
        self.log.write("goal_updated", path=str(g.path), hash=g.hash, diff_chars=size)
        self.out(f"{stamp()}  the goal file changed ({size:+d} characters)"
                 + ("; the next session is a goal check" if g.pending else ""))
        self.goal_save()

    def goal_limit(self) -> str | None:
        """A reached safety limit, checked between sessions; usage waits count toward the duration, sleeps of the
        computer do not (design G7, sleep-aware D7)."""
        g = self.goal
        if g.max_sessions is not None and g.sessions >= g.max_sessions:
            return f"the maximum of {g.max_sessions} sessions is reached"
        if g.max_hours is not None and g.awake_s() >= g.max_hours * 3600:
            return f"the maximum duration of {g.max_hours:g} h is reached"
        return None

    def goal_pauses_text(self) -> str:
        """The goal-check prompt's block on paused work and goal work (paused-work D7, goal-ordering D7)."""
        skips, work = self.goal_skips()
        paused = {i: src for i, (reason, src) in skips.items() if reason.startswith(sel.PAUSED_REASON)}
        held = [i for i, (reason, _) in skips.items() if reason == sel.WRAPPED_REASON]
        return prompts.paused_block(paused, sorted(work), held, pauses=self.goal.pauses,
                                    wrong=self.goal.wrong_pending)

    def goal_check(self, cause: str | None = None) -> tuple[str, str] | None:
        """One product session instead of the idle ask (design G3, G4). Returns (end status, reason) or None.
        cause `goal_work_done`: chosen because goal work is done, before other work (paused-work D5); `opening`: the
        run's first goal check, `pause_wrong`: a pause condition went wrong (goal-ordering-holds-and-lifts D1, D6)."""
        g, team = self.goal, self.product_team()
        opening = g.opening
        cause = "opening" if opening else ("pause_wrong" if g.wrong_pending else cause)
        if not self._parallel:  # the prompt shows the pauses as they are now (in parallel: the loop's own update)
            self.goal_pauses_update()
        notice = prompts.guidance_notice(g.given_text, g.text) if g.pending else ""
        g.pending = False
        before = self.hub_latest()
        self.log.write("goal_check", team=team, guidance_changed=bool(notice), **({"cause": cause} if cause else {}))
        if notice:
            self.out("    the owner's guidance changed: goal check first")
        if cause == "goal_work_done":
            self.out("    goal work done: goal check before other work")
        if cause == "opening":
            self.out("    opening goal check: the order of work is set before work starts")
        if cause == "pause_wrong":
            self.out("    a pause condition went wrong: goal check before other work")
        wrong = list(g.wrong_pending)
        checked, g.checked_at = g.checked_at, now_ts()
        reviews = prompts.goal_reviews_block(self.goal_open_reviews())  # early-close D6
        snap = self.owner_snapshot(team)  # one-owner-question-per-item D3, D5
        r = self.session(team, prompts.goal_check_prompt(self.goal_for(team), notice, self.wip(),
                                                         workflow.finished_words(self.cfg.profiles_in_use()),
                                                         self.goal_pauses_text(), opening=opening,
                                                         reviews=reviews,
                                                         owner_questions=self.owner_questions_text(snap))
                         + self.review_rule(team),
                         "goal", None,
                         json_schema=prompts.GOAL_SCHEMA)
        self.fold_owner_duplicates(team, snap, "goal check", "goal")
        if r.outcome in ("usage_limit", "interrupted"):  # no verdict to judge: the check runs again
            g.checked_at = checked
            return None
        g.check_ended = now_ts()  # lifts the `goal check` waits (session-wait-holds-item D2)
        g.opening = False
        g.wrong_pending = [k for k in g.wrong_pending if k not in wrong]  # once per pause (D6)
        verdict = parse_goal_verdict(r)
        if verdict is None:
            self.log.write("goal_verdict_invalid", team=team, session=r.session_id, outcome=r.outcome,
                           structured=r.structured, result=r.result_text[-1000:])
            self.problem(f"the goal check of {team} returned no valid verdict ({r.outcome})")
        else:
            g.last_verdict, g.verdict_at, g.verdict_carried = verdict, now_ts(), False
            if "paused" in verdict:  # the latest valid verdict replaces product's lists (paused-work D1)
                g.product_paused = list(dict.fromkeys(verdict["paused"]))
                g.pauses = [e for e in g.pauses if e.get("source") != "goal check"]  # they start anew (D4)
            if "goal_work" in verdict:
                g.product_goal_work = list(dict.fromkeys(verdict["goal_work"]))
            self.goal_skips()  # goal.json shows the new lists
            self.log.write("goal_verdict", team=team, session=r.session_id, **verdict)
            self.out(f"    goal: {verdict['status']} - {verdict['reason']}")
            if verdict["status"] == "complete" and (opens := self.goal_open_reviews()):  # D6: not while reviewed
                g.last_verdict = verdict = {**verdict, "status": "continue"}
                self.log.write("goal_complete_refused", team=team, reviews=opens)
                self.out("    goal: complete not accepted - open review: " + "; ".join(
                    f"{o['task']} ({o['reviewer']}, {o['request']})" for o in opens))
            if verdict["status"] in ("complete", "blocked"):
                return verdict["status"], verdict["reason"]
        after = self.hub_latest()
        moved = verdict is not None and after > before
        if not self.wip():  # a check next to running work is not counted (goal-run-no-default-cap D5)
            g.checks_in_row += 1
        else:  # it ran next to work: not asked again for this hub state; waiting is no stall (D3)
            self._goal_wait_hub = after
            if verdict is not None and not moved:
                self.goal_save()
                return None
        if not opening:  # the opening check runs before any work could move the hub (goal-ordering D1)
            g.empty_continues = 0 if moved else g.empty_continues + 1
        self.goal_save()
        if g.empty_continues >= GOAL_STALL_LIMIT:
            return "stalled", f"{g.empty_continues} goal checks in a row brought no new handover or hub activity"
        if g.checks_in_row >= GOAL_IDLE_CHECKS_LIMIT:
            return "stalled", f"{g.checks_in_row} goal checks in a row ran with no other session between them"
        return None

    def end_goal(self, status: str, reason: str) -> int:
        """`goal_result` log record, Markdown report in the run directory, console report (design G7)."""
        g = self.goal
        v = g.last_verdict or {}
        g.status, g.ended = status, local_iso(time.time())  # `ended`: for the next run without a goal (D2)
        g.result = {"status": status, "reason": reason, "done": v.get("done", []), "left": v.get("left", []),
                    "escalated": self.goal_blocked_items(), "unescalated_denials": g.unescalated_denials,
                    "handovers": self.goal_handovers(),
                    "paused": [{"handover": hid, **{k: v for k, v in info.items() if k != "pause"}}
                               for hid, info in g.skipped.items()],
                    "lifted": [{"target": e["target"], "until": e["until"], "source": e["source"],
                                "at": stamp(iso_ts(e["lifted"])) if e.get("lifted") else "?"}
                               for e in g.pauses if e.get("state") == "lifted"],
                    "sessions": g.sessions, "duration_s": round(g.awake_s()), "slept_s": round(g.slept_s)}
        self.log.write("goal_result", **g.result)
        self.goal_save()
        report = goal_report(g, self.product_team())
        path = self.cfg.run_dir / f"goal-report-{dt.datetime.now():%Y%m%d-%H%M%S}.md"
        path.write_text(report, encoding="utf-8")
        self.out("\n" + report)
        self.out(f"Report saved: {path}")
        return GOAL_EXIT[status]

    def goal_blocked_items(self) -> list[dict]:
        out = []
        for hid, rec in self.state.records.items():
            if self.state.blocked(hid):
                out.append({"handover": hid, "team": rec["team"], "reason": rec.get("reason"),
                            "kind": "stalled" if rec["flags"].get("stalled") else "escalated",
                            "session": rec["sessions"][-1]["id"] if rec["sessions"] else None,
                            "repo": str(self.cfg.team(rec["team"]).repo) if rec["team"] in self.cfg.team_ids() else None})
        return out

    def goal_handovers(self) -> list[dict]:
        """Handovers the product team sent during the run."""
        try:
            sent = self.hub.sent_by(self.product_team())
        except HoError:
            return []
        return [{"id": h.get("id"), "title": h.get("title"), "status": h.get("status")}
                for h in sent if h.get("created", "") >= self.goal.started_ts]

    # ---- usage guard (usage-limit-guard)

    def usage_watch(self, team: str, handover: str | None):
        """Runner callback: announce once per session per window when a reading reaches the threshold (design D6)."""
        crossed, shared = set(), {}

        def on_usage(window: str, utilization: float, resets_at: float | None) -> None:
            with self.lock:  # from the stream thread (parallel-sessions D9)
                reading(window, utilization, resets_at)

        def reading(window: str, utilization: float, resets_at: float | None) -> None:
            if self.machine is not None and shared.get(window) != (utilization, resets_at):  # machine-wide D3
                shared[window] = (utilization, resets_at)
                self.machine.merge_usage({window: {"utilization": utilization, "resets_at": resets_at,
                                                   "status": None}})
            budget = self.budget.get(window)
            if window in crossed or percent(utilization) < (budget or self.cfg.usage_pause_percent):
                return
            crossed.add(window)
            self.log.write("usage_threshold", team=team, handover=handover, window=window, utilization=utilization,
                           resets_at=resets_at, budget=budget)
            if budget:
                self.problem(f"usage: {window} {percent_text(utilization)} - run budget reached - "
                             f"the run ends after this session (budget {budget}%)")
                return
            self.problem(f"usage: {window} {percent_text(utilization)} - no new step after this session"
                     + (f" (resets {clock(resets_at)})" if resets_at else ""))
        return on_usage

    def record_usage(self, r: SessionResult) -> None:
        """Merge the session's reading into the stored one, per window (design D2)."""
        if not r.usage:
            return
        usage = self.state.meta.setdefault("usage", {})
        seen = now_ts()
        for window, reading in r.usage.items():
            usage[window] = {**reading, "seen": seen}
        self.state.save()
        if self.machine is not None:  # with its status, which the stream callback does not carry (machine-wide D3)
            self.machine.merge_usage(r.usage)

    def effective_usage(self) -> dict:
        """Per window the newest reading of this instance's own record and the machine-wide one (machine-wide D3)."""
        own = self.state.meta.get("usage") or {}
        if self.machine is None:
            return own
        shared = (self.machine.read_usage() or {}).get("windows")
        if not isinstance(shared, dict) or not shared:
            return own
        out = {}
        for window in dict.fromkeys([*own, *shared]):
            mine, other = own.get(window), shared.get(window)
            if not isinstance(other, dict):
                out[window] = mine
                continue
            theirs = {"utilization": other.get("utilization"), "resets_at": other.get("resets_at"),
                      "status": other.get("status"), "seen_ts": other.get("seen_ts")}
            try:
                mine_at = iso_ts(mine["seen"]) if isinstance(mine, dict) else None
            except (KeyError, TypeError, ValueError):
                mine_at = None
            out[window] = mine if mine_at is not None and mine_at >= (other.get("seen_ts") or 0) else theirs
        return out

    def usage_hold(self) -> None:
        """Hold new steps while a window that has not reset is at or above the threshold (design D3, D5), and while
        another pipeline's usage-limit hold lasts (machine-wide D3). A stored threshold wait that the current run's
        thresholds no longer reach is dropped first (threshold-wait-follows-run-budget D1)."""
        self.drop_stale_threshold_wait()
        held = held_windows(self.effective_usage(), self.cfg.usage_pause_percent, time.time(), set(self.budget))
        if held:
            window, w = max(held, key=lambda x: x[1]["resets_at"])
            self.wait_for_reset(window, w, "threshold")
        self.shared_hold()

    def drop_stale_threshold_wait(self) -> None:
        """Drop a stored threshold wait whose window no longer holds with this run's thresholds (D2, D3)."""
        meta = self.state.meta
        wait = stale_threshold_wait(meta, self.effective_usage(), self.cfg.usage_pause_percent, self.budget,
                                    time.time())
        if wait is None:
            return
        window = wait["window"]
        budgeted = window in self.budget
        threshold = self.budget[window] if budgeted else self.cfg.usage_pause_percent
        live = dict(live_windows(self.effective_usage(), time.time()))
        utilization = live[window].get("utilization") if window in live else None
        meta.pop("backoff_until", None)
        meta.pop("usage_wait", None)
        self._usage_announced = None
        self.log.write("usage_wait_dropped", window=window, utilization=utilization, threshold=threshold,
                       budget=budgeted, until=wait.get("until"))
        source = "run budget" if budgeted else "usage_pause_percent"
        now_text = (f"{percent_text(utilization)} used is below {threshold}% ({source})" if window in live
                    else f"has reset or has no current reading (threshold {threshold}%, {source})")
        self.out(f"{stamp()}  Usage: {window} {now_text}; the stored usage wait no longer applies, resuming.")
        self.state.save()

    def shared_hold(self) -> None:
        """Wait out another pipeline's usage-limit hold, without doubling this instance's own back-off."""
        if self.machine is None:
            return
        hold = (self.machine.read_usage() or {}).get("hold")
        if not isinstance(hold, dict) or hold.get("by") == self.machine.id:
            return
        until, now, meta = hold.get("until"), time.time(), self.state.meta
        if not isinstance(until, (int, float)) or until <= now or until <= meta.get("backoff_until", 0):
            return
        window = hold.get("window")
        minutes = max(0, math.ceil((until - now) / 60))
        meta["backoff_until"] = until
        meta["usage_wait"] = {"until": until, "window": window, "utilization": None, "cause": "other_pipeline"}
        self.log.write("usage_wait", window=window, until=until, minutes=minutes, cause="other_pipeline")
        self.state.save()
        if self._usage_announced != (window, until):
            self._usage_announced = (window, until)
            self._usage_note = now
            if window:
                self.problem(f"Usage limit hit: {window} resets {clock(until - USAGE_MARGIN_S)} (local), waiting "
                             f"{minutes} min (hit in another pipeline).")
            else:
                self.problem(f"Usage limit reached; no new session for {minutes} min (hit in another pipeline).")

    def share_hold(self, until: float, window: str | None) -> None:
        """Write this instance's usage-limit wait as the machine-wide hold (machine-wide D3)."""
        if self.machine is not None:
            self.machine.write_hold(until, window)

    def start_budget(self) -> None:
        """Console lines and log records for the run's usage budget, with a warning above the threshold (design D5)."""
        if not self.budget:
            return
        threshold = self.cfg.usage_pause_percent
        live = dict(live_windows(self.effective_usage(), time.time()))
        self.log.write("usage_budget", budget=self.budget, threshold=threshold)
        for window, budget in self.budget.items():
            now = percent_text(live[window].get("utilization")) if window in live else "no current reading"
            self.out(f"Usage budget for this run: {window} up to {budget}% (now {now})")
            if budget > threshold:
                self.log.write("usage_budget_warning", window=window, budget=budget, threshold=threshold)
                self.problem(f"warning: {window} budget {budget}% is above the global usage_pause_percent {threshold}%; "
                             "this run may use the window past it")

    def budget_end(self) -> int | None:
        """End the run when a budgeted window reached its budget (design D4); None to go on."""
        found = budget_reached(self.effective_usage(), self.budget, time.time()) if self.budget else None
        if not found:
            return None
        window, w = found
        budget = self.budget[window]
        self.log.write("usage_budget_reached", window=window, utilization=w.get("utilization"), budget=budget,
                       status=w.get("status"))
        reason = f"usage budget reached: {window} {percent_text(w.get('utilization'))} (budget {budget}%)"
        self.out(f"{stamp()}  U{reason[1:]}; ending the run.")
        return self.end_goal("limit", reason) if self.goal else 0

    # ---- end time (run-until-time)

    def start_until(self) -> None:
        """Console line and log record for the run's end time (design D5)."""
        if self.until is None:
            return
        self.log.write("run_until", until=local_iso(self.until), strict=self.until_strict)
        self.out(f"Run ends at {until_text(self.until)} {self.until_mode()}")

    def until_mode(self) -> str:
        """`(strict: running sessions wrap up at 12:00, stopped by 12:15)`, `(strict: running sessions stop at
        12:00)` without a grace period, or `(running sessions finish first)` (strict-end-time D7). A "stopped by"
        moment on another calendar day than the end time names its day relative to now, `00:14 tomorrow` or
        `00:14 on 2026-11-20` (strict-suffix-day-across-midnight D1, D2)."""
        at = dt.datetime.fromtimestamp(self.until)
        if not self.until_strict:
            return "(running sessions finish first)"
        if self.end_grace_s() <= 0:
            return f"(strict: running sessions stop at {at:%H:%M})"
        by_ts = self.until + self.end_grace_s()
        by = dt.datetime.fromtimestamp(by_ts)
        by_text = day_clock(by_ts, time.time()) if by.date() != at.date() else f"{by:%H:%M}"
        return f"(strict: running sessions wrap up at {at:%H:%M}, stopped by {by_text})"

    def until_end(self) -> int | None:
        """End the run once its wall-clock end time is reached, sleep counted (design D2, D3); None to go on."""
        if self.until is None or time.time() < self.until:
            return None
        at = dt.datetime.fromtimestamp(self.until)
        self.log.write("run_until_reached", until=local_iso(self.until))
        self.out(f"{stamp()}  End time {at:%H:%M} reached; ending the run.")
        return self.end_goal("limit", f"end time {at:%Y-%m-%d %H:%M} reached") if self.goal else 0

    # ---- keeping the computer awake (keep-computer-awake)

    def start_keep_awake(self) -> None:
        """Console line and log record for the setting, then the keeper thread; nothing for `off` (design D7)."""
        s = self.keep_awake
        if s.mode == "off" or (s.default and os.name != "nt"):  # the default warns about nothing (keep-awake-by-default D5)
            return
        moment = s.until or s.given
        self.log.write("keep_awake_setting", mode=s.mode, text=s.text,
                       until=moment.isoformat(timespec="minutes") if moment else None,
                       start=f"{s.start:%H:%M}" if s.start else None, end=f"{s.end:%H:%M}" if s.end else None)
        if os.name != "nt":
            self.problem("keeping the computer awake is not available on this system")
            return
        self.out(f"Keep awake: {keep_awake_text(s, until=self.until)}")
        self.keeper = Keeper(s)
        self.keeper.start()

    def stop_keep_awake(self) -> None:
        if self.keeper is not None:
            self.keeper.stop()
            self.keeper = None

    def keep_awake_changes(self) -> None:
        """Print and log what the keeper thread changed, each with its own time (design D6)."""
        if self.keeper is None:
            return
        while not self.keeper.changes.empty():
            at, on = self.keeper.changes.get()
            self.log.write("keep_awake", on=on, at=local_iso(at))
            self.out(f"{stamp(at)}  " + ("Keep awake started." if on else "Keep awake ended; the computer may sleep."))

    def nap(self, seconds: float) -> None:
        """A wait without a session that never runs past the end time (design D4)."""
        if self.until is not None:
            seconds = max(0.0, min(seconds, self.until - time.time()))
        end = time.time() + seconds
        while (left := end - time.time()) > 0:  # a wrap-up request ends the wait (owner-wrap-up-on-demand D2)
            time.sleep(min(left, 1.0))
            if self._wrap_req is None and self.owner_wrap_up() is not None:
                return

    def wait_for_reset(self, window: str, w: dict, cause: str) -> None:
        """Start (or keep) a wait until `window` resets; logged once per wait, printed once per process."""
        meta = self.state.meta
        until = w["resets_at"] + USAGE_MARGIN_S
        old_until = meta.get("backoff_until", 0)
        meta["backoff_until"] = max(old_until, until)
        minutes = max(0, math.ceil((meta["backoff_until"] - time.time()) / 60))
        changed = meta["backoff_until"] != old_until
        old = meta.get("usage_wait") or {}
        if (old.get("until"), old.get("window")) != (until, window):
            meta["usage_wait"] = {"until": until, "window": window, "utilization": w.get("utilization"), "cause": cause}
            self.log.write("usage_wait", window=window, utilization=w.get("utilization"), resets_at=w["resets_at"],
                           until=meta["backoff_until"], minutes=minutes, cause=cause)
            changed = True
        if changed:
            self.state.save()
        if self._usage_announced != (window, until):
            self._usage_announced = (window, until)
            self._usage_note = time.time()
            if cause == "threshold":
                self.problem(f"Usage: {window} {percent_text(w.get('utilization'))} used, resets {clock(w['resets_at'])} "
                             f"(local), waiting {minutes} min.")
            else:
                self.problem(f"Usage limit hit: {window} resets {clock(w['resets_at'])} (local), waiting {minutes} min.")

    def usage_reminder(self, wait: float) -> None:
        w = self.state.meta.get("usage_wait")
        if w and time.time() - self._usage_note >= USAGE_REMINDER_S:
            self._usage_note = time.time()
            what = f"the {w['window']} usage window to reset" if w.get("window") else "the usage-limit wait to end"
            self.problem(f"still waiting for {what} "
                         f"(resumes {clock(time.time() + wait)}, {math.ceil(wait / 60)} min left).")

    def usage_resumed(self) -> None:
        w = self.state.meta.pop("usage_wait", None)
        if w:
            self._usage_announced = None
            self.log.write("usage_resume", window=w.get("window"), cause=w.get("cause"))
            self.out(f"{stamp()}  " + (f"Usage window {w.get('window')} has reset; resuming." if w.get("window")
                                       else "Usage-limit wait has ended; resuming."))
            self.state.save()

    # ---- machine layer (machine-wide-instances)

    def machine_report(self, event: str, text: str, **fields) -> None:
        """A one-off problem of the machine layer: run-log event and one `!` line."""
        with self.lock:
            self.log.write(event, **fields)
            self.problem(text)

    def machine_slot(self, kind: str = "session"):
        """A machine session slot for the next step (design D7): its number; True without a machine layer; None
        when none is free (one console line and a `machine_wait` event when the waiting starts or its numbers
        change)."""
        if self.machine is None:
            return True
        n = self.machine.try_session_slot(kind)
        if n is None:
            own, other, limit = self.machine.session_counts()
            if self._machine_wait != (own, other, limit):
                self._machine_wait = (own, other, limit)
                self.log.write("machine_wait", limit=limit, own=own, other=other)
                if own:
                    text = (f"machine limit: {own + other} sessions running ({own} in this pipeline, {other} in other "
                            "pipelines)")
                else:
                    text = f"machine limit: {other} session{'' if other == 1 else 's'} running in other pipelines"
                self.out(f"{stamp()}  {text}")
            return None
        if self._machine_wait is not None:
            self._machine_wait = None
            self.log.write("machine_wait_end", slot=n)
            self.out(f"{stamp()}  machine slot free - starting")
        return n

    def release_slot(self, slot) -> None:
        if self.machine is not None and isinstance(slot, int) and not isinstance(slot, bool):
            self.machine.release_session_slot(slot)

    def machine_nap_s(self) -> float:
        """The nap while waiting for a machine slot: the poll interval, at least 1 s and at most 30 s."""
        return min(max(float(self.cfg.poll_seconds), 1.0), 30.0)

    # ---- loop (design D7)

    def loop(self, once: bool = False) -> int:
        """One session at a time with `parallel_sessions = 1` (as before); otherwise the parallel loop."""
        with self.lock:
            if self.cfg.parallel_sessions > 1:
                return self.loop_parallel(once)
            return self.loop_serial(once)

    # ---- parallel sessions (parallel-sessions D1-D4, D9)

    def busy(self) -> tuple[set[str], set[str]]:
        """Repositories and handovers with a running worker; a reviewer session also holds the repositories it
        reads (reviewer-team-kind R9)."""
        repos = {w.repo for w in self.workers if w.repo}
        for w in self.workers:
            repos.update(self.path_key(p) for p in self.cfg.readonly_repos(w.team or ""))
        return repos, {w.handover for w in self.workers if w.handover}

    @staticmethod
    def path_key(path) -> str:
        return os.path.normcase(str(Path(path).resolve()))

    def launch(self, kind: str, team: str, handover: str | None, fn, *args, planned: dict | None = None) -> None:
        """Start a worker once a machine session slot is taken; else wait for one (machine-wide D7)."""
        slot = self.machine_slot()
        if slot is None:
            self.wait_workers(self.machine_nap_s())
            return
        self.start_work(kind, team, handover, fn, *args, slot=slot, planned=planned)

    @staticmethod
    def planned_info(team: str, handover: str, phase: str, title: str | None) -> dict:
        """The work-in-progress record of a launched work (wip-names-starting-work D1)."""
        return {"team": team, "handover": handover, "phase": phase, **({"title": title} if title else {})}

    def start_work(self, kind: str, team: str, handover: str | None, fn, *args, slot=None,
                   planned: dict | None = None) -> Work:
        """Start a worker thread that runs `fn(*args)` to its end with its own runner (D1); `slot`, the machine
        session slot it holds, is released after the step has been processed; `planned`: the work it is launched
        for, named as work in progress until it ends (wip-names-starting-work D1)."""
        runner = self.runners.get(team)
        if runner is None:
            runner = self.runners[team] = self.runner_factory(self.cfg)
        work = Work(kind, team, self.repo_key(team), handover, runner)
        work.planned = planned
        self._started_once = True

        def body() -> None:
            self._local.work = work
            try:
                with self.lock:
                    work.result = fn(*args)
            except BaseException as exc:  # handed to the main thread
                work.error = exc
            finally:
                with self.lock:
                    try:
                        self.release_slot(slot)
                    finally:
                        work.done = True
                self._wake.set()

        work.thread = threading.Thread(target=body, name=f"radark-{team}", daemon=True)
        self.workers.append(work)
        work.thread.start()
        return work

    def reap(self) -> None:
        """Take the results of ended workers."""
        for w in [w for w in self.workers if w.done]:
            with self.lock.released():
                w.thread.join(10)
            self.workers.remove(w)
            if self.runners.get(w.team) is w.runner and w.runner is not None and w.runner.proc is not None:
                self.runners.pop(w.team, None)  # never reuse a runner whose session still looks alive
            self._goal_wait_hub = None if w.kind != "goal" else self._goal_wait_hub
            if isinstance(w.error, HooksNotLoaded):
                self.log.write("hooks_not_loaded", detail=str(w.error))
                self.problem(f"hooks not loaded: {w.error}. Stopping: check the hook setup (radark/README.md).")
                self._fatal = 3
            elif w.error is not None:
                self._error = self._error or w.error
            elif w.kind == "goal" and w.result:
                self._goal_end = self._goal_end or w.result

    def wait_workers(self, timeout: float) -> None:
        """Wait without the lock until a worker ends or `timeout` passes; never past the end time."""
        if self.until is not None:
            timeout = max(0.0, min(timeout, self.until - time.time()))
        end = time.time() + timeout
        with self.lock.released():
            while (left := end - time.time()) > 0 and not self._wake.wait(min(left, 1.0)):
                if self._wrap_req is None and self.wrap_up_path().exists():  # a new wrap-up request (D2)
                    return

    def drain(self) -> None:
        """Wait for every running worker (no new starts)."""
        while self.workers:
            self._wake.clear()
            self.reap()
            if self.workers:
                self.wait_workers(5)

    def ending(self, once: bool) -> str | None:
        """Why no new session may start and the run ends after the running ones (spec: Run control with parallel
        sessions); None to go on."""
        if (self.cfg.run_dir / "STOP").exists():
            return "STOP file found"
        if self.owner_wrap_up() is not None:
            return "wrap-up requested"
        if self.goal and (limit := self.goal_limit()):
            return limit
        if self.until is not None and time.time() >= self.until:
            return "end time reached"
        if self.budget and budget_reached(self.effective_usage(), self.budget, time.time()):
            return "usage budget reached"
        if self._fatal is not None or self._error is not None:
            return "stopping after an error"
        if self._goal_end:
            return f"goal {self._goal_end[0]}"
        if self.stop_after_session:
            return "Ctrl+C"
        if once and self._started_once:
            return "once"
        return None

    def end_run(self) -> int:
        """The run's end once no worker runs, in the order of the one-session loop."""
        if self._error is not None:
            raise self._error
        if self._fatal is not None:
            return self._fatal
        if (self.cfg.run_dir / "STOP").exists():
            return self.obey_stop()
        if self._wrap_req is not None:
            return self.owner_wrap_up_end()
        if self.goal and (limit := self.goal_limit()):
            return self.end_goal("limit", limit)
        if (code := self.until_end()) is not None:
            return code
        if (code := self.budget_end()) is not None:
            return code
        if self._goal_end:
            return self.end_goal(*self._goal_end)
        if self.goal and self.stop_after_session:
            return self.end_goal("stopped", "interrupted (Ctrl+C)")
        return 0

    def loop_parallel(self, once: bool = False) -> int:
        """Up to `parallel_sessions` workers, at most one per repository and handover (D1, D2); whole-hub steps
        next to running work (D3); stops stop new starts and the run ends after the last worker (D9)."""
        here = threading.current_thread() is threading.main_thread()
        old = signal.signal(signal.SIGINT, self._on_interrupt) if here else None
        self._parallel = True
        try:
            return self._loop_parallel(once)
        finally:
            try:
                self.drain()  # also after an exception: running sessions finish and are processed
            finally:
                self._parallel = False
                if here:
                    signal.signal(signal.SIGINT, old)

    def _loop_parallel(self, once: bool) -> int:
        paused = False
        product = self.product_team()
        while True:
            self._wake.clear()
            self.reap()
            self.slept()
            why = self.ending(once)
            if why:
                if not self.workers:
                    return self.end_run()
                if not self._drain_note:
                    self._drain_note = True
                    n = len(self.workers)
                    self.out(f"{stamp()}  No new session ({why}); waiting for {n} running "
                             f"session{'' if n == 1 else 's'}.")
                self.wait_workers(1)
                continue
            if (self.cfg.run_dir / "PAUSE").exists():
                if not paused:
                    self.log.write("pause")
                    self.out("Paused (PAUSE file); waiting.")
                    paused = True
                self.wait_workers(5)
                continue
            paused = False
            self.usage_hold()
            wait = self.state.meta.get("backoff_until", 0) - time.time()
            if wait > 0:
                if once and not self.workers:
                    for line in usage_report(self):
                        self.out(line)
                    self.out(f"In usage-limit back-off for {int(wait // 60)} more min; nothing run.")
                    return 0
                self.usage_reminder(wait)
                self.wait_workers(min(wait, 60))
                continue
            self.usage_resumed()
            idle_wait = max(self.cfg.poll_seconds, 1) if self.workers else self.cfg.poll_seconds
            if len(self.workers) >= self.cfg.parallel_sessions:
                self.wait_workers(1)
                continue
            scan = self.scan_sent()
            self.escalate_unconfigured(scan)
            held = self.update_holds(scan)
            self.review_step()  # reviewer-team-kind R2, R3
            if self.goal:
                self.goal_refresh()
            repos, handovers = self.busy()
            product_free = product is not None and self.repo_key(product) not in repos
            if self.goal and self.goal_first():  # opening check, changed guidance, a pause gone wrong: goal check first
                if product_free and not self.goal_check_running():
                    self.launch("goal", product, None, self.goal_check)
                else:
                    self.wait_workers(idle_wait)
                continue
            answers = [a for a in self.owner_answers(notify=True)
                       if a[0] not in handovers and self.repo_key(a[1]["team"]) not in repos]
            if answers:
                hid, link = answers[0][0], answers[0][1]
                planned = self.planned_info(link["team"], hid, link.get("phase") or "apply",
                                            (self.state.get(hid) or {}).get("title"))
                self.launch("answer", link["team"], hid, self.resume_with_answer, *answers[0], planned=planned)
                continue
            cands = self.plan(held)
            if self.goal and self.goal.wrong_pending:  # a pause went wrong: a goal check first (goal-ordering D6)
                continue
            if self.goal_work_done(cands, repos, handovers):  # a goal check before other work (paused-work D5)
                if product_free:
                    self.launch("goal", product, None, self.goal_check, "goal_work_done")
                else:
                    self.wait_workers(idle_wait)
                continue
            free = [c for c in cands if not any(self.path_key(p) in repos for p in self.cfg.readonly_repos(c.team))]
            cand = sel.pick_free(free, repos, handovers, {t.id: self.repo_key(t.id) for t in self.cfg.teams})
            if cand is not None:
                self.launch("work", cand.team, cand.handover, self.run_candidate, cand,
                            planned=self.planned_info(cand.team, cand.handover, cand.phase, cand.title))
                continue
            if product_free and self.goal:
                if not self.workers or self._goal_wait_hub != self.hub_latest():
                    self.launch("goal", product, None, self.goal_check)
                    continue
            elif product_free and self.cfg.idle_ask and (cause := self.idle_due()):
                self.launch("idle", product, None, self.idle_ask, cause)
                continue
            if not self.workers:
                if once:
                    self.out("Nothing to do.")
                    return 0
                self.nap_released(self.cfg.poll_seconds)
                continue
            self.wait_workers(idle_wait)

    def nap_released(self, seconds: float) -> None:
        with self.lock.released():
            self.nap(seconds)

    def loop_serial(self, once: bool = False) -> int:
        paused = False
        while True:
            self.slept()  # between sessions and after every wait: poll, PAUSE, usage wait, back-off
            if (self.cfg.run_dir / "STOP").exists():
                return self.obey_stop()
            if self.owner_wrap_up() is not None:  # before each start (D2)
                return self.owner_wrap_up_end()
            if self.goal and (limit := self.goal_limit()):
                return self.end_goal("limit", limit)
            if (code := self.until_end()) is not None:  # wall clock: also passed while the computer slept
                return code
            if (code := self.budget_end()) is not None:  # before the hold: a budgeted window ends the run, never waits
                return code
            if (self.cfg.run_dir / "PAUSE").exists():
                if not paused:
                    self.log.write("pause")
                    self.out("Paused (PAUSE file); waiting.")
                    paused = True
                self.nap(5)
                continue
            paused = False
            self.usage_hold()  # one check before every new step: owner-answer resume, work item, idle ask
            wait = self.state.meta.get("backoff_until", 0) - time.time()
            if wait > 0:
                if once:
                    for line in usage_report(self):
                        self.out(line)
                    self.out(f"In usage-limit back-off for {int(wait // 60)} more min; nothing run.")
                    return 0
                self.usage_reminder(wait)
                self.nap(min(wait, 60))
                continue
            self.usage_resumed()
            scan = self.scan_sent()  # once per iteration (wait-for-handover-result design H2)
            self.escalate_unconfigured(scan)  # before owner answers and selection: the waiting item is held (U1)
            held = self.update_holds(scan)
            self.review_step()  # reviewer-team-kind R2, R3
            if self.goal:
                self.goal_refresh()
            guidance = bool(self.goal and self.goal_first())  # opening, changed guidance, pause gone wrong: goal check
            answers = [] if guidance else self.owner_answers(notify=True)  # an answer goes before new candidates
            cands = [] if answers or guidance else self.plan(held)
            cand = sel.pick(cands)
            goal_cause = None
            if cand is not None and self.goal and self.goal.wrong_pending:  # goal-ordering D6
                cand = None
            if cand is not None and self.goal_work_done(cands):  # a goal check before other work (paused-work D5)
                cand, goal_cause = None, "goal_work_done"
            cause = None
            if not answers and cand is None and not self.goal:
                cause = self.idle_due() if self.cfg.idle_ask and self.product_team() is not None else None
                if cause is None:
                    if once:
                        self.out("Nothing to do.")
                        return 0
                    self.nap(self.cfg.poll_seconds)
                    continue
            slot = self.machine_slot()  # before every step that runs a session (machine-wide D7)
            if slot is None:
                self.nap(self.machine_nap_s())
                continue
            try:
                if not answers and cand is None:
                    if self.goal:  # a goal run never polls an idle hub (goal-run design G3)
                        end = self.goal_check(goal_cause)
                        if end:
                            return self.end_goal(*end)
                        if self.stop_after_session:
                            return self.end_goal("stopped", "interrupted (Ctrl+C)")
                        continue
                    self.idle_ask(cause)
                    if once or self.stop_after_session:
                        return 0
                    continue
                if answers:
                    self.resume_with_answer(*answers[0])
                else:
                    self.run_candidate(cand)
            except HooksNotLoaded as exc:
                self.log.write("hooks_not_loaded", detail=str(exc))
                self.problem(f"hooks not loaded: {exc}. Stopping: check the hook setup (radark/README.md).")
                return 3
            finally:
                self.release_slot(slot)
            if self.goal and self.stop_after_session:
                return self.end_goal("stopped", "interrupted (Ctrl+C)")
            if once or self.stop_after_session:
                return 0


def local_now() -> dt.datetime:
    """The dispatcher's local time, naive, as a time wait compares it (session-wait-holds-item A2)."""
    return dt.datetime.now()


def waits_text(waits: list[dict]) -> str:
    """`H (team, state)`; a wait found through a delegation named on the item: `H (delegated, team, state)` (D5)."""
    return ", ".join(f"{w['handover']} ({'delegated, ' if w.get('via') == 'delegated' else ''}{w['team']}, "
                     f"{w['state']})" for w in waits)


def percent(utilization: float | None) -> float:
    return round((utilization or 0) * 100, 6)  # 0.57 * 100 is 56.99999999999999


def percent_text(utilization: float | None) -> str:
    return f"{round(percent(utilization))}%"


def clock(ts: float) -> str:
    """Local time; the date is added when it is not today (the seven-day window)."""
    t = dt.datetime.fromtimestamp(ts)
    return t.strftime("%H:%M") if t.date() == dt.date.today() else t.strftime("%Y-%m-%d %H:%M")


# -- console lines (console-progress) ---------------------------------------------------

LINE_WIDTH = 110  # a start line stays within about this many characters (design D1)
MIN_TITLE = 30  # less room than this on the start line: the title goes to a second line
ASCII = {"·": "-", "→": "->", "…": "...", "–": "-"}  # fallbacks for a console that is not UTF-8 (design: Risks)
STEP_KIND = {"goal": "goal check", "idle": "idle ask", "consult": "triage consultation",
             "limit_check": "limit check"}
TIME_LIMIT = {"idle_timeout": "idle time limit", "max_time": "time limit"}
INTERRUPT_CAUSE = {"sleep": "computer slept", "owner": "owner", "dispatcher_stopped": "dispatcher stopped",
                   WRAP_UP: "asked to wrap up", END_TIME: "end time", OWNER_WRAP_UP: "owner wrap-up"}


def utf8_console() -> bool:
    enc = (getattr(sys.stdout, "encoding", None) or "").lower().replace("-", "").replace("_", "")
    return enc in ("utf8", "utf8sig")


def sym(char: str) -> str:
    return char if utf8_console() else ASCII[char]


def iso_ts(text: str) -> float:
    """Unix time of a `now_ts()` timestamp (UTC, `...Z`)."""
    return dt.datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()


def stamp(ts: float | None = None) -> str:
    """Local `HH:MM` for console lines; `DD.MM HH:MM` when it is not today (design D2)."""
    t = dt.datetime.fromtimestamp(time.time() if ts is None else ts)
    return t.strftime("%H:%M") if t.date() == dt.date.today() else t.strftime("%d.%m %H:%M")


def keep_awake_text(s: KeepAwake, now: float | None = None, until: float | None = None) -> str:
    """`whole run`, `until 23:00 today, in 9 h 00 min`, `daily 08:00-23:00 (now: off, from 08:00)` (design D7);
    `whole run (until 12:00 given, the run ends at 12:00)` for a moment covered by the end time `until`
    (keep-awake-covers-until D2); `whole run (default; ...)` for the default setting (keep-awake-by-default D1)."""
    now = time.time() if now is None else now
    if s.mode == "on" and s.given is not None and until is not None:
        return f"whole run (until {s.text} given, the run ends at {day_clock(until, now)})"
    if s.mode == "until":
        return f"until {until_text(s.until.timestamp(), now)}"
    if s.mode == "range":
        on = wanted(s, dt.datetime.fromtimestamp(now))
        return f"daily {s.text} " + ("(now: on)" if on else f"(now: off, from {s.start:%H:%M})")
    return "whole run (default; --keep-awake off lets the computer sleep)" if s.default else "whole run"


def local_iso(ts: float | None) -> str | None:
    return None if ts is None else dt.datetime.fromtimestamp(ts).isoformat(timespec="minutes")


def local_time(text: str | None) -> str:
    """`YYYY-MM-DD HH:MM` local time of a hub timestamp; the text itself when it does not parse."""
    try:
        return local_iso(iso_ts(text)).replace("T", " ")
    except (TypeError, ValueError, AttributeError):
        return text or "?"


def hhmm(ts: float) -> str:
    return dt.datetime.fromtimestamp(ts).strftime("%H:%M")


def read_wrap_up(path: Path) -> dict | None:
    """A `WRAP_UP` request: {requested (epoch s), within (min) | None}; a file that is not the command's JSON is a
    request at its modification time without a limit (owner-wrap-up-on-demand D1). None when it is gone."""
    try:
        mtime = path.stat().st_mtime
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    try:
        data = json.loads(text)
        requested = dt.datetime.fromisoformat(str(data["requested"]).replace("Z", "+00:00")).timestamp()
    except (ValueError, TypeError, KeyError, AttributeError):
        return {"requested": mtime, "within": None}
    within = data.get("within_minutes")
    ok = isinstance(within, (int, float)) and not isinstance(within, bool) and within > 0
    return {"requested": requested, "within": float(within) if ok else None}


def running_dispatcher(run_dir: Path) -> int | None:
    """The PID of a live dispatcher holding the run lock of this run directory, as `Lock.acquire` checks it."""
    try:
        pid = int((Path(run_dir) / "lock").read_text().strip() or 0)
    except (OSError, ValueError):
        return None
    return pid if pid_alive(pid) else None


def positive_minutes(text: str) -> float:
    try:
        value = float(text)
    except ValueError:
        value = 0.0
    if not value > 0 or math.isinf(value):
        raise argparse.ArgumentTypeError(f"must be a number of minutes above 0, not '{text}'")
    return value


def wrap_up_command(cfg: config_mod.Config, within: float | None) -> int:
    """`wrap-up [--within MIN]`: ask the running dispatcher of this configuration to wrap up (D1)."""
    if running_dispatcher(cfg.run_dir) is None:
        print("No run is running for this configuration; nothing to wrap up.", file=sys.stderr)
        return 1
    path = cfg.run_dir / WRAP_UP_FILE
    if path.exists():
        req = read_wrap_up(path)
        if req is not None:
            print(f"A wrap-up was already requested at {hhmm(req['requested'])}.")
            return 0
    now = time.time()
    write_json_atomic(path, {"requested": dt.datetime.fromtimestamp(now, dt.timezone.utc).isoformat(
        timespec="seconds"), "within_minutes": within})
    print(f"Wrap-up requested at {hhmm(now)}: running sessions finish their current tool call, save their work and "
          "stop; no new step starts." + (f" Sessions not reached within {within:g} min are stopped and wrapped up."
                                         if within else ""))
    return 0


def left_signals(run_dir: Path) -> list[tuple[str, float]]:
    """The stop signals present in a run directory, `STOP` first: (name, time) with the modification time of `STOP`
    and the request time of `WRAP_UP` (stop-signal-used-up-once-obeyed D2)."""
    found = []
    try:
        found.append(("STOP", (Path(run_dir) / "STOP").stat().st_mtime))
    except OSError:
        pass
    if (req := read_wrap_up(Path(run_dir) / WRAP_UP_FILE)) is not None:
        found.append((WRAP_UP_FILE, req["requested"]))
    return found


def day_time(ts: float) -> str:
    return dt.datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M")


def left_signal_line(run_dir: Path, name: str, ts: float, verdict: str) -> str:
    """`STOP from 2026-11-27 22:09 found - left from an earlier run? Not starting; the file stays. Delete <path> to
    run.` (D2; printable ASCII)."""
    return (f"{name} from {day_time(ts)} found - left from an earlier run? {verdict} the file stays. "
            f"Delete {Path(run_dir) / name} to run.")


def stop_status(cfg: config_mod.Config) -> list[str]:
    """The `status` lines of the stop signals (stop-signal-used-up-once-obeyed D4)."""
    live = running_dispatcher(cfg.run_dir) is not None
    lines = []
    for name, ts in left_signals(cfg.run_dir):
        if not live:
            lines.append(f"A {name} file from {day_time(ts)} exists but no run is running; the next run will not "
                         "start until you delete it.")
        elif name == "STOP":
            lines.append(f"STOP requested at {hhmm(ts)}: no new step starts; the run ends after the running sessions.")
        elif (line := wrap_up_status(cfg)) is not None:
            lines.append(line)
    return lines


def wrap_up_status(cfg: config_mod.Config) -> str | None:
    """The `status` line of a pending wrap-up on demand of a running run (D9), or None."""
    req = read_wrap_up(cfg.run_dir / WRAP_UP_FILE)
    if req is None or running_dispatcher(cfg.run_dir) is None:
        return None
    within = f" (within {req['within']:g} min)" if req["within"] else ""
    return (f"Wrap-up requested at {hhmm(req['requested'])}{within}: the running sessions are wrapping up; the run "
            "ends after them.")


def day_clock(ts: float, now: float) -> str:
    """`12:00`, `12:00 tomorrow` or `12:00 on 2026-11-20` (keep-awake-covers-until D2)."""
    at, today = dt.datetime.fromtimestamp(ts), dt.datetime.fromtimestamp(now).date()
    day = {today: "", today + dt.timedelta(days=1): " tomorrow"}.get(at.date(), f" on {at:%Y-%m-%d}")
    return f"{at:%H:%M}{day}"


def until_text(ts: float, now: float | None = None) -> str:
    """`07:00 tomorrow (2026-10-30), in 8 h 50 min` (run-until-time D5)."""
    now = time.time() if now is None else now
    at, today = dt.datetime.fromtimestamp(ts), dt.datetime.fromtimestamp(now).date()
    day = {today: "today", today + dt.timedelta(days=1): f"tomorrow ({at:%Y-%m-%d})"}.get(at.date(),
                                                                                         f"on {at:%Y-%m-%d}")
    return f"{at:%H:%M} {day}, in {duration_text(max(0.0, ts - now))}"


def duration_text(seconds: float) -> str:
    """`45 s` under 2 min, `36 min`, `2 h 05 min` from 2 h (design D3)."""
    if seconds < 120:
        return f"{round(seconds)} s"
    minutes = round(seconds / 60)
    return f"{minutes // 60} h {minutes % 60:02d} min" if minutes >= 120 else f"{minutes} min"


def short_title(title: str, width: int) -> str:
    title = " ".join((title or "").split())
    if len(title) <= width:
        return title
    dots = sym("…")
    return title[:max(width - len(dots), 1)].rstrip() + dots


def console_print(text: str = "", stream=None) -> None:
    """print() that never raises on the console's encoding: unencodable characters are replaced."""
    stream = stream or sys.stdout
    try:
        stream.write(text + "\n")
    except UnicodeEncodeError:
        enc = getattr(stream, "encoding", None) or "ascii"
        stream.write((text + "\n").encode(enc, "replace").decode(enc))
    stream.flush()


class Tee:
    """A console stream that also appends every write to a UTF-8 file, so a watcher sees what the window shows."""

    def __init__(self, stream, file):
        self.stream, self.file = stream, file

    def write(self, text: str) -> int:
        try:
            self.stream.write(text)
        except UnicodeEncodeError:
            enc = getattr(self.stream, "encoding", None) or "ascii"
            self.stream.write(text.encode(enc, "replace").decode(enc))
        try:
            self.file.write(text)
            self.file.flush()
        except (OSError, ValueError):
            pass  # the console stays the primary output
        return len(text)

    def flush(self) -> None:
        self.stream.flush()

    def __getattr__(self, name):
        return getattr(self.stream, name)  # encoding, isatty, reconfigure, ...


def tee_console(run_dir: Path, argv: list[str]) -> None:
    """Copy stdout and stderr of this process to `<run_dir>/console.log` (appended, one header per start)."""
    try:
        run_dir.mkdir(parents=True, exist_ok=True)
        file = open(run_dir / "console.log", "a", encoding="utf-8", newline="\n")
    except OSError as exc:
        print(f"{stamp()}  ! console.log not written: {exc}", file=sys.stderr)
        return
    file.write(f"\n==== {dt.datetime.now():%Y-%m-%d %H:%M:%S}  PID {os.getpid()}  {' '.join(argv)}\n")
    file.flush()
    sys.stdout, sys.stderr = Tee(sys.stdout, file), Tee(sys.stderr, file)


def quick_edit_off(kernel32=None) -> bool:
    """Turn off QuickEdit of this process's console window: a click in it starts a selection, which blocks every
    console write - and with it the whole run - until the selection ends. False when stdin is not a console."""
    if os.name != "nt" and kernel32 is None:
        return False
    kernel32 = kernel32 or ctypes.windll.kernel32
    handle = kernel32.GetStdHandle(-10)  # STD_INPUT_HANDLE
    mode = ctypes.c_uint32()
    if not kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
        return False
    return bool(kernel32.SetConsoleMode(handle, (mode.value & ~0x40) | 0x80))  # -QUICK_EDIT, +EXTENDED_FLAGS


def decision_step(cand: sel.Candidate) -> str | None:
    """The pick reason of a decision session for its start and end lines (decision-request D6)."""
    if cand.kind != "decision":
        return None
    return sel.DECISION_REASON + (f" ({', '.join(cand.askers)})" if cand.askers else "")


def sender_hold_lines(d: "Dispatcher") -> list[str]:
    """dry-run: the workers held for their sender's decision, from the last selection (decision-request D6)."""
    return [f"Held (waits for the sender's decision): {hid} ({w['team']}) asked {w['sender']} at {w['since']}"
            + ("" if w["configured"] else f" ({w['sender']} is not run by this dispatcher)")
            for hid, asked in d._sender_waits.items() for w in asked]


def condition_wait_lines(found: list[dict]) -> list[str]:
    """dry-run and `status`: the items held by a wait their session reported (session-wait-holds-item D8)."""
    return [f"Held (waits for a condition): {w['handover']} ({w.get('team')}) waits for {w.get('condition')} since "
            f"{w.get('since')}" for w in found]


def condition_wait_status(cfg: config_mod.Config) -> list[str]:
    """`status`: the stored waits, from the state file; the same text as `dry-run`."""
    try:
        data = json.loads((cfg.run_dir / "state.json").read_text(encoding="utf-8"))
        return condition_wait_lines([{"handover": hid, **rec["wait"]} for hid, rec in
                                     (data.get("handovers") or {}).items() if isinstance(rec.get("wait"), dict)])
    except (OSError, ValueError, TypeError, AttributeError):
        return []


def review_lines(d: "Dispatcher") -> list[str]:
    """dry-run: the review cycle (reviewer-team-kind R10): the reviewed teams and the tasks waiting for a verdict."""
    # the `Review:` lines and the no-focus warnings are in the start summary above
    lines = [n for n in config_mod.review_notes(d.cfg) if not n.startswith("Warning:")]
    if d.cfg.review_map():
        lines.append("A reviewed team's `done` would send a review request to each of its reviewers (ho new --expects "
                     "response --tag review --ref <task>); the sender reviews after every reviewer accepted.")
    lines += [f"Held ({sel.GATE_REASON}): {hid} ({d.item_team(hid) or '?'}) {sel.gate_text(entries)}"
              for hid, entries in d._review_gates.items()]
    return lines


def review_entries(rec: dict) -> dict[str, dict]:
    """The per-reviewer review state of a record, {reviewer: {request, round, range, sent, verdict, waits}}
    (generic-reviewer-team G3); an RB-044 `review` entry is read as one reviewer's."""
    found = rec.get("reviews")
    if isinstance(found, dict):
        return {k: dict(v) for k, v in found.items() if isinstance(v, dict)}
    old = rec.get("review")
    if isinstance(old, dict) and old.get("reviewer"):
        return {old["reviewer"]: {k: v for k, v in old.items() if k != "reviewer"}}
    return {}


def check_command(cfg: config_mod.Config) -> int:
    """`check`: the configuration was read without an error (load exits 2 otherwise); print its teams, the review
    cycle and its notes (reviewer-team-kind R10)."""
    print(f"Configuration OK: {cfg.path}")
    for t in cfg.teams:
        print(f"  {t.id:<22} {t.kind:<9} {t.profile:<9} {t.repo}"
              + (f"  (reviews {', '.join(t.reviews)})" if t.kind == "reviewer" and t.reviews else ""))
    for line in [*cfg.notes, *config_mod.review_lines(cfg), *config_mod.review_notes(cfg)]:
        print(line)
    return 0


def review_gate_status(cfg: config_mod.Config) -> list[str]:
    """`status`: the tasks waiting for a reviewer's verdict, from the state file (reviewer-team-kind R10)."""
    try:
        data = json.loads((cfg.run_dir / "state.json").read_text(encoding="utf-8"))
        return [f"Held ({sel.GATE_REASON}): {hid} ({rec.get('team')}) {sel.gate_text(g)}"
                for hid, rec in (data.get("handovers") or {}).items()
                if isinstance(g := rec.get("review_gate"), list) and g] + [
            f"Held (closed early, awaiting review): {hid} ({rec.get('team')}) closed early, awaiting review ("
            + "; ".join(f"{r}, {q}" for r, q in (rec["early_close"].get("requests") or {}).items()) + ")"
            for hid, rec in (data.get("handovers") or {}).items() if sel.early_close_held(rec)] + [
            f"Rejected by {', '.join(names)}: {hid} ({rec.get('team')}) waits for {waits[0]} (not run by this "
            "dispatcher)" for hid, rec in (data.get("handovers") or {}).items()
            if (names := [v for v, r in review_entries(rec).items() if r.get("verdict") == "rejected"
                          and r.get("waits")])
            and (waits := [review_entries(rec)[v]["waits"] for v in names])]
    except (OSError, ValueError, TypeError, AttributeError, KeyError):
        return []


def result_hold_status(cfg: config_mod.Config) -> list[str]:
    """`status`: the items held for a handover's result, delegated or referenced, from the state file
    (delegated-work-holds-item D5); the same text as `dry-run`."""
    try:
        data = json.loads((cfg.run_dir / "state.json").read_text(encoding="utf-8"))
        return [f"Held (waits for a handover's result): {hid} ({rec.get('team')}) waits for {waits_text(w)}"
                for hid, rec in (data.get("handovers") or {}).items()
                if isinstance(w := rec.get("waiting_for"), list) and w]
    except (OSError, ValueError, TypeError, AttributeError, KeyError):
        return []


def sender_hold_status(cfg: config_mod.Config) -> list[str]:
    """`status`: the workers held for their sender's decision, from the state file (decision-request D6)."""
    try:
        data = json.loads((cfg.run_dir / "state.json").read_text(encoding="utf-8"))
        records = data.get("handovers") or {}
        return [f"Held (waits for the sender's decision): {hid} ({', '.join(w.get('askers') or [rec.get('team')])}) "
                f"asked {w.get('team')} at {w.get('since')}"
                for hid, rec in records.items() if isinstance(w := rec.get("waiting_for_sender"), dict)]
    except (OSError, ValueError, TypeError, AttributeError):
        return []


def step_parts(team: str, phase: str, step: str | None) -> list[str]:
    return [team, STEP_KIND.get(phase, phase)] + ([step] if step else [])


def start_lines(team: str, phase: str, handover: str | None, title: str | None, step: str | None,
                running: int = 1) -> list[str]:
    """`HH:MM  team · phase · HO-ID  "title"`; the title moves to a second line when the head is long (design D1);
    `(N running)` after the head when N sessions run, counting this one, and N > 1 (parallel-sessions D4)."""
    parts = step_parts(team, phase, step) + ([handover] if handover else [])
    head = f"{stamp()}  " + f" {sym('·')} ".join(parts) + (f" ({running} running)" if running > 1 else "")
    if not title:
        return [head]
    room = LINE_WIDTH - len(head) - 4
    if room >= MIN_TITLE:
        return [f'{head}  "{short_title(title, room)}"']
    return [head, f'       "{short_title(title, LINE_WIDTH - 9)}"']


def end_line(team: str, phase: str, step: str | None, r: SessionResult, handover: str | None = None) -> str:
    cause = (TIME_LIMIT.get(r.timeout_reason, r.timeout_reason) if r.timeout_reason
             else INTERRUPT_CAUSE.get(r.interrupt_cause, r.interrupt_cause) if r.interrupt_cause else None)
    outcome = r.outcome + (f", {cause}" if cause else "")
    n = r.unescalated_denials
    note = f"; {n} permission denial{'' if n == 1 else 's'}, not escalated" if n else ""
    held = f"; held: waits for {r.wait['condition']}" if r.wait else ""
    return (f"{stamp()}  " + f" {sym('·')} ".join(step_parts(team, phase, step) + ([handover] if handover else []))
            + f" {sym('→')} {outcome} ({duration_text(r.duration_s)}{note}){held}")


def error_cause(r: SessionResult) -> str:
    """Why a session ended with outcome `error`, for its `!` line."""
    if r.timeout_reason:
        return f"{TIME_LIMIT.get(r.timeout_reason, r.timeout_reason)} after {duration_text(r.duration_s)}"
    if r.killed:
        return "ended with Ctrl+C"
    if not r.hooks_loaded and r.exit_code is not None:
        return "hooks not loaded"
    if not r.has_result:
        return f"no result (exit code {r.exit_code})"
    return f"exit code {r.exit_code}"


def question_text(question, size: int = 80) -> str:
    """The question(s) of an AskUserQuestion marker, as one short quoted line."""
    if isinstance(question, list) and all(isinstance(q, dict) and "question" in q for q in question):
        text = " / ".join(str(q["question"]) for q in question)
    elif isinstance(question, str):
        text = question
    else:
        text = json.dumps(question, ensure_ascii=False)
    return f'"{short_title(text, max(size, 20))}"'


def live_windows(usage: dict | None, now: float) -> list[tuple[str, dict]]:
    """Stored windows whose reset is still ahead; a window past its reset counts as unused (spec: Usage reading)."""
    return [(name, w) for name, w in (usage or {}).items()
            if isinstance(w, dict) and isinstance(w.get("resets_at"), (int, float)) and w["resets_at"] > now]


def held_windows(usage: dict | None, threshold: int, now: float, exempt: set[str] = frozenset()
                 ) -> list[tuple[str, dict]]:
    """Windows that hold new steps: at or above the threshold, or reported `rejected` (design D3, D5); windows with a
    run budget are `exempt` (run-usage-budget D3)."""
    return [(name, w) for name, w in live_windows(usage, now)
            if name not in exempt and (percent(w.get("utilization")) >= threshold or w.get("status") == "rejected")]


def stale_threshold_wait(meta: dict, usage: dict | None, threshold: int, budget: dict[str, int], now: float
                         ) -> dict | None:
    """The stored threshold wait when its window no longer holds with these thresholds, else None
    (threshold-wait-follows-run-budget D2). A back-off later than the wait's own until-time is kept: part of it is
    not the threshold's (a `limit_hit` or doubling back-off)."""
    wait = meta.get("usage_wait")
    if not isinstance(wait, dict) or wait.get("cause") != "threshold" or not wait.get("window"):
        return None
    backoff, until = meta.get("backoff_until", 0), wait.get("until")
    if not isinstance(backoff, (int, float)) or not isinstance(until, (int, float)) or not now < backoff <= until:
        return None
    window = wait["window"]
    if any(name == window for name, _ in held_windows(usage, threshold, now, set(budget))):
        return None
    if window in budget and budget_reached(usage, {window: budget[window]}, now):
        return None  # the run ends at its budget instead (spec: Threshold still reached)
    return wait


def budget_reached(usage: dict | None, budget: dict[str, int], now: float) -> tuple[str, dict] | None:
    """The first budgeted window, in `budget` order, used at or above its budget or reported `rejected` (D2)."""
    live = dict(live_windows(usage, now))
    for name, limit in budget.items():
        w = live.get(name)
        if w and (percent(w.get("utilization")) >= limit or w.get("status") == "rejected"):
            return name, w
    return None


def exhausted_window(usage: dict | None, now: float) -> tuple[str, dict] | None:
    """After a usage-limit hit: the window not `allowed`, else the most used one (design D4)."""
    live = live_windows(usage, now)
    if not live:
        return None
    blocked = [x for x in live if x[1].get("status") not in (None, "allowed")]
    return blocked[0] if blocked else max(live, key=lambda x: x[1].get("utilization") or 0)


def usage_report(d: Dispatcher) -> list[str]:
    """The stored reading per window and the guard's verdict, for dry-run and a held --once (design D6)."""
    usage, now = d.effective_usage() or {}, time.time()
    lines = []
    for name, w in usage.items():
        reset = w.get("resets_at")
        if isinstance(reset, (int, float)) and reset <= now:
            lines.append(f"Usage: {name} has reset at {clock(reset)} (counts as unused)")
            continue
        status = w.get("status")
        lines.append(f"Usage: {name} {percent_text(w.get('utilization'))} "
                     + (f"resets {clock(reset)}" if isinstance(reset, (int, float)) else "reset time unknown")
                     + (f", status {status}" if status not in (None, "allowed") else ""))
    if not usage:
        lines.append("Usage: no reading yet")
    held = held_windows(usage, d.cfg.usage_pause_percent, now, set(d.budget))
    backoff = d.state.meta.get("backoff_until", 0)
    if held:
        window, w = max(held, key=lambda x: x[1]["resets_at"])
        lines.append(f"guard: holding until {clock(w['resets_at'] + USAGE_MARGIN_S)} "
                     f"({window} {percent_text(w.get('utilization'))}, threshold {d.cfg.usage_pause_percent}%)")
    elif (stale := stale_threshold_wait(d.state.meta, usage, d.cfg.usage_pause_percent, d.budget, now)):
        lines.append(f"guard: a stored threshold wait ({stale['window']}, until {clock(stale['until'])}) no longer "
                     "applies with this run's thresholds; next step would start")
    elif backoff > now:
        cause = (d.state.meta.get("usage_wait") or {}).get("cause")
        lines.append(f"guard: below the threshold, but in usage-limit back-off until {clock(backoff)}"
                     + (f" (cause {cause})" if cause else ""))
    else:
        lines.append(f"guard: next step would start (threshold {d.cfg.usage_pause_percent}%)")
    if d.budget:
        reached = budget_reached(usage, d.budget, now)
        if reached:
            window, w = reached
            lines.append(f"budget: {window} {percent_text(w.get('utilization'))} >= {d.budget[window]}% "
                         "- the run would end without starting a step")
        else:
            live = dict(live_windows(usage, now))
            below = ", ".join(f"{name} {percent_text(live[name].get('utilization') if name in live else 0)} < {b}%"
                              for name, b in d.budget.items())
            lines.append(f"budget: below ({below})")
    return lines


def tail(r: SessionResult, size: int = 1500) -> str:
    return (r.result_text or r.assistant_text or "")[-size:]


def parse_verdict(r: SessionResult) -> dict | None:
    data = r.structured
    if data is None:
        try:
            data = json.loads(r.result_text)
        except (TypeError, ValueError):
            return None
    if not isinstance(data, dict) or data.get("verdict") not in ("technical", "product", "owner"):
        return None
    if not isinstance(data.get("answer", ""), str) or not isinstance(data.get("reason"), str):
        return None
    if data["verdict"] == "product" and not data.get("answer", "").strip():
        return None
    note = data.get("note_for_owner")  # optional (fewer-owner-waits D9); a non-string is ignored, not fatal
    return {"verdict": data["verdict"], "answer": data.get("answer", ""), "reason": data["reason"],
            **({"note_for_owner": note.strip()} if isinstance(note, str) and note.strip() else {})}


def parse_idle_verdict(r: SessionResult) -> dict | None:
    data = r.structured
    if data is None:
        try:
            data = json.loads(r.result_text)
        except (TypeError, ValueError):
            return None
    if not isinstance(data, dict) or data.get("verdict") not in prompts.IDLE_VERDICTS:
        return None
    waiting = data.get("waiting_for_owner", [])
    if not isinstance(data.get("reason"), str) or not isinstance(waiting, list):
        return None
    if not all(isinstance(w, dict) and isinstance(w.get("item"), str) and isinstance(w.get("why"), str)
               for w in waiting):
        return None
    return {"verdict": data["verdict"], "reason": data["reason"],
            "waiting_for_owner": [{"item": w["item"], "why": w["why"]}
                                  | ({"asked_in": w["asked_in"].strip()} if isinstance(w.get("asked_in"), str)
                                     and w["asked_in"].strip() else {}) for w in waiting]}


def parse_limit_verdict(r: SessionResult) -> dict | None:
    data = r.structured
    if data is None:
        try:
            data = json.loads(r.result_text)
        except (TypeError, ValueError):
            return None
    if not isinstance(data, dict) or data.get("verdict") not in ("progressing", "hung"):
        return None
    if not isinstance(data.get("reason"), str) or not data["reason"].strip():
        return None
    return {"verdict": data["verdict"], "reason": data["reason"].strip()}


def parse_goal_verdict(r: SessionResult) -> dict | None:
    data = r.structured
    if data is None:
        try:
            data = json.loads(r.result_text)
        except (TypeError, ValueError):
            return None
    if not isinstance(data, dict) or data.get("status") not in ("complete", "continue", "blocked"):
        return None
    if not isinstance(data.get("reason"), str):
        return None
    lists = {k: data.get(k, []) for k in ("done", "left")}
    if not all(isinstance(v, list) and all(isinstance(x, str) for x in v) for v in lists.values()):
        return None
    optional = {k: data[k] for k in ("paused", "goal_work")  # kept only when lists of strings (paused-work D1)
                if isinstance(data.get(k), list) and all(isinstance(x, str) for x in data[k])}
    return {"status": data["status"], "reason": data["reason"], **lists, **optional}


def limit_text(limit: float | None, unit: str = "") -> str:
    """A goal-run limit in the report: `limit 3`, `limit 2 h`, or `no limit` (goal-run-no-default-cap D3)."""
    return "no limit" if limit is None else f"limit {limit:g}{unit}"


def goal_limits_text(max_sessions: int | None, max_hours: float | None) -> str:
    """The limits of a goal run for the start line and `dry-run` (goal-run-no-default-cap D3)."""
    sessions = "no session limit" if max_sessions is None else f"at most {max_sessions} sessions"
    hours = "no duration limit" if max_hours is None else (
        f"{'' if max_sessions is not None else 'at most '}{max_hours:g} h")
    return f"{sessions}, {hours}"


def goal_report(g: GoalRun, team: str | None) -> str:
    """The end-of-run report (design G7): printed and saved as goal-report-<time>.md."""
    res = g.result
    lines = [f"# Goal run: {res['status']}", "",
             f"- Goal file: {g.path}",
             f"- Reason: {res['reason']}",
             f"- Sessions: {res['sessions']} ({limit_text(g.max_sessions)}); duration {duration_text(res['duration_s'])} "
             f"({limit_text(g.max_hours, ' h')})" + (f", slept {duration_text(res['slept_s'])}" if res.get("slept_s") else ""),
             f"- Started: {g.started_ts}"]
    if g.steps:
        lines += ["", "## Sessions in this run", ""] + [f"- {x}" for x in g.steps]
    if g.verdict_carried:
        when = f" of {stamp(iso_ts(g.verdict_at))}" if g.verdict_at else ""
        lines += ["", f"No goal check in this run; Done and Left are from the last goal check{when} (an earlier run) "
                      "and do not include the sessions above."]
    for title, key in (("Done", "done"), ("Left or blocked", "left")):
        lines += ["", f"## {title}", ""] + ([f"- {x}" for x in res[key]] or ["- (none reported)"])
    if res["escalated"]:
        lines += ["", "## Escalated or stalled items", ""]
        for e in res["escalated"]:
            resume = f"; `claude --resume {e['session']}` in `{e['repo']}`" if e.get("session") and e.get("repo") else ""
            lines.append(f"- {e['handover']} ({e['team']}, {e['kind']}): {e.get('reason')}{resume}")
    if res.get("unescalated_denials"):
        lines += ["", "## Permission denials not escalated", ""]
        lines += [f"- {x['handover']} ({x['team']}, {x['phase']}): {x['tool']} `{x['input']}`"
                  for x in res["unescalated_denials"]]
    if res.get("paused"):
        lines += ["", "## Paused (not run)", ""]
        lines += [f"- {x['handover']} ({x['team']}, {x['phase']}): {x['reason']}" for x in res["paused"]]
    if res.get("lifted"):
        lines += ["", "## Pauses lifted during the run", ""]
        lines += [f"- {x['target']} ({x['until']}; {x['source']}) at {x['at']}" for x in res["lifted"]]
    if res["handovers"]:
        lines += ["", f"## Handovers sent by {team} during the run", ""]
        lines += [f"- {h['id']} ({h.get('status')}): {h.get('title')}" for h in res["handovers"]]
    return "\n".join(lines) + "\n"


def wait_for_key() -> None:
    """Keep a console window open after a goal run (design G8); nothing happens without a console."""
    if sys.stdin is None or not sys.stdin.isatty():
        return
    print("Press any key to exit", flush=True)
    try:
        import msvcrt
        msvcrt.getch()
    except ImportError:
        try:
            input()
        except (EOFError, KeyboardInterrupt):
            pass
    except KeyboardInterrupt:
        pass


def add_note(cfg: config_mod.Config, text: str) -> int:
    """Append a timestamped note to the goal file of the current goal run; takes no lock (design G6)."""
    try:
        info = json.loads((cfg.run_dir / "goal.json").read_text(encoding="utf-8"))
        path = Path(info["path"])
    except (OSError, ValueError, KeyError, TypeError):
        print(f"No goal run found in {cfg.run_dir} (goal.json); start one with `run --goal <file>`.", file=sys.stderr)
        return 1
    try:
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(f"\n\n## Note {dt.datetime.now():%Y-%m-%d %H:%M}\n{text}\n")
    except OSError as exc:
        print(f"Could not append to {path}: {exc}", file=sys.stderr)
        return 1
    print(f"Note appended to {path}." + ("" if info.get("status") == "running" else
                                          f" The goal run has ended ({info.get('status')}); the next run on "
                                          "this file starts with a goal check that passes the note to the "
                                          "product team."))
    return 0


PHASE_SIGNALS = ("propose", "apply", "act", "review", "archive", "verdict")  # phases with a completion signal (phase_complete)


def denial_only(r: SessionResult) -> bool:
    """Permission denials are the session's only reason to wait for the owner (escalate-denial D1)."""
    return bool(r.denials) and not r.markers_of("escalation") and not r.markers_of("question")


def normal_end(r: SessionResult) -> bool:
    return (r.exit_code == 0 and r.has_result and not r.is_error and r.hooks_loaded and not r.timed_out
            and not r.killed and not r.interrupt_cause)


def denial_entry(d, phase: str, session: str) -> dict:
    """A denial as kept for the reviewer and the goal report: tool and command (or input), shortened (design D3)."""
    d = d if isinstance(d, dict) else {"tool_name": str(d)}
    tool_input = d.get("tool_input")
    command = tool_input.get("command") if isinstance(tool_input, dict) else None
    text = command if isinstance(command, str) else json.dumps(tool_input, ensure_ascii=False)
    return {"tool": d.get("tool_name"), "input": short_title(text, 200), "phase": phase, "session": session,
            "at": now_ts()}


def denial_question(denied: list[dict], phase: str, retried: bool = False) -> str:
    """The owner's question for denials without a `BLOCKED: owner` line (fewer-owner-waits D8); `retried`: the
    session was resumed once to retry the allowed way (denial-with-allowed-way-retried-once D5)."""
    names = ", ".join(f"{d.get('tool')} `{d.get('input')}`" for d in denied)
    again = (" The session was resumed once to retry the allowed way and was denied again." if retried else "")
    return (f"The permission mode denied {names} and the session ended without completing the {phase} phase."
            f"{again} How should the team go on?")


def denial_input(d: dict) -> str:
    """A denial's input as the guard hook records it: the command or file path, first 200 characters."""
    tool_input = d.get("tool_input") if isinstance(d.get("tool_input"), dict) else {}
    return str(tool_input.get("command") or tool_input.get("file_path") or "")[:200]


def hook_denials(r: SessionResult, fallback: str) -> list[dict] | None:
    """Each permission denial of the session with the reason of the guard hook's deny that made it, matched by tool
    call ID, else by tool and shortened input; None when any denial has no hook deny (no named allowed way).
    `fallback`: the reason of a marker that carries none (written by an older hook)
    (denial-with-allowed-way-retried-once D2)."""
    guards = [m for m in r.markers if m.get("event") == "guard" and m.get("decision") == "deny"]
    found = []
    for d in r.denials:
        if not isinstance(d, dict):
            return None
        tid = d.get("tool_use_id")
        m = next((m for m in guards if (m.get("tool_use_id") == tid if tid and m.get("tool_use_id") else
                                        m.get("tool") == d.get("tool_name") and m.get("input") == denial_input(d))),
                 None)
        if m is None:
            return None
        found.append({**d, "reason": m.get("reason") or fallback})
    return found or None


def resume_failed(r: SessionResult) -> bool:
    """A resumed session that produced nothing: the next session starts fresh with the phase prompt."""
    return r.outcome == "error" and not r.has_result and not r.killed and not r.timed_out


def snapshot(repo: Path, change: str | None) -> dict:
    """Taken when an item's work begins; made_progress compares against it (design T3); the default profile's check
    (the dispatcher asks the team's profile)."""
    return workflow.builtin(workflow.DEFAULT_PROFILE).checks.snapshot(repo, change)


def base_of(rec: dict, since: str) -> dict | None:
    """The snapshot of the session that began the item's work at `since`."""
    return next((s.get("base") for s in rec["sessions"] if s.get("started") == since and s.get("base")), None)


# -- CLI --------------------------------------------------------------------------------

def machine_lines(m: machine_mod.Machine) -> list[str]:
    """`Machine: <dir> - limits ...` and one line per other running pipeline (machine-wide D9); another instance's
    details are only its configuration path and running sessions."""
    lines = [f"Machine: {m.dir} - limits {m.limits().text()}"]
    for rec in m.instances():
        n = rec.get("sessions") or 0
        lines.append(f"Other pipeline running: {rec.get('config') or '(configuration unknown)'} "
                     f"({n} session{'' if n == 1 else 's'} running)")
    return lines


def repos_of(cfg: config_mod.Config) -> list[Path]:
    return [Path(t.repo) for t in cfg.teams]


def machine_dry_run(d: Dispatcher) -> list[str]:
    """The machine lines of `dry-run`: limits, other pipelines, repository conflicts, machine slot (design D9)."""
    m = d.machine
    lines = machine_lines(m)
    for repo, holder in m.repo_conflicts(repos_of(d.cfg)):
        lines.append(f"! repository {repo} is in use by another running pipeline "
                     f"({holder.get('config') or 'configuration unknown'}); run would refuse")
    other, limit = m.held("session"), m.limits().sessions
    lines.append("Machine slot: free" if other < limit else
                 f"Machine slot: none free ({other} running in other pipelines) - would wait")
    return lines


def status(config_arg: str | None) -> int:
    """`status`: read-only view of the machine layer (design D9); takes no lock of its own."""
    directory = machine_mod.machine_dir()
    print(f"Machine directory: {directory}")
    error = None
    try:
        limits = machine_mod.load_limits(directory)
        print(f"Limits: {limits.text()}")
    except machine_mod.MachineError as exc:
        error, limits = exc, machine_mod.Limits()
        print(f"Limits: error: {exc}")
    config_path = config_arg or "(default)"
    try:  # the same resolution as the other commands; an error is only reported here (radark-config-names D1)
        path, note = config_mod.resolve_path(config_arg)
        config_path = str(path) if config_arg is None else config_arg
        cfg = config_mod.load(path, note)
    except config_mod.ConfigError as exc:
        cfg = None
        print(f"Configuration {config_path} not read ({exc}); repository conflicts are not checked.")
    if not directory.is_dir():
        print("No pipeline has used this machine directory yet.")
        return 2 if error else 0
    m = machine_mod.Machine(directory, cfg.path if cfg else None, strict=False,  # a view: it claims nothing
                            report=lambda event, text, **fields: print(f"! {text}"))
    others = m.instances()
    if others:
        print("Running pipelines:")
        for rec in others:
            n = rec.get("sessions") or 0
            print(f"  {rec.get('config') or '(configuration unknown)'} (PID {rec.get('pid')}, started "
                  f"{rec.get('started')}, {n} session{'' if n == 1 else 's'} running)")
    else:
        print("Running pipelines: none")
    print(f"Session slots in use: {m.held('session')}/{limits.sessions}")
    print(f"Test-run slots in use: {m.held('test')}/{limits.test_runs}")
    usage = m.read_usage() or {}
    windows, now = usage.get("windows") if isinstance(usage.get("windows"), dict) else {}, time.time()
    for name, w in windows.items():
        reset, seen = w.get("resets_at"), w.get("seen_ts")
        seen_text = f" (seen {stamp(seen)})" if isinstance(seen, (int, float)) else ""
        if isinstance(reset, (int, float)) and reset <= now:
            print(f"Usage: {name} has reset at {clock(reset)} (counts as unused){seen_text}")
            continue
        print(f"Usage: {name} {percent_text(w.get('utilization'))} "
              + (f"resets {clock(reset)}" if isinstance(reset, (int, float)) else "reset time unknown")
              + (f", status {w['status']}" if w.get("status") not in (None, "allowed") else "") + seen_text)
    if not windows:
        print("Usage: no shared reading yet")
    hold = usage.get("hold")
    if isinstance(hold, dict) and isinstance(hold.get("until"), (int, float)) and hold["until"] > now:
        print(f"Usage hold: no new session until {clock(hold['until'])} (usage limit hit"
              + (f", {hold['window']}" if hold.get("window") else "") + f" in {hold.get('config') or 'a pipeline'})")
    if cfg is not None:
        conflicts = m.repo_conflicts(repos_of(cfg))
        for repo, holder in conflicts:
            print(f"! repository {repo} is in use by another running pipeline "
                  f"({holder.get('config') or 'configuration unknown'})")
        if not conflicts:
            print(f"Repository conflicts of {cfg.path}: none")
        for line in stop_status(cfg):
            print(line)
        for line in goal_status(cfg):
            print(line)
        for line in result_hold_status(cfg):
            print(line)
        for line in condition_wait_status(cfg):
            print(line)
        for line in sender_hold_status(cfg):
            print(line)
        for line in config_mod.review_lines(cfg):  # each reviewer's settings (early-close D8)
            print(line)
        for line in review_gate_status(cfg):
            print(line)
    return 2 if error else 0


def goal_status(cfg: config_mod.Config) -> list[str]:
    """`status`: the paused and held items of a running goal run, from goal.json (paused-work D6)."""
    try:
        info = json.loads((cfg.run_dir / "goal.json").read_text(encoding="utf-8"))
        pid = int(info.get("pid") or 0)
    except (OSError, ValueError, TypeError, AttributeError):
        return []
    if info.get("status") != "running" or not pid_alive(pid):
        return []
    paused = info.get("paused") if isinstance(info.get("paused"), dict) else {}
    pauses = [e for e in info.get("pauses") or [] if isinstance(e, dict)] if isinstance(info.get("pauses"), list) else []
    lines = [f"Goal run: running ({info.get('path')})"]
    if not paused and not pauses:
        return lines + ["  Paused by goal: none"]
    lines.append("  Paused by goal (no session while the goal runs):")
    for hid, source in paused.items():
        reason = sel.WRAPPED_REASON if source == "wrap-up" else item_pause_reason(hid, source, pauses)
        lines.append(f"    {hid}: {reason} ({source})")
    return lines + ["    " + x for x in pause_view_lines(pauses)]


def item_pause_reason(hid: str, source: str, pauses: list[dict]) -> str:
    """`paused by goal [until <condition>]` of an item from the stored pauses (goal-ordering-holds-and-lifts D7)."""
    for e in pauses:
        if e.get("source") == source and e.get("state") != "lifted" and not str(e.get("target", "")).startswith(
                "team ") and hid in sel.handover_ids(str(e.get("target", ""))):
            return Dispatcher.pause_reason(e)
    return sel.PAUSED_REASON


def pause_view_lines(pauses: list[dict]) -> list[str]:
    """One line per pause with a condition, of a team, or not active: `team app (except goal work) until HO-… closed
    since HH:MM (goal file)` and its state (goal-ordering-holds-and-lifts D7)."""
    out = []
    for e in pauses:
        target, until, state = str(e.get("target", "")), e.get("until"), e.get("state") or "active"
        team = target.startswith("team ")
        if not (until or team or state != "active"):
            continue  # a plain item pause: already in the item list
        try:
            since = f" since {stamp(iso_ts(e['since']))}" if e.get("since") else ""
        except (ValueError, TypeError):
            since = ""
        text = "pause " + target + (" (except goal work)" if team else "") + (f" until {until}" if until else "")
        what = {"active": "", "lifted": "; lifted", "invalid": "; invalid", "wrong": "; went wrong"}.get(state, "")
        if state == "lifted" and e.get("lifted"):
            try:
                what += f" at {stamp(iso_ts(e['lifted']))}"
            except (ValueError, TypeError):
                pass
        detail = f": {e['detail']}" if state in ("invalid", "wrong") and e.get("detail") else ""
        out.append(f"{text}{since} ({e.get('source')}{what}{detail})")
    return out


def dry_run(d: Dispatcher) -> int:
    d.dry = True
    for name, ts in left_signals(d.cfg.run_dir):  # stop-signal-used-up-once-obeyed D3: named, nothing changed
        print(left_signal_line(d.cfg.run_dir, name, ts, "Would not start:"))
    if d.machine is not None:
        for line in machine_dry_run(d):
            print(line)
    for line in usage_report(d):
        print(line)
    if d.until is not None:
        print(f"Would end: {until_text(d.until)} {d.until_mode()}")
    if d.keep_awake.mode != "off":
        print(f"Would keep awake: {keep_awake_text(d.keep_awake, until=d.until)}")
    owner = d.cfg.owner_team
    answers = d.owner_answers()
    answered = {hid for hid, *_ in answers}
    for hid, link, event, _ in answers:
        print(f"Owner {'declined' if event['action'] == 'decline' else 'answered'} {link['handover']} for {hid}: "
              f"would clear {hid} and resume session {link.get('session') or '-'} of {link['team']} "
              f"(phase {link.get('phase')}) with: {(event.get('body') or '').strip()[:200]}")
    for hid, rec in d.state.records.items():
        link = d.state.open_escalation(hid)
        if link and hid not in answered:
            print(f"Waiting for {owner}: escalation handover {link['handover']} for {hid} ({link['team']})")
        elif not link and d.state.blocked(hid):
            print(f"Escalated without an escalation handover (manual path, `escalations` / `clear`): {hid}")
    print(f"An item that escalates or stalls would send an escalation handover to `{owner}` "
          "(ho new --expects response --auto-close --tag escalation --ref <item>), then ho sync.")
    escalating = set()  # items the next loop would escalate before selection
    known = d.state.meta.get("unconfigured") or {}
    scan = d.scan_sent()
    for w in d.unconfigured_waits(scan) or []:
        item = d.waiting_item(w)
        if w["handover"] in known:
            action = "already escalated" + (f" ({known[w['handover']]['escalation']})"
                                            if known[w["handover"]].get("escalation") else "")
        elif item:
            action = f"would escalate {item}"
            escalating.add(item)
        else:
            action = f"would send a standalone escalation handover to `{owner}`"
        print(f"Waits for a team not set up: {w['handover']} from {w['sender']} to {w['team']} ({w['state']}); "
              f"{action}")
    held = d.holds(scan)
    for hid, waits in held.items():
        print(f"Held (waits for a handover's result): {hid} ({d.item_team(hid) or '?'}) waits for "
              f"{waits_text(waits)}")
    if answers:
        print("\nOwner answers are handled before any new candidate.")
    d._sent_scan = scan[0]
    cands = [c for c in d.plan(held, dry=True) if c.handover not in escalating]
    for line in sender_hold_lines(d):
        print(line)
    for line in condition_wait_lines(d._condition_waits):
        print(line)
    for line in review_lines(d):
        print(line)
    if d.goal:
        print(f"Goal run: {d.goal.path} ({goal_limits_text(d.goal.max_sessions, d.goal.max_hours)}); "
              f"the goal text is added to every prompt of {d.product_team()}.")
        for line in paused_lines(d):
            print(line)
        # every goal run opens with a goal check; the next steps depend on its verdict (goal-ordering D1)
        print(f"Would start: the opening goal check in {d.product_team()}, before any other step "
              f"({len(cands)} candidate{'' if len(cands) == 1 else 's'} waiting); the next steps depend on its "
              "verdict.\nPrompt:\n"
              + prompts.goal_check_prompt(d.goal.text, finished=workflow.finished_words(d.cfg.profiles_in_use()),
                                          pauses=d.goal_pauses_text(), opening=True))
        return 0
    if not cands:
        print("Nothing to do: no selectable candidate.")
        if d.goal:
            print(f"Goal run: would run a goal check in {d.product_team()} instead of polling.\nPrompt:\n"
                  + prompts.goal_check_prompt(d.goal.text,
                                              finished=workflow.finished_words(d.cfg.profiles_in_use())))
            return 0
        if d.cfg.idle_ask and d.product_team():
            for line in idle_dry_run(d):
                print(line)
        return 0
    print("Candidates (newest first):")
    for c in cands:
        print(f"  {c.recency}  {c.team:<20} {c.kind:<7} {c.phase:<8} {c.handover}  {c.title}")
    c = cands[0]
    print(f"\nWould start: {c.team} in {d.cfg.team(c.team).repo}, phase {c.phase}, handover {c.handover}"
          + (f" ({decision_step(c)})" if c.kind == "decision" else "")
          + (f", resuming session {c.resume_session}" if c.resume_session else "")
          + (f" after its {c.timeout_resume.get('reason')}" if c.timeout_resume else ""))
    if d.cfg.parallel_sessions > 1:
        print(parallel_line(d, cands))
    lock = (d.cfg.team(c.team).repo / ".git" / "index.lock").is_file()
    goal = d.goal_for(c.team)
    # the exact prompt the session would get; read-only (dry-run-exact-prompt D1, D2)
    print("Prompt:\n" + d.start_prompt(c, d.state.get(c.handover) or {}, goal, lock=lock, dry=True))
    return 0


def paused_lines(d: Dispatcher, g: GoalRun | None = None) -> list[str]:
    """Dry-run and plan: the items the goal run would give no session (goal-run-keeps-paused-work-paused D6) and its
    pauses with conditions (goal-ordering-holds-and-lifts D7); read only."""
    g = g or d.goal
    skips, _ = d.goal_skips(g)
    views = pause_view_lines(g.pauses)
    if not skips and not views:
        return []
    out = ["Paused by goal:"]
    for hid, (reason, source) in skips.items():
        rec = d.state.get(hid) or {}
        out.append(f"  {d.item_team(hid) or '?':<20} {hid}  {short_title(rec.get('title') or '', 50)} "
                   f"({reason}; {source})")
    return out + ["  " + x for x in views]


def parallel_line(d: Dispatcher, cands: list[sel.Candidate]) -> str:
    """The further sessions the loop would start next to the first one (parallel-sessions D8)."""
    n, first = d.cfg.parallel_sessions, cands[0]
    repo_of = {t.id: d.repo_key(t.id) for t in d.cfg.teams}
    repos, handovers, more = {repo_of[first.team]}, {first.handover}, []
    rest = list(cands)
    while len(more) + 1 < n:
        c = sel.pick_free(rest, repos, handovers, repo_of)
        if c is None:
            break
        more.append(c)
        rest.remove(c)
        repos.add(repo_of[c.team])
        handovers.add(c.handover)
    if more:
        return f"In parallel (parallel_sessions = {n}): " + "; ".join(f"{c.team} {c.phase} {c.handover}" for c in more)
    why = ("no other candidate" if len(cands) == 1 else
           "the other candidates are for a repository or handover that would be busy")
    return f"In parallel: nothing else can start ({why})"


def idle_dry_run(d: Dispatcher) -> list[str]:
    """When the next idle ask would come, and its prompt (goal-ends-with-run D4, task 3.9)."""
    owner, meta, team = d.cfg.owner_team, d.state.meta, d.product_team()
    latest = d.hub_latest()
    streak = int(meta.get("idle_regular_streak") or 0)
    if not latest or latest > meta.get("last_idle_ask", ""):
        when = "now: the hub has new activity since the last idle ask"
    elif 0 < streak < IDLE_REGULAR_LIMIT:
        when = f"now: the last idle ask did a regular task ({streak} in a row)"
    elif d.cfg.idle_reask_minutes > 0:
        at = meta.get("idle_reask_at")
        when = (f"at the next idle re-ask ~{at[11:16]} if the computer stays awake, or on hub activity" if at else
                f"after {d.cfg.idle_reask_minutes} awake minutes without hub activity, or on hub activity")
    else:
        when = "on hub activity only (`idle_reask_minutes = 0`)"
    snap = d.owner_snapshot(team)  # one-owner-question-per-item D6
    questions = snap["questions"] if snap else []
    asked = ("Open owner questions the idle ask would name: "
             + "; ".join(f"{q['id']} \"{short_title(q['title'], 60)}\"" for q in questions) + "."
             if questions else f"No open owner question of {team} to name.")
    return [f"Idle ask is enabled: {team} would be asked for the next work {when}. A verdict `none` with items "
            f"waiting for the owner would send one escalation handover to `{owner}` with the items that no open "
            f"owner question of {team} already asks; `did_regular` asks again at once, at most {IDLE_REGULAR_LIMIT} "
            "times in a row.", asked,
            "Idle prompt:\n" + prompts.idle_prompt(d.goal_blocked_items(), d.no_goal_for(team), None,
                                                   d.owner_questions_text(snap, idle=True))]


PLAN_ASSUMES = ("Assumes: reviews accept the work; no question escalates or goes to triage; no permission is denied; "
                "checks pass; sessions send no new handovers; a goal check hands over work not known yet.")


def plan_line(n: int, team: str, phase: str, handover: str | None, title: str) -> str:
    head = f"  {n}. {team:<20} {phase:<8} {handover or ''}".rstrip()
    return head + (f"  {short_title(title, max(LINE_WIDTH - len(head) - 2, MIN_TITLE))}" if title else "")


def plan_run(d: Dispatcher, steps: int, goal: GoalRun | None, max_sessions: int | None) -> int:
    """The next steps if every step succeeds (predict-next-steps); reads the hub, writes nothing (design D5, D7)."""
    for line in usage_report(d):
        print(line)
    print("Plan (if every step succeeds):")
    first = None
    if goal:  # every goal run opens with a goal check (goal-ordering-holds-and-lifts D1)
        unseen = Dispatcher.unseen_guidance(goal, d.previous_goal(goal))
        first = (d.product_team(), "goal check", None, "",
                 "every goal run opens with a goal check of the product team"
                 + (", which also carries the goal's latest guidance" if unseen else "")
                 + "; the next steps depend on its verdict")
    elif answers := d.owner_answers():
        hid, link, event, _ = answers[0]
        first = (link["team"], link.get("phase") or "apply", hid, (d.state.get(hid) or {}).get("title") or "",
                 f"it resumes with the owner's {'decline' if event['action'] == 'decline' else 'answer'} on "
                 f"{link['handover']}; the next steps depend on that session")
    if first:
        print(plan_line(1, *first[:4]))
        limit = d.cfg.goal_max_sessions if max_sessions is None else (max_sessions or None)  # no-default-cap D6
        if goal and limit == 1:  # plan-session-limit-marker D1
            print("  --max-sessions 1 ends the run here")
        if goal:  # the goal run's paused work and pauses, read only (paused-work D6, goal-ordering D7)
            Dispatcher.carry_verdict(goal, d.previous_goal(goal))
            for line in paused_lines(d, goal):
                print(line)
        print(f"Stops: {first[4]}.")
        print(PLAN_ASSUMES)
        return 0
    scan = d.scan_sent()
    known = d.state.meta.get("unconfigured") or {}
    escalating = {item for w in d.unconfigured_waits(scan) or [] if w["handover"] not in known
                  if (item := d.waiting_item(w))}  # escalated by the next loop before selection, as in dry_run
    teams, inboxes, shows, held = d.snapshot(d.holds(scan))
    d._sent_scan = scan[0]
    d.condition_waits(inboxes, shows, dry=True)  # read only (session-wait-holds-item D8)
    cond_waits = {w["handover"]: w for w in d._condition_waits}
    gates = sel.review_gates(teams, d.cfg.review_map(), inboxes, shows, scan[0], d.state.records)
    paused, work = None, frozenset()  # a goal run's plan stops at its opening goal check (goal-ordering D1, D7)
    f = forecast.simulate(teams, inboxes, shows, d.state.records, held, steps, now_ts(), goal=goal is not None,
                          idle_ask=d.cfg.idle_ask, product=d.product_team(), skip=escalating,
                          phases=d.cfg.team_phases(), paused=paused, goal_work=work,
                          reviews=d.cfg.review_map(), gates=gates, waits=cond_waits)
    for n, s in enumerate(f.steps, 1):  # no goal here, so no session limit (plan-session-limit-marker D2)
        phase = s.phase + (" (resume)" if s.resume else "")
        print(plan_line(n, s.team, phase, s.handover, s.title))
    for item in escalating:
        print(f"Not predicted: {item} would be escalated first (it waits for a team that is not set up).")
    for note in f.notes:
        print(f"Note: {note}.")
    if f.paused:
        print("Paused by goal:")
        for team, hid, title, reason in f.paused:
            print(f"  {team:<20} {hid}  {short_title(title, 50)} ({reason})")
    if f.stop:
        print(f"Stops: {f.stop}.")
    print(PLAN_ASSUMES)
    return 0


def record_pipeline(d: Dispatcher, directory: Path) -> None:
    """`run` / `once` / `dry-run`: this pipeline in the machine-wide registry the cockpit reads (owner-cockpit D3);
    a problem is one line and never stops the run."""
    try:
        problem = machine_mod.Registry(directory).record(d.cfg.path, d.cfg.pipeline_name())
    except machine_mod.MachineError as exc:
        problem = f"{exc}; the cockpit may not list this pipeline"
    if problem:
        d.problem(problem)


def slot_command(argv: list[str]) -> list[str] | None:
    """The command after `test-slot` (after an optional `--config X`), None for another command; read before
    argparse, so the command's own options stay its own."""
    i = 0
    while i < len(argv) and argv[i].startswith("--config"):
        i += 1 if "=" in argv[i] else 2
    return argv[i + 1:] if i < len(argv) and argv[i] == "test-slot" else None


class VersionAction(argparse.Action):
    """`--version`: print the engine version and the `ho` it needs and exit 0, before the subcommand check and before
    any configuration is read (version-flag D4)."""

    def __init__(self, option_strings, dest, **kwargs):
        super().__init__(option_strings, dest, nargs=0, default=argparse.SUPPRESS, **kwargs)

    def __call__(self, parser, namespace, values, option_string=None):
        from . import version
        print("\n".join(version.lines()), flush=True)
        parser.exit(0)


def main(argv=None) -> int:
    raw =list(sys.argv[1:] if argv is None else argv)
    if (cmd := slot_command(raw)) is not None:  # machine-wide-instances D8
        try:
            return machine_mod.run_test_slot(cmd)
        except KeyboardInterrupt:
            return 130
    p = argparse.ArgumentParser(prog="python -m radark", description=__doc__)
    p.add_argument("--version", action=VersionAction, help="print the radark version and the ho it needs, then exit")
    p.add_argument("--config", default=None, metavar="FILE",
                   help="configuration file (default: radark.toml, or the legacy harness.toml, in the current "
                        "directory)")
    sub = p.add_subparsers(dest="command", required=True)
    r = sub.add_parser("run", help="run the loop")
    r.add_argument("--once", action="store_true", help="run one session, then exit")
    r.add_argument("--dry-run", action="store_true", help="print the plan; start nothing")
    r.add_argument("--goal", metavar="FILE", help="goal run: work the scope in FILE to an end, then report")
    r.add_argument("--max-sessions", type=int, help="goal run: session limit (default [goal] max_sessions; none when "
                                                    "not set; 0: no limit)")
    r.add_argument("--max-hours", type=float, help="goal run: duration limit in awake hours (default [goal] max_hours; "
                                                   "none when not set; 0: no limit)")
    r.add_argument("--no-wait", action="store_true", help="goal run: exit without 'Press any key to exit'")
    sub.add_parser("once", help="same as run --once")
    dr = sub.add_parser("dry-run", help="same as run --dry-run")
    for parser in (r, dr):
        for window, flag in BUDGET_OPTIONS.items():
            parser.add_argument(flag, type=int, metavar="PCT",
                                help=f"this run only: end the run once the {window} window is used PCT %% or more "
                                     "(1-100; replaces [loop] usage_pause_percent for that window)")
        parser.add_argument("--until", metavar="WHEN",
                            help="this run only: start no new step from WHEN on, HH:MM (next such time) or "
                                 "YYYY-MM-DD HH:MM, local wall-clock time (sleep of the computer counts)")
        parser.add_argument("--until-strict", action=argparse.BooleanOptionalAction, default=None,
                            help="this run only: at the --until end time stop running sessions too: a work session "
                                 "wraps up within [loop] wrap_up_minutes, then is stopped; no extension after the end "
                                 "time (--no-until-strict turns a configured [loop] until_strict off)")
        parser.add_argument("--keep-awake", nargs="?", const="on", metavar="WHEN",
                            help="this run only: keep the computer from sleeping on its own: off, on (the bare flag), "
                                 "until HH:MM / YYYY-MM-DD HH:MM, or daily HH:MM-HH:MM (replaces [loop] keep_awake)")
    pl = sub.add_parser("plan", help="print the next steps if every step succeeds; start nothing")
    pl.add_argument("--steps", type=int, default=5, metavar="N", help="number of steps to predict (default 5)")
    pl.add_argument("--goal", metavar="FILE", help="predict a goal run on FILE (goal check instead of idle)")
    pl.add_argument("--max-sessions", type=int, metavar="N", help="goal run: mark where this session limit ends the run "
                                                      "(default [goal] max_sessions; none when not set; 0: no limit)")
    sub.add_parser("status", help="machine directory, limits, other running pipelines, slots, shared usage, "
                                  "repository conflicts; read-only")
    sub.add_parser("test-slot", help="test-slot [--] <command...>: run a full test suite holding a machine test-run "
                                     "slot; exits with the command's exit code")
    sub.add_parser("check", help="read the configuration and report its problems (exit 2) and notes; starts nothing, "
                                 "uses no hub")
    sub.add_parser("escalations", help="list escalated and stalled items")
    c = sub.add_parser("clear", help="make an escalated or stalled item selectable again")
    c.add_argument("id")
    k = sub.add_parser("keep", help="continue a handover's next phases in its previous session")
    k.add_argument("id")
    k.add_argument("--team", help="working team, if the handover has no record yet")
    k.add_argument("--off", action="store_true", help="go back to a fresh session per phase")
    wu = sub.add_parser("wrap-up", help="ask the running run to wrap up: sessions finish their current tool call, "
                                        "save their work and stop; no new step starts")
    wu.add_argument("--within", type=positive_minutes, metavar="MIN",
                    help="a session the request has not reached within MIN minutes is stopped and resumed to wrap "
                         "up within [loop] wrap_up_minutes")
    n = sub.add_parser("note", help="append a timestamped note to the goal file of the running goal run")
    n.add_argument("text")
    ck = sub.add_parser("cockpit", help="local web page listing what is addressed to the owner in every pipeline on "
                                        "this computer; answers short items through ho")
    ck.add_argument("--port", type=int, metavar="N", help="port on 127.0.0.1 (default [cockpit] port of machine.toml, "
                                                         "else 7391)")
    ck.add_argument("--config", dest="cockpit_configs", action="append", default=[], metavar="FILE",
                    help="also show this pipeline (repeatable); it is recorded in the pipeline registry")
    ck.add_argument("--no-browser", action="store_true", help="do not open the browser")
    ck.add_argument("--forget", metavar="FILE", help="remove a configuration from the pipeline registry and exit")
    ex = sub.add_parser("example-config", help="print the example radark.toml (--machine: machine.toml); -o FILE "
                                               "writes it")
    ex.add_argument("--machine", action="store_true", help="the example machine.toml instead of radark.toml")
    ex.add_argument("-o", dest="output", metavar="FILE", help="write the example to FILE; refuses an existing file")
    ex.add_argument("--force", action="store_true", help="with -o: replace an existing FILE")
    ex.add_argument("--path", dest="show_path", action="store_true",
                    help="print the path of the installed example file instead of its content")
    args = p.parse_args(argv)
    try:
        return command(args, argv)
    except Exception as exc:  # never silent (read-only-views-item-without-record D4); handled errors return earlier
        sys.stdout.flush()
        print(f"radark: internal error in {args.command}: {type(exc).__name__}: {exc}", file=sys.stderr)
        traceback.print_exc()
        sys.stderr.flush()
        return 1


def command(args, argv) -> int:
    """One parsed command; `main` reports an exception that escapes it."""
    for stream in (sys.stdout, sys.stderr):  # titles and agent text may not fit the console code page
        try:
            stream.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass
    if args.command == "example-config":  # no configuration, lock or `ho` (ship-example-configs D3)
        from . import examples
        return examples.command(args.machine, args.output, args.force, args.show_path)

    budget = {}
    for window, flag in BUDGET_OPTIONS.items():
        value = getattr(args, flag[2:].replace("-", "_"), None)
        if value is None:
            continue
        if not 1 <= value <= 100:
            print(f"{flag} must be an integer from 1 to 100, not {value}.", file=sys.stderr)
            return 2
        budget[window] = value
    if args.command == "status":  # needs no readable configuration, no `ho` and no lock (machine-wide D9)
        return status(args.config)
    if args.command == "cockpit":  # needs no configuration in the current directory (owner-cockpit D1)
        from . import cockpit
        return cockpit.command(args.port, ([args.config] if args.config else []) + args.cockpit_configs,
                               no_browser=args.no_browser, forget=args.forget)
    until = None
    if getattr(args, "until", None) is not None:
        at = parse_until(args.until, dt.datetime.now())
        if at is None:
            print(f"--until must be HH:MM or YYYY-MM-DD HH:MM (local time) in the future, not '{args.until}'.",
                  file=sys.stderr)
            return 2
        until = at.timestamp()
    strict = getattr(args, "until_strict", None)
    if strict is not None and until is None:  # strict-end-time D1: the flag alone would do nothing
        flag = "--until-strict" if strict else "--no-until-strict"
        print(f"{flag} needs --until (an end time); without --until the run has no end time.", file=sys.stderr)
        return 2
    keep_awake = None
    if getattr(args, "keep_awake", None) is not None:
        keep_awake = parse_keep_awake(args.keep_awake, dt.datetime.now())
        if keep_awake is None:
            print(f"--keep-awake must be {KEEP_AWAKE_FORMS}, not '{args.keep_awake}'.", file=sys.stderr)
            return 2

    try:  # before the `ho` check, any hub command and any session (radark-config-names D1)
        path, note = config_mod.resolve_path(args.config)
        cfg = config_mod.load(path, note)
    except config_mod.ConfigError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 2
    if args.command == "check":  # reviewer-team-kind R10: the configuration only, no lock, no `ho`
        return check_command(cfg)
    if args.command == "note":
        return add_note(cfg, args.text)
    if args.command == "wrap-up":  # owner-wrap-up-on-demand D1: no lock, no `ho`
        return wrap_up_command(cfg, args.within)
    if args.command == "once" or (args.command == "run" and not args.dry_run):
        tee_console(cfg.run_dir, sys.argv[1:] if argv is None else argv)
        quick_edit_off()
    d = Dispatcher(cfg)
    d.budget = budget
    d.until = until
    d.until_strict = until is not None and (cfg.until_strict if strict is None else strict)
    if keep_awake is not None:
        d.keep_awake = keep_awake
    d.keep_awake = cover_end_time(d.keep_awake, until)  # a moment at or after the end time: the whole run
    goal = None
    if args.command in ("run", "plan") and args.goal:
        goal, error = new_goal(d, args)
        if error:
            print(error, file=sys.stderr)
            return 2

    if args.command == "escalations":
        items = [(hid, r) for hid, r in d.state.records.items()
                 if r["flags"].get("escalated") or r["flags"].get("stalled")]
        for hid, r in items:
            kind = "stalled" if r["flags"].get("stalled") else "escalated"
            last = r["sessions"][-1]["id"] if r["sessions"] else "-"
            print(f"{hid}  {r['team']:<20} {kind:<9} last session {last}\n    {r.get('reason')}")
            link = r.get("escalation")
            if link and not link.get("answered"):
                print(f"    escalation handover {link['handover']} to the owner, sent {link.get('sent')}; "
                      f"resumes session {link.get('session') or '-'}")
        if not items:
            print("No escalated or stalled items.")
        return 0
    if args.command == "clear":
        if not d.state.clear(args.id):
            print(f"No record for {args.id}.", file=sys.stderr)
            return 1
        d.state.save()
        d.log.write("clear", handover=args.id)
        print(f"{args.id} is selectable again.")
        return 0
    if args.command == "keep":
        rec = d.state.get(args.id)
        if rec is None and not args.team:
            print(f"No record for {args.id}; pass --team <id>.", file=sys.stderr)
            return 1
        rec = d.state.ensure(args.id, rec["team"] if rec else args.team)
        rec["flags"]["keep_session"] = not args.off
        d.state.save()
        print(f"{args.id}: {'fresh session per phase' if args.off else 'next phases resume the previous session'}.")
        return 0

    ho = check_ho(cfg.ho, cfg.hub, config_file=cfg.path.name)  # before any other hub call (ho-contract-check D4)
    if isinstance(ho, str):
        print(f"ho incompatible: {ho}", file=sys.stderr)
        return 2
    if args.command != "plan" and cfg.parallel_sessions > 1 and not ho.hub_lock:  # parallel-sessions D6
        print(f"ho incompatible: {hub_lock_message(ho, cfg.parallel_sessions)}", file=sys.stderr)
        return 2
    if args.command == "plan":
        if args.steps <= 0:
            print("--steps must be positive.", file=sys.stderr)
            return 2
        if args.max_sessions is not None and not goal:
            print("--max-sessions needs --goal: only a goal run has a session limit.", file=sys.stderr)
            return 2
        for line in cfg.notes:  # legacy names (radark-config-names D3)
            print(line)
        try:
            config_mod.check_owner(cfg, d.hub.teams())
            return plan_run(d, args.steps, goal, args.max_sessions)
        except config_mod.ConfigError as exc:
            print(f"Configuration error: {exc}", file=sys.stderr)
            return 2
        except HoError as exc:
            print(f"ho error: {exc}", file=sys.stderr)
            return 1
    dry = args.command == "dry-run" or (args.command == "run" and args.dry_run)
    once = args.command == "once" or (args.command == "run" and args.once)
    try:  # machine directory and limits before the run lock (machine-wide D1, D2, D5)
        directory = machine_mod.prepare_dir(machine_mod.machine_dir(), cfg.run_dir, repos_of(cfg))
        d.machine = machine_mod.Machine(directory, cfg.path, cfg.run_dir, report=d.machine_report)
    except machine_mod.MachineError as exc:
        print(f"Machine error: {exc}; not starting.", file=sys.stderr)
        return 2
    record_pipeline(d, directory)
    print(banner.BANNER)  # start-banner D2: once per start, after every check that refuses a start
    # claude-login-state D4, D5: one login probe per start, a warning only (no exit code depends on it)
    print(config_mod.summary(cfg, config_mod.claude_version(cfg), ho.line(), config_mod.claude_login(cfg)))
    try:
        config_mod.check_owner(cfg, d.hub.teams())
    except config_mod.ConfigError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 2
    except HoError as exc:
        print(f"ho error: {exc}", file=sys.stderr)
        return 1
    try:
        if dry:
            d.goal = goal
            return dry_run(d)
        lock = Lock(cfg.run_dir / "lock")
        lock.acquire()
        m = d.machine
        try:
            m.enter()  # instance record, then the repositories (machine-wide D5, D6)
            conflict = m.claim_repos(repos_of(cfg))
        except BaseException:
            m.close()
            lock.release()
            raise
        if conflict:
            repo, holder = conflict
            m.close()
            lock.release()
            print(f"Repository {repo} is in use by another running pipeline "
                  f"({holder.get('config') or 'configuration unknown'}, PID {holder.get('pid') or '?'}); not starting. "
                  "Remove it from one of the configurations or stop that pipeline.", file=sys.stderr)
            return 2
        try:
            for line in machine_lines(m):
                print(line)
            try:
                machine_mod.write_wrappers(cfg.run_dir)  # radark-test-slot for the sessions (machine-wide D8)
            except OSError as exc:
                d.problem(f"the radark-test-slot wrapper could not be written in {cfg.run_dir / 'bin'}: {exc}")
            d.log.write("dispatcher_start", once=once, pid=os.getpid(), goal=str(goal.path) if goal else None)
            d.recover()  # after the lock: the dispatcher that wrote the record is gone
            if d.check_left_signals():  # stop-signal-used-up-once-obeyed D2: named, left in place, no step
                code = 0
            else:
                if goal:
                    d.start_goal(goal)
                d.start_budget()
                d.start_until()
                d.start_keep_awake()
                code = d.loop(once=once)
        finally:
            d.stop_keep_awake()
            m.close()
            lock.release()
    except HoError as exc:
        print(f"ho error: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nInterrupted; exiting.")
        return 130
    if goal and not args.no_wait:
        wait_for_key()
    return code


def new_goal(d: Dispatcher, args) -> tuple[GoalRun | None, str | None]:
    """A goal run from `run --goal`, or the reason it is refused before any session (design G1)."""
    path = Path(args.goal).resolve()
    if getattr(args, "once", False):
        return None, "--goal cannot be combined with --once: a goal run ends on its own (see radark/README.md)."
    text = read_goal(path)
    if text is None:
        return None, f"Goal file {path} is missing, unreadable or empty; not starting."
    if d.product_team() is None:
        return None, "A goal run needs a product team ([triage] team or a [[teams]] entry with kind = \"product\")."
    sessions = d.cfg.goal_max_sessions if args.max_sessions is None else args.max_sessions
    hours = d.cfg.goal_max_hours if getattr(args, "max_hours", None) is None else args.max_hours
    if (sessions is not None and sessions < 0) or (hours is not None and hours < 0):
        return None, "--max-sessions and --max-hours must be 0 (no limit) or more."
    return GoalRun(path, text, sessions or None, hours or None), None  # 0: no limit (goal-run-no-default-cap D1)


if __name__ == "__main__":
    sys.exit(main())
