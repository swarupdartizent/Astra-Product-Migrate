"""Control-plane data model.

The control plane holds platform metadata only: tenants, identities, role assignments,
secret references (never values), the audit log and trace summaries. Customer estate data
lives in each tenant's own database (see `tenancy`).
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any, ClassVar

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    Numeric,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    type_annotation_map: ClassVar[dict[Any, Any]] = {dict[str, Any]: JSONB, uuid.UUID: UUID(as_uuid=True)}


def _uuid() -> uuid.UUID:
    return uuid.uuid4()


class User(Base):
    """A person, or the identity of a registered agent (kind 'agent'). Agent identities never sign in,
    never hold roles and can never approve, decide or release anything (enforced in the database)."""

    __tablename__ = "users"
    __table_args__ = (UniqueConstraint("issuer", "subject", name="uq_users_identity"),
                      CheckConstraint("kind in ('person', 'agent')", name="ck_user_kind"))

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    kind: Mapped[str] = mapped_column(String(10), default="person", server_default="person")
    email: Mapped[str] = mapped_column(String(320), unique=True)
    display_name: Mapped[str] = mapped_column(String(200))
    issuer: Mapped[str | None] = mapped_column(String(500))
    subject: Mapped[str | None] = mapped_column(String(255))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Programme(Base):
    __tablename__ = "programmes"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    name: Mapped[str] = mapped_column(String(200), unique=True)
    description: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    # I12: the programme's shared playbook
    source_adapter: Mapped[str | None] = mapped_column(String(120))
    target_adapter: Mapped[str | None] = mapped_column(String(120))
    blueprint_template: Mapped[str | None] = mapped_column(String(100))
    packs: Mapped[list[str]] = mapped_column(JSONB, default=list)
    segments: Mapped[list[str]] = mapped_column(JSONB, default=list)
    mci_config: Mapped[dict[str, Any]] = mapped_column(default=dict)
    band_effort_weeks: Mapped[dict[str, Any]] = mapped_column(default=lambda: {"simple": 8, "medium": 16,
                                                                               "complex": 26})


class Partner(Base):
    __tablename__ = "partners"
    __table_args__ = (UniqueConstraint("programme_id", "name", name="uq_partner_name"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    programme_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("programmes.id", ondelete="RESTRICT"))
    name: Mapped[str] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


TENANT_STATUSES = ("provisioning", "active", "migrating", "deleting", "deleted", "failed")


class Tenant(Base):
    """One customer estate: isolated database, own role and own encryption key."""

    __tablename__ = "tenants"
    __table_args__ = (
        CheckConstraint(f"status in {TENANT_STATUSES!r}", name="ck_tenant_status"),
        CheckConstraint("session_timeout_minutes between 5 and 1440", name="ck_tenant_session_timeout"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    slug: Mapped[str] = mapped_column(String(40), unique=True)
    name: Mapped[str] = mapped_column(String(200))
    region_code: Mapped[str] = mapped_column(String(40))
    programme_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("programmes.id", ondelete="RESTRICT"))
    partner_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("partners.id", ondelete="RESTRICT"))
    segment: Mapped[str | None] = mapped_column(String(100))
    status: Mapped[str] = mapped_column(String(20), default="provisioning")
    status_detail: Mapped[str | None] = mapped_column(Text)
    db_name: Mapped[str] = mapped_column(String(63))
    db_role: Mapped[str] = mapped_column(String(63))
    key_name: Mapped[str] = mapped_column(String(100))
    mfa_required: Mapped[bool] = mapped_column(Boolean, default=True)
    session_timeout_minutes: Mapped[int] = mapped_column(Integer, default=480)
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class RegionMigration(Base):
    """The only way a tenant's region can change (E01.F1.S2)."""

    __tablename__ = "region_migrations"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id", ondelete="RESTRICT"))
    from_region: Mapped[str] = mapped_column(String(40))
    to_region: Mapped[str] = mapped_column(String(40))
    reason: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), default="running")
    detail: Mapped[dict[str, Any]] = mapped_column(default=dict)
    requested_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    requested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


SCOPE_TYPES = ("platform", "programme", "partner", "tenant", "project")


class RoleAssignment(Base):
    __tablename__ = "role_assignments"
    __table_args__ = (
        CheckConstraint(f"scope_type in {SCOPE_TYPES!r}", name="ck_role_scope_type"),
        CheckConstraint("(scope_type = 'platform') = (scope_id is null)", name="ck_role_scope_id"),
        Index("uq_role_assignment", "user_id", "role", "scope_type", "scope_id", unique=True,
              postgresql_nulls_not_distinct=True),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    role: Mapped[str] = mapped_column(String(60))
    scope_type: Mapped[str] = mapped_column(String(20))
    scope_id: Mapped[uuid.UUID | None] = mapped_column()
    granted_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    granted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ConnectorSecret(Base):
    """Reference to a secret held in the vault. The value is never stored here."""

    __tablename__ = "connector_secrets"
    __table_args__ = (UniqueConstraint("tenant_id", "name", name="uq_connector_secret_name"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(100))
    description: Mapped[str] = mapped_column(Text, default="")
    vault_path: Mapped[str] = mapped_column(String(300))
    current_version: Mapped[int] = mapped_column(Integer, default=1)
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    rotated_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    rotated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_read_by: Mapped[str | None] = mapped_column(String(200))


class AuditEvent(Base):
    """Write-once, hash-chained audit log (E01.F3.S1). UPDATE/DELETE/TRUNCATE are blocked in the database."""

    __tablename__ = "audit_events"
    __table_args__ = (
        Index("ix_audit_ts", "occurred_at"),
        Index("ix_audit_tenant", "tenant_id", "occurred_at"),
        Index("ix_audit_actor", "actor_id", "occurred_at"),
        Index("ix_audit_project", "project_id", "occurred_at"),
    )

    seq: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    actor_type: Mapped[str] = mapped_column(String(10))  # user | agent | system
    actor_id: Mapped[str] = mapped_column(String(200))
    actor_name: Mapped[str] = mapped_column(String(200))
    action: Mapped[str] = mapped_column(String(100))
    outcome: Mapped[str] = mapped_column(String(20))  # success | denied | failure
    tenant_id: Mapped[uuid.UUID | None] = mapped_column()
    project_id: Mapped[uuid.UUID | None] = mapped_column()
    target_type: Mapped[str | None] = mapped_column(String(60))
    target_id: Mapped[str | None] = mapped_column(String(200))
    details: Mapped[dict[str, Any]] = mapped_column(default=dict)
    trace_id: Mapped[str | None] = mapped_column(String(32))
    prev_hash: Mapped[str] = mapped_column(String(64))
    hash: Mapped[str] = mapped_column(String(64), unique=True)


PACK_STATUSES = ("draft", "published", "deprecated")


class Pack(Base):
    """One version of a pack. Published versions are immutable (enforced in the database)."""

    __tablename__ = "packs"
    __table_args__ = (
        UniqueConstraint("name", "version", name="uq_pack_version"),
        CheckConstraint(f"status in {PACK_STATUSES!r}", name="ck_pack_status"),
        Index("ix_pack_name", "name"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    name: Mapped[str] = mapped_column(String(64))
    version: Mapped[str] = mapped_column(String(32))
    version_sort: Mapped[list[int]] = mapped_column(ARRAY(Integer))
    type: Mapped[str] = mapped_column(String(30))
    title: Mapped[str] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(20), default="draft")
    manifest: Mapped[dict[str, Any]] = mapped_column()
    digest: Mapped[str] = mapped_column(String(64))
    test_report: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    tests_passed: Mapped[bool | None] = mapped_column(Boolean)
    reviewed_by_name: Mapped[str | None] = mapped_column(String(200))
    reviewed_by_role: Mapped[str | None] = mapped_column(String(200))
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[str] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    published_by: Mapped[str | None] = mapped_column(String(200))
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class PackFile(Base):
    __tablename__ = "pack_files"

    pack_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("packs.id", ondelete="CASCADE"), primary_key=True)
    path: Mapped[str] = mapped_column(String(300), primary_key=True)
    sha256: Mapped[str] = mapped_column(String(64))
    size: Mapped[int] = mapped_column(Integer)
    content: Mapped[bytes] = mapped_column(LargeBinary)


class Project(Base):
    """A migration project inside a tenant (customer estate)."""

    __tablename__ = "projects"
    __table_args__ = (UniqueConstraint("tenant_id", "name", name="uq_project_name"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id", ondelete="RESTRICT"))
    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(20), default="configuring")
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


BLUEPRINT_STATUSES = ("draft", "approved", "superseded", "rejected")


class BlueprintVersion(Base):
    """One saved version of a project's blueprint. The text is also committed to the tenant's git repository."""

    __tablename__ = "blueprint_versions"
    __table_args__ = (
        UniqueConstraint("project_id", "number", name="uq_blueprint_version"),
        CheckConstraint(f"status in {BLUEPRINT_STATUSES!r}", name="ck_blueprint_status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    number: Mapped[int] = mapped_column(Integer)
    yaml_text: Mapped[str] = mapped_column(Text)
    content: Mapped[dict[str, Any]] = mapped_column()
    commit_sha: Mapped[str] = mapped_column(String(40))
    message: Mapped[str] = mapped_column(Text)
    template: Mapped[str | None] = mapped_column(String(200))
    author_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    status: Mapped[str] = mapped_column(String(20), default="draft")
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class BlueprintApproval(Base):
    __tablename__ = "blueprint_approvals"
    __table_args__ = (UniqueConstraint("version_id", "user_id", name="uq_blueprint_approval"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    version_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("blueprint_versions.id", ondelete="CASCADE"))
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    role: Mapped[str] = mapped_column(String(60))
    decision: Mapped[str] = mapped_column(String(10))  # approve | reject
    reason: Mapped[str] = mapped_column(Text, default="")
    decided_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Decision(Base):
    """A recorded human decision: a pack rule conflict (CF-04) or a loosening approval (CF-05)."""

    __tablename__ = "decisions"
    __table_args__ = (
        UniqueConstraint("project_id", "kind", "fingerprint", name="uq_decision"),
        CheckConstraint("kind in ('setting_conflict', 'loosening')", name="ck_decision_kind"),
        CheckConstraint("status in ('open', 'decided', 'rejected')", name="ck_decision_status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id", ondelete="RESTRICT"))
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(30))
    fingerprint: Mapped[str] = mapped_column(String(64))
    subject: Mapped[str] = mapped_column(String(200))  # setting key
    context: Mapped[dict[str, Any]] = mapped_column()  # values, packs, effective value, ...
    status: Mapped[str] = mapped_column(String(20), default="open")
    chosen_value: Mapped[dict[str, Any] | None] = mapped_column(JSONB)  # {"value": ...}
    reason: Mapped[str | None] = mapped_column(Text)
    requested_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    decided_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class BlueprintTemplate(Base):
    __tablename__ = "blueprint_templates"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    name: Mapped[str] = mapped_column(String(100), unique=True)
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    yaml_text: Mapped[str] = mapped_column(Text)
    created_by: Mapped[str] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AuditAnchor(Base):
    """Chain head signed with a vault-held key. A rewrite of history by anyone with database
    access but without the signing key is detected at verification."""

    __tablename__ = "audit_anchors"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    anchored_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    head_seq: Mapped[int] = mapped_column(BigInteger)
    head_hash: Mapped[str] = mapped_column(String(64))
    signature: Mapped[str] = mapped_column(Text)
    key_name: Mapped[str] = mapped_column(String(100))
    key_version: Mapped[int] = mapped_column(Integer)


class TraceSpan(Base):
    """Summary of every finished span, for cost and time reporting (E01.F3.S2)."""

    __tablename__ = "trace_spans"
    __table_args__ = (
        Index("ix_span_trace", "trace_id"),
        Index("ix_span_started", "started_at"),
        Index("ix_span_project", "project_id", "started_at"),
    )

    span_id: Mapped[str] = mapped_column(String(16), primary_key=True)
    trace_id: Mapped[str] = mapped_column(String(32))
    parent_span_id: Mapped[str | None] = mapped_column(String(16))
    name: Mapped[str] = mapped_column(String(200))
    kind: Mapped[str] = mapped_column(String(20))
    category: Mapped[str] = mapped_column(String(20))  # http | db | agent | tool | load | job | other
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    duration_ms: Mapped[float] = mapped_column(Float)
    status: Mapped[str] = mapped_column(String(10))
    tenant_id: Mapped[str | None] = mapped_column(String(36))
    project_id: Mapped[str | None] = mapped_column(String(36))
    stage: Mapped[str | None] = mapped_column(String(40))
    agent: Mapped[str | None] = mapped_column(String(100))
    model: Mapped[str | None] = mapped_column(String(100))
    cost_usd: Mapped[float | None] = mapped_column(Float)
    attributes: Mapped[dict[str, Any]] = mapped_column(default=dict)


# ============================================================================ I3: runtime and AI governance

JOB_STATUSES = ("queued", "running", "succeeded", "failed", "cancelled")


class Job(Base):
    """Durable background work (tenant provisioning, region moves, agent runs, agent tests).
    Workers claim jobs with SELECT ... FOR UPDATE SKIP LOCKED, so any number of workers can run."""

    __tablename__ = "jobs"
    __table_args__ = (
        CheckConstraint(f"status in {JOB_STATUSES!r}", name="ck_job_status"),
        Index("ix_job_claim", "status", "run_after"),
        Index("ix_job_tenant", "tenant_id", "created_at"),
        Index("ix_job_project", "project_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    kind: Mapped[str] = mapped_column(String(60))
    status: Mapped[str] = mapped_column(String(20), default="queued")
    title: Mapped[str] = mapped_column(String(300))
    payload: Mapped[dict[str, Any]] = mapped_column(default=dict)
    result: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    error: Mapped[str | None] = mapped_column(Text)
    progress: Mapped[int] = mapped_column(Integer, default=0)
    progress_message: Mapped[str | None] = mapped_column(Text)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, default=1)
    run_after: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    locked_by: Mapped[str | None] = mapped_column(String(120))
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("tenants.id", ondelete="RESTRICT"))
    project_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    actor: Mapped[dict[str, Any]] = mapped_column()  # {"type", "id", "name"} of whoever asked for the work
    trace_id: Mapped[str | None] = mapped_column(String(32))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


PROVIDER_KINDS = ("anthropic", "anthropic_foundry", "azure_openai")


class ModelProvider(Base):
    """An enterprise model endpoint. The credential is held in the vault; only its path is stored here.
    A provider can be enabled only when its terms say customer data is not used for training."""

    __tablename__ = "model_providers"
    __table_args__ = (CheckConstraint(f"kind in {PROVIDER_KINDS!r}", name="ck_provider_kind"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    name: Mapped[str] = mapped_column(String(100), unique=True)
    kind: Mapped[str] = mapped_column(String(30))
    endpoint: Mapped[str | None] = mapped_column(String(500))
    api_version: Mapped[str | None] = mapped_column(String(40))
    secret_path: Mapped[str | None] = mapped_column(String(300))
    credential_version: Mapped[int | None] = mapped_column(Integer)
    no_training_terms: Mapped[bool] = mapped_column(Boolean, default=False)
    terms_reference: Mapped[str] = mapped_column(Text, default="")
    options: Mapped[dict[str, Any]] = mapped_column(default=dict)
    prices: Mapped[dict[str, Any]] = mapped_column(default=dict)  # model id -> USD per million tokens
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    check_status: Mapped[str] = mapped_column(String(20), default="unchecked")  # unchecked | ok | failed
    check_detail: Mapped[str | None] = mapped_column(Text)
    checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ModelAlias(Base):
    """Agents name a model alias (for example 'reasoning'), never a provider. Changing the alias
    changes the model for every agent without changing any agent."""

    __tablename__ = "model_aliases"

    alias: Mapped[str] = mapped_column(String(60), primary_key=True)
    provider_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("model_providers.id", ondelete="RESTRICT"))
    model: Mapped[str] = mapped_column(String(120))
    description: Mapped[str] = mapped_column(Text, default="")
    updated_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ModelCall(Base):
    """One call through the model gateway: which model and version answered, tokens, cost and time.
    Prompts and answers are not stored here (they may hold customer data). Append-only."""

    __tablename__ = "model_calls"
    __table_args__ = (
        Index("ix_model_call_ts", "created_at"),
        Index("ix_model_call_agent", "agent_name", "created_at"),
        Index("ix_model_call_run", "agent_run_id"),
        Index("ix_model_call_tenant", "tenant_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    provider_id: Mapped[uuid.UUID | None] = mapped_column()
    provider_name: Mapped[str] = mapped_column(String(100))
    provider_kind: Mapped[str] = mapped_column(String(30))
    alias: Mapped[str | None] = mapped_column(String(60))
    requested_model: Mapped[str] = mapped_column(String(120))
    served_model: Mapped[str | None] = mapped_column(String(120))
    api_version: Mapped[str | None] = mapped_column(String(40))
    sdk_version: Mapped[str | None] = mapped_column(String(40))
    request_id: Mapped[str | None] = mapped_column(String(120))
    agent_name: Mapped[str | None] = mapped_column(String(64))
    agent_version: Mapped[str | None] = mapped_column(String(32))
    agent_run_id: Mapped[uuid.UUID | None] = mapped_column()
    test_run_id: Mapped[uuid.UUID | None] = mapped_column()
    tenant_id: Mapped[uuid.UUID | None] = mapped_column()
    project_id: Mapped[uuid.UUID | None] = mapped_column()
    region_code: Mapped[str | None] = mapped_column(String(40))
    region_pinned: Mapped[bool | None] = mapped_column(Boolean)
    status: Mapped[str] = mapped_column(String(20))  # ok | refused | error
    stop_reason: Mapped[str | None] = mapped_column(String(40))
    error: Mapped[str | None] = mapped_column(Text)
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cache_read_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cache_write_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cost_usd: Mapped[float | None] = mapped_column(Float)
    latency_ms: Mapped[float] = mapped_column(Float, default=0)
    trace_id: Mapped[str | None] = mapped_column(String(32))


class Agent(Base):
    """A registered agent. Each agent has its own identity (a users row of kind 'agent') so every
    action it takes is attributable, and so the database can refuse it as an approver."""

    __tablename__ = "agents"

    name: Mapped[str] = mapped_column(String(64), primary_key=True)
    title: Mapped[str] = mapped_column(String(200))
    team: Mapped[str] = mapped_column(String(30))
    identity_user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


AGENT_VERSION_STATUSES = ("draft", "released", "deprecated")


class AgentVersion(Base):
    """One version of an agent: role, prompt, allowed tools, guardrails, oversight and test suite.
    Released versions are immutable (enforced in the database)."""

    __tablename__ = "agent_versions"
    __table_args__ = (
        UniqueConstraint("agent_name", "version", name="uq_agent_version"),
        CheckConstraint(f"status in {AGENT_VERSION_STATUSES!r}", name="ck_agent_version_status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    agent_name: Mapped[str] = mapped_column(ForeignKey("agents.name", ondelete="RESTRICT"))
    version: Mapped[str] = mapped_column(String(32))
    version_sort: Mapped[list[int]] = mapped_column(ARRAY(Integer))
    manifest: Mapped[dict[str, Any]] = mapped_column()
    digest: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(20), default="draft")
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    released_test_run_id: Mapped[uuid.UUID | None] = mapped_column()
    released_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    released_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    release_note: Mapped[str | None] = mapped_column(Text)


TEST_RUN_STATUSES = ("queued", "running", "passed", "failed", "blocked", "error")


class AgentTestRun(Base):
    __tablename__ = "agent_test_runs"
    __table_args__ = (
        CheckConstraint(f"status in {TEST_RUN_STATUSES!r}", name="ck_agent_test_status"),
        Index("ix_agent_test_version", "agent_version_id", "started_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    agent_version_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("agent_versions.id", ondelete="CASCADE"))
    digest: Mapped[str] = mapped_column(String(64))  # manifest digest the suite ran against
    status: Mapped[str] = mapped_column(String(20), default="queued")
    job_id: Mapped[uuid.UUID | None] = mapped_column()
    started_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    summary: Mapped[dict[str, Any]] = mapped_column(default=dict)
    results: Mapped[dict[str, Any]] = mapped_column(default=dict)  # {"cases": [...]}
    cost_usd: Mapped[float] = mapped_column(Float, default=0)


class ProjectAgentPin(Base):
    """A project runs exactly the agent versions it is pinned to (E02.F1.S1)."""

    __tablename__ = "project_agent_pins"

    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True)
    agent_name: Mapped[str] = mapped_column(ForeignKey("agents.name", ondelete="RESTRICT"), primary_key=True)
    version: Mapped[str] = mapped_column(String(32))
    reason: Mapped[str] = mapped_column(Text, default="")
    pinned_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    pinned_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


AGENT_RUN_STATUSES = ("queued", "running", "succeeded", "failed", "blocked", "cancelled")


class AgentRun(Base):
    """Metadata of one agent run. The objective, transcript and output live in the tenant's own
    database, because they may contain customer data."""

    __tablename__ = "agent_runs"
    __table_args__ = (
        CheckConstraint(f"status in {AGENT_RUN_STATUSES!r}", name="ck_agent_run_status"),
        Index("ix_agent_run_project", "project_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id", ondelete="RESTRICT"))
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    agent_name: Mapped[str] = mapped_column(ForeignKey("agents.name", ondelete="RESTRICT"))
    agent_version: Mapped[str] = mapped_column(String(32))
    parent_run_id: Mapped[uuid.UUID | None] = mapped_column()
    status: Mapped[str] = mapped_column(String(20), default="queued")
    status_detail: Mapped[str | None] = mapped_column(Text)
    requested_by: Mapped[dict[str, Any]] = mapped_column()  # actor
    job_id: Mapped[uuid.UUID | None] = mapped_column()
    model_calls: Mapped[int] = mapped_column(Integer, default=0)
    tool_calls: Mapped[int] = mapped_column(Integer, default=0)
    denied_tool_calls: Mapped[int] = mapped_column(Integer, default=0)
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cost_usd: Mapped[float] = mapped_column(Float, default=0)
    skills: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB)  # approved project skills used
    trace_id: Mapped[str | None] = mapped_column(String(32))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


REVIEW_KINDS = ("decision", "screening_flag", "proposal")
REVIEW_STATUSES = ("open", "resolved", "dismissed", "rejected", "changes_requested")
REVIEW_RISKS = ("low", "medium", "high", "critical")
REVIEW_COMPLIANCE = ("none", "relevant", "critical")
REVIEW_OUTCOMES = ("approved", "rejected", "changed", "dismissed")


class ReviewItem(Base):
    """The review queue: every decision an agent asks for, every screening flag and every proposal,
    each with an owner. Only people resolve items (enforced in the database)."""

    __tablename__ = "review_items"
    __table_args__ = (
        CheckConstraint(f"kind in {REVIEW_KINDS!r}", name="ck_review_kind"),
        CheckConstraint(f"status in {REVIEW_STATUSES!r}", name="ck_review_status"),
        CheckConstraint(f"risk in {REVIEW_RISKS!r}", name="ck_review_risk"),
        CheckConstraint(f"compliance in {REVIEW_COMPLIANCE!r}", name="ck_review_compliance"),
        CheckConstraint("required_approvals in (1, 2)", name="ck_review_required_approvals"),
        Index("ix_review_project", "project_id", "status", "created_at"),
        Index("ix_review_pattern", "tenant_id", "pattern_key", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id", ondelete="RESTRICT"))
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(20))
    title: Mapped[str] = mapped_column(String(300))
    question: Mapped[str] = mapped_column(Text)
    options: Mapped[list[str]] = mapped_column(JSONB, default=list)
    context: Mapped[dict[str, Any]] = mapped_column(default=dict)
    owner_role: Mapped[str] = mapped_column(String(60))
    owner_user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    requested_by: Mapped[dict[str, Any]] = mapped_column()  # actor
    agent_run_id: Mapped[uuid.UUID | None] = mapped_column()
    status: Mapped[str] = mapped_column(String(20), default="open")
    resolution: Mapped[str | None] = mapped_column(Text)
    resolution_note: Mapped[str | None] = mapped_column(Text)
    resolved_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    # I8: what the workbench sorts, filters and checks by
    stream: Mapped[str | None] = mapped_column(String(30))
    segment: Mapped[str | None] = mapped_column(String(100))
    subject_type: Mapped[str] = mapped_column(String(40), default="decision")
    risk: Mapped[str] = mapped_column(String(10), default="medium")
    confidence: Mapped[float | None] = mapped_column(Float)
    compliance: Mapped[str] = mapped_column(String(10), default="none")
    compliance_controls: Mapped[list[str]] = mapped_column(JSONB, default=list)
    required_approvals: Mapped[int] = mapped_column(SmallInteger, default=1)
    pattern_key: Mapped[str | None] = mapped_column(String(200))
    evidence: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    outcome: Mapped[str | None] = mapped_column(String(20))
    changed_value: Mapped[str | None] = mapped_column(Text)
    follow_up_run_id: Mapped[uuid.UUID | None] = mapped_column()


class ReviewApproval(Base):
    """One person's approval of a review item. Two-person items need two rows from different people
    (enforced in the database, as is that the requester cannot approve)."""

    __tablename__ = "review_approvals"

    item_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("review_items.id", ondelete="CASCADE"), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), primary_key=True)
    option: Mapped[str] = mapped_column(Text)
    note: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    bulk_batch_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("review_bulk_batches.id"))


class ReviewBulkBatch(Base):
    """One reviewer's approval of several open items that share an evidence pattern (E16.F1.S5). Never for
    compliance-critical items (enforced in the database)."""

    __tablename__ = "review_bulk_batches"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"))
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    pattern_key: Mapped[str] = mapped_column(String(200))
    option: Mapped[str] = mapped_column(Text)
    note: Mapped[str] = mapped_column(Text)
    item_ids: Mapped[list[str]] = mapped_column(JSONB)
    decided_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class SourceConnection(Base):
    """A read-only connection from a tenant to a legacy estate, through a source adapter pack (E05.F2.S1).
    The password is a connector secret reference (`secret://name`); its value stays in the vault."""

    __tablename__ = "source_connections"
    __table_args__ = (UniqueConstraint("tenant_id", "name", name="uq_source_connection_name"),
                      CheckConstraint("engine in ('sqlserver', 'sqlanywhere')", name="ck_source_engine"))

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id", ondelete="RESTRICT"))
    project_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("projects.id", ondelete="SET NULL"))
    name: Mapped[str] = mapped_column(String(100))
    adapter: Mapped[str] = mapped_column(String(100))  # pack ref name@version
    engine: Mapped[str] = mapped_column(String(20))
    host: Mapped[str] = mapped_column(String(255))
    port: Mapped[int] = mapped_column(Integer)
    database: Mapped[str] = mapped_column(String(128))
    username: Mapped[str] = mapped_column(String(128))
    password_ref: Mapped[str] = mapped_column(String(100))
    encrypt: Mapped[bool] = mapped_column(Boolean, default=True)
    last_check: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


ADAPTER_RUN_KINDS = ("check", "harvest", "extract")


class AdapterRun(Base):
    """Metadata of one adapter operation. Object names, rows and documents stay in the tenant database."""

    __tablename__ = "adapter_runs"
    __table_args__ = (
        CheckConstraint(f"kind in {ADAPTER_RUN_KINDS!r}", name="ck_adapter_run_kind"),
        CheckConstraint("status in ('queued', 'running', 'succeeded', 'failed', 'blocked', 'cancelled')",
                        name="ck_adapter_run_status"),
        Index("ix_adapter_run_conn", "connection_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id", ondelete="RESTRICT"))
    connection_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("source_connections.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(20))
    mode: Mapped[str | None] = mapped_column(String(10))  # full | delta for extract
    adapter: Mapped[str] = mapped_column(String(100))
    status: Mapped[str] = mapped_column(String(20), default="queued")
    status_detail: Mapped[str | None] = mapped_column(Text)
    summary: Mapped[dict[str, Any]] = mapped_column(default=dict)
    job_id: Mapped[uuid.UUID | None] = mapped_column()
    requested_by: Mapped[dict[str, Any]] = mapped_column()
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class CuratedTrap(Base):
    """A trap added by a curator for an adapter (all versions), on top of the traps the pack ships (E05.F2.S4)."""

    __tablename__ = "curated_traps"
    __table_args__ = (UniqueConstraint("adapter_name", "trap_id", name="uq_curated_trap"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    adapter_name: Mapped[str] = mapped_column(String(64))
    trap_id: Mapped[str] = mapped_column(String(64))
    definition: Mapped[dict[str, Any]] = mapped_column()
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    reason: Mapped[str] = mapped_column(Text)
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class TargetBaseline(Base):
    """Named, versioned baseline metadata of a target product, as provided by its vendor (E05.F3.S1)."""

    __tablename__ = "target_baselines"
    __table_args__ = (UniqueConstraint("adapter_name", "name", name="uq_target_baseline"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    adapter_name: Mapped[str] = mapped_column(String(64))
    name: Mapped[str] = mapped_column(String(100))
    product_version: Mapped[str] = mapped_column(String(60))
    provided_by: Mapped[str] = mapped_column(String(200))
    provided_on: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    content: Mapped[dict[str, Any]] = mapped_column()
    digest: Mapped[str] = mapped_column(String(64))
    object_count: Mapped[int] = mapped_column(Integer)
    synthetic: Mapped[bool] = mapped_column(Boolean, default=False)
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ProjectBaseline(Base):
    """A project is pinned to exactly one target baseline version."""

    __tablename__ = "project_baselines"

    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True)
    baseline_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("target_baselines.id", ondelete="RESTRICT"))
    reason: Mapped[str] = mapped_column(Text)
    pinned_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    pinned_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class TargetConnection(Base):
    """A target system's API endpoint for loads. Credentials are connector secret references."""

    __tablename__ = "target_connections"
    __table_args__ = (UniqueConstraint("tenant_id", "name", name="uq_target_connection_name"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id", ondelete="RESTRICT"))
    name: Mapped[str] = mapped_column(String(100))
    adapter: Mapped[str] = mapped_column(String(100))
    base_url: Mapped[str] = mapped_column(String(500))
    client_id: Mapped[str] = mapped_column(String(200))
    client_secret_ref: Mapped[str] = mapped_column(String(100))
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class LoadCall(Base):
    """Every call made to load data into a target, with its result (E05.F3.S2). Append-only."""

    __tablename__ = "load_calls"
    __table_args__ = (Index("ix_load_call_conn", "connection_id", "created_at"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    tenant_id: Mapped[uuid.UUID] = mapped_column()
    connection_id: Mapped[uuid.UUID] = mapped_column()
    adapter: Mapped[str] = mapped_column(String(100))
    entity: Mapped[str | None] = mapped_column(String(64))
    method: Mapped[str] = mapped_column(String(10))
    path: Mapped[str] = mapped_column(String(500))
    status_code: Mapped[int | None] = mapped_column(Integer)
    outcome: Mapped[str] = mapped_column(String(20))  # ok | rejected | rate_limited | error
    records: Mapped[int] = mapped_column(Integer, default=0)
    waited_ms: Mapped[float] = mapped_column(Float, default=0)
    latency_ms: Mapped[float] = mapped_column(Float, default=0)
    rate_limit_remaining: Mapped[str | None] = mapped_column(String(40))
    error: Mapped[str | None] = mapped_column(Text)
    trace_id: Mapped[str | None] = mapped_column(String(32))


class GoldenRun(Base):
    """One run of a golden dataset with exact pack versions and digests (E22.F1.S1)."""

    __tablename__ = "golden_runs"
    __table_args__ = (Index("ix_golden_run_dataset", "dataset", "started_at"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    dataset: Mapped[str] = mapped_column(String(200))  # adapter ref : dataset name
    packs: Mapped[dict[str, Any]] = mapped_column()  # {ref: digest}
    status: Mapped[str] = mapped_column(String(20), default="queued")  # queued|running|passed|failed|blocked|error
    status_detail: Mapped[str | None] = mapped_column(Text)
    scorecard: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    keep: Mapped[bool] = mapped_column(Boolean, default=False)
    job_id: Mapped[uuid.UUID | None] = mapped_column()
    started_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ActivityImport(Base):
    """A file of login and query records imported for a source connection. Records stay in the tenant DB."""

    __tablename__ = "activity_imports"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id", ondelete="RESTRICT"))
    connection_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("source_connections.id", ondelete="CASCADE"))
    filename: Mapped[str] = mapped_column(String(255))
    sha256: Mapped[str] = mapped_column(String(64))
    records: Mapped[int] = mapped_column(Integer)
    first_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class DiscoveryRun(Base):
    """One discovery of a source estate for a project (E08). Results and the knowledge graph live in the
    tenant database; this row holds status, phase outcomes and counts."""

    __tablename__ = "discovery_runs"
    __table_args__ = (
        CheckConstraint("status in ('queued', 'running', 'succeeded', 'failed', 'blocked', 'cancelled')",
                        name="ck_discovery_status"),
        Index("ix_discovery_project", "project_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id", ondelete="RESTRICT"))
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    connection_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("source_connections.id", ondelete="CASCADE"))
    adapter: Mapped[str] = mapped_column(String(100))
    status: Mapped[str] = mapped_column(String(20), default="queued")
    status_detail: Mapped[str | None] = mapped_column(Text)
    as_of: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    window_days: Mapped[int] = mapped_column(Integer, default=90)
    phases: Mapped[dict[str, Any]] = mapped_column(default=dict)
    summary: Mapped[dict[str, Any]] = mapped_column(default=dict)
    job_id: Mapped[uuid.UUID | None] = mapped_column()
    requested_by: Mapped[dict[str, Any]] = mapped_column()
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class CoverageReport(Base):
    """Discovery coverage per stream, with gaps. The discovery gate needs an accepted report whose blocking
    gaps are all waived by a person with a reason (E08.F3.S1)."""

    __tablename__ = "coverage_reports"
    __table_args__ = (
        CheckConstraint("status in ('draft', 'accepted', 'rejected', 'superseded')", name="ck_coverage_status"),
        Index("ix_coverage_project", "project_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id", ondelete="RESTRICT"))
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    discovery_run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("discovery_runs.id", ondelete="CASCADE"))
    coverage_pct: Mapped[int] = mapped_column(Integer)
    streams: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    gaps: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    waivers: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    status: Mapped[str] = mapped_column(String(20), default="draft")
    decided_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decision_note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


STAGE_STATUSES = ("not_started", "blocked", "in_progress", "done")


class ProjectStage(Base):
    __tablename__ = "project_stages"
    __table_args__ = (CheckConstraint(f"status in {STAGE_STATUSES!r}", name="ck_stage_status"),)

    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True)
    stage: Mapped[str] = mapped_column(String(40), primary_key=True)
    status: Mapped[str] = mapped_column(String(20), default="not_started")
    note: Mapped[str] = mapped_column(Text, default="")
    updated_by: Mapped[dict[str, Any]] = mapped_column()  # actor
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


RUN_STATUSES = "status in ('queued', 'running', 'succeeded', 'failed', 'blocked', 'cancelled')"


class DeltaRun(Base):
    """One version delta of a project's source estate against its pinned target baseline (E09.F1). The
    differences live in the tenant database; this row holds status, counts and the digests."""

    __tablename__ = "delta_runs"
    __table_args__ = (CheckConstraint(RUN_STATUSES, name="ck_delta_status"),
                      Index("ix_delta_project", "project_id", "created_at"))

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id", ondelete="RESTRICT"))
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    connection_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("source_connections.id", ondelete="CASCADE"))
    baseline_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("target_baselines.id", ondelete="RESTRICT"))
    standard_baseline_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("target_baselines.id", ondelete="RESTRICT"))
    status: Mapped[str] = mapped_column(String(20), default="queued")
    status_detail: Mapped[str | None] = mapped_column(Text)
    counts: Mapped[dict[str, Any]] = mapped_column(default=dict)
    origin_counts: Mapped[dict[str, Any]] = mapped_column(default=dict)
    not_in_scope: Mapped[int] = mapped_column(Integer, default=0)
    new_in_target: Mapped[int] = mapped_column(Integer, default=0)
    input_digest: Mapped[str | None] = mapped_column(String(64))
    result_digest: Mapped[str | None] = mapped_column(String(64))
    advice: Mapped[dict[str, Any]] = mapped_column(default=dict)
    job_id: Mapped[uuid.UUID | None] = mapped_column()
    requested_by: Mapped[dict[str, Any]] = mapped_column()
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ConversionRun(Base):
    """Conversion of a source estate's code to the target dialect, compiled and tested on the workbench
    (E10.F1). Converted code and test results live in the tenant database."""

    __tablename__ = "conversion_runs"
    __table_args__ = (CheckConstraint(RUN_STATUSES, name="ck_conversion_status"),
                      Index("ix_conversion_project", "project_id", "created_at"))

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id", ondelete="RESTRICT"))
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    connection_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("source_connections.id", ondelete="CASCADE"))
    baseline_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("target_baselines.id", ondelete="RESTRICT"))
    source_dialect: Mapped[str] = mapped_column(String(30))
    target_dialect: Mapped[str] = mapped_column(String(30))
    status: Mapped[str] = mapped_column(String(20), default="queued")
    status_detail: Mapped[str | None] = mapped_column(Text)
    summary: Mapped[dict[str, Any]] = mapped_column(default=dict)
    job_id: Mapped[uuid.UUID | None] = mapped_column()
    requested_by: Mapped[dict[str, Any]] = mapped_column()
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


CHECKLIST_STATUSES = ("open", "in_progress", "done", "not_applicable")


class ChecklistItem(Base):
    """One item of a project's hosting checklist (E10.F2.S1), with an owner and a status."""

    __tablename__ = "checklist_items"
    __table_args__ = (UniqueConstraint("project_id", "key", name="uq_checklist_key"),
                      CheckConstraint(f"status in {CHECKLIST_STATUSES!r}", name="ck_checklist_status"))

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id", ondelete="RESTRICT"))
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    key: Mapped[str] = mapped_column(String(100))
    category: Mapped[str] = mapped_column(String(40))
    title: Mapped[str] = mapped_column(String(300))
    detail: Mapped[str] = mapped_column(Text, default="")
    source: Mapped[dict[str, Any]] = mapped_column(default=dict)  # {"kind": "adapter"|"generic", ...}
    owner_user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    owner_role: Mapped[str] = mapped_column(String(60))
    status: Mapped[str] = mapped_column(String(20), default="open")
    note: Mapped[str] = mapped_column(Text, default="")
    updated_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class PlanBaseline(Base):
    """An approved (or proposed) version of a project's plan (E11.F5.S1). The snapshot lives in the tenant
    database; this row holds its digest, summary, reason and decision. Only people decide (database trigger)."""

    __tablename__ = "plan_baselines"
    __table_args__ = (UniqueConstraint("project_id", "number", name="uq_plan_baseline_number"),
                      CheckConstraint("status in ('proposed', 'approved', 'rejected', 'superseded')",
                                      name="ck_plan_baseline_status"))

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id", ondelete="RESTRICT"))
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    number: Mapped[int] = mapped_column(Integer)
    digest: Mapped[str] = mapped_column(String(64))
    summary: Mapped[dict[str, Any]] = mapped_column(default=dict)
    changes: Mapped[dict[str, Any]] = mapped_column(default=dict)  # diff counts against the approved baseline
    reason: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), default="proposed")
    proposed_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    decided_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decision_note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


GAP_ROUTES = ("configuration", "customer_extension", "vendor_product_change", "process_change")


class Gap(Base):
    """A difference the target does not cover (E19.F1). Vendor product changes become plan dependencies and are
    ranked across a programme's customers by the migrations they block."""

    __tablename__ = "gaps"
    __table_args__ = (CheckConstraint(f"route is null or route in {GAP_ROUTES!r}", name="ck_gap_route"),
                      CheckConstraint("status in ('open', 'closed')", name="ck_gap_status"),
                      Index("ix_gap_project", "project_id", "status"))

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id", ondelete="RESTRICT"))
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    title: Mapped[str] = mapped_column(String(300))
    detail: Mapped[str] = mapped_column(Text, default="")
    scope_key: Mapped[str | None] = mapped_column(String(400))
    route: Mapped[str | None] = mapped_column(String(30))
    owner_user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    product: Mapped[str | None] = mapped_column(String(100))  # target adapter name, for vendor changes
    vendor_ref: Mapped[str | None] = mapped_column(String(100))  # the vendor's own reference, to group requests
    blocks_waves: Mapped[list[str]] = mapped_column(JSONB, default=list)
    status: Mapped[str] = mapped_column(String(20), default="open")
    close_note: Mapped[str | None] = mapped_column(Text)
    closed_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class PresalesEstimate(Base):
    """A pre-sales sizing (E11.F5.S4). Clearly an estimate; kept so proposals can be traced to their inputs."""

    __tablename__ = "presales_estimates"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    name: Mapped[str] = mapped_column(String(200))
    programme_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("programmes.id", ondelete="RESTRICT"))
    estimation_packs: Mapped[list[str]] = mapped_column(JSONB, default=list)
    questionnaire: Mapped[dict[str, Any]] = mapped_column()
    sample: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    result: Mapped[dict[str, Any]] = mapped_column()
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class DesignRun(Base):
    """One design pass (I9): proposals for mappings, configuration, forms, code, integrations, reports, pages and
    security profiles. The items themselves live in the tenant database."""

    __tablename__ = "design_runs"
    __table_args__ = (CheckConstraint(RUN_STATUSES, name="ck_design_run_status"),
                      Index("ix_design_run_project", "project_id", "created_at"))

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id", ondelete="RESTRICT"))
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    connection_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("source_connections.id", ondelete="CASCADE"))
    status: Mapped[str] = mapped_column(String(20), default="queued")
    status_detail: Mapped[str | None] = mapped_column(Text)
    summary: Mapped[dict[str, Any]] = mapped_column(default=dict)
    job_id: Mapped[uuid.UUID | None] = mapped_column()
    requested_by: Mapped[dict[str, Any]] = mapped_column()
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


BUILD_KINDS = ("transformation", "code_object")
BUILD_STATUSES = ("generated", "tests_failed", "tests_passed", "approved", "superseded")


class BuildArtifact(Base):
    """A versioned piece of generated code (transformation code or modernized customer code). It is approved only
    when the tests of exactly this version passed, by a person (enforced in the database); only approved artifacts
    may run."""

    __tablename__ = "build_artifacts"
    __table_args__ = (
        UniqueConstraint("project_id", "kind", "name", "version", name="uq_build_artifact_version"),
        CheckConstraint(f"kind in {BUILD_KINDS!r}", name="ck_build_kind"),
        CheckConstraint(f"status in {BUILD_STATUSES!r}", name="ck_build_status"),
        CheckConstraint("status <> 'approved' OR (tests_digest = digest AND approved_by IS NOT NULL)",
                        name="ck_build_approved_needs_passing_tests"),
        CheckConstraint("status not in ('tests_passed', 'approved') OR tests_digest = digest",
                        name="ck_build_passed_is_this_version"),
        Index("ix_build_project", "project_id", "kind", "name"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id", ondelete="RESTRICT"))
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(20))
    name: Mapped[str] = mapped_column(String(300))
    version: Mapped[int] = mapped_column(Integer)
    digest: Mapped[str] = mapped_column(String(64))
    inputs_digest: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(20), default="generated")
    tests_digest: Mapped[str | None] = mapped_column(String(64))
    test_summary: Mapped[dict[str, Any]] = mapped_column(default=dict)
    created_by: Mapped[dict[str, Any]] = mapped_column()
    approved_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    approval_note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


LOAD_KINDS = ("rehearsal", "load", "delta", "reload")


class LoadRun(Base):
    """A numbered load (E13.F1.S1): pinned transformation code, pack versions and input extract, so it can be repeated
    exactly. A rehearsal transforms, validates and reconciles without sending anything to the target."""

    __tablename__ = "load_runs"
    __table_args__ = (
        UniqueConstraint("project_id", "number", name="uq_load_run_number"),
        CheckConstraint(f"kind in {LOAD_KINDS!r}", name="ck_load_run_kind"),
        CheckConstraint(RUN_STATUSES, name="ck_load_run_status"),
        CheckConstraint("kind = 'rehearsal' OR target_connection_id IS NOT NULL", name="ck_load_needs_target"),
        Index("ix_load_run_project", "project_id", "number"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id", ondelete="RESTRICT"))
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    number: Mapped[int] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(String(20))
    parent_run_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("load_runs.id"))
    extract_run_id: Mapped[uuid.UUID | None] = mapped_column()
    target_connection_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("target_connections.id"))
    segment: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    artifacts: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    packs: Mapped[dict[str, Any]] = mapped_column()
    input_digest: Mapped[str] = mapped_column(String(64))
    result_digest: Mapped[str | None] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(20), default="queued")
    status_detail: Mapped[str | None] = mapped_column(Text)
    summary: Mapped[dict[str, Any]] = mapped_column(default=dict)
    job_id: Mapped[uuid.UUID | None] = mapped_column()
    requested_by: Mapped[dict[str, Any]] = mapped_column()
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ReconBreak(Base):
    """A reconciliation break (E14.F1.S2, E15.F1.S2). It has an owner until it is closed with a reason (database)."""

    __tablename__ = "recon_breaks"
    __table_args__ = (
        CheckConstraint("origin in ('load', 'coexistence')", name="ck_break_origin"),
        CheckConstraint("status in ('open', 'closed')", name="ck_break_status"),
        CheckConstraint("status <> 'closed' OR (owner_user_id IS NOT NULL AND closed_by IS NOT NULL AND "
                        "length(coalesce(close_reason, '')) >= 10)", name="ck_break_close_needs_owner_and_reason"),
        Index("ix_break_project", "project_id", "status", "origin"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id", ondelete="RESTRICT"))
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    origin: Mapped[str] = mapped_column(String(20))
    load_run_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("load_runs.id", ondelete="CASCADE"))
    scope: Mapped[str] = mapped_column(String(300))
    measure: Mapped[str] = mapped_column(String(200))
    source_value: Mapped[Decimal | None] = mapped_column(Numeric(24, 2))
    target_value: Mapped[Decimal | None] = mapped_column(Numeric(24, 2))
    difference: Mapped[Decimal | None] = mapped_column(Numeric(24, 2))
    detail: Mapped[str] = mapped_column(Text)
    owner_role: Mapped[str] = mapped_column(String(60))
    owner_user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    status: Mapped[str] = mapped_column(String(20), default="open")
    close_reason: Mapped[str | None] = mapped_column(Text)
    closed_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ParityRun(Base):
    """A parity comparison (E14.F2): rating, report, workflow or period-close results from both systems."""

    __tablename__ = "parity_runs"
    __table_args__ = (CheckConstraint("kind in ('rating', 'report', 'workflow', 'period_close')",
                                      name="ck_parity_kind"),
                      Index("ix_parity_project", "project_id", "created_at"))

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id", ondelete="RESTRICT"))
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(20))
    name: Mapped[str] = mapped_column(String(200))
    spec: Mapped[dict[str, Any]] = mapped_column()
    summary: Mapped[dict[str, Any]] = mapped_column()
    source_sha256: Mapped[str] = mapped_column(String(64))
    target_sha256: Mapped[str] = mapped_column(String(64))
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class CoexistenceSchedule(Base):
    """Daily reconciliation of shared entities while both systems run (E15.F1.S2)."""

    __tablename__ = "coexistence_schedules"
    __table_args__ = (CheckConstraint("hour_utc between 0 and 23", name="ck_coexistence_hour"),)

    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id", ondelete="RESTRICT"))
    connection_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("source_connections.id", ondelete="CASCADE"))
    enabled: Mapped[bool] = mapped_column(Boolean)
    hour_utc: Mapped[int] = mapped_column(SmallInteger)
    owner_user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    next_run_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))


class GateEvidence(Base):
    """A person's attestation that a gate condition is met, with its evidence (E17.F1.S1)."""

    __tablename__ = "gate_evidence"
    __table_args__ = (CheckConstraint("length(note) >= 10", name="ck_gate_evidence_note"),)

    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True)
    gate: Mapped[str] = mapped_column(String(30), primary_key=True)
    item_key: Mapped[str] = mapped_column(String(200), primary_key=True)
    note: Mapped[str] = mapped_column(Text)
    reference: Mapped[str | None] = mapped_column(String(1000))
    attested_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    attested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class GateApproval(Base):
    """One person's approval of a gate for one role, bound to the checklist as it was (its digest)."""

    __tablename__ = "gate_approvals"
    __table_args__ = (
        UniqueConstraint("project_id", "gate", "checklist_digest", "user_id", name="uq_gate_approval_person"),
        UniqueConstraint("project_id", "gate", "checklist_digest", "role", name="uq_gate_approval_role"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    gate: Mapped[str] = mapped_column(String(30))
    role: Mapped[str] = mapped_column(String(60))
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    checklist_digest: Mapped[str] = mapped_column(String(64))
    note: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class GatePass(Base):
    """A gate passed: its checklist as it was, approved by every required role (enforced in the database)."""

    __tablename__ = "gate_passes"
    __table_args__ = (UniqueConstraint("project_id", "gate", "checklist_digest", name="uq_gate_pass"),
                      Index("ix_gate_pass_project", "project_id", "gate", "created_at"))

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    gate: Mapped[str] = mapped_column(String(30))
    checklist_digest: Mapped[str] = mapped_column(String(64))
    required_roles: Mapped[list[str]] = mapped_column(ARRAY(String(60)))
    checklist: Mapped[dict[str, Any]] = mapped_column()
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ProofPack(Base):
    """A signed proof pack (E17.F2.S1). Its content stays in the tenant database; it never changes once signed."""

    __tablename__ = "proof_packs"
    __table_args__ = (UniqueConstraint("project_id", "number", name="uq_proof_pack_number"),
                      CheckConstraint("scope in ('project', 'wave')", name="ck_proof_scope"),
                      CheckConstraint("(scope = 'wave') = (wave IS NOT NULL)", name="ck_proof_wave"))

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id", ondelete="RESTRICT"))
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    number: Mapped[int] = mapped_column(Integer)
    scope: Mapped[str] = mapped_column(String(10))
    wave: Mapped[str | None] = mapped_column(String(40))
    json_sha256: Mapped[str] = mapped_column(String(64))
    pdf_sha256: Mapped[str] = mapped_column(String(64))
    signature: Mapped[str] = mapped_column(Text)
    signing_key: Mapped[str] = mapped_column(String(100))
    key_version: Mapped[int] = mapped_column(Integer)
    summary: Mapped[dict[str, Any]] = mapped_column()
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Pod(Base):
    """A delivery team of a partner; capacity is how many customers it migrates at once (per programme wave)."""

    __tablename__ = "pods"
    __table_args__ = (UniqueConstraint("partner_id", "name", name="uq_pod_name"),
                      CheckConstraint("capacity between 1 and 50", name="ck_pod_capacity"))

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    partner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("partners.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(100))
    capacity: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ProgrammeWave(Base):
    __tablename__ = "programme_waves"
    __table_args__ = (UniqueConstraint("programme_id", "key", name="uq_programme_wave"),
                      CheckConstraint("end_date >= start_date", name="ck_programme_wave_dates"))

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    programme_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("programmes.id", ondelete="CASCADE"))
    key: Mapped[str] = mapped_column(String(40))
    name: Mapped[str] = mapped_column(String(100))
    start_date: Mapped[date] = mapped_column(Date)
    end_date: Mapped[date] = mapped_column(Date)


class CustomerConsent(Base):
    """A customer's consent to a light fleet scan (E18.F2.S1). Never edited; revoked consents stay revoked."""

    __tablename__ = "customer_consents"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"))
    signatory_name: Mapped[str] = mapped_column(String(200))
    signatory_title: Mapped[str] = mapped_column(String(200))
    scope: Mapped[str] = mapped_column(Text)
    reference: Mapped[str] = mapped_column(String(1000))
    recorded_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    revoke_reason: Mapped[str | None] = mapped_column(Text)


class FleetScan(Base):
    """A light scan of one customer's estate: metadata and counts only, never business values (E18.F2.S1).
    Only aggregate measures are kept, so they can be shown across the programme."""

    __tablename__ = "fleet_scans"
    __table_args__ = (CheckConstraint(RUN_STATUSES, name="ck_fleet_scan_status"),
                      Index("ix_fleet_scan_tenant", "tenant_id", "created_at"))

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"))
    programme_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("programmes.id", ondelete="CASCADE"))
    connection_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("source_connections.id", ondelete="CASCADE"))
    consent_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("customer_consents.id"))
    status: Mapped[str] = mapped_column(String(20), default="queued")
    status_detail: Mapped[str | None] = mapped_column(Text)
    measures: Mapped[dict[str, Any]] = mapped_column(default=dict)
    mci: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    job_id: Mapped[uuid.UUID | None] = mapped_column()
    requested_by: Mapped[dict[str, Any]] = mapped_column()
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class PortfolioPlan(Base):
    """A solved schedule of the programme's customers across waves and pods (E18.F3.S1)."""

    __tablename__ = "portfolio_plans"
    __table_args__ = (UniqueConstraint("programme_id", "number", name="uq_portfolio_plan_number"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    programme_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("programmes.id", ondelete="CASCADE"))
    number: Mapped[int] = mapped_column(Integer)
    result: Mapped[dict[str, Any]] = mapped_column()
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class MciWeightVersion(Base):
    """One numbered, dated set of Complexity Index weights, ranges and band limits of a programme (E18.F2.S3).
    Append-only: a change of weights, by hand or by recalibration from actual effort, is a new version."""

    __tablename__ = "mci_weight_versions"
    __table_args__ = (UniqueConstraint("programme_id", "number", name="uq_mci_version"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    programme_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("programmes.id", ondelete="CASCADE"))
    number: Mapped[int] = mapped_column(Integer)
    weights: Mapped[dict[str, Any]] = mapped_column()
    ranges: Mapped[dict[str, Any]] = mapped_column()
    bands: Mapped[dict[str, Any]] = mapped_column()
    source: Mapped[str] = mapped_column(String(20))
    after_wave: Mapped[str | None] = mapped_column(String(40))
    basis: Mapped[dict[str, Any]] = mapped_column()
    reason: Mapped[str] = mapped_column(Text)
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class BandContract(Base):
    """A customer's contracted complexity band. Once contracted, later weights versions never change it."""

    __tablename__ = "band_contracts"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    programme_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("programmes.id", ondelete="CASCADE"))
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), unique=True)
    band: Mapped[str] = mapped_column(String(20))
    score: Mapped[float] = mapped_column(Numeric)
    weights_version: Mapped[int] = mapped_column(Integer)
    scan_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("fleet_scans.id"))
    reference: Mapped[str] = mapped_column(String(300))
    contracted_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    contracted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Release(Base):
    """An evaluated release (E22.F1.S2): its scorecard and what changed against the previous released one. A
    release with regressions is recorded as blocked; the database refuses `released` with regressions."""

    __tablename__ = "releases"
    __table_args__ = (CheckConstraint("status in ('released', 'blocked')", name="ck_release_status"),
                      CheckConstraint("status <> 'released' OR regressions = '[]'::jsonb",
                                      name="ck_release_no_regressions"),
                      CheckConstraint("length(reason) >= 10", name="ck_release_reason"),
                      Index("ix_release_created", "created_at"))

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    name: Mapped[str] = mapped_column(String(60))
    status: Mapped[str] = mapped_column(String(20))
    scorecard: Mapped[dict[str, Any]] = mapped_column()
    baseline_release: Mapped[str | None] = mapped_column(String(60))
    regressions: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    improved: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    reason: Mapped[str] = mapped_column(Text)
    recorded_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


# ------------------------------------------------------------------ agentification (I15)

class ProcessLogImport(Base):
    """A file of process events (workflow history, tasks, tickets) imported for a source connection (E08.F2.S4).
    The events stay in the tenant database."""

    __tablename__ = "process_log_imports"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id", ondelete="RESTRICT"))
    connection_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("source_connections.id", ondelete="CASCADE"))
    filename: Mapped[str] = mapped_column(String(255))
    sha256: Mapped[str] = mapped_column(String(64))
    records: Mapped[int] = mapped_column(Integer)
    cases: Mapped[int] = mapped_column(Integer)
    processes: Mapped[list[str]] = mapped_column(JSONB)
    first_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class DigitalWorker(Base):
    """A Digital Worker designed for one workflow (E20). The worker runs in the customer's estate; the platform
    holds its design, certificates, autonomy level and alerts. `token_hash` is the SHA-256 of the worker's
    production token, which is shown once at release."""

    __tablename__ = "digital_workers"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"))
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(120))
    process: Mapped[str] = mapped_column(String(300))
    candidate: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    status: Mapped[str] = mapped_column(String(20), default="draft")
    autonomy_level: Mapped[int | None] = mapped_column(Integer)
    confirmed_level: Mapped[int | None] = mapped_column(Integer)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    endpoint_url: Mapped[str | None] = mapped_column(String(500))
    endpoint_secret: Mapped[str | None] = mapped_column(String(300))
    token_hash: Mapped[str | None] = mapped_column(String(64))
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(),
                                                 onupdate=func.now())


class WorkerDesign(Base):
    """One version of a Digital Worker's design (append-only)."""

    __tablename__ = "worker_designs"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    worker_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("digital_workers.id", ondelete="CASCADE"))
    version: Mapped[int] = mapped_column(Integer)
    outcome_contract: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    guardrails: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB)
    autonomy: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    risk_record: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    complete: Mapped[bool] = mapped_column(Boolean)
    digest: Mapped[str] = mapped_column(String(64))
    note: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class WorkerDesignApproval(Base):
    """Approval of a complete design by someone other than its author (enforced in the database)."""

    __tablename__ = "worker_design_approvals"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    design_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("worker_designs.id", ondelete="CASCADE"), unique=True)
    approved_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    note: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class WorkerCertificate(Base):
    """A signed test range certificate: one passing run, bound to the design version and the scenario set."""

    __tablename__ = "worker_certificates"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    worker_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("digital_workers.id", ondelete="CASCADE"))
    design_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("worker_designs.id"))
    design_digest: Mapped[str] = mapped_column(String(64))
    run_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), unique=True)
    scenario_digest: Mapped[str] = mapped_column(String(64))
    max_level: Mapped[int] = mapped_column(Integer)
    summary: Mapped[dict[str, Any]] = mapped_column(JSONB)
    signature: Mapped[str] = mapped_column(Text)
    key_version: Mapped[int] = mapped_column(Integer)
    issued_for: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    issued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class WorkerAutonomyChange(Base):
    """Every change of a worker's autonomy level (append-only): release, raise, rollback, automatic rollback."""

    __tablename__ = "worker_autonomy_changes"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    worker_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("digital_workers.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(20))
    from_level: Mapped[int | None] = mapped_column(Integer)
    to_level: Mapped[int] = mapped_column(Integer)
    certificate_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("worker_certificates.id"))
    reason: Mapped[str] = mapped_column(Text)
    changed_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class WorkerAlert(Base):
    """An alert to a worker's named owner: a guardrail breach, drift of a contract measure, or an override or
    error rate above its limit. One open alert per worker, kind and key."""

    __tablename__ = "worker_alerts"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    worker_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("digital_workers.id", ondelete="CASCADE"))
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(30))
    key: Mapped[str] = mapped_column(String(120))
    message: Mapped[str] = mapped_column(Text)
    detail: Mapped[dict[str, Any]] = mapped_column(JSONB)
    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    status: Mapped[str] = mapped_column(String(20), default="open")
    acknowledged_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


# ------------------------------------------------------------------ shared learning and assistants (I16)

class SharingAgreement(Base):
    """Whether a tenant's contract allows its anonymised patterns to be shared (E21.F1.S2). Append-only: the latest
    record decides, and with no record sharing is off."""

    __tablename__ = "sharing_agreements"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"))
    allowed: Mapped[bool] = mapped_column(Boolean)
    reference: Mapped[str] = mapped_column(String(500))
    note: Mapped[str | None] = mapped_column(Text)
    recorded_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class MemoryBatch(Base):
    """Anonymised patterns from one tenant, waiting for a person's sample check before they are shared."""

    __tablename__ = "memory_batches"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"))
    agreement_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("sharing_agreements.id"))
    status: Mapped[str] = mapped_column(String(20), default="sampling")
    patterns: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    sample: Mapped[list[int]] = mapped_column(JSONB)
    built_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    built_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    decided_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decision_note: Mapped[str | None] = mapped_column(Text)


class MemorySampleCheck(Base):
    """A person's check of one sampled pattern in a batch (append-only)."""

    __tablename__ = "memory_sample_checks"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    batch_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("memory_batches.id", ondelete="CASCADE"))
    pattern_index: Mapped[int] = mapped_column(Integer)
    clean: Mapped[bool] = mapped_column(Boolean)
    note: Mapped[str | None] = mapped_column(Text)
    checked_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    checked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class SharedPattern(Base):
    """A pattern in shared memory. It carries no tenant reference (append-only)."""

    __tablename__ = "shared_patterns"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    batch_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("memory_batches.id"))
    subject_type: Mapped[str] = mapped_column(String(40))
    pattern_key: Mapped[str] = mapped_column(String(200))
    content: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ProjectSkill(Base):
    """A skill drafted from repeated corrections or errors in a project (E21.F2.S1); used only once a person
    approves it. Skills add advice to an agent's instructions and never change its guardrails or tools."""

    __tablename__ = "project_skills"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"))
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    source_key: Mapped[str] = mapped_column(String(250))
    origin: Mapped[str] = mapped_column(String(20))
    agent_name: Mapped[str | None] = mapped_column(String(64))
    title: Mapped[str] = mapped_column(String(300))
    text: Mapped[str] = mapped_column(Text)
    evidence: Mapped[dict[str, Any]] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(String(20), default="draft")
    digest: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    decided_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decision_note: Mapped[str | None] = mapped_column(Text)


class OntologyProposal(Base):
    """A proposed change to a domain pack's ontology from a project (E06.F3.S1). Evidence is anonymised when the
    proposal arrives; curators never see the tenant or project."""

    __tablename__ = "ontology_proposals"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"))
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    pack_name: Mapped[str] = mapped_column(String(64))
    base_version: Mapped[str] = mapped_column(String(40))
    kind: Mapped[str] = mapped_column(String(30))
    concept: Mapped[str | None] = mapped_column(String(200))
    label: Mapped[str] = mapped_column(String(200))
    definition: Mapped[str] = mapped_column(Text)
    evidence: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(String(20), default="open")
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    decided_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decision_note: Mapped[str | None] = mapped_column(Text)
    released_in: Mapped[str | None] = mapped_column(String(110))


# ------------------------------------------------------------------ integration (I17)

class AuditStream(Base):
    """A tenant's audit log streamed to its own security monitoring tool (E01.F3.S3). `cursor_seq` is the last
    audit sequence number delivered; delivery is at least once, and every event carries its seq and hash."""

    __tablename__ = "audit_streams"
    __table_args__ = (UniqueConstraint("tenant_id", "name", name="uq_audit_stream_name"),
                      CheckConstraint("kind in ('splunk', 'sentinel')", name="ck_audit_stream_kind"))

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(80))
    kind: Mapped[str] = mapped_column(String(20))
    endpoint: Mapped[str] = mapped_column(String(500))
    settings: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    secret_ref: Mapped[str] = mapped_column(String(300))
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    cursor_seq: Mapped[int] = mapped_column(BigInteger, default=0)
    delivered_total: Mapped[int] = mapped_column(BigInteger, default=0)
    last_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(Text)
    consecutive_failures: Mapped[int] = mapped_column(Integer, default=0)
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class SecurityAlert(Base):
    """An alert to a tenant's security lead: an audit stream that failed or fell behind. One unresolved alert per
    source and kind; it is resolved when the source recovers."""

    __tablename__ = "security_alerts"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"))
    source: Mapped[str] = mapped_column(String(40))
    source_id: Mapped[uuid.UUID] = mapped_column()
    kind: Mapped[str] = mapped_column(String(30))
    message: Mapped[str] = mapped_column(Text)
    detail: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    status: Mapped[str] = mapped_column(String(20), default="open")
    acknowledged_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


SYNC_DIRECTIONS = ("source_to_target", "target_to_source", "both")
SYNC_CONFLICT_RULES = ("source_wins", "target_wins", "newest_wins", "review")


class CoexistenceSync(Base):
    """Synchronisation of shared entities while both systems run (E15.F2.S1): the connections and how often."""

    __tablename__ = "coexistence_sync"
    __table_args__ = (CheckConstraint("interval_minutes between 5 and 1440", name="ck_sync_interval"),)

    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id", ondelete="RESTRICT"))
    source_connection_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("source_connections.id", ondelete="CASCADE"))
    target_connection_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("target_connections.id", ondelete="SET NULL"))
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    interval_minutes: Mapped[int] = mapped_column(Integer, default=15)
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    next_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class SyncRule(Base):
    """How one shared entity is synchronised: the direction and the named conflict rule."""

    __tablename__ = "sync_rules"
    __table_args__ = (
        CheckConstraint("direction in ('source_to_target', 'target_to_source', 'both')", name="ck_sync_direction"),
        CheckConstraint("conflict_rule in ('source_wins', 'target_wins', 'newest_wins', 'review')",
                        name="ck_sync_conflict_rule"),
    )

    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True)
    entity: Mapped[str] = mapped_column(String(100), primary_key=True)
    tenant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tenants.id", ondelete="RESTRICT"))
    direction: Mapped[str] = mapped_column(String(20))
    conflict_rule: Mapped[str] = mapped_column(String(20))
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    updated_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())