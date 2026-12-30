---
name: bug
description: Report a Cartwright bug upstream, or fix it and open a pull request. Use when Cartwright itself misbehaves, or the user asks to report or solve a bug.
---

# Bugs and upstream fixes

Upstream: `boredompeaks/CartWright`. Nothing leaves this machine without the user's yes to the
exact text.

First confirm it is Cartwright's bug, not local config (`/cartwright:check`), and reproduce it.

**Security flaw?** Stop. No public issue or PR. Point the user to "Report a vulnerability" on the
repository's Security tab (`SECURITY.md`) and give them a redacted draft.

## Issue
1. Search existing issues first.
2. Draft: title, version (`VERSION` and commit), steps, expected, actual, minimal log lines.
3. Pass the draft through `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/redact.py"`, then check it
   yourself for names, addresses, order data, hostnames and business details.
4. Show the full result. Ask: "Open this as a public issue?" Open it only on a clear yes.
   No `gh` or no login: give them the text to paste.

## Fix and pull request (only if asked)
1. Branch `fix/<slug>` from the latest `origin/main`; fork if they cannot push.
2. Smallest fix plus a test that fails without it. Follow `/cartwright:extend` and `CONTRIBUTING.md`.
   Keep their local changes and config out of the branch.
3. Fill `.github/PULL_REQUEST_TEMPLATE.md`, including `Release-Level:`, with what was and was not run.
4. Show the diff and the redacted PR text. Push and open only on a clear yes. Never merge.
   Contributions are taken under the repository's licence; say so before they agree.
