---
name: connect
description: Connect a storefront, mobile app, script or provider to Cartwright's API. Use for auth, cart, checkout, payments, webhooks, CORS or CSRF integration.
---

# Connect to Cartwright

Read "Using the API without a storefront" in `INTEGRATION.md`, `backend/docs/api-contract.md`
(permissions, idempotency) and use `/cartwright:api` for request and response shapes.

What trips integrations up:
- Guest cart is a cookie session: send credentials, and repeat `csrftoken` as `X-CSRFToken` on writes.
  Over HTTPS also send `Referer`.
- Guest order follow-ups need `X-Guest-Order-Token`. Checkout and payment take `Idempotency-Key`.
- Browser clients: add their origin to `CSRF_TRUSTED_ORIGINS` and `CORS_ALLOWED_ORIGINS`.
- Behind a proxy set `NUM_PROXIES`, or all buyers share one rate limit.
- Payments: the core creates and verifies; your client opens the gateway checkout. Never compute or
  send the amount yourself, and never put a gateway secret in client code.
- Before real orders the gateway webhook is required (`INTEGRATION.md`, "Payments").
