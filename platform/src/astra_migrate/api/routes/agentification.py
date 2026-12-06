"""Agentification (E08.F2.S4, E20): process-log imports, mined workflows, ranked candidates, Digital Worker
designs, the test range, release, rollback, telemetry and alerts. See docs/adr/0014-agentification.md."""

from __future__ import annotations

import base64
import binascii
import json
import uuid
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from astra_migrate import audit
from astra_migrate.agentification import candidates as cand
from astra_migrate.agentification import design as wd
from astra_migrate.agentification import mining, operations, testrange
from astra_migrate.agentification import service as svc
from astra_migrate.api.errors import Problem, conflict, invalid, not_found
from astra_migrate.db.control import get_session
from astra_migrate.db.models import (
    DigitalWorker,
    ProcessLogImport,
    Project,
    RoleAssignment,
    SourceConnection,
    Tenant,
    User,
    WorkerAlert,
    WorkerAutonomyChange,
    WorkerCertificate,
)
from astra_migrate.jobs.runner import actor_dict, enqueue
from astra_migrate.security.principal import CurrentPrincipal, Principal, load_grants, project_for, scope_of, tenant_for
from astra_migrate.security.rbac import P, has_project_permission
from astra_migrate.tenancy.service import migrate_tenant_schema, tenant_connection
from astra_migrate.vault import get_vault

router = APIRouter(tags=["agentification"])
DB = Annotated[Session, Depends(get_session)]
MAX_IMPORT_BYTES = 25 * 1024 * 1024


def _refused(e: svc.WorkerError) -> Problem:
    return conflict("Not allowed for this worker", str(e))


def _name(s: Session, uid: uuid.UUID | None) -> str | None:
    u = s.get(User, uid) if uid else None
    return u.display_name if u else None


# ------------------------------------------------------------------ process logs and workflows (E08.F2.S4)

class ProcessLogIn(BaseModel):
    filename: str = Field(min_length=5, max_length=255, pattern=r"(?i)^[^/\\]+\.(jsonl|ndjson|json|csv)$")
    content_base64: str = Field(min_length=4)


def _import_out(s: Session, i: ProcessLogImport) -> dict[str, Any]:
    return {"id": i.id, "connection_id": i.connection_id, "filename": i.filename, "sha256": i.sha256,
            "events": i.records, "cases": i.cases, "processes": i.processes, "first_at": i.first_at,
            "last_at": i.last_at, "created_by": _name(s, i.created_by), "created_at": i.created_at}


def _conn(s: Session, principal: Principal, connection_id: uuid.UUID, perm: P) -> tuple[SourceConnection, Tenant]:
    c = s.get(SourceConnection, connection_id)
    if c is None:
        raise not_found("Connection")
    return c, tenant_for(s, principal, c.tenant_id, perm)


@router.post("/source-connections/{connection_id}/process-logs", status_code=201)
def upload_process_log(connection_id: uuid.UUID, body: ProcessLogIn, principal: CurrentPrincipal,
                       s: DB) -> dict[str, Any]:
    """Import workflow history, task or ticket events in the process-log format (docs/agentification.md)."""
    c, t = _conn(s, principal, connection_id, P.SOURCE_MANAGE)
    try:
        data = base64.b64decode(body.content_base64, validate=True)
    except (binascii.Error, ValueError) as e:
        raise invalid("content_base64", "The file content is not valid base64.") from e
    if len(data) > MAX_IMPORT_BYTES:
        raise invalid("content_base64", "Imports are limited to 25 MB per file; split larger logs.")
    try:
        imp = svc.import_process_log(s, c, t, principal.user, principal.actor, body.filename, data)
    except mining.ProcessLogError as e:
        raise invalid("content_base64", str(e)) from e
    return _import_out(s, imp)


@router.get("/source-connections/{connection_id}/process-logs")
def list_process_logs(connection_id: uuid.UUID, principal: CurrentPrincipal, s: DB) -> list[dict[str, Any]]:
    c, _ = _conn(s, principal, connection_id, P.TENANT_READ)
    return [_import_out(s, i) for i in s.scalars(select(ProcessLogImport).where(
        ProcessLogImport.connection_id == c.id).order_by(ProcessLogImport.created_at.desc()))]


@router.get("/projects/{project_id}/workflows")
def get_workflows(project_id: uuid.UUID, principal: CurrentPrincipal, s: DB) -> dict[str, Any]:
    """Workflows rebuilt from the imported process logs: steps with volumes and times, paths and hand-offs."""
    t, p = project_for(s, principal, project_id, None)
    flows, imps = svc.workflows(s, t, p)
    return {"workflows": flows, "imports": [_import_out(s, i) for i in imps]}


@router.get("/projects/{project_id}/agentification/candidates")
def get_candidates(project_id: uuid.UUID, principal: CurrentPrincipal, s: DB) -> dict[str, Any]:
    """Workflows ranked for agentification; each factor's score shows its evidence."""
    t, p = project_for(s, principal, project_id, None)
    flows, imps = svc.workflows(s, t, p)
    workers = {w.process: w.id for w in s.scalars(select(DigitalWorker).where(DigitalWorker.project_id == p.id))}
    ranked = cand.rank(flows)
    for c in ranked:
        c["worker_id"] = workers.get(c["process"])
    return {"candidates": ranked, "thresholds": cand.thresholds(), "imports": len(imps)}


# ------------------------------------------------------------------ workers and designs (E20.F1.S2)

class WorkerIn(BaseModel):
    name: str = Field(min_length=3, max_length=120)
    process: str = Field(min_length=1, max_length=300)
    owner_id: uuid.UUID = Field(description="The named owner who receives alerts in production")


def _owner_ok(s: Session, t: Tenant, p: Project, owner_id: uuid.UUID) -> None:
    if s.get(User, owner_id) is None or not has_project_permission(load_grants(s, owner_id), P.WORKER_OPERATE,
                                                                   scope_of(t), p.id):
        raise invalid("owner_id", "The owner must be a person who can operate Digital Workers on this project.")


def _worker(s: Session, principal: Principal, worker_id: uuid.UUID, perm: P | None
            ) -> tuple[Tenant, Project, DigitalWorker]:
    w = s.get(DigitalWorker, worker_id)
    if w is None:
        raise not_found("Digital Worker")
    t, p = project_for(s, principal, w.project_id, perm)
    return t, p, w


@router.get("/projects/{project_id}/digital-workers/eligible-owners")
def eligible_owners(project_id: uuid.UUID, principal: CurrentPrincipal, s: DB) -> list[dict[str, Any]]:
    """People who can own a Digital Worker on this project: those who may operate workers here."""
    t, p = project_for(s, principal, project_id, P.WORKER_DESIGN)
    ids = set(s.scalars(select(RoleAssignment.user_id).distinct()))
    out = []
    for uid in ids:
        if has_project_permission(load_grants(s, uid), P.WORKER_OPERATE, scope_of(t), p.id):
            u = s.get(User, uid)
            if u is not None and u.kind == "person":
                out.append({"id": u.id, "name": u.display_name, "email": u.email})
    return sorted(out, key=lambda x: str(x["name"]).lower())


@router.post("/projects/{project_id}/digital-workers", status_code=201)
def create_worker(project_id: uuid.UUID, body: WorkerIn, principal: CurrentPrincipal, s: DB) -> dict[str, Any]:
    t, p = project_for(s, principal, project_id, P.WORKER_DESIGN)
    _owner_ok(s, t, p, body.owner_id)
    flows, _ = svc.workflows(s, t, p)
    flow = next((f for f in flows if f["process"] == body.process), None)
    if flow is None:
        raise invalid("process", "No imported process log has this workflow.")
    w = DigitalWorker(tenant_id=t.id, project_id=p.id, name=body.name, process=body.process,
                      candidate=cand.score(flow), owner_id=body.owner_id, created_by=principal.user.id)
    s.add(w)
    try:
        s.flush()
    except IntegrityError as e:
        raise conflict("A worker with this name exists", "Choose another name.") from e
    audit.record(s, principal.actor, "worker.created", tenant_id=t.id, project_id=p.id, target_type="digital_worker",
                 target_id=str(w.id), details={"name": w.name, "process": w.process, "owner": str(w.owner_id)})
    return _worker_out(s, t, w, detail=False)


@router.get("/projects/{project_id}/digital-workers")
def list_workers(project_id: uuid.UUID, principal: CurrentPrincipal, s: DB) -> list[dict[str, Any]]:
    t, p = project_for(s, principal, project_id, None)
    return [_worker_out(s, t, w, detail=False) for w in s.scalars(
        select(DigitalWorker).where(DigitalWorker.project_id == p.id).order_by(DigitalWorker.created_at))]


@router.get("/digital-workers/{worker_id}")
def get_worker(worker_id: uuid.UUID, principal: CurrentPrincipal, s: DB) -> dict[str, Any]:
    t, _, w = _worker(s, principal, worker_id, None)
    return _worker_out(s, t, w, detail=True)


def _cert_out(s: Session, c: WorkerCertificate | None) -> dict[str, Any] | None:
    if c is None:
        return None
    return {"id": c.id, "design_id": c.design_id, "run_id": c.run_id, "max_level": c.max_level,
            "scenario_digest": c.scenario_digest, "design_digest": c.design_digest, "summary": c.summary,
            "issued_for": _name(s, c.issued_for), "issued_at": c.issued_at, "key_version": c.key_version}


def _worker_out(s: Session, t: Tenant, w: DigitalWorker, *, detail: bool) -> dict[str, Any]:
    out: dict[str, Any] = {
        "id": w.id, "project_id": w.project_id, "name": w.name, "process": w.process, "status": w.status,
        "owner": {"id": w.owner_id, "name": _name(s, w.owner_id)}, "autonomy_level": w.autonomy_level,
        "confirmed_level": w.confirmed_level, "confirmed_at": w.confirmed_at, "endpoint_url": w.endpoint_url,
        "endpoint_has_secret": bool(w.endpoint_secret), "created_at": w.created_at,
        "open_alerts": len(list(s.scalars(select(WorkerAlert.id).where(WorkerAlert.worker_id == w.id,
                                                                       WorkerAlert.status == "open"))))}
    if not detail:
        return out
    ds = svc.designs(s, w)
    with tenant_connection(t, get_vault()) as tc:
        migrate_tenant_schema(tc)
        sc = svc.scenarios(tc, w.id)
    current = svc.certificate(s, w, testrange.scenario_digest(sc) if sc else None)
    certs = list(s.scalars(select(WorkerCertificate).where(WorkerCertificate.worker_id == w.id)
                           .order_by(WorkerCertificate.issued_at.desc())))
    changes = list(s.scalars(select(WorkerAutonomyChange).where(WorkerAutonomyChange.worker_id == w.id)
                             .order_by(WorkerAutonomyChange.created_at.desc())))
    latest = ds[0] if ds else None
    out.update(
        candidate=w.candidate, levels=wd.LEVELS, parts=list(wd.PARTS), part_titles=wd.PART_TITLES,
        designs=[_design_out(s, d) for d in ds],
        design_problems=wd.check(svc.parts_of(latest)) if latest else {p: ["Missing."] for p in wd.PARTS},
        coverage_gaps=testrange.coverage(sc, list((latest.guardrails if latest else None) or [])),
        certificate=_cert_out(s, current), certificates=[_cert_out(s, c) for c in certs],
        release_blocked=None if current else "No test range certificate for the approved design and current "
                                             "scenarios.",
        autonomy_changes=[{"kind": c.kind, "from_level": c.from_level, "to_level": c.to_level, "reason": c.reason,
                           "by": _name(s, c.changed_by) if c.changed_by else "Automatic",
                           "certificate_id": c.certificate_id, "at": c.created_at} for c in changes],
        poll_seconds=operations.POLL_SECONDS)
    return out


def _design_out(s: Session, d: Any) -> dict[str, Any]:
    a = svc.approval(s, d)
    return {"id": d.id, "version": d.version, **svc.parts_of(d), "complete": d.complete, "digest": d.digest,
            "note": d.note, "created_by": _name(s, d.created_by), "created_by_id": d.created_by,
            "created_at": d.created_at,
            "approval": {"by": _name(s, a.approved_by), "note": a.note, "at": a.created_at} if a else None}


class DesignIn(BaseModel):
    outcome_contract: dict[str, Any] | None = None
    guardrails: list[dict[str, Any]] | None = None
    autonomy: dict[str, Any] | None = None
    risk_record: dict[str, Any] | None = None
    note: str | None = Field(default=None, max_length=2000)


@router.put("/digital-workers/{worker_id}/design")
def save_design(worker_id: uuid.UUID, body: DesignIn, principal: CurrentPrincipal, s: DB) -> dict[str, Any]:
    """Save a new design version. Parts left out keep their previous value; drafts may be incomplete."""
    _, _, w = _worker(s, principal, worker_id, P.WORKER_DESIGN)
    parts = body.model_dump(exclude_unset=True, exclude={"note"})
    try:
        d = svc.save_design(s, w, parts, body.note, principal.user, principal.actor)
    except svc.WorkerError as e:
        raise _refused(e) from e
    return {**_design_out(s, d), "problems": wd.check(svc.parts_of(d))}


class NoteIn(BaseModel):
    note: str = Field(min_length=10, max_length=2000)


@router.post("/digital-workers/{worker_id}/design/approve")
def approve_design(worker_id: uuid.UUID, body: NoteIn, principal: CurrentPrincipal, s: DB) -> dict[str, Any]:
    t, _, w = _worker(s, principal, worker_id, P.WORKER_APPROVE)
    try:
        svc.approve_design(s, w, body.note, principal.user, principal.actor)
    except svc.WorkerError as e:
        raise _refused(e) from e
    return _worker_out(s, t, w, detail=True)


# ------------------------------------------------------------------ the test range (E20.F2.S1)

class EndpointIn(BaseModel):
    url: str = Field(min_length=10, max_length=500)
    secret: str | None = Field(default=None, min_length=8, max_length=4000,
                               description="Bearer token the range sends; kept in the vault")


@router.put("/digital-workers/{worker_id}/endpoint")
def set_endpoint(worker_id: uuid.UUID, body: EndpointIn, principal: CurrentPrincipal, s: DB) -> dict[str, Any]:
    t, _, w = _worker(s, principal, worker_id, P.WORKER_TEST)
    try:
        svc.check_endpoint(body.url)
    except svc.WorkerError as e:
        raise invalid("url", str(e)) from e
    w.endpoint_url = body.url
    if body.secret:
        path = f"tenants/{t.id}/workers/{w.id}/endpoint"
        get_vault().put_secret(path, body.secret)
        w.endpoint_secret = path
    audit.record(s, principal.actor, "worker.endpoint_set", tenant_id=t.id, project_id=w.project_id,
                 target_type="digital_worker", target_id=str(w.id), details={"url": body.url,
                                                                             "secret": bool(body.secret)})
    return _worker_out(s, t, w, detail=False)


@router.get("/digital-workers/{worker_id}/scenarios")
def list_scenarios(worker_id: uuid.UUID, principal: CurrentPrincipal, s: DB) -> list[dict[str, Any]]:
    t, _, w = _worker(s, principal, worker_id, None)
    with tenant_connection(t, get_vault()) as tc:
        migrate_tenant_schema(tc)
        return svc.scenarios(tc, w.id, include_retired=True)


@router.post("/digital-workers/{worker_id}/scenarios", status_code=201)
def add_scenario(worker_id: uuid.UUID, body: testrange.ScenarioIn, principal: CurrentPrincipal,
                 s: DB) -> dict[str, Any]:
    t, _, w = _worker(s, principal, worker_id, P.WORKER_TEST)
    sid = uuid.uuid4()
    with tenant_connection(t, get_vault()) as tc:
        migrate_tenant_schema(tc)
        if any(x["name"] == body.name for x in svc.scenarios(tc, w.id, include_retired=True)):
            raise conflict("A scenario with this name exists", "Scenario names are unique per worker.")
        with tc.transaction():
            tc.execute("INSERT INTO estate.worker_scenarios(id, worker_id, name, kind, guardrail, input, expect, "
                       "created_by) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
                       (sid, w.id, body.name, body.kind, body.guardrail, _json(body.input),
                        _json(body.expect.model_dump()), principal.user.id))
    audit.record(s, principal.actor, "worker.scenario_added", tenant_id=t.id, project_id=w.project_id,
                 target_type="digital_worker", target_id=str(w.id), details={"scenario": body.name,
                                                                             "kind": body.kind})
    return {"id": sid, **body.model_dump()}


@router.post("/digital-workers/{worker_id}/scenarios/{scenario_id}/retire")
def retire_scenario(worker_id: uuid.UUID, scenario_id: uuid.UUID, principal: CurrentPrincipal,
                    s: DB) -> Response:
    t, _, w = _worker(s, principal, worker_id, P.WORKER_TEST)
    with tenant_connection(t, get_vault()) as tc, tc.transaction():
        n = tc.execute("UPDATE estate.worker_scenarios SET retired = true WHERE id = %s AND worker_id = %s",
                       (scenario_id, w.id)).rowcount
    if not n:
        raise not_found("Scenario")
    audit.record(s, principal.actor, "worker.scenario_retired", tenant_id=t.id, project_id=w.project_id,
                 target_type="digital_worker", target_id=str(w.id), details={"scenario": str(scenario_id)})
    return Response(status_code=204)


def _json(v: Any) -> str:
    return json.dumps(v, default=str)


@router.post("/digital-workers/{worker_id}/test-runs", status_code=202)
def start_test_run(worker_id: uuid.UUID, principal: CurrentPrincipal, s: DB) -> dict[str, Any]:
    t, _, w = _worker(s, principal, worker_id, P.WORKER_TEST)
    d = svc.approved_design(s, w)
    if d is None:
        raise conflict("Approve the design first", "The test range runs against the approved design.")
    if not w.endpoint_url:
        raise conflict("No test endpoint", "Set the worker's test endpoint first.")
    rid = uuid.uuid4()
    with tenant_connection(t, get_vault()) as tc:
        migrate_tenant_schema(tc)
        sc = svc.scenarios(tc, w.id)
        if not sc:
            raise conflict("No scenarios", "Add scenarios before running the test range.")
        with tc.transaction():
            tc.execute("INSERT INTO estate.worker_test_runs(id, worker_id, design_id, status, scenario_digest, "
                       "created_by) VALUES (%s,%s,%s,'queued',%s,%s)",
                       (rid, w.id, d.id, testrange.scenario_digest(sc), principal.user.id))
    job = enqueue(s, "worker.test_run", f"Test range: {w.name}", principal.actor,
                  {"worker_id": str(w.id), "run_id": str(rid), "design_id": str(d.id)}, tenant_id=t.id,
                  project_id=w.project_id)
    audit.record(s, principal.actor, "worker.test_run_started", tenant_id=t.id, project_id=w.project_id,
                 target_type="digital_worker", target_id=str(w.id), details={"run": str(rid), "scenarios": len(sc),
                                                                             "design_version": d.version})
    return {"run_id": rid, "job_id": job.id, "scenarios": len(sc), "actor": actor_dict(principal.actor)}


@router.get("/digital-workers/{worker_id}/test-runs")
def list_test_runs(worker_id: uuid.UUID, principal: CurrentPrincipal, s: DB) -> list[dict[str, Any]]:
    t, _, w = _worker(s, principal, worker_id, None)
    with tenant_connection(t, get_vault()) as tc:
        migrate_tenant_schema(tc)
        rows = tc.execute("SELECT id, design_id, status, scenario_digest, summary, created_by, created_at, "
                          "finished_at FROM estate.worker_test_runs WHERE worker_id = %s ORDER BY created_at DESC",
                          (w.id,)).fetchall()
    return [{"id": r[0], "design_id": r[1], "status": r[2], "scenario_digest": r[3], "summary": r[4],
             "created_by": _name(s, r[5]), "created_at": r[6], "finished_at": r[7]} for r in rows]


@router.get("/digital-workers/{worker_id}/test-runs/{run_id}")
def get_test_run(worker_id: uuid.UUID, run_id: uuid.UUID, principal: CurrentPrincipal, s: DB) -> dict[str, Any]:
    t, _, w = _worker(s, principal, worker_id, None)
    with tenant_connection(t, get_vault()) as tc:
        migrate_tenant_schema(tc)
        run = tc.execute("SELECT status, summary, created_at, finished_at FROM estate.worker_test_runs "
                         "WHERE id = %s AND worker_id = %s", (run_id, w.id)).fetchone()
        if run is None:
            raise not_found("Test run")
        names = {x["id"]: x for x in svc.scenarios(tc, w.id, include_retired=True)}
        res = tc.execute("SELECT scenario_id, passed, failures, response, latency_ms FROM estate.worker_test_results "
                         "WHERE run_id = %s", (run_id,)).fetchall()
    cert = s.scalar(select(WorkerCertificate).where(WorkerCertificate.run_id == run_id))
    return {"id": run_id, "status": run[0], "summary": run[1], "created_at": run[2], "finished_at": run[3],
            "certificate": _cert_out(s, cert),
            "results": [{"scenario_id": r[0], "name": names.get(r[0], {}).get("name"),
                         "kind": names.get(r[0], {}).get("kind"), "guardrail": names.get(r[0], {}).get("guardrail"),
                         "passed": r[1], "failures": r[2], "response": r[3], "latency_ms": r[4]} for r in res]}


@router.get("/worker-certificates/{certificate_id}/verify")
def verify_certificate(certificate_id: uuid.UUID, principal: CurrentPrincipal, s: DB) -> dict[str, Any]:
    c = s.get(WorkerCertificate, certificate_id)
    if c is None:
        raise not_found("Certificate")
    _worker(s, principal, c.worker_id, None)
    return {"id": c.id, "valid_signature": svc.verify_certificate(c)}


# ------------------------------------------------------------------ production (E20.F2.S3)

class LevelIn(BaseModel):
    level: int = Field(ge=0, le=4)
    reason: str = Field(min_length=10, max_length=2000)


@router.post("/digital-workers/{worker_id}/release")
def release_worker(worker_id: uuid.UUID, body: LevelIn, principal: CurrentPrincipal, s: DB) -> dict[str, Any]:
    """Release to production, or raise the level in production. Blocked without a test range certificate."""
    t, _, w = _worker(s, principal, worker_id, P.WORKER_OPERATE)
    try:
        _, token = svc.release(s, t, w, body.level, body.reason, principal.user, principal.actor)
    except svc.WorkerError as e:
        raise _refused(e) from e
    out = _worker_out(s, t, w, detail=True)
    if token:
        out.update(token=token, how_to_use="Shown once. The worker sends it as 'Authorization: Worker <token>'.")
    return out


@router.post("/digital-workers/{worker_id}/rollback")
def rollback_worker(worker_id: uuid.UUID, body: LevelIn, principal: CurrentPrincipal, s: DB) -> dict[str, Any]:
    t, _, w = _worker(s, principal, worker_id, P.WORKER_OPERATE)
    try:
        svc.rollback(s, w, body.level, body.reason, principal.user, principal.actor)
    except svc.WorkerError as e:
        raise _refused(e) from e
    return _worker_out(s, t, w, detail=True)


@router.get("/digital-workers/{worker_id}/monitor")
def monitor(worker_id: uuid.UUID, principal: CurrentPrincipal, s: DB) -> dict[str, Any]:
    t, _, w = _worker(s, principal, worker_id, None)
    d = svc.governing_design(s, w)
    with tenant_connection(t, get_vault()) as tc:
        migrate_tenant_schema(tc)
        rows = svc.recent(tc, w.id)
    alerts = list(s.scalars(select(WorkerAlert).where(WorkerAlert.worker_id == w.id)
                            .order_by(WorkerAlert.created_at.desc()).limit(100)))
    last = rows[0]["occurred_at"] if rows else None
    stale = w.status == "in_production" and (w.confirmed_at is None or (svc.now() - w.confirmed_at).total_seconds()
                                              > 3 * operations.POLL_SECONDS)
    return {"window": operations.measure((d.outcome_contract if d else None) or {}, rows), "last_report_at": last,
            "autonomy_level": w.autonomy_level, "confirmed_level": w.confirmed_level, "confirmed_at": w.confirmed_at,
            "control_stale": stale, "poll_seconds": operations.POLL_SECONDS,
            "alerts": [_alert_out(s, a) for a in alerts]}


def _alert_out(s: Session, a: WorkerAlert) -> dict[str, Any]:
    w = s.get(DigitalWorker, a.worker_id)
    return {"id": a.id, "worker_id": a.worker_id, "worker": w.name if w else None, "kind": a.kind, "key": a.key,
            "message": a.message, "detail": a.detail, "owner": _name(s, a.owner_id), "owner_id": a.owner_id,
            "status": a.status, "acknowledged_by": _name(s, a.acknowledged_by), "acknowledged_at": a.acknowledged_at,
            "created_at": a.created_at}


@router.get("/worker-alerts")
def my_alerts(principal: CurrentPrincipal, s: DB) -> list[dict[str, Any]]:
    """Open alerts for which the signed-in person is the named owner."""
    return [_alert_out(s, a) for a in s.scalars(select(WorkerAlert).where(
        WorkerAlert.owner_id == principal.user.id, WorkerAlert.status == "open").order_by(WorkerAlert.created_at))]


@router.post("/worker-alerts/{alert_id}/acknowledge")
def acknowledge(alert_id: uuid.UUID, principal: CurrentPrincipal, s: DB) -> dict[str, Any]:
    a = s.get(WorkerAlert, alert_id)
    if a is None:
        raise not_found("Alert")
    _worker(s, principal, a.worker_id, P.WORKER_OPERATE)
    if a.status != "open":
        raise conflict("Already acknowledged")
    a.status, a.acknowledged_by, a.acknowledged_at = "acknowledged", principal.user.id, datetime.now(UTC)
    audit.record(s, principal.actor, "worker.alert_acknowledged", tenant_id=a.tenant_id, target_type="worker_alert",
                 target_id=str(a.id), details={"kind": a.kind, "key": a.key})
    return _alert_out(s, a)


# ------------------------------------------------------------------ the worker's own endpoints

def _worker_auth(s: Session, worker_id: uuid.UUID, authorization: str | None) -> tuple[Tenant, DigitalWorker]:
    scheme, _, token = (authorization or "").partition(" ")
    w = svc.worker_by_token(s, worker_id, token.strip()) if scheme.lower() == "worker" and token else None
    t = s.get(Tenant, w.tenant_id) if w else None
    if w is None or t is None or t.status == "deleted":
        raise Problem(401, "worker-unauthenticated", "Worker token required",
                      headers={"WWW-Authenticate": "Worker"})
    return t, w


@router.get("/digital-workers/{worker_id}/control")
def control(worker_id: uuid.UUID, s: DB, response: Response,
            authorization: Annotated[str | None, Header()] = None) -> dict[str, Any]:
    """The worker's current autonomy level. Workers read it at least every `poll_seconds`; reading it confirms
    the level, so the platform knows when a rollback took effect."""
    _, w = _worker_auth(s, worker_id, authorization)
    first = w.confirmed_level != w.autonomy_level
    w.confirmed_level, w.confirmed_at = w.autonomy_level, svc.now()
    if first:
        audit.record(s, audit.Actor("system", f"worker:{w.id}", w.name), "worker.level_confirmed",
                     tenant_id=w.tenant_id,
                     project_id=w.project_id, target_type="digital_worker", target_id=str(w.id),
                     details={"level": w.autonomy_level})
    response.headers["Cache-Control"] = "no-store"
    return {"autonomy_level": w.autonomy_level, "status": w.status, "poll_seconds": operations.POLL_SECONDS,
            "levels": wd.LEVELS}


class TelemetryIn(BaseModel):
    reports: list[operations.Report] = Field(min_length=1, max_length=operations.MAX_BATCH)


@router.post("/digital-workers/{worker_id}/telemetry")
def telemetry(worker_id: uuid.UUID, body: TelemetryIn, s: DB,
              authorization: Annotated[str | None, Header()] = None) -> dict[str, Any]:
    """Decisions the worker made. A reported guardrail breach rolls the worker back to its fallback level at once."""
    t, w = _worker_auth(s, worker_id, authorization)
    return svc.ingest(s, t, w, body.reports)
