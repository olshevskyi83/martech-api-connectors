import hashlib
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any
from urllib.parse import urlencode

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.http_client import request_with_retry
from app.models import CrmRecordState


def build_crm_authorize_url(provider: str, redirect_uri: str, state: str) -> str:
    settings = get_settings()
    if provider == "hubspot":
        params = urlencode({
            "client_id": settings.hubspot_client_id,
            "redirect_uri": redirect_uri,
            "scope": "crm.objects.contacts.read crm.objects.contacts.write crm.objects.deals.read crm.objects.deals.write",
            "state": state,
        })
        return f"https://app.hubspot.com/oauth/authorize?{params}"
    params = urlencode({
        "client_id": settings.pipedrive_client_id,
        "redirect_uri": redirect_uri,
        "state": state,
    })
    return f"https://oauth.pipedrive.com/oauth/authorize?{params}"


def refresh_crm_oauth_token(
    provider: str,
    refresh_token: str,
    *,
    client_id: str | None = None,
    client_secret: str | None = None,
    transport: httpx.BaseTransport | None = None,
) -> dict[str, Any]:
    settings = get_settings()
    if provider == "hubspot":
        url = "https://api.hubapi.com/oauth/v1/token"
        cid = client_id or settings.hubspot_client_id
        csec = client_secret or settings.hubspot_client_secret
    elif provider == "pipedrive":
        url = "https://oauth.pipedrive.com/oauth/token"
        cid = client_id or settings.pipedrive_client_id
        csec = client_secret or settings.pipedrive_client_secret
    else:
        raise ValueError(f"Unsupported CRM provider for OAuth refresh: {provider}")

    resp, _ = request_with_retry(
        "POST",
        url,
        data={
            "grant_type": "refresh_token",
            "client_id": cid,
            "client_secret": csec,
            "refresh_token": refresh_token,
        },
        transport=transport,
    )
    data = resp.json()
    expires_in = int(data.get("expires_in", 1800))
    return {
        "access_token": data["access_token"],
        "refresh_token": data.get("refresh_token", refresh_token),
        "expires_at": datetime.now(timezone.utc) + timedelta(seconds=expires_in),
        "token_type": data.get("token_type", "Bearer"),
    }

DEFAULT_FIELD_MAPS = {
    "hubspot": {
        "contact": {"email_or_name": "email", "stage_or_status": "lifecyclestage", "lead_source": "hs_analytics_source", "attribution_tag": "utm_campaign"},
        "deal": {"email_or_name": "dealname", "stage_or_status": "dealstage", "amount": "amount", "attribution_tag": "utm_campaign"},
    },
    "pipedrive": {
        "contact": {"email_or_name": "name", "stage_or_status": "status", "lead_source": "lead_source", "attribution_tag": "utm_campaign"},
        "deal": {"email_or_name": "title", "stage_or_status": "stage_id", "amount": "value", "attribution_tag": "utm_campaign"},
    },
}


def _hash_record(entity_type: str, ext_id: str, email_or_name: str, stage: str, lead_source: str, attr_tag: str, amount: Decimal) -> str:
    raw = f"{entity_type}|{ext_id}|{email_or_name}|{stage}|{lead_source}|{attr_tag}|{amount:.2f}"
    return hashlib.sha256(raw.encode()).hexdigest()


def fetch_crm_records(
    provider: str,
    access_token: str,
    *,
    field_map: dict[str, dict[str, str]] | None = None,
    transport: httpx.BaseTransport | None = None,
) -> tuple[list[dict[str, Any]], int]:
    fmap = field_map or DEFAULT_FIELD_MAPS[provider]
    headers = {"Authorization": f"Bearer {access_token}"}
    records: list[dict[str, Any]] = []
    total_retries = 0

    if provider == "hubspot":
        for entity_type, obj in (("contact", "contacts"), ("deal", "deals")):
            after: str | None = None
            while True:
                params: dict[str, Any] = {"limit": 100}
                if after:
                    params["after"] = after
                resp, retries = request_with_retry("GET", f"https://api.hubapi.com/crm/v3/objects/{obj}", headers=headers, params=params, transport=transport)
                total_retries += retries
                body = resp.json()
                m = fmap[entity_type]
                for item in body.get("results", []):
                    props = item.get("properties", {})
                    records.append(
                        {
                            "entity_type": entity_type,
                            "external_id": str(item["id"]),
                            "email_or_name": str(props.get(m["email_or_name"], "")),
                            "stage_or_status": str(props.get(m["stage_or_status"], "")),
                            "lead_source": str(props.get(m.get("lead_source", ""), "")),
                            "attribution_tag": str(props.get(m.get("attribution_tag", ""), "")),
                            "amount": Decimal(str(props.get(m.get("amount", ""), 0) or 0)),
                            "updated_at": item.get("updatedAt"),
                        }
                    )
                after = body.get("paging", {}).get("next", {}).get("after")
                if not after:
                    break

    elif provider == "pipedrive":
        for entity_type, obj in (("contact", "persons"), ("deal", "deals")):
            start = 0
            while True:
                resp, retries = request_with_retry("GET", f"https://api.pipedrive.com/v1/{obj}", headers=headers, params={"start": start, "limit": 100}, transport=transport)
                total_retries += retries
                body = resp.json()
                m = fmap[entity_type]
                for item in body.get("data") or []:
                    records.append(
                        {
                            "entity_type": entity_type,
                            "external_id": str(item["id"]),
                            "email_or_name": str(item.get(m["email_or_name"], "")),
                            "stage_or_status": str(item.get(m["stage_or_status"], "")),
                            "lead_source": str(item.get(m.get("lead_source", ""), "")),
                            "attribution_tag": str(item.get(m.get("attribution_tag", ""), "")),
                            "amount": Decimal(str(item.get(m.get("amount", ""), 0) or 0)),
                            "updated_at": item.get("update_time"),
                        }
                    )
                pag = body.get("additional_data", {}).get("pagination", {})
                if not pag.get("more_items_in_collection"):
                    break
                start = pag.get("next_start", start + 100)

    return records, total_retries


def sync_crm_bidirectional(
    db: Session,
    provider: str,
    workspace_slug: str,
    access_token: str,
    *,
    transport: httpx.BaseTransport | None = None,
) -> dict[str, Any]:
    """Pull provider records with conflict/loop prevention, and push pending local updates back."""
    fetched, retries = fetch_crm_records(provider, access_token, transport=transport)
    pulled = 0
    skipped_loop = 0
    conflicts_resolved = 0
    pushed_local = 0

    for rec in fetched:
        rec_hash = _hash_record(
            rec["entity_type"],
            rec["external_id"],
            rec["email_or_name"],
            rec["stage_or_status"],
            rec["lead_source"],
            rec["attribution_tag"],
            rec["amount"],
        )
        prov_ts = datetime.fromisoformat(rec["updated_at"].replace("Z", "+00:00")) if rec.get("updated_at") else datetime.now(timezone.utc)

        existing = db.scalar(
            select(CrmRecordState).where(
                CrmRecordState.provider == provider,
                CrmRecordState.workspace_slug == workspace_slug,
                CrmRecordState.entity_type == rec["entity_type"],
                CrmRecordState.external_id == rec["external_id"],
            )
        )
        if existing:
            # Loop prevention: identical hash -> skip
            if existing.payload_hash == rec_hash:
                skipped_loop += 1
                continue
            # Conflict handling: keep newer timestamp
            if existing.sync_origin == "local" and existing.local_updated_at > prov_ts:
                existing.conflict_status = "resolved_local"
                conflicts_resolved += 1
                continue
            existing.email_or_name = rec["email_or_name"]
            existing.stage_or_status = rec["stage_or_status"]
            existing.lead_source = rec["lead_source"]
            existing.attribution_tag = rec["attribution_tag"]
            existing.amount = rec["amount"]
            existing.payload_hash = rec_hash
            existing.sync_origin = "provider"
            existing.conflict_status = "resolved_provider"
            existing.provider_updated_at = prov_ts
            pulled += 1
        else:
            db.add(
                CrmRecordState(
                    provider=provider,
                    workspace_slug=workspace_slug,
                    entity_type=rec["entity_type"],
                    external_id=rec["external_id"],
                    email_or_name=rec["email_or_name"],
                    stage_or_status=rec["stage_or_status"],
                    lead_source=rec["lead_source"],
                    attribution_tag=rec["attribution_tag"],
                    amount=rec["amount"],
                    payload_hash=rec_hash,
                    sync_origin="provider",
                    conflict_status="clean",
                    provider_updated_at=prov_ts,
                    local_updated_at=prov_ts,
                    is_synthetic=True,
                )
            )
            pulled += 1

    # Push local-origin changes back to provider (loop-safe: only where sync_origin == 'local')
    local_pending = db.scalars(
        select(CrmRecordState).where(
            CrmRecordState.provider == provider,
            CrmRecordState.workspace_slug == workspace_slug,
            CrmRecordState.sync_origin == "local",
        )
    ).all()
    headers = {"Authorization": f"Bearer {access_token}", "Content-Type": "application/json"}
    for row in local_pending:
        if provider == "hubspot":
            obj = "contacts" if row.entity_type == "contact" else "deals"
            url = f"https://api.hubapi.com/crm/v3/objects/{obj}/{row.external_id}"
            payload = {"properties": {"lifecyclestage" if row.entity_type == "contact" else "dealstage": row.stage_or_status}}
            _, r = request_with_retry("PATCH", url, headers=headers, json=payload, transport=transport)
        else:
            obj = "persons" if row.entity_type == "contact" else "deals"
            url = f"https://api.pipedrive.com/v1/{obj}/{row.external_id}"
            payload = {"status" if row.entity_type == "contact" else "stage_id": row.stage_or_status}
            _, r = request_with_retry("PUT", url, headers=headers, json=payload, transport=transport)
        retries += r
        row.sync_origin = "provider"
        row.conflict_status = "clean"
        pushed_local += 1

    db.commit()
    return {
        "provider": provider,
        "workspace_slug": workspace_slug,
        "fetched": len(fetched),
        "pulled": pulled,
        "pushed_local": pushed_local,
        "skipped_loop": skipped_loop,
        "conflicts_resolved": conflicts_resolved,
        "retries": retries,
    }
