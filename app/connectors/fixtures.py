from datetime import date
import json
import httpx


def build_synthetic_provider_transport(*, simulate_rate_limit_once: bool = False) -> httpx.MockTransport:
    """Synthetic HTTPX MockTransport simulating Google Ads, Meta Ads, HubSpot, and Pipedrive APIs."""
    state = {"rate_limited": False}
    today = date.today().isoformat()

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)

        if simulate_rate_limit_once and not state["rate_limited"]:
            state["rate_limited"] = True
            return httpx.Response(429, headers={"Retry-After": "0.1"}, json={"error": "Synthetic rate limit"})

        # Google OAuth2 refresh
        if "oauth2.googleapis.com/token" in url:
            return httpx.Response(200, json={"access_token": "syn-google-refreshed-token", "expires_in": 3600, "token_type": "Bearer"})

        # Google Ads GAQL paginated search
        if "googleads.googleapis.com" in url:
            body = json.loads(request.content.decode("utf-8") or "{}")
            if body.get("pageToken") == "page-2":
                return httpx.Response(
                    200,
                    json={
                        "results": [
                            {
                                "campaign": {"id": "1002", "name": "Growth Prospecting · Google Ads"},
                                "segments": {"date": today},
                                "metrics": {"costMicros": "132500000", "impressions": "9200", "clicks": "240", "conversions": "9.0", "conversionsValue": "1305.0"},
                            }
                        ]
                    },
                )
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "campaign": {"id": "1001", "name": "Brand Search · Google Ads"},
                            "segments": {"date": today},
                            "metrics": {"costMicros": "94500000", "impressions": "6800", "clicks": "155", "conversions": "5.0", "conversionsValue": "725.0"},
                        }
                    ],
                    "nextPageToken": "page-2",
                },
            )

        # Meta long-lived token exchange
        if "graph.facebook.com" in url and "/oauth/access_token" in url:
            return httpx.Response(200, json={"access_token": "syn-meta-long-lived-token", "expires_in": 5184000, "token_type": "bearer"})

        # Meta Marketing API paginated insights
        if "graph.facebook.com" in url and "/insights" in url:
            if "after=cursor-2" in url:
                return httpx.Response(
                    200,
                    json={
                        "data": [
                            {
                                "campaign_id": "2002",
                                "campaign_name": "Retargeting · Meta Ads",
                                "date_start": today,
                                "spend": "164.80",
                                "impressions": "10400",
                                "clicks": "290",
                                "actions": [{"action_type": "purchase", "value": "12"}],
                                "action_values": [{"action_type": "purchase", "value": "1920.00"}],
                            }
                        ]
                    },
                )
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "campaign_id": "2001",
                            "campaign_name": "Growth Prospecting · Meta Ads",
                            "date_start": today,
                            "spend": "142.10",
                            "impressions": "8900",
                            "clicks": "215",
                            "actions": [{"action_type": "purchase", "value": "8"}],
                            "action_values": [{"action_type": "purchase", "value": "1160.00"}],
                        }
                    ],
                    "paging": {"next": "https://graph.facebook.com/v27.0/act_999/insights?after=cursor-2"},
                },
            )

        # HubSpot & Pipedrive OAuth2 token refresh
        if "api.hubapi.com/oauth/v1/token" in url:
            return httpx.Response(200, json={"access_token": "syn-hubspot-refreshed", "refresh_token": "syn-hubspot-refresh-rotated", "expires_in": 1800, "token_type": "Bearer"})
        if "oauth.pipedrive.com/oauth/token" in url:
            return httpx.Response(200, json={"access_token": "syn-pipedrive-refreshed", "refresh_token": "syn-pipedrive-refresh-rotated", "expires_in": 3600, "token_type": "Bearer"})

        # HubSpot CRM objects + PATCH
        if "api.hubapi.com/crm/v3/objects/contacts" in url:
            if request.method == "PATCH":
                return httpx.Response(200, json={"id": "hs-c-1"})
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "id": "hs-c-1",
                            "updatedAt": "2026-12-07T10:00:00Z",
                            "properties": {
                                "email": "vp-marketing@acme-saas.example",
                                "lifecyclestage": "salesqualifiedlead",
                                "hs_analytics_source": "PAID_SEARCH",
                                "utm_campaign": "Brand Search · Google Ads",
                            },
                        }
                    ]
                },
            )
        if "api.hubapi.com/crm/v3/objects/deals" in url:
            if request.method == "PATCH":
                return httpx.Response(200, json={"id": "hs-d-1"})
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "id": "hs-d-1",
                            "updatedAt": "2026-12-07T10:05:00Z",
                            "properties": {
                                "dealname": "Acme SaaS Annual Plan",
                                "dealstage": "closedwon",
                                "amount": "4800.00",
                                "utm_campaign": "Brand Search · Google Ads",
                            },
                        }
                    ]
                },
            )

        # Pipedrive CRM objects + PUT
        if "api.pipedrive.com/v1/persons" in url:
            if request.method == "PUT":
                return httpx.Response(200, json={"success": True})
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "id": 301,
                            "name": "Northstar Health Buyer",
                            "status": "open",
                            "lead_source": "PAID_SOCIAL",
                            "utm_campaign": "Retargeting · Meta Ads",
                            "update_time": "2026-12-07T09:30:00Z",
                        }
                    ],
                    "additional_data": {"pagination": {"more_items_in_collection": False}},
                },
            )
        if "api.pipedrive.com/v1/deals" in url:
            if request.method == "PUT":
                return httpx.Response(200, json={"success": True})
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "id": 401,
                            "title": "HealthTech Expansion",
                            "stage_id": "won",
                            "value": 3200,
                            "utm_campaign": "Retargeting · Meta Ads",
                            "update_time": "2026-12-07T09:45:00Z",
                        }
                    ],
                    "additional_data": {"pagination": {"more_items_in_collection": False}},
                },
            )

        return httpx.Response(404, json={"error": f"Unmocked URL: {url}"})

    return httpx.MockTransport(handler)
