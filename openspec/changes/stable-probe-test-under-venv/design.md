# Design

## Context

`hold_in_child` starts a child Python that takes an OS lock (`FileLock`) and sleeps; `kill(proc)` calls
`proc.kill()` and `proc.wait(10)`. Several tests assert that the lock is free right after `kill`.

Under a Windows venv, `sys.executable` is `<venv>\Scripts\python.exe`, a launcher that starts the base interpreter
(`sys._base_executable`) as a child inside a job object. Reproduction in the propose session (temporary venv outside
the harness and any hub, Python 3.12):

- `test_probe_readonly_held_free_and_missing` fails at the probe after `kill` (`probe_readonly` is True);
- the launcher has one child, the base `python.exe`; after `kill(proc)` the lock stays held about 13 ms, then is free
  (the child is ended when the launcher's job closes; no orphan);
- under the base Python `proc` is the holder itself and the lock is free at once.

Other tests that use the helper wait for the lock (`acquire(5)`) or pass by timing; the cockpit probe test asserts at
once, so it fails every time.

## Goals / Non-Goals

**Goals:** the process the test kills and waits for is the lock holder, under a venv and the base Python; the file
passes 10/10 under both; the full suite passes.

**Non-Goals:** changing `probe_readonly`, `FileLock` or any production code; adding retries, waits or skips.

## Decisions

### D1. Start the holder with the base interpreter

`hold_in_child` runs `getattr(sys, "_base_executable", None) or sys.executable`. The holder script needs only the
standard library and `radark` from the repository root (already put on `sys.path` by the script), so the venv's
site-packages are not needed. With no launcher, `proc.kill()` + `proc.wait()` end and wait for the holder itself -
exactly the path that passes under the base Python today.

Alternatives considered:
- *Kill the process tree in `kill()` (`taskkill /T /F`) and wait for the real child*: needs the child's PID and a
  Windows-specific wait (`OpenProcess` + `WaitForSingleObject` via ctypes); more code in a test helper for the same
  result.
- *Wait until the lock is free after `kill`*: a polling wait hides the cause and is the kind of fix hub AGENTS.md §10
  rules out.

`sys._base_executable` is a private attribute, present on CPython 3.11+ on every platform (equal to `sys.executable`
outside a venv). The fallback keeps the helper working where it is missing.

### D2. Guard: the holder is `proc`

The holder prints `ready <pid>` with its `os.getpid()`; `hold_in_child` asserts that PID equals `proc.pid`. If a
launcher is ever in between again (another Python distribution, a shim), the test fails at setup with a message that
names the cause, not with a racy assertion later.

### D3. Production code: no fix in this change

Checked for the same cause (a PID of a launcher killed or treated as a lock holder):
- instance records, the run lock and `goal.json` store `os.getpid()` of the running interpreter, which under a venv is
  the base interpreter that holds the lock - liveness checks see the right process;
- session processes and leftovers are ended as a tree (`kill_tree`/`kill_pid_tree` with `taskkill /T`, the session
  job object), so a launcher's child goes with it;
- `radark-test-slot` wrappers and hook commands start `sys.executable` but are never killed or probed by that PID.

Apply re-checks this list against the code and reports it in `ho done`; if a real bug of the same cause turns up, it is
fixed here.

## Risks / Trade-offs

- [Running the base interpreter skips the venv's site-packages] -> the holder imports only the standard library and
  `radark` from the repository root; a future import of a third-party package there would fail loudly, not silently.
- [Private attribute] -> fallback to `sys.executable`, and D2 makes a remaining launcher visible.

## Assumptions

- Unattended run: the way of fixing (D1 + D2) was chosen by the team, as the handover allows; recorded here.
