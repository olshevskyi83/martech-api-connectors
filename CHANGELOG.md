# CHANGELOG.md

## [1.0.1] - 2026-12-07 (Stabilization & Integration Pass)
### Changed
- Upgraded Google Ads API default from sunset `v18` to supported `v26` (`https://developers.google.com/google-ads/api/docs/release-notes`) and Meta Marketing API default from `v21.0` to `v27.0` (`https://developers.facebook.com/docs/graph-api/changelog`).
- Added HubSpot and Pipedrive OAuth2 authorization URL builders, token refresh with refresh-token rotation, and HMAC-signed OAuth state validation (`GET /api/oauth/{provider}/authorize`, `GET /api/oauth/{provider}/callback`).
- Added `push_crm_to_warehouse` targeting `marketing-data-warehouse` `POST /api/etl/crm`.
- Added Meta `paging.next` host validation (`https://graph.facebook.com/`) to prevent SSRF.
- Expanded Pytest suite to 11 tests including OAuth rotation, pagination security, and LLM mock/fallback verification.

## [1.0.0] - 2026-12-07
- Initial MVP release of `martech-api-connectors`.
- Implemented Google Ads, Meta Ads, HubSpot, and Pipedrive connectors, Fernet token encryption, resilient HTTPX retry client, B2B lead enrichment, `marketing-data-warehouse` integration, Jinja2 admin UI, and Pytest suite.
