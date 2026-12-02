"""PreToolUse guard for routine denials (fewer-owner-waits D1-D5), on Bash, PowerShell, Write, Edit and NotebookEdit.

It recognises three kinds of routine commands and either allows a narrow, safe form or denies with a reason that
names the allowed way:

- discarding working-tree edits: `git restore` / `git checkout --` of named files inside the team repository is
  allowed; a broad form (`.`, a directory, a wildcard, pathspec magic, a path outside the repository, `--source`) is
  denied;
- stopping processes: by ID, when every ID descends from the session's own Claude Code process, is allowed; by name
  or image, or a process outside that tree, is denied;
- temporary files: a write to the system temporary directory is denied; the session temp directory is the place.

A reviewer session (reviewer-team-kind R9: `HARNESS_READONLY` names the reviewed repositories) also gets the
`readonly` rule: a file write outside its own folder and the session temp directory is denied, and so is a shell
command in or naming a reviewed repository unless every part of it is a read-only command; a leading `cd` sets the
directory of the segments after it and a literal assignment names its value in later `$var`. This rule only denies.
How strict it is comes from the reviewer's configuration (reviewer-readonly-mode M4): `HARNESS_READONLY_MODE` is
`strict` (the default, also when missing or unknown) or `checks`; in checks mode `HARNESS_READONLY_ALLOW` (a JSON array
of command prefixes) names commands that also count as read-only, matched word by word (M2). An unreadable setting
means strict: it can only deny more. Output redirection and file writes outside the reviewer's own places stay denied
in every mode. A separator or a redirect inside quotes is text (M8); `cp`, `Copy-Item` and `mkdir` whose targets all
lie in the reviewer's own folder or the session temp directory count as read-only for the reviewed repository (M9); a
command substitution in a pipeline that touches it is denied (M10). An output redirection (`>`, `>>`, `>|`, `N>`,
`&>`, `*>`) and `Out-File` / `Set-Content` / `Add-Content` count as a write into the reviewer's own places, from any
directory, when every written path resolves there and not into a reviewed repository (reviewer-redirect-own-places
W1-W4); an unresolved or wildcard target, `tee` / `Tee-Object` and an unknown cmdlet parameter deny. Input
redirections and heredocs read. In PowerShell (reviewer-readonly-powershell-cmdlets P1-P6) the reading cmdlets also
include `ForEach-Object`, `Format-*` (an explicit list), `Get-Member`, `Group-Object`, `Out-Null`, ...; a statement
that only reads a value (`$x.Prop`, `$_`, a literal, joined by comparison operators) reads; `$x = <pipeline>` reads
when the pipeline does and leaves `$x` unknown; every script block `{ ... }` is judged like a line of its own, so a
writing block denies on any command; a grouping `( ... )`, a method call and a type literal deny.

Anything else prints nothing, so the permission mode decides exactly as before. An allow is given only for a single
simple command (no `;`, `&&`, `||`, `|`, `&`, newline, backtick, `$(`, redirection), so it covers exactly the
narrow form; a compound command can only be denied."""
from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path

import hookcommon as hc

DISCARD_REASON = (
    "Discarding edits is allowed only for named files of this repository: run `git restore -- <file> [<file>…]` "
    "(one command, nothing else on the line), or re-write each file with the edit tool. Whole-tree or "
    "out-of-repository discards stay denied."
)
STOP_REASON = (
    "Stop only processes this session started, by their ID: `Stop-Process -Id <pid>` (or `taskkill /PID <pid> /T /F`) "
    "is allowed for processes started in this session. Better: start servers as background tasks and stop them with "
    "the task tool. Processes by name or not started by this session stay denied."
)


def temp_reason(temp_dir: str) -> str:
    return (f"Temporary files go to `{temp_dir}` (it is also `$TEMP`/`$TMP` in this session); write them there.")


SHELLS = ("Bash", "PowerShell")
NOT_SIMPLE = re.compile(r";|&|\||\n|\r|`|\$\(|>|<")
SEGMENT_SPLIT = re.compile(r";|&&|\|\||\||&|\n|\r")
PROCESS_TABLE_TIMEOUT = 15
PS_KEYS = ("-id", "-name", "-processname", "-inputobject")


# ---- paths

def _norm(path: str) -> str:
    """Comparable form of a path: forward slashes, no trailing slash, case-folded on Windows."""
    text = str(path).replace("\\", "/").rstrip("/")
    return text.lower() if os.name == "nt" else text


def _msys(path: str) -> str | None:
    """`C:\\Temp` as Git Bash writes it: `/c/Temp`."""
    m = re.match(r"^([A-Za-z]):[\\/](.*)$", path)
    return f"/{m.group(1).lower()}/{m.group(2)}" if m else None


def _inside(path: str, root: str) -> bool:
    p, r = _norm(path), _norm(root)
    return bool(r) and (p == r or p.startswith(r + "/"))


def _resolve(path: str, cwd: str) -> str:
    p = Path(path)
    if not p.is_absolute():
        p = Path(cwd) / p
    try:
        return str(p.resolve())
    except OSError:
        return os.path.abspath(str(p))


def system_temps(env: dict) -> list[str]:
    """The original temp directories, `/tmp`, and their Git Bash forms, except one inside the session temp dir or the
    repository. The callers exempt the session temp dir and the repository themselves (they may lie under one)."""
    found = [t for t in (env.get("HARNESS_SYSTEM_TEMP") or "").split(os.pathsep) if t.strip()]
    keep = []
    for t in found:
        if any(x and _inside(t, x) for x in (env.get("HARNESS_TEMP"), env.get("HARNESS_REPO"))):
            continue
        keep.append(t)
    keep += [m for m in (_msys(t) for t in keep) if m]
    return list(dict.fromkeys(keep + ["/tmp"]))


# ---- text that only mentions a path (denial-with-allowed-way-retried-once D7)

HEREDOC_OPEN = re.compile(r"(?<!<)<<(-?)[ \t]*(['\"]?)([A-Za-z_][\w-]*)\2")
HERESTRING_OPEN = re.compile(r"@(['\"])[ \t]*$")
MESSAGE_ARG = re.compile(r"""(?:(?<=\s)|^)(?:-m|--message)(?:=|[ \t]+)("(?:[^"\\]|\\.)*"|'[^']*'|[^\s;&|]+)""")


def strip_text(command: str) -> str:
    """The command without heredoc bodies, PowerShell here-string bodies and the value of a `-m` / `--message`
    argument: text there names no path the command writes. Opening and closing lines stay, so a redirect on them is
    still checked."""
    kept: list[str] = []
    lines = command.split("\n")
    i = 0
    while i < len(lines):
        line = lines[i].rstrip("\r")
        kept.append(line)
        i += 1
        words = [(m.group(1), m.group(3)) for m in HEREDOC_OPEN.finditer(line)]
        for dash, word in words:  # several bodies follow one another, in the order of their openers
            while i < len(lines):
                body = lines[i].rstrip("\r")
                i += 1
                if body.strip() == word:  # stripped: an unmatched body would hide the rest of the command
                    break
        opener = None if words else HERESTRING_OPEN.search(line)
        if opener:
            close = opener.group(1) + "@"
            while i < len(lines):
                body = lines[i].rstrip("\r")
                i += 1
                if body.startswith(close):
                    kept.append(body[len(close):])  # e.g. `'@ | Set-Content <path>` is still checked
                    break
    return MESSAGE_ARG.sub(" ", "\n".join(kept))


# ---- rules

def temp_rule(tool: str, tool_input: dict, cwd: str, env: dict) -> tuple[str, str] | None:
    session_temp = env.get("HARNESS_TEMP")
    if not session_temp:
        return None
    temps = system_temps(env)
    if tool in ("Write", "Edit"):
        path = tool_input.get("file_path")
        if not isinstance(path, str) or not path.strip():
            return None
        forms = {_resolve(path, cwd), os.path.abspath(os.path.join(cwd, path)), path}

        def under(root: str | None) -> bool:  # raw and resolved forms (symlinks, Windows short names)
            return bool(root) and any(_inside(f, r) for f in forms for r in {root, _resolve(root, cwd)})

        if under(session_temp) or under(env.get("HARNESS_REPO")):
            return None
        if any(under(t) for t in temps):
            return "deny", temp_reason(session_temp)
        return None
    command = tool_input.get("command")
    if not isinstance(command, str):
        return None
    text = _norm(strip_text(command))
    repo = env.get("HARNESS_REPO") or ""
    owned = sorted({x for x in (session_temp, _msys(session_temp), repo, _msys(repo)) if x}, key=len, reverse=True)
    for own in owned:  # the session temp dir and the repository may lie under the system temp dir
        text = text.replace(_norm(own), " ")
    for t in temps:
        if re.search(r"(?:^|[\s'\"=(,])" + re.escape(_norm(t)) + r"(?=$|[/\s'\"),;|&>])", text):
            return "deny", temp_reason(session_temp)
    return None


def simple(command: str) -> bool:
    return not NOT_SIMPLE.search(command.strip())


def tokens(segment: str) -> list[str] | None:
    try:
        parts = shlex.split(segment, posix=False)
    except ValueError:
        return None
    return [_strip(p) for p in parts]


def discard_rule(argv: list[str], cwd: str, env: dict) -> str | None:
    """'allow', 'deny' or None for one tokenized command."""
    if len(argv) < 2 or argv[0].lower() not in ("git", "git.exe"):
        return None
    sub, rest = argv[1], argv[2:]
    paths: list[str] = []
    if sub == "restore":
        dashdash = False
        for a in rest:
            if dashdash or not a.startswith("-"):
                paths.append(a)
            elif a == "--":
                dashdash = True
            elif a in ("--worktree", "-W", "--staged", "-S"):
                continue
            elif a in ("-s", "--source") or a.startswith("--source=") or (a.startswith("-s") and len(a) > 2):
                return "deny"
            else:
                return None  # another option (`-p`, `--ours`, ...): left to the permission mode
    elif sub == "checkout":
        if rest == ["."]:
            return "deny"
        if not rest or rest[0] != "--":
            return None
        paths = rest[1:]
    else:
        return None
    if not paths:
        return None
    repo = env.get("HARNESS_REPO")
    unknown = False
    for p in paths:
        if any(c in p for c in "*?[") or p.startswith(":") or p.strip() in (".", "./", ".\\", ""):
            return "deny"
        if not repo:
            unknown = True
            continue
        full = _resolve(p, cwd)
        if not _inside(full, repo) or _norm(full) == _norm(repo):
            return "deny"
        if os.path.isdir(full):
            return "deny"
        if not os.path.isfile(full):
            unknown = True  # e.g. a deleted file: not allowed by the hook, left to the permission mode
    return None if unknown else "allow"


def stop_targets(argv: list[str]) -> tuple[list[str], bool] | None:
    """(IDs, by name or unverifiable) of a recognised stop command, or None."""
    name = argv[0].lower() if argv else ""
    args = argv[1:]
    ids: list[str] = []
    other = False
    if name == "kill" and any(a.lower().partition(":")[0] in PS_KEYS for a in args):
        name = "stop-process"  # PowerShell's `kill` alias with named parameters
    if name in ("stop-process", "spps"):
        def collect(value: str) -> None:
            ids.extend(x for x in value.split(",") if x)

        i = 0
        while i < len(args):
            a = args[i]
            key, _, inline = a.lower().partition(":") if a.startswith("-") else ("", "", "")
            if key == "-id":
                value = a.split(":", 1)[1] if inline else (args[i + 1] if i + 1 < len(args) else "")
                i += 0 if inline else 1
                collect(value)
                while value.endswith(",") and i + 1 < len(args):  # `-Id 1, 2`
                    i += 1
                    value = args[i]
                    collect(value)
            elif key in ("-name", "-processname", "-inputobject"):
                other = True
                i += 0 if inline else 1
            elif not key:
                collect(a)
            # other switches: -Force, -PassThru, -Confirm:$false, -WhatIf
            i += 1
        if not ids:
            other = True  # piped input or nothing named: not verifiable
    elif name in ("taskkill", "taskkill.exe"):
        i = 0
        while i < len(args):
            low = args[i].lower()
            if low in ("/pid", "-pid") and i + 1 < len(args):
                ids.append(args[i + 1])
                i += 1
            elif low in ("/im", "-im", "/fi", "-fi"):
                other = True
                i += 1
            i += 1
        if not ids:
            other = True
    elif name == "kill":
        signal, rest_ids, i = False, False, 0
        while i < len(args):
            a = args[i]
            if a in ("-l", "-L") or a.startswith("%"):
                return None  # listing signals, or a job of the shell itself
            if not rest_ids and a in ("-s", "-n"):
                signal, i = True, i + 2
                continue
            if not rest_ids and a == "--":
                rest_ids = True
            elif a.startswith("-") and not rest_ids and not signal and not ids:
                signal = True  # `-9`, `-TERM`
            elif a.startswith("-"):
                other = True  # a negative ID: a process group
            else:
                ids.append(a)
            i += 1
        if not ids and not other:
            return None
    elif name in ("pkill", "killall"):
        other = True
    else:
        return None
    return ids, other


def stop_rule(argv: list[str], table_fn=None, root: int | None = None) -> str | None:
    found = stop_targets(argv)
    if found is None:
        return None
    ids, other = found
    if other or not ids or not all(x.isdigit() for x in ids):
        return "deny"
    try:
        table = (table_fn or process_table)()
    except Exception:
        table = None
    if not table:
        return "deny"
    own = session_tree(table, root)
    return "allow" if all(int(x) in own for x in ids) else "deny"


# ---- the process tree (fewer-owner-waits D4)

def process_table() -> dict[int, dict]:
    """{pid: {"ppid", "name", "created"}} of every process; one PowerShell call on Windows, `ps` elsewhere."""
    if os.name == "nt":
        script = ("Get-CimInstance Win32_Process | Select-Object ProcessId,ParentProcessId,Name,"
                  "@{n='Created';e={if ($_.CreationDate) { $_.CreationDate.ToFileTimeUtc() } else { 0 }}} | "
                  "ConvertTo-Json -Compress")
        p = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
                           capture_output=True, timeout=PROCESS_TABLE_TIMEOUT)
        rows = json.loads(p.stdout.decode("utf-8", errors="replace") or "[]")
        rows = rows if isinstance(rows, list) else [rows]
        return {int(r["ProcessId"]): {"ppid": int(r.get("ParentProcessId") or 0), "name": str(r.get("Name") or ""),
                                      "created": int(r.get("Created") or 0)} for r in rows}
    p = subprocess.run(["ps", "-A", "-o", "pid=,ppid=,comm="], capture_output=True, timeout=PROCESS_TABLE_TIMEOUT)
    table = {}
    for line in p.stdout.decode("utf-8", errors="replace").splitlines():
        parts = line.split(None, 2)
        if len(parts) >= 2 and parts[0].isdigit() and parts[1].isdigit():
            table[int(parts[0])] = {"ppid": int(parts[1]), "name": parts[2] if len(parts) > 2 else "", "created": 0}
    return table


def _is_python(name: str) -> bool:
    low = os.path.basename(name or "").lower()
    return low.startswith("python") or low in ("py", "py.exe")


def session_root(table: dict[int, dict], start: int) -> int:
    """The session's Claude Code process: the hook's parent, above a Python launcher (a virtual environment's
    `python.exe` on Windows starts the real interpreter as its child)."""
    pid, seen = start, set()
    while pid in table and _is_python(table[pid]["name"]) and pid not in seen:
        seen.add(pid)
        parent = table[pid]["ppid"]
        if parent not in table:
            break
        pid = parent
    return pid


def session_tree(table: dict[int, dict], root: int | None = None) -> set[int]:
    """IDs of the processes descended from the session root, without the root and the hook's own chain upward.
    A child created before its parent is a reused parent ID, not a descendant."""
    root = session_root(table, os.getppid()) if root is None else root
    children: dict[int, list[int]] = {}
    for pid, info in table.items():
        if pid != info["ppid"]:
            children.setdefault(info["ppid"], []).append(pid)
    tree, todo = set(), [root]
    while todo:
        parent = todo.pop()
        for child in children.get(parent, []):
            created, parent_created = table[child].get("created") or 0, (table.get(parent) or {}).get("created") or 0
            if child in tree or child == root or (created and parent_created and created < parent_created):
                continue
            tree.add(child)
            todo.append(child)
    chain, pid = set(), os.getpid()
    while pid and pid not in chain:  # the hook itself and everything above it
        chain.add(pid)
        pid = (table.get(pid) or {}).get("ppid") or 0
    return tree - chain - {root}


# ---- read-only reviewed repositories (reviewer-team-kind R9)

REASON_ALLOW_MAX = 300


def readonly_reason(temp_dir: str | None, allow: list[str] | tuple[str, ...] = ()) -> str:
    """The denial reason; in checks mode it also names the commands allowed for this reviewer (M5)."""
    where = temp_dir or "<session temp directory>"
    extra = ""
    if allow:
        listed = ", ".join(f"`{a}`" for a in allow)
        if len(listed) > REASON_ALLOW_MAX:
            listed = listed[:REASON_ALLOW_MAX].rstrip() + "…"
        extra = f" or one of the commands allowed for this reviewer: {listed}"
    return ("The reviewed repository is read-only: use git log/show/diff/blame/status and file reads" + extra
            + f"; to run a check, `git clone <repository> {where}/<name>` (or run the clone and the check as separate "
            f"commands), then `cd {where}/<name>` and run it there. A reviewer writes only in its own folder or "
            f"`{where}`.")


def readonly_setting(env: dict) -> list[str]:
    """The allow entries of a reviewer in checks mode; empty (strict) when the mode is missing, unknown or the list
    is not a JSON array of non-empty strings (fail closed, reviewer-readonly-mode M4)."""
    if (env.get("HARNESS_READONLY_MODE") or "").strip() != "checks":
        return []
    try:
        allow = json.loads(env.get("HARNESS_READONLY_ALLOW") or "")
    except ValueError:
        return []
    if not isinstance(allow, list) or not allow or not all(isinstance(a, str) and a.strip() for a in allow):
        return []
    return [a.strip() for a in allow]


def _word(w: str) -> str:
    w = w.replace("\\", "/")
    return w[2:] if w.startswith("./") else w


def _program(w: str) -> str:
    name = w.rsplit("/", 1)[-1].lower()
    return name.removesuffix(".exe")


def allowed_by(argv: list[str], allow: list[list[str]]) -> bool:
    """The segment's words start with all words of an entry (M2): words normalised (backslash -> `/`, no leading `./`);
    the program compared by base name, case-folded and without `.exe`, when the entry's program has no `/`."""
    if any(UNRESOLVED.search(a) for a in argv):  # `$(...)`, a backtick or a variable left: not a known command
        return False
    words = [_word(a) for a in argv]
    for entry in allow:
        want = [_word(e) for e in entry]
        if not want or len(words) < len(want):
            continue
        first_ok = _program(words[0]) == _program(want[0]) if "/" not in want[0] else words[0] == want[0]
        if first_ok and words[1:len(want)] == want[1:]:
            return True
    return False


EDIT_TOOLS = ("Write", "Edit", "NotebookEdit")
RO_GIT = {"log", "show", "diff", "status", "blame", "rev-parse", "rev-list", "ls-files", "ls-tree", "cat-file", "grep",
          "branch", "tag", "describe", "shortlog", "clone", "--version", "help", "reflog", "show-ref", "for-each-ref",
          "merge-base", "name-rev", "whatchanged", "count-objects", "config"}
RO_READERS = {"cat", "head", "tail", "ls", "dir", "wc", "grep", "rg", "find", "sed", "awk", "sort", "uniq", "diff",
              "less", "more", "file", "stat", "pwd", "echo", "printf", "true", "tree", "cd", "pushd", "popd", "chdir",
              "ho", "ho.cmd", "ho.exe", "type", "test", "[", "basename", "dirname", "realpath", "readlink", "cut",
              "tr", "column", "nl", "jq", "md5sum", "sha256sum", "cmp", "comm", "xargs",
              # PowerShell (case-folded)
              "get-content", "gc", "get-childitem", "gci", "select-string", "sls", "measure-object", "measure",
              "test-path", "resolve-path", "rvpa", "get-item", "gi", "get-location", "gl", "set-location", "sl",
              "push-location", "pop-location", "write-output", "write-host", "select-object", "select",
              "where-object", "where", "sort-object", "sort", "format-table", "ft", "format-list", "fl", "out-string",
              "get-filehash", "compare-object", "split-path", "join-path", "get-itemproperty"}
# PowerShell-only readers (reviewer-readonly-powershell-cmdlets P1): `fc` in Bash is the history editor, `%` / `?`
# mean nothing there. An explicit list, not a `format-` prefix: an unknown name fails closed.
PS_READERS = {"foreach-object", "%", "foreach", "?", "format-wide", "fw", "format-custom", "fc", "format-hex", "fhx",
              "out-host", "oh", "out-null", "get-member", "gm", "group-object", "group", "convertto-json",
              "convertfrom-json"}
# a PowerShell value statement (P4): operands joined by operators
PS_VAR = re.compile(r"^\$(?:\{[^{}]+\}|(?:env:)?[A-Za-z_]\w*|_)(?:\.[A-Za-z_]\w*|\[[^\[\]()]*\])*$", re.IGNORECASE)
PS_NUMBER = re.compile(r"^-?(?:0x[0-9a-f]+|\d+(?:\.\d+)?)(?:[kmgtp]b)?$", re.IGNORECASE)
PS_BAREWORD = re.compile(r"^[\w.*?/\\:~-]+$")
PS_COMPARE = {f"-{p}{op}" for p in ("", "c", "i")
              for op in ("eq", "ne", "gt", "ge", "lt", "le", "like", "notlike", "match", "notmatch", "contains",
                         "notcontains", "in", "notin")} | {"-is", "-isnot"}
PS_LOGIC = {"-and", "-or", "-xor", ","}
PS_UNARY = {"-not", "!"}
# `$name = <rest>` that is not a literal assignment (P5); `+=`, a cast or `==` do not match
ASSIGN_PIPE = re.compile(r"^\$(\{[^{}]+\}|(?:env:)?[A-Za-z_]\w*)\s*=(?![=])\s*(.*)$", re.IGNORECASE | re.DOTALL)
HASH_ENTRY = re.compile(r"""^\s*([A-Za-z_]\w*|'[^']*'|"[^"$`]*")\s*=\s*(.*?)\s*$""", re.DOTALL)
QUIET = re.compile(r"\d?>&\d|\d?>\s*(?:/dev/null|nul|\$null)(?=\s|$|;|\||&)", re.IGNORECASE)
# `git branch` lists only with no name, or with a flag that puts it in list mode (a name is then a pattern)
BRANCH_WRITE = ("-d", "-D", "-m", "-M", "-c", "-C", "-f", "--force", "--delete", "--move", "--copy",
                "--set-upstream-to", "-u", "--unset-upstream", "--edit-description", "-t", "--track", "--no-track")
BRANCH_LIST = ("-l", "--list", "-v", "-vv", "--verbose", "--contains", "--no-contains", "--merged", "--no-merged",
               "--points-at", "--show-current")
BRANCH_VALUE = ("--format", "--sort", "--contains", "--no-contains", "--merged", "--no-merged", "--points-at")
SEPARATOR = re.compile(r"(&&|\|\||;|(?<!>)\||&(?!>)|\n|\r)")  # `&>` and `>|` are redirections, not separators
CD_NAMES = ("cd", "chdir", "pushd", "set-location", "sl", "push-location")
POP_NAMES = ("popd", "pop-location")
ASSIGN_PS = re.compile(r"""^\$((?:env:)?[A-Za-z_]\w*)\s*=\s*("[^"$`]*"|'[^']*'|[^\s"'$`;|&()<>]+)$""", re.IGNORECASE)
ASSIGN_SH = re.compile(r"""^([A-Za-z_]\w*)=("[^"$`]*"|'[^']*'|[^\s"'$`;|&()<>]*)$""")
VAR_USE = re.compile(r"\$\{((?:env:)?[A-Za-z_]\w*)\}|\$((?:env:)?[A-Za-z_]\w*)", re.IGNORECASE)
UNRESOLVED = re.compile(r"\$\{?(?:env:)?[A-Za-z_]|\$\(|`", re.IGNORECASE)
SUBST_SH = re.compile(r"\$\(|`|[<>]\(")
SUBST_PS = re.compile(r"[$@]\(")
TEE_NAMES = ("tee", "tee-object")  # write and pass on: stay denied in a touched pipeline (W4)
OUT_NAMES = ("out-file", "set-content", "add-content")
OUT_ALIASES = ("sc", "ac")  # PowerShell only: in Bash `sc` is the Windows service tool
# a redirection token as the shell reads it, unquoted (reviewer-redirect-own-places W1); the group is an attached target
REDIRECT_OUT = re.compile(r"^(?:\d|&|\*)?>(?:>|\|)?(.*)$", re.DOTALL)
REDIRECT_IN = re.compile(r"^(?:<<<|<<-?|\d?<)(.*)$", re.DOTALL)
GLOB = re.compile(r"[*?\[]")
# Out-File / Set-Content / Add-Content parameters (W3): the written path, values skipped, switches
OUT_PATH_PARAMS = ("filepath", "path", "literalpath", "pspath", "lp")
OUT_VALUE_PARAMS = ("encoding", "width", "inputobject", "value", "stream")
OUT_SWITCHES = ("append", "noclobber", "nonewline", "force", "passthru", "whatif", "confirm")


def readonly_roots(env: dict) -> list[str]:
    return [r for r in (env.get("HARNESS_READONLY") or "").split(os.pathsep) if r.strip()]


def _forms(root: str) -> list[str]:
    return [x for x in (root, _msys(root)) if x]


def _in_roots(path: str, roots: list[str], cwd: str) -> bool:
    forms = {path, _resolve(path, cwd), os.path.abspath(os.path.join(cwd, path))}
    return any(_inside(f, form) for f in forms for r in roots for form in {*_forms(r), _resolve(r, cwd)})


def _names_root(text: str, roots: list[str]) -> bool:
    low = _norm(text)
    return any(re.search(r"(?:^|[\s'\"=(,:])" + re.escape(_norm(form)) + r"(?=$|[/\s'\"),;|&>:])", low)
               for r in roots for form in _forms(r))


def _native(path: str) -> str:
    """A Git Bash path (`/c/x`) as Windows writes it (`C:/x`), and `~` expanded; other paths unchanged."""
    m = re.match(r"^/([A-Za-z])(/.*)?$", path) if os.name == "nt" else None
    return f"{m.group(1).upper()}:{m.group(2) or '/'}" if m else os.path.expanduser(path)


def _branch_readonly(rest: list[str]) -> bool:
    if any(a in BRANCH_WRITE or a.startswith(("--set-upstream-to=", "--track=")) for a in rest):
        return False
    if any(a in BRANCH_LIST or a.startswith(tuple(f"{x}=" for x in BRANCH_LIST)) for a in rest):
        return True
    names, i = [], 0
    while i < len(rest):
        a = rest[i]
        if a in BRANCH_VALUE:
            i += 1  # the option's value
        elif not a.startswith("-"):
            names.append(a)
        i += 1
    return not names  # `git branch <name>` creates a branch


def split_line(text: str, tool: str) -> list[str]:
    """`SEPARATOR.split(text)` that leaves separators inside quotes alone (reviewer-readonly-mode M8):
    `grep -E "^-|^=="` is one command. Quotes as the shell reads them: Bash escapes with `\\` (not inside single
    quotes), PowerShell with a backtick. Unbalanced quotes: the plain split, which can only cut more. In PowerShell
    braces nest (reviewer-readonly-powershell-cmdlets P2): a separator inside `{ ... }` does not cut the line; an
    unbalanced brace means the plain split as well."""
    bash, parts, buf, quote, i, n, depth = tool != "PowerShell", [], [], None, 0, len(text), 0
    escape = "\\" if bash else "`"
    while i < n:
        c = text[i]
        if quote == "'":
            quote = None if c == "'" else quote
        elif c == escape and i + 1 < n:
            buf.append(text[i:i + 2])
            i += 2
            continue
        elif quote == '"':
            quote = None if c == '"' else quote
        elif c in "'\"":
            quote = c
        elif not bash and c in "{}":
            depth += 1 if c == "{" else -1
            if depth < 0:
                return SEPARATOR.split(text)
        elif depth == 0:
            m = SEPARATOR.match(text, i)
            if m:
                parts += ["".join(buf), m.group(0)]
                buf, i = [], m.end()
                continue
        buf.append(c)
        i += 1
    if quote or depth:
        return SEPARATOR.split(text)
    return parts + ["".join(buf)]


QUOTED = re.compile(r"'[^']*'|\"(?:[^\"\\`]|[\\`].)*\"", re.DOTALL)


def _unquoted(raw: str) -> str:
    """A segment without its quoted text, for the output-redirection check: `grep "=>"` redirects nothing. A `$(...)`
    inside double quotes is denied by the unresolved-word check anyway."""
    return QUOTED.sub(" ", raw)


COPY_NAMES = ("cp", "copy-item", "cpi", "copy")
MKDIR_NAMES = ("mkdir", "md")
CP_NO = ("-l", "--link", "-s", "--symbolic-link")  # a link in the temp dir would let a later write reach the source


def _only_inside(path: str, places: list[str], roots: list[str], cwds: list[str]) -> bool:
    """`path` lies in one of `places` (raw and resolved forms, so a symlink to a reviewed repository does not count)
    and not in a reviewed repository, from every possible cwd."""
    if not path or UNRESOLVED.search(path):
        return False
    target = _native(path)
    for c in cwds:
        forms = {_resolve(target, c), os.path.abspath(os.path.join(c, target))}
        bases = [b for p in places for b in {*_forms(p), _resolve(p, c)}]
        if not all(any(_inside(f, b) for b in bases) for f in forms) or _in_roots(target, roots, c):
            return False
    return True


def _copy_targets(name: str, args: list[str]) -> list[str] | None:
    """The paths a `cp` / `Copy-Item` / `mkdir` writes, or None when they are not known or the command may link."""
    if name in MKDIR_NAMES:
        out, i = [], 0
        while i < len(args):
            a = args[i]
            if a in ("-m", "--mode"):
                i += 1
            elif not a.startswith("-") or a == "-":
                out.append(a)
            i += 1
        return out or None
    if name == "cp":
        plain, target, dashdash, i = [], None, False, 0
        while i < len(args):
            a = args[i]
            if dashdash or not a.startswith("-") or a == "-":
                plain.append(a)
            elif a == "--":
                dashdash = True
            elif a in CP_NO or (not a.startswith("--") and any(ch in a[1:] for ch in "ls")):
                return None
            elif a in ("-t", "--target-directory"):
                if i + 1 >= len(args):
                    return None
                target, i = args[i + 1], i + 1
            elif a.startswith("--target-directory="):
                target = a.split("=", 1)[1]
            elif a.startswith("-t") and not a.startswith("--"):
                target = a[2:]
            elif not a.startswith("--") and "t" in a[1:]:
                return None  # `-rt <dir>`: the target in a cluster, not worth guessing
            elif a == "-S" or a == "--suffix":
                i += 1
            i += 1
        if target is not None:
            return [target]  # sources may come from `xargs`
        return [plain[-1]] if len(plain) >= 2 else None
    # Copy-Item (`cpi`, `copy`): `-Destination` (any abbreviation from `-de`), else the second positional argument
    plain, dest, named_path, i = [], None, False, 0
    while i < len(args):
        a, low = args[i], args[i].lower()
        key, colon, inline = low.partition(":") if low.startswith("-") else ("", "", "")
        if key and "-destination".startswith(key) and len(key) >= 3:
            if colon:
                dest = (tokens(args[i].split(":", 1)[1]) or [""])[0]
            else:
                dest = args[i + 1] if i + 1 < len(args) else None
            i += 0 if colon else 1
        elif key and any(f"-{p}".startswith(key) and len(key) >= 3 for p in ("tosession", "fromsession")):
            return None
        elif key and any(f"-{p}".startswith(key) and len(key) >= 3
                         for p in ("path", "literalpath", "filter", "include", "exclude", "credential")):
            named_path = named_path or key.startswith(("-pa", "-li"))
            i += 0 if colon else 1
        elif not key:
            plain.append(a)
        i += 1
    if dest is None:
        dest = plain[0 if named_path else 1] if len(plain) > (0 if named_path else 1) else None
    return [dest] if dest else None


def _strip(p: str) -> str:
    return p[1:-1] if len(p) >= 2 and p[0] == p[-1] and p[0] in "'\"" else p


def raw_tokens(segment: str) -> list[str] | None:
    """The words of a segment with their quotes, so a quoted `>` is told from a redirection (M8)."""
    try:
        return shlex.split(segment, posix=False)
    except ValueError:
        return None


def _redirections(raw: list[str], expand, keep: bool = False) -> tuple[list[str], list[str]] | None:
    """(command words, output-redirection targets) of one segment (reviewer-redirect-own-places W1), or None when a
    redirection is not understood: one without a target, `>&word`, `<>`, a `>` inside a word. Input redirections and
    heredoc openers read and are dropped; their bodies are already removed by `strip_text`. `keep`: the command words
    as written, with their quotes."""
    words, targets, i = [], [], 0
    while i < len(raw):
        tok = raw[i]
        out = REDIRECT_OUT.match(tok)
        m = out or REDIRECT_IN.match(tok)
        if not m:
            if ">" in _unquoted(tok):
                return None  # `a>b`, `"x">y`: a redirection glued to a word
            words.append(tok if keep else expand(_strip(tok)))
            i += 1
            continue
        rest = m.group(1)
        if not rest:
            if i + 1 >= len(raw):
                return None
            i += 1
            rest = raw[i]
            if REDIRECT_OUT.match(rest) or REDIRECT_IN.match(rest):
                return None
        if rest.startswith("&") or re.search(r"[<>]", _unquoted(rest)):
            return None
        if out:
            targets.append(expand(_strip(rest)))
        i += 1
    return words, targets


def _own_target(path: str, own: list[str], roots: list[str], cwds: list[str], unsure: bool = False) -> bool:
    """A written path lies in the reviewer's own places from every possible cwd (W2: M9's `_only_inside`); a wildcard,
    a quote left by an unbalanced word, or a relative path after a `cd` to an unknown directory does not."""
    if not path or GLOB.search(path) or any(q in path for q in "'\""):
        return False
    if unsure and not os.path.isabs(_native(path)):
        return False
    return _only_inside(path, own, roots, cwds)


OUT_ALIAS_OF = {"pspath": "literalpath", "lp": "literalpath"}


def _out_targets(args: list[str]) -> list[str] | None:
    """The paths an `Out-File` / `Set-Content` / `Add-Content` writes (W3), or None when they are not known: a named
    parameter matched by unambiguous prefix (an unknown one: None), else the first positional argument; one more
    positional argument (the value or the encoding) is accepted. A comma list names several paths."""
    names = OUT_PATH_PARAMS + OUT_VALUE_PARAMS + OUT_SWITCHES
    paths: list[str] = []
    plain: list[list[str]] = []
    named, i = False, 0

    def values(i: int, first: str) -> tuple[int, list[str]]:
        got = [first]
        while got[-1].endswith(",") and i + 1 < len(args):  # `-Path a, b`
            i += 1
            got.append(args[i])
        return i, [_strip(x.strip()) for v in got for x in v.split(",") if x.strip()]

    while i < len(args):
        a = args[i]
        if a.startswith("-") and len(a) > 1:
            key, colon, inline = a[1:].partition(":")
            low = key.lower()
            hits = {OUT_ALIAS_OF.get(n, n) for n in names if n == low} or \
                {OUT_ALIAS_OF.get(n, n) for n in names if n.startswith(low)}
            if len(hits) != 1:
                return None  # unknown or ambiguous: fail closed
            hit = hits.pop()
            if hit in OUT_SWITCHES:
                i += 1
                continue
            if colon:
                value = inline
            elif i + 1 < len(args):
                i += 1
                value = args[i]
            else:
                return None
            i, vals = values(i, value)
            if hit in OUT_PATH_PARAMS:
                if named:
                    return None
                named, paths = True, vals
        else:
            i, vals = values(i, a)
            plain.append(vals)
        i += 1
    if not named:
        if not plain:
            return None
        paths = plain.pop(0)
    if len(plain) > 1:
        return None
    return paths or None


def _match_brace(s: str, i: int) -> int:
    """The index of the `}` that closes the `{` at `s[i]` (quotes as PowerShell reads them), or -1."""
    depth, quote, j = 0, None, i
    while j < len(s):
        c = s[j]
        if quote == "'":
            quote = None if c == "'" else quote
        elif c == "`":
            j += 2
            continue
        elif quote == '"':
            quote = None if c == '"' else quote
        elif c in "'\"":
            quote = c
        elif c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return j
        j += 1
    return -1


def _ps_hashtable(inner: str) -> list[str] | None:
    """The script blocks of a hashtable literal `@{ n = 'x'; e = { ... } }` (P3), or None when it holds anything but
    literal keys, literal values and script blocks."""
    blocks: list[str] = []
    parts = split_line(inner, "PowerShell")
    for k in range(0, len(parts), 2):
        if k + 1 < len(parts) and parts[k + 1] not in (";", "\n", "\r"):
            return None
        if not parts[k].strip():
            continue
        m = HASH_ENTRY.match(parts[k])
        if not m:
            return None
        value = m.group(2)
        if value.startswith("{") and _match_brace(value, 0) == len(value) - 1:
            blocks.append(value[1:-1])
        elif not (PS_NUMBER.match(value) or re.fullmatch(r"'[^']*'|\"[^\"$`]*\"|[A-Za-z_][\w.-]*", value)
                  or value.lower() in ("$true", "$false", "$null")):
            return None
    return blocks


def _ps_blocks(segment: str) -> tuple[str, list[str]] | None:
    """A PowerShell segment with every unquoted script block `{ ... }` cut out (left as `{}`), and the blocks; the
    blocks of a hashtable literal `@{ ... }` likewise (reviewer-readonly-powershell-cmdlets P3). `${name}` is a
    variable. None when a brace is unbalanced or a hashtable is not understood."""
    out: list[str] = []
    blocks: list[str] = []
    quote, i, n = None, 0, len(segment)
    while i < n:
        c = segment[i]
        if quote == "'":
            quote = None if c == "'" else quote
        elif c == "`" and i + 1 < n:
            out.append(segment[i:i + 2])
            i += 2
            continue
        elif quote == '"':
            quote = None if c == '"' else quote
        elif c in "'\"":
            quote = c
        elif c == "{":
            j = _match_brace(segment, i)
            if j < 0:
                return None
            inner = segment[i + 1:j]
            if i and segment[i - 1] == "$":
                out.append(segment[i:j + 1])
            elif i and segment[i - 1] == "@":
                found = _ps_hashtable(inner)
                if found is None:
                    return None
                blocks += found
                out.append("{}")
            else:
                blocks.append(inner)
                out.append(" {} ")
            i = j + 1
            continue
        elif c == "}":
            return None
        out.append(c)
        i += 1
    return "".join(out), blocks


def _ps_operand(w: str, after_compare: bool) -> bool:
    return bool(PS_VAR.match(w) or re.fullmatch(r"'[^']*'|\"[^\"]*\"", w) or PS_NUMBER.match(w)
                or (after_compare and PS_BAREWORD.match(w)))


def _ps_value(words: list[str]) -> bool:
    """The words (as written, with quotes) form a PowerShell value expression that only reads (P4): operands (a
    variable with `.Member` / `[index]` parts, a quoted string, a number, a bareword after a comparison) joined by
    comparison / logical operators or `,`. A call `(`, a type literal, `::`, `&`, an assignment: not a value."""
    split: list[str] = []
    for w in words:
        split += [p for p in re.split(r"(,)", w) if p] if w[:1] not in "'\"" else [w]
    expect, prev = True, ""
    for w in split:
        low = w.lower()
        if expect:
            if low in PS_UNARY:
                prev = low
                continue
            w = w.lstrip("!") if len(w) > 1 else w
            if not _ps_operand(w, prev in PS_COMPARE):
                return False
            expect = False
        elif low in PS_COMPARE or low in PS_LOGIC:
            expect = True
        else:
            return False
        prev = low
    return bool(split) and not expect


def _segment_readonly(argv: list[str], cwds: list[str], roots: list[str], allow: list[list[str]] | None = None,
                      own: list[str] | None = None, ps: bool = False, unsure: bool = False) -> bool:
    """One command of a shell line only reads (the read-only allowlist of design R9), or, in checks mode, starts with
    an allow entry of the reviewer (reviewer-readonly-mode M3), or copies / makes directories only in the reviewer's
    own places (M9), or writes with `Out-File` / `Set-Content` / `Add-Content` only there (reviewer-redirect-own-places
    W3). `argv` holds the command words without redirections (W1)."""
    while argv and ASSIGN_SH.match(argv[0]):  # `X=1 cmd ...`: the assignment itself writes nothing
        argv = argv[1:]
    if not argv:
        return True
    if allow and allowed_by(argv, allow):
        return True
    name = os.path.basename(argv[0]).lower()
    args = argv[1:]
    if own and name.removesuffix(".exe") in COPY_NAMES + MKDIR_NAMES:
        targets = _copy_targets(name.removesuffix(".exe"), args)
        return bool(targets) and all(_only_inside(t, own, roots, cwds) for t in targets)
    if own and (name in OUT_NAMES or (ps and name in OUT_ALIASES)):
        targets = _out_targets(args)
        return bool(targets) and all(_own_target(t, own, roots, cwds, unsure) for t in targets)
    if name in ("git", "git.exe"):
        i = 0
        while i < len(args) and args[i].startswith("-") and args[i] not in ("--version", "--help"):
            i += 2 if args[i] in ("-C", "-c", "--git-dir", "--work-tree") else 1
        if i >= len(args):
            return True
        sub, rest = args[i], args[i + 1:]
        if sub not in RO_GIT:
            return False
        if sub == "branch":
            return _branch_readonly(rest)
        if sub == "tag":
            return not rest or any(a in ("-l", "--list", "-n") or a.startswith("-n") for a in rest)
        if sub == "config":
            return any(a in ("--get", "--get-all", "--list", "-l", "--get-regexp") for a in rest)
        if sub == "clone":
            plain = [a for a in rest if not a.startswith("-")]
            return len(plain) >= 2 and not any(_in_roots(_native(plain[-1]), roots, c) for c in cwds)
        return True
    if name == "find":
        return not any(a in ("-delete", "-exec", "-execdir", "-ok", "-okdir", "-fprint", "-fprintf", "-fls")
                       for a in args)
    if name == "sed":
        return not any(a.startswith("-i") or a.startswith("--in-place") for a in args)
    if name == "xargs":
        return len(args) > 0 and _segment_readonly(args, cwds, roots, allow, own, ps, unsure)
    return name in RO_READERS or name.removesuffix(".exe") in RO_READERS or (ps and name in PS_READERS)


def _cd_target(argv: list[str]) -> tuple[bool, str | None]:
    """(is a change of directory, its target or None when unknown: no argument, `-`, a variable)."""
    name = os.path.basename(argv[0]).lower() if argv else ""
    if name not in CD_NAMES:
        return False, None
    args, i, target = argv[1:], 0, None
    while i < len(args):
        a, low = args[i], args[i].lower()
        if low in ("-path", "-literalpath", "-lp", "-psp", "-pspath") and i + 1 < len(args):
            target = args[i + 1]
            break
        if not a.startswith("-") or a == "-":
            target = a
            break
        i += 1
    if not target or target == "-" or UNRESOLVED.search(target):
        return True, None
    return True, _native(target)


def readonly_rule(tool: str, tool_input: dict, cwd: str, env: dict) -> tuple[str, str] | None:
    """Deny a write into a reviewed repository. A shell line is read segment by segment: a leading `cd` / `pushd` /
    `Set-Location` sets the directory of the segments after it (only to a directory that exists, or when they run
    only after it succeeded: otherwise both directories count), a plain assignment of a literal (`$r = "..."`,
    `r=...`) is read-only and names its value in later `$r`; a pipeline that works in or names a reviewed repository
    must consist of read-only commands whose output redirections all write into the reviewer's own places
    (reviewer-redirect-own-places W4); the `checks` allow list is matched against the command words without the
    redirections (W6). In PowerShell a pipeline assignment `$x = <pipeline>` judges the pipeline and forgets `$x`, a
    value statement reads, and every script block is judged with the same procedure (reviewer-readonly-powershell-
    cmdlets P3-P5); a segment after the call operator `&` is never a value."""
    roots = readonly_roots(env)
    if not roots:
        return None
    entries = readonly_setting(env)
    allow = [w for w in (tokens(e) for e in entries) if w]
    reason = readonly_reason(env.get("HARNESS_TEMP"), entries)
    own = [x for x in (env.get("HARNESS_REPO"), env.get("HARNESS_TEMP")) if x]
    if tool in EDIT_TOOLS:
        path = tool_input.get("file_path") or tool_input.get("notebook_path")
        if not isinstance(path, str) or not path.strip():
            return None
        return None if _in_roots(path, own, cwd) else ("deny", reason)
    command = tool_input.get("command")
    if not isinstance(command, str) or not command.strip():
        return None
    text = QUIET.sub(" ", strip_text(command))  # `2>&1`, `>/dev/null` write nothing
    line_names = _names_root(text, roots)
    fold = tool == "PowerShell"
    variables: dict[str, str] = {}

    def expand(arg: str, scope: dict[str, str] | None = None) -> str:
        names = variables if scope is None else scope

        def sub(m: re.Match) -> str:
            key = m.group(1) or m.group(2)
            return names.get(key.lower() if fold else key, m.group(0))
        return VAR_USE.sub(sub, arg)

    def prepare(raw: str, scope: dict[str, str]):
        """(command words, (words, targets), words as written, script blocks) of one segment; the words are None when
        the segment is not understood. A literal assignment names its value in `scope`; a PowerShell assignment of a
        pipeline (P5) forgets the variable and leaves the pipeline as the segment."""
        assign = ASSIGN_PS.match(raw)
        argv = tokens(raw)
        if assign:
            scope[assign.group(1).lower()] = tokens(assign.group(2))[0] if assign.group(2) else ""
            return [], ([], []), [], []
        if argv and ASSIGN_SH.match(raw) and len(argv) == 1:
            name, _, value = argv[0].partition("=")
            scope[name.lower() if fold else name] = (tokens(value) or [""])[0]
            return [], ([], []), [], []
        blocks: list[str] = []
        if fold:
            body, pipe = raw, ASSIGN_PIPE.match(raw)
            if pipe:
                scope.pop(pipe.group(1).strip("{}").lower(), None)
                body = pipe.group(2).strip()
                if not body:
                    return None, None, None, []
            got = _ps_blocks(body)
            if got is None:
                return None, None, None, []
            body, blocks = got
            argv = tokens(body)
        else:
            body = raw
        if argv is None:
            return None, None, None, blocks
        argv = [expand(a, scope) for a in argv]
        found = raw_tokens(body)
        if not argv or found is None:
            return argv, ([], []) if not argv else None, [], blocks
        parsed = _redirections(found, lambda a: expand(a, scope))
        written = _redirections(found, str, keep=True)
        return argv, parsed, written[0] if written else None, blocks

    def judge(raw: str, argv, parsed, written, blocks: list[str], where: list[str], unsure: bool, call: bool,
              depth: int) -> bool:
        """One segment of a touched pipeline only reads, and so does every script block in it (P3)."""
        if argv is None or parsed is None or written is None or subst.search(raw):
            return False
        if fold and any("(" in _unquoted(w) for w in written):  # a grouping `( ... )` runs what is inside it
            return False
        words, targets = parsed
        if not all(_own_target(t, own, roots, where, unsure) for t in targets):  # W2
            return False
        if words:
            name = os.path.basename(words[0]).lower().removesuffix(".exe")
            if name in TEE_NAMES or (depth and name in CD_NAMES + POP_NAMES):
                return False
            if not (fold and not call and _ps_value(written)) and \
                    not _segment_readonly(words, where, roots, allow, own, fold, unsure):
                return False
        return all(block_ok(b, where, unsure, depth + 1) for b in blocks)

    def block_ok(text: str, where: list[str], unsure: bool, depth: int) -> bool:
        """A script block is judged like a line of its own: every segment must read (P3)."""
        if depth > 16:
            return False
        scope, call = dict(variables), False
        parts = split_line(text, "PowerShell")
        for k in range(0, len(parts), 2):
            raw = parts[k].strip()
            if raw and not judge(raw, *prepare(raw, scope), where, unsure, call, depth):
                return False
            call = k + 1 < len(parts) and parts[k + 1] == "&"
        return True

    def inner_words(blocks: list[str]) -> list[str]:
        out: list[str] = []
        for b in blocks:
            found = tokens(b.replace("{", " ").replace("}", " "))
            out += [expand(w) for w in found] if found is not None else ["$?"]
        return out

    subst = SUBST_PS if fold else SUBST_SH  # a substitution runs a command of its own (M10)
    parts = split_line(text, tool)
    cwds, unknown, stack, call = [cwd], False, [], False
    pipelines: list[list[tuple]] = [[]]
    for k in range(0, len(parts), 2):
        raw = parts[k].strip()
        sep = parts[k + 1] if k + 1 < len(parts) else ""
        if raw:
            argv, parsed, written, blocks = prepare(raw, variables)
            inner = inner_words(blocks)
            hidden = argv is None or (any(UNRESOLVED.search(a) for a in argv + inner) and line_names)
            touched = (hidden or (unknown and line_names) or _names_root(raw, roots)
                       or any(_in_roots(c, roots, c) for c in cwds)
                       or any(_in_roots(_native(a), roots, c) for a in argv + inner for c in cwds
                              if a and not a.startswith("-") and ("/" in a or "\\" in a or a.startswith(".")
                                                                 or a.startswith("~")))
                       # a redirect target in a reviewed repository, also glued to its `>` (W5)
                       or (parsed is not None and any(_in_roots(_native(t), roots, c) for t in parsed[1] for c in cwds
                                                      if t)))
            pipelines[-1].append((raw, argv, touched, list(cwds), parsed, unknown, written, blocks, call))
            if any(os.path.basename(w).lower() in CD_NAMES + POP_NAMES for w in inner):
                unknown = True  # a block that changes the directory: the rest of the line runs somewhere unknown
            is_cd, target = _cd_target(argv or [])
            name = os.path.basename(argv[0]).lower() if argv else ""
            if is_cd:
                if name in ("pushd", "push-location"):
                    stack.append((list(cwds), unknown))
                if target is None:
                    unknown = True
                else:
                    new = [_resolve(target, c) for c in cwds]
                    sure = sep not in ("|", "||", "&") and all(os.path.isdir(n) for n in new)
                    cwds = list(dict.fromkeys(new if sure else cwds + new))
            elif name in POP_NAMES:
                if stack:
                    back, was_unknown = stack.pop()
                    cwds, unknown = list(dict.fromkeys(back + (cwds if sep in ("|", "&") else []))), was_unknown
                else:
                    unknown = True
        call = fold and sep == "&"  # PowerShell `& <command>`: the call operator, never a value
        if sep != "|":
            pipelines.append([])
    for pipeline in pipelines:
        if not any(entry[2] for entry in pipeline):
            continue
        for raw, argv, _, where, parsed, unsure, written, blocks, called in pipeline:
            if not judge(raw, argv, parsed, written, blocks, where, unsure, called, 0):
                return "deny", reason
    return None


# ---- the decision

def shell_rule(command: str, cwd: str, env: dict, table_fn=None, root: int | None = None) -> tuple[str, str] | None:
    if simple(command):
        argv = tokens(command.strip())
        if not argv:
            return None
        for rule, reason in ((lambda a: discard_rule(a, cwd, env), DISCARD_REASON),
                             (lambda a: stop_rule(a, table_fn, root), STOP_REASON)):
            verdict = rule(argv)
            if verdict:
                return verdict, reason
        return None
    for segment in SEGMENT_SPLIT.split(command):  # a compound command: deny rules only, never an allow
        argv = tokens(segment.strip())
        if not argv:
            continue
        if discard_rule(argv, cwd, env) == "deny":
            return "deny", DISCARD_REASON
        found = stop_targets(argv)
        if found is not None:
            ids, other = found
            if other or not ids or not all(x.isdigit() for x in ids):
                return "deny", STOP_REASON
    return None


def decide(data: dict, env: dict, table_fn=None, root: int | None = None) -> tuple[str, str, str] | None:
    """(decision, reason, rule) or None when the permission mode should decide as before."""
    tool = data.get("tool_name")
    tool_input = data.get("tool_input") if isinstance(data.get("tool_input"), dict) else {}
    cwd = data.get("cwd") or os.getcwd()
    if tool not in SHELLS + EDIT_TOOLS:
        return None
    found = readonly_rule(tool, tool_input, cwd, env)  # reviewer sessions only (reviewer-team-kind R9)
    if found:
        return found[0], found[1], "readonly"
    if tool == "NotebookEdit":
        return None
    found = temp_rule(tool, tool_input, cwd, env)
    if found:
        return found[0], found[1], "temp"
    if tool in SHELLS and isinstance(tool_input.get("command"), str):
        found = shell_rule(tool_input["command"], cwd, env, table_fn, root)
        if found:
            return found[0], found[1], "discard" if found[1] == DISCARD_REASON else "stop"
    return None


def main() -> None:
    data = hc.read_input()
    e = hc.env()
    try:
        found = decide(data, dict(os.environ))
    except Exception as exc:  # a guard failure must never block a tool call: the permission mode decides
        sys.stderr.write(f"guard: {exc}\n")
        return
    if not found:
        return
    decision, reason, rule = found
    tool_input = data.get("tool_input") if isinstance(data.get("tool_input"), dict) else {}
    ids = {"tool_use_id": data["tool_use_id"]} if data.get("tool_use_id") else {}  # matched to denials (D2)
    hc.write_marker(e, "guard", decision=decision, rule=rule, tool=data.get("tool_name"), **ids,
                    input=str(tool_input.get("command") or tool_input.get("file_path")
                                                       or tool_input.get("notebook_path") or "")[:200], reason=reason)
    hc.emit(hc.pre_tool_decision(decision, reason))


if __name__ == "__main__":
    main()
