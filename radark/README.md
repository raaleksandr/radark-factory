# radark — the radark-factory dispatcher

A small deterministic Python dispatcher (OpenSpec change `add-python-harness`). It reads the handover hub,
wakes the right team agent with `claude -p`, one session at a time (only a short read-only limit check runs next
to a session), keeps the agent moving through agreed stops, gates archiving on the author's approval, and logs every decision.

Runtime: Python 3.12, standard library only. Tests: `pytest`. Tested with Claude Code **2.1.302** on Windows 11.

## Setup

A new user starts with [Setup from zero](../docs/setup.md) (hub, team repositories, configuration, first run).

1. `ho` and `claude` on `PATH` (or give full commands in the config). The owner's own Claude Code login is used;
   the dispatcher removes `ANTHROPIC_API_KEY` / `ANTHROPIC_AUTH_TOKEN` from the agents' environment and never uses `--bare`.
2. `python -m radark example-config -o radark.toml` (git-ignored; it refuses to overwrite an existing file, `--force`
   replaces it) and adjust paths; the example is [examples/radark.toml.example](examples/radark.toml.example).
3. `python -m radark dry-run` — prints the hub, teams, Claude Code and `ho` versions, the candidates and the session it would start.

## Configuration (`radark.toml`)

Without `--config` the dispatcher reads `radark.toml` in the current directory, or the legacy `harness.toml` there
when there is no `radark.toml`. If both exist it stops with exit 2 (`Configuration error: both ... and the legacy ...
exist`) before any `ho` call or session; remove or rename one, or pass `--config`. `--config <file>` is used as
given, whatever its name. Configuration keys are the same for both names.

| Key | Meaning |
|---|---|
| `hub` | hub directory (must contain `hub.json`) |
| `run_dir` | run-time directory (relative to the config file), used as given when set. Default `.radark`; if `.radark` does not exist but the legacy `.harness` does, `.harness`; if both exist: exit 2, remove or rename one or set `run_dir` |
| `ho`, `claude` | command name on `PATH`, or a list such as `["python", "D:\\...\\ho.py"]` |
| `owner_team` | hub team of the human owner, default `owner`; escalation handovers go there. It must be a hub team (`ho teams`) and must not be in `[[teams]]`; `run` / `dry-run` refuse to start otherwise |
| `backlog_prefixes` | list of backlog-ID prefixes, such as `["BL", "RB"]` (letters and digits, starting with a letter; compared without case); only these link owner questions as the *same item* (see *Owner workflow (escalations)*). `[]`: no backlog-ID keys. Not set: the default rule (capital prefix of two or more letters, not a technical token such as `UTF-8` or `SHA-256`). An invalid value stops `run` / `dry-run` with exit 2 |
| `[[teams]]` `id`, `repo`, `kind`, `profile` | in priority order; `kind = "technical"` (the work phases of its profile: propose / apply / archive for `openspec`, apply only for `plain`) or `"product"` (act on handovers) or `"reviewer"` (an independent read-only review of every finished task of the technical teams it lists in `reviews`; see **Reviewer team**); `profile`: the team's workflow profile, default `[workflow] profile` (see **Workflow profiles**) |
| `[[teams]]` `reviews`, `review_rounds` | a reviewer team only: `reviews = ["app"]`, the configured technical teams it reviews (a technical team may have several reviewers; empty or missing: it only handles handovers addressed to it, a note in `dry-run`); `review_rounds` 3 (integer ≥ 1: rejected verdicts of this reviewer per task before the owner is asked). Errors stop with exit 2: a reviewed team that is not configured or not `technical`, either key on another kind |
| `[[teams]]` `review_focus`, `review_focus_file` | a reviewer team only, one of the two: what the reviewer checks, quoted in its verdict prompt. `review_focus`: inline text (non-empty); `review_focus_file`: a UTF-8 file relative to the configuration file, read again for each verdict prompt (a failed re-read uses the text read at start and prints a problem). Without either, the reviewer's workflow profile may supply a `review-focus` template; with no focus at all `check`, `dry-run` and the start summary warn. Errors stop with exit 2: either key on another kind, both set, `review_focus` not a non-empty string, the file missing, not UTF-8 or empty |
| `[[teams]]` `on_early_close` | a reviewer team only: what happens when the task's author closes a reviewed task before this reviewer's verdict on the latest `done`: `"hold"` (default: the task is held as *awaiting review*, no archive until every open review is in; a rejection sends a `Rework: <title>` handover), `"escalate"` (the owner is asked) or `"warn"` (a console line and a note in the author's next prompt). Several reviewers: the strictest applies (`escalate`, then `hold`, then `warn`). Errors stop with exit 2: another value, the key on another kind. See **Reviewer team**, *Closed before the verdict* |
| `[[teams]]` `readonly`, `readonly_allow` | a reviewer team only: how strict its read-only rule is. `readonly` `"strict"` (default: only read-only commands in a reviewed repository) or `"checks"`; with `"checks"`, `readonly_allow` is required: a non-empty list of command prefixes the reviewer may also run in a reviewed repository (`["python tools/ledger.py --check"]`, duplicates dropped). Errors stop with exit 2: either key on another kind, another mode, `readonly_allow` with `"strict"`, `"checks"` without a non-empty list, an entry that is empty or contains `;`, `&`, `|`, `<`, `>`, a backtick, `$(` or a newline. See **Reviewer team**, *Read-only mode per reviewer* |
| `[workflow]` `profile`, `dir` | the pipeline-wide workflow profile, default `openspec` (built-in: `openspec`, `plain`); the profile directory for prompt overrides and user-defined profiles, default `workflows` next to the config file (may be absent; a `dir` given explicitly must exist). See **Workflow profiles** |
| `[launch]` `permission_mode`, `extra_args` | default `auto`; `bypassPermissions` and `--bare` are refused |
| `[answers]` `default`, `escalation_keywords` | the "choose the best variant" text; words that send a question to the owner (matched at a word start, case-insensitive, `ё` = `е`; the defaults include Russian stems such as `удал`, `пуш`, `депло`, `оплат`) |
| `[triage]` `team`, `teams`, `max_per_handover` | product team that answers questions; `teams` limits whose questions are triaged (default: **every** team, the product team included); escalate after N triages per handover |
| `[loop]` | `poll_seconds` 120, `session_idle_minutes` 20 (no stream event for that long ends the session), `session_max_minutes` 180 (maximum duration; the old `session_timeout_minutes` is accepted as this; both count awake time only; for a work session a checkpoint, see **Limit check**), `limit_check_minutes` 60 (positive: extension when the limit check finds the session progressing), `limit_checks` 3 (integer ≥ 0: limit checks per session, so a healthy work session runs up to 180 + 3 × 60 = 360 min; 0 turns them off), `wrap_up_minutes` 15 (≥ 0: grace period of the wrap-up at a work session's last time limit, see **Wrap-up**; 0 turns the wrap-up off and such a session is cut at its deadline), `until_strict` false (a boolean: the default of `--until-strict`, so a run given `--until` ends on time; no effect without `--until`; `--no-until-strict` turns it off for one run; see **Pause / stop**), `wake_grace_minutes` 3 (positive: after the computer wakes, a session with no stream line for that long is ended as `interrupted` and resumed), `no_progress_limit` 2, `usage_pause_percent` 90 (integer 1–100: no new step while a usage window not yet reset is used at least this much; 100 turns the prediction off; `run --budget-5h` / `--budget-7d` replace it per window for one run), `usage_backoff_minutes` 30 (doubling up to `usage_backoff_max_minutes` 300; only when a usage-limit hit has no known reset time), `idle_ask` false, `idle_reask_minutes` 60 (integer ≥ 0: awake minutes since the last session after which an idle ask that returned `handed_over` or `none` is repeated without hub activity; sleeps do not count; 0 asks again only on hub activity; see **Idle ask**), `keep_awake` `"on"` (`"off"`, `"on"` or a daily range `"HH:MM-HH:MM"`: when a run keeps the computer from sleeping on its own; `"off"` lets the computer sleep; not a moment, which applies to one run only; `--keep-awake` replaces it for one run, see **Keep awake**), `parallel_sessions` 1 (integer ≥ 1: sessions at once, at most one per repository and handover; above 1 needs an `ho` with the hub lock; see **Parallel sessions**) |
| `[goal]` `max_sessions`, `max_hours` | optional limits of a goal run, **not set by default** (no session limit, no duration limit): a number of sessions (every session counts: work, triage consultation, goal check) and hours of awake time (usage-limit waits count, sleeps of the computer do not); `0` = no limit, a negative value is refused (at start and by `check`); `--max-sessions` / `--max-hours` replace them for one run (`--max-sessions 0` lifts a configured limit) |

A broken config (missing value, missing repository path, `ho` / `claude` not found) exits with code 2 and names the problem.
An unexpected error inside a command is never silent: the command prints
`radark: internal error in <command>: <type>: <message>` and the traceback on standard error, and exits with code 1.

### Compatibility of `ho`

`run`, `once`, `dry-run` and `plan` first run the configured `ho` with `--version --json` (environment: `HO_HUB`
set, no `HO_TEAM`; 60 s limit), before any other hub command, lock, log event or session. The answer
`{"schema_version": 1, "version": "0.2.0", "contract": 1}` gives the package version and the **JSON contract**
version (radark-handover bumps it only for removed or renamed fields, changed types or meanings, or changed exit
codes). The engine supports contract **1**: the constant `SUPPORTED_HO_CONTRACTS` in `radark/hub.py` (a tuple, so
one engine release can accept two contracts during a migration). A compatible `ho` adds the start line
`ho: 0.2.0 (contract 1)` right after `Claude Code: ...` (`plan` prints no summary). The `Claude Code:` line ends with
the login state after `; ` (`logged in`, `NOT logged in - ...` or `login state unknown (...)`), from one read-only
`claude auth status --json` per start (10 s limit, no session, no tokens; only its `loggedIn` field is read); it is
a warning only and changes no exit code. `escalations`, `clear`, `keep`
and `note` do not use the hub and skip the check. `python -m radark --version` reports the same needed contract and
the `ho` found on `PATH` (10 s limit, no configuration read) without stopping: it always exits 0.

The `ho` a release installs is the `radark-handover` tag pinned in `pyproject.toml`. The table
`HO_RELEASE_CONTRACTS` in `radark/hub.py` maps each known tag to its contract, and the offline test
`radark/tests/test_ho_pin.py` fails when the pinned tag is not in the table or its contract is not in
`SUPPORTED_HO_CONTRACTS`, so a release cannot pin an incompatible `ho` (release steps: README "Development").

Otherwise the dispatcher prints one line on stderr and exits with code **2**:

| Case | Message (abridged) | What to do |
|---|---|---|
| `ho` not found | `Configuration error: '<cmd>' (ho) was not found. This radark-factory needs an ho with JSON contract 1: ...` (`ho incompatible: ho not found: cannot start ...` when the file exists but cannot be started) | install radark-handover, or fix `ho` in the configuration file (the message names it) |
| too old | `ho incompatible: ho '<cmd>' has no --version (exit 1): it is older than this radark-factory supports. Found: no version; needed: JSON contract 1. ...` | install a radark-handover release that has `ho --version` |
| no answer | `ho incompatible: ho '<cmd>' did not answer '--version --json' within 60 s. ...` | check the `ho` installation |
| other contract | `ho incompatible: ho '<cmd>' is version 0.9.0 with JSON contract 2; this radark-factory needs contract 1. Install a radark-handover release with contract 1, or a radark-factory release that supports contract 2.` | install matching releases |

radark-factory and radark-handover are upgraded together: a release of one that changes the contract needs the
matching release of the other.

With `parallel_sessions` above 1, `run`, `once` and `dry-run` also need the **hub lock**: the answer must list
`"hub-lock"` in `features` (`{"schema_version": 1, "version": "0.2.0", "contract": 1, "features": ["hub-lock"]}`),
meaning that `ho` serialises its hub writes and `sync` with an OS lock on `<hub>/.ho.lock`. Otherwise the dispatcher
exits with code 2 before the run lock and any session: `ho incompatible: ho 0.2.0 (contract 1) does not report the
hub lock (...); parallel_sessions = 2 needs it, ... Install a radark-handover release with the hub lock, or set
[loop] parallel_sessions = 1.` `plan` and `parallel_sessions = 1` do not need it.

### Parallel sessions

`[loop] parallel_sessions` (default 1) is how many sessions run at once. With 1 the dispatcher runs one session at a
time, as before. With more, while a place is free, it starts the next owner-answer resume or candidate (same order as
**Selection**) whose **repository and handover have no running session**; two teams that share one repository count
as one. Items held while they wait for another team's result stay held, so dependent work never runs in parallel.
A limit check and a triage consultation run next to the session they serve and do not take a place.

- **Workers:** each session runs in its own worker thread to its end (limit check, wrap-up, triage, escalation,
  review hand-off, after-session update); state, run log, console and goal record are written under one lock, whole
  lines only. One runner per team.
- **Run control:** `PAUSE`, `STOP`, a wrap-up on demand (`wrap-up`), `--until`, the usage budget, the usage hold, a usage-limit back-off, the goal
  run's limits and Ctrl+C stop **new** starts; the running sessions finish and are processed, and the run ends after
  the last one (`No new session (<why>); waiting for N running sessions.`). A usage-limit hit of one session sets the
  back-off for new starts; the other session goes on. Ctrl+C twice ends every running session (`interrupted`, cause
  owner). `once` runs one session.
- **Whole-hub steps:** the idle ask and the goal check may run next to running work when a place is free, nothing
  else can use it and the product team's repository is free, each when it is due by its own rule. Their prompt then
  names the work in progress (`Work in progress right now (other sessions are working on it): <team> <handover>
  "<title>" (<phase>); ... Hand over or start only work that does not depend on these results and does not touch
  these handovers or the changes they work on; do not report them as stalled.`). A goal check is not repeated while
  sessions run and the hub has not changed since; such a check does not count toward the `stalled` rule. A goal
  verdict `complete` or `blocked` ends the run after the running sessions.
- **Console:** start lines show `(N running)` when more than one session runs; end lines always name team, phase
  and handover (or the step).
- **Isolation:** every process a session starts ends with it, also background processes detached from their parent
  and after a normal end (a Windows job object with kill-on-close; a process group elsewhere; the process tree only
  when a job cannot be made, logged once as `job_object_unavailable`). Each session keeps its temp directory
  `<run_dir>/tmp/<team>/`. Every session gets `HARNESS_PARALLEL_SESSIONS` (the setting, also 1); with more than one,
  every work prompt adds: *Another team may be working on this computer at the same time. Stop only processes you
  started yourself, by their ID (never by name or image, never "all node" or "any playwright"); use no fixed shared
  ports or paths outside your repository and your temp directory; expect runs to be slower than usual.*
- **State and recovery:** `state.json` keeps one running record per session (`meta.running` keyed by session ID; a
  single record of an earlier version is read as one); a restart recovers each.
- **dry-run** adds `In parallel (parallel_sessions = N): <team> <phase> <handover>; ...` or `In parallel: nothing
  else can start (<why>)`; `plan` stays a sequential prediction. The prompt `dry-run` prints is exactly the prompt
  the session would get (the same helper builds both), so it ends with the parallel note (and the test-slot note);
  printing it changes no state.
- **Back to one session:** set `parallel_sessions = 1` (or remove it).

### Several pipelines on one computer

Several pipelines (each its own configuration file and run directory, possibly different hubs and `ho` installs; here
`pipeline-a` and `pipeline-b`) may run at once on one computer under one OS user. They share one Claude account,
so the dispatcher coordinates them through a **machine directory**: `RADARK_MACHINE_DIR` when set, otherwise
`%LOCALAPPDATA%\radark\machine` on Windows and `${XDG_STATE_HOME:-~/.local/state}/radark/machine` elsewhere
(created on first use). It must be writable and lie outside every run directory and team repository; otherwise
`run`, `once` and `dry-run` exit with code 2 (`Machine error: ...`). Set `RADARK_MACHINE_DIR` to separate pipelines
on purpose (for example two Claude accounts: they then share nothing); keep it on a local disk (OS file locks on a
network or synced folder may not work).

- **Machine limits** (`machine.toml` in the machine directory; write it with
  `python -m radark example-config --machine -o <machine directory>/machine.toml`; the example is
  [examples/machine.toml.example](examples/machine.toml.example)): `[machine] sessions`
  (default 2) caps the Claude Code sessions of all pipelines together, `test_runs` (default 1) the full test runs
  through `radark-test-slot`. A value that is not an integer of at least 1 is refused at start (exit 2, naming the file
  and key); a change applies at the next slot request (an invalid one read later keeps the last valid limits, with one
  `!` line and `machine_config_invalid`).
- **Session limit:** before a work session, an owner-answer resume, an idle ask or a goal check a pipeline takes a
  machine session slot besides its own `parallel_sessions` place, and keeps it until the step has been processed
  (limit checks and triage consultations take none). With no free slot it starts nothing and prints once
  `machine limit: 2 sessions running in other pipelines` (or `machine limit: 2 sessions running (1 in this pipeline,
  1 in other pipelines)`), logs `machine_wait`, checks again at least every 30 s (STOP, PAUSE, `--until`, Ctrl+C
  work as usual; the wait is no stall and no empty goal check; `once` waits too), then prints `machine slot free -
  starting` and logs `machine_wait_end`. Alone with `parallel_sessions` up to the limit, a pipeline never waits.
- **Shared usage:** every usage reading of any pipeline's session goes to `usage.json` in the machine directory as
  soon as it is read; the usage hold, `--budget-5h` / `--budget-7d` (still per run), dry-run and `status` use, per
  window, the newest reading of the shared record and the pipeline's own. A usage-limit hit in one pipeline holds new
  starts in all of them until the reset (or the back-off end when no reset is known): `! Usage limit hit: five_hour
  resets 15:30 (local), waiting 42 min (hit in another pipeline).` Running sessions are not stopped; the other
  pipeline's own back-off doubling is unchanged. When the shared record stays locked for 10 s the pipeline uses its own
  reading (one `machine_usage_unavailable` line).
- **Test-run limit:** `python -m radark test-slot [--] <command> [args...]` (in sessions also `radark-test-slot
  <command>`, on `PATH` from `<run_dir>/bin`, and `HARNESS_TEST_SLOT`) waits for a free test-run slot, printing
  `radark-test-slot: waiting - 1 test run in progress on this computer` at once and every minute, runs the command,
  and exits with its exit code (127 when it cannot start). Inside such a command (`HARNESS_TEST_SLOT_HELD`) a nested
  call runs at once. The wrapper calls the dispatcher's own Python with `-P`, so the installed release runs, not a
  `radark` folder of the session's repository. When `parallel_sessions` is above 1 or another pipeline runs, work
  prompts add: *Several sessions may run on this computer now. Run a full test suite as `radark-test-slot <command>`
  ...* Teams can make it standing practice with a line in their `CLAUDE.md`: *Run the full test suite as
  `radark-test-slot <command>` when `HARNESS_TEST_SLOT` is set; single quick tests do not need it.* The wait counts
  toward the agent's Bash timeout; long suites are best run in the background.
- **One repository, one pipeline:** `run` / `once` claim every team repository (resolved path; letter case does not
  matter on Windows; two teams of one configuration may share one). A repository claimed by another running pipeline
  stops the start (exit 2): `Repository <path> is in use by another running pipeline (<config path>, PID <pid>); not
  starting. Remove it from one of the configurations or stop that pipeline.` `dry-run` and `status` only show it
  (`! repository <path> is in use by another running pipeline (<config path>); run would refuse`).
- **Crash safety:** every claim (pipeline, repository, session slot, test-run slot, usage update) is an OS file lock,
  released by the OS when the process ends in any way; the JSON records next to the locks are informative only and
  removed when their lock is free. A killed pipeline never blocks another one.
- **Keep awake:** each pipeline keeps its own request; Windows keeps the computer awake while any process holds one,
  so `pipeline-a` ending does not end `pipeline-b`'s request. Sleep watch and wake grace stay per pipeline.
- **Visibility:** `run` / `once` print `Machine: <dir> - limits 2 sessions, 1 test run` and `Other pipeline running:
  <config path> (1 session running)` per other pipeline; `dry-run` prints the same, any repository conflict and
  `Machine slot: free` or `Machine slot: none free (2 running in other pipelines) - would wait`. `python -m radark
  [--config FILE] status` (read-only, not blocked by a running pipeline, `--config` only for the conflict
  part) prints the machine directory, the limits (exit 2 for an invalid `machine.toml`), the running pipelines
  (configuration path, PID, start, sessions running), the slots in use, the shared usage and hold, and this
  configuration's repository conflicts. Of another pipeline only its configuration path, PID, start time and session
  count are shown.

- **Pipeline registry** (`pipelines.json` in the machine directory, changed under `pipelines.lock`): `run`, `once`
  and `dry-run` record the resolved configuration path, the pipeline name (the optional top-level `name` of the
  configuration, else the run directory's parent folder) and the last-seen time; `plan`, `status` and the other
  commands do not. It holds configuration paths only, never a hub path. A registry that cannot be read or written is
  one `!` line and never stops the run; a corrupt file counts as empty and is replaced on the next write. The owner
  cockpit (`python -m radark cockpit`, see "Cockpit" in the top-level README) lists these pipelines;
  `cockpit --forget FILE` removes an entry. `[cockpit] port` in `machine.toml` (1-65535, default 7391) is read by
  `cockpit` only.

### Workflow profiles

The work process of a team is a setting: a **workflow profile** names a team's phases, its prompt texts and the
checks the dispatcher makes after a session.

```toml
[workflow]
profile = "openspec"   # default for every team; built-in: openspec, plain
dir = "workflows"      # profile directory, relative to the configuration file (default "workflows"; may be absent)

[[teams]]
id = "backend"
repo = 'D:\work\backend'
kind = "technical"
profile = "plain"      # optional: this team's profile
```

Without any of these settings every team runs on `openspec`, exactly as before. An unknown profile, a `dir` given
explicitly that does not exist, or a broken profile (a missing prompt template, an undocumented template variable,
an invalid `profile.toml`) stops `run`, `once` and `dry-run` with exit code 2 and a message naming the team, the
profile and the problem, before any session. The start lines and `dry-run` show each team's profile in the team
list (`  backend                technical plain     D:\work\backend`) and, when a profile directory is in use, a line
`Workflow profiles: <dir> (overrides: plain/apply.md; user-defined: spec-kit)`.

**Built-in profiles**

- `openspec` (default): spec-driven work with OpenSpec. Phases propose → apply → (the author's review) → archive;
  propose must create a change in `openspec/changes/` that cites the handover (or name it with a `CHANGE:` line);
  progress also counts checked tasks in the change's `tasks.md`, and in apply commits count only when they change a
  file outside the change's own folder; archive is done when the change's folder is gone.
- `plain`: no spec-driven process. A technical team gets **one work session per handover**, shown as `apply`: read
  and acknowledge the handover, do the task, test it, commit locally, report with `ho done`. No propose and no archive
  session, no change folder. Progress is new commits anywhere in the repository or the team's hub activity on the
  handover (the no-progress limit, stall escalation and the one-session-per-return rule work as for `openspec`);
  after the author closes the handover the item is finished without a session (log event `closed_without_archive`,
  console line `<team> <ID>: closed by the author; finished (profile plain has no archive phase)`). A return gives one
  more apply session that quotes the return comment; a wrap-up at the time limit asks for `ho done` with a
  `Left:` line.

Choose `plain` for a team without a spec-driven process, or for a pipeline of small and routine tasks (one-line
fixes, version bumps, archive-only work) where a propose session costs more than it brings. A product team uses only
its profile's `act`, `review` and standing-rule texts; its kind decides its phase, as before.

**Overriding prompts.** A file `<dir>/<profile>/<template>.md` replaces that template of a built-in profile for every
team on it; the other templates stay built-in. Templates: `propose`, `apply` (a new handover), `apply-returned` (a
handover returned to the team), `review`, `archive`, `act`, `wrap-up-apply` (the end of the wrap-up text of an apply
session at its time limit) and `standing-rule` (the "you are run unattended" rule at the end of every item prompt).
An optional template `review-focus` (never required, not shipped by the built-in profiles) is the review focus of a
reviewer team on that profile that sets neither `review_focus` nor `review_focus_file` (see **Reviewer team**).
The built-in texts are in `radark/workflows/<profile>/` of the installed package; copy one as a start. A directory
named like a built-in profile holds only overrides: a `profile.toml` there, or a `.md` file that is not a template
name, is refused. The core adds the parts that do not depend on the profile itself: the `Handover <ID> ("<title>").
Phase: <phase>.` head, the review's denial and time-limit notes, the goal or no-goal block, the parallel and
test-slot notes, and the long-wait and denial rules of the system prompt.

**Defining a profile.** A directory `<dir>/<name>/` with a `profile.toml` defines the profile `<name>` (not a
built-in name):

```toml
phases = ["propose", "apply", "archive"]   # apply is required; propose and archive are optional
noun = "spec"                               # how texts name the item's artefact (default "task")
artefact_label = "spec"                     # default = noun; used in consult and escalation texts
finished_words = "archived specs"           # the goal check's "finished so far" (default "finished tasks")
based_on = "openspec"                       # optional: templates not in this directory come from this built-in
artifact_dir = "specs/{name}"               # required with propose or archive; one {name} in the last segment

[closing]                                   # optional: each phase's closing sentence ($closing)
propose = "End your final message with one line `CHANGE: <name>` naming the spec you created."
```

Unknown keys are refused. The profile needs a template for `apply`, `apply-returned`, `wrap-up-apply`, `review`,
`act` and `standing-rule`, plus `propose` and `archive` when it declares them: in its directory, or from `based_on`.
Closing sentences not given come from `based_on`, then from `plain`. Checks:

- with `artifact_dir`: propose produced its artefact when the session ends with a `CHANGE: <name>` line or a
  directory matching the pattern cites the handover ID (newest first); apply commits count as progress only when they
  change a file outside that directory, and checked boxes in its `tasks.md` count; archive is done when the directory
  is gone;
- without `artifact_dir`: the `plain` checks; such a profile must not declare propose or archive.

### Template variables

Templates are [`string.Template`](https://docs.python.org/3/library/string.html#template-strings) texts: `$name` or
`${name}` is replaced, `$$` is a literal `$`; any other `$name` is refused at start. A file's single trailing newline
is dropped. Every variable is a string, empty when it does not apply:

| Variable | Value |
|---|---|
| `$handover` | the handover ID |
| `$title` | the handover's title |
| `$phase` | the phase: `propose`, `apply`, `review`, `archive` or `act` |
| `$team` | the team the session works for |
| `$expects` | the handover's expected action (`done`, `response`, `ack`; `see the handover` when unknown) |
| `$change` | the item's recorded artefact name (the change), empty if none |
| `$change_ref` | how the prompt names the artefact: ``the OpenSpec change `add-x` `` or ``the OpenSpec change in `openspec/changes/` that cites <ID> (find it first)`` for `openspec`; the profile's `artefact_label` and `artifact_dir` for a user profile |
| `$return_comment` | the author's return comment, each line quoted with `> ` (`> (no comment)` when empty); empty for a new handover |
| `$hub_sync` | ``Start and end with `ho sync`. `` (with the trailing space) |
| `$closing` | the phase's closing sentence from the profile's `[closing]` (not usable inside a closing sentence) |
| `$apply_no_archive` | the `openspec` rule that apply must not archive the change or sync its specs |
| `$apply_local_todo` | the rule to name changed local TODO entries on a `Local TODO:` line of the `ho done` summary |
| `$blocked_note` | how a worker that only waits stops, the team-decides rule and the `BLOCKED: owner — …` line |
| `$review_local_todo` | the reviewer's rule for `Local TODO:` lines in a result |
| `$team_decides` | the team-decides rule alone (part of `$blocked_note`) |
| `$noun` | the profile's noun (`change` for `openspec`, `task` for `plain`) |

## Commands

```
python -m radark --version                              # engine version and the ho it needs (no configuration read)
python -m radark [--config FILE] run                   # loop until STOP / Ctrl+C
python -m radark run --goal goal.md [--max-sessions N] [--max-hours H] [--no-wait]   # goal run: work the goal to an end, report
python -m radark note "<text>"                          # append a timestamped note to the goal run's file (no lock)
python -m radark wrap-up [--within MIN]                 # ask the running run to wrap up now (see Pause / stop)
python -m radark run --once   |  once                   # one work item (session + any triage), then exit
python -m radark run [--budget-5h PCT] [--budget-7d PCT] # this run only: end once a window is used PCT % (see Usage guard)
python -m radark run --until 07:00                      # this run only: start no new step from 07:00 on (see Pause / stop)
python -m radark run --until 07:00 --until-strict       # ... and stop running sessions too: wrap up at 07:00, stopped by 07:15
python -m radark run --keep-awake [WHEN]               # this run only: keep the computer from sleeping on its own (see Keep awake)
python -m radark run --dry-run | dry-run                # read the hub, print the plan and owner answers; no session, no writes
python -m radark plan [--steps N] [--goal FILE] [--max-sessions N]   # the next N steps (default 5) if every step succeeds
python -m radark check                                  # read the configuration only: problems (exit 2), teams, review cycle
python -m radark status                                 # machine directory, limits, other pipelines, slots, shared usage
python -m radark test-slot [--] <command...>            # run a full test suite holding a machine test-run slot
python -m radark escalations                            # escalated and stalled items with reasons
python -m radark clear <ID>                             # make an item selectable again (after you answered it)
python -m radark keep <ID> [--team <id>] [--off]        # next phases resume the previous session
python -m radark cockpit [--port N] [--config FILE]... [--no-browser] [--forget FILE]   # the owner's local page (README "Cockpit")
python -m radark example-config [--machine] [-o FILE [--force]] [--path]   # print / write the example radark.toml (machine.toml)
```

**Cockpit server** (`radark/cockpit.py`, page `radark/cockpit_page.html`, History in `radark/cockpit_history.py`,
Now in `radark/cockpit_now.py`):
`GET /` (the page), `GET /api/health`, `GET /api/items` (owner items), `GET /api/item?hub_key=&id=` (one item with
its text), `GET /api/history?pipeline=<name>&period=last-run|24h|7d|all` (the History; default `last-run`, any other
period is refused with 400; JSON `period`, `pipeline`, `now`, `pipelines[]` (name, log `ok | missing | error`,
skipped lines, since, hub_error), `summary` (handovers, sessions, working_s, accepted, other_sessions, other_s),
`rows[]` (pipeline, id, title, teams, first_start, last_end, working_s, wall_s, result, escalated, running,
sessions[]: phase, team, start, end, duration_s, outcome, running, denials, escalations, session); no path, prompt or
session result text), `GET /api/now` (the Now tab; JSON `now`, `machine` (slots_used, slots_limit, running,
other_instances, unknown_instances, note), `pipelines[]` (name, state `running | not running | unknown`, message, log,
instances[]: pid, started, sessions; goal (name, started) or null; last_goal; running[]: team, handover, title, phase,
start, elapsed_s, state `running | interrupted`; last_event, last_session, last_start, last_stop, hub_error); no path,
prompt or result text), `POST /api/action`, `POST /api/forget`. Now decides liveness with
`machine.probe_readonly(lock)`: it opens an instance lock without creating it and tries the OS lock for an instant,
removing nothing (unlike `machine.probe`, the dispatcher's cleanup); instances match a pipeline by normalized
configuration path, else run directory; slots in use are the sum of the live instance records' `sessions`; a goal run
is shown only while `goal.json` is `running` with the PID of a live instance; the hub list is reused for 30 s.
In the History a `session_end` closes the oldest open `session_start` of the same team, handover and phase; `interrupted` and a later `dispatcher_start` close open sessions;
lines that are not JSON objects (a half-written last line) are skipped; parsed logs are reused while a file's size
and modification time are unchanged.

**Plan:** `plan` predicts the order of the next steps; `dry-run` shows the first one in detail (prompt included).
It reads the same snapshot as `dry-run` (inboxes, `ho show`, state records, holds, owner answers, carried goal
guidance), picks every step with the real selection rule, and after each step assumes its successful outcome on an
in-memory copy: propose → apply, apply / act → the team's part finished as `expects` asks (and the author's review
once every recipient is finished, or a note that the handover waits for an author the dispatcher does not run),
review → closed, archive → archived. Each assumed outcome is the newest hub activity. Like `dry-run` it takes no
lock and writes nothing: no hub, state, `goal.json`, `runs.jsonl` or `console.log`. Pass the same `--goal` and
`--max-sessions` you will `run` with: with `--goal` an empty hub ends in a goal check, without it in the idle state;
`--max-sessions` (goal runs only; default `[goal] max_sessions`, none when not set; `0` lifts a configured limit;
refused with exit code 2 without `--goal`) marks the
step after which the run would end, when that step is among the predicted ones: a goal plan predicts only its opening
goal check, which counts as a session, so the line appears for a limit of 1 only (never without a limit). It stops
early, and says why, at a goal check, at the idle state, or when the first step is a resume with the owner's answer or
a goal check for guidance the product team has not received. Every output ends with what it cannot know: returns,
escalations and triage, permission denials, failing checks, new handovers a session sends, a goal check's verdict.

```
Plan (if every step succeeds):
  1. product      goal check
  --max-sessions 1 ends the run here
Stops: every goal run opens with a goal check of the product team; the next steps depend on its verdict.
Assumes: reviews accept the work; no question escalates or goes to triage; no permission is denied; checks pass; …
```

**Pause / stop:** create `<run_dir>/PAUSE` (the running session finishes, no new one starts until the file is
removed) or `<run_dir>/STOP` (exit cleanly between sessions; with parallel sessions the running ones finish first).
`STOP` works once: the run that ends on it removes the file (`STOP file found; removed it, exiting.`, run-log event
`stop` with `consumed`), so the next run starts as usual; while running sessions finish, the file stays and `status`
shows `STOP requested at 22:09: no new step starts; the run ends after the running sessions.` A `STOP` or `WRAP_UP`
file present when a run starts (`run`, `run --once`, `once`, `run --goal`) is never removed by the dispatcher and
never obeyed silently: the start names it (`STOP from 2026-11-27 22:09 found - left from an earlier run? Not
starting; the file stays. Delete <run_dir>/STOP to run.`, run-log event `stop_signal_left`) and ends before its first
step (exit 0); delete the file to run. `dry-run` prints the same line (`Would not start:`) before its usual output,
and `status` without a running run says `A STOP file from 2026-11-27 22:09 exists but no run is running; the next
run will not start until you delete it.` To stop at a time on the clock, start the run with
`--until WHEN` (`run`, `run --once`, `run --goal`, `dry-run`): `HH:MM` is the next such moment (today, or tomorrow
if it has passed or is the current minute), `YYYY-MM-DD HH:MM` (or `YYYY-MM-DDTHH:MM`) a full date and time; local
wall-clock time, so time the computer sleeps counts (unlike `--max-hours`, which counts awake time). From that moment
no new step starts and the run ends (exit 0; a goal run ends with `limit`); a session running at that moment finishes
first, which can be up to `session_max_minutes` later (a work session extended by its limit checks: longer). The
first time the end time passes while a session runs, the console (and `console.log`) says so once per run: `Note: the
end time 12:00 has passed; the running session finishes. To end on time, use --until-strict.` (`end_time_passed` in
`runs.jsonl`). With `--until-strict` (or `[loop] until_strict = true`; `--no-until-strict` turns that off for one
run) the end time holds: at the end time every running work session is stopped and at once resumed with an end-time
wrap-up prompt, limited to `wrap_up_minutes` (see **Wrap-up**); no limit check runs and no extension is given after
the end time; every other session (wrap-up, triage consultation, limit check, goal check, idle ask) is stopped at the
end time plus `wrap_up_minutes`. So the run ends by the end time plus `wrap_up_minutes` at the latest (with
`wrap_up_minutes = 0`: work sessions are stopped at the end time, without a wrap-up). A stopped session is
`interrupted` with the cause `end_time` (not an error, not "no progress") and the item's next session, in a later
run, resumes it in its own context. `--until-strict` / `--no-until-strict` without `--until` is refused (exit 2).

**Wrap up on demand:** to end a run started without an end time, without killing the command a session is running,
run `python -m radark [--config FILE] wrap-up [--within MIN]` while the run runs (or create `<run_dir>/WRAP_UP` by
hand: a request without a limit). The command writes `WRAP_UP` (`{"requested": <UTC time>, "within_minutes": MIN |
null}`) and prints `Wrap-up requested at 14:05: running sessions finish their current tool call, save their work and
stop; no new step starts.`; without a live dispatcher of that configuration it writes nothing and exits 1 (`No run
is running for this configuration; nothing to wrap up.`); `--within` must be above 0 (else exit 2); a request
already pending is kept (`A wrap-up was already requested at 14:05.`; to change `--within`, remove the file first).
Once the dispatcher sees the file (between steps, during every wait, and about once a second while sessions run):
no new step starts, a wait (poll, `PAUSE`, usage wait, back-off) ends, and every running work session gets the
wrap-up text right **after the tool call it is in** has returned (a `PostToolUse` hook adds it to the session's
context; a session that ends its turn first gets it from the `Stop` hook instead of the "continue" nudge). The text
asks it to start no new work, wait for a command it started (also in the background) and use its result, commit
what works, for apply check off finished tasks and write the open ones under `Left for a later run` in `tasks.md`,
and not to report the handover done unless the phase is complete (see **Wrap-up**). The running command is never
killed by the request itself. The run ends after the last session (exit 0; a goal run ends `stopped`) and removes
`WRAP_UP`; `STOP` at the same time wins. A `WRAP_UP` file found when a run starts is named with its request time and
left in place, and the run ends before its first step, as for `STOP` (see **Pause / stop**). `status` shows a pending request
(`Wrap-up requested at 14:05 (within 30 min): the running sessions are wrapping up; the run ends after them.`), and
the cockpit's Now card `wrap-up pending since 14:05`.
By default the run keeps the computer awake until it really ends, including that session (see **Keep awake**). Waits without a session (idle poll, `PAUSE`, usage wait,
back-off) end at the moment. The start line says `Run ends at 07:00 tomorrow (2026-10-30), in 8 h 50 min (running
sessions finish first)`, or with a strict end time `Run ends at 12:00 today, in 118 min (strict: running sessions
wrap up at 12:00, stopped by 12:15)` (`(strict: running sessions stop at 12:00)` with `wrap_up_minutes = 0`)
(`run_until` in `runs.jsonl` with `strict`; the end logs `run_until_reached`). The end time applies to that one run and is not
stored. An unreadable value or a full date and time in the past is refused (exit 2) before any session. To check:
`python -m radark run --until 07:00 --dry-run` prints `Would end: ...` with the same mode. Ctrl+C during a session: first press finishes
the session and exits, second press ends the session (process tree, outcome `interrupted`, cause owner) and
exits; the next start resumes that session in its own context. A second dispatcher on the same
run directory is refused by `<run_dir>/lock` (a stale lock from a dead PID is replaced with a warning).

**Keep awake:** by default the dispatcher keeps the computer awake for the whole run and says so at the start
(`Keep awake: whole run (default; --keep-awake off lets the computer sleep)`); `--keep-awake off` (one run) or
`[loop] keep_awake = "off"` lets Windows put it to sleep as its power plan says (a session it interrupts is resumed
after the wake). Before change keep-awake-by-default the default was `off`. `--keep-awake WHEN` (`run`, `run --once`,
`run --goal`, `dry-run`) sets for one run when the computer is kept from going to sleep on its own: `off` (never), `on`
or the bare flag (the whole run), `HH:MM` / `YYYY-MM-DD HH:MM` (from the start until that moment, the same forms as
`--until`; after it the computer may sleep while the run goes on), or a daily range `HH:MM-HH:MM` such as
`08:00-23:00` (a range whose end is earlier than its start crosses midnight: `22:00-02:00`). `[loop] keep_awake` sets
the default (`off`, `on` or a range; without it, the whole run); the option replaces it. With an end time (`--until`), a moment at or after it
means the whole run: `--until 12:00 --keep-awake 12:00` (or `13:00`) keeps the computer awake until the run really
ends, including a session that finishes after 12:00, the same as the bare flag; a moment before the end time keeps its
meaning (the computer may sleep after it while the run goes on). A range is checked every 30 s, so keeping awake starts
and stops within 30 s of an edge; the dispatcher cannot wake a sleeping computer, so a range that starts during a sleep
takes effect after the next wake. Only idle sleep is blocked: Sleep in the Start menu, the power button, the lid action
and a low battery still put the computer to sleep. To keep working with the lid closed, set "When I close the lid" to
"Do nothing" in the power options. The display still turns off as the power plan says; on the owner's laptop (Modern Standby) the computer stayed awake with the display off when plugged in (not checked on battery).

**Screen off for the night:** `npm run screen-off` (`scripts/screen-off.ps1`) covers every monitor with a black
window and hides the cursor; a key press, a click or a mouse move brings the screen back. The power plan's display
timeout then turns the panel off. While keeping awake holds (the default), the computer does not sleep: Windows logs this display-off as
Kernel-Power 506 "entering Modern Standby, Reason: Idle Timeout", but the processes go on (owner's laptop,
2026-11-08: no gap between real and awake time, no sleep line). With keeping awake turned off (`--keep-awake off`, or outside a moment or range) the
computer may enter standby as its power plan says. Do not turn the monitor off with `SC_MONITORPOWER` (the older version of the script, or
similar tools): on Modern Standby Windows handles it like the power button and the computer enters standby within
a minute, whatever keeps it awake. `SetThreadExecutionState` with `ES_SYSTEM_REQUIRED` (used), with
`ES_DISPLAY_REQUIRED` added, and a power request (`PowerSetRequest`, system and execution required) were all tested
against it and all failed (change harness-survive-sleep, D1).

The setting ends with the run (end of the work, a limit, `STOP`,
Ctrl+C, a closed window: Windows drops the request with the process) and is not stored. The start line says
`Keep awake: whole run (default; --keep-awake off lets the computer sleep)` without the option and `[loop]
keep_awake` (also with `--until` alone), `Keep awake: whole run` for an explicit `on`, `Keep awake: until 23:00 today, in 9 h 00 min`, `Keep awake: daily 08:00-23:00 (now: on)`
or, for a moment covered by the end time, `Keep awake: whole run (until 12:00 given, the run ends at 12:00)` (an end
on a later day reads `12:00 tomorrow` or `12:00 on 2026-11-20`)
(`keep_awake_setting` in `runs.jsonl`, with `mode` `on` and the given moment in `until` for the last one; a goal run's `goal_start` records `keep_awake`); each change during the run
prints `23:00  Keep awake ended; the computer may sleep.` or `08:00  Keep awake started.` and logs `keep_awake`.
`python -m radark dry-run` without the option prints `Would keep awake: whole run (default; --keep-awake off lets
the computer sleep)`, with `--keep-awake off` no keep-awake line; `dry-run --keep-awake 08:00-23:00` prints `Would keep awake: daily 08:00-23:00 (now: off, from
08:00)` outside the range; `dry-run --until 12:00 --keep-awake 12:00` prints `Would keep awake: whole run (until
12:00 given, the run ends at 12:00)`. An unreadable value is refused (exit 2) before any session. On a system other than
Windows a run with keeping awake set by the option or the configuration prints `! keeping the computer awake is not
available on this system` and goes on; with the default it prints nothing about it and goes on as with `off`.

## Running in a visible console (with Claude Code watching)

When a Claude Code session starts the dispatcher for you, its console is hidden. To see the output yourself while
the session keeps watching and steering the run, start the dispatcher in a window of its own:

```
Start-Process powershell -ArgumentList '-NoExit', '-Command', 'cd D:\work\my-factory; $env:PYTHONIOENCODING = \"utf-8\"; python -m radark run --goal .radark\goal.md --max-sessions 3'
```

The window shows the console lines and, at the end, the goal report and "Press any key to exit". Claude Code does
not need the window: it follows the run through the run directory (`runs.jsonl` for events, `goal.json` for the
goal run's status, `sessions/<run-id>.jsonl` for a session's full stream) and can wait for the end with a monitor
on `goal.json` (`status` other than `running`). Everything the window shows is also appended to `<run_dir>/console.log` (UTF-8,
a `==== <local time>  PID <pid>  <arguments>` header per start; `run` and `once` only, not `dry-run`), so Claude
Code sees the same lines, the goal report and any traceback with a `tail -f` on that file. `run`, `once` and
`dry-run` begin their start output with a static ASCII banner (`radark/banner.py`, RA DARK FACTORY over a factory;
printable ASCII, at most 80 columns, no switch to turn it off), printed only when the start passed its checks. Both of you steer the run through files: `PAUSE`, `STOP` and
`python -m radark note "<text>"`; Ctrl+C in the window is yours.

`run` and `once` turn off QuickEdit of their console window at start: in a classic Windows console a click in the
window starts a selection (the title shows "Select"), and while it lasts every console write blocks — the dispatcher
stops between sessions until Esc. To copy text from the window, use its menu: Edit → Mark.

## Console

The console is for following a run; `runs.jsonl` stays the precise record (UTC times, all fields). Each step prints
a start line (local time, team, phase, then the handover ID and its title, shortened to keep the line within about
110 characters; a long head puts the title on a second line) and an end line (outcome, a time limit's reason, the
duration). Steps without a work item name their kind: `goal check`, `idle ask`, `triage consultation`, `limit check`; resumes add
`owner answer`, `triage answer`, `resume after time limit` or `resume after interruption`. An interrupted session's
end line names the cause: `→ interrupted, computer slept (2 min)`, `owner` or `dispatcher stopped`. Problems are one line each, marked `!`, printed when
they happen: a session ended with an error and why (time limit, exit code, no result, hooks not loaded, Ctrl+C), a
session without progress (count against `no_progress_limit`), a question sent to product triage and its verdict, a
permission denial (and, when the session still completed its phase, `phase completed despite the permission denial
(PowerShell); not escalated`, or, when it ended with a decision request, `session ended with a decision request
despite the permission denial (PowerShell); not escalated`), a failed `ho` command, a goal check or idle ask without a valid verdict, escalations, stalls,
usage waits (an escalation names its reason, e.g. `! ESCALATED HO-… (backend): blocked on the owner: go-ahead for a
paid benchmark`; a session without progress whose commits changed only the change's own files ends with `(commits
changed only the change's own files)`), a sleep of the computer (`01:17–11:14`: when it went to sleep and woke, with the date when not today) and
a session found interrupted at start. Times are local `HH:MM`, `DD.MM HH:MM` when not today. Example (from a scripted test run; times and
durations made realistic):

```
22:24  app · propose · HO-20261024-jk90  "Add a health check endpoint to the backend API server (BL-…"
22:31  ! app HO-20261024-jk90: question for product triage: "Use a Map or a plain object for the cac…"
22:31  app · propose → question (7 min)
22:31  product · triage consultation · HO-20261024-jk90  "Add a health check endpoint to the bac…"
22:32  product · triage consultation → finished (48 s)
22:32  ! app HO-20261024-jk90: question went to product triage, verdict technical
22:32  app · propose · triage answer · HO-20261024-jk90  "Add a health check endpoint to the backen…"
23:08  app · propose · triage answer → finished (36 min)
23:08  app · propose · HO-20261024-k2m9  "Show the retry button on a failed upload"
23:33  app · propose → error, idle time limit (25 min)
23:33  ! app HO-20261024-k2m9: session ended with an error: idle time limit after 25 min
23:33  ! app HO-20261024-k2m9: no progress in this session (1 of 2 before the item stalls)
11:14  ! computer slept 01:17–11:14 (9 h 57 min) - not counted
11:17  product · review → interrupted, computer slept (5 min)
11:17  product · review · resume after interruption · HO-20261024-gh78  "Show the retry button on a fa…"
```

`·`, `→`, `…` and `–` are written only to a UTF-8 console (`$env:PYTHONIOENCODING = "utf-8"`); elsewhere they
become `-`, `->`, `...` and `-`, and characters the console cannot show are replaced, never an error.

## Goal run

`run --goal <file>` works a scope you describe to an end, without polling an idle hub. The file is your own
prompt in plain text or Markdown: which backlog work, what counts as done, and any guidelines (for example
"do not change the pricing page"). A missing or empty file, or `--goal` with `--once`, is refused (exit 2) before
any session.

- **Opening goal check:** every goal run starts with a goal check of the product team, before owner answers, work
  items, reviews and archives, even when work is waiting (`goal_check` with `cause: "opening"`), so the product team
  returns `paused` / `goal_work` for the order the goal states before any work starts. It also carries guidance not
  yet received (one session), counts toward `max_sessions` (when set) and not toward `stalled`; without a valid verdict the run
  goes on with the goal file's pauses; cut by the usage limit or interrupted, it runs again first.
- Work items run exactly as in a normal run. When no candidate is left, the product team (the `[triage]` team, else
  the first `product` team) gets a **goal check** instead of the idle ask: compare the goal with the hub, the backlog
  and the results, hand over the next goal item (one item per handover) or report the goal met or blocked. Verdict
  (`--json-schema`): `{status: complete | continue | blocked, reason, done: [..], left: [..]}`; `done` names the
  evidence (closed handovers, archived changes). A missing or malformed verdict counts as `continue` without new work.
- **Paused work and goal work.** A goal run starts or resumes **no session** for a *paused* handover while the goal
  runs: no new phase, review or archive, no resume after a time limit, an interruption, a wrap-up or a sleep, no
  denial retry, and no resume with an owner answer (the answer is kept and delivered by a later run, or once the
  pause is removed). A session already running when the pause appears is not cut; no step of the item follows it.
  Two ways to pause, both plain text:
  - you write a line `Paused: <full handover IDs>` in the goal file (after an optional `-` or `*` list mark, any
    case), e.g. `Paused: HO-20261130-cd34, HO-20261129-ef56`, or append one during the run with
    `python -m radark note "Paused: HO-20261130-cd34"`; deleting the line removes the pause before the next step;
  - the product team returns the optional lists `paused` (strings in the same syntax, without `Paused:`; a plain ID
    pauses it for the whole run) and `goal_work` (handover IDs) in its goal-check verdict; the latest valid verdict
    replaces its earlier lists, a verdict without a list keeps it.

  **Pause a team, and pauses that lift by themselves.** `Paused: team app[, backend] [except goal work]` holds every
  item of those teams that is **not goal work** (the team's goal work still runs; `except goal work` may be written and
  means the same); other teams' sessions on the same handover, goal checks and triage are not affected. Any pause may
  end with `until <condition>`, in the grammar of a session's `WAITING:` line: `<handover ID> closed`,
  `<handover ID> finished` (or `done`), `time <YYYY-MM-DD>T<HH:MM>` (local time), `goal check` (the next goal check
  ends). Examples: `Paused: team app until HO-20261203-cd34 closed` (app waits for backend's build task),
  `Paused: HO-20261203-ef56 until time 2026-12-04T09:00`, verdict `"HO-20261203-ef56 until goal check"`. IDs after
  `until` are the condition: neither paused nor goal work. Before each selection the dispatcher evaluates every
  active pause; when the condition holds it lifts the pause for the rest of the run (`HH:MM  pause lifted: team app
  (HO-20261203-cd34 closed)`, `goal_pause_lifted`), also at once when it already holds. A goal-file pause starts when
  its line is first seen and stays lifted while the line is unchanged; a verdict pause starts when its goal check
  ended and is replaced by the next verdict's list. A failing hub call keeps the pause for that check. An **invalid**
  condition (no known form, a short or unknown ID, a handover the pause itself holds) is reported once
  (`invalid pause condition (goal file): …; held without an end until it is fixed`, `goal_pause_invalid`) and in
  every goal-check prompt, and holds as a plain pause; a pause of an unknown team holds nothing. A condition that
  **goes wrong** (the awaited handover declined, or closed with an unfinished part) is not lifted: `pause went wrong:
  …`, `goal_pause_wrong`, and the next step is a goal check (`cause: "pause_wrong"`) that names it — the product team
  returns a new `paused` list for its own pause; a goal-file pause only you can change, so it may report `blocked`.

  Short IDs are not resolved. An item is **goal work** when its ID appears in the goal text outside `Paused:` lines,
  is in the verdict's `goal_work` list or in one of its `done` / `left` elements, or is a handover the product team
  sent during the run; a pause wins over every mention. An item the owner **wrapped up** (`wrap-up`, in this or an
  earlier run) is not resumed in a goal run unless it is goal work (a run without a goal resumes it as before).
  Goal-work candidates are picked before other candidates (each group in the usual order); when a goal-work session
  has ended since the last goal check and no goal-work candidate is left, the next step is a goal check, before any
  other work (`    goal work done: goal check before other work`, `goal_check` with `cause: "goal_work_done"`), so a
  `complete` verdict ends the run without starting other work; `continue` lets the other candidates run. Paused items
  are no candidates, so a goal check also runs when only paused work is left. Each skipped item gets one console line
  `HH:MM  skip app HO-… (apply): paused by goal` (`paused by goal until HO-… closed` with a condition, or `wrapped up
  by the owner, not goal work`) and one `goal_paused_skip` event (team, handover, phase, reason, source `goal file` /
  `goal check` / `wrap-up`, `until`, and `pause: "team app"` for a team pause), again only after it was runnable in
  between. The goal-check prompt lists the paused, goal-work and held items, the pauses with their conditions, the
  lifted, invalid and gone-wrong ones, explains the syntax and asks for the complete lists; `goal.json` records
  `paused` (ID → source), `goal_work` and `pauses` (key, source, target, until, since, state `active` / `lifted` /
  `invalid` / `wrong`, detail); `plan --goal` and `run --dry-run --goal` stop at the opening goal check and list the
  paused items and the pauses (`pause team app (except goal work) until HO-… closed since HH:MM (goal file)`) under
  `Paused by goal:`; `status` shows them for a running goal run; the report has a `Paused (not run)` section with
  conditions and a `Pauses lifted during the run` section. Nothing of this applies without a goal file.
- The goal text is added to every product-team prompt (act, review, triage consultation, goal check) before the
  standing rule; technical prompts are unchanged (they get the goal through the product team's handovers).
- **Steering:** edit the goal file or run `python -m radark note "<text>"` from a second console (it appends
  `## Note <local time>` and your text to the file named in `<run_dir>/goal.json`). The file is re-read between
  sessions; after a change the next session is a goal check that shows what was added (or says the text was edited)
  and asks the product team to adjust work in flight or keep the guidance for later. An emptied or unreadable file
  keeps the last good text (`goal_unreadable` warning). Guidance the product team has not received when a run ends
  (a note between runs, or one added late in a run that hit its limit) carries over: the next run on the same goal
  file starts with that goal check, before any other work (`goal_guidance_carried`). A run on another goal file, or
  the first run on a file, takes the whole text as already seen.
- **No cap by default:** a goal run has no session limit and no duration limit unless you set one
  (`--max-sessions N`, `--max-hours H`, or `[goal] max_sessions` / `max_hours`; `0` = no limit, so
  `--max-sessions 0` lifts a configured limit for one run; a negative value is refused with exit code 2). It runs as
  long as it is useful and ends on `complete` / `blocked` / `stalled`, `--until`, `STOP`, a wrap-up, or the usage
  guard and budget. The start line says `Goal run: goal.md (no session limit, no duration limit)`, or
  `(at most 3 sessions, 2 h)`, `(at most 3 sessions, no duration limit)`, `(no session limit, at most 2 h)`.
- **End:** `complete` (exit 0), `blocked` (4), `stalled` (5: two goal checks in a row with `continue` and no new hub
  activity, or **three goal checks in a row with no other session between them**, whatever their verdicts and hub
  activity — the opening check counts, any other session starts the count again, a check that ran next to running
  work is not counted; reason `3 goal checks in a row ran with no other session between them`), `limit` (6:
  `max_sessions` or `max_hours` of awake time when set, checked between work items; a running session and a triage
  chain already under way finish), `stopped` (0: `STOP` file or Ctrl+C). A goal check hit by the usage limit has no
  verdict and runs again after the wait; an interrupted goal check runs again. The report (status, reason, the run's sessions
  one line each, done, left, escalated / stalled items with their session for `claude --resume`, permission denials not escalated
(item, team, phase, tool and command), handovers the
  product team sent during the run, sessions, duration in awake time and the time slept, e.g. `duration 1 h 52 min
  (limit 12 h), slept 9 h 57 min`, or `Sessions: 7 (no limit); duration 1 h 05 min (no limit)` without limits) is printed and saved as `<run_dir>/goal-report-<YYYYMMDD-HHMMSS>.md`. A run without a goal check of its
  own (for example `--max-sessions 1`) takes done and left from the last goal check of an earlier run on the same
  goal file (`goal.json`) and says so with that check's time. A usage budget (`--budget-5h` / `--budget-7d`, see
  the usage guard in [How it decides](#how-it-decides)) also ends the run with `limit` (6), with a reason such as
  `usage budget reached: seven_day 81% (budget 80%)`; `goal_start` records the budget. An end time (`--until 07:00`,
  see Pause / stop under [Commands](#commands)) ends the run with `limit` (6) and the reason
  `end time 2026-10-30 07:00 reached`; with `--max-hours` as well, whichever comes first ends the run (`--until` counts
  sleep of the computer, `--max-hours` does not); `goal_start` records `until` and `until_strict`. In a console the dispatcher then waits with
  "Press any key to exit" (also for a `.cmd` started by double-click); `--no-wait` or a non-console stdin exits at once.
- `run --dry-run --goal <file>` prints the opening goal-check prompt (every goal run starts with it). A goal run is not resumed
  after a restart: a new `run --goal` with the same file continues over the same hub state.
- **A goal binds only its run.** The goal check says that only this run's goal sets the order of work and that
  goals of earlier runs have ended. In a run without a goal, every fresh product-team prompt (idle ask, review, act,
  triage consultation; not a resume, limit check or wrap-up) carries instead: *No owner goal is active in this run.
  Goals of earlier runs have ended and set no order of work; choose the next task by your team's usual task-choice
  rule.* The first such prompt after a goal run also names that run once, read from `goal.json` (goal file, end
  status, local end time from the new `ended` field; for an older `goal.json` start + duration + slept time): *The
  goal run on `<file>` ended (`<status>`, HH:MM, date). If your backlog files still record an order of work set by
  that goal, remove that order now; keep its unfinished parts as ordinary backlog items.* A `goal.json` still
  `running` (the run ended without its report) is named as ended without a report, with no time. The request is
  identified by goal file + start time (a `note` appended later does not repeat it) and counts as given once a
  session carrying it ends other than `interrupted` or at a usage limit (`meta.goal_cleanup_done`; run log
  `ended_goal_notice` with `counted`).

## Owner workflow (escalations)

Every escalation (a question with an escalation keyword, a triage verdict `owner`, a permission denial in a session
that did not complete its phase, a `BLOCKED: owner` line, a stalled
item, too many triages) sends the owner a hub handover **from the team whose session escalated**:
`ho new --to owner --expects response --auto-close --tag escalation --ref <item handover>`, with the reason, the
question, phase and change, the tail of the session's result, the session ID and the manual fallback. At most one
escalation handover per item is open at a time. The item's own handover is never touched.

```
$env:HO_TEAM = "owner"; ho sync; ho inbox                  # what waits for you (tag: escalation)
ho show <ID>                                               # question, session, what was done
ho respond <ID> -m "yes, push to the feature branch"       # the same agent session resumes with your answer
ho decline <ID> -m "not before the release"                # the session resumes with the refusal and continues without that part
ho sync
```

On its next loop iteration (before any new work) the dispatcher sees the answer, clears the item and resumes the
escalated session with your answer (if the session cannot be resumed, a fresh session of the same phase gets the
answer in its prompt). The handover closes itself once answered. Agents may also send `owner` direct requests
(publishing a release, spending, credentials); those are ordinary handovers you answer the same way.

So that one answer is enough, the resumed session (and the fresh fallback) is told more than the answer: after it
comes a short work context — the handover ID and title, the phase, what is still undone (the unchecked tasks of the
change's `tasks.md`, at most 15 lines, the rest counted; without a `tasks.md`, e.g. the `plain` profile or propose
before the change exists, an instruction to re-read the handover with `ho show <ID>` and finish the phase), the path
of the run's goal file in a goal run (not its text; the handover still sets the task), and a line that the answer
resolves the question only and the session must continue the phase to its end, followed by how the phase ends (e.g.
`ho done <ID>` for apply). For a refusal it continues the rest of the phase without that part. Example:

```
You are working on handover HO-1 "Show the retry button" in the apply phase.
Still undone in tasks.md of the OpenSpec change `retry-button`:
- [ ] 2.1 Add the button
- [ ] 3.1 Test it
The answer resolves your question only; it is not the end of the work. Continue the apply phase of HO-1 to its end. ...
```

**`BLOCKED: owner`.** The apply and act prompts tell the worker: if it only waits for another team's result, stop
without committing or commenting just to record that; if a decision is needed that its team's instructions (its
`CLAUDE.md`, the owner's goal) allow the team to take, take it, record it, inform the owner with a non-blocking
handover (`ho new --to <owner team> --expects ack --auto-close`) and continue; if only the owner can unblock it (a decision, money,
credentials, a production step), end the final message with one line `BLOCKED: owner — <what is needed>` (em dash,
en dash or hyphen). A work session that ends with such a line and did not complete its phase (the worker's part is
not `done`, declined or answered) is `waiting_for_owner` and escalated at once with the reason `blocked on the owner:
<what is needed>` (run log: `blocked_on_owner`, then `escalation`), without waiting for `no_progress_limit`; the item
runs no session until you answer. A session that completed its phase is handled as before, whatever its last line
says.

With `idle_ask = true`, an idle verdict `none` that lists backlog items waiting for the owner sends one escalation
handover from the product team; the product team sees your answer the next time it is asked for work.

**One open owner question per item.** An *open owner question* of a team is a handover it sent to the owner that is
open and whose owner part is not finished (not answered, declined, done or, for `ack`, acknowledged), whatever
created it. The idle-ask and goal-check prompts list the product team's open owner questions (ID, title, local
creation time, "still unanswered") with the rule: do not open a new owner handover about something already asked
there; with genuinely new information, `ho comment` the open one. An idle verdict item may name the question it is
already asked in as `asked_in`. Whether two things are about the *same item* is decided by their **item keys**,
with no hub field needed:

- keys are backlog IDs (a prefix, a hyphen, digits, such as `RB-7`; compared upper-cased; never a handover ID) and
  handover IDs. With `backlog_prefixes = ["BL", "RB"]` only these prefixes count, without case (`bl-12` = `BL-12`;
  the list replaces the default rule; `[]` turns backlog-ID keys off). Without the key, the default rule: the prefix
  is written in capitals and starts with at least two letters (`RB-7`, `BL-12`, `APP2-3`; not `phase-2`, `v-1`), and
  the prefix, with or without its trailing digits, is not a common technical token (`UTF`, `UCS`, `SHA`, `MD`,
  `CRC`, `AES`, `RSA`, `ISO`, `IEC`, `RFC`, `CVE`, `PEP`, `ECMA`, `TLS`, `SSL`, `HTTP`, `IPV`), so `UTF-8`, `SHA-256`
  and `SHA3-256` never link two questions. A backlog with lower-case or one-letter prefixes sets `backlog_prefixes`.
  The start lines and `dry-run` show the rule in use (`Backlog IDs (owner questions): ...`);
- an open owner question's keys: its own ID, the IDs in its title, its refs, its backlog-ID tags and, for a
  dispatcher idle escalation, the backlog IDs of each listed item;
- an idle verdict item's keys: the IDs in its text and its `asked_in`;
- a new owner handover's keys: the IDs in its title, its refs, its backlog-ID tags and the handover IDs in its body
  (backlog IDs in a body are context, not keys);
- two match when their keys intersect; when one side has no key, when their texts are equal after case folding and
  collapsing everything but letters and digits to one space. With several matches the oldest question counts.

Example: `product` has an open question to `owner` titled `RB-7: choose the store price`. An idle verdict `none`
naming `RB-7 publication` and `RB-9 terms` sends one escalation with only `RB-9 terms`; its body names the open
question for `RB-7` (run log `escalation_sent` with `open`). When every item is covered, nothing is sent: the console
reads `idle: waiting: <ID> closed - every owner item is already asked there` and the run log gets
`idle_escalation_skipped` with `open` (item → question) and `waiting`. The re-ask by time keeps running (regular
tasks can come due), but it never re-escalates a covered item; once the owner answers or the question is closed,
the item can be escalated again. If the product team's handovers cannot be read, the older rule applies: a `none`
that names the same set of items as the last idle escalation sends nothing.

After an idle ask or a goal check, an owner handover the session created (new in the team's sent list) that is about
the same item as an open owner question the team had before the session is **folded**: the dispatcher comments its
ID, title and body on the open one and then closes it (`ho close --force`), both as the team, with the console line
`owner question <new> is about the same item as open <open>: folded into it` (run log `owner_duplicate_folded`).
If the comment fails, the new handover is kept (`owner_duplicate_kept`, a problem line); likewise if the close fails
after the comment (`commented: true`). Owner handovers about other items, those of work sessions, the dispatcher's
own escalations and other teams' handovers are not touched. `dry-run` lists the open owner questions the next idle
ask would name.

**A team that is not set up.** Before every new step the dispatcher looks at the open handovers its teams have
sent (`ho list --from <team> --status all`). One addressed to a hub team that is neither in `[[teams]]` nor the
owner, whose recipient's part is not finished (see *Waiting for a handover's result* below: `pending`,
`returned`, or `acknowledged` when the handover expects more than an acknowledgement), can only wait: nobody runs
that team. The dispatcher
escalates it once, right away: the sender's item that the handover references (if the dispatcher works on it and it
is not already escalated or stalled) is marked escalated and skipped, and the owner gets an escalation handover from
the sender titled `<sender>: <handover> waits for team <team>, which the dispatcher does not run`, naming the
handover, the waiting item, the configuration file and the `[[teams]]` entry to add (`id`, `repo`, `kind`). With no
such item a standalone escalation handover referencing the waiting handover is sent instead. Console:
`! ESCALATED <item> (<sender>): <handover> "<title>" from <sender> to <team> (pending) waits for team <team>, which
is not set up in the dispatcher (<config>)`. To answer: add the team to the configuration, restart the dispatcher
and `ho respond` (the item's session resumes with your answer; the handover is then work of the new team), or have
the work done another way and respond with what was done. A handover is escalated once; it is reported again only
after it stopped waiting (closed, recipient finished, team now configured) and waits again. `dry-run` lists every
such wait and whether it would be escalated. The escalation handover does not count as new hub activity for the idle ask.

**Waiting for a handover's result.** An item is held — not selected as work — while its team has an open handover
that references the item and has a recipient whose part is not finished. Finished is `ho`'s rule per `expects`:
`ack` acknowledged or declined, `done` done or declined, `response` answered or declined; `pending` and `returned`
never. This covers handovers to configured teams, to teams that are not set up and direct requests to the owner;
escalation handovers do not hold. A held item runs no session, so it does not count sessions without progress
and does not stall. It is selected again as soon as every such handover is finished or closed (the sender's review
of the result is selected as before). An item returned to its team by its own sender is selected for **one session
per return** while held, so the worker can act on the return comment; once a session of its team for it has started
after the latest return, it is held again until the result arrives or the sender returns it once more. An item whose
session was cut by a time limit or an interruption is selected while held for its resume. Console: `12:31  HO-… (app) waits for HO-…
(backend, pending); not selected until it is finished` once when the hold starts, `HO-… (app): HO-… finished;
selectable again` when it ends. `dry-run` prints `Held (waits for a handover's result): …` per item. To release
an item whose handover nobody will answer: close the waiting handover (`ho close <ID> --force -m "..."` as its
sender team, or have the recipient decline it).

**Delegated work.** A team that hands work of its item to another team should create the new handover with
`ho new ... --ref <item>` and name the new handover's ID in its ack or comment on the item; the apply and act
prompts say so. With the reference the hold above applies. Without it, the item is held all the same when an event
of its team on the item (an ack, a comment; not `seen`) names, by full ID, a handover that the same team created,
that is open, is not the item and not an escalation handover, and has a recipient whose part is not finished. Closed,
finished, unknown or other teams' IDs do not hold. The hold ends, and the exceptions apply, as above; a failing
`ho show` of the item or `ho list --from` of its team keeps the stored hold. Console, run log, `dry-run` and
`status`: `HO-… (app) waits for HO-… (delegated, backend, pending); not selected until it is finished`.

**A session that reports a wait.** A team that keeps an item open on purpose until something else happens ends its
final message with one line `WAITING: <condition>`; the apply (new and returned), act and review prompts say so. The
keyword is case-insensitive, leading spaces, Markdown list or emphasis marks and backticks around the condition are
ignored, and only the last such line counts. The conditions (the module `radark/waits.py`, shared with later rules):

| condition | holds when |
|---|---|
| `HO-20261203-cd34 closed` | the handover is closed and every recipient's part is finished |
| `HO-20261203-cd34 finished` (alias `… done`) | every recipient's part is finished as `ho` defines it per `expects` |
| `time 2026-12-04T09:00` (a space instead of `T` accepted) | the dispatcher computer's local time has reached that minute |
| `goal check` | in a goal run, a goal check session has ended after the wait started |

Handover IDs are full IDs. The line is read only when the session ended `finished` (not error, interrupted, usage
limit or waiting for the owner), in every work phase but archive; a `BLOCKED: owner` line in the same message wins
(run log `wait_ignored`). A valid wait that does not hold yet is kept in the item's record (`wait`: condition, since,
team, phase); the session is not counted as one without progress (the counter neither grows nor resets), and from
then on the waiting team gets no session for that item — no phase, no review, no resume, no denial retry — while
other teams' sessions on it (the sender's review or decision turn) are not affected. The wait ends when its condition
holds, when the item's sender returns it to the team after the wait started, or when the item is closed or in no
team's lists; a failing `ho show` keeps it. A wait for a handover **goes wrong** when a recipient declines the
awaited handover or it is closed with an unfinished part (a forced close, or the hub no longer knows it): the wait
ends and the item is escalated to the owner with the reason `wait went wrong: <condition>: <what happened>` — the
only case the owner hears of a wait. A condition that already holds at the end of the session holds nothing. An
**invalid** wait (bad grammar, a short or unknown handover ID, the item itself, `goal check` outside a goal run) holds
nothing either and the session counts as without the line. Console and run log: the session's end line ends with
`; held: waits for HO-… closed`, then `12:31  HO-… (product) held: waits for HO-… closed` (`waiting_on_condition`),
later once `HO-… (product): HO-… closed holds; selectable again` (or `returned by app; selectable again`,
`wait_lifted`), `HO-… (product): wait went wrong: …; escalated` (`wait_went_wrong`), or
`! HO-… (product): invalid wait "<line>": <reason>; not held` (`invalid_wait`). `dry-run`, `run --dry-run` and
`status` print `Held (waits for a condition): HO-… (product) waits for <condition> since <time>`; `plan` lifts a
handover wait after a predicted step that finishes or closes that handover and keeps time and goal-check waits held
with a note. No `ho` change is needed: everything is read from `ho show --json`.

**Asking the sender for a decision.** A worker that needs the sender of its handover to decide something (accept a
part, choose an option, answer a question) asks with `ho comment <ID> -m "Decision needed: <question>"` and ends its
session; the propose, apply (new and returned) and act prompts say so. The marker is the first non-empty line of the
comment (any case; leading spaces and Markdown list, quote or emphasis marks are ignored); a comment without it is
only a note and changes nothing. A finished result needs no request: the worker reports it with `ho done`, and the
sender's review is the acceptance. The request stays open until the sender team records any event other than `seen`
on the handover after it (a comment, a return, a close). While it is open, the worker gets no session for that
handover (no new phase, no session released by a return, no resume), so the wait counts no sessions without progress
and never stalls; the sender, if it is a configured team, gets a `decision` candidate with the time of the request as
its hub activity. Its session (phase `review`, run-log `kind: "decision"`) gets a prompt that quotes the request and
asks for an answer on the handover with `ho comment`, `ho return <ID> --to <worker>` or `ho close` (only if the work
is finished and accepted); it is complete, and progress, once the sender records an event on the handover, otherwise
it counts as a session without progress for the item and the sender is offered the decision again. When the sender
answers, the worker is selected as before, including a pending resume. If the sender is not a configured team (for
example the owner), the worker is held all the same and the sender answers on the hub; nothing is escalated. Console:
`12:31  HO-… (app) waits for the sender's decision (product); not selected until product answers` (or `owner is not
run by this dispatcher`) once when the hold starts, the decision session's start line carries `sender asked for a
decision (app)`, and `HO-… (app): product answered; selectable again` when it ends. `dry-run` and `status` print
`Held (waits for the sender's decision): HO-… (app) asked product at <time>` per held worker; `plan` assumes the
sender answers with a comment. No `ho` change is needed: the dispatcher reads the comment events of `ho show --json`.

Manual fallback (still works): `escalations` lists items with their session and escalation handover; answer with
`claude --resume <session-id>` in the team repository, then `clear <ID>` (an answer given later in the hub is then
ignored). If sending the handover failed (`escalation_send_failed`), only the manual path is available for that
escalation.

## Reviewer team

A session that writes a change can also rewrite its own tests so that they pass, or miss what a specialist would
see. A team of kind `reviewer` is an independent judge: its own folder, its own instructions (`CLAUDE.md`), read-only
access to the repositories of the technical teams it reviews. It checks **every** finished task of those teams before
the sender's review. The kind is generic: the engine owns only the mechanics (read-only rules, the review request,
the verdict format, the return on rejection, the rounds limit); *what* a reviewer checks — tests, UI/UX, security —
is its configured **review focus**. A technical team may have several reviewers, each with its own focus.

```toml
[[teams]]
id = "product"
repo = '<product folder>'
kind = "product"

[[teams]]
id = "app"
repo = '<app repository>'
kind = "technical"

[[teams]]
id = "qa"
repo = '<qa folder>'
kind = "reviewer"
reviews = ["app"]        # the technical teams it reviews
review_rounds = 3        # optional: rejected verdicts of qa per task before the owner is asked
review_focus_file = "reviewers/qa-focus.md"   # what qa checks; relative to this configuration file

[[teams]]
id = "security"
repo = '<security folder>'
kind = "reviewer"
reviews = ["app"]        # a second reviewer of the same team
review_rounds = 2
review_focus = "Look for secrets in the diff, unsafe input handling and new dependencies."
# no readonly key: security is strict
# no on_early_close key: hold (a task closed before the verdict is held until it)
```

To let `qa` run its own read-only checks in place, add to its entry:

```toml
readonly = "checks"                                   # default "strict"
readonly_allow = ["python tools/ledger.py --check", "make drift-summary"]
```

**Review focus.** The verdict prompt always asks to review the work against the task and the rules it had to follow
(the instructions named in the request) and quotes the reviewer's focus with its source: `review_focus` (inline text),
else the content of `review_focus_file` as read when the prompt is built (edit it during a run to sharpen later
reviews; it is plain text, `$` needs no escaping), else the `review-focus` template of the reviewer's workflow profile
(`<profile dir>/<profile>/review-focus.md`, a `string.Template` with the usual variables). The team key comes before
the profile template because it is the more specific setting. The reviewer's own `CLAUDE.md` adds detail. A reviewer
with no focus is valid: it reviews only against the task and the rules, and `check`, `dry-run` and the start summary
print `Warning: reviewer team 'qa' has no review focus (...)`. The review request on the hub never carries the focus.

The start summary, `check` and `dry-run` show one line per reviewed team with every reviewer, the source of its focus
(the file as configured, `inline`, `profile <name>` or `no focus`), its rounds limit and its read-only mode:
`Review: app -> qa (focus: reviewers/qa-focus.md, up to 3 rounds, readonly: checks, 2 allowed, on early close:
hold), security (focus: inline, up to 2 rounds, readonly: strict, on early close: hold)`; `status` shows the same
lines. A
pipeline without a reviewer works exactly as before. The cycle uses only existing `ho` commands:

1. **Review request.** When `app` records `done` on a task, the dispatcher (no session) sends each of `app`'s reviewers
   its own review request in `app`'s name: `ho new --to qa --expects response --tag review --ref <task> --title "Review: <task title>"`. Its
   body names the task, the repository, the commit range (from the branch head when the task's first session began to
   the head now; a later round also names the range since the previous round and the previous rejection's reasons)
   and the technical team's `CLAUDE.md` / `AGENTS.md` as the rules the work had to follow; it names no subject of
   review. One request per reviewer per `done`: checked per reviewer on the hub (a request to that reviewer newer than
   the latest `done`), so a restart neither loses nor repeats a request of any reviewer. Console:
   `app HO-…: done; review request HO-… sent to qa (round 1)`; run log `review_requested`.
2. **Verdict session.** The request is `qa`'s work in phase `verdict`. The prompt asks for a read-only review against
   the task and the rules, quotes `qa`'s focus, and asks for an answer with `ho respond <request> --body-file
   <file>` whose first line is `Verdict: accepted` or `Verdict: rejected`, then the reasons. Two reviewers of one
   repository run one after the other. The reviewer does not act on
   the task's handover. Other handovers addressed to `qa` get ordinary `act` sessions with the same read-only rules.
3. **Verdict on the hub.** The dispatcher comments the verdict on the task in `app`'s name (`Reviewer qa verdict (round
   1, HO-…): accepted` and the reasons), closes the answered request and logs `review_verdict`. An answer without a
   verdict line is returned to `qa` once (`ho return <request> --to qa`); a second one, or a declined request, is
   escalated to the owner.
4. **Review gate.** The sender (`product`) gets its `review` session only after **every** reviewer of `app` has an
   `accepted` verdict newer than `app`'s latest `done`; its review prompt quotes every verdict under **Independent
   review**. Until then the task is shown as `HO-… (app) waits for the reviewer's verdict (security, HO-…, requested)`,
   one entry per reviewer that has not accepted (states `missing`, `requested`,
   `answered`, `rejected`, `escalated`): once on the console per change, and as `Held (waits for the reviewer's
   verdict): …` in `dry-run` and `status`.
5. **Rejected verdict.** When any reviewer rejects, the dispatcher waits until every reviewer of `app` has answered
   that `done`, then returns the task to `app` **once**, like a return made by the dispatcher in the sender's name
   (`ho return <task> --to app`, every rejecting reviewer's round and reasons in the return comment); a return newer
   than the `done` on the hub means it is settled, also across a restart. `app`'s next `done` starts the next round for
   every reviewer. Rounds and rejections are counted per reviewer: when a rejecting reviewer has rejected the task as
   many times as its `review_rounds`, the task is escalated to the owner instead, quoting every rejection (a reviewer
   that accepted is asked again after another's rejection without using up its rounds). A sender that is not a
   configured team (the owner) is never acted for: the verdict comments are the result, and `status` shows `Rejected by
   qa, security: HO-… (app) waits for <sender>`. A task that was already closed (auto-close) is still reviewed; its
   verdicts are only commented.
6. **No pass-through.** A reviewer session that stalls, crashes or runs out of time follows the usual no-progress,
   stall and escalation rules on the review request; the gate stays shut until there is an `accepted` verdict.
7. **Closed before the verdict.** The gate holds only the sender's `review` session; `ho close` stays the author's
   right in any session. When `product` closes `app`'s task while a review request for `app`'s latest `done` is still
   open (no verdict yet), that is an *early close*: one console line `HO-… (app) closed by product before the verdict
   of qa (HO-…); held: awaiting review` and a `review_early_close` run-log event, once per `done` (also across a
   restart). What follows is the strictest `on_early_close` of the reviewers with an open review:
   - `hold` (default): the task is not accepted yet. It gets no archive session (and no finish without a session)
     while the review is open; `status` shows `Held (closed early, awaiting review): HO-… (app) closed early, awaiting
     review (qa, HO-…)`. The dispatcher comments once on the open request that the verdict is still needed, and `qa`'s
     verdict session runs as usual. `ho` takes no comment on a closed handover, so the verdict stays in the request and
     the run log. All verdicts accepted (or a request closed without one): `HO-…: review accepted after the early
     close; the close stands`, and the archive runs. A rejection: a closed task cannot be returned, so the dispatcher
     sends one new handover `Rework: <title>` from `product` to `app` (expects `done`, `--ref <task>`, tag
     `review-rework`, every rejection quoted; run log `review_rework_sent`); it is a new task, reviewed as any other.
     At `review_rounds` rejections, or when the author is not a configured team, the task is escalated instead. Run
     log `review_early_close_settled` (`accepted`, `rework`, `escalated`).
   - `escalate`: the owner gets one escalation naming the task, the author and each open request; the task is held as
     any escalated item until the owner answers.
   - `warn`: nothing is held; the task is named in `product`'s next session prompt as closed before its review.

   A task closed before its review request was sent is not reviewed (as before), and a close after every verdict is
   no early close. In a goal run, the goal check lists the open reviews of goal tasks, their review requests count as
   goal work, and a `complete` verdict while one of them is open is not accepted: it counts as `continue` (console
   `goal: complete not accepted - open review: …`, run log `goal_complete_refused`), whatever `on_early_close` says.
   Every session prompt of a team with a reviewed task whose review is open (work, review, decision, idle ask, goal
   check) carries one rule: do not close a task whose review request is open; to wait for it, end with `WAITING:
   <request ID> closed`, with the list of those tasks.

**Read-only enforcement.** A reviewer session runs in its own folder; the reviewed repositories are added with
`--add-dir` and named to the hooks in `HARNESS_READONLY`. The guard hook (rule `readonly`, on `Write`, `Edit`,
`NotebookEdit`, `Bash`, `PowerShell`) denies a file write outside the reviewer's folder and the session temp directory,
and a shell command that runs in or names a reviewed repository unless every part of it only reads (`git
log/show/diff/status/blame/…`, `git clone <repository> <folder outside it>`, file readers, output redirected only
into the reviewer's own places);
the deny reason names the allowed way (clone into the session temp directory to run a check). The rule reads a line
segment by segment, as the shell runs it: Claude Code keeps the shell's directory between calls, so a leading `cd` /
`pushd` / `Set-Location` / `sl` / `Push-Location` to an existing directory outside the reviewed repositories (or one the
following `&&` segments reach only if it succeeded) is the directory of the segments after it; `cd <temp>/qa && git
clone -q <repository> app-clone && cd app-clone && python -m pytest -q` therefore passes, and a `cd` back into the
repository makes the rest of the line read-only again. A plain assignment of a literal (`$r = "<path>"`,
`$env:X = '...'`, `r=<path>`) is read-only and later `$r` / `${r}` are read as its value; an unresolved variable or
`$(...)` on a line that names a reviewed repository counts as touching it, and a command substitution (`$(...)`, a
backtick or `<(...)` in Bash, `$(...)` / `@(...)` in PowerShell) in a command that touches it is denied. A `|`, `;`,
`&` or `>` inside quotes is text, not a separator or a redirect (`git show <commits> -- ':/*.test.ts' | grep -E
"^-|^=="` passes). Copying out of a reviewed repository is reading it: `cp`, `Copy-Item` and `mkdir` pass when every
path they write (the last argument, `-t` / `--target-directory`, `-Destination`, each `mkdir` argument) lies in the
reviewer's folder or the session temp directory, from the directory they run in and through symlinks; `cp -l` / `-s`
(links back to the source) and a target that is not known stay denied. Saving output is a write into the reviewer's
own places, from any directory: an output redirection (Bash `>`, `>>`, `>|`, `1>`, `2>`, `&>`, `&>>`; PowerShell `>`,
`>>`, `2>`, `*>`) and `Out-File`, `Set-Content` / `sc`, `Add-Content` / `ac` (the path from `-FilePath`, `-Path`,
`-LiteralPath` or the first positional argument) pass when every written path resolves into the reviewer's folder or
the session temp directory, from every directory the command may run in and through symlinks, so `F=<temp>/verdict.md;
cat > "$F" <<'EOF'` and `git -C <repository> show <commit> -- <file> > <temp>/diff.txt` pass also with the shell in the
repository. A target in the repository (`> out.txt` there, `> <repository>/x`), a target that is not known (an unknown
variable such as `$TEMP`, `$(...)`, a backtick, a wildcard, an unknown cmdlet parameter such as `-Filter` or
`-ErrorAction`), a redirection glued to a word (`a>b`), `tee` / `Tee-Object` and a command that is not read-only stay
denied; input redirection, heredocs and here-strings are reading. `git branch` reads only without a name or
in list mode (`-l/--list`, `-v`, `--contains`, `--merged`, `--points-at`, `--show-current`, ...). In the PowerShell
tool the reading cmdlets are those of Bash's readers (`Get-ChildItem` / `gci` / `ls` / `dir`, `Get-Content` / `gc` /
`cat` / `type`, `Select-String` / `sls`, `Test-Path`, `Get-Item`, `Resolve-Path`, `Measure-Object`, `Select-Object`,
`Where-Object` / `?`, `Sort-Object`, `Out-String`) and also `ForEach-Object` / `%` / `foreach`, `Format-Table` /
`Format-List` / `Format-Wide` / `Format-Custom` / `Format-Hex` with their aliases, `Out-Host`, `Out-Null`,
`Get-Member`, `Group-Object`, `ConvertTo-Json`, `ConvertFrom-Json` (an unknown `Format-*` name is not one). A statement
that only reads a value (`$src.FullName`, `$x[0].Name`, `$_`, a quoted string, a number, joined by `-eq`, `-like`,
`-match`, `-and`, `,`, ...) is reading, also at the head of a pipeline (`$src | Select-Object FullName`); a method
call, a grouping `( ... )`, a type literal (`[IO.File]::...`), `&` / `.` invocation and an assignment operator inside
it are not. `$src = <pipeline>` reads when the pipeline does; `$src` then holds an unknown value, so a later write to
it is an unknown target and denied. A script block `{ ... }` (also after `-Process`, `-Begin`, `-End`, `-FilterScript`
and in a calculated property `@{ n = 'x'; e = { ... } }`) is judged like a line of its own, on every command: every
command in it must read and every redirect go into the reviewer's own places, so `Get-ChildItem <repository> |
Where-Object { Remove-Item $_ }` is denied; a `cd` inside a block, an unbalanced brace and a hashtable with anything
but literals and blocks are denied too. `New-Item` (also `-ItemType Junction` / `SymbolicLink` towards a reviewed
repository), `Remove-Item`, `Move-Item`, `Rename-Item`, `Set-Item`, `Clear-Content`, `Invoke-Expression`,
`Start-Process` stay denied. Bash is unchanged: `x=$(ls ...)` stays a denied substitution. As a backstop the
dispatcher compares the reviewed repositories' branch heads and `git status --porcelain` before and after each reviewer
session: a difference is a `readonly_violation`; the verdict does not count (the request is returned to the reviewer)
and the request is escalated to the owner. The dispatcher never repairs the repository. With parallel sessions, a
reviewer session and a session in a repository it reviews never run at the same time.

**Read-only mode per reviewer.** How strict the rule is, is set per reviewer team; nothing about it is fixed in the
engine. A reviewer without `readonly` (or with `readonly = "strict"`) gets exactly the rule above. With
`readonly = "checks"` the commands of its `readonly_allow` also count as read-only, so they may run in, `cd` into or
name a reviewed repository and be part of a pipeline of read-only commands (`python tools/ledger.py --check | head
-20`). Matching is word by word on a prefix: a command is allowed when its words start with all words of an entry
(leading `X=1` assignments dropped, `\` read as `/`, a leading `./` dropped; the program is compared by its name
without directory, case and `.exe` when the entry's program has no `/`, so `python.exe` and a full interpreter path
match `python`; other words compare exactly). `python tools/ledger.py --check --verbose` matches the entry
`python tools/ledger.py --check`; `python tools/ledger.py --checkall`, `python tools/ledger.py` and `python
tools/other.py --check` do not. Trailing words are allowed, so write entries specific enough that no extra argument
can make them write. In every mode output redirection and `Out-File`/`Set-Content`/`Add-Content` outside the
reviewer's own places, `tee`/`Tee-Object`, a command with an unresolved
`$(...)`, backtick or variable, every command not on a list (`git commit`, an editor, an unlisted script) and file
writes outside the reviewer's folder and the session temp directory stay denied; the deny reason of a reviewer in
checks mode names its allowed commands. A redirect is judged the same way in both modes, the allow list matched against
the command without its redirections: `python tools/ledger.py --check > <temp>/ledger.txt` passes, `... --check >
out.txt` in the repository does not. The verdict and act prompts follow the mode: a strict reviewer gets the
paragraph above (the clone for every check), a checks reviewer additionally the list of commands it may run in
place. The before/after comparison runs for every mode: an allowed command that changes the repository still voids
the verdict. The dispatcher passes the mode to the hooks as `HARNESS_READONLY_MODE` and the list as
`HARNESS_READONLY_ALLOW` (a JSON array); a missing or unreadable value means strict. Two reviewers of one repository
may have different modes (`qa` checks, `security` strict): each session follows its own reviewer's setting.

`plan` predicts the cycle: `app apply (finished; qa reviews (verdict))`, `qa verdict (accepted; product reviews)`,
then `product review`; with two reviewers `app apply (finished; qa, security review (verdict))`, `qa verdict
(accepted; waits for security)`, `security verdict (accepted; product reviews)`, then `product review`.


## How it decides

- **Selection:** `ho inbox --json` per team → `action_required` (work) and `to_review` (review), plus records in
  phase `done` whose handover `ho show` shows closed (archive). Newest hub activity first, ties by team order;
  escalated / stalled items are skipped, and so are a worker's items while it waits for its sender's decision
  (a `decision` candidate of the sender goes in their place, see [Owner workflow](#owner-workflow-escalations)) and work items held while their team waits for a handover's
  result (`ho list --from <team> --status all`, read once per loop iteration for every configured team; see
  [Owner workflow](#owner-workflow-escalations)). Phases: technical new → `propose` (asks for a final `CHANGE: <name>`
  line; fallback: the newest change citing the handover ID; a propose after which neither names a change, whatever
  its outcome, leaves the handover new, so the next session is `propose` again, counted by `no_progress_limit`),
  with a known change, or returned → `apply` (with the return comment), sender with all recipients finished → `review`, closed → `archive`, product team → `act`.
  Archive runs only after the author closes the handover: the propose prompt keeps archiving and spec sync out of the
  change's tasks, and every apply prompt (new or returned) says not to archive or sync specs, to end with `ho done`
  and to leave any archive task unchecked for the archive phase.
  Every apply prompt also asks the team to name, on a `Local TODO:` line of its `ho done` summary, each entry of its
  repository's own TODO or backlog it added or materially changed (id, title, one line why); the review prompt asks
  the product team to take those entries into its backlog itself and say what it decided when it closes or returns
  the handover (a missing product backlog entry is not a reason to return).
- **Session:** `claude -p <prompt> --session-id <uuid> --output-format stream-json --verbose --permission-mode auto
  --permission-prompts none --settings <run_dir>/session-settings.json --append-system-prompt <standing rule, long-wait
  rule, denial rule> --add-dir <run_dir>/tmp/<team>` in the team repository. The settings file adds our hooks in exec form (`python.exe` + script path, no shell);
  team repositories are not edited and the owner's manual sessions are unaffected.
- **Hooks:** `SessionStart` → `hooks_loaded` marker (missing ⇒ loop stops). `Stop` → a plain-text question with an
  escalation keyword ⇒ escalation; any other question ⇒ referred to product triage; otherwise one "continue"
  nudge (never twice in a row). `PreToolUse:AskUserQuestion` does the same for tool questions (see results:
  the tool is not offered in `-p`, so this is a safeguard). `StopFailure` → `usage_limit` marker.
  `PreToolUse` on `Bash`, `PowerShell`, `Write`, `Edit` (and `NotebookEdit` when a reviewer team is configured) → the
  guard hook (`guard.py`, see *Routine denials* below and **Reviewer team**).
- **Routine denials** (change fewer-owner-waits). Routine commands that the permission mode denies used to end a
  session silently; three kinds now get a way forward.
  - *Session temp directory.* Every session, new or resumed, gets `<run_dir>/tmp/<team>/` (created if missing) as an
    extra working directory (`--add-dir`), and `TEMP`, `TMP`, `TMPDIR` point to it. One directory per team, so a
    resumed session finds its files; the dispatcher never deletes anything in it (it is small and lies in the run
    directory you manage). The hooks also get `HARNESS_REPO` (the team repository), `HARNESS_TEMP` (that directory)
    and `HARNESS_SYSTEM_TEMP` (the original `TEMP`/`TMP`/`TMPDIR`).
  - *Guard hook.* It decides only these cases and prints nothing for anything else, so the permission mode decides
    every other call exactly as before. An `allow` is given only to a single simple command (no `;`, `&&`, `||`,
    `|`, `&`, newline, backtick, `$(`, redirection); a compound command can only be denied.
    - Discarding working-tree edits: `git restore [--worktree] [--staged] [--] <file>…` (also `-W`, `-S`) and
      `git checkout -- <file>…` are **allowed** when every path is an existing file inside the team repository.
      Safe because it changes only the uncommitted content of named files of the team's own repository, which the
      edit tool may already change, and the dispatcher runs one session at a time. `.`, a directory, a wildcard,
      pathspec magic (`:…`), a path outside the repository or `--source` are **denied** with: "Discarding edits is
      allowed only for named files of this repository: run `git restore -- <file> [<file>…]` (one command, nothing
      else on the line), or re-write each file with the edit tool. Whole-tree or out-of-repository discards stay
      denied." Other options (`-p`, `--ours`, …), a missing file, `git reset`, `git clean` are left to the permission
      mode.
    - Stopping processes: `Stop-Process -Id <pid>[,<pid>]`, `taskkill /PID <pid> [/T] [/F]` and `kill [-9] <pid>` are
      **allowed** when every ID is a process descended from the session's Claude Code process (the hook's parent;
      a Python launcher in between is skipped). Safe because such a process was started by the session or by a tool
      it ran. The process table is read once per stop command (`Get-CimInstance Win32_Process` on Windows, `ps`
      elsewhere; 15 s limit); a child created before its parent is a reused ID, not a descendant. By name or image
      (`-Name`, `/IM`, `pkill`, `killall`), piped input, a variable ID, a process outside that tree, or a failed
      table read are **denied** with: "Stop only processes this session started, by their ID: `Stop-Process -Id
      <pid>` (or `taskkill /PID <pid> /T /F`) is allowed for processes started in this session. Better: start
      servers as background tasks and stop them with the task tool. Processes by name or not started by this
      session stay denied."
    - Temporary files: a `Write`/`Edit` under the system temp directory (`HARNESS_SYSTEM_TEMP` or `/tmp`) and a shell
      command naming such a path are **denied** with "Temporary files go to `<run_dir>/tmp/<team>/` (it is also
      `$TEMP`/`$TMP` in this session); write them there." Paths in the session temp directory and the repository are
      never decided by this rule, also when they lie under the system temp directory. Text that only mentions such
      a path is not checked: heredoc bodies (`<<EOF`, `<<-EOF`, `<<'EOF'`), PowerShell here-string bodies (`@' … '@`)
      and the value of a `-m` / `--message` argument (e.g. a commit message). The heredoc's opening line and a
      here-string's closing line are still checked, so `cat > /tmp/x <<'EOF'` stays denied; other mentions (e.g.
      `echo "/tmp"`) are denied as before.

    Nothing that pushes, publishes, tags, deletes outside the repository and the temp directory or spends money
    becomes allowed. Every decision is written to the session's markers (`guard`: decision, rule, tool, the tool
    call's `tool_use_id` when it has one, input, reason). A guard error lets the permission mode decide.
  - *Denial rule.* Every session's system prompt ends with: "Denied commands: if the permission mode denies a
    command, do not stop. Do the same another allowed way: temporary files go to `<temp dir>`; to drop an edit, run
    `git restore -- <file>` naming the files, or re-write them; stop only processes you started, by their ID
    (`Stop-Process -Id <pid>`), or run servers as background tasks and stop them with the task tool. A hook message
    on a denial names the allowed way. If the phase cannot be completed without the denied command, end your final
    message with one line `BLOCKED: owner — denied: <command>; needed for: <why>; suggestion: <what you propose>`."
  - *One retry for a denial with a named allowed way* (change denial-with-allowed-way-retried-once). A work session
    that would be escalated only for permission denials — it ended normally, has no escalation or question marker,
    and no `BLOCKED: owner` line other than the `denied: …` form — is resumed once instead, when **every** denial was
    made by the guard hook (matched to its `guard` deny marker by tool call ID, else by tool and input), so each
    reason names the allowed way. Not while the run is winding down (wrap-up, end time, `STOP`, Ctrl+C). The
    message: "Your session ended after a denied command; it is resumed once to retry it the allowed way.", one
    ``Denied: <tool> `<command>` `` line per denial, each distinct hook reason as `Allowed way: …`, "Do the denied
    step that way (if you already did it another way, go on), then continue the phase to its end.", then the work
    context of an answer resume (handover, phase, undone tasks, goal pointer). Console: `! app HO-1: permission
    denial with a named allowed way (Bash); resuming the session once to retry it`; run log `denial_retry` (team,
    handover, phase, session, denials with their reasons); the resumed session's end line carries the step
    `denial retry`. No escalation is sent for the first end. The resumed session's end follows the usual rules
    (no-progress count included); it is never retried again. The owner is asked — once — when the resumed session
    ends on a denial again, when a denial has no hook decision (the permission mode's own denial, alone or next to
    a hook denial), or when the session cannot be resumed.
  - *One clear question.* A work session that ends on a denial and is escalated (it did not complete its phase)
    sends exactly one escalation handover, in every work phase: the reason keeps `permission denied: <tool>`, the
    body has a `## Denied` section (one line `- <tool>: <command or input, up to 200 characters>` per denial, of
    both sessions after a retry), and the question is the session's last `BLOCKED: owner — …` text, or else "The
    permission mode denied <tool> `<input>` … and the session ended without completing the <phase> phase. How
    should the team go on?" (after a retry with "The session was resumed once to retry the allowed way and was
    denied again." before the last sentence).
  - Do not keep uncommitted manual work in a team repository while a pipeline runs: an allowed `git restore` of a
    named file (like the edit tool) would discard it.
- **Outcome:** `interrupted` (see below) > `usage_limit` > `waiting_for_owner` (escalation or a permission denial) >
  `error` (exit ≠ 0, no result, time limit, no hooks) > `question` > `finished`. A work-item session whose only reason
  to wait for the owner is a permission denial is not escalated when it ended normally (exit 0, a result, hooks
  loaded, no time limit) and completed its phase during the session: propose, its change exists; apply or act, the
  worker marked `done` or `declined`; review, the handover was closed or returned to the worker; archive, the change
  directory is gone. The same holds for a propose, apply or act session that did not complete its phase but left a
  decision request (`Decision needed: …`) of its team on the handover during the session, unless it ends with a
  `BLOCKED: owner — …` line whose reason is not a denial (money, publishing, a decision only the owner takes: that
  one is still escalated); a `BLOCKED: owner — denied: …` line does not prevent it. No denial retry starts for it; the
  sender gets its decision session and the worker is held, as for any decision request; the sender's decision
  session does not drop the kept denials. Its outcome is `finished`, decided before the session's end is reported, so the console end
  line (and `console.log` and the goal report's steps), its `session_end` and its session entry in the item's record
  all say `finished`; the end line names the denials, `→ finished (2 h 15 min; 1 permission denial, not escalated)`,
  and `session_end` and the session entry carry `unescalated_denials` with their count (`denials` stays the count of
  all denials); then `denial_not_escalated` is logged. `waiting_for_owner` is reported only for a session that really
  waits for the owner. The worker's denials kept this way are named in the item's next review prompt, which asks
  the reviewer to check that nothing required was skipped because of them; they are dropped once that prompt is built. Progress since the item's first session: hub activity
  by the team on the handover or a new handover from it, new commits on any branch of the team repository, or more
  checked tasks in the change's `tasks.md` (uncommitted edits do not count). The repository part belongs to the team's
  workflow profile (`plain`: new commits only, no folder filter; see **Workflow profiles**). For `openspec`, in apply
  and act, commits count only if
  at least one of them changes a file outside the item's own change directory (`openspec/changes/<change>/`): a
  commit that only adds a "still waiting" note to the change's `tasks.md` is not progress, more checked tasks still
  are; the `no_progress` event then has `ignored: "change_notes"` and the console line ends with `(commits changed
  only the change's own files)`. Without any of these the session counts as no progress; after 2 the item is
  stalled.
- **Time limits:** a session is ended (whole process tree) when its stream carries nothing but `tool_progress`
  heartbeats for `session_idle_minutes` (`idle_timeout`; so one tool call longer than that is ended) or after
  `session_max_minutes` (`max_time`); both count awake time only (`QueryUnbiasedInterruptTime` on Windows), so a
  night's sleep ends no session. For a work session the maximum duration is a checkpoint (see **Limit check**),
  and at its last deadline the session is asked to wrap up instead of being cut (see **Wrap-up**). The outcome of a
  cut session is `error`. If it made progress, the
  item's next session resumes it once with a "stopped by a time limit, check `git status` and continue" message
  (fresh phase session if the resume fails); without progress the next session starts fresh. In a goal run no
  resume happens for a paused item, nor for a wrapped-up item that is not goal work (see [Goal run](#goal-run)).
  So that a long command or background wait is not cut silently, every session (new and resumed) carries a
  **long-wait rule** in its system prompt, next to the standing rule: never wait silently longer than a check
  interval, check the progress of a long command or background task at least once per interval (latest output, a
  progress counter, whether the process is alive), and treat two checks in a row without progress as hung (stop it,
  record what was seen, continue another way or report it). The interval is half of `session_idle_minutes`, rounded
  down to whole minutes, at least 1 (10 with the default 20); the rule names both numbers. A background wait still
  does not count as activity.
- **Limit check:** a work session (propose, apply, review, archive, act) at `session_max_minutes` is not cut at once.
  While it keeps running (the inactivity limit, a sleep and Ctrl+C still apply), the product team (the triage team,
  else the first product team) gets a read-only consultation (`Read`, `Grep`, `Glob`; phase `limit_check`, a
  second `claude -p` next to the session) with a digest of the session: handover, phase, duration, time since its
  last event other than a heartbeat, the tool running now, its last 8 status texts and 12 tool calls or failed tool
  results with their age, its progress so far and the path of its stream. It answers `{verdict: progressing | hung,
  reason}`. `progressing` moves the deadline by `limit_check_minutes`; after `limit_checks` extensions the session
  is not checked again and is asked to wrap up at its deadline (see **Wrap-up**). `hung`, a malformed verdict or a
  failed check (error, its own limits of `limit_check_minutes` and `session_idle_minutes`) cut it by `max_time` as
  before, without a wrap-up; after `hung` the resume message
  carries the product team's reason. A session that ends during its check ends the check, whose verdict is ignored.
  Not checked: triage consultations, limit checks, goal checks, idle asks, and every session without a product team
  or with `limit_checks = 0`. A check counts as a session of a goal run, never as progress. Console:

  ```
  15:37  ! app HO-20261028-vw90: time limit after 3 h 00 min, asking product whether it is hung
  15:37  product · limit check · HO-20261028-vw90  "Import contacts from a CSV file and merge…"
  15:39  product · limit check → progressing, +60 min (2 min)
      It runs its final full e2e suite; new results every few minutes.
  ```
- **Wrap-up:** a work session for a handover that reaches its deadline with no extension left (all `limit_checks`
  used, `limit_checks = 0`, or no product team configured) is not cut. The dispatcher ends its process tree and at
  once resumes the same session (`claude -p <wrap-up prompt> --resume <session>`) in the same step, limited to
  `wrap_up_minutes` (default 15) and without a limit check or a second wrap-up. The prompt gives the grace period,
  says the running step was cut off (check `git status`, finish the partial step only if it is quick, otherwise undo
  it), asks to start no new work, commit what works, report the way the phase reports and name what is left on a
  `Left:` line; for apply: check off finished tasks, write the open ones under a `Left for a follow-up` note in
  `tasks.md`, and `ho done` with a summary starting `Wrapped up at the time limit.` (never archive). Limit of the
  mechanism: `claude -p` has no channel into a running session, so the step running at the stop is lost (as with a
  cut). The stopped first part is `interrupted` (`asked to wrap up`, not an error); the step's outcome is the
  wrap-up session's, and progress counts from the first part's start. A wrap-up session still running after the
  grace period is cut by `max_time` (`error`; with progress, resumed by the item's next session as after any time
  limit). The inactivity limit, a sleep and Ctrl+C apply to it as to any session. No wrap-up for a session judged
  `hung` or whose check failed, for triage consultations, limit checks, goal checks and idle asks, or with
  `wrap_up_minutes = 0`. Console:

  ```
  21:37  ! app HO-20261028-vw90: time limit after 6 h 00 min, 3 extensions used; asking the session to wrap up within 15 min
  21:37  app · apply → interrupted, asked to wrap up (6 h 00 min)
  21:37  app · apply · wrap-up · HO-20261028-vw90  "Import contacts from a CSV file and merge…"
  21:45  app · apply · wrap-up → finished (8 min)
  ```

  At a strict end time (`--until-strict`, see **Pause / stop**) the same mechanism wraps a work session up with its
  own prompt: it names the end time and the grace period, asks to check `git status`, start no new work, commit what
  works, for apply check off finished tasks and write the open ones under a `Left for a later run` note in
  `tasks.md`, and not to report the handover done unless the phase is complete. The wrap-up is stopped at the end
  time plus `wrap_up_minutes`; unless it ended with its phase complete (then its outcome stays, e.g. `finished`), the
  step is `interrupted` with the cause `end_time` and the next run resumes the session. Console:
  `! app HO-…: end time 12:00 reached; asking the session to wrap up within 15 min`, then `app · apply ·
  end-time wrap-up · HO-…`; log `end_time_stop` and `end_time_wrap_up`; no `time_limits` entry (an end time says
  nothing about the task's size).

  A wrap-up on demand (`wrap-up`, see **Pause / stop**) asks the session in its own context, between two tool calls,
  with the same words as the end-time wrap-up (`The owner asked this run to wrap up now (handover …, phase …)`), so
  nothing is cut. Its limits: the inactivity limit and the maximum duration keep applying; after the request no
  limit check runs and no extension is given; a session that got the text is stopped `wrap_up_minutes` after the
  delivery (at once with 0); with `--within MIN` a work session the text has not reached MIN minutes after the
  request (a tool call still running), or one that reaches its maximum duration first, is stopped and resumed with
  the end-time-like prompt for at most `wrap_up_minutes` (`app · apply · owner wrap-up · HO-…`; only stopped with
  0); other sessions (triage consultation, goal check, idle ask) get no text and are stopped only at `--within`;
  wrap-up sessions are left alone. Its outcome is kept when it ended normally with its phase complete, or in a usage
  limit or an owner wait; otherwise the step is `interrupted` with the cause `owner_wrap_up` (`→ interrupted, owner
  wrap-up`; not an error, not "no progress"; a question from it is not triaged) and the item's next session, in a
  later run, resumes it in its own context — in a goal run only when the item is goal work (see
  [Goal run](#goal-run)). Console: `Wrap-up requested (14:05): no new step starts; asking 2
  running sessions to wrap up after the current tool call: app HO-…, backend HO-…`, `app HO-…: wrap-up request
  delivered after Bash; wrapping up within 15 min`, `Wrap-up done: 2 sessions ended (app HO-… interrupted, backend
  HO-… finished); exiting.`

  The run log has `wrap_up_start` and `wrap_up`; the item's state keeps `time_limits`, one entry per wrap-up and per
  work session cut by `max_time` or `idle_timeout`. When the product team reviews that handover, its review prompt
  gets a paragraph that lists them (e.g. `wrapped up after 6 h with 3 extensions (finished)`), says the task may be
  too big for one session, and asks it to check the result's `Left:` list and, if work is left, to return the
  handover for it or record a follow-up and say which.
- **Sleep of the computer:** a gap of a minute or more between real time and awake time is a sleep. It is printed
  once (`! computer slept 01:17–11:14 (9 h 57 min) - not counted`) and logged as `suspend`. Waits for a moment in
  real time (a usage window's reset, a back-off) keep real time, so a window that reset during the night lets the
  next step start at once. A session that was running gets `wake_grace_minutes` of awake time after the wake: a
  stream line in that time and it goes on as if nothing happened; otherwise it is ended as `interrupted` (cause
  sleep).
- **Interrupted sessions:** `interrupted` (cause sleep, owner — the second Ctrl+C — or dispatcher stopped) is neither
  an error nor no progress: the counter stays, and the item's next session resumes the session in its own context
  whether or not it made progress, with a message naming the cause and asking to check the state, `git status` and
  continue the phase (a fresh phase session if the resume fails). An interrupted triage consultation resumes the
  asking session, which asks again; an interrupted goal check or idle ask runs again.
- **Window closed, reboot, crash:** while a session runs, `state.json` holds `meta.running` (session, run_id, team,
  handover, phase, step, pid, started); it is removed once the session's end is processed. The next `run` or `once`
  (after taking the lock) that finds it ends a leftover process of that session (only if the PID's process was
  created no later than the record, so a reused PID is left alone), prints `! <team> <handover>: session <id>
  (<phase>) was interrupted at HH:MM - dispatcher stopped; it will be resumed`, logs `interrupted` and resumes the
  session as the item's next session. A goal check, idle ask, triage consultation or owner-answer resume is not
  resumed: the record is dropped and the step runs again when due. A goal run's own counters start afresh.
- **Product triage** (fallback for every question the rules do not settle): a read-only consultation in the
  product repository (`--tools Read,Grep,Glob`, `--json-schema` verdict `technical | product | owner`), then the
  asking session is resumed with the default answer or the product decision, followed by the same work context as
  an owner answer (see **Owner workflow**). `owner`, a failed or malformed
  consultation, or more than `max_per_handover` triages ⇒ escalation. The consultation prompt tells the product team
  to decide everything its instructions (its `CLAUDE.md`, the owner's goal) allow it to decide and to answer `owner`
  only for what they reserve for the owner (or, where they say nothing, what a human must decide). The verdict may
  carry `note_for_owner`: when it is non-empty after a `technical` or `product` verdict, the dispatcher sends the
  owner a **team-decision notice** from the triage team — `ho new --to owner --expects ack --auto-close --tag
  team-decision --title "<triage team>: decided for <team> on <handover>"`, no `--ref`, so it never holds an item —
  naming the question, the decision, the reason and the note; then `ho sync`. Run log: `team_decision_sent` (team,
  handover, triage_team, notice) or `team_decision_send_failed` (error; also a `!` console line). The asking session
  is resumed either way. Acknowledge the notice with `ho ack <ID>` as `owner`.
- **Escalation handovers** (tag `escalation`, or known from the state) are never work or review items for any team.
- **Usage guard:** every session stream carries `rate_limit_event` lines with the plan's usage per window
  (`five_hour`, `seven_day`: used share and reset time). The latest reading per window is kept in `state.json`
  (`meta.usage`). Before every new step (owner-answer resume, work item, idle ask) the loop checks it: a window whose
  reset is still ahead and that is used at `usage_pause_percent` or more (or reports status `rejected`) holds all new
  steps until its reset + 60 s (the latest reset if several hold). A running session is never stopped; a triage
  chain already under way (consultation + resume) finishes. After a `usage_limit` hit the wait ends at the exhausted
  window's reported reset (the window not `allowed`, else the most used one) + 60 s; only without a future reset
  time does the doubling back-off apply. Console (marked like other problems, see [Console](#console)):
  `14:48  ! usage: five_hour 90% - no new step after this session` (once per session and window),
  `14:50  ! Usage: five_hour 93% used, resets 15:30 (local), waiting 40 min.` or `14:38  ! Usage limit hit:
  five_hour resets 15:30 (local), waiting 52 min.` (local time, with the date when not today), an hourly
  `! still waiting ...` reminder during long waits, and `15:31  Usage window five_hour has reset; resuming.`
  A threshold wait stored by an earlier run is re-checked before every step against the current run's thresholds
  (its budget, else `usage_pause_percent`): when its window no longer holds, the wait is dropped
  (`15:02  Usage: seven_day 90% used is below 95% (run budget); the stored usage wait no longer applies, resuming.`,
  `usage_wait_dropped` in `runs.jsonl`); a `limit_hit` wait and another pipeline's hold are never dropped this way.
  `dry-run` and a held `once` print each
  window's reading and the guard's verdict, with the cause of a stored wait. Usage from the owner's own manual sessions shows up only in the next
  dispatcher session's stream.
- **Usage budget of a run:** `run --budget-5h PCT` / `--budget-7d PCT` (integers 1–100, alone or together; also on
  `run --once`, `run --goal`, `dry-run`) spend a window only up to PCT % in **this run**; nothing is stored, the next
  run without the options uses `usage_pause_percent` again. For a budgeted window the budget replaces
  `usage_pause_percent`, lower or higher: that window never holds, and once its reading (not reset) is at PCT % or
  more, or reports `rejected`, the run ends before the next step instead of waiting for the reset — a plain run with
  exit 0 and `Usage budget reached: seven_day 81% (budget 80%); ending the run.`, a goal run with `limit`. A run whose
  budget is already reached at start ends before any session. Windows without a budget keep the hold above. The
  check is between sessions, so one long session can overshoot the budget; its crossing is announced as
  `! usage: seven_day 80% - run budget reached - the run ends after this session (budget 80%)`. The start prints
  `Usage budget for this run: seven_day up to 80% (now 77%)` (`usage_budget` in `runs.jsonl`) and, for a budget
  above `usage_pause_percent`, `! warning: seven_day budget 95% is above the global usage_pause_percent 90%; this
  run may use the window past it` (`usage_budget_warning`); the end is logged as `usage_budget_reached`. The "now"
  share is the last reading from a harness session, so the owner's own use since then is not in it until the first
  session reports. To check without running: `python -m radark run --budget-7d 80 --dry-run` prints
  `budget: below (seven_day 77% < 80%)` at a 77 % reading; with `--budget-7d 75` it prints
  `budget: seven_day 77% >= 75% - the run would end without starting a step`.
- **Idle ask** (`idle_ask = true`, run without a goal): when no candidate is left, the product team chooses the next
  work by its usual task-choice rule from its backlog, technical debt and its own regular tasks (the rule and
  schedule its own instructions name; the engine names no team file). A regular task that is overdue or due within a
  day goes first and the team does it itself in that session (`did_regular`); otherwise it hands over one backlog
  item (`handed_over`) or answers `none`. Escalated and stalled items are listed in the prompt (handover, team,
  kind, reason) with the instruction to pick ready work that does not depend on them; `none` is right only when
  every ready item waits for the owner or depends on a blocked item. Verdict (`--json-schema`):
  `{verdict: handed_over | did_regular | none, reason, waiting_for_owner: [{item, why, asked_in?}]}`.
  When it is asked: on new hub activity since the last ask; at once after `did_regular`, unless the last
  3 asks all returned `did_regular` (run log `idle_regular_limit`; then it waits as after `none`; a work session
  resets the count); and after `idle_reask_minutes` (default 60; 0 = only on hub activity) of awake time since the
  end of the last session, so a sleep of the computer does not count and the count restarts with the dispatcher.
  An interrupted idle ask runs again. Console after the verdict: `idle: none - <reason>; next ask on hub activity
  or ~10:26` (an estimate: a sleep moves it; also stored as `meta.idle_reask_at`), `idle: did_regular - <reason>;
  next ask now`. `dry-run` says when the next idle ask would come (now, `next idle re-ask ~HH:MM if the computer
  stays awake, or on hub activity`, or only on hub activity), the open owner questions it would name and the idle
  prompt with its no-goal notice. Owner-waiting items: see *One open owner question per item*.

## Migrating from harness.toml / .harness/

Nothing is required: a pipeline with `harness.toml` and `.harness/` keeps working after an upgrade, with the same
run files and prompts. When a fallback picks an old name, the start lines of `run` / `once` and the output of
`dry-run` and `plan` carry one line saying so, e.g. `Legacy name: harness.toml was used because there is no
radark.toml; rename it to radark.toml (nothing else changes).` There is no such line when the old name is given
explicitly (`--config harness.toml`, `run_dir = ".harness"`). The dispatcher never moves, renames or deletes either.

To adopt the new names:

1. Stop the pipeline (`<run_dir>/STOP` or Ctrl+C) and wait until it has exited. A pipeline still running under the
   old file name counts as another pipeline for the machine directory, so a new one would wait for its repositories.
2. Rename `harness.toml` to `radark.toml`.
3. Rename `.harness/` to `.radark/`, or keep it by setting `run_dir = ".harness"` in `radark.toml`.

Environment variables given to sessions and hooks (`HARNESS_RUN_DIR`, `HARNESS_PARALLEL_SESSIONS`,
`HARNESS_TEST_SLOT`, ...) keep their names.

## Run-time files (`run_dir`)

`state.json` (per handover: team, change, phase, sessions (with the progress snapshot `base`: branch heads, change,
checked tasks), no_progress, triage_count, flags, reason, `waiting_for` (while held: the handovers the item waits
for, each with handover, team, state), `resume_after_timeout` (session, team, phase, reason
`idle_timeout | max_time | sleep | owner | dispatcher_stopped | end_time | owner_wrap_up`, duration_s, limit_reason after a `hung` limit check), `time_limits` (sessions wrapped up or cut by a time limit:
session, phase, kind `wrap_up | cut`, reason, extensions, elapsed_s, outcome; named in the item's review prompt),
escalation link: escalation handover, team, session, phase, reason, question, sent, answered),
`meta` (`usage` per window: utilization 0–1, resets_at Unix s, status, seen; `usage_wait` of the current wait:
until, window, utilization, cause; `backoff_until`, `backoff_minutes`; `running`: the session now running; `unconfigured`: per handover waiting for a
team that is not set up and already escalated: team, sender, item, escalation, at), `runs.jsonl` (the run log), `sessions/<run-id>.jsonl` (full stream per session), `markers/<run-id>.jsonl`
(hook markers), `tmp/<team>/` (session temp directories; never cleaned by the dispatcher), `session-settings.json`, `hook-config.json`, `lock`, `PAUSE`, `STOP` (removed by the run that ends on it), `WRAP_UP` and `wrap-up-request.json` (a
wrap-up on demand and the texts the hooks deliver, removed at its end), `console.log` (copy of the console of every `run` / `once`), `goal.json` (the current or
last goal run, for observability and `note`: path, hash, started, status, sessions and limits, slept_s, empty_continues,
guidance_pending, given_text — the goal text the product team last received —, last_verdict, last_verdict_at, result, ended — local end time), `goal-report-<YYYYMMDD-HHMMSS>.md`.

Run-log events (one JSON line each, with `time`): `dispatcher_start`, `session_start` (team, repo, handover,
phase, prompt, resume), `session_end` (outcome, exit_code, session, duration_s, auto_answers, denials,
escalations, timed_out, timeout_reason `idle_timeout | max_time`, interrupt_cause `sleep | owner | wrap_up | end_time |
owner_wrap_up`, progress_sources `hub | commits | tasks`, stream,
result tail), `resume_after_timeout` (session, reason, duration_s), `wrap_up_start` (team, handover, phase,
session, elapsed_s, extensions_used, grace_min), `wrap_up` (the same and wrap_up_session, outcome, timeout_reason,
duration_s), `suspend` (start, end in Unix s, seconds, during: team,
handover, phase of the running session or null), `interrupted` (team, handover, phase, session, cause
`dispatcher_stopped`, resumed), `stale_index_lock` (path), `auto_answer`, `question`, `nudge`, `escalation`, `denial`,
`denial_not_escalated` (team, handover, phase, session, denials: tool, input shortened to 200 characters, phase,
session, at; `ended_by`: `phase_complete` or `decision_request`), `denial_retry` (team, handover, phase, session, denials as for `denial_not_escalated` plus each
hook `reason`), `triage` (verdict, consult_session), `team_decision_sent` (team, handover, triage_team, notice),
`team_decision_send_failed` (team, handover, triage_team, error), `limit_check_start` (team, check_team, handover, session, elapsed_s,
checks_used), `limit_check` (team, check_team, handover, session, check_session, outcome, verdict
`progressing | hung` or null, reason, extension_min, duration_s, ignored, stream), `propose_without_change` (team, handover, outcome, session), `no_progress`, `stalled`, `escalation_sent` (escalation handover ID),
`escalation_send_failed` (error), `owner_answer` (action `respond | decline`, answer, session), `unconfigured_team`
(handover, sender, team, state `pending | acknowledged | returned`, item or null, escalation handover ID or null),
`waiting_for_handover` (handover, team, waits: handover, team, state; when a hold starts or its set changes),
`wait_ended` (handover, team, handovers), `waiting_for_sender` (handover, team, sender, since, configured; when a worker's decision request starts a hold), `sender_answered` (handover, team, sender, action), `usage_limit`
(window, resets_at — or backoff_minutes for the fallback), `usage_threshold` (team, handover, window, utilization,
resets_at), `usage_wait` (window, utilization, resets_at, until, minutes, cause `threshold | limit_hit`; once per
wait), `usage_resume` (window, cause), `keep_awake_setting` (mode `on | until | range`, text, until, start, end), `keep_awake` (on, at), `idle_ask` (team, cause `hub | retry | regular | time`, blocked), `idle_verdict`, `idle_verdict_invalid`, `idle_regular_limit` (team, streak), `idle_escalation_skipped` (team, items, open, waiting), `owner_duplicate_folded` (team, handover, into, keys, session, step), `owner_duplicate_kept` (the same, commented, error), `ended_goal_notice` (team, key, session, outcome, counted), `goal_start` (path, goal, hash,
max_sessions, max_hours — `null` when not set), `goal_guidance_carried` (path, recovered `stored | hash | unknown`, added_chars),
`goal_check` (team, guidance_changed, cause `goal_work_done` when goal work is done), `goal_verdict` (status,
reason, done, left, and `paused` / `goal_work` when given), `goal_paused_skip` (team, handover, phase, reason, source),
`goal_verdict_invalid`, `goal_updated` (path, hash, diff_chars), `goal_unreadable` (path), `goal_result` (status
`complete | blocked | stalled | stopped | limit`, reason, done, left, escalated, unescalated_denials, handovers, sessions, duration_s in awake time, slept_s),
`run_until` (until, strict), `run_until_reached` (until), `end_time_passed` (until, sessions_running),
`end_time_stop` (team, handover, phase, session, elapsed_s, until, grace_min), `end_time_wrap_up` (team, handover,
phase, session, elapsed_s, until, grace_min, wrap_up_session, outcome, interrupt_cause, duration_s),
`owner_wrap_up_requested` (requested, within_min, sessions: team, handover, phase, session), `owner_wrap_up_delivered`
(team, handover, session, source `tool | stop`, tool_name, after_s), `owner_wrap_up_stop` (team, handover, phase,
session, reason `grace | within | max_time`), `owner_wrap_up_resume` (team, handover, phase, session, reason,
grace_min, wrap_up_session, outcome, interrupt_cause, duration_s), `owner_wrap_up_done` (sessions: team, handover,
outcome, cause; duration_s), `stop_signal_left` (files: name, time),
`pause`, `stop` (consumed), `clear`, `hooks_not_loaded`.

## Hub contract used (read from `ho.py`, task 1.1)

Start check: `ho --version --json` (see **Compatibility of `ho`**).

Read commands: `ho inbox --json`, `ho show <ID> --json`, `ho list --from <team> --status all --json`,
`ho teams --json` (owner team check), with `HO_HUB` and `HO_TEAM` in the environment. The cockpit also reads
`ho list --to <owner team> --status all --json` (owner items) and `ho list --status all --json` as the owner team
(History: `id`, `title`, `status`, `expects`, `recipients` of every handover, archived ones included; Now: the
titles from the same list).

Write commands (escalation handovers, and the review cycle of a reviewer team — see **Reviewer team**; other team handovers are never changed):
`HO_TEAM=<escalated team> ho new --to <owner_team> --expects response --auto-close --tag escalation --ref <item>
--title ... --body - --json` (UTF-8 body on stdin), `ho close <escalation ID> --force -m "declined by owner"` (only
if a declined escalation handover is still open), and `ho sync` after each write. With a reviewer team: `HO_TEAM=<technical team> ho new --to <reviewer> --expects response --tag review --ref <task>` (the review request), `ho comment <task> --body -` (the verdict), `ho close <request>`, `ho return <request> --to <reviewer>` (an answer without a verdict line) and `HO_TEAM=<sender> ho return <task> --to <technical team>` (a rejected verdict). `respond` and `decline` both
auto-close the escalation handover (checked with ho on 2026-10-19).

- `inbox`: `team`, `action_required[]`, `to_review[]`, `updates[]`, `warnings[]`; items: `id`, `title`, `from`,
  `to`, `expects` (`ack | done | response`), `status` (`open | resolved | closed`), `recipients` {team: state},
  `my_state` (`pending | acknowledged | done | answered | declined | returned`), `priority`, `due`, `tags`,
  `refs`, `auto_close`, `created`, `last_activity`, `archived`, `path`.
- `show`: the same summary plus `body`, `events[]` (`at` UTC `YYYY-MM-DDTHH:MM:SS.mmmZ`, `team`, `action`
  — `ack | done | respond | decline | return | close | comment | seen` —, optional `target` for `return`,
  `body`, `file`), `invalid_events`, `allowed_actions` (when a team is given). Closed handovers move to
  `archive/` but `show` still finds them.
- `list`: `items[]` (summaries). Errors: JSON `{"error": {"code", "message"}}` with exit codes 1 (bad input),
  2 (not found), 3 (action not allowed now), 4 (hub integrity) — mapped to `HoUsageError`, `HoNotFound`,
  `HoLifecycleError`, `HoIntegrityError`.
- Time limit: each `ho` call gets 120 s of **awake time** (a sleep of the computer during the call adds nothing).
  A call with no answer by then is killed with its process tree and fails as `HoTimeout` (a `HoError`): the
  console shows e.g. `! ho show <ID> failed: no answer within 120 s` and the run goes on. A read (`inbox`, `show`,
  `list`) that was killed or left hanging by a sleep (it ended without JSON, or timed out, and a sleep fell inside
  the call) is run once more; write commands (`new`, `close`, `sync`) are never re-run.
- `ho init <path> --teams id=Name,...` (names must not contain commas). Recency uses the newest non-`seen`
  event, the same rule as `last_activity`.

## Tests and sandbox

```
python -m pytest radark/tests -q                                   # fake ho / claude; the fake claude runs the real hooks
python radark/sandbox/make_sandbox.py <scratch-dir> [--force] [--reviewer]  # throw-away hub + team repos
python -m radark --config <scratch-dir>/radark.toml once
```

Put the sandbox outside the system temporary directory (`$TEMP`): the guard's `temp` rule denies a session's
commands that name a path there, so a sandbox inside it would have every command denied. `make_sandbox.py` warns.

## Verification results (2026-10-17, Claude Code 2.1.302, Python 3.12.10, Windows 11)

| Check | Result |
|---|---|
| Hooks fire (exec form via `--settings`) | yes — `hooks_loaded` in every session, with Git Bash installed |
| `AskUserQuestion` in `-p` | **not offered**, with and without `--permission-prompts none` (absent from the `init` tool list; `ToolSearch` finds nothing). Design D2 "removed" case: questions arrive only as plain text at `Stop`; the `PreToolUse` hook stays as a safeguard |
| `Stop` nudge | fires once, the session then ends (`stop_hook_active`); `last_assistant_message` is delivered |
| Usage limit | a real limit hit gave `StopFailure` → `usage_limit` marker, exit 1, outcome `usage_limit` |
| Usage reports in the stream | `rate_limit_event` lines (45 in 4 saved sessions), only `status: "allowed"` seen so far: `{"type":"rate_limit_event","rate_limit_info":{"status":"allowed","resetsAt":1792281000,"rateLimitType":"five_hour","overageStatus":"rejected","isUsingOverage":false,"unifiedWindows":{"five_hour":{"utilization":0.57,"resetsAt":1792281000},"seven_day":{"utilization":0.34,"resetsAt":1792652400}}}}`; utilization grows by about 0.01 per event. Without `unifiedWindows` the top-level `rateLimitType` / `utilization` / `resetsAt` is read; malformed parts are ignored |
| End to end (`once` ×4) | propose (64 s, change name captured) → apply + `ho done` (36 s) → author review + `close` (45 s) → archive (49 s, change moved to `archive/`) → "Nothing to do" |
| Triage, technical question | verdict `technical` (consultation 12 s), session resumed, choice recorded in the change |
| Triage, product question | verdict `product` ("name the product"), recorded in the change as a product decision; the resumed session knew the question |
| Consultations change nothing | product repository HEAD and status unchanged; no hub commit or event during consultations |
| Escalation | a "push to the remote?" question → `waiting_for_owner`, listed by `escalations`, skipped by selection, `clear` restores it |
| Dry run on the real hub | two `review` items for `backend` listed, nothing started; hub and all four team repositories unchanged (HEAD + status) |

Deviations and notes:

- **Agents follow the standing rule over handover text.** Asked by a handover to "end your turn with this question",
  the agent decided itself instead. Triage and escalation were therefore exercised with a sandbox-only driver that
  swaps the standing rule for one that lets such test questions through; the dispatcher code was unchanged.
- **Untrusted workspaces:** in `-p`, `permissions.allow` from a repository's `.claude/settings.json` is ignored until
  the folder has been trusted once interactively (stderr says so). The sandbox ran on `auto` mode alone; the real team
  repositories are already trusted.
- Every session ends with one nudge turn (the `Stop` hook cannot tell a finished phase from an early stop); the cost
  was a few seconds per session.
- Additions beyond the design text: a plain-text question with an escalation keyword at `Stop` is escalated for any
  team (otherwise it would be nudged); consultations also get `--tools Read,Grep,Glob` (not only `--allowedTools`)
  and no nudge; progress is counted from the item's first session so a triage resume does not count as "no progress";
  product triage covers every team by default (owner decision, 2026-10-17).
