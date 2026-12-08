"""Coexistence synchronisation (E15.F2.S1): shared entities kept in step while both systems run.

Each shared entity has a rule: a direction (source to target, target to source, or both) and a named conflict rule
(source wins, target wins, newest wins, or a person decides). A sync run reads, per entity, what changed on each side
since its watermark, in the target's record shape:

- the source through its adapter (read-only), rows whose change column moved, transformed by the entity's approved
  transformation code on the conversion workbench, exactly as a load does;
- the target through the change feed its adapter documents (`load.changes`); without one, the target side is Blocked.

Every record is compared with the digest it had when it was last synchronised (seeded from what loads delivered):
an unchanged digest is our own write coming back and is skipped; a record changed on one side flows the way the
direction allows; a record changed differently on both sides is a conflict, settled by the rule or sent to review.
Writes to the target go through its load endpoints. Writes to the source are Blocked: source connections are
read-only by design and no reverse transformation exists. Every sync action is logged in `estate.sync_actions`.
"""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any
from urllib.parse import urlencode

import psycopg
from sqlalchemy import select
from sqlalchemy.orm import Session

from astra_migrate import audit
from astra_migrate.adapters import source
from astra_migrate.adapters.contract import SourceAdapterContent, TargetAdapterContent
from astra_migrate.adapters.engines import EngineError, EngineUnavailable, jsonable, open_session
from astra_migrate.adapters.jobs import adapter_pack, content_of, params_for
from astra_migrate.adapters.target import TargetClient, TargetError, target_pack
from astra_migrate.connector_secrets import SecretError, read_for_connector
from astra_migrate.conversion.workbench import Workbench, WorkbenchBlocked
from astra_migrate.db.control import session_scope
from astra_migrate.db.models import (
    BuildArtifact,
    CoexistenceSync,
    LoadRun,
    Project,
    ReviewItem,
    SourceConnection,
    SyncRule,
    TargetConnection,
    Tenant,
)
from astra_migrate.jobs.runner import JobContext, JobFailed, actor_dict, enqueue, handler
from astra_migrate.review import service as reviews
from astra_migrate.tenancy.service import migrate_tenant_schema, tenant_connection
from astra_migrate.vault import get_vault

MAX_CHANGES = 5000  # per entity and side per run; the rest follows in the next run
KEEP_SOURCE, KEEP_TARGET = "Keep the source version", "Keep the target version"
DECIDED = ("resolved", "rejected", "dismissed")
SOURCE_WRITE_BLOCKED = ("Blocked: changes cannot be written back to the source. Source connections are read-only by "
                        "design and no reverse transformation exists.")


# ------------------------------------------------------------------ records and digests

_ISO = re.compile(r"^\d{4}-\d{2}-\d{2}([T ]\d{2}:\d{2}(:\d{2}(\.\d+)?)?(Z|[+-]\d{2}:?\d{2})?)?$")


def canon(v: Any) -> Any:
    """A comparable form of a value, so the same value read from a database row and from a JSON feed digests the
    same: numbers as normalised decimals, dates and times as UTC ISO text."""
    if v is None or isinstance(v, bool):
        return v
    if isinstance(v, int | float | Decimal):
        try:
            d = Decimal(str(v)).normalize()
        except InvalidOperation:
            return str(v)
        return format(d, "f")
    if isinstance(v, datetime):
        return (v.astimezone(UTC).replace(tzinfo=None) if v.tzinfo else v).isoformat()
    if isinstance(v, date):
        return v.isoformat()
    if isinstance(v, str) and _ISO.match(v.strip()):
        s = v.strip().replace(" ", "T").replace("Z", "+00:00")
        try:
            return canon(datetime.fromisoformat(s)) if "T" in s else date.fromisoformat(s).isoformat()
        except ValueError:
            return v
    if isinstance(v, dict | list):
        return json.loads(json.dumps(v, default=str, sort_keys=True))
    return str(v)


def shape(row: dict[str, Any], columns: list[str]) -> dict[str, Any]:
    """The record restricted to the target table's columns, named as the target names them."""
    low = {str(k).lower(): v for k, v in row.items()}
    return {c: low.get(c.lower()) for c in columns if c.lower() in low}


def record_digest(values: dict[str, Any]) -> str:
    norm = {k.lower(): canon(v) for k, v in values.items()}
    return hashlib.sha256(json.dumps(norm, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def key_of(values: dict[str, Any], key_cols: list[str]) -> str:
    low = {k.lower(): v for k, v in values.items()}
    return "|".join("" if low.get(c.lower()) is None else str(canon(low.get(c.lower()))) for c in key_cols)


@dataclass(frozen=True)
class Change:
    key: str
    values: dict[str, Any]
    digest: str
    changed_at: str | None  # canonical ISO text, comparable as text


# ------------------------------------------------------------------ the decision (pure)

@dataclass
class Action:
    key: str
    action: str  # to_target, to_source, echo, in_sync, conflict, ignored
    rule: str | None
    change: Change | None = None
    detail: dict[str, Any] = field(default_factory=dict)
    review: bool = False


def plan(direction: str, rule: str, src: dict[str, Change], tgt: dict[str, Change], synced: dict[str, str | None],
         waiting: set[str]) -> list[Action]:
    """Decide what to do with each changed record. `synced` is each record's digest when last synchronised;
    `waiting` holds records whose conflict is with a person."""
    out: list[Action] = []
    to_t, to_s = direction in ("source_to_target", "both"), direction in ("target_to_source", "both")
    for key in sorted(set(src) | set(tgt)):
        s, t, last = src.get(key), tgt.get(key), synced.get(key)
        s_new = s is not None and s.digest != last
        t_new = t is not None and t.digest != last
        if key in waiting:
            out.append(Action(key, "conflict", rule, s or t, {"why": "A person has not yet decided an earlier "
                                                                     "conflict on this record."}))
            continue
        if not s_new and not t_new:
            out.append(Action(key, "echo", None, s or t))
            continue
        if s_new and t_new:
            assert s is not None and t is not None
            if s.digest == t.digest:
                out.append(Action(key, "in_sync", None, s, {"why": "Both systems made the same change."}))
                continue
            if direction != "both":
                winner = s if to_t else t
                out.append(Action(key, "to_target" if to_t else "to_source", direction, winner,
                                  {"why": f"Changed in both systems; the direction is {direction}, so the "
                                          f"{'source' if to_t else 'target'} version is kept.",
                                   "overwritten": t.values if to_t else s.values}))
                continue
            out.append(_settle(key, rule, s, t))
            continue
        one, flows, way = (s, to_t, "to_target") if s_new else (t, to_s, "to_source")
        assert one is not None
        where = "at the source" if s_new else "in the target"
        out.append(Action(key, way, None, one) if flows else
                   Action(key, "ignored", None, one, {"why": f"Changed {where}; the direction is {direction}."}))
    return out


def _settle(key: str, rule: str, s: Change, t: Change) -> Action:
    both = {"source": s.values, "target": t.values, "source_changed_at": s.changed_at,
            "target_changed_at": t.changed_at}
    if rule == "source_wins":
        return Action(key, "to_target", rule, s, {"why": "Changed in both systems; the rule keeps the source.", **both})
    if rule == "target_wins":
        return Action(key, "to_source", rule, t, {"why": "Changed in both systems; the rule keeps the target.", **both})
    if rule == "newest_wins" and s.changed_at and t.changed_at and s.changed_at != t.changed_at:
        if s.changed_at > t.changed_at:
            return Action(key, "to_target", rule, s, {"why": "Changed in both systems; the source change is newer.",
                                                      **both})
        return Action(key, "to_source", rule, t, {"why": "Changed in both systems; the target change is newer.",
                                                  **both})
    why = ("Changed in both systems; a person decides." if rule == "review" else
           "Changed in both systems at the same time, or a change time is missing; a person decides.")
    return Action(key, "conflict", rule, None, {"why": why, **both}, review=True)


# ------------------------------------------------------------------ one entity

Reader = Callable[[str | None], tuple[list[Change], str | None]]
Writer = Callable[[list[Change]], list[tuple[str, str | None]]]


@dataclass
class Sides:
    """How one entity is read and written; a missing reader or writer carries the reason it is Blocked."""

    read_source: Reader | None
    read_target: Reader | None
    write_target: Writer | None
    write_source: Writer | None = None
    blocked: dict[str, str] = field(default_factory=dict)  # read_source, read_target, write_target, write_source


def _log(tc: psycopg.Connection[Any], project_id: uuid.UUID, job_id: uuid.UUID | None, entity: str, key: str,
         action: str, rule: str | None, outcome: str, detail: dict[str, Any]) -> None:
    tc.execute("INSERT INTO estate.sync_actions(project_id, job_id, entity, record_key, action, rule, outcome, detail) "
               "VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
               (project_id, job_id, entity, key, action, rule, outcome, json.dumps(detail, default=str)))


def _synced(tc: psycopg.Connection[Any], project_id: uuid.UUID, entity: str, keys: list[str]
            ) -> tuple[dict[str, str | None], set[str]]:
    rows = tc.execute("SELECT record_key, synced_digest, pending_review FROM estate.sync_records WHERE "
                      "project_id = %s AND entity = %s AND record_key = ANY(%s)", (project_id, entity, keys)).fetchall()
    return {k: d for k, d, _r in rows}, {k for k, _d, r in rows if r is not None}


def _mark(tc: psycopg.Connection[Any], project_id: uuid.UUID, entity: str, key: str, digest: str | None, *,
          review: uuid.UUID | None = None, pending: dict[str, Any] | None = None) -> None:
    tc.execute("INSERT INTO estate.sync_records(project_id, entity, record_key, synced_digest, pending_review, "
               "pending) VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT (project_id, entity, record_key) DO UPDATE SET "
               "synced_digest = COALESCE(EXCLUDED.synced_digest, estate.sync_records.synced_digest), "
               "pending_review = EXCLUDED.pending_review, pending = EXCLUDED.pending, updated_at = now()",
               (project_id, entity, key, digest, review, json.dumps(pending, default=str) if pending else None))


def _watermark(tc: psycopg.Connection[Any], project_id: uuid.UUID, entity: str, side: str) -> str | None:
    row = tc.execute("SELECT watermark FROM estate.sync_watermarks WHERE project_id = %s AND entity = %s AND "
                     "side = %s", (project_id, entity, side)).fetchone()
    return str(row[0]) if row else None


def _advance(tc: psycopg.Connection[Any], project_id: uuid.UUID, entity: str, side: str, mark: str | None) -> None:
    if mark is None:
        return
    tc.execute("INSERT INTO estate.sync_watermarks(project_id, entity, side, watermark) VALUES (%s,%s,%s,%s) "
               "ON CONFLICT (project_id, entity, side) DO UPDATE SET watermark = EXCLUDED.watermark, "
               "updated_at = now()", (project_id, entity, side, mark))


RaiseReview = Callable[[str, Action], uuid.UUID]


def sync_entity(tc: psycopg.Connection[Any], project_id: uuid.UUID, job_id: uuid.UUID | None, entity: str,
                direction: str, rule: str, sides: Sides, raise_review: RaiseReview) -> Counter[str]:
    """Read both sides, decide, apply and log, for one entity. Returns counts by action and outcome."""
    counts: Counter[str] = Counter()
    reads: dict[str, tuple[list[Change], str | None]] = {}
    wanted = {"source": direction in ("source_to_target", "both"), "target": direction in ("target_to_source", "both")}
    for side in ("source", "target"):
        if not wanted[side]:
            continue
        reader = sides.read_source if side == "source" else sides.read_target
        if reader is None:
            why = sides.blocked.get(f"read_{side}", f"Blocked: the {side} side cannot be read.")
            _log(tc, project_id, job_id, entity, "*", "ignored", rule, "blocked", {"why": why, "side": side})
            counts["blocked"] += 1
            continue
        reads[side] = reader(_watermark(tc, project_id, entity, side))
    src = {c.key: c for c in reads.get("source", ([], None))[0]}
    tgt = {c.key: c for c in reads.get("target", ([], None))[0]}
    synced, waiting = _synced(tc, project_id, entity, sorted(set(src) | set(tgt)))
    failed_from: set[str] = set()
    for a in plan(direction, rule, src, tgt, synced, waiting):
        counts[a.action] += 1
        if a.action == "echo":
            continue  # our own write, or a change that changed nothing: no action to log
        if a.action == "in_sync":
            assert a.change is not None
            _mark(tc, project_id, entity, a.key, a.change.digest)
            _log(tc, project_id, job_id, entity, a.key, "in_sync", None, "skipped", a.detail)
            continue
        if a.action == "ignored":
            _log(tc, project_id, job_id, entity, a.key, "ignored", rule, "skipped", a.detail)
            continue
        if a.action == "conflict":
            if not a.review:
                _log(tc, project_id, job_id, entity, a.key, "conflict", rule, "skipped", a.detail)
                continue
            item = raise_review(entity, a)
            _mark(tc, project_id, entity, a.key, None, review=item,
                  pending={"source": a.detail["source"], "target": a.detail["target"]})
            _log(tc, project_id, job_id, entity, a.key, "conflict", rule, "sent_to_review",
                 {**a.detail, "review_item": str(item)})
            counts["sent_to_review"] += 1
            continue
        outcome, reason = apply(sides, a)
        counts[outcome] += 1
        if outcome == "applied":
            assert a.change is not None
            _mark(tc, project_id, entity, a.key, a.change.digest)
        elif outcome == "failed":
            failed_from.add("source" if a.action == "to_target" else "target")
        _log(tc, project_id, job_id, entity, a.key, a.action, a.rule, outcome,
             {**a.detail, **({"reason": reason} if reason else {})})
    # A side's watermark moves only when nothing read from it failed to apply, so failed changes are read again.
    for side, (_changes, mark) in reads.items():
        if side not in failed_from:
            _advance(tc, project_id, entity, side, mark)
    return counts


def apply(sides: Sides, a: Action) -> tuple[str, str | None]:
    assert a.change is not None
    writer = sides.write_target if a.action == "to_target" else sides.write_source
    if writer is None:
        key = "write_target" if a.action == "to_target" else "write_source"
        return "blocked", sides.blocked.get(key, SOURCE_WRITE_BLOCKED if key == "write_source" else
                                            "Blocked: the target cannot be written.")
    outcome, reason = writer([a.change])[0]
    return ("applied" if outcome == "loaded" else "blocked" if outcome == "blocked" else "failed"), reason


def resolved(tc: psycopg.Connection[Any], project_id: uuid.UUID, job_id: uuid.UUID | None, entity: str,
             sides: Sides, decisions: dict[uuid.UUID, str | None]) -> Counter[str]:
    """Apply the versions people chose for conflicts sent to review. `decisions` maps review item to the side kept
    ('source' or 'target'), or None when the reviewer left both systems as they are."""
    counts: Counter[str] = Counter()
    rows = tc.execute("SELECT record_key, pending_review, pending FROM estate.sync_records WHERE project_id = %s AND "
                      "entity = %s AND pending_review = ANY(%s)", (project_id, entity, list(decisions))).fetchall()
    for key, item, pending in rows:
        side = decisions[item]
        if side is None:
            _mark(tc, project_id, entity, key, None)
            _log(tc, project_id, job_id, entity, key, "conflict", "review", "resolved",
                 {"why": "The reviewer left both systems as they are.", "review_item": str(item)})
            counts["left_as_is"] += 1
            continue
        values = (pending or {}).get(side) or {}
        change = Change(key, values, record_digest(values), None)
        a = Action(key, "to_target" if side == "source" else "to_source", "review", change,
                   {"why": f"The reviewer kept the {side} version.", "review_item": str(item)})
        outcome, reason = apply(sides, a)
        counts[outcome] += 1
        _mark(tc, project_id, entity, key, change.digest if outcome == "applied" else None)
        _log(tc, project_id, job_id, entity, key, a.action, "review", outcome,
             {**a.detail, **({"reason": reason} if reason else {})})
    return counts


# ------------------------------------------------------------------ wiring to real systems

@dataclass
class EntityPlan:
    name: str
    target_table: str
    target_columns: list[str]
    key_cols: list[str]
    artifact: dict[str, Any]


def source_reader(sess: Any, ent: Any, wb: Workbench, ep: EntityPlan,
                  stage: Callable[[Workbench, dict[str, Any], list[dict[str, Any]]],
                                  tuple[str | None, list[dict[str, Any]]]]) -> Reader:
    dc = str(ent.delta_column)

    def read(mark: str | None) -> tuple[list[Change], str | None]:
        # in change order, so a capped read never skips an earlier change
        sql = f"SELECT * FROM {source._table(sess, ent.table)}"
        if mark is not None:
            sql += f" WHERE {sess.quote(dc)} > %s"
        sql += f" ORDER BY {sess.quote(dc)}"
        rows = [{k: jsonable(v) for k, v in r.items()}
                for r in sess.query(sql, (mark,) if mark is not None else None, limit=MAX_CHANGES)]
        if not rows:
            return [], mark
        err, staged = stage(wb, ep.artifact, rows)
        if err:
            raise JobFailed(f"The approved transformation for {ep.name} failed: {err}")
        if len(staged) != len(rows):
            raise JobFailed(f"The approved transformation for {ep.name} returned {len(staged)} rows for {len(rows)}; "
                            "a sync needs one target record per source row.")
        out = []
        for raw, row in zip(rows, staged, strict=True):
            vals = shape(row, ep.target_columns)
            at = {k.lower(): v for k, v in raw.items()}.get(dc.lower())
            out.append(Change(key_of(vals, ep.key_cols), vals, record_digest(vals),
                              str(canon(at)) if at is not None else None))
        return out, _next_mark(out, mark, len(rows) >= MAX_CHANGES)
    return read


def _next_mark(changes: list[Change], mark: str | None, capped: bool) -> str | None:
    """The latest change time read. When the read was capped, rows sharing the last change time may remain, so the
    mark stops just before it; those rows are read again and the ones already applied are recognised as echoes."""
    marks = sorted(c.changed_at for c in changes if c.changed_at)
    if not marks:
        return mark
    if capped:
        earlier = [m for m in marks if m < marks[-1]]
        return earlier[-1] if earlier else mark
    return marks[-1]


def target_reader(client: TargetClient, feed: Any, ep: EntityPlan) -> Reader:
    def read(mark: str | None) -> tuple[list[Change], str | None]:
        path = feed.path + (f"?{urlencode({feed.since_param: mark})}" if mark else "")
        status, body, error = client.call("GET", path, None, f"sync:{ep.target_table}"[:100])
        if error or status is None or status >= 300 or not isinstance(body, dict):
            raise JobFailed(f"The target's change feed for {ep.target_table} failed: {error or status}")
        items = body.get(feed.items_field) or []
        if not isinstance(items, list):
            raise JobFailed(f"The target's change feed for {ep.target_table} returned no list of records.")
        out = []
        for it in items[:MAX_CHANGES]:
            if not isinstance(it, dict):
                continue
            vals = shape(it, ep.target_columns)
            at = {k.lower(): v for k, v in it.items()}.get(feed.changed_at_field.lower())
            out.append(Change(key_of(vals, ep.key_cols), vals, record_digest(vals),
                              str(canon(at)) if at is not None else None))
        return out, _next_mark(out, mark, len(items) >= feed.page_size)
    return read


def target_writer(client: TargetClient, endpoint: Any, table: str) -> Writer:
    def write(changes: list[Change]) -> list[tuple[str, str | None]]:
        try:
            res = client.send(endpoint, [c.values for c in changes], f"sync:{table}"[:100])
        except TargetError as e:
            return [("blocked", str(e))] * len(changes)
        return [(outcome, reason) for outcome, _http, reason in res]
    return write


def seed(tc: psycopg.Connection[Any], project_id: uuid.UUID, ep: EntityPlan, runs: list[uuid.UUID]) -> int:
    """First sync of an entity: what loads delivered is what was last synchronised, so records the target already
    holds are not sent again."""
    have = tc.execute("SELECT 1 FROM estate.sync_records WHERE project_id = %s AND entity = %s LIMIT 1",
                      (project_id, ep.name)).fetchone()
    if have or not runs:
        return 0
    n = 0
    for _key, payload in tc.execute(
            "SELECT DISTINCT ON (record_key) record_key, payload FROM estate.load_records r "
            "JOIN unnest(%s::uuid[]) WITH ORDINALITY AS o(id, n) ON o.id = r.run_id "
            "WHERE r.target_table = %s AND r.status IN ('loaded', 'unchanged') ORDER BY record_key, o.n DESC",
            (runs, ep.target_table)).fetchall():
        vals = shape(payload, ep.target_columns)
        _mark(tc, project_id, ep.name, key_of(vals, ep.key_cols), record_digest(vals))
        n += 1
    return n


def next_run(minutes: int, after: datetime) -> datetime:
    return after + timedelta(minutes=minutes)


def _review_for(s: Session, t: Tenant, p: Project, ctx: JobContext) -> RaiseReview:
    def raise_review(entity: str, a: Action) -> uuid.UUID:
        r = reviews.new_item(
            s, tenant_id=t.id, project_id=p.id, kind="decision",
            title=f"Sync conflict on {entity} {a.key}"[:300],
            question=(f"{entity} {a.key} changed differently in both systems. Which version should both systems "
                      "keep?"),
            options=[KEEP_SOURCE, KEEP_TARGET], owner_role="customer_data_owner",
            requested_by=actor_dict(audit.Actor.system("coexistence-sync")),
            context={"sync": {"entity": entity, "key": a.key, "rule": a.rule}}, subject_type="decision",
            risk="medium",
            evidence=[{"label": f"{side.capitalize()} version", "kind": "sync_version",
                       "ref": {"side": side, "entity": entity, "key": a.key, "values": a.detail.get(side),
                               "changed_at": a.detail.get(f"{side}_changed_at")}} for side in ("source", "target")],
            compliance=reviews.compliance_for(s, p.id, "decision"))
        s.flush()
        return r.id
    return raise_review


@handler("coexistence.sync")
def run_sync(ctx: JobContext) -> dict[str, Any]:
    from astra_migrate.loads.engine import _stage

    project_id = uuid.UUID(ctx.payload["project_id"])
    summary: dict[str, Any] = {"entities": {}}
    with session_scope() as s:
        cfg = s.get(CoexistenceSync, project_id)
        p = s.get(Project, project_id)
        if cfg is None or p is None:
            raise JobFailed("The sync settings or the project no longer exist.")
        t = s.get(Tenant, p.tenant_id)
        conn = s.get(SourceConnection, cfg.source_connection_id)
        if t is None or conn is None:
            raise JobFailed("The tenant or the source connection no longer exists.")
        rules = list(s.scalars(select(SyncRule).where(SyncRule.project_id == project_id, SyncRule.enabled.is_(True))
                               .order_by(SyncRule.entity)))
        scontent = content_of(adapter_pack(s, conn.adapter))
        if not isinstance(scontent, SourceAdapterContent):
            raise JobFailed("The source connection's adapter is not a source adapter.")
        try:
            params = params_for(s, conn, t)
        except SecretError as e:
            raise JobFailed(f"The source connection's password reference cannot be read: {e}") from e
        tconn = s.get(TargetConnection, cfg.target_connection_id) if cfg.target_connection_id else None
        tcontent: TargetAdapterContent | None = None
        client: TargetClient | None = None
        target_why = "Blocked: no target connection is set for the sync."
        if tconn is not None:
            _pk, tcontent = target_pack(s, tconn.adapter)
            try:
                secret = read_for_connector(s, get_vault(), t, tconn.client_secret_ref, f"target:{tconn.name}")
                s.expunge(tconn)
                client = TargetClient(tconn, tcontent, secret)
            except SecretError as e:
                target_why = f"Blocked: the target connection's secret cannot be read: {e}"
        arts = [a for a in s.scalars(select(BuildArtifact).where(BuildArtifact.project_id == project_id,
                                                                 BuildArtifact.kind == "transformation",
                                                                 BuildArtifact.status == "approved"))]
        runs = [r.id for r in s.scalars(select(LoadRun).where(LoadRun.project_id == project_id,
                                                              LoadRun.kind != "rehearsal",
                                                              LoadRun.status == "succeeded")
                                        .order_by(LoadRun.number))]
        decided = {r.id: ("source" if r.resolution == KEEP_SOURCE else "target" if r.resolution == KEEP_TARGET
                          else None)
                   for r in s.scalars(select(ReviewItem).where(ReviewItem.project_id == project_id,
                                                               ReviewItem.status.in_(DECIDED),
                                                               ReviewItem.context.has_key("sync")))
                   if not (r.context or {}).get("sync", {}).get("applied")}
        rule_list = [(r.entity, r.direction, r.conflict_rule) for r in rules]
        engine = conn.engine
        s.expunge(t)
        p_obj = p
        s.expunge(p_obj)
    if not rule_list:
        raise JobFailed("No shared entity has a sync rule.")
    entities = {e.name: e for e in scontent.entities}
    try:
        wb: Workbench | None = Workbench()
    except WorkbenchBlocked as e:
        wb, wb_why = None, str(e)
    else:
        wb_why = ""
    try:
        sess = open_session(engine, params)
    except (EngineUnavailable, EngineError) as e:
        if wb is not None:
            wb.close()
        raise JobFailed(str(e)) from e
    try:
        with tenant_connection(t, get_vault()) as tc, session_scope() as s:
            migrate_tenant_schema(tc)
            code: dict[str, dict[str, Any]] = {}
            for a in arts:
                row = tc.execute("SELECT inputs, code FROM estate.build_code WHERE artifact_id = %s",
                                 (a.id,)).fetchone()
                if row and "source_columns" in row[0]:
                    code[str(a.id)] = {**row[0], "_code": row[1]}
            raise_review = _review_for(s, t, p_obj, ctx)
            for name, direction, rule in rule_list:
                ent = entities.get(name)
                inp = next((i for i in code.values() if ent and i["source_table"].lower() == ent.table.lower()),
                           None)
                if ent is None or inp is None:
                    why = (f"{name} is not an entity of the source adapter." if ent is None else
                           f"No approved transformation moves {name}; it cannot be synchronised.")
                    _log(tc, project_id, ctx.job_id, name, "*", "ignored", rule, "blocked", {"why": why})
                    summary["entities"][name] = {"blocked": why}
                    continue
                cols = [str(c["name"]) for c in inp["target_columns"]]
                cm = {m["source"].lower(): m["target"] for m in inp["mappings"]}
                key_cols = [cm[k.lower()] for k in ent.key if k.lower() in cm]
                if len(key_cols) != len(ent.key):
                    why = f"The transformation for {name} does not carry the whole entity key."
                    _log(tc, project_id, ctx.job_id, name, "*", "ignored", rule, "blocked", {"why": why})
                    summary["entities"][name] = {"blocked": why}
                    continue
                art = {"name": name, "code": inp["_code"], "inputs": {k: v for k, v in inp.items() if k != "_code"}}
                ep = EntityPlan(name, inp["target_table"].lower(), cols, key_cols, art)
                blocked: dict[str, str] = {"write_source": SOURCE_WRITE_BLOCKED}
                rs: Reader | None = None
                if not ent.delta_column:
                    blocked["read_source"] = (f"Blocked: the source adapter records no change column for {name}, so "
                                              "its changes cannot be found.")
                elif wb is None:
                    blocked["read_source"] = f"Blocked: {wb_why}"
                else:
                    rs = source_reader(sess, ent, wb, ep, _stage)
                feed = next((f for f in (tcontent.load.changes if tcontent else [])
                             if f.table.lower() == ep.target_table), None)
                endpoint = next((e for e in (tcontent.load.endpoints if tcontent else [])
                                 if (e.table or "").lower() == ep.target_table), None)
                rt = target_reader(client, feed, ep) if client and feed else None
                wt = target_writer(client, endpoint, ep.target_table) if client and endpoint else None
                if rt is None:
                    blocked["read_target"] = target_why if client is None else (
                        f"Blocked: the target adapter documents no change feed for {ep.target_table}.")
                if wt is None:
                    blocked["write_target"] = target_why if client is None else (
                        f"Blocked: the target adapter records no load endpoint for {ep.target_table}.")
                sides = Sides(rs, rt, wt, None, blocked)
                seeded = seed(tc, project_id, ep, runs)
                ctx.progress(10, f"Synchronising {name}")
                counts = resolved(tc, project_id, ctx.job_id, name, sides, decided) if decided else Counter()
                counts.update(sync_entity(tc, project_id, ctx.job_id, name, direction, rule, sides, raise_review))
                summary["entities"][name] = {"direction": direction, "rule": rule, "seeded": seeded, **counts}
            if decided:
                for item in s.scalars(select(ReviewItem).where(ReviewItem.id.in_(list(decided)))):
                    ctx_ = dict(item.context or {})
                    sync_ctx = dict(ctx_.get("sync") or {})
                    if not sync_ctx.get("applied"):
                        sync_ctx["applied"] = True
                        ctx_["sync"] = sync_ctx
                        item.context = ctx_
            cfg2 = s.get(CoexistenceSync, project_id)
            if cfg2 is not None:
                cfg2.last_run_at = datetime.now(UTC)
            audit.record(s, ctx.actor, "coexistence.synced", tenant_id=t.id, project_id=project_id,
                         target_type="project", target_id=str(project_id), details=summary)
    finally:
        sess.close()
        if wb is not None:
            wb.close()
    return summary


def on_review(s: Session, t: Tenant, r: ReviewItem) -> None:
    """A person decided a sync conflict: run the sync, which applies the chosen version first."""
    if r.project_id is None or r.status not in DECIDED:
        return
    cfg = s.get(CoexistenceSync, r.project_id)
    if cfg is None:
        return
    enqueue(s, "coexistence.sync", "Apply a decided sync conflict", audit.Actor.system("coexistence-sync"),
            {"project_id": str(r.project_id)}, tenant_id=t.id, project_id=r.project_id)


def tick() -> int:
    """Enqueue the sync for every project whose interval has passed. Returns how many were enqueued."""
    now = datetime.now(UTC)
    n = 0
    with session_scope() as s:
        due = list(s.scalars(select(CoexistenceSync).where(CoexistenceSync.enabled.is_(True),
                                                           CoexistenceSync.next_run_at <= now)
                             .with_for_update(skip_locked=True)))
        for cfg in due:
            p = s.get(Project, cfg.project_id)
            if p is None:
                continue
            enqueue(s, "coexistence.sync", f"Coexistence sync for {p.name}", audit.Actor.system("scheduler"),
                    {"project_id": str(cfg.project_id)}, tenant_id=cfg.tenant_id, project_id=cfg.project_id)
            cfg.next_run_at = next_run(cfg.interval_minutes, now)
            n += 1
    return n
