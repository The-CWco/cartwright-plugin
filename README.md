# Cartwright for Claude Code

[Cartwright](https://github.com/boredompeaks/CartWright) is a headless commerce core for one store: a
REST API, staff admin and background workers on Django and PostgreSQL. This plugin teaches Claude to
install, deploy, connect, extend and check it, using the files in your own checkout as the source of
truth. Give it an API key and it can also work the store: orders, refunds, prices, stock and products.

## Try asking

- "Set up Cartwright on this machine and take me to a test order."
- "Deploy Cartwright to my server." (Claude asks which server, hostname and release first.)
- "Why is checkout failing? Check my install."
- "Connect my Next.js storefront to the cart and checkout API."
- "Add a payment gateway adapter for my provider."
- "Which paid orders haven't shipped yet?"
- "Refund 250 on order ORD-2026-1A2B3C4D, the mug arrived broken."

## Install

    claude plugin marketplace add The-CWco/cartwright-plugin
    claude plugin install cartwright@cartwright

From a download: unzip, then load it for one session:

    claude --plugin-dir ./cartwright

Or keep the download installed:

    claude plugin marketplace add ./cartwright
    claude plugin install cartwright@cartwright

Needs Python 3.8+ as `python3` or `python` (scripts and guard).

## Store tools

Optional, and off until you connect a store. Needs Cartwright 1.1 or later, and Claude Code 2.1.295 or later
to change anything.

1. In your store's admin open **API keys** and create a key. Choose only what Claude may do. A key for
   refunds needs a limit per refund and one for 24 hours. Try a `cw_test_` key first.
2. In Claude Code run `/plugin configure cartwright@cartwright` and enter the store address and the key.
   Never paste the key into the chat.

| You can ask for | Key scope |
| --- | --- |
| Orders, one or a list | `orders.read` |
| Products on sale | any |
| Refund, in full or in part | `orders.read`, `refunds.create` |
| Move an order to confirmed, shipped or delivered | `orders.read`, `orders.fulfill` |
| Cancel an unpaid order | `orders.read`, `orders.cancel` |
| Prices; new products; name, description, category | `products.write` |
| Stock | `inventory.adjust` |

Every change takes two steps. Claude first prepares it, which changes nothing, and shows you a summary.
The second step asks for your approval and shows the order, amount or items. It sends only what was
prepared, within 15 minutes. If the answer is lost, sending it again cannot do it twice.

A refund on its way is not paid yet: do not refund the order again. The store accepted it and the payment
gateway is still working on it. Ask Claude to check on it: it sends the same request with the same key,
after your approval, and until it is paid or refused no other refund can be prepared for that order here.
Uninstalling the plugin deletes its records, so finish open refunds first.

Not covered: deleting products (no tool can), variants of an existing product, products that are not on
sale, coupons, returns, shipments and customers.

**Unknown outcome.** When a request was sent and no answer came back, Claude resends the same one. After
25 days, or if you changed the key meanwhile, it stops and asks you to look in the admin. Once you know
what happened, delete the file named after the operation in the plugin's data folder
(`~/.claude/plugins/data/`, under `operations`).

## Skills

`/cartwright:setup` quickstart · `deploy` · `extend` · `explain` · `connect` · `check` · `api` ·
`storefront-ui` · `keys` · `store` · `bug`. Claude also picks them up from plain requests.
Rules for all of them: [agent-setup.md](agent-setup.md).

## Guard

A `PreToolUse` hook, active in a Cartwright checkout or on calls that name Cartwright:
- **blocks** reading or printing `.env` and container secrets, and live gateway keys in commands or files;
- **asks** before releases, stops and restarts, migrations and data commands, database access, volume
  or file deletion, remote commands, security probes, GitHub writes, and every store change.

It matches text, so it is a seat belt, not a sandbox: indirect commands (a script that opens `.env`,
a variable holding the file name) get past it, and without Python it cannot check anything. Keep Claude
Code's own permission prompts on.

**Store changes** need Claude Code 2.1.295 or later: the store server refuses them from older versions. A
guard that crashes, times out or cannot start blocks the six tools that change the store. The server also
refuses a change the guard never asked about, which covers a guard that fails or is switched off. It cannot
tell what you answered: your yes or no to the approval question is the real protection.

## Redaction

`scripts/redact.py` removes keys, tokens, emails, phone and card numbers, IP addresses and user
names before a bug report is shared. It keeps paths, identifiers and `sha256:` digests. A 40-character
git hash is kept where the text shows it is one (`commit …`, `git log`, `uses: …@`); a bare one is
removed, because some API tokens look the same. Names, addresses and secrets written in prose are not
detected: read the result before sending it.

## What runs, and privacy

The plugin has no hosted service, account, analytics or telemetry, and its authors receive nothing from
your use of it.

- `scripts/guard.py` runs before tool calls. It reads the call, and for a store change the prepared record,
  locally and sends nothing.
- `scripts/doctor.py` reads `.env` to report key names, the gateway key mode and unsafe settings, never
  secret values. It runs `docker compose ps` and requests `/health/` from the address you give.
- `scripts/store_server.py` runs on your computer while Claude Code is open. It talks only to the store
  address you set, over HTTPS (plain HTTP only for localhost), and does not follow redirects. Claude Code
  keeps the key in its credential store; the tools never print or return it.
- Orders hold personal data. The tools leave out the customer's name, email, phone and address, so Claude
  sees the order number, items, amounts and statuses. The key itself could read more.
- Prepared changes are saved in the plugin's data folder, readable only by you, and cleared after 30 days
  unless their outcome is unknown or a refund is still on its way. They hold order numbers, amounts, the
  reasons you give and the summary you were shown.
- `scripts/api.py` and `scripts/redact.py` work only on local text.
- Skills may have Claude run `docker`, `git`, `gh` and the checkout's scripts. A bug report goes to
  GitHub only after you have seen the text and said yes.

What Claude reads in your session is handled under your agreement with Anthropic. Logs and order data
can hold personal data, so share only what is needed.

## Troubleshooting

- Store tools do not appear: they start with `python3`, which must be on your PATH. See `/mcp`.
- Guard never fires: check `python3 --version` (or `python`) is 3.8 or later.
- "The plugin's approval check did not run": see that Python is 3.8 or later, hooks are not turned off, and
  `claude --debug` shows no error from `guard.py`. Then ask for the same change again.
- A command is blocked that you meant: run it yourself in your own terminal.
- `doctor.py` cannot list containers: start Docker and run it from a checkout with `docker-compose.yml`.

## Support and licence

Bugs and questions: https://github.com/boredompeaks/CartWright/issues. Security flaws: use "Report a
vulnerability" on that repository's Security tab, not a public issue.

This plugin is MIT licensed: see [LICENSE](LICENSE). Cartwright itself is under the Business Source
License 1.1; this licence does not change that.

## Test store

To try every store tool without a real store or real money, with Docker and a CartWright 1.1 checkout:

    python3 teststore/teststore.py up /path/to/CartWright
    python3 teststore/teststore.py down

`up` builds Cartwright from your checkout and starts it on `http://localhost:8010`, apart from any store you
already run, with its own database and a payment gateway that moves no money. It adds six products and works
some of the seven sample orders through this plugin's own store tools, then prints a test key for
`/plugin configure`. The orders themselves go straight into its database, because no tool creates orders.
Each `up` starts from an empty store; `down` deletes it. Nothing else in the plugin runs this.

## Tests

    CARTWRIGHT_CHECKOUT=/path/to/CartWright python3 -m unittest discover -s tests
