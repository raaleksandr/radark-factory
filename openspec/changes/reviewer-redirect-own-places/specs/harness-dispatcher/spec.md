## MODIFIED Requirements

### Requirement: Read-only reviewer sessions
A reviewer session SHALL run in the reviewer team's own folder and MUST NOT change a repository it reviews. The session's hooks MUST deny a file write or edit outside the reviewer's folder and the session temp directory, and a shell command that works in or names a reviewed repository unless every command of it is a read-only command (reading history, diffs and files, cloning the repository to a place outside it, or copying from it with `cp`, `Copy-Item` or `mkdir` whose every written path lies in the reviewer's folder or the session temp directory) or, for a reviewer in `checks` mode, a command of its `readonly_allow`, with a reason that names the allowed way. A pipeline SHALL be judged command by command, a separator or redirection inside quotes being text; output redirection (Bash `>`, `>>`, `>|`, `1>`, `2>`, `&>`, `&>>`; PowerShell `>`, `>>`, `2>`, `*>`) and `Out-File`, `Set-Content` or `Add-Content` count as a write into the reviewer's own places, and do not deny the command, only when every written path resolves into the reviewer's folder or the session temp directory from every directory the command may run in, and not into a reviewed repository; any other output redirection, a target that cannot be resolved (an unknown variable, a command substitution, a wildcard), `tee` / `Tee-Object`, or a command substitution in the pipeline denies it. Input redirection and heredocs are reading. Before and after each reviewer session, in every read-only mode, the dispatcher SHALL compare each reviewed repository's branch heads and working-tree status; a difference is a violation: it is logged and reported, the session's verdict does not count, and the review request is escalated to the owner. A reviewer session and a session in a repository it reviews MUST NOT run at the same time, and two reviewer sessions that review the same repository MUST NOT run at the same time, so a violation is always attributed to the session that caused it.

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

### Requirement: Read-only mode per reviewer
A `[[teams]]` entry of kind `reviewer` MAY set `readonly`, `"strict"` (the default) or `"checks"`, and with `"checks"` MUST set `readonly_allow`, a non-empty list of command prefixes that the reviewer may also run in a repository it reviews. A reviewer without `readonly` SHALL be strict and behave exactly as before this requirement. The dispatcher MUST refuse to start, naming the team and the key, and `check` SHALL report the same problem, when either key is set on a team that is not a reviewer, when `readonly` is neither `"strict"` nor `"checks"`, when `readonly_allow` is set with `"strict"`, when `"checks"` has no non-empty `readonly_allow`, or when an entry is empty or contains a shell operator (`;`, `&`, `|`, `<`, `>`, a backtick, `$(`, a newline). In `checks` mode a command SHALL count as allowed when its words start with all words of an entry, word by word (the program compared by its name without directory, case and `.exe` suffix); a command whose words differ from or only extend a word of the entry is not allowed. The allow list SHALL only add to the read-only commands: output redirection outside the reviewer's folder and the session temp directory, file writes outside them, and every other command in a reviewed repository stay denied; output redirection into the reviewer's own places is judged the same way in both modes. Each reviewer's mode SHALL apply to all of its sessions, independently of other reviewers. A missing or unreadable mode in a session's environment SHALL be treated as strict.

#### Scenario: Default is strict
- **WHEN** `qa` sets no `readonly` and runs `python tools/ledger.py --check` in `app`'s repository
- **THEN** the command is denied with the reason naming the read-only commands and the clone, as before

#### Scenario: Allowed command runs in place
- **WHEN** `qa` has `readonly = "checks"` and `readonly_allow = ["python tools/ledger.py --check"]` and runs `python tools/ledger.py --check --verbose` in `app`'s repository
- **THEN** the command is not denied

#### Scenario: Near miss denied
- **WHEN** the same `qa` runs `python tools/ledger.py --checkall` or `python tools/ledger.py` in `app`'s repository
- **THEN** the command is denied with a reason naming the allowed command

#### Scenario: Writing command denied in checks mode
- **WHEN** the same `qa` runs `git commit -am x` or `python tools/ledger.py --check > out.txt` in `app`'s repository
- **THEN** the command is denied

#### Scenario: Allowed command redirected into the session temp directory
- **WHEN** the same `qa` runs `python tools/ledger.py --check > <session temp>/ledger.txt` in `app`'s repository
- **THEN** the command is not denied, while `python tools/ledger.py > <session temp>/ledger.txt` is still denied

#### Scenario: A change still voids the verdict
- **WHEN** an allowed command of `qa` changes `app`'s working tree during the session
- **THEN** the dispatcher reports a read-only violation and does not process that session's verdict

#### Scenario: Two reviewers with different modes
- **WHEN** `qa` is in `checks` mode with `python tools/ledger.py --check` allowed and `security` is strict, both reviewing `app`
- **THEN** that command is allowed in `qa`'s sessions and denied in `security`'s

#### Scenario: Invalid read-only setting
- **WHEN** `qa` has `readonly = "checks"` without `readonly_allow`, or `app` (kind technical) sets `readonly`
- **THEN** the dispatcher exits with code 2 naming the team and the key, and `check` reports the same
