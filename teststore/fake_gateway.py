"""A payment gateway that moves no money, for the test store only."""

import hashlib

from django.conf import settings
from orders.provider import ProviderPaymentNotFound, ProviderRefundNotFound, ProviderSignatureRejected


class FakeGateway:
    def __init__(self):
        if settings.DJANGO_ENV != "local" or settings.RAZORPAY_KEY_ID != "rzp_test_teststore":
            raise RuntimeError("FakeGateway is only for the plugin's test store.")

    def create_refund(self, payment_id, amount_minor, idempotency_key):
        # Like a real gateway: the same key is the same refund.
        return "rfnd_" + hashlib.sha256(idempotency_key.encode()).hexdigest()[:14]

    def list_refunds_for_payment(self, payment_id):
        return []

    def fetch_refund(self, payment_id, refund_id):
        raise ProviderRefundNotFound(refund_id)

    # Orders are seeded as paid, so nobody pays here.

    def create_order_intent(self, amount_minor, currency, receipt):
        return "order_" + hashlib.sha256(receipt.encode()).hexdigest()[:14]

    def verify_payment_signature(self, payload):
        raise ProviderSignatureRejected("The test store takes no payments.")

    def fetch_payment_record(self, payment_id):
        raise ProviderPaymentNotFound(payment_id)

    def verify_webhook_signature(self, raw_body, signature):
        return False
