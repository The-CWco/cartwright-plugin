---
name: deploy
description: Deploy or upgrade Cartwright on a server safely. Use for production, staging, a VPS, releases, upgrades, rollback, backups or TLS.
---

# Deploy Cartwright

Sources, read before acting: `INSTALL.md` ("A real deployment", "Upgrading", backups) and
`backend/docs/deploy-runbook.md` (TLS, proxies, rollback, restore) in the checkout.

Ask first, do not choose for the user: which server, which hostname, which proxy or TLS setup,
which mail provider, which release tag. Ask again before each step that changes a server.

1. Licence: commercial or client use may need a commercial licence. Point to `LICENSING.md` once.
2. Server: Linux with Docker Compose. Work there only after the user says so.
3. `./scripts/init.sh --production` writes `.env` and lists what is missing. It refuses a trial `.env`.
   The user fills the values (`/cartwright:keys`) and backs `.env` up off the server.
4. TLS proxy in front of `127.0.0.1:8000`; set `NUM_PROXIES` to the real number of proxies.
   Never publish Redis or PostgreSQL.
5. Upgrade only: back up and run the restore drill first. Both need an absolute `BACKUP_DIR`:
   `BACKUP_DIR=<dir> ./scripts/backup.sh`, then `BACKUP_DIR=<dir> ./scripts/restore-drill.sh`.
6. Release with `bash scripts/release.sh`. `docker compose up` alone never migrates.
7. Then: superuser and MFA (the user), `seed_shipping_methods`, gateway webhook, `/cartwright:check`.
8. The storefront in `frontend/` deploys separately; the backend stack does not serve it.
