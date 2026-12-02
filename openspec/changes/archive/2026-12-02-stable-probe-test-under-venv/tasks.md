# Tasks

Handover: HO-20261202-ziyb. Archiving and spec sync are a separate phase after the author closes the handover;
`ho done` is the last step here.

## 1. Reproduce

- [x] 1.1 Create a temporary venv on Windows outside `pipelines/*/.harness` and any real hub (install `pytest` only;
      the tests import `radark` from the working tree) and run `radark/tests/test_cockpit_now.py` with its
      `python.exe`: `test_probe_readonly_held_free_and_missing` fails; with the base Python the file passes.

## 2. Fix the test helper

- [x] 2.1 In `radark/tests/test_machine.py`, `hold_in_child` starts the holder with
      `getattr(sys, "_base_executable", None) or sys.executable` (design D1).
- [x] 2.2 The `HOLD` script prints `ready <pid>`; `hold_in_child` checks the line and asserts the PID equals
      `proc.pid` with a message naming a launcher as the cause (design D2). No retries, skips or added sleeps.

## 3. Production check

- [x] 3.1 Re-check design D3 against the code (every place that starts `sys.executable` and every kill or liveness
      check by PID); fix here a real bug of the same cause, otherwise list the result for the `ho done` summary.

## 4. Verify

- [x] 4.1 `radark/tests/test_cockpit_now.py` passes 10 runs in a row under the venv and 10 under the base Python; the
      other users of the helper (`test_machine.py`, `test_cockpit_now_ho.py`) pass under both.
- [x] 4.2 Full suite: `radark-test-slot python -m pytest radark/tests` passes; failures or flakes follow hub AGENTS.md §10.
- [x] 4.3 Remove the temporary venv; the diff holds no private paths, names or hub excerpts.
- [x] 4.4 Commit locally (no push, tag, release or reinstall), citing HO-20261202-ziyb.
- [x] 4.5 `ho done HO-20261202-ziyb -m "<summary: cause, fix, run counts, production check result>"`.

## Notes (apply)

- 1.1: the temporary venv (Python 3.12, `pytest` only) was created in the dispatcher's temporary directory, which
  holds no hub; the test failed there at the probe after `kill`, the base Python passed.
- 2.2: when the setup check fails, `hold_in_child` kills the started process before the assertion, so a failed setup
  leaves no holder sleeping behind.
- 3.1 result: no bug of the same cause. Production code starts `sys.executable` only for the `radark-test-slot`
  wrappers (`machine.write_wrappers`) and hook commands (`runner`); neither is killed or probed by that PID. Every
  record (instance, run lock, `goal.json`, test-slot and session-slot records) stores `os.getpid()` of the running
  interpreter, which under a venv is the process that holds the lock; `pid_alive`/`process_started` check those PIDs.
  Sessions are ended as a tree (`kill_tree`/`kill_pid_tree`, `taskkill /T` on Windows; process group on POSIX).
- 4.1: `test_cockpit_now.py` 10/10 under the venv and 10/10 under the base Python; `test_machine.py` +
  `test_cockpit_now_ho.py` pass under both (80 passed each).
- 4.2: full suite under the base Python via `radark-test-slot`: 1357 passed.
