# Proposal: a reviewer's output redirect into its own places is allowed from any directory

Handover: **HO-20261202-3so7** (product backlog item RB-047, found in the v0.12.0 sandbox check). Builds on the
released change `reviewer-readonly-mode` (RB-046, v0.12.0), which made `cp` / `Copy-Item` / `mkdir` into the
reviewer's own places count as reading the reviewed repository.

## Why

Claude Code keeps the shell's directory between calls. Once a reviewer has `cd`-ed into the reviewed repository, a
line that only saves its own notes is denied:

- `F=<session temp>/verdict.md; cat > "$F" <<'EOF2' … EOF2` — the line runs in the reviewed repository and has a
  `>`; the read-only guard (rule `readonly`, `radark/hooks/guard.py`) denies any output redirection in a pipeline
  that touches a reviewed repository and never looks where the redirect writes. The same line from the reviewer's
  folder passes.
- `git -C <reviewed repo> show <commit> -- <file> > <session temp>/diff.txt; wc -l <session temp>/diff.txt` — the
  line names the repository through `git -C`, so the `>` is denied from any directory although it writes into the
  session temp directory.

Each such denial costs the reviewer a retry and, in the worst case, an owner wait; the before/after repository
comparison would catch a real write anyway.

## What Changes

- **Redirect targets are resolved.** In a command that works in or names a reviewed repository, an output redirect
  counts as a write into the reviewer's own places, and so does not deny the command, when its target resolves into
  the reviewer's own folder or the session temp directory from every directory the command may run in:
  - Bash: `>`, `>>`, `>|`, `1>`, `2>`, `&>`, `&>>` with a following or attached target;
  - PowerShell: `>`, `>>`, `2>`, `*>` and the cmdlets `Out-File`, `Set-Content`, `Add-Content` (with their aliases
    `sc`, `ac`) whose written path (`-FilePath` / `-Path` / `-LiteralPath` or the positional path) lies there.
  A literal variable assigned earlier on the line (`F=…; cat > "$F"`) is read as its value, as for every other word.
- **Still denied:** a redirect or cmdlet target inside a reviewed repository (relative or absolute, also through a
  symlink), a target the guard cannot resolve (an unknown variable, `$(…)`, a backtick, a wildcard, an unknown
  cmdlet parameter), `tee` / `Tee-Object`, and every command that is not read-only. Input redirection (`<`, a heredoc
  `<<EOF`, a here-string `<<<`) reads and is not a write.
- **Both read-only modes** (`strict` and `checks`) get the same redirect rule; the `checks` allow list keeps its
  meaning (no widening): an allowed command may redirect only into the reviewer's own places, like any read-only
  command.
- **Unchanged:** the deny reason and the reviewer prompts (they already say "write only in your own folder or the
  session temp directory"); the before/after comparison of the reviewed repositories still voids a verdict on any
  change; a multi-line script that names the reviewed repository and uses a loop variable the guard cannot resolve
  stays denied (fail closed, as the handover asks).
- **Docs:** `radark/README.md` "Read-only enforcement" and "Read-only mode per reviewer"; the guard's module
  docstring.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `harness-dispatcher`: "Read-only reviewer sessions" (output redirection and `Out-File` / `Set-Content` /
  `Add-Content` into the reviewer's own places count as read-only, from any directory) and "Read-only mode per
  reviewer" (what stays denied in every mode: output redirection outside the reviewer's own places).

## Impact

- Code: `radark/hooks/guard.py` only (rule `readonly`: segment parsing of redirections, cmdlet targets, the
  pipeline-wide output-redirection check); tests in `radark/tests/test_guard.py`; docs in `radark/README.md`.
- No configuration, prompt, runner or `ho` change; nothing is asked of `radark-handover`.
- Compatibility: only commands that were denied before can become allowed, and only when every written path lies in
  the reviewer's own places; non-reviewer sessions are untouched.
