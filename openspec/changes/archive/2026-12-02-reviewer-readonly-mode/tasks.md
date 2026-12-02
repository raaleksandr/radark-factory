## 1. Configuration (design M1, M6)

- [x] 1.1 `radark/config.py`: `Team.readonly_mode` (default `"strict"`) and `Team.readonly_allow` (tuple, duplicates
      dropped, order kept); parse `readonly` / `readonly_allow` of a `[[teams]]` entry; `ConfigError` (exit 2, also
      from `check`) naming the team and the key for: either key on a non-reviewer, an unknown mode, `readonly_allow`
      with `"strict"`, `"checks"` without a non-empty list, an entry that is not a non-empty string or contains `;`,
      `&`, `|`, `<`, `>`, a backtick, `$(` or a newline
- [x] 1.2 `review_lines`: append `readonly: strict` / `readonly: checks, N allowed` to each reviewer
      (`qa (focus: …, up to 3 rounds, readonly: checks, 2 allowed)`); shown by `check`, `dry-run` and the start summary

## 2. Hook environment (M4)

- [x] 2.1 `radark/runner.py` `session_env`: for a reviewer session set `HARNESS_READONLY_MODE` and, in checks mode,
      `HARNESS_READONLY_ALLOW` (JSON array); remove both otherwise, like `HARNESS_READONLY`

## 3. Guard (M2, M3, M5, M7)

- [x] 3.1 `radark/hooks/guard.py`: read the mode and the allow list from the environment (missing / unknown /
      malformed → strict); word-wise prefix matching per M2 (normalised `\` → `/`, leading `./`; program by base name,
      case-folded, `.exe` dropped, when the entry's program has no `/`)
- [x] 3.2 `_segment_readonly` accepts a matching segment in checks mode (also through `xargs`); output redirection,
      unresolved `$(` / backtick / variables and file-writing tools stay denied as today
- [x] 3.3 `readonly_reason` in checks mode names the allowed commands (cut at 300 characters); strict reason unchanged;
      update the module docstring

## 4. Prompts (M5)

- [x] 4.1 `radark/prompts.py`: `readonly_rules(team)` replaces `READONLY_RULES` (strict: the v0.11.0 text verbatim;
      checks: the list of commands allowed in place, the comparison sentence kept); `verdict_prompt` and the reviewer
      act prompt in `radark/__main__.py` pass the team
- [x] 4.2 The new texts still name no subject of review (the check of `test_engine_texts_name_no_subject_of_review`
      covers both modes)

## 5. Tests (`radark/tests/test_reviewer.py` and the guard tests; fakes only)

- [x] 5.1 Config: default strict; valid checks with an allow list; each error of 1.1 (exit 2 and `check`)
- [x] 5.2 Guard strict (default, and with no mode in the environment): `python tools/ledger.py --check` in the
      reviewed repository denied with the v0.11.0 reason; regression of M7: `git status --porcelain | wc -l`,
      `git diff --name-only HEAD~1 | grep spec; git status --porcelain | wc -l`, the PowerShell
      `git status --porcelain | Measure-Object -Line` not denied
- [x] 5.3 Guard checks with `readonly_allow = ["python tools/ledger.py --check"]`: the command, with trailing words,
      with `python.exe` / a full interpreter path, after `cd <repo> &&`, and piped into `head` pass; near misses
      (`--checkall`, `python tools/ledger.py`, `python tools/other.py --check`) denied with the reason naming the
      allowed command; writing commands (`git commit -am x`, `… --check > out.txt`, `… --check | tee x`) denied;
      `Write` into the reviewed repository denied; a malformed `HARNESS_READONLY_ALLOW` behaves strict
- [x] 5.4 Before/after comparison in checks mode: a fake reviewer session in checks mode that changes the reviewed
      repository → `readonly_violation`, the verdict is not processed (as the strict test)
- [x] 5.5 Two reviewers `qa` (checks, two entries) and `security` (strict) on `app`: each session's environment carries
      its own mode; the same command is allowed for `qa` and denied for `security`; each verdict prompt has its own
      read-only paragraph (strict text identical to v0.11.0); the `Review:` line shows both modes
- [x] 5.6 Adjust only the existing tests that assert the `Review:` line exactly, and name them in the `ho done`
      result: `test_valid_reviewer_config`, `test_check_command_shows_the_review_cycle`,
      `test_dry_run_and_plan_show_the_review_step`, `test_focus_from_a_profile_template_and_the_team_key_first` and the
      tests using the module constant `LINE2` (the line gains `, readonly: strict`); `test_engine_texts_name_no_subject_of_review`
      moves from `READONLY_RULES` to `readonly_rules(...)` of both modes

## 6. Docs and sandbox (public repository: neutral names only)

- [x] 6.1 `radark/README.md` "Reviewer team" / "Read-only enforcement": the two keys, matching rules (word-wise prefix,
      write specific entries), what stays denied, the comparison for every mode, `qa` (checks) and `security`
      (strict) example; configuration table rows for `readonly` and `readonly_allow`; the `Review:` line example
- [x] 6.2 `README.md`: one sentence that a reviewer's read-only strictness is configured per team
- [x] 6.3 `radark/sandbox/make_sandbox.py --reviewer`: leave `qa` strict, add a commented `readonly` example to the
      generated configuration

## 7. Verify and report

- [x] 7.1 Full suite `radark-test-slot python -m pytest radark/tests`, all green; failing or flaky tests per
      `$HO_HUB/AGENTS.md` §10, reported in the result
- [x] 7.2 Sandbox check: `make_sandbox.py <dir> --reviewer`, set `readonly = "checks"` with one entry by hand,
      `dry-run` shows `readonly: checks, 1 allowed`; a bad value stops `check` with exit 2
- [x] 7.3 Commit locally (no push, tag, release or reinstall); `ho done HO-20261202-liws -m "<summary, adjusted
      tests, assumptions of design M1, M2, M6, M7>"`, then `ho sync`

## Notes (propose)

- Names and shape chosen by the team, as the handover allows: `readonly = "strict" | "checks"`, `readonly_allow`
  (design M1). `"checks"` without entries is an error rather than a silent strict mode.
- Entries are word-wise prefixes that allow trailing words (design M2); the owner keeps them specific, and the
  before/after comparison remains the safety net.
- The `Review:` line shows `readonly: strict` for reviewers without the keys (design M6); nothing else changes for them.
- Per-segment judgement of plain read-only pipelines already exists in v0.11.0 (design M7); only regression tests are
  added.

## Notes (apply)

- An allow entry never matches a segment that still has an unresolved `$(...)`, backtick or variable (design M3:
  such a segment is denied in every mode), so `python tools/ledger.py --check $(cat flags)` stays denied.
- An entry with an empty or unbalanced quoted word (`make ""`) is a configuration error, as the words of an entry must
  be non-empty (design M1).
- The fake `claude` now records `HARNESS_READONLY`, `HARNESS_READONLY_MODE` and `HARNESS_READONLY_ALLOW` of a session,
  so a test can check the mode a session got.
- The sandbox's reviewer example uses `git fsck --no-progress` as the commented allowed command: a git subcommand
  that is not on the built-in read-only list and writes nothing.

## 8. Product return of HO-20261202-liws (live line shapes, strict mode)

- [x] 8.1 Guard: split a line at separators outside quotes only (design M8); the output-redirection check ignores
      quoted text
- [x] 8.2 Guard: `cp` / `Copy-Item` / `mkdir` writing only into the reviewer's folder or the session temp directory
      count as read-only for the reviewed repositories; links, unknown targets and `mv` stay denied (M9)
- [x] 8.3 Guard: a command substitution in a pipeline that touches a reviewed repository is denied (M10)
- [x] 8.4 `test_guard.py`: the five shapes (1, 2a, 2b, 3, 4) in strict mode on the `review` fixture and on the live
      layout (session temp under the run directory, clone with `.git` and `origin`, `..`, `\` and `/` paths); quoted
      separators and redirects; quotes that must not hide a write; copies allowed and denied; a symlink to the
      repository
- [x] 8.5 Design M8 (cause of the live denials of shapes 1 and 2a, layout ruled out), M9, M10; delta spec scenarios;
      `radark/README.md` "Read-only enforcement"
- [x] 8.6 Full suite via `radark-test-slot`, commit locally, `ho done`

## Notes (apply, product return)

- Shapes 1 and 2a pass on v0.11.0 as published; the live denials came from the `grep` patterns (a `|`, `;`, `&` or
  `>` inside quotes), which the neutralised shapes no longer had (design M8).
- The strict deny reason and prompt stay v0.11.0's text; all five shapes now pass, so no case needed a new reason.
