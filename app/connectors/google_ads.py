from datetime import datetime, timedelta, timezone
from typing import Any

import httpx

from app.config import get_settings
from app.http_client import request_with_retry


def refresh_google_oauth_token(
    refresh_token: str,
    *,
    client_id: str | None = None,
    client_secret: str | None = None,
    transport: httpx.BaseTransport | None = None,
) -> dict[str, Any]:
    settings = get_settings()
    resp, _ = request_with_retry(
        "POST",
        "https://oauth2.googleapis.com/token",
        data={
            "client_id": client_id or settings.google_ads_client_id,
            "client_secret": client_secret or settings.google_ads_client_secret,
            "refresh_token": refresh_token,
            "grant_type": "refresh_token",
        },
        transport=transport,
    )
    data = resp.json()
    expires_in = int(data.get("expires_in", 3600))
    return {
        "access_token": data["access_token"],
        "expires_at": datetime.now(timezone.utc) + timedelta(seconds=expires_in),
        "token_type": data.get("token_type", "Bearer"),
    }


def fetch_google_ads_campaigns(
    customer_id: str,
    access_token: str,
    *,
    date_from: str,
    date_to: str,
    workspace_slug: str,
    developer_token: str | None = None,
    api_version: str | None = None,
    transport: httpx.BaseTransport | None = None,
) -> tuple[list[dict[str, Any]], int]:
    settings = get_settings()
    version = api_version or settings.google_ads_api_version
    dev_token = developer_token or settings.google_ads_developer_token or "demo-dev-token"
    url = f"https://googleads.googleapis.com/{version}/customers/{customer_id}/googleAds:search"
    headers = {
        "Authorization": f"Bearer {access_token}",
        "developer-token": dev_token,
        "Content-Type": "application/json",
    }
    query = (
        "SELECT campaign.id, campaign.name, segments.date, "
        "metrics.cost_micros, metrics.impressions, metrics.clicks, "
        "metrics.conversions, metrics.conversions_value "
        f"FROM campaign WHERE segments.date BETWEEN '{date_from}' AND '{date_to}'"
    )

    records: list[dict[str, Any]] = []
    total_retries = 0
    page_token: str | None = None

    while True:
        payload: dict[str, Any] = {"query": query, "pageSize": 500}
        if page_token:
            payload["pageToken"] = page_token
        resp, retries = request_with_retry("POST", url, headers=headers, json=payload, transport=transport)
        total_retries += retries
        body = resp.json()

        for row in body.get("results", []):
            camp = row.get("campaign", {})
            seg = row.get("segments", {})
            m = row.get("metrics", {})
            records.append(
                {
                    "workspace_slug": workspace_slug,
                    "platform_code": "google_ads",
                    "external_campaign_id": str(camp.get("id", "")),
                    "campaign_name": camp.get("name", "Google Ads Campaign"),
                    "metric_date": seg.get("date"),
                    "spend": round(int(m.get("costMicros", 0)) / 1_000_000, 2),
                    "revenue": round(float(m.get("conversionsValue", 0.0)), 2),
                    "impressions": int(m.get("impressions", 0)),
                    "clicks": int(m.get("clicks", 0)),
                    "conversions": int(round(float(m.get("conversions", 0)))),
                }
            )

        page_token = body.get("nextPageToken")
        if not page_token:
            break

    return records, total_retries
