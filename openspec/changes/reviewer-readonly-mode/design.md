# Design: per-reviewer read-only mode (HO-20261202-liws, RB-046)

## Context

A reviewer session (kind `reviewer`) gets `HARNESS_READONLY` (the reviewed repositories) from `runner.session_env`;
the guard hook (`radark/hooks/guard.py`, `readonly_rule`) splits a shell line into segments, tracks `cd` and literal
assignments, and denies a pipeline that works in or names a reviewed repository unless every segment passes
`_segment_readonly` (the fixed lists `RO_GIT` / `RO_READERS`) and nothing redirects output. The prompt paragraph is
the constant `prompts.READONLY_RULES`, used by the verdict prompt and by a reviewer's act prompt. After each reviewer
session the dispatcher compares branch heads and `git status --porcelain` of the reviewed repositories
(`readonly_snapshot`); a difference voids the verdict. The handover asks that strictness be set per reviewer in the
configuration, with no setting behaving exactly as v0.11.0. Names and shape are the team's choice.

## Goals / Non-Goals

Goals: a per-reviewer mode and allow list in `[[teams]]`; the guard, the prompt and the reports follow it; strict
default identical to v0.11.0; the before/after comparison for every mode.

Non-goals: allowing writes in a reviewed repository (no mode does); per-repository allow lists; regular expressions or
wildcards in entries; changing the rules of non-reviewer sessions.

## Decisions

### M1. Keys and validation

On a `[[teams]]` entry of kind `reviewer`:

```toml
readonly = "checks"                      # "strict" (default) or "checks"
readonly_allow = ["python tools/ledger.py --check", "make drift-summary"]
```

- `readonly` missing → `"strict"`. Values other than `"strict"` / `"checks"` → error.
- `readonly_allow` is only valid with `readonly = "checks"`, and `"checks"` requires a non-empty list (a checks mode
  with nothing allowed is the strict mode with a misleading name; an error tells the owner at once).
- Each entry: a non-empty string whose words (M2) are non-empty and which contains none of `;`, `&`, `|`, `<`, `>`,
  a backtick, `$(`, a newline. Duplicates are dropped, order kept.
- Either key on a team of another kind → error naming the team and the key (as `reviews` today).
- All errors: `ConfigError`, exit 2, also from `check`. Stored as `Team.readonly_mode: str`,
  `Team.readonly_allow: tuple[str, ...]`.

Alternatives considered: one key `readonly_allow` whose presence means checks (rejected: the owner asked for a named
mode, and an explicit `"strict"` documents intent); an `"off"` mode (rejected: no reviewer may write; the comparison
would void every verdict anyway).

### M2. Matching an allow entry (guard)

An entry and a command segment are split into words with the guard's tokenizer (`tokens`: `shlex` non-POSIX,
surrounding quotes removed), after leading `X=1` assignments of the segment are dropped and variables are expanded as
today. Each word is normalised: `\` → `/`, a leading `./` removed. The first word is compared by its base name when
the entry's first word has no `/`, case-folded and without a `.exe` suffix (`python`, `python.exe`,
`C:/…/python.exe` all match `python`); other words compare exactly (case-sensitive). A segment matches when its words
**start with** all words of the entry, word by word: `python tools/ledger.py --check` matches
`python tools/ledger.py --check --verbose`, but not `python tools/ledger.py --checkall` (a longer word) or
`python tools/ledger.py` (a shorter command). Trailing words are allowed because an entry is a "command prefix" as
the handover puts it; the README tells the owner to write entries specific enough, and the before/after comparison
catches a listed command that writes anyway (assumption recorded for the owner's review).

### M3. Where the allow list applies

In `"checks"` mode `_segment_readonly` treats a matching segment as read-only, so it may run in, `cd` into, `git -C`
or name a reviewed repository, and may be part of a pipeline with other read-only segments
(`python tools/ledger.py --check | head -20`). Unchanged in every mode: a pipeline with output redirection
(`WRITES_OUTPUT`) is denied; a segment with an unresolved `$(` / backtick / variable is denied; `xargs` checks the
command it runs with the same rule; file-writing tools are denied outside the reviewer's folder and the session temp
directory. The allow list adds to the built-in read-only lists; it never removes from them.

### M4. Environment of the hooks

`runner.session_env` adds, for a reviewer session, `HARNESS_READONLY_MODE` (`strict` / `checks`) and, in checks mode,
`HARNESS_READONLY_ALLOW` (a JSON array of the entries); both are removed otherwise, like `HARNESS_READONLY`. The guard
reads them per call: a missing or unknown mode, or an allow value that is not a JSON array of strings, means strict
(fail closed: an unreadable setting can only deny more, never less).

### M5. Prompt paragraph and denial reason

`prompts.READONLY_RULES` becomes `prompts.readonly_rules(team)`:
- strict: exactly the v0.11.0 text;
- checks: the same text with the sentence about checks replaced by: "Besides these, you may run the following
  commands in the reviewed repository itself (they must not change it): `…`, `…`. Any other check runs in a
  `git clone` in the session temp directory or your own folder." The comparison sentence stays.

The guard's `readonly_reason` in checks mode adds "or one of the commands allowed for this reviewer: `…`" (entries
quoted, the list cut at 300 characters with `…`). Both call sites in `__main__.py` (verdict prompt, reviewer act
prompt) pass the team.

### M6. Reporting

`config.review_lines` appends the mode to each reviewer: `readonly: strict` or `readonly: checks, N allowed`, e.g.
`Review: app -> qa (focus: reviewers/qa-focus.md, up to 3 rounds, readonly: checks, 2 allowed), security (focus:
inline, up to 3 rounds, readonly: strict)`. The mode is shown for strict reviewers too, so every line says what a
reviewer may run; this is the only visible difference for a configuration without the keys (assumption: an added
field in a report line does not count against "behaves exactly as v0.11.0", which is about what is allowed). A
reviewer that reviews no team keeps its note; `dry-run` and `check` print the same lines.

### M7. Plain read-only pipelines of a strict reviewer

They are already judged per segment since RB-044: `git status --porcelain | wc -l`,
`git diff --name-only HEAD~1 | grep spec; git status --porcelain | wc -l`, `2>/dev/null` and `|| true` pass in strict
mode today (checked against v0.11.0's guard while writing this design). This is safe because every segment must be
on the read-only lists and output redirection anywhere in the pipeline denies it. The denials seen in the field came
from a segment that is not a read-only command (a project check script run in place); that is what the checks mode
is for. This change adds regression tests for the per-segment judgement and does not change it.

### M8. Quotes in a strict reviewer's line (product return of HO-20261202-liws)

The rule split a line at every `|`, `;`, `&`, `&&`, `||` and newline, also inside quotes. `grep -E "^-|^=="` became the
segments `grep -E "^-` and `^=="`; a cut segment has an unbalanced quote, the tokenizer gives up, and a segment that
cannot be read counts as touching a reviewed repository and denies the line, wherever it runs. That denied shape 2b
of the return comment (`git show a1 b2 c3 --format="== %h" -- ':/*.test.ts' ':/*.spec.ts' | grep -E "^-|^==" | grep
-v "^---"`): neither the pathspecs nor `^---` were the cause. The split now keeps quoted text together, as the shell
reads it: Bash escapes with `\` outside single quotes, PowerShell with a backtick, so `echo \"; rm -rf src` still has
a real `;`, and a PowerShell `"C:\dir\"; Remove-Item x` still ends the string at the second quote. With unbalanced
quotes the old split is used (it can only cut more). Any other mismatch with the shell's quoting (`$'…'`, PowerShell's
nested `"$(… "…")"`, smart quotes) makes the guard cut more, never less. The output-redirection check (`>`, `tee`,
`Out-File`, …) looks at the segment without its quoted text, so `grep "=>"` passes and `> "out|x"` is denied.

**Shapes 1 and 2a and the real layout.** Both pass on v0.11.0's guard and on this change, in the `review` fixture and
in a test with the live layout: the session temp `<run>/tmp/qa` under a run directory outside every repository, the
clone `<session temp>/qa/r1` with its own `.git` whose `origin` is the reviewed repository, `ls ..` from the clone,
paths with `\` and with `/` (`test_strict_reviewer_live_line_shapes_pass_on_the_real_layout`). Ruled out: the layout
(the guard reads no `.git` or `origin`; `..` from the clone resolves into the session temp), the session temp under
the run directory, and also a run directory inside the reviewed repository (checked by hand: shapes 1-3 still pass;
shape 4 is then denied, as the session temp directory is part of the reviewed repository and M9 writes only outside it).
Found cause: the same split. v0.11.0 denies shape 1 as soon as the `grep` pattern holds a `|`, `;` or `&`
(`grep -n "vitest|jest" …`, denied even in the clone, as an unreadable segment counts as touching), and shape 2a also
for a `>` or `<` in the pattern (`grep -n "=>"`, cwd in the reviewed repository); the published shapes had their
patterns neutralised to `"x"` / `"y"`, which hid it. `test_separators_and_redirects_inside_quotes_are_text` covers
these patterns on the live layout.

### M9. Copying out of a reviewed repository (shape 4)

`mkdir -p <temp>/r1/node_modules && cp -rL <repo>/node_modules/typescript <temp>/r1/node_modules/` reads the reviewed
repository and writes only into the session temp directory, so it passes now: `cp`, `Copy-Item` (`cpi`, `copy`) and
`mkdir` (`md`) count as read-only for the reviewed repositories when every path they write lies in the reviewer's
folder or the session temp directory and in no reviewed repository, from every directory the segment may run in, in
the raw and the resolved form (a symlink in the temp directory to the repository does not count). The written paths:
for `cp` the last operand or the `-t` / `--target-directory` value (also under `xargs`, where the sources come from the
input); for `Copy-Item` `-Destination` (any abbreviation from `-De`, also `-Dest:<path>`) or the second positional
argument; for `mkdir` each argument. Denied: `cp -l` / `--link` / `-s` / `--symbolic-link` (a link in the temp
directory would let a later write reach the repository's file), a `-t` inside a cluster (`-rt <dir>`), an unknown or
unresolved target, `Copy-Item -ToSession` / `-FromSession`, `mv` (it removes the source). The before/after comparison
still guards it. The deny reason is unchanged; the strict reason and prompt stay v0.11.0's text (M5).

### M10. Command substitution in a pipeline that touches a reviewed repository

Found while testing M8: `git show "$(rm -rf src)"` with the cwd in the reviewed repository passed on v0.11.0, as an
unresolved word denied only on a line that names the repository. A pipeline that touches a reviewed repository is now
denied when a segment has a command substitution: `$(`, a backtick, `<(` or `>(` in Bash; `$(` or `@(` in PowerShell
(a PowerShell backtick is an escape, not a substitution). Plain variables keep their rule. Known limit, left to the
permission mode and the comparison: a PowerShell script block given to a listed reader (`Where-Object { … }`).

## Risks / Trade-offs

- A listed prefix with extra words could write (`--check --fix`) → the comparison voids the verdict and escalates;
  the README asks for specific entries.
- A listed command can read files outside the repository or the network → out of scope; the reviewer's permission
  mode still applies to everything the guard does not deny (the guard only denies).
- Two reviewers with different modes on one repository run one at a time already, so a violation stays attributed.
