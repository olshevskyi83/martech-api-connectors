# AGENTS.md

Guidelines for coding agents working on `martech-api-connectors`.

- **Stack**: Python 3.12, FastAPI, HTTPX, Pydantic, PostgreSQL 16, SQLAlchemy 2.0, Alembic, APScheduler, Cryptography (Fernet), Pytest, Docker Compose.
- **Invariants**:
  - Never log access tokens, refresh tokens, API keys, or passwords.
  - Encrypt all stored OAuth tokens with `encrypt_token` / `decrypt_token` (`app/crypto.py`).
  - Keep CRM synchronization loop-safe via `payload_hash` and `sync_origin`.
  - Never commit `.env` or `logs/`.
