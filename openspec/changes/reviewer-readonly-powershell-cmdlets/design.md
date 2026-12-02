# Design: read-only PowerShell cmdlets on a reviewed repository

Handover HO-20261202-7siw (RB-048). Decisions are numbered P1… so the tasks and the `ho done` result can cite them;
earlier changes use M1–M10 (`reviewer-readonly-mode`) and W1–W8 (`reviewer-redirect-own-places`).

## Context

`readonly_rule` in `radark/hooks/guard.py` splits a line with `split_line` (quote-aware, M8), recognises a literal
assignment (`ASSIGN_PS`, `ASSIGN_SH`), splits each segment into command words and redirections (W1) and asks
`_segment_readonly` whether the command words only read. For PowerShell the reader set `RO_READERS` already holds
`get-childitem`, `get-content`, `select-string`, `test-path`, `get-item`, `resolve-path`, `measure-object`,
`select-object`, `where-object`, `sort-object`, `format-table`, `format-list`, `out-string` and aliases.

Replaying the live line of the handover against the current guard (paths neutral):

| segment | today | why |
|---|---|---|
| `$src = Get-ChildItem <app>\node_modules\.pnpm -Directory -Filter "typescript@*" \| Select-Object -First 3` | deny | not a literal assignment → program `$src` |
| `$src.FullName` | deny | program `$src.fullname` |
| `Test-Path <app>\node_modules\typescript` | pass | reader |
| `… \| ForEach-Object { $_.Name }`, `… \| % { … }`, `… \| Format-Wide` | deny | not readers |
| `… \| Where-Object { Remove-Item $_ }`, `… \| Sort-Object { Remove-Item $_ }` | **pass** | script block never looked at |

## Goals / Non-Goals

**Goals:** the live line passes from any cwd (the reviewed repository, the reviewer's folder, elsewhere); the reading
cmdlets of the handover pass on a reviewed-repository path; an assignment of a read-only pipeline and a property read
pass; a script block is judged, so a writing one denies; every writer of the handover stays denied; both modes.

**Non-Goals:** a junction from the session temp into the reviewed repository's `node_modules`, the temp / discard /
stop rules of technical teams (handover: kept as is); Bash `x=$(…)` (stays a denied command substitution, M10);
`New-Item` into the reviewer's own places (`mkdir` / `md` already pass there, M9; the handover lists `New-Item` as
denied); method calls on values (`$x.Delete()`, `.Replace(…)` alike — fail closed); `$(…)` / `@(…)` subexpressions
(stay denied, M10); `Tee-Object` (stays denied, W4).

## Decisions

**P1 — PowerShell reader set.** A new `PS_READERS` set, used by `_segment_readonly` only when `ps` (the PowerShell
tool), adds: `foreach-object`, `%`, `foreach`, `?`, `format-wide`, `fw`, `format-custom`, `fc`, `format-hex`, `fhx`,
`out-host`, `oh`, `out-null`, `get-member`, `gm`, `group-object`, `group`, `convertto-json`, `convertfrom-json`.
The shared `RO_READERS` is not widened: `fc` in Bash is the history editor that runs commands, `%` / `?` mean
nothing there. "`Format-*`" of the handover is read as this explicit list (all formatting cmdlets of Windows
PowerShell 5.1 and PowerShell 7), not as a prefix match: an unknown `format-x` (a user function) denies (fail
closed). `ForEach-Object` / `Where-Object` / `Sort-Object` / `Select-Object` / `Group-Object` / `Measure-Object` with a
script block pass only through P3.

**P2 — Braces nest in PowerShell.** `split_line(text, "PowerShell")` keeps a depth counter for `{` / `}` outside
quotes: a separator (`;`, `|`, `&&`, `||`, newline) at depth > 0 does not cut the line. An unbalanced brace (depth
not back to 0, or below 0) → the plain split, as for unbalanced quotes, which can only cut more and then fails P3 or
the reader check. Bash is unchanged (`${VAR}` and `{ …; }` groups keep today's handling).

**P3 — Script blocks are lines of their own.** In the PowerShell tool every unquoted `{ … }` found in a segment's
raw text (a token `{…}`, `-Process {…}`, `-FilterScript {…}`, `-Begin` / `-End` / `-Property {…}`, and the `e={…}` /
`expression={…}` of a calculated property) is cut out and judged with the same procedure as a top-level line: split
(P2, recursively for nested blocks), literal / pipeline assignments (P5), value statements (P4), redirections into
the reviewer's own places only (W1–W2), no `$(…)` / `@(…)` (M10), every command read-only (`_segment_readonly` with
the same `allow`, `own`, cwds and `unsure`). `$_` / `$PSItem` / the block's parameters are unknown values. The
segment is read-only only when the outer command is and every block is. The block applies to every command, not only
`ForEach-Object`: `Sort-Object { Remove-Item $_ }` is denied as well. A calculated property `@{ n = 'x'; e = { … } }`
(`SUBST_PS` matches `@(` only) is read as a hashtable literal: keys are barewords or quoted strings, values are
quoted strings, barewords, numbers or a script block (judged by P3); anything else in `@{ … }` → unknown → deny.

**P4 — Value statements.** In the PowerShell tool a segment whose words form a value expression is read-only: one or
more operands joined by operators, where
- an operand is a variable read `$name` / `${name}` / `$env:NAME` with optional `.Member` and `[index]` parts (no
  `(`), `$_`, `$PSItem`, `$true` / `$false` / `$null`, a quoted string, a number, a bareword after `-like` /
  `-match` / … ;
- an operator is one of `-eq -ne -gt -ge -lt -le -like -notlike -match -notmatch -clike -ilike -cmatch -imatch
  -contains -notcontains -in -notin -is -isnot -and -or -xor -not !`, or `,` between operands.
A `(`, `::`, `[` starting a word (a type literal), `&` or `.` as a word (invocation), `=` / `+=` / `++` / `--`
(assignment), a redirection to a target outside the own places, or any other word → not a value statement. A value
statement may head a pipeline (`$src | Select-Object FullName`); the next segments are judged as usual. Bash: no
change (`$x` as a Bash program stays unknown).

**P5 — Assignment of a pipeline result.** In the PowerShell tool a segment `$name = <rest>` (also `$env:NAME = …`,
`${name} = …`) that is not a literal assignment is split into the assignment and `<rest>`; `<rest>` is judged as the
command words of the segment (a reader, a value statement, `git …`, …), and the segments joined to it by `|` are
judged as usual. The variable becomes unknown: its literal value from an earlier `$name = "…"` is dropped, so a later
`$name` in a path or redirect target stays an unresolved word (W2/W7: a write to it denies). Compound assignment
operators (`+=`, `-=`, …) and a cast left of `=` (`[int]$x = …`) → unknown → deny.

**P6 — Writers stay denied.** No writer is added to a reader set: `New-Item` / `ni` (including `-ItemType Junction` /
`SymbolicLink` / `HardLink`), `Remove-Item` / `ri` / `rm` / `del`, `Move-Item` / `mi` / `mv`, `Rename-Item`, `Set-Item`,
`Clear-Content`, `Invoke-Expression` / `iex`, `Start-Process`, `Invoke-Item` deny in a touched pipeline; `Copy-Item`
keeps M9; `Out-File` / `Set-Content` / `Add-Content` keep W3; `Tee-Object` keeps W4. A `New-Item -ItemType Junction`
whose `-Value` / `-Target` points into a reviewed repository names it, so the pipeline is touched and denied (W5 and
the existing `_names_root`).

**P7 — Both modes, no widening.** P1–P5 change what counts as reading, the same in `strict` and `checks`. In
`checks` mode the allow list is matched as before (`allowed_by` on the command words), also for a command inside a
script block — it was allowed at top level already, so a block adds nothing. Recorded assumption: the handover's
"`--readonly checks` allow list keeps its meaning" is read as "no new commands become allowed through the list;
reading cmdlets become read-only in both modes".

**P8 — Touched.** Unchanged: a line that names a reviewed repository and has an unresolved word (`$src`, `$_`)
counts as touching it; such a segment must then pass P3–P5. The live line therefore is judged in full and passes.

**P9 — Docs.** `radark/README.md` "Read-only enforcement": the PowerShell reading cmdlets, value reads, assignment of
a read-only pipeline, script blocks judged like lines; what stays denied. Module docstring of `guard.py` likewise.
Neutral names only.

## Risks / Trade-offs

- A PowerShell feature the guard does not parse (splatting `@args`, a scriptblock stored in a variable and run with
  `&`, `.ForEach({ … })` method syntax, `-PipelineVariable`) → not a value / reader form → denied (fail closed). The
  before/after comparison of the reviewed repositories stays the backstop.
- A property getter with side effects on a .NET object (theoretical) → accepted risk: the property read is the same
  as the Bash `cat`; the backstop catches a change in the repository.
- `-match` writes the automatic `$Matches` variable — a session variable, not a file; read-only for this rule.
- Brace nesting in `split_line` makes the PowerShell split differ from the Bash one; an unbalanced brace falls back
  to the plain split (more segments, more denials), never to fewer.
- The change tightens one thing: a writing script block on a reader, which passed before, now denies. That is the
  handover's stated rule; the before/after comparison would have voided such a verdict anyway.

## Migration Plan

None: lines that were denied can become allowed only when they read; non-reviewer sessions do not run the rule.

## Open Questions

None for the sender. Assumptions recorded: P1 (explicit `Format-*` list instead of a prefix), P6/Non-Goals
(`New-Item` into own places stays denied; `mkdir` passes there), P7 (meaning of "the allow list keeps its meaning").
