from datetime import datetime, timedelta, timezone
from typing import Any

import httpx

from app.config import get_settings
from app.http_client import request_with_retry


def exchange_meta_long_lived_token(
    short_or_existing_token: str,
    *,
    app_id: str | None = None,
    app_secret: str | None = None,
    api_version: str | None = None,
    transport: httpx.BaseTransport | None = None,
) -> dict[str, Any]:
    """Meta uses fb_exchange_token to obtain/renew 60-day long-lived tokens instead of OAuth2 refresh_token."""
    settings = get_settings()
    version = api_version or settings.meta_api_version
    resp, _ = request_with_retry(
        "GET",
        f"https://graph.facebook.com/{version}/oauth/access_token",
        params={
            "grant_type": "fb_exchange_token",
            "client_id": app_id or settings.meta_app_id,
            "client_secret": app_secret or settings.meta_app_secret,
            "fb_exchange_token": short_or_existing_token,
        },
        transport=transport,
    )
    data = resp.json()
    expires_in = int(data.get("expires_in", 5184000))  # 60 days default
    return {
        "access_token": data["access_token"],
        "expires_at": datetime.now(timezone.utc) + timedelta(seconds=expires_in),
        "token_type": data.get("token_type", "bearer"),
    }


def _extract_action_metric(actions: list[dict[str, Any]] | None, target_type: str = "purchase") -> float:
    if not actions:
        return 0.0
    for item in actions:
        if item.get("action_type") == target_type:
            return float(item.get("value", 0))
    return sum(float(item.get("value", 0)) for item in actions)


def fetch_meta_insights(
    ad_account_id: str,
    access_token: str,
    *,
    date_from: str,
    date_to: str,
    workspace_slug: str,
    api_version: str | None = None,
    transport: httpx.BaseTransport | None = None,
) -> tuple[list[dict[str, Any]], int]:
    settings = get_settings()
    version = api_version or settings.meta_api_version
    acct = ad_account_id if ad_account_id.startswith("act_") else f"act_{ad_account_id}"
    url = f"https://graph.facebook.com/{version}/{acct}/insights"

    params: dict[str, Any] = {
        "access_token": access_token,
        "level": "campaign",
        "time_increment": 1,
        "time_range": f'{{"since":"{date_from}","until":"{date_to}"}}',
        "fields": "campaign_id,campaign_name,spend,impressions,clicks,actions,action_values,date_start",
        "limit": 200,
    }

    records: list[dict[str, Any]] = []
    total_retries = 0
    next_url: str | None = url
    first_call = True

    while next_url:
        resp, retries = request_with_retry(
            "GET",
            next_url,
            params=params if first_call else None,
            transport=transport,
        )
        first_call = False
        total_retries += retries
        body = resp.json()

        for row in body.get("data", []):
            records.append(
                {
                    "workspace_slug": workspace_slug,
                    "platform_code": "meta_ads",
                    "external_campaign_id": str(row.get("campaign_id", "")),
                    "campaign_name": row.get("campaign_name", "Meta Ads Campaign"),
                    "metric_date": row.get("date_start"),
                    "spend": round(float(row.get("spend", 0)), 2),
                    "revenue": round(_extract_action_metric(row.get("action_values")), 2),
                    "impressions": int(row.get("impressions", 0)),
                    "clicks": int(row.get("clicks", 0)),
                    "conversions": int(round(_extract_action_metric(row.get("actions")))),
                }
            )

        raw_next = body.get("paging", {}).get("next")
        if raw_next and not str(raw_next).startswith("https://graph.facebook.com/"):
            raise ValueError("Invalid Meta pagination URL host")
        next_url = raw_next

    return records, total_retries
