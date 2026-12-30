---
name: setup
description: Quickstart for Cartwright, from a clean checkout to a paid test order. Use when the user wants to install, try, set up or run Cartwright for the first time.
---

# Set up Cartwright

Read `${CLAUDE_PLUGIN_ROOT}/agent-setup.md` for the rules that apply to every step.

1. Find the checkout (has `scripts/init.sh`). If there is none, ask where to clone
   `https://github.com/boredompeaks/CartWright.git`. Ask: trial on this machine, or a real deployment?
   For a real one use `/cartwright:deploy` instead.
2. The checkout's `QUICKSTART.md` and `INSTALL.md` are the source of truth. Read them and follow
   them; do not retype the steps from memory.
3. Trial: run `./scripts/init.sh`. It creates `.env` only if absent, builds, migrates, waits for
   health and seeds shipping methods. Say what it will do before running it.
4. The user creates the superuser and enrols the second factor in their own terminal (both print
   or ask for secrets): give them the two commands the script prints.
5. Gateway test keys: `/cartwright:keys`. The user pastes them into `.env` with their own editor.
6. Run the guest order from `INTEGRATION.md` with test keys only. The user pays in the browser.
7. Verify with `/cartwright:check`, then show the "Before real orders" list from `QUICKSTART.md`.
