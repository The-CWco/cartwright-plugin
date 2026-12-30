---
name: check
description: "Check a Cartwright install or change: health, config, services, tests. Use when something fails or before going live."
---

# Check Cartwright

Read-only first. Run, from anywhere:

    python3 "${CLAUDE_PLUGIN_ROOT}/scripts/doctor.py" <checkout> [--url https://api.example.com]

It reports key names and states, never values. Then as needed:
- `docker compose ps`, `docker compose logs --tail 100 backend worker beat` (logs can hold personal
  data; quote only the lines that matter, redacted).
- `bash scripts/security_smoke.sh <base-url>`: always give the URL of the user's own server. Without
  one it probes the maintainer's live test server.
- Code changes: the test commands in `CONTRIBUTING.md` (PostgreSQL), from `backend/`.
- Money health: `backend/docs/held-payments.md`.

Report what was checked, what failed and what was not checked. Propose a fix; do not apply one
that changes data or a running server without a yes. A defect in Cartwright itself: `/cartwright:bug`.
