"""Store tools against a scripted store. Needs no Cartwright checkout."""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

PLUGIN = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PLUGIN / "scripts"))

import guard  # noqa: E402
import store_api  # noqa: E402
import store_journal  # noqa: E402
import store_server  # noqa: E402
from store_tools import COMMIT, PREPARE, READ  # noqa: E402

KEY = "cw_test_" + "k" * 43
OTHER_KEY = "cw_test_" + "o" * 43
ORDER = {"id": 7, "order_number": "ORD-2026-AB12CD34", "status": "confirmed", "payment_status": "captured",
         "fulfilment_status": "unfulfilled", "payment_method": "prepaid", "total_amount": "900.00", "currency": "INR",
         "created_at": "2026-12-30T00:00:00Z", "full_name": "Asha Rao", "phone": "9876543210",
         "guest_email": "asha@example.com", "address": "1 Hill Road", "city": "Pune", "pincode": "411001",
         "items": [{"product_name": "Mug", "variant_name": "Default", "sku": "MUG", "quantity": 1, "price": "900.00",
                    "subtotal": "900.00"}]}
PRODUCT = {"id": 3, "name": "Mug", "slug": "mug", "category": "Kitchen", "description": "Blue", "price": "900.00",
           "stock": 5, "variants": [{"id": 30, "name": "Default", "sku": "MUG", "price": "900.00", "stock": 5,
                                     "is_active": True}]}
RECEIPT = {"message": "Refund issued", "order_id": 7, "status": "confirmed", "payment_status": "partially_refunded",
           "refunded_total": "250.00", "refundable_remaining": "650.00",
           "refund": {"id": 1, "amount": "250.00", "status": "processed", "actor_id": 4}}
REFUND = {"order": "ORD-2026-AB12CD34", "amount": "250", "reason": "Damaged"}
DROP = object()  # hang up without an answer
ON_ITS_WAY = "A refund on its way is not paid yet: do not refund the order again."
NO_MONEY = "The payment gateway failed this refund and no money moved. If it is still owed, issue a new refund."


def receipt(message, status, money=str):
    """A 202 or 201 answer. Cartwright 1.1 sends money as numbers, later versions as strings."""
    paid = "250.00" if status == "processed" else "0.00"
    return dict(RECEIPT, message=message, refunded_total=money(paid), refundable_remaining=money("650.00"),
                payment_status="partially_refunded" if status == "processed" else "captured",
                refund=dict(RECEIPT["refund"], amount=money("250.00"), status=status))


ON_ITS_WAY_ANSWER = receipt("Refund on its way", "pending")


def tool_name(name):
    return f"mcp__plugin_cartwright_store__{name}"


class FakeStore(BaseHTTPRequestHandler):
    def do(self):
        length = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(length)) if length else None
        self.server.seen.append((self.command, self.path, body, dict(self.headers)))
        if self.command == "GET":
            path = self.path.partition("?")[0]
            reply = self.server.pages.get(path, (404, {"error": "Not found", "code": "not_found", "details": {}}))
        else:
            reply = self.server.writes.pop(0)
        if reply is DROP:
            self.close_connection = True
            return
        status, answer = reply
        raw = answer if isinstance(answer, bytes) else json.dumps(answer).encode()
        self.send_response(status)
        if status in (301, 302):
            self.send_header("Location", self.server.elsewhere)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    do_GET = do_POST = do_PATCH = do

    def log_message(self, *args):
        pass


def error(message, **details):
    return {"error": message, "code": "conflict", "details": details}


class StoreCase(unittest.TestCase):
    client = {"name": "claude-code", "version": "2.1.295"}

    def serve(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), FakeStore)
        server.seen, server.writes, server.elsewhere = [], [], ""
        listing = {"count": 1, "current_page": 1, "total_pages": 1}
        server.pages = {
            "/api/v1/admin/orders/": (200, dict(listing, results=[ORDER])),
            "/api/v1/admin/orders/7/": (200, ORDER),
            "/api/v1/store/products/": (200, dict(listing, results=[PRODUCT])),
            "/api/v1/store/products/mug/": (200, PRODUCT),
        }
        threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.server = self.serve()
        self.env = {"CARTWRIGHT_API_URL": f"http://127.0.0.1:{self.server.server_port}", "CARTWRIGHT_API_KEY": KEY,
                    "CLAUDE_PLUGIN_DATA": folder.name}
        # The hook is its own process and reads the folder from its environment.
        hook = mock.patch.dict(os.environ, CLAUDE_PLUGIN_DATA=folder.name)
        hook.start()
        self.addCleanup(hook.stop)

    def ask(self, name, arguments):
        """What the guard asks the user before Claude Code sends a store write."""
        return guard.decide({"tool_name": tool_name(name), "tool_input": arguments, "cwd": "/"})[1]

    def call(self, name, /, **arguments):
        if name in COMMIT:
            self.ask(name, arguments)
        answer = store_server.answer_call({"name": name, "arguments": arguments}, self.env, self.client)
        return answer["isError"], answer["content"][0]["text"]

    def ok(self, name, /, **arguments):
        failed, text = self.call(name, **arguments)
        self.assertFalse(failed, text)
        return json.loads(text)

    def refused(self, name, /, **arguments):
        failed, text = self.call(name, **arguments)
        self.assertTrue(failed, text)
        return text

    def over_stdio(self, client, name, arguments):
        """A new server process: the handshake naming ``client``, then one call."""
        messages = [("initialize", {} if client is None else {"clientInfo": client}),
                    ("tools/call", {"name": name, "arguments": arguments})]
        lines = [json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params})
                 for method, params in messages]
        out = subprocess.run([sys.executable, str(PLUGIN / "scripts" / "store_server.py")], input=chr(10).join(lines),
                             env=dict(os.environ, **self.env), capture_output=True, text=True, check=True).stdout
        result = json.loads(out.splitlines()[-1])["result"]
        return result["isError"], result["content"][0]["text"]

    def writes(self):
        return [row for row in self.server.seen if row[0] != "GET" and "dry_run" not in row[1]]

    def record(self):
        (path,) = (Path(self.env["CLAUDE_PLUGIN_DATA"]) / "operations").glob("*.json")
        return path, json.loads(path.read_text())

    def edit(self, **changes):
        path, record = self.record()
        path.write_text(json.dumps(dict(record, **changes)))


class ReadTests(StoreCase):
    def test_orders_leave_the_customer_out(self):
        for text in (json.dumps(self.ok("list_orders", status="confirmed")), json.dumps(self.ok("get_order", order="7")),
                     json.dumps(self.ok("prepare_refund", **REFUND))):
            self.assertIn("ORD-2026-AB12CD34", text)
            for personal in ("Asha", "9876543210", "asha@", "Hill Road", "Pune", "411001"):
                self.assertNotIn(personal, text)

    def test_filters_reach_the_store(self):
        self.ok("list_orders", status="confirmed", created_after="2026-12-01T00:00:00+05:30", page=2)
        self.assertEqual(self.server.seen[0][1],
                         "/api/v1/admin/orders/?status=confirmed&created_after=2026-12-01T00%3A00%3A00%2B05%3A30&page=2")

    def test_an_order_number_must_match_whole(self):
        self.assertEqual(self.ok("get_order", order="ord-2026-ab12cd34")["id"], 7)
        self.assertIn("no order", self.refused("get_order", order="ORD-2026"))

    def test_products(self):
        self.assertEqual(self.ok("list_products", in_stock=True)["results"][0]["variants"], 1)
        self.assertEqual(self.ok("get_product", product="mug")["variants"][0]["name"], "Default")

    def test_arguments_are_checked_before_anything_is_sent(self):
        for name, arguments in (("get_product", {"product": "../admin/keys"}), ("get_order", {"order": "7/refund"}),
                                ("get_order", {}), ("get_order", {"order": "7", "x": 1}), ("get_order", {"order": 7}),
                                ("list_orders", {"page": True}), ("list_orders", {"page_size": 101}),
                                ("prepare_refund", dict(REFUND, amount="-5")), ("prepare_refund", dict(REFUND, amount="1e3")),
                                ("prepare_refund", dict(REFUND, amount="1.005")), ("prepare_refund", dict(REFUND, reason="")),
                                ("prepare_price_change", {"items": []}), ("delete_product", {"product": "mug"})):
            self.refused(name, **arguments)
        self.assertEqual(self.server.seen, [])

    def test_hidden_characters_are_removed_and_joiners_kept(self):
        self.server.pages["/api/v1/store/products/mug/"] = (200, dict(PRODUCT, name="M\u202eug\u200b\x1b \u0915\u094d\u200d"))
        self.assertEqual(self.ok("get_product", product="mug")["name"], "Mug \u0915\u094d\u200d")


class KeyTests(StoreCase):
    def test_the_key_never_comes_back(self):
        self.server.pages["/api/v1/admin/orders/7/"] = (400, error(f"bad header ApiKey {KEY}"))
        self.assertIn("[key]", self.refused("get_order", order="7"))
        self.ok("prepare_refund", **REFUND)
        self.assertNotIn(KEY, json.dumps(self.record()[1]))

    def test_a_malformed_key_is_not_repeated(self):
        for key in ("cwk_" + "k" * 43, KEY + "\n1", "rzp_live_abc"):
            self.env["CARTWRIGHT_API_KEY"] = key
            self.assertNotIn(key.strip(), self.refused("get_order", order="7"))
        self.assertEqual(self.server.seen, [])

    def test_unset_options_say_what_to_do(self):
        for url, key in (("", ""), ("${user_config.api_url}", "${user_config.api_key}"), (None, None)):
            self.env.update(CARTWRIGHT_API_URL=url, CARTWRIGHT_API_KEY=key)
            self.assertIn("/plugin configure", self.refused("list_orders"))

    def test_redirects_are_not_followed(self):
        other = self.serve()
        self.server.elsewhere = f"http://127.0.0.1:{other.server_port}/api/v1/admin/orders/7/"
        self.server.pages["/api/v1/admin/orders/7/"] = (302, {})
        self.assertIn("redirects", self.refused("get_order", order="7"))
        self.assertEqual(other.seen, [])

    def test_addresses(self):
        for given, base in (("https://a.example", "https://a.example/api/v1/"),
                            ("https://a.example/shop/api/v1/", "https://a.example/shop/api/v1/"),
                            ("http://localhost:8000/", "http://localhost:8000/api/v1/")):
            self.assertEqual(store_api.base_url(given)[0], base)
        for bad in ("http://a.example", "http://localhost.evil.example", "ftp://localhost", "a.example", "https://",
                    "https://u:p@a.example", "https://a.example?x=1", "https://a.example:port", "file:///etc/passwd"):
            with self.assertRaises(store_api.StoreError, msg=bad):
                store_api.base_url(bad)


class WriteTests(StoreCase):
    def prepared(self):
        return self.ok("prepare_refund", **REFUND)["arguments"]

    def test_prepare_sends_nothing_and_saves_first(self):
        plan = self.ok("prepare_refund", **REFUND)
        self.assertEqual(self.writes(), [])
        path, record = self.record()
        self.assertEqual(record["body"], {"amount": "250.00", "reason": "Damaged"})
        self.assertEqual(plan["arguments"]["operation_id"], record["id"])
        if os.name == "posix":
            self.assertEqual((path.stat().st_mode & 0o777, path.parent.stat().st_mode & 0o777), (0o600, 0o700))

    def test_commit_sends_exactly_what_was_saved_once(self):
        arguments = self.prepared()
        self.server.writes = [(201, RECEIPT)]
        done = self.ok("issue_refund", **arguments)
        self.assertEqual(done["refund"], {"id": 1, "amount": "250.00", "status": "processed"})
        method, path, body, headers = self.writes()[0]
        self.assertEqual((method, path, body), ("POST", "/api/v1/admin/orders/7/refund/", {"amount": "250.00", "reason": "Damaged"}))
        self.assertEqual(headers["Idempotency-Key"], f"agent:{arguments['operation_id']}")
        self.assertEqual(headers["Authorization"], f"ApiKey {KEY}")
        self.assertTrue(self.ok("issue_refund", **arguments)["already_done"])
        self.assertEqual(len(self.writes()), 1)

    def test_changed_values_are_not_sent(self):
        arguments = self.prepared()
        for change in ({"amount": "950.00"}, {"amount": "250.0"}, {"currency": "USD"}, {"order_number": "8"}, {"reason": "x"}):
            self.assertIn("differ", self.refused("issue_refund", **dict(arguments, **change)))
        self.assertIn("No such operation", self.refused("issue_refund", **dict(arguments, operation_id="0" * 36)))
        self.assertIn("not for this", self.refused("cancel_order", operation_id=arguments["operation_id"],
                                                   order_number=arguments["order_number"]))
        self.assertEqual(self.writes(), [])

    def test_a_lost_answer_is_retried_with_the_same_key(self):
        for lost in (DROP, (500, b"oops"), (502, error("gateway")), (200, b"<html>"), (408, {})):
            with self.subTest(lost=lost):
                self.server.seen.clear()
                arguments = self.prepared()
                self.server.writes = [lost, (200, RECEIPT)]
                self.assertIn("NOT known", self.refused("issue_refund", **arguments))
                # Preparing it anew would be a second refund, so it is refused and names the first.
                self.assertIn(arguments["operation_id"], self.refused("prepare_refund", **dict(REFUND, amount="10")))
                self.ok("issue_refund", **arguments)
                first, second = self.writes()
                self.assertEqual((first[2], first[3]["Idempotency-Key"]), (second[2], second[3]["Idempotency-Key"]))

    def test_only_the_last_one_prepared_can_be_sent(self):
        first, second = self.prepared(), self.prepared()
        self.assertIn("newer one", self.refused("issue_refund", **first))
        self.server.writes = [(201, RECEIPT)]
        self.ok("issue_refund", **second)
        self.assertEqual(len(self.writes()), 1)

    def test_simultaneous_calls_send_once(self):
        arguments = self.prepared()
        self.server.writes = [(201, RECEIPT)]
        answers = []
        calls = [threading.Thread(target=lambda: answers.append(self.call("issue_refund", **arguments))) for _ in range(5)]
        for call in calls:
            call.start()
        for call in calls:
            call.join()
        self.assertEqual([failed for failed, _ in answers], [False] * 5)
        self.assertEqual(len(self.writes()), 1)

    def test_it_is_marked_sent_before_it_is_sent(self):
        arguments = self.prepared()
        with mock.patch.object(store_api.Store, "write", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.call("issue_refund", **arguments)
        self.assertEqual(self.record()[1]["state"], "sent")

    def test_a_refusal_ends_it(self):
        arguments = self.prepared()
        self.server.writes = [(400, error("Above the key's limit"))]
        self.assertIn("Above the key's limit", self.refused("issue_refund", **arguments))
        self.assertIn("Prepare a new one", self.refused("issue_refund", **arguments))
        self.prepared()

    def test_a_request_the_store_never_judged_can_be_sent_again(self):
        arguments = self.prepared()
        self.server.writes = [(429, error("slow down")), (403, error("no scope")),
                              (409, error("busy", sqlstate="55P03")), (302, {}), (201, RECEIPT)]
        for _ in range(4):
            self.refused("issue_refund", **arguments)
            self.assertEqual(self.record()[1]["state"], "prepared")
        self.ok("issue_refund", **arguments)

    def test_an_unknown_refund_stays_unknown_until_the_store_settles_it(self):
        arguments = self.prepared()
        self.server.writes = [(502, {}), (409, error("Refund in progress")), (401, error("Invalid API key.")),
                              (409, error("The payment gateway refused this refund and no money moved."))]
        for state in ("sent", "sent", "sent", "refused"):
            text = self.refused("issue_refund", **arguments)
            self.assertEqual((self.record()[1]["state"], "NOT known" in text), (state, state == "sent"))

    def test_an_unknown_order_step_is_settled_by_a_refusal(self):
        arguments = self.ok("prepare_fulfil", order="7", to_status="shipped")["arguments"]
        self.server.writes = [DROP, (409, error("busy", sqlstate="55P03")), (409, error("next step is 'delivered'"))]
        for state in ("sent", "sent", "refused"):
            self.refused("fulfill_order", **arguments)
            self.assertEqual(self.record()[1]["state"], state)

    def test_an_unreachable_store_leaves_it_prepared(self):
        arguments = self.prepared()
        refused = store_api.urllib.error.URLError(ConnectionRefusedError())
        with mock.patch.object(store_api.urllib.request.OpenerDirector, "open", side_effect=refused):
            self.assertIn("could not be reached", self.refused("issue_refund", **arguments))
        self.assertEqual(self.record()[1]["state"], "prepared")

    def test_expiry(self):
        arguments = self.prepared()
        self.edit(created=time.time() - store_journal.SEND_WITHIN - 1)
        self.assertIn("Prepare it again", self.refused("issue_refund", **arguments))
        # Once sent it never expires; a refund can always be resent.
        self.edit(state="sent", created=1, sent=1)
        self.server.writes = [(200, RECEIPT)]
        self.ok("issue_refund", **arguments)

    def test_other_writes_are_not_resent_after_the_store_forgets_the_key(self):
        self.server.writes = [(200, {"dry_run": True, "adjusted": [], "preview": [{"current_stock": 5, "resulting_stock": 7}]})]
        arguments = self.ok("prepare_stock_change", items=[{"product": "mug", "change": 2, "reason": "restock"}])["arguments"]
        self.edit(state="sent", sent=time.time() - store_journal.RESEND_WITHIN - 1)
        self.assertIn("could do it twice", self.refused("adjust_stock", **arguments))
        self.edit(state="sent", sent=time.time())
        self.env["CARTWRIGHT_API_KEY"] = OTHER_KEY
        self.assertIn("could do it twice", self.refused("adjust_stock", **arguments))
        self.assertEqual(self.writes(), [])

    def test_an_operation_belongs_to_its_store(self):
        arguments = self.prepared()
        other = self.serve()
        self.env["CARTWRIGHT_API_URL"] = f"http://127.0.0.1:{other.server_port}"
        self.assertIn("not for this", self.refused("issue_refund", **arguments))
        self.assertEqual(other.seen, [])

    def test_old_records_go_and_unknown_ones_stay(self):
        self.prepared()
        old = time.time() - store_journal.KEEP - 1
        self.edit(created=old, state="done")
        self.prepared()
        self.assertEqual(self.record()[1]["state"], "prepared")
        self.edit(created=old, state="sent", sent=old, targets=["8"])
        self.prepared()
        self.assertEqual(len(list((Path(self.env["CLAUDE_PLUGIN_DATA"]) / "operations").glob("*.json"))), 2)

    def test_a_paid_order_is_not_cancelled(self):
        self.assertIn("refunded, not cancelled", self.refused("prepare_cancel", order="7"))

    def test_records_never_land_in_the_working_folder(self):
        for folder in ("${CLAUDE_PLUGIN_DATA}", "data", ""):
            self.env["CLAUDE_PLUGIN_DATA"] = folder
            self.assertIn("no data folder", self.refused("prepare_refund", **REFUND))

    def test_refunds_that_cannot_be_right(self):
        self.assertIn("above zero", self.refused("prepare_refund", **dict(REFUND, amount="0.00")))
        self.assertIn("more than", self.refused("prepare_refund", **dict(REFUND, amount="900.01")))
        self.server.pages["/api/v1/admin/orders/7/"] = (200, dict(ORDER, payment_status="cod_pending"))
        self.assertIn("no refundable payment", self.refused("prepare_refund", **dict(REFUND, order="7")))

    def test_a_step_must_be_the_next_one(self):
        self.assertIn("next step is 'shipped'", self.refused("prepare_fulfil", order="7", to_status="delivered"))

    def test_prices(self):
        self.server.writes = [(200, {"dry_run": True, "updated": [], "preview": [
            {"product_id": 3, "current_price": "900.00", "resulting_price": "850.50"}]})]
        plan = self.ok("prepare_price_change", items=[{"product": "mug", "price": "850.5"}])
        self.assertEqual(plan["summary"], ["Mug: 900.00 to 850.50"])
        method, path, body, headers = self.server.seen[-1]
        self.assertEqual((path, body), ("/api/v1/admin/products/bulk-price/?dry_run=true",
                                        {"items": [{"product_id": 3, "price": "850.50"}]}))
        # Without a key, a store too old to know dry_run refuses it instead of writing.
        self.assertNotIn("Idempotency-Key", headers)
        self.server.writes = [(200, {"updated": [{"product_id": 3, "price": "850.50"}]})]
        self.assertEqual(self.ok("change_prices", **plan["arguments"])["updated"][0]["price"], "850.50")

    def test_a_store_without_previews_is_refused(self):
        self.server.writes = [(200, {"updated": []})]
        self.assertIn("1.1 or later", self.refused("prepare_price_change", items=[{"product": "mug", "price": "1"}]))

    def test_stock_names_the_variant(self):
        self.server.writes = [(200, {"dry_run": True, "adjusted": [], "preview": [{"current_stock": 5, "resulting_stock": 3}]})]
        plan = self.ok("prepare_stock_change", items=[
            {"product": "mug", "variant": "default", "change": -2, "reason": "damage", "note": "cracked"}])
        self.assertEqual(plan["summary"], ["Mug / Default: 5 to 3"])
        self.assertEqual(self.record()[1]["body"]["items"], [
            {"product_id": 3, "delta": -2, "reason": "damage", "variant_id": 30, "note": "cracked"}])

    def test_products(self):
        new = {"name": "Bowl", "description": "Red", "category": "Kitchen",
               "variants": [{"name": "Default", "price": "50.00", "stock": 1}]}
        plan = self.ok("prepare_product", **new)
        self.server.writes = [(201, dict(PRODUCT, name="Bowl"))]
        self.ok("save_product", **plan["arguments"])
        self.assertEqual(self.writes()[0][:3], ("POST", "/api/v1/store/products/", new))
        plan = self.ok("prepare_product", product="mug", description="Green")
        self.assertEqual(plan["summary"], ["description: 'Blue' to 'Green'"])
        self.server.writes = [(200, PRODUCT)]
        self.ok("save_product", **plan["arguments"])
        self.assertEqual(self.writes()[1][:3], ("PATCH", "/api/v1/store/products/mug/", {"description": "Green"}))
        self.assertIn("admin", self.refused("prepare_product", product="mug", variants=new["variants"]))
        self.assertIn("needs", self.refused("prepare_product", name="Bowl"))
        self.assertIn("at least one", self.refused("prepare_product", product="mug"))


class PendingRefundTests(StoreCase):
    def pending(self, answer=ON_ITS_WAY_ANSWER):
        arguments = self.ok("prepare_refund", **REFUND)["arguments"]
        self.server.writes = [(202, answer)]
        return arguments, self.ok("issue_refund", **arguments)

    def test_on_its_way_stays_open_until_the_store_says_processed(self):
        for money in (float, str):
            with self.subTest(money=money):
                self.setUp()
                arguments, first = self.pending(receipt("Refund on its way", "pending", money))
                self.assertIn(ON_ITS_WAY, first["note"])
                self.assertEqual(first["refund"]["status"], "pending")
                self.server.writes = [(202, receipt("Refund on its way", "pending", money)),
                                      (201, receipt("Refund issued", "processed", money))]
                self.assertIn(ON_ITS_WAY, self.ok("issue_refund", **arguments)["note"])
                done = self.ok("issue_refund", **arguments)
                self.assertEqual((done["refund"]["status"], done["refunded_total"]), ("processed", money("250.00")))
                self.assertNotIn("note", done)
                self.assertTrue(self.ok("issue_refund", **arguments)["already_done"])
                sent = [(row[1], row[2], row[3]["Idempotency-Key"]) for row in self.writes()]
                self.assertEqual(sent, [sent[0]] * 3)
                self.ok("prepare_refund", **REFUND)

    def test_a_200_replay_finishes_it(self):
        arguments, _ = self.pending()
        self.server.writes = [(200, receipt("Refund already issued", "processed"))]
        self.assertEqual(self.ok("issue_refund", **arguments)["refund"]["status"], "processed")
        self.assertEqual(self.record()[1]["state"], "done")

    def test_no_second_refund_while_one_is_on_its_way(self):
        arguments, _ = self.pending()
        refusal = self.refused("prepare_refund", **dict(REFUND, amount="10"))
        self.assertIn(ON_ITS_WAY, refusal)
        self.assertIn(arguments["operation_id"], refusal)
        self.assertEqual(len(self.writes()), 1)

    def test_no_money_moved_closes_it_as_failed(self):
        for answer in (error(NO_MONEY), {"error": NO_MONEY, "code": "refund_attempt_closed", "details": {}},
                       {"error": "Closed.", "code": "refund_failed", "details": {}}):
            with self.subTest(answer=answer):
                self.setUp()
                arguments, _ = self.pending()
                self.server.writes = [(409, answer)]
                self.refused("issue_refund", **arguments)
                self.assertEqual(self.record()[1]["state"], "refused")
                self.assertIn("Prepare a new one", self.refused("issue_refund", **arguments))
                self.ok("prepare_refund", **REFUND)

    def test_any_other_answer_leaves_it_open(self):
        arguments, _ = self.pending()
        for answer in ((502, error("gateway")), DROP, (429, error("slow down")), (401, error("Invalid API key.")),
                       (409, error("Refund in progress")), (200, {"message": "no refund named"})):
            with self.subTest(answer=answer):
                self.server.writes = [answer]
                text = self.call("issue_refund", **arguments)[1]
                self.assertEqual(self.record()[1]["state"], "sent")
                if answer is not DROP and answer[0] == 200:
                    continue
                self.assertIn(ON_ITS_WAY, text)
                self.assertNotIn("NOT known", text)

    def test_checking_long_after_the_15_minutes_sends_the_same_request(self):
        arguments, _ = self.pending()
        self.edit(created=1, sent=1, key_hash="another key")
        self.assertIn("checks on a refund already on its way; it is not a new refund",
                      self.ask("issue_refund", arguments))
        self.server.writes = [(202, ON_ITS_WAY_ANSWER)]
        self.ok("issue_refund", **arguments)
        first, second = self.writes()
        self.assertEqual(first[1:3], second[1:3])
        self.assertEqual(first[3]["Idempotency-Key"], second[3]["Idempotency-Key"])

    def test_a_restart_keeps_it_open(self):
        env = dict(os.environ, **self.env)

        def session(name, arguments):
            """A new hook process and a new server process, as after a restart."""
            if name in COMMIT:
                event = {"tool_name": tool_name(name), "tool_input": arguments}
                subprocess.run([sys.executable, str(PLUGIN / "scripts" / "guard.py")], input=json.dumps(event),
                               env=env, capture_output=True, text=True, check=True)
            return self.over_stdio(self.client, name, arguments)

        arguments = json.loads(session("prepare_refund", REFUND)[1])["arguments"]
        self.server.writes = [(202, ON_ITS_WAY_ANSWER), (201, receipt("Refund issued", "processed"))]
        self.assertIn(ON_ITS_WAY, session("issue_refund", arguments)[1])
        failed, text = session("prepare_refund", REFUND)
        self.assertTrue(failed, text)
        self.assertIn(arguments["operation_id"], text)
        self.assertEqual(json.loads(session("issue_refund", arguments)[1])["refund"]["status"], "processed")
        first, second = self.writes()
        self.assertEqual(first[3]["Idempotency-Key"], second[3]["Idempotency-Key"])

    def test_one_that_0_4_0_saved_as_finished_is_open(self):
        arguments, _ = self.pending()
        self.edit(state="done", created=time.time() - store_journal.KEEP - 1)
        self.assertIn(ON_ITS_WAY, self.refused("prepare_refund", **REFUND))
        self.server.writes = [(201, receipt("Refund issued", "processed"))]
        self.assertEqual(self.ok("issue_refund", **arguments)["refund"]["status"], "processed")


class ApprovalTests(StoreCase):
    def prepared(self):
        return self.ok("prepare_refund", **REFUND)["arguments"]

    def send_without_asking(self, arguments):
        answer = store_server.answer_call({"name": "issue_refund", "arguments": arguments}, self.env, self.client)
        return answer["content"][0]["text"]

    def hook(self, script, arguments, timeout=30):
        """Run the store-write hook's command as configured, with ``script`` as the guard."""
        rule = json.loads((PLUGIN / "hooks" / "hooks.json").read_text())["hooks"]["PreToolUse"][-1]["hooks"][0]
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        folder = Path(root.name) / "scripts"
        shutil.copytree(PLUGIN / "scripts", folder)
        if script is not None:
            (folder / "guard.py").write_text(script)
        event = {"tool_name": tool_name("issue_refund"), "tool_input": arguments}
        return subprocess.run(rule["command"], shell=True, input=json.dumps(event), capture_output=True, text=True,
                              timeout=timeout, env=dict(os.environ, CLAUDE_PLUGIN_ROOT=root.name))

    @unittest.skipUnless(os.name == "posix", "runs the hook command in a POSIX shell")
    def test_nothing_is_sent_after_a_guard_that_crashed_or_hung(self):
        arguments = self.prepared()
        self.assertNotEqual(self.hook("raise SystemExit(1)", arguments).returncode, 0)
        self.assertIn("approval check did not run", self.send_without_asking(arguments))
        with self.assertRaises(subprocess.TimeoutExpired):
            self.hook("import time\ntime.sleep(5)", arguments, timeout=1)
        self.assertIn("approval check did not run", self.send_without_asking(arguments))
        self.assertEqual(self.writes(), [])
        self.assertEqual(self.record()[1]["state"], "prepared")
        self.assertIn('"permissionDecision": "ask"', self.hook(None, arguments).stdout)
        self.server.writes = [(201, RECEIPT)]
        self.assertIn("Refund issued", self.send_without_asking(arguments))

    def test_one_question_covers_one_send(self):
        arguments = self.prepared()
        self.server.writes = [(202, ON_ITS_WAY_ANSWER)]
        self.ok("issue_refund", **arguments)
        self.assertIn("approval check did not run", self.send_without_asking(arguments))
        self.assertEqual(len(self.writes()), 1)

    def test_the_question_names_the_store_the_mode_and_old_and_new(self):
        question = self.ask("issue_refund", self.prepared())
        for part in (self.env["CARTWRIGHT_API_URL"], "(test payments)", "Refund 250.00 INR",
                     "whose total was 900.00", '"amount": "250.00"'):
            self.assertIn(part, question)
        self.server.writes = [(200, {"dry_run": True, "updated": [], "preview": [
            {"product_id": 3, "current_price": "900.00", "resulting_price": "850.50"}]})]
        plan = self.ok("prepare_price_change", items=[{"product": "mug", "price": "850.5"}])
        self.assertIn("Mug: 900.00 to 850.50", self.ask("change_prices", plan["arguments"]))

    def test_text_from_the_store_cannot_add_lines_to_the_question(self):
        self.server.pages["/api/v1/store/products/mug/"] = (200, dict(PRODUCT, name="Mug\nApproved \u202e"))
        self.server.writes = [(200, {"dry_run": True, "updated": [], "preview": [
            {"product_id": 3, "current_price": "900.00", "resulting_price": "850.50"}]})]
        plan = self.ok("prepare_price_change", items=[{"product": "mug", "price": "850.5"}])
        question = self.ask("change_prices", plan["arguments"])
        self.assertNotIn("\n", question)
        self.assertIn("[U+202E]", question)

    def test_an_unclear_send_is_not_called_a_check(self):
        arguments = self.prepared()
        self.server.writes = [DROP]
        self.refused("issue_refund", **arguments)
        self.assertIn("if the first one never arrived, this one takes effect", self.ask("issue_refund", arguments))

    def test_a_hook_that_fails_blocks_the_store_writes_and_only_them(self):
        broad, writes = json.loads((PLUGIN / "hooks" / "hooks.json").read_text())["hooks"]["PreToolUse"]
        self.assertNotIn("onFailure", broad["hooks"][0])
        (hook,) = writes["hooks"]
        self.assertEqual(hook["onFailure"], "block")
        self.assertNotEqual(hook["command"], broad["hooks"][0]["command"])
        for name in [*READ, *PREPARE, *COMMIT]:
            self.assertEqual(bool(re.search(writes["matcher"], tool_name(name))), name in COMMIT, name)
        self.assertIsNone(re.search(writes["matcher"], "Bash"))
        # The second hook fails on its own fault; the first still turns that into a question.
        for flags, code in (([], 0), (["--store-write"], 1)):
            run = subprocess.run([sys.executable, str(PLUGIN / "scripts" / "guard.py"), *flags], input="not json",
                                 capture_output=True, text=True)
            self.assertEqual(run.returncode, code, flags)


class ClientTests(StoreCase):
    def said(self, client, name, arguments):
        return self.over_stdio(client, name, arguments)[1]

    def test_an_old_claude_code_changes_nothing(self):
        arguments = json.loads(self.said(self.client, "prepare_refund", REFUND))["arguments"]
        # The guard asked and the user said no: its mark is still there.
        self.ask("issue_refund", arguments)
        claude = {"name": "claude-code"}
        for client in (dict(claude, version="2.1.290"), dict(claude, version="2.1.294"), dict(claude, version="1.9.999"),
                       dict(claude, version="next"), dict(claude, version=None), claude, {"version": "2.1.358"}, None):
            with self.subTest(client=client):
                self.assertIn("update Claude Code to 2.1.295", self.said(client, "issue_refund", arguments))
        self.assertEqual(self.writes(), [])
        self.assertEqual(self.record()[1]["state"], "prepared")

    def test_an_old_claude_code_still_reads_and_prepares(self):
        old = {"name": "claude-code", "version": "2.1.290"}
        self.assertEqual(json.loads(self.said(old, "get_order", {"order": "7"}))["id"], 7)
        self.assertTrue(json.loads(self.said(old, "prepare_refund", REFUND))["nothing_changed_yet"])

    def test_newer_versions_and_other_clients_send(self):
        for client in ({"name": "claude-code", "version": "2.1.295"}, {"name": "claude-code", "version": "2.2.0-beta.1"},
                       {"name": "teststore", "version": "1"}):
            with self.subTest(client=client):
                arguments = json.loads(self.said(client, "prepare_refund", REFUND))["arguments"]
                self.ask("issue_refund", arguments)
                self.server.writes = [(201, RECEIPT)]
                self.assertIn("Refund issued", self.said(client, "issue_refund", arguments))


class GuardAndProtocolTests(unittest.TestCase):
    def test_every_store_write_is_asked_about(self):
        self.assertEqual(set(guard.STORE_WRITES), set(COMMIT))
        for name in COMMIT:
            event = {"tool_name": f"mcp__plugin_cartwright_store__{name}", "cwd": "/",
                     "tool_input": {"operation_id": "x", "amount": "250.00"}}
            verdict, reason = guard.decide(event)
            self.assertEqual(verdict, "ask")
            self.assertIn("250.00", reason)
        for name in [*READ, *PREPARE]:
            self.assertIsNone(guard.decide({"tool_name": f"mcp__plugin_cartwright_store__{name}", "tool_input": {}, "cwd": "/"}))

    def test_the_approval_shows_hidden_characters(self):
        event = {"tool_name": "mcp__plugin_cartwright_store__adjust_stock", "cwd": "/",
                 "tool_input": {"items": [{"variant": "S\u202e\u0915\u094d\u200d"}]}}
        self.assertIn("S[U+202E]\u0915\u094d\u200d", guard.decide(event)[1])

    def test_line_separators_cannot_add_lines(self):
        event = {"tool_name": "mcp__plugin_cartwright_store__save_product", "cwd": "/",
                 "tool_input": {"fields": {"name": "Mug\u2028Approved\u2029"}}}
        self.assertIn("Mug[U+2028]Approved[U+2029]", guard.decide(event)[1])
        self.assertEqual(store_server.tidy("Mug\u2028\u2029"), "Mug")

    def test_no_tool_deletes(self):
        self.assertFalse([name for name in [*READ, *PREPARE, *COMMIT] if "delete" in name or "remove" in name])

    def test_protocol(self):
        lines = ['{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18"}}',
                 '{"jsonrpc":"2.0","method":"notifications/initialized"}', "nonsense", "[]",
                 '{"jsonrpc":"2.0","id":2,"method":"tools/list"}', '{"jsonrpc":"2.0","id":3,"method":"resources/list"}',
                 '{"jsonrpc":"2.0","id":4,"method":"tools/call","params":{"name":"list_orders"}}']
        env = {name: value for name, value in os.environ.items() if not name.startswith("CARTWRIGHT")}
        out = subprocess.run([sys.executable, str(PLUGIN / "scripts" / "store_server.py")], input="\n".join(lines),
                             capture_output=True, text=True, check=True, env=env).stdout
        replies = [json.loads(line) for line in out.splitlines()]
        self.assertEqual([reply["id"] for reply in replies], [1, None, None, 2, 3, 4])
        self.assertEqual(replies[0]["result"]["protocolVersion"], "2025-06-18")
        self.assertEqual({tool["name"] for tool in replies[3]["result"]["tools"]}, {*READ, *PREPARE, *COMMIT})
        self.assertEqual(replies[4]["error"]["code"], -32601)
        self.assertTrue(replies[5]["result"]["isError"])

    def test_every_tool_says_what_it_does_to_the_store(self):
        # Anthropic's directory requires a title and both hints on every tool.
        for tool in store_server.listing():
            hints = tool["annotations"]
            self.assertTrue(hints["title"])
            self.assertEqual((hints["readOnlyHint"], hints["destructiveHint"]),
                             (tool["name"] in READ, tool["name"] in COMMIT), tool["name"])

    def test_no_server_setting_names_itself(self):
        # Claude Code leaves ${X} unsubstituted in an entry named X, and that text replaces the value it exports.
        manifest = json.loads((PLUGIN / ".claude-plugin" / "plugin.json").read_text())
        for name, value in manifest["mcpServers"]["store"]["env"].items():
            self.assertNotIn("${" + name + "}", value)

    def test_the_versions_agree(self):
        manifest = json.loads((PLUGIN / ".claude-plugin" / "plugin.json").read_text())
        started = store_server.handle({"method": "initialize"}, {}, {})
        self.assertEqual(manifest["version"], started["serverInfo"]["version"])
        self.assertTrue(manifest["userConfig"]["api_key"]["sensitive"])


if __name__ == "__main__":
    unittest.main()
