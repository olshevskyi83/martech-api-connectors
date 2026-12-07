import uuid
from contextlib import asynccontextmanager
from threading import Lock
from typing import Any

from apscheduler.schedulers.background import BackgroundScheduler
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import SessionLocal, check_db_health, get_db
from app.enrichment import enrich_and_score_lead
from app.logging_config import get_logger, setup_logging
from app.models import ConnectorConnection, CrmRecordState, LeadScoreRecord, SyncExecution
from app.security import create_oauth_state, require_admin, verify_oauth_state
from app.connectors.crm import build_crm_authorize_url
from app.sync_service import run_connector_sync, seed_demo_connections

scheduler = BackgroundScheduler(timezone="UTC")
_sync_lock = Lock()


def _scheduled_sync_all() -> None:
    if not _sync_lock.acquire(blocking=False):
        return
    try:
        with SessionLocal() as db:
            for conn in db.scalars(select(ConnectorConnection)).all():
                try:
                    run_connector_sync(db, conn)
                except Exception:
                    pass
    finally:
        _sync_lock.release()


@asynccontextmanager
async def lifespan(app: FastAPI):
    setup_logging()
    settings = get_settings()
    get_logger().info("MarTech API Connectors starting", extra={"event": "app_startup", "details": {"port": settings.app_port}})
    if not scheduler.running:
        scheduler.add_job(_scheduled_sync_all, "interval", minutes=settings.sync_schedule_minutes, id="scheduled_sync_all", replace_existing=True)
        scheduler.start()
    yield
    if scheduler.running:
        scheduler.shutdown(wait=False)
    get_logger().info("MarTech API Connectors shutting down", extra={"event": "app_shutdown"})


app = FastAPI(title="MarTech API Connectors & CRM Automation", version=get_settings().app_version, lifespan=lifespan)
templates = Jinja2Templates(directory="app/templates")


@app.middleware("http")
async def request_id_middleware(request: Request, call_next):
    req_id = f"req-{uuid.uuid4().hex[:10]}"
    response = await call_next(request)
    response.headers["X-Request-ID"] = req_id
    return response


@app.get("/health")
def health():
    settings = get_settings()
    db_ok = check_db_health()
    return JSONResponse(
        status_code=200 if db_ok else 503,
        content={
            "status": "healthy" if db_ok else "unhealthy",
            "database": "connected" if db_ok else "disconnected",
            "version": settings.app_version,
            "git_commit": settings.git_commit,
        },
    )


@app.get("/", response_class=HTMLResponse)
def admin_dashboard(request: Request, _: str = Depends(require_admin), db: Session = Depends(get_db)):
    settings = get_settings()
    connections = db.scalars(select(ConnectorConnection).order_by(ConnectorConnection.id)).all()
    executions = db.scalars(select(SyncExecution).order_by(desc(SyncExecution.started_at)).limit(15)).all()
    leads = db.scalars(select(LeadScoreRecord).order_by(desc(LeadScoreRecord.score)).limit(15)).all()
    crm_records = db.scalars(select(CrmRecordState).order_by(desc(CrmRecordState.local_updated_at)).limit(15)).all()
    return templates.TemplateResponse(
        request,
        "dashboard.html",
        {
            "db_ok": check_db_health(),
            "version": settings.app_version,
            "git_commit": settings.git_commit,
            "warehouse_url": settings.warehouse_url,
            "connections": connections,
            "executions": executions,
            "leads": leads,
            "crm_records": crm_records,
        },
    )


@app.post("/api/fixtures/seed")
def seed_fixtures(redirect: bool = False, _: str = Depends(require_admin), db: Session = Depends(get_db)):
    res = seed_demo_connections(db)
    if redirect:
        return RedirectResponse(url="/", status_code=303)
    return res


@app.post("/api/sync/all")
def sync_all(redirect: bool = False, _: str = Depends(require_admin), db: Session = Depends(get_db)):
    results = []
    for conn in db.scalars(select(ConnectorConnection).order_by(ConnectorConnection.id)).all():
        results.append(run_connector_sync(db, conn))
    if redirect:
        return RedirectResponse(url="/", status_code=303)
    return {"results": results}


@app.post("/api/sync/{connection_id}")
def sync_one(connection_id: int, redirect: bool = False, _: str = Depends(require_admin), db: Session = Depends(get_db)):
    conn = db.scalar(select(ConnectorConnection).where(ConnectorConnection.id == connection_id))
    if not conn:
        raise HTTPException(status_code=404, detail="Connection not found")
    res = run_connector_sync(db, conn)
    if redirect:
        return RedirectResponse(url="/", status_code=303)
    return res


@app.post("/api/leads/enrich")
def enrich_lead_endpoint(payload: dict[str, Any], _: str = Depends(require_admin), db: Session = Depends(get_db)):
    ws = str(payload.get("workspace_slug", "northstar"))
    return enrich_and_score_lead(db, ws, payload)


@app.get("/api/oauth/{provider}/authorize")
def oauth_authorize(provider: str, workspace_slug: str = "northstar", redirect_uri: str = "http://127.0.0.1:3006/api/oauth/callback", _: str = Depends(require_admin)):
    if provider not in ("hubspot", "pipedrive"):
        raise HTTPException(status_code=400, detail="Unsupported OAuth authorize provider")
    state = create_oauth_state(provider, workspace_slug)
    return {"authorize_url": build_crm_authorize_url(provider, redirect_uri, state), "state": state}


@app.get("/api/oauth/{provider}/callback")
def oauth_callback(provider: str, code: str, state: str, _: str = Depends(require_admin)):
    try:
        prov, ws = verify_oauth_state(state, provider)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"status": "state_verified", "provider": prov, "workspace_slug": ws, "code_received": bool(code)}


@app.get("/api/executions")
def list_executions(limit: int = 20, _: str = Depends(require_admin), db: Session = Depends(get_db)):
    rows = db.scalars(select(SyncExecution).order_by(desc(SyncExecution.started_at)).limit(limit)).all()
    return {
        "executions": [
            {
                "execution_id": r.execution_id,
                "provider": r.provider,
                "workspace_slug": r.workspace_slug,
                "status": r.status,
                "records_fetched": r.records_fetched,
                "records_pushed_warehouse": r.records_pushed_warehouse,
                "records_crm_synced": r.records_crm_synced,
                "retries_count": r.retries_count,
                "started_at": r.started_at.isoformat() if r.started_at else None,
            }
            for r in rows
        ]
    }
