# Tasks

Handover: HO-20261202-ziyb. Archiving and spec sync are a separate phase after the author closes the handover;
`ho done` is the last step here.

## 1. Reproduce

- [ ] 1.1 Create a temporary venv on Windows outside `pipelines/*/.harness` and any real hub (install `pytest` only;
      the tests import `radark` from the working tree) and run `radark/tests/test_cockpit_now.py` with its
      `python.exe`: `test_probe_readonly_held_free_and_missing` fails; with the base Python the file passes.

## 2. Fix the test helper

- [ ] 2.1 In `radark/tests/test_machine.py`, `hold_in_child` starts the holder with
      `getattr(sys, "_base_executable", None) or sys.executable` (design D1).
- [ ] 2.2 The `HOLD` script prints `ready <pid>`; `hold_in_child` checks the line and asserts the PID equals
      `proc.pid` with a message naming a launcher as the cause (design D2). No retries, skips or added sleeps.

## 3. Production check

- [ ] 3.1 Re-check design D3 against the code (every place that starts `sys.executable` and every kill or liveness
      check by PID); fix here a real bug of the same cause, otherwise list the result for the `ho done` summary.

## 4. Verify

- [ ] 4.1 `radark/tests/test_cockpit_now.py` passes 10 runs in a row under the venv and 10 under the base Python; the
      other users of the helper (`test_machine.py`, `test_cockpit_now_ho.py`) pass under both.
- [ ] 4.2 Full suite: `radark-test-slot python -m pytest radark/tests` passes; failures or flakes follow hub AGENTS.md §10.
- [ ] 4.3 Remove the temporary venv; the diff holds no private paths, names or hub excerpts.
- [ ] 4.4 Commit locally (no push, tag, release or reinstall), citing HO-20261202-ziyb.
- [ ] 4.5 `ho done HO-20261202-ziyb -m "<summary: cause, fix, run counts, production check result>"`.
