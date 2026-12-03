"""Fake `ho`: answers from a JSON file named by FAKE_HO_DATA.

Read keys: "inbox:<team>", "show:<id>", "list:<team>". A value {"exit": N, "error": {...}} fails with code N;
a top-level key named after a write command (e.g. "new") with such a value makes that command fail.
Write commands change the file: `new` adds "show:<id>", a recipient inbox item and a "list:<team>" item;
`respond` / `decline` add the recipient's event and, with auto-close, a sender `close` event (set
"no_auto_close_on_decline": true to keep a declined handover open); `close` closes; `comment` adds the acting
team's `comment` event and changes nothing else (on a closed handover it fails with exit 3, code `archived`, as
`ho` does); `sync` does nothing.
`teams` lists the teams of hub.json in HO_HUB.
Timing keys (harness-survive-sleep): "_delay": {cmd: seconds} waits before answering; "_hang_once": [cmd] makes the
next such call hang (60 s) and "_die_once": [cmd] makes it exit 1 with no output; either is used up by that call.
`--version` (ho-contract-check D5) answers from "_version": absent -> version 0.2.0, contract 1, features ["hub-lock"]
(the hub lock, parallel-sessions D6; give a "_version" without "features" for an ho without it); {"exit": N} -> exit N
with nothing on stdout (an ho too old for the flag); another dict -> printed as the JSON answer; a string -> printed
as is (not JSON).
`list --to <team>` (owner cockpit) answers "list:to:<team>" when present, else every "show:*" entry whose `to` has
the team, with `my_state` from its `recipients` (default "pending"); without `--status all` closed ones are left out.
`list` without `--to` / `--from` (cockpit history) answers "list:all" when present, else every "show:*" entry.
`ack` / `done` are writes like `respond`; `return --to <team>` (reviewer-team-kind) sets the target's state
`returned`, puts the item back in its `action_required` and drops it from the sender's `to_review`. `new` records
`recipients` ({to: "pending"}). A handover with `recipients` (cockpit tests) also gets the acting team's new state,
status "resolved" when every recipient has finished, and new `allowed_actions`.
Every call (and a stdin body) is appended to FAKE_HO_DATA + ".calls"."""
import datetime as dt
import json
import os
import sys
import time

args = [a for a in sys.argv[1:] if a != "--json"]
path = os.environ["FAKE_HO_DATA"]
team = os.environ.get("HO_TEAM")
stdin = sys.stdin.buffer.read().decode("utf-8") if "--body" in args and args[args.index("--body") + 1] == "-" else None
call = {"args": args, "team": team, "hub": os.environ.get("HO_HUB")}
if stdin is not None:
    call["stdin"] = stdin
# Parallel fakes (the cockpit runs `show` in threads) append under a lock: on Windows an append is a seek and a
# write, and two processes could overwrite each other's line.
with open(path + ".calls-lock", "a+b") as lock:
    if os.name == "nt":
        import msvcrt
        lock.seek(0)
        while True:
            try:
                msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
                break
            except OSError:
                pass
    else:
        import fcntl
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
    with open(path + ".calls", "a", encoding="utf-8") as fh:
        fh.write(json.dumps(call) + "\n")
    if os.name == "nt":
        lock.seek(0)
        msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
with open(path, encoding="utf-8") as fh:
    data = json.load(fh)

if args and args[0] == "--version":
    answer = data.get("_version", {"schema_version": 1, "version": "0.2.0", "contract": 1,
                                       "features": ["hub-lock"]})
    if isinstance(answer, dict) and "exit" in answer:
        sys.exit(answer["exit"])
    print(answer if isinstance(answer, str) else json.dumps(answer))
    sys.exit(0)


def use_once(key):
    if args[0] not in data.get(key, []):
        return False
    data[key].remove(args[0])
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh)
    return True


if use_once("_hang_once"):
    time.sleep(60)
if use_once("_die_once"):
    sys.exit(1)
time.sleep(data.get("_delay", {}).get(args[0], 0))


def now():
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def opt(name, many=False):
    found = [args[i + 1] for i, a in enumerate(args) if a == name and i + 1 < len(args)]
    return found if many else (found[0] if found else None)


def fail(value):
    print(json.dumps({"schema_version": 1, "error": value["error"]}))
    sys.exit(value["exit"])


def save_and_print(value):
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh)
    print(json.dumps({"schema_version": 1, **value}))
    sys.exit(0)


def summary(h):
    return {k: v for k, v in h.items() if k not in ("body", "events")}


cmd = args[0]
if isinstance(data.get(cmd), dict) and "exit" in data[cmd]:
    fail(data[cmd])
if cmd == "new":
    n = data.get("_next", 1)
    data["_next"] = n + 1
    hid, at = f"HO-FAKE-{n:04d}", now()
    to = opt("--to")
    h = {"id": hid, "title": opt("--title"), "from": team, "to": [to], "expects": opt("--expects"),
         "status": "open", "tags": opt("--tag", True), "refs": opt("--ref", True),
         "auto_close": "--auto-close" in args, "created": at, "last_activity": at, "recipients": {to: "pending"},
         "body": stdin if stdin is not None else (opt("-m") or ""), "events": []}
    data[f"show:{hid}"] = h
    inbox = data.setdefault(f"inbox:{to}", {"action_required": [], "to_review": []})
    inbox.setdefault("action_required", []).append({**summary(h), "my_state": "pending"})
    data.setdefault(f"list:{team}", {"items": []})["items"].append(summary(h))
    save_and_print(summary(h))
if cmd == "comment":  # an event of the acting team; no state or inbox changes
    key = f"show:{args[1]}"
    if key not in data:
        fail({"exit": 2, "error": {"code": "handover_not_found", "message": "not found"}})
    h, at = data[key], now()
    if h.get("status") == "closed":  # ho archives a closed handover; it takes no further action (early-close A2)
        fail({"exit": 3, "error": {"code": "archived", "message": f"{args[1]} is closed and archived; it accepts "
                                   "no further actions."}})
    h["events"].append({"at": at, "team": team, "action": "comment", "body": (opt("-m") or stdin or "") + "\n"})
    h["last_activity"] = at
    save_and_print(summary(h))
if cmd == "return":  # reviewer-team-kind task 2.3: the sender returns a recipient's part
    key, target = f"show:{args[1]}", opt("--to")
    if key not in data:
        fail({"exit": 2, "error": {"code": "handover_not_found", "message": "not found"}})
    h, at = data[key], now()
    h["events"].append({"at": at, "team": team, "action": "return", "target": target,
                        "body": (opt("-m") or stdin or "") + "\n"})
    h["status"], h["last_activity"] = "open", at
    h.setdefault("recipients", {})[target] = "returned"
    inbox = data.setdefault(f"inbox:{target}", {"action_required": [], "to_review": []})
    inbox["action_required"] = [i for i in inbox.get("action_required", []) if i["id"] != h["id"]] + [
        {**summary(h), "my_state": "returned"}]
    sender_inbox = data.get(f"inbox:{h.get('from')}", {})
    sender_inbox["to_review"] = [i for i in sender_inbox.get("to_review", []) if i["id"] != h["id"]]
    for item in data.get(f"list:{h.get('from')}", {}).get("items", []):
        if item["id"] == h["id"]:
            item.update(summary(h))
    save_and_print(summary(h))
FINAL = {"respond": "answered", "decline": "declined", "done": "done"}
if cmd in ("respond", "decline", "close", "ack", "done"):
    key = f"show:{args[1]}"
    if key not in data:
        fail({"exit": 2, "error": {"code": "handover_not_found", "message": "not found"}})
    h, at = data[key], now()
    h["events"].append({"at": at, "team": team, "action": cmd, "body": (opt("-m") or stdin or "") + "\n"})
    if cmd == "close" or (h.get("auto_close") and not (cmd == "decline" and data.get("no_auto_close_on_decline"))):
        if cmd != "close":
            h["events"].append({"at": at, "team": h["from"], "action": "close",
                                "body": "Auto-closed: all recipients are satisfied.\n"})
        h["status"] = "closed"
    h["last_activity"] = at
    if isinstance(h.get("recipients"), dict) and cmd != "close" and team in h["recipients"]:
        state = FINAL.get(cmd) or "acknowledged"
        h["recipients"][team] = state
        final = set(FINAL.values()) | ({"acknowledged"} if h.get("expects") == "ack" else set())
        if h["status"] != "closed" and all(v in final for v in h["recipients"].values()):
            h["status"] = "resolved"
        h["allowed_actions"] = (["comment", "seen"] if state in final else
                                [{"done": "done", "response": "respond"}[h["expects"]], "decline", "comment", "seen"])
    for t in h.get("to", []):
        inbox = data.get(f"inbox:{t}", {})
        inbox["action_required"] = [i for i in inbox.get("action_required", []) if i["id"] != h["id"]]
    for item in data.get(f"list:{h['from']}", {}).get("items", []):
        if item["id"] == h["id"]:
            item.update(summary(h))
    save_and_print(summary(h))
if cmd == "sync":
    save_and_print({"committed": True, "pushed": False, "actions": []})
if cmd == "teams":
    with open(os.path.join(os.environ["HO_HUB"], "hub.json"), encoding="utf-8") as fh:
        save_and_print({"teams": json.load(fh)["teams"]})
if cmd == "inbox":
    key = f"inbox:{team}"
    default = {"team": team, "action_required": [], "to_review": [], "updates": []}
elif cmd == "show":
    key, default = f"show:{args[1]}", {"exit": 2, "error": {"code": "handover_not_found", "message": "not found"}}
elif cmd == "list" and "--to" in args:
    to = opt("--to")
    key = f"list:to:{to}"
    if key not in data:
        items = []
        for k, h in data.items():
            if k.startswith("show:") and isinstance(h, dict) and to in (h.get("to") or []):
                if opt("--status") != "all" and h.get("status") == "closed":
                    continue
                items.append({**summary(h), "my_state": (h.get("recipients") or {}).get(to, "pending")})
        data[key] = {"items": items}
    default = {"items": []}
elif cmd == "list" and "--from" in args:
    key, default = f"list:{args[args.index('--from') + 1]}", {"items": []}
elif cmd == "list":
    key = "list:all"
    if key not in data:
        data[key] = {"items": [summary(h) for k, h in data.items() if k.startswith("show:") and isinstance(h, dict)
                               and (opt("--status") == "all" or h.get("status") != "closed")]}
    default = {"items": []}
else:
    key, default = cmd, {"exit": 1, "error": {"code": "usage", "message": f"fake ho: {cmd} unsupported"}}
value = data.get(key, default)
if "exit" in value:
    fail(value)
print(json.dumps({"schema_version": 1, **value}))
