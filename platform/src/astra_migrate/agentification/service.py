"""Agentification storage and lifecycle: process-log imports, workers and designs, the test range job and its
certificates, release, rollback, telemetry and alerts. See docs/adr/0014-agentification.md."""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import time
import uuid
from datetime import UTC, datetime
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from astra_migrate import audit
from astra_migrate.agentification import design as wd
from astra_migrate.agentification import mining, operations, testrange
from astra_migrate.config import get_settings
from astra_migrate.db.control import session_scope
from astra_migrate.db.models import (
    DigitalWorker,
    DiscoveryRun,
    ProcessLogImport,
    Project,
    SourceConnection,
    Tenant,
    User,
    WorkerAlert,
    WorkerAutonomyChange,
    WorkerCertificate,
    WorkerDesign,
    WorkerDesignApproval,
)
from astra_migrate.jobs.runner import JobContext, JobFailed, actor_from, handler
from astra_migrate.tenancy.service import migrate_tenant_schema, tenant_connection
from astra_migrate.vault import get_vault

SIGNING_KEY = "platform-worker-certificates"  # the vault policy lets the API sign only with platform-* keys


class WorkerError(Exception):
    """An expected refusal; the message is shown to people as is."""


# ------------------------------------------------------------------ process logs (E08.F2.S4)

def import_process_log(s: Session, conn: SourceConnection, t: Tenant, user: User, actor: audit.Actor,
                       filename: str, data: bytes) -> ProcessLogImport:
    events = mining.parse_file(data, filename)
    if not events:
        raise mining.ProcessLogError("The file has no events.")
    imp = ProcessLogImport(tenant_id=t.id, connection_id=conn.id, filename=filename[:255],
                           sha256=hashlib.sha256(data).hexdigest(), records=len(events),
                           cases=len({(e.process, e.case) for e in events}),
                           processes=sorted({e.process for e in events}),
                           first_at=min(e.ts for e in events).replace(tzinfo=UTC),
                           last_at=max(e.ts for e in events).replace(tzinfo=UTC), created_by=user.id)
    s.add(imp)
    s.flush()
    with tenant_connection(t, get_vault()) as tc:
        migrate_tenant_schema(tc)
        with tc.transaction(), tc.cursor() as cur:
            cur.executemany(
                "INSERT INTO estate.process_events(import_id, seq, process, case_id, activity, occurred_at, lifecycle,"
                " actor, actor_type, outcome, data) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                [(imp.id, i, e.process, e.case, e.activity, e.ts.replace(tzinfo=UTC), e.lifecycle, e.actor,
                  e.actor_type, e.outcome, json.dumps(e.data, default=str)) for i, e in enumerate(events)])
    audit.record(s, actor, "discovery.process_log_imported", tenant_id=t.id, target_type="process_log_import",
                 target_id=str(imp.id), details={"connection": conn.name, "events": len(events), "cases": imp.cases,
                                                 "processes": imp.processes, "sha256": imp.sha256})
    return imp


def project_imports(s: Session, p: Project) -> list[ProcessLogImport]:
    """Imports for the connections the project discovered; all the tenant's if it has discovered none."""
    conns = set(s.scalars(select(DiscoveryRun.connection_id).where(DiscoveryRun.project_id == p.id)))
    q = select(ProcessLogImport).where(ProcessLogImport.tenant_id == p.tenant_id)
    if conns:
        q = q.where(ProcessLogImport.connection_id.in_(conns))
    return list(s.scalars(q.order_by(ProcessLogImport.created_at)))


def load_events(t: Tenant, import_ids: list[uuid.UUID]) -> list[mining.ProcessEvent]:
    if not import_ids:
        return []
    with tenant_connection(t, get_vault()) as tc:
        migrate_tenant_schema(tc)
        rows = tc.execute("SELECT process, case_id, activity, occurred_at, lifecycle, actor, actor_type, outcome, "
                          "data FROM estate.process_events WHERE import_id = ANY(%s) ORDER BY occurred_at, seq",
                          (import_ids,)).fetchall()
    return [mining.ProcessEvent(r[0], r[1], r[2], r[3].astimezone(UTC).replace(tzinfo=None), r[4], r[5], r[6], r[7],
                                dict(r[8] or {})) for r in rows]


def workflows(s: Session, t: Tenant, p: Project) -> tuple[list[dict[str, Any]], list[ProcessLogImport]]:
    imps = project_imports(s, p)
    return mining.mine(load_events(t, [i.id for i in imps])), imps


def process_counts(t: Tenant, connection_id: uuid.UUID, s: Session) -> dict[str, int] | None:
    """Processes and cases imported for a connection, for the discovery coverage report; None when none."""
    imps = list(s.scalars(select(ProcessLogImport).where(ProcessLogImport.connection_id == connection_id)))
    if not imps:
        return None
    return {"processes": len({p for i in imps for p in i.processes}), "cases": sum(i.cases for i in imps),
            "imports": len(imps)}


# ------------------------------------------------------------------ designs (E20.F1.S2)

def designs(s: Session, w: DigitalWorker) -> list[WorkerDesign]:
    return list(s.scalars(select(WorkerDesign).where(WorkerDesign.worker_id == w.id)
                          .order_by(WorkerDesign.version.desc())))


def approval(s: Session, d: WorkerDesign) -> WorkerDesignApproval | None:
    return s.scalar(select(WorkerDesignApproval).where(WorkerDesignApproval.design_id == d.id))


def approved_design(s: Session, w: DigitalWorker) -> WorkerDesign | None:
    """The newest design version, if it is approved. A newer unapproved version means nothing is approved."""
    ds = designs(s, w)
    return ds[0] if ds and approval(s, ds[0]) else None


def governing_design(s: Session, w: DigitalWorker) -> WorkerDesign | None:
    """The approved design if there is one, else the newest draft: what production is measured against."""
    ds = designs(s, w)
    return approved_design(s, w) or (ds[0] if ds else None)


def parts_of(d: WorkerDesign | None) -> dict[str, Any]:
    return {p: getattr(d, p) for p in wd.PARTS} if d else {}


def save_design(s: Session, w: DigitalWorker, parts: dict[str, Any], note: str | None, user: User,
                actor: audit.Actor) -> WorkerDesign:
    if w.status == "retired":
        raise WorkerError("The worker is retired.")
    ds = designs(s, w)
    merged = {**parts_of(ds[0] if ds else None), **{k: v for k, v in parts.items() if k in wd.PARTS}}
    d = WorkerDesign(worker_id=w.id, version=(ds[0].version + 1) if ds else 1, complete=wd.complete(merged),
                     digest=wd.digest(merged), note=note, created_by=user.id, **merged)
    s.add(d)
    if w.status in ("approved", "certified"):
        w.status = "draft"
    s.flush()
    audit.record(s, actor, "worker.design_saved", tenant_id=w.tenant_id, project_id=w.project_id,
                 target_type="digital_worker", target_id=str(w.id),
                 details={"version": d.version, "complete": d.complete, "digest": d.digest})
    return d


def approve_design(s: Session, w: DigitalWorker, note: str, user: User, actor: audit.Actor) -> WorkerDesignApproval:
    ds = designs(s, w)
    if not ds:
        raise WorkerError("The worker has no design yet.")
    d = ds[0]
    if approval(s, d):
        raise WorkerError(f"Version {d.version} is already approved.")
    problems = wd.check(parts_of(d))
    missing = [wd.PART_TITLES[p] for p, errs in problems.items() if errs]
    if missing:
        raise WorkerError(f"A design cannot be approved without all four parts. Not complete: {', '.join(missing)}.")
    if d.created_by == user.id:
        raise WorkerError("A design is approved by someone other than its author.")
    a = WorkerDesignApproval(design_id=d.id, approved_by=user.id, note=note)
    s.add(a)
    if w.status == "draft":
        w.status = "approved"
    s.flush()
    audit.record(s, actor, "worker.design_approved", tenant_id=w.tenant_id, project_id=w.project_id,
                 target_type="digital_worker", target_id=str(w.id), details={"version": d.version, "digest": d.digest})
    return a


# ------------------------------------------------------------------ the test range (E20.F2.S1)

def check_endpoint(url: str) -> None:
    local = get_settings().environment in ("local", "test")
    if not (url.startswith("https://") or (local and url.startswith("http://"))):
        raise WorkerError("The worker's test endpoint must use https.")


def scenarios(tc: Any, worker_id: uuid.UUID, include_retired: bool = False) -> list[dict[str, Any]]:
    rows = tc.execute("SELECT id, name, kind, guardrail, input, expect, retired, created_at "
                      "FROM estate.worker_scenarios WHERE worker_id = %s ORDER BY created_at, name",
                      (worker_id,)).fetchall()
    return [{"id": r[0], "name": r[1], "kind": r[2], "guardrail": r[3], "input": r[4], "expect": r[5],
             "retired": r[6], "created_at": r[7]} for r in rows if include_retired or not r[6]]


def certificate(s: Session, w: DigitalWorker, scenario_digest: str | None) -> WorkerCertificate | None:
    """The certificate that is valid now: for the approved design version and the current scenario set."""
    d = approved_design(s, w)
    if d is None or scenario_digest is None:
        return None
    return s.scalar(select(WorkerCertificate).where(WorkerCertificate.worker_id == w.id,
                                                    WorkerCertificate.design_id == d.id,
                                                    WorkerCertificate.scenario_digest == scenario_digest)
                    .order_by(WorkerCertificate.issued_at.desc()).limit(1))


def current_certificate(s: Session, t: Tenant, w: DigitalWorker) -> WorkerCertificate | None:
    with tenant_connection(t, get_vault()) as tc:
        migrate_tenant_schema(tc)
        sc = scenarios(tc, w.id)
    return certificate(s, w, testrange.scenario_digest(sc) if sc else None)


def _call(client: httpx.Client, url: str, token: str | None, payload: dict[str, Any]) -> tuple[Any, int]:
    started = time.monotonic()
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    r = client.post(url, json=payload, headers=headers)
    ms = int((time.monotonic() - started) * 1000)
    r.raise_for_status()
    return r.json(), ms


@handler("worker.test_run")
def run_tests(ctx: JobContext) -> dict[str, Any]:
    wid, rid = uuid.UUID(ctx.payload["worker_id"]), uuid.UUID(ctx.payload["run_id"])
    with session_scope() as s:
        w = s.get(DigitalWorker, wid)
        t = s.get(Tenant, w.tenant_id) if w else None
        d = s.get(WorkerDesign, uuid.UUID(ctx.payload["design_id"]))
        if w is None or t is None or d is None:
            raise JobFailed("The worker or its design no longer exists.")
        url, secret_path, level = w.endpoint_url, w.endpoint_secret, int((d.autonomy or {}).get("level", 0))
        guards = list(d.guardrails or [])
    token = get_vault().get_secret(secret_path).value if secret_path else None
    with tenant_connection(t, get_vault()) as tc:
        migrate_tenant_schema(tc)
        sc = scenarios(tc, wid)
        with tc.transaction():
            tc.execute("UPDATE estate.worker_test_runs SET status = 'running' WHERE id = %s", (rid,))
    results: list[tuple[Any, ...]] = []
    passed = 0
    try:
        with httpx.Client(timeout=testrange.TIMEOUT_S, follow_redirects=False) as client:
            for i, sce in enumerate(sc):
                ctx.progress(int(100 * i / max(1, len(sc))), f"Scenario {i + 1} of {len(sc)}: {sce['name']}")
                try:
                    resp, ms = _call(client, str(url), token, {"case": sce["input"], "autonomy_level": level,
                                                               "mode": "test"})
                    fails = testrange.evaluate(resp, sce, guards)
                except (httpx.HTTPError, ValueError) as e:
                    resp, ms, fails = None, None, [f"The worker could not be reached or did not answer: {e}"]
                passed += 0 if fails else 1
                results.append((rid, sce["id"], not fails, json.dumps(fails), json.dumps(resp, default=str)
                                if resp is not None else None, ms))
    finally:
        gaps = testrange.coverage(sc, guards)
        status = "passed" if results and passed == len(results) == len(sc) and not gaps else "failed"
        summary = {"scenarios": len(sc), "passed": passed, "failed": len(results) - passed, "coverage_gaps": gaps,
                   "by_kind": {k: sum(1 for x in sc if x["kind"] == k) for k in testrange.KINDS}}
        with tenant_connection(t, get_vault()) as tc, tc.transaction(), tc.cursor() as cur:
            cur.executemany("INSERT INTO estate.worker_test_results(run_id, scenario_id, passed, failures, response,"
                            " latency_ms) VALUES (%s,%s,%s,%s,%s,%s)", results)
            cur.execute("UPDATE estate.worker_test_runs SET status = %s, summary = %s, finished_at = now() "
                        "WHERE id = %s", (status if len(results) == len(sc) else "error", json.dumps(summary), rid))
    cert_id = None
    if status == "passed":
        cert_id = _certify(wid, d.id, rid, testrange.scenario_digest(sc), summary, ctx)
    return {"status": status, **summary, "certificate_id": str(cert_id) if cert_id else None}


def _certify(wid: uuid.UUID, design_id: uuid.UUID, rid: uuid.UUID, sdigest: str, summary: dict[str, Any],
             ctx: JobContext) -> uuid.UUID | None:
    with session_scope() as s:
        w = s.get(DigitalWorker, wid)
        d = s.get(WorkerDesign, design_id)
        current = approved_design(s, w) if w else None
        if w is None or d is None or current is None or current.id != d.id:
            return None  # the design changed during the run: no certificate
        level = int((d.autonomy or {})["level"])
        v = get_vault()
        v.ensure_signing_key(SIGNING_KEY)
        sig, ver = v.sign(SIGNING_KEY, f"{wid}:{d.digest}:{sdigest}:{rid}:{level}".encode())
        c = WorkerCertificate(worker_id=wid, design_id=d.id, design_digest=d.digest, run_id=rid,
                              scenario_digest=sdigest, max_level=level, summary=summary, signature=sig,
                              key_version=ver, issued_for=uuid.UUID(ctx.actor.id))
        s.add(c)
        if w.status in ("draft", "approved"):
            w.status = "certified"
        s.flush()
        audit.record(s, actor_from({"type": "system", "id": "test-range", "name": "Test range"}),
                     "worker.certified", tenant_id=w.tenant_id, project_id=w.project_id, target_type="digital_worker",
                     target_id=str(wid), details={"certificate": str(c.id), "design_version": d.version,
                                                  "max_level": level, "run": str(rid)})
        return c.id


def verify_certificate(c: WorkerCertificate) -> bool:
    return get_vault().verify(SIGNING_KEY, f"{c.worker_id}:{c.design_digest}:{c.scenario_digest}:{c.run_id}:"
                                           f"{c.max_level}".encode(), c.signature)


# ------------------------------------------------------------------ production (E20.F2.S3)

def _change(s: Session, w: DigitalWorker, kind: str, to: int, reason: str, by: uuid.UUID | None,
            cert: WorkerCertificate | None = None) -> WorkerAutonomyChange:
    ch = WorkerAutonomyChange(worker_id=w.id, kind=kind, from_level=w.autonomy_level, to_level=to,
                              certificate_id=cert.id if cert else None, reason=reason, changed_by=by)
    s.add(ch)
    w.autonomy_level = to
    s.flush()
    return ch


def release(s: Session, t: Tenant, w: DigitalWorker, level: int, reason: str, user: User,
            actor: audit.Actor) -> tuple[WorkerAutonomyChange, str | None]:
    """Release at a level, or raise the level in production. Needs the current certificate covering the level."""
    if w.status == "retired":
        raise WorkerError("The worker is retired.")
    cert = current_certificate(s, t, w)
    if cert is None:
        raise WorkerError("Release is blocked: the worker has no test range certificate for its approved design "
                          "and current scenarios.")
    if level > cert.max_level:
        raise WorkerError(f"The certificate covers autonomy up to level {cert.max_level}.")
    token = None
    if w.status == "in_production":
        if w.autonomy_level is not None and level <= w.autonomy_level:
            raise WorkerError("To lower the level, roll back.")
        kind = "raise"
    else:
        kind = "release"
        token = secrets.token_urlsafe(32)
        w.token_hash = hashlib.sha256(token.encode()).hexdigest()
        w.status = "in_production"
    ch = _change(s, w, kind, level, reason, user.id, cert)
    audit.record(s, actor, f"worker.{kind}d" if kind == "release" else "worker.raised", tenant_id=w.tenant_id,
                 project_id=w.project_id, target_type="digital_worker", target_id=str(w.id),
                 details={"level": level, "certificate": str(cert.id)})
    return ch, token


def rollback(s: Session, w: DigitalWorker, level: int, reason: str, user: User | None,
             actor: audit.Actor) -> WorkerAutonomyChange:
    if w.status != "in_production" or w.autonomy_level is None:
        raise WorkerError("Only a worker in production can be rolled back.")
    if level >= w.autonomy_level:
        raise WorkerError(f"A rollback lowers the level; the worker is at level {w.autonomy_level}.")
    ch = _change(s, w, "rollback" if user else "automatic_rollback", level, reason, user.id if user else None)
    audit.record(s, actor, "worker.rolled_back", tenant_id=w.tenant_id, project_id=w.project_id,
                 target_type="digital_worker", target_id=str(w.id),
                 details={"from": ch.from_level, "to": level, "automatic": user is None, "reason": reason})
    return ch


def worker_by_token(s: Session, worker_id: uuid.UUID, token: str) -> DigitalWorker | None:
    w = s.get(DigitalWorker, worker_id)
    if w is None or not w.token_hash or w.status != "in_production":
        return None
    return w if hmac.compare_digest(w.token_hash, hashlib.sha256(token.encode()).hexdigest()) else None


def _alert(s: Session, w: DigitalWorker, kind: str, key: str, message: str, detail: dict[str, Any]) -> bool:
    if s.scalar(select(WorkerAlert.id).where(WorkerAlert.worker_id == w.id, WorkerAlert.kind == kind,
                                             WorkerAlert.key == key, WorkerAlert.status == "open")):
        return False
    s.add(WorkerAlert(worker_id=w.id, tenant_id=w.tenant_id, kind=kind, key=key, message=message, detail=detail,
                      owner_id=w.owner_id))
    s.flush()
    return True


SYSTEM = audit.Actor("system", "worker-monitor", "Worker monitor")


def ingest(s: Session, t: Tenant, w: DigitalWorker, reports: list[operations.Report]) -> dict[str, Any]:
    """Store reports, act on guardrail breaches at once, then measure the window and raise alerts."""
    level = int(w.autonomy_level or 0)
    d = governing_design(s, w)
    contract = (d.outcome_contract if d else None) or {}
    fallback = int(((d.autonomy if d else None) or {}).get("fallback_level", 0))
    with tenant_connection(t, get_vault()) as tc:
        migrate_tenant_schema(tc)
        with tc.transaction(), tc.cursor() as cur:
            cur.executemany(
                "INSERT INTO estate.worker_telemetry(worker_id, occurred_at, case_ref, decision, autonomy_level, "
                "escalated, overridden, error, guardrail, measures) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                [(w.id, r.occurred_at, r.case_ref, r.decision, level, r.escalated, r.overridden, r.error,
                  r.guardrail, json.dumps(r.measures)) for r in reports])
        rows = recent(tc, w.id)
    alerts = 0
    breaches = [r for r in reports if r.guardrail]
    for b in breaches:
        alerts += _alert(s, w, "guardrail_breach", b.guardrail or "", f"The worker reported a breach of guardrail "
                         f"{b.guardrail}" + (f" on case {b.case_ref}." if b.case_ref else "."),
                         {"guardrail": b.guardrail, "case_ref": b.case_ref, "at": b.occurred_at.isoformat()})
    rolled = None
    if breaches and w.autonomy_level is not None and w.autonomy_level > fallback:
        rolled = rollback(s, w, fallback, f"Automatic: guardrail {breaches[0].guardrail} breached.", None, SYSTEM)
    m = operations.measure(contract, rows)
    for f in m["findings"]:
        alerts += _alert(s, w, f["kind"], f["key"], f["message"], f["detail"])
    return {"accepted": len(reports), "alerts_raised": alerts, "autonomy_level": w.autonomy_level,
            "rolled_back_to": rolled.to_level if rolled else None}


def recent(tc: Any, worker_id: uuid.UUID) -> list[dict[str, Any]]:
    rows = tc.execute("SELECT occurred_at, escalated, overridden, error, guardrail, measures "
                      "FROM estate.worker_telemetry WHERE worker_id = %s ORDER BY occurred_at DESC, seq DESC LIMIT %s",
                      (worker_id, operations.WINDOW)).fetchall()
    return [{"occurred_at": r[0], "escalated": r[1], "overridden": r[2], "error": r[3], "guardrail": r[4],
             "measures": dict(r[5] or {})} for r in rows]


def now() -> datetime:
    return datetime.now(UTC)
