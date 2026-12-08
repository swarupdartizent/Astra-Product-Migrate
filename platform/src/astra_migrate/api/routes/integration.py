"""Integration (I17): audit log streaming to the tenant's security monitoring tool with its alerts (E01.F3.S3), and
coexistence synchronisation of shared entities (E15.F2.S1). See docs/siem.md and docs/loads.md."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from astra_migrate import audit, siem
from astra_migrate.adapters.contract import SourceAdapterContent
from astra_migrate.adapters.jobs import AdapterError, adapter_pack, content_of
from astra_migrate.adapters.target import TargetError, target_pack
from astra_migrate.api.errors import conflict, invalid, not_found
from astra_migrate.config import get_settings
from astra_migrate.connector_secrets import REF_RE
from astra_migrate.db.control import get_session
from astra_migrate.db.models import (
    SYNC_CONFLICT_RULES,
    SYNC_DIRECTIONS,
    AuditStream,
    CoexistenceSync,
    ConnectorSecret,
    SecurityAlert,
    SourceConnection,
    SyncRule,
    TargetConnection,
    Tenant,
    User,
)
from astra_migrate.jobs.runner import enqueue
from astra_migrate.loads import sync
from astra_migrate.security.principal import CurrentPrincipal, project_for, tenant_for
from astra_migrate.security.rbac import P
from astra_migrate.tenancy.service import migrate_tenant_schema, tenant_connection
from astra_migrate.vault import get_vault

router = APIRouter(tags=["integration"])
DB = Annotated[Session, Depends(get_session)]


def _name(s: Session, uid: uuid.UUID | None) -> str | None:
    u = s.get(User, uid) if uid else None
    return u.display_name if u else None


# ------------------------------------------------------------------ audit streams (E01.F3.S3)

class StreamIn(BaseModel):
    name: str = Field(min_length=3, max_length=80, pattern=r"^[A-Za-z0-9][A-Za-z0-9 _\-]*$")
    kind: Literal["splunk", "sentinel"]
    endpoint: str = Field(min_length=8, max_length=500)
    settings: dict[str, str] = Field(default_factory=dict)
    secret_ref: str = Field(description="secret://name of the HEC token (Splunk) or the client secret (Sentinel)")
    start: Literal["now", "all"] = Field("now", description="Stream from now on, or the tenant's whole audit log")


class StreamPatch(BaseModel):
    enabled: bool | None = None
    endpoint: str | None = Field(default=None, min_length=8, max_length=500)
    settings: dict[str, str] | None = None
    secret_ref: str | None = None


def _check_secret(s: Session, t: Tenant, ref: str) -> str:
    m = REF_RE.match(ref.strip())
    if not m:
        raise invalid("secret_ref", "Secret references look like secret://name.")
    if s.scalar(select(ConnectorSecret).where(ConnectorSecret.tenant_id == t.id,
                                              ConnectorSecret.name == m.group(1))) is None:
        raise invalid("secret_ref", f"No secret named '{m.group(1)}' in this tenant. Add it under Secrets first.")
    return ref.strip()


def _config(kind: str, endpoint: str, settings: dict[str, str]) -> tuple[str, dict[str, str]]:
    try:
        return siem.check_config(kind, endpoint, settings,
                                 allow_insecure=get_settings().siem_allow_insecure_loopback)
    except siem.StreamError as e:
        raise invalid("endpoint" if "endpoint" in str(e).lower() or "HTTPS" in str(e) else "settings",
                      str(e)) from e


def _stream_out(s: Session, st: AuditStream) -> dict[str, Any]:
    alerts = list(s.scalars(select(SecurityAlert).where(SecurityAlert.source_id == st.id,
                                                        SecurityAlert.status != "resolved")))
    return {"id": st.id, "tenant_id": st.tenant_id, "name": st.name, "kind": st.kind, "endpoint": st.endpoint,
            "settings": st.settings, "secret_ref": st.secret_ref, "enabled": st.enabled, "cursor_seq": st.cursor_seq,
            "delivered_total": st.delivered_total, "last_attempt_at": st.last_attempt_at,
            "last_success_at": st.last_success_at, "last_error": st.last_error,
            "consecutive_failures": st.consecutive_failures, "created_by": _name(s, st.created_by),
            "created_at": st.created_at, "updated_by": _name(s, st.updated_by), "updated_at": st.updated_at,
            "lag": siem.lag(s, st), "max_delay_seconds": int(siem.MAX_DELAY.total_seconds()),
            "open_alerts": [_alert_out(s, a) for a in alerts]}


def _stream(s: Session, principal: Any, stream_id: uuid.UUID, perm: P) -> tuple[Tenant, AuditStream]:
    st = s.get(AuditStream, stream_id)
    if st is None:
        raise not_found("audit stream")
    t = tenant_for(s, principal, st.tenant_id, perm)
    return t, st


@router.get("/tenants/{tenant_id}/audit-streams")
def list_streams(tenant_id: uuid.UUID, principal: CurrentPrincipal, s: DB) -> dict[str, Any]:
    t = tenant_for(s, principal, tenant_id, P.AUDIT_READ)
    rows = s.scalars(select(AuditStream).where(AuditStream.tenant_id == t.id).order_by(AuditStream.name))
    return {"streams": [_stream_out(s, st) for st in rows], "can_manage": principal.has_on_tenant(P.TENANT_POLICY, t),
            "kinds": list(siem.KINDS), "max_delay_seconds": int(siem.MAX_DELAY.total_seconds()),
            "tick_seconds": siem.TICK_SECONDS}


@router.post("/tenants/{tenant_id}/audit-streams", status_code=201)
def create_stream(tenant_id: uuid.UUID, body: StreamIn, principal: CurrentPrincipal, s: DB) -> dict[str, Any]:
    """Stream the tenant's audit log to its own security monitoring tool."""
    t = tenant_for(s, principal, tenant_id, P.TENANT_POLICY)
    endpoint, settings = _config(body.kind, body.endpoint, body.settings)
    ref = _check_secret(s, t, body.secret_ref)
    if s.scalar(select(AuditStream).where(AuditStream.tenant_id == t.id, AuditStream.name == body.name.strip())):
        raise conflict("Name taken", "This tenant already has an audit stream with that name.")
    st = AuditStream(tenant_id=t.id, name=body.name.strip(), kind=body.kind, endpoint=endpoint, settings=settings,
                     secret_ref=ref, enabled=True, cursor_seq=siem.head_seq(s) if body.start == "now" else 0,
                     delivered_total=0, consecutive_failures=0, created_by=principal.user.id,
                     updated_by=principal.user.id)
    s.add(st)
    s.flush()
    audit.record(s, principal.actor, "audit_stream.created", tenant_id=t.id, target_type="audit_stream",
                 target_id=str(st.id), details={"name": st.name, "kind": st.kind, "endpoint": endpoint,
                                                "settings": settings, "start": body.start})
    return _stream_out(s, st)


@router.patch("/audit-streams/{stream_id}")
def update_stream(stream_id: uuid.UUID, body: StreamPatch, principal: CurrentPrincipal, s: DB) -> dict[str, Any]:
    t, st = _stream(s, principal, stream_id, P.TENANT_POLICY)
    changes: dict[str, Any] = {}
    if body.endpoint is not None or body.settings is not None:
        endpoint, settings = _config(st.kind, body.endpoint if body.endpoint is not None else st.endpoint,
                                     body.settings if body.settings is not None else dict(st.settings))
        st.endpoint, st.settings = endpoint, settings
        changes.update(endpoint=endpoint, settings=settings)
    if body.secret_ref is not None:
        st.secret_ref = _check_secret(s, t, body.secret_ref)
        changes["secret_ref"] = st.secret_ref
    if body.enabled is not None:
        st.enabled = body.enabled
        changes["enabled"] = body.enabled
    if not changes:
        raise invalid("body", "Nothing to change.")
    st.updated_by, st.updated_at = principal.user.id, datetime.now(UTC)
    siem.forget(st.id)
    s.flush()
    audit.record(s, principal.actor, "audit_stream.updated", tenant_id=t.id, target_type="audit_stream",
                 target_id=str(st.id), details={"name": st.name, **changes})
    return _stream_out(s, st)


@router.post("/audit-streams/{stream_id}/deliver")
def deliver_now(stream_id: uuid.UUID, principal: CurrentPrincipal, s: DB) -> dict[str, Any]:
    """Deliver what is waiting now, without waiting for the streamer. Used to check a new stream works."""
    t, st = _stream(s, principal, stream_id, P.TENANT_POLICY)
    locked = s.scalars(select(AuditStream).where(AuditStream.id == st.id).with_for_update(nowait=False)).first()
    assert locked is not None
    d = siem.deliver(s, locked)
    out = {"sent": d.sent, "batches": d.batches, "caught_up": d.caught_up, "error": d.error,
           "stream": _stream_out(s, locked)}
    # recorded after sending: an audit insert holds the audit log's lock until commit, which must not span the sends
    audit.record(s, principal.actor, "audit_stream.delivery_requested", tenant_id=t.id, target_type="audit_stream",
                 target_id=str(st.id), details={"name": st.name, "sent": d.sent, "error": d.error})
    return out


def _alert_out(s: Session, a: SecurityAlert) -> dict[str, Any]:
    return {"id": a.id, "tenant_id": a.tenant_id, "source": a.source, "source_id": a.source_id, "kind": a.kind,
            "message": a.message, "detail": a.detail, "status": a.status,
            "acknowledged_by": _name(s, a.acknowledged_by), "acknowledged_at": a.acknowledged_at,
            "resolved_at": a.resolved_at, "created_at": a.created_at}


@router.get("/tenants/{tenant_id}/security-alerts")
def list_alerts(tenant_id: uuid.UUID, principal: CurrentPrincipal, s: DB,
                status: Annotated[Literal["unresolved", "open", "acknowledged", "resolved", "all"],
                                  Query()] = "unresolved") -> dict[str, Any]:
    t = tenant_for(s, principal, tenant_id, P.AUDIT_READ)
    q = select(SecurityAlert).where(SecurityAlert.tenant_id == t.id)
    if status == "unresolved":
        q = q.where(SecurityAlert.status != "resolved")
    elif status != "all":
        q = q.where(SecurityAlert.status == status)
    rows = s.scalars(q.order_by(SecurityAlert.created_at.desc()).limit(200))
    return {"alerts": [_alert_out(s, a) for a in rows], "can_acknowledge": principal.has_on_tenant(P.TENANT_POLICY, t)}


@router.post("/security-alerts/{alert_id}/acknowledge")
def acknowledge_alert(alert_id: uuid.UUID, principal: CurrentPrincipal, s: DB) -> dict[str, Any]:
    a = s.get(SecurityAlert, alert_id)
    if a is None:
        raise not_found("security alert")
    t = tenant_for(s, principal, a.tenant_id, P.TENANT_POLICY)
    if a.status != "open":
        raise conflict("Not open", f"The alert is already {a.status}.")
    a.status, a.acknowledged_by, a.acknowledged_at = "acknowledged", principal.user.id, datetime.now(UTC)
    s.flush()
    audit.record(s, principal.actor, "security_alert.acknowledged", tenant_id=t.id, target_type="security_alert",
                 target_id=str(a.id), details={"kind": a.kind, "source": a.source})
    return _alert_out(s, a)


# ------------------------------------------------------------------ coexistence sync (E15.F2.S1)

class SyncIn(BaseModel):
    source_connection_id: uuid.UUID
    target_connection_id: uuid.UUID | None = None
    enabled: bool = False
    interval_minutes: int = Field(15, ge=5, le=1440)


class RuleIn(BaseModel):
    direction: Literal["source_to_target", "target_to_source", "both"]
    conflict_rule: Literal["source_wins", "target_wins", "newest_wins", "review"]
    enabled: bool = True


def _shared(tc: Any, project_id: uuid.UUID) -> list[str]:
    return sorted({str(b.get("entity")) for (b,) in tc.execute(
        "SELECT body FROM estate.plan_items WHERE project_id = %s AND kind = 'coexistence'", (project_id,)).fetchall()
        if b.get("entity")})


def _readiness(s: Session, cfg: CoexistenceSync | None, entity: str) -> dict[str, str | None]:
    """What each side of the entity's sync can do with the current connections; None means ready."""
    out: dict[str, str | None] = {"read_source": None, "read_target": None, "write_target": None,
                                  "write_source": sync.SOURCE_WRITE_BLOCKED}
    if cfg is None:
        return dict.fromkeys(out, "Set the sync connections first.")
    conn = s.get(SourceConnection, cfg.source_connection_id)
    try:
        content = content_of(adapter_pack(s, conn.adapter)) if conn else None
    except AdapterError as e:
        content, out["read_source"] = None, f"Blocked: {e}"
    if out["read_source"] is None:
        ent = next((e for e in content.entities if e.name == entity), None) \
            if isinstance(content, SourceAdapterContent) else None
        if ent is None:
            out["read_source"] = f"{entity} is not an entity of the source adapter."
        elif not ent.delta_column:
            out["read_source"] = f"Blocked: the source adapter records no change column for {entity}."
    tconn = s.get(TargetConnection, cfg.target_connection_id) if cfg.target_connection_id else None
    if tconn is None:
        out["read_target"] = out["write_target"] = "Blocked: no target connection is set for the sync."
        return out
    try:
        _pk, tcontent = target_pack(s, tconn.adapter)
    except (TargetError, AdapterError) as e:
        out["read_target"] = out["write_target"] = f"Blocked: {e}"
        return out
    if not tcontent.load.changes:
        out["read_target"] = "Blocked: the target adapter documents no change feed."
    if not tcontent.load.endpoints:
        out["write_target"] = "Blocked: the target adapter records no load endpoints."
    elif not tcontent.load.token_path:
        out["write_target"] = "Blocked: the target adapter does not yet record the target's OAuth2 token endpoint."
    return out


def _sync_out(s: Session, cfg: CoexistenceSync | None) -> dict[str, Any] | None:
    if cfg is None:
        return None
    return {"source_connection_id": cfg.source_connection_id, "target_connection_id": cfg.target_connection_id,
            "enabled": cfg.enabled, "interval_minutes": cfg.interval_minutes, "last_run_at": cfg.last_run_at,
            "next_run_at": cfg.next_run_at, "updated_by": _name(s, cfg.updated_by), "updated_at": cfg.updated_at}


@router.get("/projects/{project_id}/coexistence-sync")
def get_sync(project_id: uuid.UUID, principal: CurrentPrincipal, s: DB) -> dict[str, Any]:
    t, p = project_for(s, principal, project_id, None)
    cfg = s.get(CoexistenceSync, p.id)
    rules = {r.entity: r for r in s.scalars(select(SyncRule).where(SyncRule.project_id == p.id))}
    with tenant_connection(t, get_vault()) as tc:
        migrate_tenant_schema(tc)
        shared = _shared(tc, p.id)
        counts = {(e, o): n for e, o, n in tc.execute(
            "SELECT entity, outcome, count(*) FROM estate.sync_actions WHERE project_id = %s GROUP BY entity, outcome",
            (p.id,)).fetchall()}
        waiting = {e: n for e, n in tc.execute(
            "SELECT entity, count(*) FROM estate.sync_records WHERE project_id = %s AND pending_review IS NOT NULL "
            "GROUP BY entity", (p.id,)).fetchall()}
    entities = []
    for name in sorted(set(shared) | set(rules)):
        r = rules.get(name)
        entities.append({"entity": name, "shared": name in shared,
                         "rule": {"direction": r.direction, "conflict_rule": r.conflict_rule, "enabled": r.enabled,
                                  "updated_by": _name(s, r.updated_by), "updated_at": r.updated_at} if r else None,
                         "readiness": _readiness(s, cfg, name), "waiting_for_review": waiting.get(name, 0),
                         "outcomes": {o: n for (e, o), n in counts.items() if e == name}})
    return {"settings": _sync_out(s, cfg), "entities": entities, "directions": list(SYNC_DIRECTIONS),
            "conflict_rules": list(SYNC_CONFLICT_RULES),
            "can_manage": principal.has_on_project(P.STAGE_MANAGE, t, p.id),
            "can_run": principal.has_on_project(P.TARGET_LOAD, t, p.id)}


@router.put("/projects/{project_id}/coexistence-sync")
def put_sync(project_id: uuid.UUID, body: SyncIn, principal: CurrentPrincipal, s: DB) -> dict[str, Any]:
    t, p = project_for(s, principal, project_id, P.STAGE_MANAGE)
    c = s.get(SourceConnection, body.source_connection_id)
    if c is None or c.tenant_id != t.id:
        raise invalid("source_connection_id", "Choose a source connection of this project's tenant.")
    if body.target_connection_id is not None:
        tc_ = s.get(TargetConnection, body.target_connection_id)
        if tc_ is None or tc_.tenant_id != t.id:
            raise invalid("target_connection_id", "Choose a target connection of this project's tenant.")
    if body.enabled and not s.scalar(select(SyncRule).where(SyncRule.project_id == p.id,
                                                            SyncRule.enabled.is_(True))):
        raise conflict("No rules", "Give at least one shared entity a sync rule before turning the sync on.")
    now = datetime.now(UTC)
    cfg = s.get(CoexistenceSync, p.id)
    if cfg is None:
        cfg = CoexistenceSync(project_id=p.id, tenant_id=t.id, updated_by=principal.user.id)
        s.add(cfg)
    cfg.source_connection_id, cfg.target_connection_id = c.id, body.target_connection_id
    cfg.enabled, cfg.interval_minutes = body.enabled, body.interval_minutes
    cfg.next_run_at = sync.next_run(body.interval_minutes, now) if body.enabled else None
    cfg.updated_by, cfg.updated_at = principal.user.id, now
    s.flush()
    audit.record(s, principal.actor, "coexistence.sync_settings_set", tenant_id=t.id, project_id=p.id,
                 target_type="project", target_id=str(p.id),
                 details={"source_connection": str(c.id), "target_connection": str(body.target_connection_id)
                          if body.target_connection_id else None, "enabled": body.enabled,
                          "interval_minutes": body.interval_minutes})
    return _sync_out(s, cfg) or {}


@router.put("/projects/{project_id}/sync-rules/{entity}")
def put_rule(project_id: uuid.UUID, entity: str, body: RuleIn, principal: CurrentPrincipal, s: DB) -> dict[str, Any]:
    t, p = project_for(s, principal, project_id, P.STAGE_MANAGE)
    with tenant_connection(t, get_vault()) as tc:
        shared = _shared(tc, p.id)
    if entity not in shared:
        raise invalid("entity", "Only shared entities are synchronised: choose one of the plan's coexistence "
                                "rules, or add it to the plan first.")
    r = s.get(SyncRule, (p.id, entity))
    if r is None:
        r = SyncRule(project_id=p.id, entity=entity, tenant_id=t.id, updated_by=principal.user.id)
        s.add(r)
    r.direction, r.conflict_rule, r.enabled = body.direction, body.conflict_rule, body.enabled
    r.updated_by, r.updated_at = principal.user.id, datetime.now(UTC)
    s.flush()
    audit.record(s, principal.actor, "coexistence.sync_rule_set", tenant_id=t.id, project_id=p.id,
                 target_type="sync_rule", target_id=entity, details=body.model_dump())
    return {"entity": entity, **body.model_dump()}


@router.delete("/projects/{project_id}/sync-rules/{entity}", status_code=204, response_class=Response,
               response_model=None)
def delete_rule(project_id: uuid.UUID, entity: str, principal: CurrentPrincipal, s: DB) -> None:
    t, p = project_for(s, principal, project_id, P.STAGE_MANAGE)
    r = s.get(SyncRule, (p.id, entity))
    if r is None:
        raise not_found("sync rule")
    s.delete(r)
    audit.record(s, principal.actor, "coexistence.sync_rule_removed", tenant_id=t.id, project_id=p.id,
                 target_type="sync_rule", target_id=entity, details={})


@router.post("/projects/{project_id}/coexistence-sync/run", status_code=202)
def run_sync_now(project_id: uuid.UUID, principal: CurrentPrincipal, s: DB) -> dict[str, Any]:
    t, p = project_for(s, principal, project_id, P.TARGET_LOAD)
    if s.get(CoexistenceSync, p.id) is None:
        raise conflict("No sync settings", "Set the sync connections first.")
    job = enqueue(s, "coexistence.sync", f"Coexistence sync for {p.name}", principal.actor, {"project_id": str(p.id)},
                  tenant_id=t.id, project_id=p.id)
    return {"job_id": str(job.id)}


@router.get("/projects/{project_id}/sync-actions")
def sync_actions(project_id: uuid.UUID, principal: CurrentPrincipal, s: DB,
                 entity: Annotated[str | None, Query(max_length=100)] = None,
                 outcome: Annotated[str | None, Query(max_length=30)] = None,
                 before_id: Annotated[int | None, Query(ge=1)] = None,
                 limit: Annotated[int, Query(ge=1, le=500)] = 100) -> dict[str, Any]:
    """The sync log, newest first."""
    t, p = project_for(s, principal, project_id, None)
    where: list[str] = ["project_id = %s"]
    args: list[Any] = [p.id]
    for col, v in (("entity", entity), ("outcome", outcome)):
        if v:
            where.append(f"{col} = %s")
            args.append(v)
    if before_id:
        where.append("id < %s")
        args.append(before_id)
    with tenant_connection(t, get_vault()) as tc:
        migrate_tenant_schema(tc)
        rows = tc.execute("SELECT id, job_id, entity, record_key, action, rule, outcome, detail, created_at FROM "
                          f"estate.sync_actions WHERE {' AND '.join(where)} ORDER BY id DESC LIMIT %s",
                          (*args, limit)).fetchall()
    return {"actions": [{"id": i, "job_id": j, "entity": e, "record_key": k, "action": a, "rule": r, "outcome": o,
                         "detail": d, "created_at": c} for i, j, e, k, a, r, o, d, c in rows],
            "next_before_id": rows[-1][0] if len(rows) == limit else None}
