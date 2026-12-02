# Design: reviewer redirect into its own places

Handover HO-20261202-3so7 (RB-047). Decisions are numbered W1… so the tasks and the `ho done` result can cite them;
the earlier change `reviewer-readonly-mode` uses M1–M10.

## Context

`readonly_rule` in `radark/hooks/guard.py` splits a shell line into segments (quote-aware, M8), groups them into
pipelines and, for every pipeline that touches a reviewed repository (cwd inside it, names it, or a path argument in
it), denies when `WRITES_OUTPUT` (`>`, `out-file`, `set-content`, `add-content`, `tee`, `tee-object`) matches the
unquoted text of any segment. Where the redirect writes is never looked at. `cp` / `Copy-Item` / `mkdir` already have
a target check (`_copy_targets` + `_only_inside`, M9) that resolves a path from every possible cwd, rejects
unresolved words, symlinks and the reviewed repositories. This change reuses that check for redirects.

## Goals / Non-Goals

**Goals:** the two live shapes of the handover pass from any cwd; redirects and output cmdlets whose target is the
reviewer's own folder (`HARNESS_REPO`) or the session temp (`HARNESS_TEMP`) count as writes into its own places, in
both modes; everything else stays denied.

**Non-Goals:** `tee` / `Tee-Object` (not asked for; they stay denied — a follow-up can add them with the same
target check); PowerShell read-only cmdlets (RB-048, its own handover); resolving `$TEMP` / `$env:TEMP` or any
variable not assigned as a literal earlier on the line; the deny reason and the prompts (they already name the own
places); loop variables in multi-line scripts (stay denied, fail closed).

## Decisions

**W1 — Segment = command words + redirections.** Each segment's tokens (after variable expansion, as today) are split
into the command's words and its redirections before `_segment_readonly` sees them. Recognised, unquoted only (a
quoted `>` is text, M8):
- output: `>`, `>>`, `>|`, `N>`, `N>>` (N a digit), `&>`, `&>>`, PowerShell `*>`, `*>>`; the target is the attached
  rest of the token (`>out.txt`, `2>"x"`) or the next token. `QUIET` forms (`2>&1`, `>/dev/null`, `>$null`, `>nul`)
  are already removed before.
- input: `<`, `N<`, heredoc openers `<<WORD`, `<<-WORD`, `<<'WORD'`, here-string `<<<` with their word; dropped
  (reading). The heredoc body is already removed by `strip_text`.
A redirect without a target (`>` at the end) or any other redirect form left after `QUIET` (`<>`, `>&word`) makes
the segment unknown → deny. Rationale: the current `cat > "$F" <<'EOF2'` tokenises into
`cat`, `>`, `$F`, `<<'EOF2'`; `_segment_readonly` must see `cat` only.

**W2 — Target check = M9's `_only_inside`.** A redirect target passes when `_only_inside(target, own, roots, cwds)`
holds: resolved (Git Bash `/c/…` and `~` through `_native`) from every directory the segment may run in, raw and
resolved forms (symlinks) inside `HARNESS_REPO` or `HARNESS_TEMP`, and not inside a reviewed repository. A target with
an unresolved `$…`, `${…}`, `$(`, a backtick (`UNRESOLVED`), or a glob character (`*`, `?`, `[`) fails. No new path
logic.

**W3 — PowerShell output cmdlets.** `Out-File`, `Set-Content` (`sc`), `Add-Content` (`ac`) are read as
"writes into own places" segments, like `cp` in M9: their written paths are found by parameter, named parameters
matched by unambiguous prefix (as `_copy_targets` does for `Copy-Item`):
- path: `-FilePath` (Out-File), `-Path`, `-LiteralPath` (`-PSPath`, `-LP`), `-Path:<v>`, else the first positional;
- value-taking parameters skipped with their value: `-Encoding`, `-Width`, `-InputObject`, `-Value`, `-Stream`;
- switches accepted: `-Append`, `-NoClobber`, `-NoNewline`, `-Force`, `-PassThru`, `-WhatIf`, `-Confirm[:…]`;
- any other parameter (`-Filter`, `-Include`, `-Exclude`, `-Credential`, unknown) → unknown → deny (fail closed).
A comma-separated or multi-valued path list must pass for every path. Such a segment counts as read-only when every
path passes W2; a segment with no path → deny.

**W4 — The pipeline-wide check.** `WRITES_OUTPUT` no longer denies by itself. For a touched pipeline: every segment's
redirections must pass W2, cmdlet segments must pass W3, `tee` / `tee-object` stay denied (kept as an explicit
check), command substitutions stay denied (M10), and every segment's command words must be read-only
(`_segment_readonly`, unchanged, plus W3). For a pipeline that does not touch a reviewed repository nothing changes
(the rule does not look at it).

**W5 — "touched" is computed from the command words and the targets alike.** A redirect target inside a reviewed
repository makes the pipeline touched (so `cd <own clone>; echo x > <app>/f` stays denied); this already happens
through `_names_root(raw)` for absolute targets and through the cwd for relative ones; the new parsing must not
remove targets from the `touched` computation.

**W6 — Same rule in both modes.** The redirect and cmdlet checks run before and independently of the `checks` allow
list. An allowed command (`allowed_by`) is matched against the command words without redirections, so
`python tools/ledger.py --check > <temp>/x` passes in checks mode and `… > out.txt` (in the repo) does not. This is
"no widening": the allow list still decides only which commands run, never where output may go. Recorded
assumption: the handover's "keeps its meaning" is read this way; the alternative (no redirect at all after an
allowed command) would make checks mode stricter than strict mode for the same target.

**W7 — Variables.** Only what the guard already resolves: a literal assignment earlier on the line (`F=…`,
`$f = "…"`). `F=<temp>/v.md; cat > "$F"` passes; `> "$TEMP/x"` and `> "$UNKNOWN/x"` are unresolved and deny when
the pipeline touches a reviewed repository (the handover lists the unknown variable as denied; `$TEMP` is not special
— the prompt names the literal session temp path).

**W8 — Docs.** `radark/README.md` "Read-only enforcement": redirect / `Out-File` / `Set-Content` / `Add-Content` into
the reviewer's folder or the session temp from any directory, what stays denied; "Read-only mode per reviewer": the
"in every mode output redirection … stay denied" sentence names "outside the reviewer's own places". Module docstring
of `guard.py` likewise. Neutral names only.

## Risks / Trade-offs

- A redirect target that is a symlink inside the session temp pointing into a reviewed repository → W2's resolved
  form fails, denied (tested in M9 for `cp`; a test is added for `>`).
- A reviewer could write a script into the session temp and run it in the repository → the script run is not
  read-only and stays denied; the before/after comparison remains the backstop.
- Parsing PowerShell parameters by prefix may misread an exotic parameter → unknown parameters deny (fail closed).
- More code in the guard's hot path: segment parsing is linear in the line; no new subprocess.

## Migration Plan

None: only lines that were denied can become allowed. Non-reviewer sessions do not run the rule.

## Open Questions

None for the sender; the assumptions are W6 (redirect after an allowed command) and the Non-Goals (`tee`, `$TEMP`).
