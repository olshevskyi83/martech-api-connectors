import time
import uuid
from datetime import date, datetime, timedelta, timezone
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.connectors.crm import refresh_crm_oauth_token, sync_crm_bidirectional
from app.connectors.fixtures import build_synthetic_provider_transport
from app.connectors.google_ads import fetch_google_ads_campaigns, refresh_google_oauth_token
from app.connectors.meta_ads import exchange_meta_long_lived_token, fetch_meta_insights
from app.crypto import decrypt_token, encrypt_token
from app.enrichment import enrich_and_score_lead
from app.http_client import ApiError
from app.logging_config import get_logger
from app.models import ConnectorConnection, CrmRecordState, OAuthToken, SyncCheckpoint, SyncExecution
from app.warehouse_client import push_crm_to_warehouse, push_metrics_to_warehouse


def seed_demo_connections(db: Session) -> dict[str, Any]:
    """Idempotently seed synthetic demo provider connections with Fernet-encrypted tokens."""
    existing = db.scalars(select(ConnectorConnection)).all()
    if existing:
        return {"seeded": False, "connections": len(existing)}

    specs = [
        ("google_ads", "northstar", "123-456-7890", "Northstar Google Ads (Synthetic Mock)", "syn-google-access", "syn-google-refresh", "https://www.googleapis.com/auth/adwords"),
        ("meta_ads", "aperture", "act_999888777", "Aperture Meta Ads (Synthetic Mock)", "syn-meta-short-token", "", "ads_read,read_insights"),
        ("hubspot", "northstar", "hs-portal-101", "Northstar HubSpot CRM (Synthetic Mock)", "syn-hubspot-access", "syn-hubspot-refresh", "crm.objects.contacts.read,crm.objects.deals.read"),
        ("pipedrive", "summit", "pd-company-202", "Summit Pipedrive CRM (Synthetic Mock)", "syn-pipedrive-access", "syn-pipedrive-refresh", "deals:full,contacts:full"),
    ]
    for provider, ws, ext_id, name, acc_tok, ref_tok, scopes in specs:
        conn = ConnectorConnection(
            provider=provider,
            workspace_slug=ws,
            external_account_id=ext_id,
            account_name=name,
            mode="synthetic_mock",
            status="connected",
        )
        db.add(conn)
        db.flush()
        db.add(
            OAuthToken(
                connection_id=conn.id,
                encrypted_access_token=encrypt_token(acc_tok),
                encrypted_refresh_token=encrypt_token(ref_tok) if ref_tok else "",
                expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
                scopes=scopes,
            )
        )
        db.add(SyncCheckpoint(connection_id=conn.id))
    db.commit()
    return {"seeded": True, "connections": len(specs)}


def run_connector_sync(
    db: Session,
    connection: ConnectorConnection,
    *,
    provider_transport: httpx.BaseTransport | None = None,
    warehouse_transport: httpx.BaseTransport | None = None,
    force_token_refresh: bool = False,
) -> dict[str, Any]:
    execution_id = f"sync-{uuid.uuid4().hex[:12]}"
    start = time.monotonic()
    logger = get_logger()

    exec_row = SyncExecution(
        execution_id=execution_id,
        provider=connection.provider,
        workspace_slug=connection.workspace_slug,
        status="running",
    )
    db.add(exec_row)
    db.commit()

    transport = provider_transport
    if transport is None and connection.mode == "synthetic_mock":
        transport = build_synthetic_provider_transport()

    token_row = db.scalar(select(OAuthToken).where(OAuthToken.connection_id == connection.id))
    checkpoint = db.scalar(select(SyncCheckpoint).where(SyncCheckpoint.connection_id == connection.id))
    access_token = decrypt_token(token_row.encrypted_access_token) if token_row else ""
    refresh_token = decrypt_token(token_row.encrypted_refresh_token) if token_row and token_row.encrypted_refresh_token else ""

    date_to = date.today().isoformat()
    date_from = (date.today() - timedelta(days=7)).isoformat()

    try:
        # Provider-specific token renewal
        needs_refresh = force_token_refresh or (
            token_row is not None and token_row.expires_at is not None and token_row.expires_at <= datetime.now(timezone.utc) + timedelta(minutes=5)
        )
        if needs_refresh and token_row is not None:
            if connection.provider == "google_ads" and refresh_token:
                refreshed = refresh_google_oauth_token(refresh_token, transport=transport)
                access_token = refreshed["access_token"]
                token_row.encrypted_access_token = encrypt_token(access_token)
                token_row.expires_at = refreshed["expires_at"]
            elif connection.provider == "meta_ads" and access_token:
                exchanged = exchange_meta_long_lived_token(access_token, transport=transport)
                access_token = exchanged["access_token"]
                token_row.encrypted_access_token = encrypt_token(access_token)
                token_row.expires_at = exchanged["expires_at"]
            elif connection.provider in ("hubspot", "pipedrive") and refresh_token:
                refreshed = refresh_crm_oauth_token(connection.provider, refresh_token, transport=transport)
                access_token = refreshed["access_token"]
                token_row.encrypted_access_token = encrypt_token(access_token)
                if refreshed.get("refresh_token"):
                    token_row.encrypted_refresh_token = encrypt_token(refreshed["refresh_token"])
                token_row.expires_at = refreshed["expires_at"]

        fetched_count = 0
        pushed_warehouse = 0
        crm_synced = 0
        retries = 0

        if connection.provider == "google_ads":
            records, retries = fetch_google_ads_campaigns(
                connection.external_account_id,
                access_token,
                date_from=date_from,
                date_to=date_to,
                workspace_slug=connection.workspace_slug,
                transport=transport,
            )
            fetched_count = len(records)
            wh_res = push_metrics_to_warehouse(records, transport=warehouse_transport)
            pushed_warehouse = wh_res.get("records_pushed", 0)
            retries += wh_res.get("retries", 0)

        elif connection.provider == "meta_ads":
            records, retries = fetch_meta_insights(
                connection.external_account_id,
                access_token,
                date_from=date_from,
                date_to=date_to,
                workspace_slug=connection.workspace_slug,
                transport=transport,
            )
            fetched_count = len(records)
            wh_res = push_metrics_to_warehouse(records, transport=warehouse_transport)
            pushed_warehouse = wh_res.get("records_pushed", 0)
            retries += wh_res.get("retries", 0)

        elif connection.provider in ("hubspot", "pipedrive"):
            crm_res = sync_crm_bidirectional(
                db,
                connection.provider,
                connection.workspace_slug,
                access_token,
                transport=transport,
            )
            fetched_count = crm_res["fetched"]
            crm_synced = crm_res["pulled"] + crm_res["pushed_local"]
            retries = crm_res["retries"]

            # Automatically score synced CRM contacts
            contacts = db.scalars(
                select(CrmRecordState).where(
                    CrmRecordState.provider == connection.provider,
                    CrmRecordState.workspace_slug == connection.workspace_slug,
                    CrmRecordState.entity_type == "contact",
                )
            ).all()
            for c in contacts:
                enrich_and_score_lead(
                    db,
                    connection.workspace_slug,
                    {
                        "external_contact_id": c.external_id,
                        "company_name": c.email_or_name.split("@")[-1].split(".")[0] if "@" in c.email_or_name else c.email_or_name,
                        "email": c.email_or_name if "@" in c.email_or_name else "",
                        "job_title": "VP Marketing" if "vp" in c.email_or_name.lower() else "Manager",
                        "lead_source": c.lead_source,
                        "employees": 80,
                    },
                )

            # Push normalized CRM contacts & deals to marketing-data-warehouse /api/etl/crm
            all_crm = db.scalars(
                select(CrmRecordState).where(
                    CrmRecordState.provider == connection.provider,
                    CrmRecordState.workspace_slug == connection.workspace_slug,
                )
            ).all()
            crm_contacts_payload = [
                {
                    "workspace_slug": r.workspace_slug,
                    "external_contact_id": r.external_id,
                    "lead_source_code": (r.lead_source or "paid_search").lower(),
                    "attribution_campaign_name": r.attribution_tag or None,
                    "lifecycle_stage": r.stage_or_status or "lead",
                    "created_date": r.provider_updated_at.date().isoformat(),
                }
                for r in all_crm if r.entity_type == "contact"
            ]
            crm_deals_payload = [
                {
                    "workspace_slug": r.workspace_slug,
                    "external_deal_id": r.external_id,
                    "external_contact_id": crm_contacts_payload[0]["external_contact_id"] if crm_contacts_payload else r.external_id,
                    "stage": "closed_won" if r.stage_or_status.lower() in ("closedwon", "won", "closed_won") else r.stage_or_status.lower(),
                    "amount": float(r.amount),
                    "closed_date": r.provider_updated_at.date().isoformat(),
                }
                for r in all_crm if r.entity_type == "deal"
            ]
            if crm_contacts_payload or crm_deals_payload:
                wh_crm_res = push_crm_to_warehouse(
                    {"contacts": crm_contacts_payload, "deals": crm_deals_payload},
                    transport=warehouse_transport,
                )
                pushed_warehouse += wh_crm_res.get("records_pushed", 0)
                retries += wh_crm_res.get("retries", 0)

        if checkpoint:
            checkpoint.last_cursor = date_to
            checkpoint.last_synced_at = datetime.now(timezone.utc)

        exec_row.status = "success"
        exec_row.records_fetched = fetched_count
        exec_row.records_pushed_warehouse = pushed_warehouse
        exec_row.records_crm_synced = crm_synced
        exec_row.retries_count = retries
        exec_row.finished_at = datetime.now(timezone.utc)
        db.commit()

    except ApiError as exc:
        exec_row.status = "failed"
        exec_row.records_failed = 1
        exec_row.error_classification = exc.classification
        exec_row.error_message = str(exc)[:500]
        exec_row.finished_at = datetime.now(timezone.utc)
        db.commit()
        logger.error(
            "Connector sync failed",
            extra={"event": "connector_sync_error", "execution_id": execution_id, "provider": connection.provider, "details": {"classification": exc.classification, "error": str(exc)}},
        )
        raise

    duration_ms = round((time.monotonic() - start) * 1000, 2)
    summary = {
        "execution_id": execution_id,
        "provider": connection.provider,
        "workspace_slug": connection.workspace_slug,
        "status": exec_row.status,
        "records_fetched": exec_row.records_fetched,
        "records_pushed_warehouse": exec_row.records_pushed_warehouse,
        "records_crm_synced": exec_row.records_crm_synced,
        "retries_count": exec_row.retries_count,
        "duration_ms": duration_ms,
    }
    logger.info("Connector sync completed", extra={"event": "connector_sync", "execution_id": execution_id, "provider": connection.provider, "duration_ms": duration_ms, "details": summary})
    return summary
