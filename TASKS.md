# TASKS.md

## Completed (MVP)
- [x] PostgreSQL schema & Alembic migration (`001_initial_schema`)
- [x] Fernet token encryption at rest & HTTP Basic Auth with rate limiting
- [x] Resilient HTTPX client (`429`, `Retry-After`, exponential backoff, error classification)
- [x] Google Ads v18 & Meta Marketing API v21.0 connectors
- [x] HubSpot v3 & Pipedrive v1 bidirectional CRM sync with conflict & loop prevention
- [x] Deterministic B2B lead enrichment & scoring + optional LLM hook
- [x] Live integration with `marketing-data-warehouse` `POST /api/etl/json`
- [x] Lightweight Jinja2 admin UI on `127.0.0.1:3006`
- [x] Pytest suite (8 tests) & deployment verification script

## Deferred
- [ ] Live OAuth authorization against production Google/Meta/HubSpot/Pipedrive accounts
- [ ] Dedicated `/api/etl/crm` endpoint in `marketing-data-warehouse`
