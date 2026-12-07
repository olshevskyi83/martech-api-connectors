from datetime import datetime, timedelta, timezone
from decimal import Decimal
import httpx
import pytest
from sqlalchemy import select

from app.config import get_settings
from app.connectors.crm import refresh_crm_oauth_token, sync_crm_bidirectional
from app.connectors.fixtures import build_synthetic_provider_transport
from app.connectors.google_ads import fetch_google_ads_campaigns, refresh_google_oauth_token
from app.connectors.meta_ads import exchange_meta_long_lived_token, fetch_meta_insights
from app.crypto import decrypt_token, encrypt_token
from app.enrichment import deterministic_score_lead, enrich_and_score_lead
from app.http_client import PermanentApiError, request_with_retry
from app.models import ConnectorConnection, CrmRecordState, OAuthToken
from app.security import create_oauth_state, reset_auth_rate_limit, verify_oauth_state
from app.sync_service import run_connector_sync, seed_demo_connections
from app.warehouse_client import push_metrics_to_warehouse


def test_health_and_admin_auth(client, monkeypatch):
    monkeypatch.setenv("ADMIN_USERNAME", "admin")
    monkeypatch.setenv("ADMIN_PASSWORD", "ConnectorPass123!")
    get_settings.cache_clear()
    reset_auth_rate_limit()

    h = client.get("/health")
    assert h.status_code == 200
    assert h.json()["status"] == "healthy"

    assert client.get("/").status_code == 401
    assert client.get("/api/executions").status_code == 401

    ui = client.get("/", auth=("admin", "ConnectorPass123!"))
    assert ui.status_code == 200
    assert "MarTech API Connectors" in ui.text

    for _ in range(10):
        assert client.get("/api/executions", auth=("admin", "wrong")).status_code == 401
    blocked = client.get("/api/executions", auth=("admin", "wrong"))
    assert blocked.status_code == 429
    reset_auth_rate_limit()
    get_settings.cache_clear()


def test_token_encryption_at_rest():
    cipher = encrypt_token("secret-oauth-token-xyz")
    assert cipher != "secret-oauth-token-xyz"
    assert decrypt_token(cipher) == "secret-oauth-token-xyz"


def test_google_ads_oauth_refresh_and_pagination():
    transport = build_synthetic_provider_transport()
    refreshed = refresh_google_oauth_token("syn-refresh", client_id="cid", client_secret="sec", transport=transport)
    assert refreshed["access_token"] == "syn-google-refreshed-token"

    rows, _ = fetch_google_ads_campaigns("123-456-7890", refreshed["access_token"], date_from="2026-12-01", date_to="2026-12-07", workspace_slug="northstar", transport=transport)
    assert len(rows) == 2  # 2 pages
    assert rows[0]["spend"] == 94.5
    assert rows[1]["platform_code"] == "google_ads"


def test_meta_ads_token_exchange_and_pagination():
    transport = build_synthetic_provider_transport()
    exchanged = exchange_meta_long_lived_token("short-tok", app_id="aid", app_secret="asec", transport=transport)
    assert exchanged["access_token"] == "syn-meta-long-lived-token"

    rows, _ = fetch_meta_insights("act_999", exchanged["access_token"], date_from="2026-12-01", date_to="2026-12-07", workspace_slug="aperture", transport=transport)
    assert len(rows) == 2  # 2 pages
    assert rows[0]["conversions"] == 8
    assert rows[1]["revenue"] == 1920.0


def test_http_429_retry_and_permanent_error_classification():
    transport = build_synthetic_provider_transport(simulate_rate_limit_once=True)
    resp, retries = request_with_retry("GET", "https://graph.facebook.com/v21.0/act_999/insights", transport=transport)
    assert resp.status_code == 200
    assert retries == 1

    with pytest.raises(PermanentApiError):
        request_with_retry("GET", "https://graph.facebook.com/v21.0/unknown", transport=transport)


def test_crm_bidirectional_sync_conflict_and_loop_prevention(db_session):
    transport = build_synthetic_provider_transport()
    res1 = sync_crm_bidirectional(db_session, "hubspot", "northstar", "syn-hs-token", transport=transport)
    assert res1["fetched"] == 2
    assert res1["pulled"] >= 0

    # Immediate repeat sync must skip identical records (loop prevention)
    res2 = sync_crm_bidirectional(db_session, "hubspot", "northstar", "syn-hs-token", transport=transport)
    assert res2["skipped_loop"] == 2
    assert res2["pulled"] == 0

    # Simulate local edit newer than provider -> conflict resolved_local & pushed back
    row = db_session.scalar(select(CrmRecordState).where(CrmRecordState.provider == "hubspot", CrmRecordState.entity_type == "contact"))
    row.stage_or_status = "customer"
    row.sync_origin = "local"
    row.local_updated_at = datetime.now(timezone.utc) + timedelta(minutes=5)
    db_session.commit()

    res3 = sync_crm_bidirectional(db_session, "hubspot", "northstar", "syn-hs-token", transport=transport)
    assert res3["pushed_local"] == 1


def test_lead_enrichment_deterministic_and_routing(db_session):
    hot = deterministic_score_lead({"company_name": "Acme SaaS Inc.", "email": "vp@acme.io", "job_title": "VP Marketing", "lead_source": "PAID_SEARCH", "employees": 120})
    assert hot["normalized_company"] == "Acme Saas"
    assert hot["industry"] == "SaaS / Software"
    assert hot["priority"] == "hot"
    assert hot["routed_queue"] == "enterprise_ae"

    saved = enrich_and_score_lead(db_session, "northstar", {"external_contact_id": "test-c-1", "company_name": "Acme SaaS Inc.", "email": "vp@acme.io", "job_title": "VP Marketing", "lead_source": "PAID_SEARCH", "employees": 120})
    assert saved["qualified"] is True


def test_end_to_end_sync_with_warehouse_mock(db_session, monkeypatch):
    monkeypatch.setenv("WAREHOUSE_ADMIN_USERNAME", "admin")
    monkeypatch.setenv("WAREHOUSE_ADMIN_PASSWORD", "wh-pass")
    get_settings.cache_clear()

    seed_demo_connections(db_session)
    conn = db_session.scalar(select(ConnectorConnection).where(ConnectorConnection.provider == "google_ads"))

    wh_calls = []

    def wh_handler(req: httpx.Request) -> httpx.Response:
        wh_calls.append(req.url.path)
        return httpx.Response(200, json={"status": "success", "execution_id": "exec-test", "records_inserted": 2, "records_updated": 0, "records_skipped_duplicate": 0})

    res = run_connector_sync(db_session, conn, warehouse_transport=httpx.MockTransport(wh_handler), force_token_refresh=True)
    assert res["status"] == "success"
    assert res["records_pushed_warehouse"] == 2
    assert wh_calls == ["/api/etl/json"]
    get_settings.cache_clear()


def test_crm_oauth_refresh_rotation_and_state_validation():
    transport = build_synthetic_provider_transport()
    hs = refresh_crm_oauth_token("hubspot", "old-hs-ref", client_id="hc", client_secret="hs", transport=transport)
    assert hs["access_token"] == "syn-hubspot-refreshed"
    assert hs["refresh_token"] == "syn-hubspot-refresh-rotated"

    pd = refresh_crm_oauth_token("pipedrive", "old-pd-ref", client_id="pc", client_secret="ps", transport=transport)
    assert pd["access_token"] == "syn-pipedrive-refreshed"
    assert pd["refresh_token"] == "syn-pipedrive-refresh-rotated"

    state = create_oauth_state("hubspot", "northstar")
    prov, ws = verify_oauth_state(state, "hubspot")
    assert (prov, ws) == ("hubspot", "northstar")
    with pytest.raises(ValueError):
        verify_oauth_state(state, "pipedrive")


def test_meta_pagination_url_validation():
    def bad_paging(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"data": [], "paging": {"next": "https://evil.example/steal-token"}})

    with pytest.raises(ValueError, match="Invalid Meta pagination URL host"):
        fetch_meta_insights("act_1", "tok", date_from="2026-12-01", date_to="2026-12-07", workspace_slug="aperture", transport=httpx.MockTransport(bad_paging))


def test_llm_enrichment_mock_and_deterministic_fallback(db_session, monkeypatch):
    monkeypatch.setenv("LLM_API_BASE_URL", "http://127.0.0.1:11434/v1")
    monkeypatch.setenv("LLM_API_KEY", "mock-local-key")
    get_settings.cache_clear()

    def good_llm(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"choices": [{"message": {"content": '{"industry": "B2B SaaS & Analytics"}'}}]})

    res_ok = enrich_and_score_lead(db_session, "northstar", {"external_contact_id": "llm-c1", "company_name": "Acme", "email": "vp@acme.io", "job_title": "VP", "employees": 100}, transport=httpx.MockTransport(good_llm))
    assert res_ok["enrichment_method"] == "llm_assisted"
    assert res_ok["industry"] == "B2B SaaS & Analytics"

    def bad_llm(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"choices": [{"message": {"content": "not-json"}}]})

    res_fallback = enrich_and_score_lead(db_session, "northstar", {"external_contact_id": "llm-c2", "company_name": "MedCore Clinic", "email": "head@medcore.io", "job_title": "Head of Growth", "employees": 60}, transport=httpx.MockTransport(bad_llm))
    assert res_fallback["enrichment_method"] == "deterministic"
    assert res_fallback["industry"] == "Healthcare"
    get_settings.cache_clear()
