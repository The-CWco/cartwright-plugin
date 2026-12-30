#!/usr/bin/env python3
"""Strip secrets and personal data from text on stdin before it is shared.

A safety net, not a guarantee: names, street addresses and secrets written in
prose are not detected. Git hashes, image digests, paths and identifiers are
kept, because a bug report is useless without them.
"""

import ipaddress
import re
import sys

# Variable, header and query names whose value is a secret. The name has to END
# here, so PASSWORD_RESET_TIMEOUT and TOKENIZER are left alone.
SECRET_NAME = (
    r"(?:SECRET(?:[_-]?KEY)?(?:_FALLBACKS)?|PASSWORD|PASSWD|PWD|TOKEN|API[_-]?KEY|ENCRYPTION_KEY"
    r"|PRIVATE[_-]?KEY|ACCESS[_-]?KEY|DSN|AUTHORIZATION|COOKIE|SIGNATURE(?:-\d+)?|SESSION[_-]?ID)"
)
QUOTED = r'"(?:\\.|[^"\\\r\n])*"|\'(?:\\.|[^\'\\\r\n])*\''
NOT_A_VALUE = r"(?![ \t]*(?:(?:str|int|bytes|None|null|true|false)\b|\[redacted\]|\"\"|''))"
ASSIGNMENT = re.compile(
    rf"(?i)(?P<name>[A-Za-z0-9_-]*{SECRET_NAME}(?![A-Za-z0-9_-])[\"']?[ \t]*)"
    rf"(?:(?P<colon>:[ \t]*){NOT_A_VALUE}(?P<cv>{QUOTED}|[^\r\n,}}]+)"
    rf"|(?P<eq>=[ \t]*){NOT_A_VALUE}(?P<ev>{QUOTED}|[^\r\n]+?(?=[ \t]*(?:[\r\n]|&[\w-]+=|$))))"
)

GIT_CONTEXT = re.compile(
    r"(?i)(?:\b(?:commit|revision|rev|sha|sha1|head|merge|parent|tree|ref|tag|index|at|HEAD is now at)"
    r"[\s:=#(]*|/commit/|/tree/|/blob/|\.\.\.?|\buses:\s*\S+@)$"
)


def _assignment(match):
    sep = match["colon"] or match["eq"]
    return f"{match['name']}{sep}[redacted]"


def _long_token(match):
    token = match[0]
    text = match.string
    before = text[max(0, match.start() - 40):match.start()]
    if before.endswith("sha256:"):
        return token
    if re.fullmatch(r"[0-9a-f]{40}", token):
        # A git object id has the same shape as some API tokens: keep it only
        # where the text says it is one, or where `git log` puts it.
        line_start = not before.rsplit("\n", 1)[-1].strip()
        log_line = line_start and re.match(r"[ \t]+\S", text[match.end():match.end() + 40])
        return token if GIT_CONTEXT.search(before) or log_line else "[long-token]"
    if re.fullmatch(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}", token):
        return token
    # Paths and identifiers: short words, each ending in at most a few digits.
    parts = [p for p in re.split(r"[/_-]+", token) if p]
    if len(parts) > 1 and all(len(p) <= 24 and re.fullmatch(r"[A-Za-z]*\d{0,4}", p) for p in parts):
        return token
    if re.fullmatch(r"(?:[A-Z]?[a-z]{2,}|[A-Z]{2,})+", token):
        return token
    return "[long-token]"


def _card(match):
    """Card-like numbers pass the Luhn check; most ids and timestamps do not."""
    digits = [int(c) for c in match[0] if c.isdigit()]
    total = sum(d if i % 2 == 0 else (d * 2 - 9 if d > 4 else d * 2) for i, d in enumerate(reversed(digits)))
    return "[long-number]" if total % 10 == 0 else match[0]


def _ip(match):
    try:
        address = ipaddress.ip_address(match[0])
    except ValueError:
        return match[0]
    return match[0] if address.is_loopback or address.is_unspecified else "[ip]"


RULES = [
    # An unterminated block (a truncated log) is removed to the end.
    (r"(?s)-----BEGIN [^-\n]*PRIVATE KEY-----.*?(?:-----END [^-\n]*PRIVATE KEY-----|\Z)", "[private-key]"),
    (r"(?i)\b([a-z][a-z0-9+.-]*://)[^\s/\"']+@", r"\1[credentials]@"),
    (ASSIGNMENT, _assignment),
    (r"(?i)\bbearer\s+[\w.~+/=-]+", "Bearer [redacted]"),
    (r"\beyJ[\w-]+\.[\w-]+\.[\w-]+", "[jwt]"),
    (r"\brzp_(?:test|live)_\w+", "[gateway-key]"),
    (r"\b(?:gh[pousr]_|github_pat_)\w+", "[github-token]"),
    (r"\b(?:AKIA[0-9A-Z]{16}|sk-[A-Za-z0-9_-]{8,}|xox[abprs]-[\w-]+)", "[api-key]"),
    (r"[\w.+-]+@[\w-]+(?:\.[\w-]+)*\.[A-Za-z]{2,}", "[email]"),
    (r"(?<![\w-])(?:\d[ -]?){12,18}\d(?![\w-])", _card),
    (r"(?<![\w+])\+\d{1,3}[ -]?(?:\(\d{2,4}\)|\d{2,5})(?:[ -]?\d{2,5}){1,3}(?![\w-])", "[phone]"),
    (r"(?<![\w-])(?:(?:\+?91|0)[ -]?)?[6-9]\d{4}[ -]?\d{5}(?![\w-])", "[phone]"),
    # Not "Django 5.2.1.3" or "nginx/1.25.3.1": those are versions.
    (r"(?<![\w.])(?<!==)(?<![A-Za-z]/)(?<!ersion )(?<!jango )(?:\d{1,3}\.){3}\d{1,3}(?![\w]|\.\d)", _ip),
    (r"(?<![\w:.])(?:[0-9A-Fa-f]{0,4}:){2,7}[0-9A-Fa-f]{0,4}(?![\w:])", _ip),
    (r"(?i)(/home/|/Users/|[A-Z]:\\Users\\)[^/\\\s:\"']+", r"\1[user]"),
    (r"(?<![A-Za-z0-9+/_-])[A-Za-z0-9+/_-]{32,}={0,2}(?![A-Za-z0-9_])", _long_token),
]


def redact(text):
    for pattern, replacement in RULES:
        text = re.sub(pattern, replacement, text)
    return text


def main():
    data = sys.stdin.buffer.read().decode("utf-8", errors="replace")
    sys.stdout.buffer.write(redact(data).encode("utf-8"))


if __name__ == "__main__":
    main()
