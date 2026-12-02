# Proposal: read-only PowerShell cmdlets on a reviewed repository are allowed like their Bash twins

Handover: **HO-20261202-7siw** (product backlog item RB-048, found by replaying the day's denials against the
installed v0.12.0 guard). Related: HO-20261202-3so7 (RB-047, `reviewer-redirect-own-places`), whose rules for the
reviewer's own places stay.

## Why

A strict reviewer that reads a reviewed repository from PowerShell is denied where the same reading in Bash passes.
Live shape (neutral paths):

```
$src = Get-ChildItem <app>\node_modules\.pnpm -Directory -Filter "typescript@*" | Select-Object -First 3; $src.FullName; Test-Path <app>\node_modules\typescript
```

is denied from any directory, while `ls` / `cat` / `grep` on the same paths pass. Checked against the current guard
(rule `readonly`, `radark/hooks/guard.py`):

- `Get-ChildItem … | Select-Object -First 3` and `Test-Path …` alone already pass;
- `$src = <pipeline>` is denied: only an assignment of a *literal* is understood, so `$src` is read as the program
  name of the segment;
- `$src.FullName` is denied the same way (a value read is not a command the guard knows);
- `… | ForEach-Object { $_.Name }`, `% { … }` and `Format-Wide` / `Format-Custom` are denied (not in the reader
  list).

The same check found a hole in the other direction: a script block is never looked at, so
`Get-ChildItem <app> | Where-Object { Remove-Item $_ }` and `… | Sort-Object { Remove-Item $_.FullName }` pass today,
because `Where-Object` / `Sort-Object` are readers and the words of the block are taken as their arguments. The
handover asks that "a script block that writes" stays denied; this change makes that true.

## What Changes

- **PowerShell readers.** In the PowerShell tool the read-only commands of a reviewer also include `ForEach-Object`
  (`%`, `foreach`), `?` (`Where-Object`), every `Format-*` cmdlet the guard lists (`Format-Table`, `Format-List`,
  `Format-Wide`, `Format-Custom`, `Format-Hex` with their aliases), `Out-Host`, `Out-Null`, `Get-Member`,
  `Group-Object`, `ConvertTo-Json`, `ConvertFrom-Json`, next to the cmdlets that already pass (`Get-ChildItem` /
  `gci` / `ls` / `dir`, `Get-Content` / `gc` / `cat` / `type`, `Select-String` / `sls`, `Test-Path`, `Get-Item`,
  `Resolve-Path`, `Measure-Object`, `Select-Object`, `Where-Object`, `Sort-Object`, `Out-String`). PowerShell-only
  aliases (`%`, `?`, `fc`, `fw`, `fhx`, `oh`, `gm`, `group`) count only in the PowerShell tool.
- **Value reads.** A PowerShell statement that only reads a value — `$x`, `$x.Prop.Sub`, `$x[0]`, `$_`, `$PSItem`, a
  quoted string or a number, optionally compared or combined with `-eq`, `-like`, `-match`, `-and`, … — is read-only,
  also as the head of a pipeline (`$src | Select-Object FullName`). A method call, a static member or type literal
  (`[IO.File]::…`), `&` / `.` invocation and an assignment operator inside it deny (fail closed).
- **Assignment of a pipeline result.** `$x = <pipeline>` is read-only when the pipeline is; `$x` then holds an
  unknown value, so a later write to `$x` (`Set-Content $x …`) is an unresolved target and stays denied (RB-047).
- **Script blocks are judged.** In PowerShell a `{ … }` argument (also `-Process`, `-FilterScript`, `-Begin`, `-End`
  and a calculated property `@{ n = …; e = { … } }`) is read like a line of its own: every command in it must be
  read-only and every redirect must go into the reviewer's own places. `ForEach-Object { Set-Content … }` into the
  repository and `Where-Object { Remove-Item $_ }` are denied. Separators inside braces no longer cut the line.
- **Still denied** (unchanged or now enforced): `Out-File` / `Set-Content` / `Add-Content` outside the reviewer's own
  places (RB-047), `New-Item` (also `-ItemType Junction` / `SymbolicLink` pointing into a reviewed repository),
  `Remove-Item`, `Move-Item`, `Rename-Item`, `Set-Item`, `Clear-Content`, `Copy-Item` into a reviewed repository,
  `Invoke-Expression`, `Start-Process`, a writing script block, and anything the guard cannot classify.
- **Kept as is** (handover: by design, not part of this task): a junction from the session temp into the reviewed
  repository's `node_modules`; for technical teams the temp rule, the discard rule and the stop rule.
- **Both read-only modes** (`strict`, `checks`) get the same rule; the `checks` allow list keeps its meaning (it is
  matched as before, also inside a script block; nothing beyond reading is added).
- **Bash is unchanged:** `x=$(ls …)` is still a command substitution (M10) and denied; Bash `{ …; }` groups are not
  reinterpreted.
- **Docs:** `radark/README.md` "Read-only enforcement"; the guard's module docstring.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `harness-dispatcher`: "Read-only reviewer sessions" (PowerShell reading cmdlets, value reads, assignment of a
  read-only pipeline, script blocks judged as lines of their own).

## Impact

- Code: `radark/hooks/guard.py` only (rule `readonly`: PowerShell reader set, line splitting around braces, value
  expressions, pipeline assignment, script-block check); tests in `radark/tests/test_guard.py`; docs in
  `radark/README.md`.
- No configuration, prompt, runner or `ho` change; nothing is asked of `radark-handover`.
- Compatibility: commands that were denied can become allowed only when they read; PowerShell lines with a writing
  script block on a reader (`Where-Object { Remove-Item … }`) that passed before are now denied. Non-reviewer sessions
  are untouched.
