## 1. Guard (`radark/hooks/guard.py`, rule `readonly`)

- [x] 1.1 `PS_READERS` (design P1): `foreach-object`, `%`, `foreach`, `?`, `format-wide`, `fw`, `format-custom`,
      `fc`, `format-hex`, `fhx`, `out-host`, `oh`, `out-null`, `get-member`, `gm`, `group-object`, `group`,
      `convertto-json`, `convertfrom-json`; consulted by `_segment_readonly` only for the PowerShell tool; `RO_READERS`
      not widened
- [x] 1.2 `split_line` for PowerShell: brace depth outside quotes, no cut at depth > 0; unbalanced braces → the plain
      split (P2); Bash unchanged
- [x] 1.3 Script blocks (P3): cut every unquoted `{ … }` out of a PowerShell segment (also after `-Process`,
      `-FilterScript`, `-Begin`, `-End`, `-Property`, and inside a calculated property `@{ n = …; e = { … } }`) and
      judge it with the line procedure (recursively), same `allow`, `own`, cwds and `unsure`; `$_` / `$PSItem` are
      unknown values; a hashtable literal with anything but literal keys / literal values / script blocks → deny
- [x] 1.4 Value statements (P4): operands (`$name[.Member][index]`, `${name}`, `$env:NAME`, `$_`, `$PSItem`,
      `$true` / `$false` / `$null`, quoted strings, numbers, barewords after a comparison operator) joined by the listed
      operators or `,`; `(`, `::`, a leading `[`, `&` / `.` as a word, assignment operators → not a value statement;
      allowed as a statement and as a pipeline head; PowerShell only
- [x] 1.5 Pipeline assignment (P5): `$name = <rest>` (also `$env:NAME`, `${name}`) that is not a literal assignment →
      `<rest>` judged as the segment's command words; the variable's literal value is dropped (later uses unresolved);
      `+=` and friends and a cast left of `=` → deny
- [x] 1.6 Writers (P6) are not added anywhere; check that `New-Item -ItemType Junction … -Value <app>` makes the
      pipeline touched and denies
- [x] 1.7 Update the module docstring and `readonly_rule`'s docstring (P9)

## 2. Tests (`radark/tests/test_guard.py`, fakes only, neutral paths)

- [x] 2.1 Live line: `$src = Get-ChildItem <app>\node_modules\.pnpm -Directory -Filter "typescript@*" |
      Select-Object -First 3; $src.FullName; Test-Path <app>\node_modules\typescript` with cwd = reviewed repository,
      the reviewer's folder and an unrelated directory, `\` and `/` paths → not denied
- [x] 2.2 Readers both ways, parametrized: each of `Get-ChildItem`/`gci`/`ls`/`dir`, `Get-Content`/`gc`/`cat`/`type`,
      `Select-String`/`sls`, `Test-Path`, `Get-Item`, `Resolve-Path`, `Measure-Object`, `Select-Object`,
      `Where-Object { $_.Length -gt 0 }`, `?`, `ForEach-Object { $_.FullName }`, `%`, `Sort-Object`, `Format-Table`,
      `Format-List`, `Format-Wide`, `Format-Custom`, `Out-String`, `Group-Object`, `Get-Member` on a
      reviewed-repository path → not denied
- [x] 2.3 Writers both ways, parametrized: `Out-File <app>\x`, `Set-Content <app>\x y`, `Add-Content <app>\x y`,
      `New-Item <app>\x`, `Remove-Item <app>\x`, `Copy-Item <temp>\x <app>\x`, `Move-Item <app>\x <temp>\x`,
      `Rename-Item`, `Clear-Content`, `Invoke-Expression`, `New-Item -ItemType Junction -Path <temp>\l -Value <app>`,
      `New-Item -ItemType SymbolicLink …` into it, an unknown cmdlet `Format-Foo` → denied
- [x] 2.4 Variables: `$x = Get-ChildItem <app> | Select-Object -First 1; $x.FullName; $x | Select-Object Name` →
      not denied; `$f = Get-ChildItem . -Filter *.md | Select-Object -First 1; Set-Content $f x` (cwd = repository) →
      denied; `$x += Get-ChildItem <app>`, `[int]$n = …`, `$x.Delete()`, `[IO.File]::WriteAllText(…)`, `& $x` with
      the repository named → denied
- [x] 2.5 Script blocks: `Get-ChildItem <app> | ForEach-Object { Set-Content $_.FullName x }`,
      `… | Where-Object { Remove-Item $_ }`, `… | Sort-Object { Remove-Item $_.FullName }`,
      `… | ForEach-Object { $_.Name; Remove-Item $_ }`, `… | ForEach-Object { $_ > out.txt }` (cwd = repository) →
      denied; `… | ForEach-Object { $_.Name > <temp>\n.txt }` and `… | Select-Object @{n='p'; e={ $_.FullName }}` →
      not denied; an unbalanced `{` → denied
- [x] 2.6 Checks mode with `readonly_allow = ["python tools/ledger.py --check"]`: the live line passes;
      `Get-ChildItem <app> | ForEach-Object { python tools/ledger.py --check }` passes, `… { python tools/ledger.py }`
      denied
- [x] 2.7 Unchanged behaviour: Bash `x=$(ls <app>)` still denied, Bash `{ ls; }` handling unchanged, the RB-047
      redirect tests and the existing PowerShell assignment test still pass; non-reviewer sessions unaffected

## 3. Docs (public repository: neutral names only)

- [x] 3.1 `radark/README.md` "Read-only enforcement": PowerShell reading cmdlets, value reads, assignment of a
      read-only pipeline, script blocks judged like lines; what stays denied (P6)

## 4. Verify and report

- [x] 4.1 Full suite `radark-test-slot python -m pytest radark/tests`, all green; failing or flaky tests per
      `$HO_HUB/AGENTS.md` §10, reported in the result (not retried away, not skipped)
- [x] 4.2 `openspec validate reviewer-readonly-powershell-cmdlets`
- [x] 4.3 Commit locally (no push, tag, release or reinstall); `ho done HO-20261202-7siw -m "<summary, the tightened
      script-block case and assumptions P1, P6, P7>"`, then `ho sync`

## Notes (propose)

- Found while checking the live line: script blocks are not looked at today, so `Where-Object { Remove-Item $_ }` on
  a reviewed repository passes. The handover asks that a writing script block stays denied; P3 closes this for every
  command and is reported in the result as a tightening.
- "`Format-*`" is read as an explicit list of the formatting cmdlets (P1), not a prefix: unknown names fail closed.
- `New-Item` stays denied also into the reviewer's own places (the handover lists it as denied; `mkdir` / `md` pass
  there already, M9).
- "The `checks` allow list keeps its meaning" is read as: the list is matched as before, also inside script blocks;
  reading cmdlets are read-only in both modes (P7).

## Notes (apply)

- Also denied, found while implementing (fail closed, same spirit as P4/P6): in a touched PowerShell pipeline an
  unquoted `(` anywhere in a command's words — a grouping `( ... )` in argument mode runs the commands inside it
  (`Get-Content (Remove-Item x)` passed before as a `Get-Content` reader). This also denies the `foreach ($x in ...)`
  loop keyword; `ForEach-Object` / `%` in a pipeline pass.
- A `cd` / `Set-Location` / `Push-Location` / `Pop-Location` inside a script block denies in a touched pipeline, and
  any block holding such a word makes the directory of the rest of the line unknown (as `cd -` does).
- A segment after the PowerShell call operator `&` is never a value statement (`& $x` denies); a bare `{ ... }`
  statement denies.
- The words of a script block count for "touched" (a relative path into a reviewed repository inside a block).
- Script blocks nest at most 16 deep; deeper denies.
- Full suite (4.1): 1683 passed, 1 failed — `test_parallel.py::test_idle_ask_next_to_a_long_apply` (prompt lacked the
  "Work in progress right now" line); it passes alone and with its whole file (50 passed): flaky, unrelated to the
  guard, reported per AGENTS.md §10, not retried away or skipped.

## Notes (archive)

- Archived after the author closed HO-20261202-7siw; the delta for `Read-only reviewer sessions` was synced into
  `openspec/specs/harness-dispatcher/spec.md` (requirement text replaced, five scenarios added).
