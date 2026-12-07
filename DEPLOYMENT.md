# DEPLOYMENT.md

1. Copy `.env.example` to `.env` and set `ADMIN_PASSWORD`, `TOKEN_ENCRYPTION_KEY` (32-byte url-safe base64 Fernet key), and `WAREHOUSE_ADMIN_USERNAME` / `WAREHOUSE_ADMIN_PASSWORD`.
2. Build and start:
   ```bash
   docker compose up -d --build
   docker compose exec -T app alembic upgrade head
   ```
3. Verify:
   ```bash
   docker compose exec -T -e ADMIN_USERNAME=admin -e ADMIN_PASSWORD=<pass> app python scripts/verify_deployment.py http://127.0.0.1:3006
   ```
