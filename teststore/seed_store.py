"""What the store tools cannot make: a staff member with an API key, and customers' orders.

Runs inside the test store through ``manage.py shell``.
"""

import secrets
from decimal import Decimal

from accounts import api_keys
from accounts.models import TOTPDevice
from common import totp
from common.roles import KEY_SCOPES, ROLE_ADMIN, sync_role_groups
from django.conf import settings
from django.contrib.auth.models import User
from django.db import transaction
from django.utils import timezone
from orders.checkout.writer import generate_order_number
from orders.inventory import commit_order_sale
from orders.models import Order, OrderItem
from orders.state import payment_for_status
from products.models import ProductVariant

if settings.PAYMENT_PROVIDER_ADAPTER != "fake_gateway.FakeGateway":
    raise SystemExit("This is not the plugin's test store.")

# (product, quantity) for each order, and whether it was paid.
ORDERS = [
    ([("Blue mug", 2)], True),
    ([("Canvas tote", 1), ("Field notebook", 3)], True),
    ([("Desk lamp", 1)], True),
    ([("Wool throw", 1), ("Blue mug", 1)], True),
    ([("Beeswax candle", 1)], True),
    ([("Desk lamp", 2)], False),
    ([("Field notebook", 1)], False),
]


def make_key():
    user = User.objects.create_user("teststore", "teststore@example.com", secrets.token_urlsafe(24), is_staff=True)
    user.groups.add(sync_role_groups()[ROLE_ADMIN])
    TOTPDevice.objects.create(user=user, secret=totp.generate_secret(), enabled=True, confirmed_at=timezone.now())
    _, key = api_keys.create_key(user, "plugin test store", scopes=sorted(KEY_SCOPES),
                                    refund_limit=Decimal("5000"), refund_daily_limit=Decimal("20000"))
    print(key)


@transaction.atomic
def make_orders():
    customer = User.objects.create_user("customer", "customer@example.com", None)
    for number, (lines, paid) in enumerate(ORDERS, 1):
        rows = [(ProductVariant.objects.filter(product__name=name).earliest("pk"), quantity)
                for name, quantity in lines]
        order = Order.objects.create(
            user=customer, order_number=generate_order_number(), currency="INR",
            total_amount=sum(variant.price * quantity for variant, quantity in rows),
            full_name="Test Customer", phone="9999999999", address="1 Test Street", city="Pune",
            state="Maharashtra", pincode="411001",
        )
        for variant, quantity in rows:
            OrderItem.objects.create(
                order=order, product=variant.product, variant=variant, product_name=variant.product.name,
                variant_name=variant.name, sku=variant.sku or "", price=variant.price, quantity=quantity,
                subtotal=variant.price * quantity, currency="INR",
            )
        if paid:
            # What a captured payment does: takes the stock, then marks the order.
            commit_order_sale(order)
            order.status = "confirmed"
            order.payment_status = payment_for_status(order.status)
            order.razorpay_payment_id = f"pay_teststore{number}"
            order.paid_at = timezone.now()
            order.save(update_fields=["status", "payment_status", "razorpay_payment_id", "paid_at"])
