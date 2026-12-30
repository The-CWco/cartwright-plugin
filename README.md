# Cartwright for Claude Code

[Cartwright](https://github.com/boredompeaks/CartWright) is a headless commerce core for one store: a
REST API, staff admin and background workers on Django and PostgreSQL. This plugin teaches Claude to
install, deploy, connect, extend and check it, using the files in your own checkout as the source of
truth. It does not manage a running store's products or orders for you.

## Try asking

- "Set up Cartwright on this machine and take me to a test order."
- "Deploy Cartwright to my server." (Claude asks which server, hostname and release first.)
- "Why is checkout failing? Check my install."
- "Connect my Next.js storefront to the cart and checkout API."
- "Add a payment gateway adapter for my provider."

## Install

    claude plugin marketplace add boredompeaks/cartwright-plugin
    claude plugin install cartwright@cartwright

From a download: unzip, then load it for one session:

    claude --plugin-dir ./cartwright

Or keep the download installed:

    claude plugin marketplace add ./cartwright
    claude plugin install cartwright@cartwright

Needs Python 3.8+ as `python3` or `python` (scripts and guard).

## Skills

`/cartwright:setup` quickstart · `deploy` · `extend` · `explain` · `connect` · `check` · `api` ·
`storefront-ui` · `keys` · `bug`. Claude also picks them up from plain requests.
Rules for all of them: [agent-setup.md](agent-setup.md).

## Guard

A `PreToolUse` hook, active in a Cartwright checkout or on calls that name Cartwright:
- **blocks** reading or printing `.env` and container secrets, and live gateway keys in commands or files;
- **asks** before releases, stops and restarts, migrations and data commands, database access, volume
  or file deletion, remote commands, security probes and GitHub writes.

It matches text, so it is a seat belt, not a sandbox: indirect commands (a script that opens `.env`,
a variable holding the file name) get past it, and without Python it does not run. Keep Claude
Code's own permission prompts on.

## Redaction

`scripts/redact.py` removes keys, tokens, emails, phone and card numbers, IP addresses and user
names before a bug report is shared. It keeps paths, identifiers and `sha256:` digests. A 40-character
git hash is kept where the text shows it is one (`commit …`, `git log`, `uses: …@`); a bare one is
removed, because some API tokens look the same. Names, addresses and secrets written in prose are not
detected: read the result before sending it.

## What runs, and privacy

The plugin has no server, account, analytics or telemetry, and its authors receive nothing from your
use of it.

- `scripts/guard.py` runs before tool calls. It reads the call locally and sends nothing.
- `scripts/doctor.py` reads `.env` to report key names, the gateway key mode and unsafe settings, never
  secret values. It runs `docker compose ps` and requests `/health/` from the address you give.
- `scripts/api.py` and `scripts/redact.py` work only on local text.
- Skills may have Claude run `docker`, `git`, `gh` and the checkout's scripts. A bug report goes to
  GitHub only after you have seen the text and said yes.

What Claude reads in your session is handled under your agreement with Anthropic. Logs and order data
can hold personal data, so share only what is needed.

## Troubleshooting

- Guard never fires: check `python3 --version` (or `python`) is 3.8 or later.
- A command is blocked that you meant: run it yourself in your own terminal.
- `doctor.py` cannot list containers: start Docker and run it from a checkout with `docker-compose.yml`.

## Support and licence

Bugs and questions: https://github.com/boredompeaks/CartWright/issues. Security flaws: use "Report a
vulnerability" on that repository's Security tab, not a public issue.

This plugin is MIT licensed: see [LICENSE](LICENSE). Cartwright itself is under the Business Source
License 1.1; this licence does not change that.

## Tests

    CARTWRIGHT_CHECKOUT=/path/to/CartWright python3 -m unittest discover -s tests
