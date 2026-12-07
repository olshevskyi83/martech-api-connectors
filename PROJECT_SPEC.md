# PROJECT_SPEC.md

## Scope
- **Google Ads Connector**: OAuth2 `refresh_token` flow + GAQL paginated `googleAds:search`.
- **Meta Marketing Connector**: `fb_exchange_token` long-lived token exchange + cursor-paginated `/insights`.
- **CRM Connectors (HubSpot & Pipedrive)**: Incremental pull, bidirectional push, timestamp-based conflict resolution, and `payload_hash` loop prevention.
- **B2B Lead Enrichment**: Deterministic scoring (`hot`/`warm`/`cold`) + routing (`enterprise_ae`/`sdr_inbound`/`nurture_sequence`) with optional OpenAI-compatible LLM assist.
- **Warehouse Compatibility**: Pushes normalized `CampaignMetricRow` arrays to `marketing-data-warehouse` `POST /api/etl/json`. A dedicated `/api/etl/crm` endpoint in `marketing-data-warehouse` is documented as a future enhancement.
