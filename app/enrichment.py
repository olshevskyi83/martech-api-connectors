import json
import re
from typing import Any

import httpx
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.config import get_settings
from app.http_client import request_with_retry
from app.models import LeadScoreRecord

INDUSTRY_KEYWORDS = {
    "SaaS / Software": ("saas", "software", "cloud", "tech", "ai", "data"),
    "Healthcare": ("health", "med", "clinic", "pharma", "bio"),
    "E-Commerce / Retail": ("commerce", "retail", "shop", "store"),
    "Financial Services": ("fin", "bank", "pay", "capital", "insur"),
}


def normalize_company_name(name: str) -> str:
    cleaned = re.sub(r"\b(inc|llc|ltd|corp|gmbh|co)\b\.?", "", name, flags=re.IGNORECASE)
    return re.sub(r"\s+", " ", cleaned).strip().title() or "Unknown Company"


def classify_industry(company: str, email: str = "") -> str:
    text = f"{company} {email}".lower()
    for industry, kws in INDUSTRY_KEYWORDS.items():
        if any(k in text for k in kws):
            return industry
    return "B2B Services"


def deterministic_score_lead(lead: dict[str, Any]) -> dict[str, Any]:
    company = str(lead.get("company_name") or lead.get("email_or_name") or "Unknown")
    email = str(lead.get("email", ""))
    title = str(lead.get("job_title", "")).lower()
    source = str(lead.get("lead_source", "")).upper()
    employees = int(lead.get("employees", 25) or 25)

    score = 20
    if any(k in title for k in ("vp", "head", "director", "chief", "cto", "cmo", "ceo", "founder")):
        score += 30
    if employees >= 50:
        score += 20
    elif employees >= 15:
        score += 10
    if source in ("PAID_SEARCH", "PAID_SOCIAL", "REFERRAL"):
        score += 20
    if "@" in email and not any(d in email.lower() for d in ("gmail.com", "yahoo.com", "hotmail.com")):
        score += 10

    score = min(score, 100)
    priority = "hot" if score >= 75 else ("warm" if score >= 50 else "cold")
    qualified = score >= 50
    routed_queue = "enterprise_ae" if priority == "hot" else ("sdr_inbound" if priority == "warm" else "nurture_sequence")

    return {
        "normalized_company": normalize_company_name(company),
        "industry": classify_industry(company, email),
        "score": score,
        "priority": priority,
        "qualified": qualified,
        "routed_queue": routed_queue,
        "enrichment_method": "deterministic",
    }


def enrich_and_score_lead(
    db: Session,
    workspace_slug: str,
    lead: dict[str, Any],
    *,
    transport: httpx.BaseTransport | None = None,
) -> dict[str, Any]:
    """Enrich & score a B2B lead using deterministic rules, with optional OpenAI-compatible LLM assist."""
    result = deterministic_score_lead(lead)
    settings = get_settings()

    if settings.llm_api_base_url and settings.llm_api_key:
        try:
            url = f"{settings.llm_api_base_url.rstrip('/')}/chat/completions"
            prompt = (
                f"Classify B2B lead industry and priority (hot/warm/cold) as JSON for: "
                f"company={lead.get('company_name')}, title={lead.get('job_title')}, employees={lead.get('employees')}."
            )
            resp, _ = request_with_retry(
                "POST",
                url,
                headers={"Authorization": f"Bearer {settings.llm_api_key}", "Content-Type": "application/json"},
                json={"model": settings.llm_model, "messages": [{"role": "user", "content": prompt}], "temperature": 0},
                max_attempts=2,
                transport=transport,
            )
            content = resp.json()["choices"][0]["message"]["content"]
            parsed = json.loads(content)
            if isinstance(parsed, dict) and parsed.get("industry"):
                result["industry"] = str(parsed["industry"])[:80]
                result["enrichment_method"] = "llm_assisted"
        except Exception:
            pass  # Deterministic fallback preserved

    ext_id = str(lead.get("external_contact_id") or lead.get("email") or result["normalized_company"])
    stmt = insert(LeadScoreRecord).values(
        workspace_slug=workspace_slug,
        external_contact_id=ext_id,
        company_name=str(lead.get("company_name") or result["normalized_company"])[:160],
        normalized_company=result["normalized_company"][:160],
        industry=result["industry"][:80],
        score=result["score"],
        priority=result["priority"],
        qualified=result["qualified"],
        routed_queue=result["routed_queue"],
        enrichment_method=result["enrichment_method"],
    )
    stmt = stmt.on_conflict_do_update(
        constraint="uq_lead_score_ws_contact",
        set_={
            "normalized_company": stmt.excluded.normalized_company,
            "industry": stmt.excluded.industry,
            "score": stmt.excluded.score,
            "priority": stmt.excluded.priority,
            "qualified": stmt.excluded.qualified,
            "routed_queue": stmt.excluded.routed_queue,
            "enrichment_method": stmt.excluded.enrichment_method,
        },
    )
    db.execute(stmt)
    db.commit()
    return {"workspace_slug": workspace_slug, "external_contact_id": ext_id, **result}
