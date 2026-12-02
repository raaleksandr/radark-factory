## 1. Guard (`radark/hooks/guard.py`, rule `readonly`)

- [x] 1.1 Split each segment's expanded tokens into command words and redirections (design W1): output forms `>`,
      `>>`, `>|`, `N>`, `N>>`, `&>`, `&>>`, `*>`, `*>>` with an attached or following target; input forms `<`, `N<`,
      heredoc openers and `<<<` dropped; a redirect without a target or another form → the segment is unknown (deny)
- [x] 1.2 Redirect targets pass only through `_only_inside(target, own, roots, cwds)` (W2); glob characters and
      unresolved words fail
- [x] 1.3 `Out-File`, `Set-Content` / `sc`, `Add-Content` / `ac`: written paths by parameter prefix (W3); unknown
      parameters and missing paths deny; such a segment counts as read-only when every path passes W2
- [x] 1.4 Replace the pipeline-wide `WRITES_OUTPUT` denial with W4: per-segment redirect and cmdlet checks, `tee` /
      `tee-object` still denied, command substitutions still denied (M10), command words checked by
      `_segment_readonly` (the `checks` allow list matched against the command words without redirections, W6)
- [x] 1.5 Keep "touched" covering redirect targets (W5); keep literal-assignment expansion as the only variable
      resolution (W7)
- [x] 1.6 Update the module docstring and `readonly_rule`'s docstring

## 2. Tests (`radark/tests/test_guard.py`, fakes only, neutral paths)

- [x] 2.1 Live shape 1: `F=<temp>/verdict.md; cat > "$F" <<'EOF2'` + body + `EOF2` with cwd = reviewed repository,
      from the reviewer's folder, on the `review` fixture and the real layout (`\` and `/` paths) → not denied
- [x] 2.2 Live shape 2: `git -C <app> show <c> -- <file> > <temp>/diff.txt; wc -l <temp>/diff.txt` from the reviewer's
      folder and from the repository → not denied; also `>>`, `2>`, attached `><temp>/x`, quoted target
- [x] 2.3 Denied: `> out.txt` and `> ./sub/out.txt` with cwd = repository, `> <app>/out.txt` from anywhere, a target
      through a symlink in the session temp pointing into the repository, `> "$UNKNOWN/x"`, `> $(echo x)`,
      `` > `echo x` ``, `> <temp>/*.txt`, a `>` without target, `| tee <temp>/x`
- [x] 2.4 PowerShell: `git show a1 | Out-File <temp>\x.txt`, `Out-File -FilePath <temp>\x.txt -Encoding utf8`,
      `Set-Content -Path <temp>\x.txt -Value y`, `Add-Content <qa>\notes.md y`, `git log -1 > <temp>\x.txt` with
      cwd = repository → not denied; `Out-File <app>\x.txt`, `Set-Content x.txt` (cwd = repository),
      `Set-Content -Path <temp>\x -Filter *`, `Tee-Object` → denied
- [x] 2.5 Checks mode with `readonly_allow = ["python tools/ledger.py --check"]`: `… --check > <temp>/l.txt` passes;
      `… --check > out.txt` (cwd = repository) and `python tools/ledger.py > <temp>/l.txt` denied
- [x] 2.6 Unchanged behaviour: the existing redirect tests (`echo x > {app}/f`, `| tee {app}/copy.py`, `LEDGER >
      out.txt`, `| Out-File x`, `grep "x" f > "out|x"`, `Out-File "a|b"`) still deny; the multi-line loop-variable
      script naming the repository still denies; the before/after comparison test still voids a verdict
- [x] 2.7 Non-reviewer sessions: a redirect into the system temp is still the `temp` rule's denial; no change for a
      session without `HARNESS_READONLY`

## 3. Docs (public repository: neutral names only)

- [x] 3.1 `radark/README.md` "Read-only enforcement": redirects and `Out-File` / `Set-Content` / `Add-Content` into
      the reviewer's folder or the session temp count as writes into its own places from any directory; what stays
      denied (target in the repository, unresolved target, `tee`)
- [x] 3.2 `radark/README.md` "Read-only mode per reviewer": "output redirection outside the reviewer's own places"

## 4. Verify and report

- [x] 4.1 Full suite `radark-test-slot python -m pytest radark/tests`, all green; failing or flaky tests per
      `$HO_HUB/AGENTS.md` §10, reported in the result
- [x] 4.2 `openspec validate reviewer-redirect-own-places`
- [x] 4.3 Commit locally (no push, tag, release or reinstall); `ho done HO-20261202-3so7 -m "<summary, assumptions W6
      and the Non-Goals>"`, then `ho sync`

## Notes (propose)

- Redirect after an allowed command in `checks` mode is judged like any redirect (design W6): allowed into the
  reviewer's own places, denied elsewhere. Read as "the allow list keeps its meaning (no widening)".
- `tee` / `Tee-Object` stay denied and `$TEMP` / `$env:TEMP` are not resolved (design Non-Goals): the handover does
  not ask for them; both fail closed.
- The deny reason and the reviewer prompts stay as in v0.12.0: they already say a reviewer writes only in its own
  folder or the session temp directory.

## Notes (apply)

- `>|` and `&>` / `&>>` are no longer cut by the line splitter: `|` right after `>` and `&` right before `>` are part
  of the redirection (`SEPARATOR` in `guard.py`). Before, `&>` became a background `&` and a lone `> file` segment.
- A redirect target in a reviewed repository makes the pipeline touched also when it is glued to the `>`
  (`echo x >/repo/f` from the reviewer's folder): before, such a target was not seen and the line was not judged (W5).
- A relative redirect or cmdlet target after a `cd` to an unknown directory (`cd -`, a variable) does not count as
  an own place (fail closed); an absolute one does.
- `sc` / `ac` count as `Set-Content` / `Add-Content` only in the PowerShell tool: in Bash `sc` is the Windows service
  tool. PowerShell common parameters (`-ErrorAction`, `-Verbose`, ...) on an output cmdlet are not known and deny
  (W3, fail closed).
- A `>` glued to a word (`git log -1>x`) is not parsed and denies in a touched pipeline, as before.
- Full suite (4.1): 1556 passed, 1 failed: `test_sleep.py::test_sleep_reported_once` (expected stamp 23:02, line
  printed 23:01: the expected `hm.stamp()` is taken after a minute boundary under load); it passes 3/3 alone. A flake
  unrelated to this change, reported per `$HO_HUB/AGENTS.md` §10, not retried or skipped.

## Notes (archive)

- 4.3 checked at archive: the change was committed in 24dc3fd and the author closed HO-20261202-3so7.
