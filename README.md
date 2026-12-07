# MarTech API Connectors & CRM Automation

Reusable advertising API connectors (Google Ads `v26`, Meta Marketing API `v27.0`), bidirectional CRM synchronization (HubSpot `v3`, Pipedrive `v1`), and deterministic/LLM-assisted B2B lead enrichment integrated with `marketing-data-warehouse`.

> Demonstration runs use `synthetic_mock` HTTPX `MockTransport` fixtures. Live external account verification requires real OAuth2 credentials and authorized ad/CRM accounts. No local LLM inference endpoint was active during verification; LLM enrichment was verified via mock `/chat/completions` responses with deterministic fallback.

![Connectors Admin Dashboard](docs/screenshots/connectors-admin.png)

## Architecture

- **Connectors**: `app/connectors/google_ads.py`, `app/connectors/meta_ads.py`, `app/connectors/crm.py`, `app/connectors/fixtures.py`.
- **Resilient HTTP (`app/http_client.py`)**: `HTTP 429` + `Retry-After`, bounded exponential backoff, timeouts, retryable vs permanent error classification.
- **Security (`app/crypto.py`, `app/security.py`)**: Fernet token encryption at rest, HTTP Basic Auth with per-IP rate limiting, isolated Docker network (`connectors_net`), loopback-only app port (`127.0.0.1:3006`).
- **Lead Enrichment (`app/enrichment.py`)**: Company normalization, industry classification, deterministic B2B scoring & routing, optional OpenAI-compatible LLM assist.
- **Warehouse Integration (`app/warehouse_client.py`)**: Pushes normalized campaign metrics to `marketing-data-warehouse` `POST /api/etl/json`.

## Quick Start

```bash
cp .env.example .env
# Set ADMIN_PASSWORD, TOKEN_ENCRYPTION_KEY, and WAREHOUSE_ADMIN_USERNAME/PASSWORD
docker compose up -d --build
docker compose exec -T app alembic upgrade head
```

Visit **http://127.0.0.1:3006**.

## Testing

```bash
docker compose exec -T app pytest -v
```

## Known Limitations

- Verified against synthetic `MockTransport` provider fixtures and a real local `marketing-data-warehouse` instance; live Google/Meta/HubSpot/Pipedrive accounts were not connected.
- `marketing-data-warehouse` exposes `POST /api/etl/json` for campaign metrics; CRM contact/deal state is persisted in `martech-api-connectors` PostgreSQL until a dedicated warehouse `/api/etl/crm` endpoint is added.
- No open-source license selected; all rights reserved by the owner.
