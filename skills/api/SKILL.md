---
name: api
description: Look up Cartwright's API contract (endpoints, request and response schemas) from the checkout's generated OpenAPI file.
---

# API contracts

Never write a route or field from memory. Read it from the user's own version:

    python3 "${CLAUDE_PLUGIN_ROOT}/scripts/api.py" <checkout>                  # all operations
    python3 "${CLAUDE_PLUGIN_ROOT}/scripts/api.py" <checkout> orders/checkout  # one path
    python3 "${CLAUDE_PLUGIN_ROOT}/scripts/api.py" <checkout> schema <Name>    # a schema it references

Source: `backend/docs/openapi.yaml`, generated from the code. Permissions, transactions and
idempotency are not in it: `backend/docs/api-contract.md` is authoritative for those. If schema and
behaviour disagree, say so and offer `/cartwright:bug`. A typed client should be generated from the
file, not hand-written.
