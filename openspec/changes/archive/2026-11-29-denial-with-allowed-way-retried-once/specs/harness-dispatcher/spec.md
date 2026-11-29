## ADDED Requirements

### Requirement: One retry for a denial with a named allowed way
A work session that would be escalated only for permission denials (no escalation or question marker, no `BLOCKED: owner` line other than the `denied:` form), each denial made by the dispatcher's hook with a reason naming the allowed way, SHALL be resumed once instead: the message names the denied commands, tells the session to retry the allowed way given by the reasons and carries the work context of an answer resume. No escalation SHALL be sent for that end.

#### Scenario: Retry succeeds
- **WHEN** an apply session of `app` for `HO-1` has `sed -n 1,20p notes.md > /tmp/n.md` denied by the hook with the temp-directory reason and ends without marking its part `done`
- **THEN** the session is resumed once with a message naming the denied command, the session temp directory as the allowed way, `HO-1`, the phase `apply` and the undone tasks; when the resumed session marks its part `done` without a new denial, no escalation handover is sent

#### Scenario: Retried session denied again
- **WHEN** the resumed session again ends with a permission denial and without completing its phase
- **THEN** exactly one escalation handover is sent for the item, listing the denials of both sessions and saying one retry was made, and no further retry is started

#### Scenario: Denial without an allowed way
- **WHEN** a session ends on a denial the permission mode made (no hook decision for that tool call), alone or next to a hook denial
- **THEN** the item is escalated as before, without a retry

#### Scenario: Session asked or blocked on something else
- **WHEN** a session with a hook denial also has an escalation marker, or ends with `BLOCKED: owner — go-ahead for a paid benchmark`
- **THEN** the item is escalated as before, without a retry

#### Scenario: Resume fails
- **WHEN** the session to retry cannot be resumed
- **THEN** the item is escalated once, as without the retry

### Requirement: Visibility and limits of a denial retry
A denial retry SHALL print one console line naming the item and the denied tools and saying the session is resumed once to retry the allowed way, SHALL log `denial_retry` (team, handover, phase, session, denials with their reasons), and the resumed session's end line SHALL carry the step `denial retry`. There SHALL be at most one retry per session end; the resumed session's end SHALL follow the usual outcome rules, including the no-progress count toward `no_progress_limit`.

#### Scenario: Retry shown and logged
- **WHEN** a denial retry starts for `app` `HO-1`
- **THEN** the console shows a line naming `app`, `HO-1` and `Bash` and the one retry, the run log has `denial_retry`, and the resumed session's end line says `denial retry`

#### Scenario: Retry without progress counts
- **WHEN** the resumed session ends without a denial and without progress
- **THEN** the item's no-progress count grows by one, as for any session without progress

### Requirement: Hook decisions matched to denials
The dispatcher's hook SHALL record, for each allow or deny decision, the tool call's ID when the tool call carries one, the tool, the shortened input, the rule and the reason. The dispatcher SHALL match a session's permission denials to these records by tool call ID, or else by tool and shortened input; a denial without a matching hook deny counts as a denial without a named allowed way.

#### Scenario: Denial matched by ID
- **WHEN** the hook denies tool call `toolu_1` with the temp-directory reason and the session result lists a denial of `toolu_1`
- **THEN** that denial counts as made by the hook, with that reason as its allowed way

## MODIFIED Requirements

### Requirement: Temporary files go to the session temp directory
The dispatcher's hooks SHALL deny a file write or edit tool call, and a shell command, that targets the system temporary directory (the session's original `TEMP` / `TMP`, or `/tmp`), with a reason naming the session temp directory as the place for temporary files. Paths in the session temp directory and in the repository are not decided by this rule. A shell command SHALL NOT be denied for the system temporary directory appearing only inside a heredoc body or in the text of a `-m` / `--message` argument.

#### Scenario: Script written to the system temp directory
- **WHEN** a session writes `check.ps1` to the system temporary directory
- **THEN** the hook denies it and the reason names `<run_dir>/tmp/<team>/` as the place for temporary files

#### Scenario: Script in the session temp directory
- **WHEN** a session writes `check.ps1` to `<run_dir>/tmp/<team>/`
- **THEN** the hook does not deny it

#### Scenario: Temp path only mentioned in text
- **WHEN** a session runs `cat > <run_dir>/tmp/app/note.md <<'EOF'` with a body line "the earlier write to /tmp was denied", or `git commit -m "note: no /tmp scratch files"`
- **THEN** the temp rule does not deny it

#### Scenario: Redirect to the system temp directory still denied
- **WHEN** a session runs `cat > /tmp/note.md <<'EOF'`
- **THEN** the hook denies it with the temp-directory reason

### Requirement: One clear question for a denial
A work session that ends with a permission denial and is escalated (it did not complete its phase, see "Permission denial in a completed phase", and no denial retry applies or the retried session was denied again, see "One retry for a denial with a named allowed way") SHALL produce exactly one escalation handover for the item, in every work phase. Its reason SHALL keep `permission denied: <tool>`; its body SHALL list each denied tool with its shortened command or input, of both sessions after a retry; its question SHALL be the session's last `BLOCKED: owner — …` text when the session gave one, otherwise a question naming the denied commands and, after a retry, saying that one retry was made.

#### Scenario: Denied command with the team's suggestion
- **WHEN** an apply session of `backend` has `Remove-Item C:\cache -Recurse` denied, does not mark its part `done`, and ends with `BLOCKED: owner — denied: Remove-Item C:\cache -Recurse; needed for: a clean benchmark; suggestion: allow it once or run the benchmark without a clean cache`
- **THEN** the owner receives one escalation handover whose body names the denied PowerShell command and whose question is that text

#### Scenario: Denial without a blocked line
- **WHEN** a propose session has one Bash denial, no change is created, and its final message has no `BLOCKED:` line
- **THEN** the owner receives one escalation handover whose question names the denied Bash command and asks how the team should go on

#### Scenario: Several denials in one session
- **WHEN** an apply session has three denials and ends without completing its phase
- **THEN** exactly one escalation handover is sent, listing all three

#### Scenario: Escalation after a retry
- **WHEN** a session with a hook denial was retried once and the retried session ends with another denial
- **THEN** exactly one escalation handover is sent, its body lists the denials of both sessions and its question says one retry was made
