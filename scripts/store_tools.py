"""The store tools: reads, and writes in two steps.

``prepare_*`` reads the store, saves the exact request and returns a summary.
The second tool sends that saved request, and only if the readable values it is
given (what the approval prompt shows) equal the saved ones.
"""

import hashlib
import json
import re
import time
from decimal import Decimal

from store_api import NotSent, Refused, StoreError, Unknown
from store_journal import RESEND_WITHIN, SEND_WITHIN

NEXT_STEP = {"pending": "confirmed", "confirmed": "shipped", "shipped": "delivered"}
REFUNDABLE = ("captured", "partially_refunded")
ON_ITS_WAY = "A refund on its way is not paid yet: do not refund the order again."
REASONS = ["restock", "correction", "damage", "returned", "sale", "other"]

ORDER_ROW = ("id", "order_number", "status", "payment_status", "fulfilment_status", "payment_method",
             "total_amount", "currency", "created_at")
ORDER_MORE = ("coupon", "discount_amount", "shipping_method", "shipping_amount", "tax_amount", "paid_at",
              "shipped_at", "delivered_at", "cancelled_at", "refunded_at")
ITEM = ("product_name", "variant_name", "sku", "quantity", "price", "subtotal")
PRODUCT_ROW = ("id", "name", "slug", "category", "price", "stock")
VARIANT = ("id", "name", "sku", "price", "stock", "is_active")


def pick(row, names):
    return {name: row[name] for name in names if row.get(name) is not None}


def order_view(order, more=False):
    # Never the customer's name, contact details or address.
    view = pick(order, ORDER_ROW + (ORDER_MORE if more else ()))
    view["items"] = [pick(item, ITEM) for item in order["items"]] if more else len(order["items"])
    return view


def product_view(product, more=False):
    view = pick(product, PRODUCT_ROW + (("description",) if more else ()))
    view["variants"] = [pick(row, VARIANT) for row in product["variants"]] if more else len(product["variants"])
    return view


def page_view(answer, view):
    head = {name: answer[name] for name in ("count", "current_page", "total_pages")}
    return dict(head, results=[view(row) for row in answer["results"]])


def named(order):
    return order.get("order_number") or str(order["id"])


class Tools:
    def __init__(self, store, journal):
        self.store, self.journal = store, journal

    # Reads

    def list_orders(self, **filters):
        return page_view(self.store.get("admin/orders/", **filters), order_view)

    def get_order(self, order):
        return order_view(self._order(order), more=True)

    def list_products(self, in_stock=None, **filters):
        if in_stock:
            filters["in_stock"] = "true"
        return page_view(self.store.get("store/products/", **filters), product_view)

    def get_product(self, product):
        return product_view(self._product(product), more=True)

    def _order(self, ref):
        if ref.isdigit():
            return self.store.get(f"admin/orders/{ref}/")
        for row in self.store.get("admin/orders/", q=ref)["results"]:
            if (row.get("order_number") or "").lower() == ref.lower():
                return row
        raise StoreError(f"There is no order {ref}.")

    def _product(self, slug):
        return self.store.get(f"store/products/{slug}/")

    # First step of a write

    def prepare_refund(self, order, amount, reason):
        found = self._order(order)
        amount = f"{Decimal(amount):.2f}"
        if Decimal(amount) == 0:
            raise StoreError("A refund needs an amount above zero.")
        if found["payment_status"] not in REFUNDABLE:
            raise StoreError(f"Order {named(found)} has no refundable payment: it is '{found['payment_status']}'.")
        if Decimal(amount) > Decimal(found["total_amount"]):
            raise StoreError(f"{amount} is more than the order's total of {found['total_amount']}.")
        return self._prepare(
            "issue_refund", [str(found["id"])], "POST", f"admin/orders/{found['id']}/refund/",
            {"amount": amount, "reason": reason},
            {"order_number": named(found), "amount": amount, "currency": found["currency"], "reason": reason},
            f"Refund {amount} {found['currency']} on order {named(found)}, whose total was {found['total_amount']}."
            + (" Part of it was refunded before." if found["payment_status"] == "partially_refunded" else ""),
        )

    def prepare_fulfil(self, order, to_status):
        found = self._order(order)
        following = NEXT_STEP.get(found["status"])
        if to_status != following:
            step = f"its next step is '{following}'" if following else "it has no next step"
            raise StoreError(f"Order {named(found)} is '{found['status']}' and {step}, so it cannot move to "
                             f"'{to_status}'.")
        return self._prepare(
            "fulfill_order", [str(found["id"])], "POST", f"admin/orders/{found['id']}/fulfill/",
            {"to_status": to_status}, {"order_number": named(found), "to_status": to_status},
            f"Move order {named(found)} from '{found['status']}' to '{to_status}'. The customer may be notified.",
        )

    def prepare_cancel(self, order):
        found = self._order(order)
        if found["payment_status"] in REFUNDABLE:
            raise StoreError(f"Order {named(found)} is paid, so it is refunded, not cancelled.")
        return self._prepare(
            "cancel_order", [str(found["id"])], "POST", f"admin/orders/{found['id']}/cancel/", {},
            {"order_number": named(found)},
            f"Cancel order {named(found)} ({found['total_amount']} {found['currency']}, '{found['status']}', "
            f"payment '{found['payment_status']}'). This cannot be undone. The customer may be notified.",
        )

    def prepare_price_change(self, items):
        found = [self._product(item["product"]) for item in items]
        body = {"items": [{"product_id": row["id"], "price": f"{Decimal(item['price']):.2f}"}
                          for row, item in zip(found, items)]}
        preview = self.store.dry_run("admin/products/bulk-price/", body)
        return self._prepare(
            "change_prices", [row["slug"] for row in found], "POST", "admin/products/bulk-price/", body,
            {"items": [{"product": row["slug"], "price": line["price"]} for row, line in zip(found, body["items"])]},
            [f"{row['name']}: {line['current_price']} to {line['resulting_price']}"
             for row, line in zip(found, preview)],
        )

    def prepare_stock_change(self, items):
        found = [self._product(item["product"]) for item in items]
        lines, confirm = [], []
        for row, item in zip(found, items):
            line = {"product_id": row["id"], "delta": item["change"], "reason": item["reason"]}
            shown = {"product": row["slug"], "change": item["change"], "reason": item["reason"]}
            if "variant" in item:
                match = [v for v in row["variants"] if v["name"].lower() == item["variant"].lower()]
                if not match:
                    raise StoreError(f"{row['name']} has no variant '{item['variant']}'.")
                line["variant_id"] = match[0]["id"]
                shown["variant"] = match[0]["name"]
            if "note" in item:
                line["note"] = shown["note"] = item["note"]
            lines.append(line)
            confirm.append(shown)
        body = {"items": lines}
        preview = self.store.dry_run("admin/products/bulk-stock/", body)
        return self._prepare(
            "adjust_stock", [row["slug"] for row in found], "POST", "admin/products/bulk-stock/", body,
            {"items": confirm},
            [f"{row['name']}{' / ' + shown['variant'] if 'variant' in shown else ''}: "
             f"{line['current_stock']} to {line['resulting_stock']}"
             for row, shown, line in zip(found, confirm, preview)],
        )

    def prepare_product(self, product=None, **fields):
        if product is None:
            missing = [name for name in ("name", "description", "category", "variants") if name not in fields]
            if missing:
                raise StoreError(f"A new product needs {', '.join(missing)}.")
            return self._prepare(
                "save_product", [f"new:{fields['name'].lower()}"], "POST", "store/products/", fields,
                {"action": "create", "product": fields["name"], "fields": fields},
                f"Create the product '{fields['name']}'. It is on sale as soon as it is saved.",
            )
        if "variants" in fields:
            # The API replaces the whole set, and may not show this key every row in it.
            raise StoreError("Variants of an existing product are changed in the store's admin. For the price or "
                             "stock use prepare_price_change or prepare_stock_change.")
        if not fields:
            raise StoreError("Name at least one field to change.")
        found = self._product(product)
        return self._prepare(
            "save_product", [found["slug"]], "PATCH", f"store/products/{found['slug']}/", fields,
            {"action": "update", "product": found["slug"], "fields": fields},
            [f"{name}: {found.get(name)!r} to {value!r}" for name, value in fields.items()],
        )

    def _prepare(self, tool, targets, method, path, body, confirm, summary):
        with self.journal.locked():
            stuck = self.journal.unfinished(self.store.base, tool, targets)
            if stuck:
                again = json.dumps(dict(stuck["confirm"], operation_id=stuck["id"]))
                if "result" in stuck:
                    raise StoreError(f"{ON_ITS_WAY} To check on it, call {tool} with exactly these values, which "
                                     f"sends the same request again: {again}")
                raise StoreError(
                    "An earlier request like this was sent and its outcome is not known, so a new one could do it "
                    f"twice. Call {tool} again with exactly these values, which resends it safely: {again}"
                )
            record = self.journal.create(store=self.store.base, mode=self.store.mode, key_hash=self._key_hash(),
                                         kind=tool, targets=targets, method=method, path=path, body=body,
                                         confirm=confirm, summary=summary)
        return {
            "nothing_changed_yet": True,
            "store": f"{self.store.base} ({self.store.mode} payments)",
            "summary": summary,
            "next": f"Show the user the summary. If they agree, call {tool} within 15 minutes with exactly "
                    "these arguments.",
            "arguments": dict(confirm, operation_id=record["id"]),
        }

    def _key_hash(self):
        return hashlib.sha256(self.store.key.encode()).hexdigest()[:16]

    # Second step of a write

    def commit(self, tool, operation_id, **confirm):
        # Held while sending too: a second call then finds how the first one ended.
        with self.journal.locked():
            return self._commit(tool, operation_id, confirm)

    def _commit(self, tool, operation_id, confirm):
        record = self.journal.load(operation_id)
        if record["kind"] != tool or record["store"] != self.store.base:
            raise StoreError(f"That operation was prepared for {record['kind']} on {record['store']}, not for this.")
        if confirm != record["confirm"]:
            raise StoreError("These values differ from the prepared ones, so nothing was sent. Prepared: "
                             + json.dumps(record["confirm"]))
        if record["state"] == "done":
            return dict(record["result"], already_done=True)
        if record["state"] == "refused":
            raise StoreError("The store refused this operation. Prepare a new one.")
        if record["state"] == "replaced":
            raise StoreError("A newer one was prepared for the same thing, so this one was not sent. Use the newer one.")
        self._check_age(record)
        # A guard that is switched off, or not this plugin's host, must not leave the send unasked.
        if not self.journal.take_asked(operation_id):
            raise StoreError("The plugin's approval check did not run for this call, so nothing was sent. The user "
                             "looks at 'Guard' in the plugin's README, then call this again.")
        first = record["state"] == "prepared"
        # Saved before sending: a crash from here on leaves "sent", never "prepared".
        record.update(state="sent", sent=record.get("sent") or time.time())
        self.journal.save(record)
        try:
            answer = self.store.write(record["method"], record["path"], record["body"], record["key"])
        except (NotSent, Refused) as error:
            self._settle_refusal(record, error, first)
            if record["state"] == "sent":
                raise StoreError(f"{error} {self._still_open(record)}") from None
            raise
        except Unknown as error:
            raise StoreError(f"{error} {self._still_open(record)}") from None
        record["result"] = self._result(tool, answer)
        # A refund is paid only once the store says processed; until then the operation stays open.
        paid = tool != "issue_refund" or record["result"]["refund"].get("status") == "processed"
        if paid:
            record["state"] = "done"
        self.journal.save(record)
        if paid:
            return record["result"]
        return dict(record["result"], note=f"{ON_ITS_WAY} To check on it, call {tool} again later with the same "
                                           "arguments.")

    @staticmethod
    def _still_open(record):
        tool = record["kind"]
        if "result" in record:
            return f"{ON_ITS_WAY} Call {tool} again later with the same arguments to check on it."
        return (f"It is NOT known whether this took effect. Do not prepare it again: call {tool} again with the same "
                "arguments, a little later, which cannot do it twice.")

    def _check_age(self, record):
        if record["state"] == "prepared":
            if time.time() - record["created"] > SEND_WITHIN or record["key_hash"] != self._key_hash():
                raise StoreError("This was prepared more than 15 minutes ago or with another API key, and was never "
                                 "sent. Prepare it again.")
        # A refund keeps its key for good; every other key belongs to one person and is forgotten in time.
        elif record["kind"] != "issue_refund" and (
            time.time() - record["sent"] > RESEND_WITHIN or record["key_hash"] != self._key_hash()
        ):
            raise StoreError("This was sent earlier with an unknown outcome, and is now too old or the API key has "
                             "changed, so resending could do it twice. The user checks it in the store's admin: see "
                             "'Unknown outcome' in the plugin's README.")

    def _settle_refusal(self, record, error, first):
        if first:
            undecided = isinstance(error, NotSent) or error.undecided
            record["state"] = "prepared" if undecided else "refused"
        elif isinstance(error, Refused) and not error.undecided and (
            # A refund that failed may still be in progress unless the store says otherwise.
            record["kind"] != "issue_refund" or error.moved_nothing
        ):
            record["state"] = "refused"
        else:
            return
        if record["state"] == "prepared":
            record.pop("sent")
        self.journal.save(record)

    @staticmethod
    def _result(tool, answer):
        if tool == "save_product":
            return product_view(answer, more=True)
        if tool == "issue_refund":
            view = pick(answer, ("message", "status", "payment_status", "refunded_total", "refundable_remaining"))
            return dict(view, refund=pick(answer.get("refund") or {}, ("id", "amount", "status")))
        return pick(answer, ("message", "status", "updated", "adjusted"))


# What each tool takes

TEXT = {"type": "string", "minLength": 1, "maxLength": 5000}
MONEY = {"type": "string", "pattern": r"^[0-9]{1,8}(\.[0-9]{1,2})?$", "description": "In the store's currency, like 249.00"}
SLUG = {"type": "string", "pattern": r"^[-a-zA-Z0-9_]{1,100}$", "description": "The product's slug, from list_products"}
ORDER = {"type": "string", "pattern": r"^[-A-Za-z0-9]{1,20}$", "description": "The order's number, or its id"}
PAGE = {"type": "integer", "minimum": 1}
STEP = {"type": "string", "enum": list(NEXT_STEP.values())}
OPERATION = {"type": "string", "pattern": "^[0-9a-f-]{36}$", "description": "From the prepare tool"}
VARIANTS = {"type": "array", "minItems": 1, "maxItems": 50, "items": {
    "type": "object", "required": ["name", "price", "stock"], "additionalProperties": False,
    "properties": {"name": TEXT, "price": MONEY, "stock": {"type": "integer", "minimum": 0}, "sku": TEXT}}}
PRODUCT_FIELDS = {"name": TEXT, "description": TEXT, "category": TEXT, "variants": VARIANTS}


def schema(required=(), **properties):
    return {"type": "object", "properties": properties, "required": list(required), "additionalProperties": False}


def rows(required, **properties):
    return {"type": "array", "minItems": 1, "maxItems": 20, "items": schema(required, **properties)}


PRICE_ROWS = rows(["product", "price"], product=SLUG, price=MONEY)
STOCK_ROWS = rows(["product", "change", "reason"], product=SLUG, variant=TEXT, note=dict(TEXT, maxLength=200),
                  change={"type": "integer", "description": "Units to add, or negative to remove"},
                  reason={"type": "string", "enum": REASONS})
FILTER = {"type": "string", "pattern": "^[a-z_]{1,30}$"}
WHEN = {"type": "string", "pattern": r"^[-0-9T:.+Z]{10,35}$", "description": "ISO 8601 with an offset"}

READ = {
    "list_orders": ("List orders, newest first. Every filter given must match.", schema(
        status=dict(FILTER, description="pending, confirmed, shipped, delivered, cancelled"),
        payment_status=dict(FILTER, description="captured, partially_refunded, refunded, cod_pending ..."),
        fulfilment_status=dict(FILTER, description="unfulfilled, partially_fulfilled, fulfilled"),
        created_after=WHEN, created_before=WHEN, q=dict(ORDER, description="Part of an order number"),
        page=PAGE, page_size=dict(PAGE, maximum=100))),
    "get_order": ("One order with its items. Customer details are left out.", schema(["order"], order=ORDER)),
    "list_products": ("List products on sale.", schema(
        search=TEXT, category=TEXT, in_stock={"type": "boolean"}, page=PAGE)),
    "get_product": ("One product on sale, with its variants.", schema(["product"], product=SLUG)),
}
PREPARE = {
    "prepare_refund": ("Prepare a refund, in full or in part. Sends no money.", schema(
        ["order", "amount", "reason"], order=ORDER, amount=MONEY, reason=dict(TEXT, maxLength=255))),
    "prepare_fulfil": ("Prepare moving an order to its next step.", schema(
        ["order", "to_status"], order=ORDER, to_status=STEP)),
    "prepare_cancel": ("Prepare cancelling an unpaid order. A paid one is refunded instead.", schema(
        ["order"], order=ORDER)),
    "prepare_price_change": ("Prepare new prices for products with one active variant.", schema(
        ["items"], items=PRICE_ROWS)),
    "prepare_stock_change": ("Prepare adding or removing stock.", schema(["items"], items=STOCK_ROWS)),
    "prepare_product": ("Prepare a new product, or with `product` a change to the name, description or category of "
                        "that one.", schema(product=SLUG, **PRODUCT_FIELDS)),
}
COMMIT = {
    "issue_refund": ("Send the prepared refund. Moves money.", schema(
        ["operation_id", "order_number", "amount", "currency", "reason"], operation_id=OPERATION, order_number=TEXT,
        amount=MONEY, currency=TEXT, reason=TEXT)),
    "fulfill_order": ("Send the prepared step.", schema(
        ["operation_id", "order_number", "to_status"], operation_id=OPERATION, order_number=TEXT, to_status=STEP)),
    "cancel_order": ("Send the prepared cancellation.", schema(
        ["operation_id", "order_number"], operation_id=OPERATION, order_number=TEXT)),
    "change_prices": ("Send the prepared prices.", schema(
        ["operation_id", "items"], operation_id=OPERATION, items=PRICE_ROWS)),
    "adjust_stock": ("Send the prepared stock change.", schema(
        ["operation_id", "items"], operation_id=OPERATION, items=STOCK_ROWS)),
    "save_product": ("Send the prepared product.", schema(
        ["operation_id", "action", "product", "fields"], operation_id=OPERATION,
        action={"type": "string", "enum": ["create", "update"]}, product=TEXT, fields=schema(**PRODUCT_FIELDS))),
}


def problem(rule, value, at="arguments"):
    """What is wrong with ``value``, for the few JSON Schema words used above."""
    kinds = {"object": dict, "array": list, "string": str, "integer": int, "boolean": bool}
    if not isinstance(value, kinds[rule["type"]]) or (rule["type"] == "integer" and isinstance(value, bool)):
        return f"{at} must be of type {rule['type']}"
    if "enum" in rule and value not in rule["enum"]:
        return f"{at} must be one of: {', '.join(rule['enum'])}"
    if "pattern" in rule and not re.fullmatch(rule["pattern"], value):
        return f"{at} is not in the expected form"
    if "minimum" in rule and value < rule["minimum"] or "maximum" in rule and value > rule["maximum"]:
        return f"{at} is out of range"
    size = len(value) if rule["type"] in ("string", "array") else None
    if size is not None and not (rule.get("minLength", rule.get("minItems", 0)) <= size
                                 <= rule.get("maxLength", rule.get("maxItems", size))):
        return f"{at} is too short or too long"
    if rule["type"] == "array":
        return next(filter(None, (problem(rule["items"], row, f"{at}[{n}]") for n, row in enumerate(value))), None)
    if rule["type"] == "object":
        missing = [name for name in rule["required"] if name not in value]
        unknown = [name for name in value if name not in rule["properties"]]
        if missing or unknown:
            return f"{at}: missing {missing}, unknown {unknown}"
        return next(filter(None, (problem(rule["properties"][name], row, f"{at}.{name}")
                                  for name, row in value.items())), None)
    return None
