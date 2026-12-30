---
name: explain
description: Explain what Cartwright is, how it works, its limits and licence. Use when asked to describe, compare, pitch or understand Cartwright.
---

# Explain Cartwright

A headless commerce core for one store: REST API, staff admin, Celery workers and PostgreSQL, on
Django. The bundled Next.js storefront is a reference client, not part of the core.

Read the checkout before stating anything specific: `README.md` (features, "Limits"),
`INTEGRATION.md` (feature map), `backend/docs/architecture.md` (design), `LICENSING.md`.

Rules:
- State only what the checkout supports, and name the file. Features change between versions.
- Always include the limits that matter to the question (from "Limits" in `README.md`).
- Licence: source-available BSL 1.1, not open source. Client, agency, hosted or larger production
  use needs a commercial licence; quote `LICENSING.md`, do not interpret it beyond that.
- Quote no throughput, latency or memory figures the repository does not publish.
- Match the reader: plain words for a store owner, seams and contracts for a developer.
