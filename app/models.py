from datetime import datetime
from decimal import Decimal
from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, Numeric, String, Text, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


class ConnectorConnection(Base):
    __tablename__ = "connector_connections"
    __table_args__ = (
        UniqueConstraint("provider", "workspace_slug", "external_account_id", name="uq_conn_provider_ws_acct"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    provider: Mapped[str] = mapped_column(String(32), nullable=False)  # google_ads | meta_ads | hubspot | pipedrive
    workspace_slug: Mapped[str] = mapped_column(String(64), nullable=False)
    external_account_id: Mapped[str] = mapped_column(String(128), nullable=False)
    account_name: Mapped[str] = mapped_column(String(160), nullable=False)
    mode: Mapped[str] = mapped_column(String(24), nullable=False, default="synthetic_mock")  # synthetic_mock | live
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="connected")
    config_json: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class OAuthToken(Base):
    __tablename__ = "oauth_tokens"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    connection_id: Mapped[int] = mapped_column(ForeignKey("connector_connections.id", ondelete="CASCADE"), nullable=False, unique=True)
    token_type: Mapped[str] = mapped_column(String(32), nullable=False, default="Bearer")
    encrypted_access_token: Mapped[str] = mapped_column(Text, nullable=False)
    encrypted_refresh_token: Mapped[str] = mapped_column(Text, nullable=False, default="")
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    scopes: Mapped[str] = mapped_column(String(512), nullable=False, default="")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)


class SyncCheckpoint(Base):
    __tablename__ = "sync_checkpoints"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    connection_id: Mapped[int] = mapped_column(ForeignKey("connector_connections.id", ondelete="CASCADE"), nullable=False, unique=True)
    last_cursor: Mapped[str | None] = mapped_column(String(256), nullable=True)
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class SyncExecution(Base):
    __tablename__ = "sync_executions"
    __table_args__ = (Index("ix_sync_exec_started", "started_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    execution_id: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    provider: Mapped[str] = mapped_column(String(32), nullable=False)
    workspace_slug: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False)  # running | success | partial | failed
    records_fetched: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    records_pushed_warehouse: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    records_crm_synced: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    records_failed: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    retries_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error_classification: Mapped[str | None] = mapped_column(String(32), nullable=True)  # retryable | permanent
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class CrmRecordState(Base):
    __tablename__ = "crm_record_state"
    __table_args__ = (
        UniqueConstraint("provider", "workspace_slug", "entity_type", "external_id", name="uq_crm_state_ext"),
        Index("ix_crm_state_ws", "workspace_slug"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    provider: Mapped[str] = mapped_column(String(32), nullable=False)  # hubspot | pipedrive
    workspace_slug: Mapped[str] = mapped_column(String(64), nullable=False)
    entity_type: Mapped[str] = mapped_column(String(24), nullable=False)  # contact | company | deal
    external_id: Mapped[str] = mapped_column(String(128), nullable=False)
    email_or_name: Mapped[str] = mapped_column(String(200), nullable=False)
    stage_or_status: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    lead_source: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    attribution_tag: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False, default=Decimal("0.00"))
    payload_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    sync_origin: Mapped[str] = mapped_column(String(32), nullable=False, default="provider")  # provider | local
    conflict_status: Mapped[str] = mapped_column(String(24), nullable=False, default="clean")  # clean | resolved_provider | resolved_local
    provider_updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    local_updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    is_synthetic: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)


class LeadScoreRecord(Base):
    __tablename__ = "lead_score_records"
    __table_args__ = (UniqueConstraint("workspace_slug", "external_contact_id", name="uq_lead_score_ws_contact"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    workspace_slug: Mapped[str] = mapped_column(String(64), nullable=False)
    external_contact_id: Mapped[str] = mapped_column(String(128), nullable=False)
    company_name: Mapped[str] = mapped_column(String(160), nullable=False)
    normalized_company: Mapped[str] = mapped_column(String(160), nullable=False)
    industry: Mapped[str] = mapped_column(String(80), nullable=False)
    score: Mapped[int] = mapped_column(Integer, nullable=False)
    priority: Mapped[str] = mapped_column(String(16), nullable=False)  # hot | warm | cold
    qualified: Mapped[bool] = mapped_column(Boolean, nullable=False)
    routed_queue: Mapped[str] = mapped_column(String(64), nullable=False)
    enrichment_method: Mapped[str] = mapped_column(String(32), nullable=False, default="deterministic")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)
