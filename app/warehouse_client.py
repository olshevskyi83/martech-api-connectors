from typing import Any
import httpx

from app.config import get_settings
from app.http_client import request_with_retry


def push_metrics_to_warehouse(
    records: list[dict[str, Any]],
    *,
    transport: httpx.BaseTransport | None = None,
) -> dict[str, Any]:
    """Push normalized campaign metric records to marketing-data-warehouse POST /api/etl/json."""
    if not records:
        return {"status": "skipped", "records_pushed": 0, "retries": 0}

    settings = get_settings()
    if not settings.warehouse_admin_username or not settings.warehouse_admin_password:
        return {"status": "skipped", "reason": "Warehouse credentials not configured", "records_pushed": 0, "retries": 0}

    url = f"{settings.warehouse_url.rstrip('/')}/api/etl/json"
    resp, retries = request_with_retry(
        "POST",
        url,
        json=records,
        auth=(settings.warehouse_admin_username, settings.warehouse_admin_password),
        transport=transport,
    )
    body = resp.json()
    return {
        "status": body.get("status", "success"),
        "warehouse_execution_id": body.get("execution_id"),
        "records_pushed": len(records),
        "records_inserted": body.get("records_inserted", 0),
        "records_updated": body.get("records_updated", 0),
        "records_skipped_duplicate": body.get("records_skipped_duplicate", 0),
        "retries": retries,
    }


def push_crm_to_warehouse(
    payload: dict[str, Any],
    *,
    transport: httpx.BaseTransport | None = None,
) -> dict[str, Any]:
    """Push normalized CRM contacts & deals to marketing-data-warehouse POST /api/etl/crm."""
    contacts = payload.get("contacts", [])
    deals = payload.get("deals", [])
    if not contacts and not deals:
        return {"status": "skipped", "records_pushed": 0, "retries": 0}

    settings = get_settings()
    if not settings.warehouse_admin_username or not settings.warehouse_admin_password:
        return {"status": "skipped", "reason": "Warehouse credentials not configured", "records_pushed": 0, "retries": 0}

    url = f"{settings.warehouse_url.rstrip('/')}/api/etl/crm"
    resp, retries = request_with_retry(
        "POST",
        url,
        json=payload,
        auth=(settings.warehouse_admin_username, settings.warehouse_admin_password),
        transport=transport,
    )
    body = resp.json()
    return {
        "status": body.get("status", "success"),
        "warehouse_execution_id": body.get("execution_id"),
        "records_pushed": len(contacts) + len(deals),
        "retries": retries,
    }
