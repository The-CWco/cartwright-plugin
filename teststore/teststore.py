#!/usr/bin/env python3
"""A throwaway Cartwright with sample data, filled through the plugin's own store tools.

    python3 teststore/teststore.py up /path/to/CartWright
    python3 teststore/teststore.py down

Needs Docker and Python 3.8+. `up` always starts from an empty store.
"""

import argparse
import base64
import json
import os
import secrets
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
PROJECT = "cartwright-teststore"
COMPOSE = ["docker", "compose", "-p", PROJECT, "-f", str(HERE / "compose.yml")]

# name, category, description, variants
PRODUCTS = [
    ("Blue mug", "Kitchen", "Stoneware, 350 ml.", [("Default", "499.00", 40)]),
    ("Canvas tote", "Bags", "Heavy cotton, long handles.", [("Default", "799.00", 25)]),
    ("Field notebook", "Stationery", "A5, dotted, 120 pages.", [("Default", "249.00", 60)]),
    ("Desk lamp", "Lighting", "Brass, takes an E14 bulb.", [("Default", "2499.00", 6)]),
    ("Wool throw", "Home", "Woven in Himachal.", [("Small", "1899.00", 8), ("Large", "2899.00", 5)]),
    ("Beeswax candle", "Home", "Burns for about 30 hours.", [("Default", "349.00", 3)]),
]


class Mcp:
    """The plugin's MCP server, started and called the way Claude Code does it."""

    def __init__(self, url, key, data):
        self.env = env = dict(os.environ, CARTWRIGHT_API_URL=url, CARTWRIGHT_API_KEY=key, CLAUDE_PLUGIN_DATA=data)
        self.server = subprocess.Popen(
            [sys.executable, str(HERE.parent / "scripts" / "store_server.py")], env=env, stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, encoding="utf-8", bufsize=1)
        self.request("initialize", protocolVersion="2025-11-25", capabilities={},
                     clientInfo={"name": "teststore", "version": "1"})

    def request(self, method, **params):
        self.server.stdin.write(json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}) + "\n")
        self.server.stdin.flush()
        return json.loads(self.server.stdout.readline())["result"]

    def tool(self, tool, /, **arguments):
        answer = self.request("tools/call", name=tool, arguments=arguments)
        text = answer["content"][0]["text"]
        if answer["isError"]:
            raise SystemExit(f"{tool}: {text}")
        return json.loads(text)

    def change(self, prepare, commit, /, **arguments):
        """Both steps of a change. The approval prompt between them is Claude Code's."""
        prepared = self.tool(prepare, **arguments)
        # The server sends only what the guard asked about, as it does under Claude Code.
        event = {"tool_name": f"mcp__plugin_cartwright_store__{commit}", "tool_input": prepared["arguments"]}
        subprocess.run([sys.executable, str(HERE.parent / "scripts" / "guard.py")], input=json.dumps(event),
                       env=self.env, stdout=subprocess.DEVNULL, check=True, encoding="utf-8")
        self.tool(commit, **prepared["arguments"])
        summary = prepared["summary"]
        print("  " + (summary if isinstance(summary, str) else "; ".join(summary)))


def add_products(mcp):
    for name, category, description, variants in PRODUCTS:
        mcp.change("prepare_product", "save_product", name=name, category=category, description=description,
                   variants=[{"name": size, "price": price, "stock": stock} for size, price, stock in variants])
    slugs = {row["name"]: row["slug"] for row in mcp.tool("list_products")["results"]}
    mcp.change("prepare_price_change", "change_prices", items=[{"product": slugs["Canvas tote"], "price": "699.00"}])
    mcp.change("prepare_stock_change", "adjust_stock",
               items=[{"product": slugs["Field notebook"], "change": -4, "reason": "damage"}])


def work_orders(mcp):
    paid = [row["order_number"] for row in mcp.tool("list_orders", payment_status="captured")["results"]]
    unpaid = [row["order_number"] for row in mcp.tool("list_orders", status="pending")["results"]]
    mcp.change("prepare_fulfil", "fulfill_order", order=paid[0], to_status="shipped")
    mcp.change("prepare_fulfil", "fulfill_order", order=paid[1], to_status="shipped")
    mcp.change("prepare_fulfil", "fulfill_order", order=paid[1], to_status="delivered")
    mcp.change("prepare_refund", "issue_refund", order=paid[2], amount="100.00", reason="One item arrived chipped")
    mcp.change("prepare_cancel", "cancel_order", order=unpaid[0])


def down():
    # By project name, so it reaches nothing but what `up` made.
    subprocess.run(["docker", "compose", "-p", PROJECT, "down", "-v", "--remove-orphans"], check=True)


def up(checkout, port):
    if "KEY_SCOPES" not in _read(checkout / "backend" / "common" / "roles.py"):
        raise SystemExit(f"{checkout} is not a CartWright checkout of version 1.1 or later.")
    env = dict(os.environ, TESTSTORE_CHECKOUT=str(checkout), TESTSTORE_PORT=str(port),
               TESTSTORE_SECRET=secrets.token_hex(32),
               TESTSTORE_TOTP_KEY=base64.urlsafe_b64encode(os.urandom(32)).decode())

    def compose(*arguments, **options):
        return subprocess.run([*COMPOSE, *arguments], env=env, check=True, **options)

    def django(function):
        code = _read(HERE / "seed_store.py") + f"\n{function}()\n"
        done = compose("exec", "-T", "backend", "python", "manage.py", "shell", "-c", code,
                       stdout=subprocess.PIPE, encoding="utf-8")
        return done.stdout.strip().splitlines()[-1:]

    down()
    print("Building Cartwright. The first time takes a few minutes.")
    compose("build", "--quiet", "backend")
    compose("run", "--rm", "-T", "backend", "python", "manage.py", "migrate", "--noinput", stdout=subprocess.DEVNULL)
    compose("up", "-d", "--wait", "backend")

    url, key = f"http://localhost:{port}", django("make_key")[0]
    print("Filling it through the store tools:")
    with tempfile.TemporaryDirectory() as data:
        mcp = Mcp(url, key, data)
        add_products(mcp)
        django("make_orders")
        work_orders(mcp)
        mcp.server.stdin.close()
        mcp.server.wait()
    print(f"\nReady. In Claude Code run /plugin configure cartwright@cartwright and enter:\n"
          f"  Store address: {url}\n  Store API key: {key}\n"
          "Payments are fake. Remove it all with: python3 teststore/teststore.py down")


def _read(path):
    return path.read_text(encoding="utf-8") if path.is_file() else ""


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    actions = parser.add_subparsers(dest="action", required=True)
    start = actions.add_parser("up", help="start a fresh store and fill it")
    start.add_argument("checkout", type=Path, help="your CartWright checkout, 1.1 or later")
    start.add_argument("--port", type=int, default=8010)
    actions.add_parser("down", help="delete the test store and its data")
    options = parser.parse_args()
    try:
        if options.action == "up":
            up(options.checkout.resolve(), options.port)
        else:
            down()
    except FileNotFoundError:
        raise SystemExit("Docker is not installed.") from None
    except subprocess.CalledProcessError as error:
        raise SystemExit(f"This step failed: {' '.join(error.cmd[:8])} ... (see the output above)") from None


if __name__ == "__main__":
    main()
