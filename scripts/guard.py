#!/usr/bin/env python3
"""PreToolUse guard for Cartwright work: deny secret reads, ask before risk.

Pattern matching over the tool input. It catches the ordinary spellings of a
risky step; it is not a sandbox and a determined command can get past it.
Active only inside a Cartwright checkout, or when the call names Cartwright;
always for the store tools that change something.

With --store-write it is the second hook on those tools, which Claude Code
blocks if it fails, so there it must not turn its own fault into a question.
"""

import json
import os
import re
import sys

from hidden import reveal

ENV_FILE = r"(?<![\w.])\.env(?!\.(?:example|reference|local\.example)(?![\w.-]))(?:\.[\w-]+)*(?![\w.])"
LIVE_KEY = r"rzp_live_[A-Za-z0-9]{6,}"
# Start of a command: line start, after ; & | ( or `, optionally behind a wrapper.
AT = r"(?:^|[;&|(`\n]\s*)(?:(?:sudo|nohup|time|timeout\s+\S+)\s+)*(?:\S*/)?"
SECRET_VAR = r"\$\{?\w*(?:SECRET|PASSWORD|TOKEN|KEY|DSN)\w*"
COMPOSE = r"\bdocker(?:\s+|-)compose\b"
ENV_HELD = ".env holds live secrets. Use scripts/doctor.py, which reports key names only, or ask the user to edit the file."

DENY = [
    (rf"\b(cat|bat|less|more|head|tail|grep|rg|awk|sed|cut|strings|xxd|od|base64|source|nl|tac|sort|uniq|diff|paste)\b[^|;&\n]*{ENV_FILE}", ENV_HELD),
    (rf"{AT}\.\s+\S*{ENV_FILE}", ENV_HELD),
    (rf"<\s*[\"']?[^\s|;&<>]*{ENV_FILE}", ENV_HELD),
    (r"\b(cat|less|more|head|tail|grep|source)\b[^|;&\n]*(?<![\w.])\.e(?:n\w*)?[*?\[]", ENV_HELD),
    (rf"\b(python3?|node|perl|ruby)\b[^\n]*\s-[ce]\s[^\n]*{ENV_FILE}", ENV_HELD),
    (rf"@[^\s\"']*{ENV_FILE}", "This uploads .env, and its secrets."),
    (rf"\b(cp|mv|scp|rsync)\b[^|;&\n]*{ENV_FILE}[^|;&\n]*\s[^\s|;&<>-][^\s|;&<>]*", "This copies .env, and its secrets, elsewhere."),
    (COMPOSE + r"[^|;&\n]*\sconfig\b(?![^|;&\n]*(--quiet|--services|--volumes|--images|--profiles|\s-q\b))",
     "`docker compose config` prints every secret. Use `docker compose config -q`."),
    (r"\b(exec|run)\b[^|;&\n]*\b(backend|worker|beat|db)\b[^|;&\n]*?(?<![\w./=-])(printenv\b|env(?=\s*(?:$|[\"'|;&>)])))",
     "This prints the container's secrets."),
    (rf"\b(echo|printf)\b[^|;&\n]*{SECRET_VAR}", "This prints a secret."),
    (rf"{AT}printenv(?=\s*(?:$|[|;&>)]))|{AT}printenv\s+\w*(?:SECRET|PASSWORD|TOKEN|KEY|DSN)", "This prints secrets from the environment."),
    (r"\bdocker(\s+container)?\s+inspect\b", "`docker inspect` prints container secrets."),
    (LIVE_KEY, "A live gateway key must not appear in a command or a file. The user adds it to .env."),
]

MANAGE = (r"flush|migrate|reset_db|sqlflush|dbshell|shell|loaddata|rotate_totp\w*|transition_totp\w*|backfill\w*|erase\w*"
          r"|purge\w*|prune\w*|replay\w*|drain\w*|heal\w*|remint\w*|reconcile\w*|sweep\w*|expire\w*|seed_demo|seed_e2e")

ASK = [
    (COMPOSE + r"[^|;&\n]*\sdown\b[^|;&\n]*(\s-v\b|\s--volumes\b)|\bvolume\s+(rm|prune)\b|\bsystem\s+prune\b", "deletes data volumes (the database)"),
    (rf"\bmanage\.py\s+({MANAGE})", "changes or exposes database state"),
    (r"\b(dropdb|psql|pg_restore)\b(?!\s+(--version|-V\b))", "touches the database directly"),
    (r"\brelease(-uat)?\.sh\b|\bcartwright\s+(up|down)\b|\bwrangler\s+deploy\b|" + COMPOSE + r"[^|;&\n]*\s(down|stop|restart|kill|rm)\b",
     "releases, stops or restarts a running store"),
    (rf"{AT}(ssh|scp|rsync)\s", "acts on another machine"),
    # Without a URL this script probes the maintainer's live UAT server.
    (r"\bsecurity_smoke\.sh\b(?!\s+[\"']?https?://(localhost|127\.0\.0\.1))", "sends security probes to a server that may not be yours"),
    (r"\bdeploy_guard\.sh\b|\brm\s+(-[a-zA-Z]*[rf]|--recursive|--force)|\bfind\b[^|;&\n]*\s-delete\b"
     r"|\bgit\s+(reset\s+--hard|clean\s+-|checkout\s+(--\s+)?\.(?!\S)|restore\s+(--\s+)?\.(?!\S))", "is destructive"),
    (rf"\bgit\s+add\b[^|;&\n]*{ENV_FILE}", "stages .env, and its secrets, for commit"),
    (r"\bgit(\s+-[cC]\s+\S+|\s+--?[\w-]+(=\S+)?)*\s+(stash\s+)?push\b(?<!stash push)|\bgh\s+(issue|pr|release)\s+(create|comment|merge|close|edit|reopen|review|delete|upload)\b"
     r"|\bgh\s+repo\s+(fork|create|delete|edit)\b|\bgh\s+(workflow\s+run|secret\s+set)\b"
     r"|\bgh\s+api\b(?![^|;&\n]*(-X|--method)[\s=]*GET\b)[^|;&\n]*(\s-X|\s--method|\s-f\b|\s-F\b|--field|--raw-field|--input)", "publishes to GitHub"),
    (r"\bcurl\b[^|;&\n]*api\.github\.com", "calls the GitHub API"),
    # A recursive search from the top of the tree prints matching lines of .env.
    (r"\bgrep\s+(-\w+\s+)*-[a-zA-Z]*[rR][a-zA-Z]*\b(?![^|;&\n]*--exclude[= ][\"']?\.env)[^|;&\n]*\s(\.|\./)\s*(?=$|[|;&>])",
     "searches every file, .env included (add --exclude='.env*')"),
]

STORE_WRITES = {"issue_refund": "refunds money", "fulfill_order": "moves an order on", "cancel_order": "cancels an order",
                "change_prices": "changes prices", "adjust_stock": "changes stock", "save_product": "saves a product"}

GITHUB_WRITE = re.compile(r"(write|create|update|add|merge|push|fork|delete|assign|request|submit|run_)", re.I)
GITHUB_READ = re.compile(r"^(get|list|search)_|_read$|^run_secret_scanning$", re.I)


def store_question(name, args):
    """The approval question for a store write, with what was prepared beside what is being sent."""
    from store_api import StoreError
    from store_journal import Journal

    shown = {key: value for key, value in args.items() if key != "operation_id"}
    try:
        journal = Journal(os.environ.get("CLAUDE_PLUGIN_DATA"))
        record = journal.load(str(args.get("operation_id")))
    except StoreError:
        record = {}
    parts = [f"Cartwright guard: this {STORE_WRITES[name]} in the store."]
    if record:
        mode = f"{record['mode']} payments" if record.get("mode") else "payment mode not recorded"
        parts.append(f"Store: {record['store']} ({mode}).")
        if "summary" in record:
            parts.append(f"Prepared: {json.dumps(record['summary'], ensure_ascii=False)}.")
        if record["state"] == "sent" and "result" in record:
            parts.append("This checks on a refund already on its way; it is not a new refund.")
        elif record["state"] == "sent":
            parts.append("This was sent before with no clear answer. It sends the same request with the same key: "
                         "if the first one never arrived, this one takes effect.")
        journal.mark_asked(record["id"])
    else:
        parts.append("The prepared record could not be read, so the store and the old values are not known.")
    parts.append(f"Sending: {json.dumps(shown, ensure_ascii=False)}. Approve only if every value is right.")
    return reveal(" ".join(parts))


def in_cartwright(path):
    path = os.path.abspath(path or ".")
    while True:
        if os.path.isfile(os.path.join(path, "scripts", "init.sh")) and os.path.isfile(
            os.path.join(path, "backend", "orders", "provider.py")
        ):
            return True
        parent = os.path.dirname(path)
        if parent == path:
            return False
        path = parent


def relevant(event, args, blob):
    cwd = event.get("cwd") or "."
    if re.search("cartwright", blob, re.I) or in_cartwright(cwd):
        return True
    paths = [args.get("file_path"), args.get("path")]
    paths += re.findall(r"(?:^|[;&|]\s*)cd\s+[\"']?([^\s\"';&|]+)", str(args.get("command", "")))
    return any(p and in_cartwright(os.path.join(cwd, os.path.expanduser(p))) for p in paths)


def readable_parts(command):
    """Drop text that only mentions .env, so it is not mistaken for a read."""
    # Writing into .env reads nothing.
    command = re.sub(r">>?\s*[^\s|;&<>]*\.env(?![\w.])", "", command)
    # A commit message or title; double quotes only when nothing inside expands.
    command = re.sub(r"(\s(?:-m|--message|--title|--body)[\s=]+)('[^']*'|\"[^\"$`]*\")", r"\1''", command)
    # `ls -a | grep .env` matches names, not file contents.
    command = re.sub(r"\|\s*grep(\s+-\w+)*\s+[\"']?\\?\.env[\w.]*[\"']?(?=\s*(?:$|[|;&]))", "", command)
    # Excluding .env from a search is the safe spelling.
    return re.sub(r"--exclude(-dir)?[= ](\"[^\"]*\"|'[^']*'|\S+)", "", command)


def written(args):
    """The text a Write or Edit adds (not what it removes)."""
    edits = args.get("edits") or []
    return "\n".join(str(v) for v in [args.get("content"), args.get("new_string")]
                     + [e.get("new_string") for e in edits] if v)


def decide(event):
    tool = event.get("tool_name", "")
    args = event.get("tool_input") or {}
    server, _, name = tool.rpartition("__")
    if "cartwright" in server.lower() and name in STORE_WRITES:
        return "ask", store_question(name, args)
    if not relevant(event, args, json.dumps(args)):
        return None
    if tool in ("Read", "Grep", "Write", "Edit"):
        target = args.get("file_path") or args.get("path") or ""
        if re.search(ENV_FILE + r"$", target) or (tool == "Grep" and re.search(ENV_FILE, args.get("glob") or "")):
            return "deny", ".env holds live secrets. Use scripts/doctor.py, or ask the user to edit the file."
        if tool in ("Write", "Edit") and re.search(LIVE_KEY, written(args)):
            return "deny", DENY[-1][1]
        return None
    if tool in ("Bash", "PowerShell"):
        command = args.get("command", "")
        read = readable_parts(command)
        for pattern, reason in DENY:
            # The key itself is checked in the whole command, messages included.
            if re.search(pattern, command if pattern == LIVE_KEY else read, re.I):
                return "deny", reason
        for pattern, reason in ASK:
            if re.search(pattern, command, re.I):
                return "ask", f"Cartwright guard: this {reason}. Approve only if you meant it."
        return None
    if "github" in server.lower() and GITHUB_WRITE.search(name) and not GITHUB_READ.search(name):
        return "ask", "Cartwright guard: this writes to GitHub. Approve only after reading the exact text."
    return None


def main():
    try:
        verdict = decide(json.load(sys.stdin))
    except Exception as error:  # a broken guard must not pass silently
        if "--store-write" in sys.argv:
            raise
        verdict = "ask", f"Cartwright guard could not check this call ({type(error).__name__})."
    if verdict:
        print(json.dumps({"hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": verdict[0],
            "permissionDecisionReason": verdict[1],
        }}))


if __name__ == "__main__":
    main()
