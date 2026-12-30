---
name: extend
description: Add a feature, adapter, endpoint or app to Cartwright following its own rules. Use when changing Cartwright code.
---

# Extend Cartwright

Read first: `backend/docs/conventions.md` (binding), `CONTRIBUTING.md`, and "How to plug in" and
"How to extend" in `INTEGRATION.md`.

Prefer a seam over editing the core:
- Payment gateway: implement `ProviderAdapter` (`backend/orders/provider.py`), set `PAYMENT_PROVIDER_ADAPTER`.
- Courier: implement `ShippingAdapter` (`backend/shipping/provider.py`), listed in `SHIPPING_PROVIDER_ADAPTERS`.
- React to order events: `orders.lifecycle.register_lifecycle_hook`, from your own `AppConfig.ready()`.
  Hooks run after commit, cannot veto, and must be idempotent.
- Email: enqueue through `common.notifications`.
- New domain: a new Django app under `backend/`.

Guards:
- Say the plan and the files before editing. Ask when the behaviour is a business decision
  (prices, tax, refunds, stock, retention, permissions).
- Money, payment, stock, coupon, auth and migration changes: get an explicit yes first, keep
  `Decimal`, `transaction.atomic()`, `select_for_update()` and the documented lock order.
- Never accept amounts from the client. Never weaken a fail-closed check or delete a test to pass.
- Done means: tests on PostgreSQL, `makemigrations --check`, ruff, mypy, and the OpenAPI file
  regenerated when the API changed (commands in `CONTRIBUTING.md`). Report what was not run.
