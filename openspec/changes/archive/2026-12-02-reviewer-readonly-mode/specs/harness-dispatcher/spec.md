## ADDED Requirements

### Requirement: Read-only mode per reviewer
A `[[teams]]` entry of kind `reviewer` MAY set `readonly`, `"strict"` (the default) or `"checks"`, and with `"checks"` MUST set `readonly_allow`, a non-empty list of command prefixes that the reviewer may also run in a repository it reviews. A reviewer without `readonly` SHALL be strict and behave exactly as before this requirement. The dispatcher MUST refuse to start, naming the team and the key, and `check` SHALL report the same problem, when either key is set on a team that is not a reviewer, when `readonly` is neither `"strict"` nor `"checks"`, when `readonly_allow` is set with `"strict"`, when `"checks"` has no non-empty `readonly_allow`, or when an entry is empty or contains a shell operator (`;`, `&`, `|`, `<`, `>`, a backtick, `$(`, a newline). In `checks` mode a command SHALL count as allowed when its words start with all words of an entry, word by word (the program compared by its name without directory, case and `.exe` suffix); a command whose words differ from or only extend a word of the entry is not allowed. The allow list SHALL only add to the read-only commands: output redirection, file writes outside the reviewer's folder and the session temp directory, and every other command in a reviewed repository stay denied. Each reviewer's mode SHALL apply to all of its sessions, independently of other reviewers. A missing or unreadable mode in a session's environment SHALL be treated as strict.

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

#### Scenario: A change still voids the verdict
- **WHEN** an allowed command of `qa` changes `app`'s working tree during the session
- **THEN** the dispatcher reports a read-only violation and does not process that session's verdict

#### Scenario: Two reviewers with different modes
- **WHEN** `qa` is in `checks` mode with `python tools/ledger.py --check` allowed and `security` is strict, both reviewing `app`
- **THEN** that command is allowed in `qa`'s sessions and denied in `security`'s

#### Scenario: Invalid read-only setting
- **WHEN** `qa` has `readonly = "checks"` without `readonly_allow`, or `app` (kind technical) sets `readonly`
- **THEN** the dispatcher exits with code 2 naming the team and the key, and `check` reports the same

## MODIFIED Requirements

### Requirement: Reviewer sessions
A reviewer team's `action_required` handovers SHALL become its work candidates like any team's: a review request from a team it reviews gets the verdict phase, any other handover addressed to it (for example one expecting a response) gets the act phase. The verdict prompt MUST name the review request, the task, the repository path, the commit range and the instructions file, and MUST tell the agent to read the reviewed repository with read-only commands only, to run a check its instructions allow in a clone inside its own folder or the session temp directory (for a reviewer in `checks` mode: except the commands of its `readonly_allow`, which it may run in the reviewed repository itself, listed in the prompt), to commit nothing in the reviewed repository, not to act on the task's handover, and to answer with `ho respond <request>` whose first non-empty line is `Verdict: accepted` or `Verdict: rejected`, followed by the reasons. The verdict prompt MUST tell the agent to review the work against the task and the rules it had to follow, and MUST quote the reviewer team's focus when one is configured: its `review_focus` text, the content of its `review_focus_file` as read when the prompt is built, or else its workflow profile's `review-focus` template. Apart from the quoted focus, the verdict prompt MUST NOT name a subject of review (such as tests, quality assurance, user interface or security). Reviewer sessions follow the existing session limits, no-progress, stall and escalation rules on the review request.

#### Scenario: Verdict session
- **WHEN** `qa` has an open review request from `app`
- **THEN** the dispatcher runs `qa` in its own folder with the verdict prompt for that request

#### Scenario: Focus from inline text
- **WHEN** `qa` has `review_focus = "Check that every new behaviour has a test that fails without it."` and an open review request
- **THEN** `qa`'s verdict prompt quotes that text as its review focus

#### Scenario: Focus from a file
- **WHEN** `security` has `review_focus_file = "security-focus.md"` and the file is edited between two of its sessions
- **THEN** each verdict prompt quotes the file's content as it was when that prompt was built

#### Scenario: Focus from a profile template
- **WHEN** `qa` sets no focus key and its workflow profile has a `review-focus` template
- **THEN** `qa`'s verdict prompt quotes the rendered template as its review focus

#### Scenario: No focus
- **WHEN** `qa` has no focus configured
- **THEN** its verdict prompt asks it to review the work against the task and the rules it had to follow, and names no subject such as tests or security

#### Scenario: Direct question to the reviewer
- **WHEN** `product` sends `qa` a handover expecting a response
- **THEN** the dispatcher runs `qa` for it with the act prompt and the reviewer's read-only rules

#### Scenario: Prompt of a reviewer in checks mode
- **WHEN** `qa` has `readonly = "checks"` and `readonly_allow = ["python tools/ledger.py --check"]` and an open review request
- **THEN** its verdict prompt lists `python tools/ledger.py --check` as a command it may run in the reviewed repository and still says that any change voids the verdict

#### Scenario: Prompt of a strict reviewer
- **WHEN** `security` sets no read-only mode
- **THEN** its verdict prompt has the same read-only paragraph as before the read-only mode existed

### Requirement: Read-only reviewer sessions
A reviewer session SHALL run in the reviewer team's own folder and MUST NOT change a repository it reviews. The session's hooks MUST deny a file write or edit outside the reviewer's folder and the session temp directory, and a shell command that works in or names a reviewed repository unless every command of it is a read-only command (reading history, diffs and files, cloning the repository to a place outside it, or copying from it with `cp`, `Copy-Item` or `mkdir` whose every written path lies in the reviewer's folder or the session temp directory) or, for a reviewer in `checks` mode, a command of its `readonly_allow`, with a reason that names the allowed way. A pipeline SHALL be judged command by command, a separator or redirection inside quotes being text, and output redirection anywhere in it, or a command substitution in it, denies it. Before and after each reviewer session, in every read-only mode, the dispatcher SHALL compare each reviewed repository's branch heads and working-tree status; a difference is a violation: it is logged and reported, the session's verdict does not count, and the review request is escalated to the owner. A reviewer session and a session in a repository it reviews MUST NOT run at the same time, and two reviewer sessions that review the same repository MUST NOT run at the same time, so a violation is always attributed to the session that caused it.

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

### Requirement: Reporting and predicting the review step
`check`, the start summary, `dry-run`, `status` and plan mode SHALL show reviewer teams and the teams they review; the start summary and `dry-run` SHALL show, per reviewed team, every reviewer with the source of its focus (the focus file's path, inline text, the profile template, or no focus), its rounds limit and its read-only mode (`strict`, or `checks` with the number of allowed commands); `check` SHALL show the same. A task held by the review gate SHALL be shown as waiting for the reviewers' verdicts with, for every reviewer that has not accepted, the reviewer, the review request and its state. A prediction SHALL treat a reviewed team's `done` as starting a review request for each of its reviewers, assume each reviewer's verdict step accepts, and only then predict the sender's review.

#### Scenario: Plan with a reviewer
- **WHEN** plan mode predicts the steps of a task that `app`, reviewed by `qa`, will finish
- **THEN** the predicted steps are `app` apply, `qa` verdict (assumed accepted), then `product` review

#### Scenario: Plan with two reviewers
- **WHEN** plan mode predicts the steps of a task that `app`, reviewed by `qa` and `security`, will finish
- **THEN** the predicted steps are `app` apply, `qa` verdict and `security` verdict (both assumed accepted), then `product` review

#### Scenario: Two reviewers with different read-only modes
- **WHEN** `qa` (focus file `qa-focus.md`, `readonly = "checks"` with two allowed commands) and `security` (inline focus, no read-only mode) review `app`
- **THEN** the start summary and `dry-run` show `Review: app -> qa (focus: qa-focus.md, up to 3 rounds, readonly: checks, 2 allowed), security (focus: inline, up to 3 rounds, readonly: strict)`
