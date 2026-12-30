---
name: storefront-ui
description: "UI and UX guidance for storefronts and frontends built on Cartwright: catalogue, cart, checkout, order status, accounts."
---

# Storefront UI/UX

Use a design skill the user already has for visual style (for example a frontend-design skill);
this adds what Cartwright's behaviour requires. `frontend/` is a working reference.

Ask before choosing: brand, framework, design system. Do not invent copy claims, reviews,
stock urgency or prices.

- Show the server's totals, tax, shipping and discounts; never recompute money in the client.
- Stock can run out between cart and checkout (409): say which item, keep the cart.
- Checkout: guest first, few fields, correct `autocomplete` and `inputmode`, errors beside fields
  from the API's error body, disable the pay button while pending and reuse the same
  `Idempotency-Key` on retry.
- Payment has three ends: confirmed, failed, unknown. On unknown, poll the order; never tell the
  buyer to pay again.
- Give guests their order number and a way back (recovery endpoints exist).
- Rate limits answer 429: back off, do not loop.
- Design loading, empty, error and slow-network states. Keyboard reachable, visible focus,
  4.5:1 text contrast, 44px touch targets, check at 360px wide.
- Collect only needed personal data; link privacy, returns and contact pages the store wrote.
