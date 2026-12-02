## MODIFIED Requirements

### Requirement: Read-only reviewer sessions
A reviewer session SHALL run in the reviewer team's own folder and MUST NOT change a repository it reviews. The session's hooks MUST deny a file write or edit outside the reviewer's folder and the session temp directory, and a shell command that works in or names a reviewed repository unless every command of it is a read-only command (reading history, diffs and files, cloning the repository to a place outside it, or copying from it with `cp`, `Copy-Item` or `mkdir` whose every written path lies in the reviewer's folder or the session temp directory) or, for a reviewer in `checks` mode, a command of its `readonly_allow`, with a reason that names the allowed way. A pipeline SHALL be judged command by command, a separator or redirection inside quotes being text; output redirection (Bash `>`, `>>`, `>|`, `1>`, `2>`, `&>`, `&>>`; PowerShell `>`, `>>`, `2>`, `*>`) and `Out-File`, `Set-Content` or `Add-Content` count as a write into the reviewer's own places, and do not deny the command, only when every written path resolves into the reviewer's folder or the session temp directory from every directory the command may run in, and not into a reviewed repository; any other output redirection, a target that cannot be resolved (an unknown variable, a command substitution, a wildcard), `tee` / `Tee-Object`, or a command substitution in the pipeline denies it. Input redirection and heredocs are reading. In the PowerShell tool the read-only commands SHALL also include the reading cmdlets and their aliases (`Get-ChildItem` / `gci` / `ls` / `dir`, `Get-Content` / `gc` / `cat` / `type`, `Select-String` / `sls`, `Test-Path`, `Get-Item`, `Resolve-Path`, `Measure-Object`, `Select-Object`, `Where-Object` / `?`, `ForEach-Object` / `%`, `Sort-Object`, `Group-Object`, `Get-Member`, the `Format-*` cmdlets, `Out-String`, `Out-Host`, `Out-Null`, `ConvertTo-Json`, `ConvertFrom-Json`), a statement that only reads a value (`$x`, `$x.Prop`, `$x[0]`, `$_`, a literal, and comparisons of them), also at the head of a pipeline, and the assignment of a read-only pipeline to a variable (`$x = Get-ChildItem …`), after which the variable's value is not known as a path. A script block (`{ … }`) given to any command SHALL be judged like a line of its own, separators inside it not cutting the outer line: a command is read-only only when every command in its script blocks is read-only and every redirection in them writes into the reviewer's own places. A method call, a grouping `( … )`, a type literal, `&` or `.` invocation, an assignment operator other than a plain `=` of a read-only pipeline, `New-Item` (also a junction or symbolic link), `Remove-Item`, `Move-Item`, `Rename-Item`, `Set-Item`, `Clear-Content`, `Invoke-Expression`, `Start-Process` and any command the guard cannot classify deny a command that touches a reviewed repository, in every read-only mode. Before and after each reviewer session, in every read-only mode, the dispatcher SHALL compare each reviewed repository's branch heads and working-tree status; a difference is a violation: it is logged and reported, the session's verdict does not count, and the review request is escalated to the owner. A reviewer session and a session in a repository it reviews MUST NOT run at the same time, and two reviewer sessions that review the same repository MUST NOT run at the same time, so a violation is always attributed to the session that caused it.

#### Scenario: Write denied
- **WHEN** a reviewer session tries to edit a file in `app`'s repository
- **THEN** the edit is denied with a reason naming the reviewer's own folder and the session temp directory

#### Scenario: Commit denied
- **WHEN** a reviewer session runs `git commit` in `app`'s repository
- **THEN** the command is denied with a reason naming the read-only commands and the clone

#### Scenario: Change detected after the session
- **WHEN** `app`'s branch head or working tree differs after a reviewer session from before it
- **THEN** the dispatcher reports a read-only violation, does not process that session's verdict, and escalates the review request to the owner

#### Scenario: Two reviewers one at a time
- **WHEN** `qa` and `security` both have an open review request for `app`'s task
- **THEN** their verdict sessions run one after the other, not at the same time

#### Scenario: Read-only pipeline of a strict reviewer
- **WHEN** a strict reviewer runs `git status --porcelain | wc -l` or `git diff --name-only HEAD~1 | grep spec` in `app`'s repository
- **THEN** the command is not denied

#### Scenario: Separators inside quotes
- **WHEN** a strict reviewer runs `git show a1 b2 --format="== %h" -- ':/*.test.ts' | grep -E "^-|^==" | grep -v "^---"` in `app`'s repository, or `cd <session temp>/qa/r1 && grep -n "a|b" tests/e2e/package.json; ls ..` in its own clone
- **THEN** the command is not denied

#### Scenario: Copy into the session temp directory
- **WHEN** a strict reviewer runs `mkdir -p <session temp>/r1/node_modules && cp -rL <app>/node_modules/typescript <session temp>/r1/node_modules/`
- **THEN** the command is not denied; `cp` into `app`'s repository, `cp -l` and `cp -s` from it are denied

#### Scenario: Command substitution in the reviewed repository
- **WHEN** a reviewer runs `git show "$(rm -rf src)"` in `app`'s repository
- **THEN** the command is denied

#### Scenario: Heredoc into the session temp directory from the reviewed repository
- **WHEN** a reviewer whose shell is in `app`'s repository runs `F=<session temp>/verdict.md; cat > "$F" <<'EOF2'` followed by the text and `EOF2`
- **THEN** the command is not denied

#### Scenario: Redirect of a read-only command that names the reviewed repository
- **WHEN** a reviewer runs `git -C <app> show a1 -- src/x.py > <session temp>/diff.txt; wc -l <session temp>/diff.txt` from its own folder or from `app`'s repository
- **THEN** the command is not denied

#### Scenario: Redirect into the reviewed repository
- **WHEN** a reviewer whose shell is in `app`'s repository runs `git show a1 > out.txt`, or from any directory `git show a1 > <app>/out.txt`
- **THEN** the command is denied with the reason naming the read-only commands and the clone

#### Scenario: Unresolved redirect target
- **WHEN** a reviewer whose shell is in `app`'s repository runs `git log -1 > "$UNKNOWN/x.txt"` or `git log -1 > $(echo x)`
- **THEN** the command is denied

#### Scenario: PowerShell output cmdlets
- **WHEN** a reviewer whose shell is in `app`'s repository runs `git show a1 | Out-File <session temp>\x.txt`
- **THEN** the command is not denied; `git show a1 | Out-File <app>\x.txt` and `git show a1 | Set-Content x.txt` are denied

#### Scenario: PowerShell listing assigned to a variable
- **WHEN** a strict reviewer runs `$src = Get-ChildItem <app>\node_modules\.pnpm -Directory -Filter "typescript@*" | Select-Object -First 3; $src.FullName; Test-Path <app>\node_modules\typescript` with its shell in `app`'s repository, in its own folder or elsewhere
- **THEN** the command is not denied

#### Scenario: PowerShell reading cmdlets on the reviewed repository
- **WHEN** a strict reviewer runs `Get-Content <app>\src\x.py | Select-String TODO`, `Get-ChildItem <app> -Recurse | Where-Object { $_.Length -gt 0 } | ForEach-Object { $_.FullName } | Sort-Object | Format-Wide`, or `Get-Item <app>\package.json | Format-List`
- **THEN** the command is not denied

#### Scenario: Writing script block denied
- **WHEN** a reviewer runs `Get-ChildItem <app> | ForEach-Object { Set-Content $_.FullName x }` or `Get-ChildItem <app> | Where-Object { Remove-Item $_ }`
- **THEN** the command is denied with the reason naming the read-only commands and the clone

#### Scenario: PowerShell writers denied
- **WHEN** a reviewer runs `New-Item <app>\x.txt`, `Remove-Item <app>\x.txt`, `Move-Item <app>\x.txt <session temp>\x.txt`, `Copy-Item <session temp>\x.txt <app>\x.txt`, `Set-Content <app>\x.txt y` or `New-Item -ItemType Junction -Path <session temp>\l -Value <app>`
- **THEN** the command is denied

#### Scenario: Write to a variable holding a pipeline result
- **WHEN** a reviewer whose shell is in `app`'s repository runs `$f = Get-ChildItem . -Filter *.md | Select-Object -First 1; Set-Content $f x`
- **THEN** the command is denied
