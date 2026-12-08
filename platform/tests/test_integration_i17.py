"""I17 integration: the audit log streamed to the tenant's own security monitoring tool (Splunk and Microsoft
Sentinel), with alerts on failure and delay; and coexistence synchronisation with named conflict rules, where every
sync action is logged."""

from __future__ import annotations

import json
import threading
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs

import httpx
import pytest

from astra_migrate import siem
from astra_migrate.config import get_settings
from astra_migrate.db.control import session_scope
from astra_migrate.db.models import AuditStream, SourceConnection, Tenant
from astra_migrate.loads import sync
from astra_migrate.tenancy.service import migrate_tenant_schema, tenant_connection
from astra_migrate.vault import get_vault

H = dict[str, str]


# ------------------------------------------------------------------ audit streams: pure

def test_stream_endpoints_must_be_https_and_complete() -> None:
    ep, st = siem.check_config("splunk", "https://SIEM.example:8088", {})
    assert ep == "https://siem.example:8088/services/collector/event" and st == {}
    assert siem.check_config("splunk", "https://siem.example:8088/services/collector/event/", {"index": "sec"})[1] \
        == {"index": "sec"}
    for bad, why in (("http://siem.example:8088", "HTTPS"), ("https://u:p@siem.example", "credentials"),
                     ("https://siem.example/other", "Event Collector"), ("http://127.0.0.1:9", "HTTPS")):
        with pytest.raises(siem.StreamError, match=why):
            siem.check_config("splunk", bad, {})
    assert siem.check_config("splunk", "http://127.0.0.1:9", {}, allow_insecure=True)[0].startswith("http://127.0.0.1")
    with pytest.raises(siem.StreamError, match="HTTPS"):  # the test-stack switch never opens a non-loopback host
        siem.check_config("splunk", "http://siem.example:8088", {}, allow_insecure=True)
    good = {"dcr_immutable_id": "dcr-" + "a" * 32, "stream_name": "Custom-AstraAudit",
            "entra_tenant_id": str(uuid.uuid4()), "client_id": str(uuid.uuid4())}
    assert siem.check_config("sentinel", "https://dce.ingest.monitor.azure.com", good)[1] == good
    with pytest.raises(siem.StreamError, match="needs the setting stream_name"):
        siem.check_config("sentinel", "https://dce.ingest.monitor.azure.com",
                          {k: v for k, v in good.items() if k != "stream_name"})
    with pytest.raises(siem.StreamError, match="Unknown settings"):
        siem.check_config("sentinel", "https://dce.ingest.monitor.azure.com", {**good, "extra": "x"})
    with pytest.raises(siem.StreamError, match="no path"):
        siem.check_config("sentinel", "https://dce.ingest.monitor.azure.com/x", good)


def _event(seq: int, **kw: Any) -> dict[str, Any]:
    return {"seq": seq, "occurred_at": "2026-12-08T10:00:00+00:00", "actor_type": "user", "actor_id": "u",
            "actor_name": "U", "action": "x.y", "outcome": "success", "tenant_id": "t", "project_id": None,
            "target_type": None, "target_id": None, "details": {"k": "v"}, "trace_id": None, "prev_hash": "a",
            "hash": "b", **kw}


def test_payload_shapes() -> None:
    body = siem.splunk_body([_event(1), _event(2)], {"index": "sec"}).decode().split("\n")
    first = json.loads(body[0])
    assert len(body) == 2 and first["index"] == "sec" and first["event"]["seq"] == 1
    assert first["sourcetype"] == "astra:audit" and first["time"] == datetime(2026, 12, 8, 10, tzinfo=UTC).timestamp()
    row = siem.sentinel_rows([_event(7)])[0]
    assert row["Seq"] == 7 and row["TimeGenerated"] == "2026-12-08T10:00:00+00:00" and row["Hash"] == "b"
    big = [{"x": "y" * 1000, "i": i} for i in range(2000)]
    chunks = siem._chunks(big)
    assert len(chunks) > 1 and sum(len(c) for c in chunks) == 2000
    assert all(len(json.dumps(c, separators=(",", ":")).encode()) <= siem.MAX_BODY for c in chunks)


def test_sentinel_send_gets_a_token_then_ingests() -> None:
    seen: list[httpx.Request] = []
    tid, cid = str(uuid.uuid4()), str(uuid.uuid4())

    def handle(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        if req.url.path.endswith("/oauth2/v2.0/token"):
            return httpx.Response(200, json={"access_token": "tok-123", "expires_in": 3600})
        return httpx.Response(204)

    st = AuditStream(id=uuid.uuid4(), kind="sentinel", endpoint="https://dce.example",
                     settings={"dcr_immutable_id": "dcr-" + "b" * 32, "stream_name": "Custom-A",
                               "entra_tenant_id": tid, "client_id": cid})
    with httpx.Client(transport=httpx.MockTransport(handle)) as http:
        siem.send(http, st, "client-secret-value", [_event(1), _event(2)])
        siem.send(http, st, "client-secret-value", [_event(3)])  # the token is reused
    token_reqs = [r for r in seen if r.url.path.endswith("/token")]
    assert len(token_reqs) == 1 and str(token_reqs[0].url) == f"https://login.microsoftonline.com/{tid}/oauth2/v2.0/token"
    form = parse_qs(token_reqs[0].content.decode())
    assert form["client_id"] == [cid] and form["scope"] == ["https://monitor.azure.com/.default"]
    ingest = [r for r in seen if "dataCollectionRules" in r.url.path]
    assert len(ingest) == 2 and ingest[0].headers["authorization"] == "Bearer tok-123"
    assert ingest[0].url.params["api-version"] == siem.SENTINEL_API_VERSION
    assert [row["Seq"] for row in json.loads(ingest[0].content)] == [1, 2]
    siem.forget(st.id)


# ------------------------------------------------------------------ audit streams: a real HTTP collector

class _Collector:
    """A Splunk HTTP Event Collector stand-in on a loopback port: checks the token, records what arrives, and
    refuses everything while `down` is set."""

    def __init__(self, token: str) -> None:
        self.token, self.down = token, False
        self.events: list[dict[str, Any]] = []
        self.auth: list[str | None] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode()
                outer.auth.append(self.headers.get("Authorization"))
                if outer.down or self.path != "/services/collector/event":
                    self.send_response(503 if outer.down else 404)
                    self.end_headers()
                    self.wfile.write(b'{"text":"Server is busy","code":9}')
                    return
                if self.headers.get("Authorization") != f"Splunk {outer.token}":
                    self.send_response(403)
                    self.end_headers()
                    return
                outer.events.extend(json.loads(line) for line in body.split("\n") if line)
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'{"text":"Success","code":0}')

            def log_message(self, *a: Any) -> None:
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()


@pytest.fixture
def collector(monkeypatch: pytest.MonkeyPatch) -> Iterator[_Collector]:
    monkeypatch.setattr(get_settings(), "siem_allow_insecure_loopback", True)
    c = _Collector("hec-" + uuid.uuid4().hex)
    yield c
    c.close()


@pytest.mark.integration
def test_audit_log_streams_to_splunk_with_alerts_on_failure(client: Any, admin: H, tenant_factory: Any,
                                                            user_factory: Any, collector: _Collector,
                                                            monkeypatch: pytest.MonkeyPatch) -> None:
    tenant, other = tenant_factory(), tenant_factory()
    tid = tenant["id"]
    lead_h, _ = user_factory(("customer_it_security_lead", "tenant", tid))
    owner_h, _ = user_factory(("customer_data_owner", "tenant", tid))
    r = client.post(f"/api/v1/tenants/{tid}/secrets", headers=lead_h,
                    json={"name": "splunk-hec", "description": "HEC token", "value": collector.token})
    assert r.status_code == 201, r.text
    body = {"name": "Security operations", "kind": "splunk", "endpoint": collector.url,
            "settings": {"index": "astra", "sourcetype": "astra:audit"}, "secret_ref": "secret://splunk-hec",
            "start": "all"}
    assert client.post(f"/api/v1/tenants/{tid}/audit-streams", headers=owner_h, json=body).status_code == 403
    bad = client.post(f"/api/v1/tenants/{tid}/audit-streams", headers=lead_h,
                      json={**body, "secret_ref": "secret://missing"})
    assert bad.status_code == 422 and "No secret named" in bad.text
    created = client.post(f"/api/v1/tenants/{tid}/audit-streams", headers=lead_h, json=body)
    assert created.status_code == 201, created.text
    sid = created.json()["id"]
    assert created.json()["lag"]["undelivered"] > 0  # the whole log is waiting

    d = client.post(f"/api/v1/audit-streams/{sid}/deliver", headers=lead_h)
    assert d.status_code == 200, d.text
    assert d.json()["error"] is None and d.json()["caught_up"] and d.json()["stream"]["lag"]["undelivered"] == 0
    seqs = [e["event"]["seq"] for e in collector.events]
    assert seqs == sorted(seqs) and len(seqs) == len(set(seqs))
    assert {e["event"]["tenant_id"] for e in collector.events} == {tid}  # never another tenant's events
    assert {e["index"] for e in collector.events} == {"astra"}
    actions = {e["event"]["action"] for e in collector.events}
    assert {"audit_stream.created", "secret.created"} <= actions

    # The tool goes down: the failure raises an alert at once, and nothing is lost.
    client.post(f"/api/v1/tenants/{other['id']}/projects", headers=admin, json={"name": "Elsewhere"})
    client.post(f"/api/v1/tenants/{tid}/projects", headers=admin, json={"name": "Streamed project"})
    collector.down = True
    monkeypatch.setattr(siem, "MAX_DELAY", timedelta(0))
    failed = client.post(f"/api/v1/audit-streams/{sid}/deliver", headers=lead_h).json()
    assert failed["error"] and "HTTP 503" in failed["error"] and failed["sent"] == 0
    kinds = {a["kind"] for a in failed["stream"]["open_alerts"]}
    assert kinds == {"export_failed", "export_delayed"}
    alerts = client.get(f"/api/v1/tenants/{tid}/security-alerts", headers=lead_h).json()
    assert alerts["can_acknowledge"] and {a["kind"] for a in alerts["alerts"]} >= kinds
    fail_alert = next(a for a in alerts["alerts"] if a["kind"] == "export_failed")
    assert "could not deliver" in fail_alert["message"]
    assert client.post(f"/api/v1/security-alerts/{fail_alert['id']}/acknowledge", headers=owner_h).status_code == 403
    ack = client.post(f"/api/v1/security-alerts/{fail_alert['id']}/acknowledge", headers=lead_h)
    assert ack.status_code == 200 and ack.json()["status"] == "acknowledged"
    # a second failure does not raise a second alert
    again = client.post(f"/api/v1/audit-streams/{sid}/deliver", headers=lead_h).json()
    assert again["stream"]["consecutive_failures"] >= 2
    assert len([a for a in again["stream"]["open_alerts"] if a["kind"] == "export_failed"]) == 1

    # The tool is back: everything waiting arrives in order, and the alerts resolve.
    collector.down = False
    monkeypatch.setattr(siem, "MAX_DELAY", timedelta(minutes=5))
    ok = client.post(f"/api/v1/audit-streams/{sid}/deliver", headers=lead_h).json()
    assert ok["error"] is None and ok["stream"]["open_alerts"] == [] and ok["stream"]["consecutive_failures"] == 0
    seqs = [e["event"]["seq"] for e in collector.events]
    assert seqs == sorted(seqs) and len(seqs) == len(set(seqs))
    got = {e["event"]["action"] for e in collector.events}
    assert {"audit_stream.failed", "security_alert.acknowledged"} <= got
    assert all(e["event"]["tenant_id"] == tid for e in collector.events)
    resolved = client.get(f"/api/v1/tenants/{tid}/security-alerts?status=resolved", headers=lead_h).json()
    assert {a["kind"] for a in resolved["alerts"]} == {"export_failed", "export_delayed"}

    # Turning the stream off stops delivery; the configuration change is itself audited.
    off = client.patch(f"/api/v1/audit-streams/{sid}", headers=lead_h, json={"enabled": False})
    assert off.status_code == 200 and off.json()["enabled"] is False
    listed = client.get(f"/api/v1/tenants/{tid}/audit-streams", headers=owner_h).json()
    assert listed["can_manage"] is False and listed["streams"][0]["name"] == "Security operations"
    with session_scope() as s:
        st = s.get(AuditStream, uuid.UUID(sid))
        assert st is not None and st.cursor_seq == max(e["event"]["seq"] for e in collector.events)
    siem.forget(uuid.UUID(sid))


# ------------------------------------------------------------------ coexistence sync: pure

def _c(key: str, v: Any, at: str | None = None) -> sync.Change:
    vals = {"id": key, "amount": v}
    return sync.Change(key, vals, sync.record_digest(vals), at)


def test_same_values_from_a_row_and_from_json_digest_the_same() -> None:
    row = {"ID": 7, "Amount": Decimal("100.50"), "Changed": datetime(2026, 12, 8, 9, 30, tzinfo=UTC)}
    feed = {"id": "7", "amount": 100.5, "changed": "2026-12-08T09:30:00Z"}
    assert sync.record_digest(row) == sync.record_digest(feed)
    assert sync.record_digest({"amount": 1}) != sync.record_digest({"amount": 2})
    assert sync.key_of({"PolicyNo": "P-1", "Seq": 2}, ["policyno", "seq"]) == "P-1|2"
    assert sync.shape({"A": 1, "b": 2, "extra": 3}, ["a", "B"]) == {"a": 1, "B": 2}


def test_plan_follows_direction_echoes_and_rules() -> None:
    synced = {"1": _c("1", 1).digest, "2": _c("2", 1).digest, "3": _c("3", 1).digest}
    src = {"1": _c("1", 1), "2": _c("2", 2, "2026-12-08T10:00:00"), "3": _c("3", 5, "2026-12-08T10:00:00"),
           "4": _c("4", 9, "2026-12-08T11:00:00")}
    tgt = {"3": _c("3", 6, "2026-12-08T12:00:00"), "5": _c("5", 1)}
    acts = {a.key: a for a in sync.plan("both", "source_wins", src, tgt, synced, set())}
    assert acts["1"].action == "echo"  # our own write coming back
    assert acts["2"].action == "to_target" and acts["4"].action == "to_target" and acts["5"].action == "to_source"
    assert acts["3"].action == "to_target" and acts["3"].rule == "source_wins" and "target" in acts["3"].detail
    t_wins = {a.key: a for a in sync.plan("both", "target_wins", src, tgt, synced, set())}
    assert t_wins["3"].action == "to_source" and t_wins["3"].change == tgt["3"]
    newest = {a.key: a for a in sync.plan("both", "newest_wins", src, tgt, synced, set())}
    assert newest["3"].action == "to_source"  # the target change is newer
    review = {a.key: a for a in sync.plan("both", "review", src, tgt, synced, set())}
    assert review["3"].action == "conflict" and review["3"].review
    same_time = sync.plan("both", "newest_wins", {"3": _c("3", 5, "t1")}, {"3": _c("3", 6, "t1")}, synced, set())
    assert same_time[0].review  # no way to tell which is newer: a person decides
    one_way = {a.key: a for a in sync.plan("source_to_target", "review", src, tgt, synced, set())}
    assert one_way["3"].action == "to_target" and "overwritten" in one_way["3"].detail
    assert one_way["5"].action == "ignored"
    agreed = sync.plan("both", "review", {"3": _c("3", 7)}, {"3": _c("3", 7)}, synced, set())
    assert agreed[0].action == "in_sync"
    waiting = sync.plan("both", "source_wins", {"3": _c("3", 8)}, {}, synced, {"3"})
    assert waiting[0].action == "conflict" and not waiting[0].review


def test_capped_reads_do_not_skip_rows_sharing_the_last_change_time() -> None:
    rows = [_c("1", 1, "a"), _c("2", 1, "b"), _c("3", 1, "b")]
    assert sync._next_mark(rows, None, capped=False) == "b"
    assert sync._next_mark(rows, None, capped=True) == "a"
    assert sync._next_mark([_c("1", 1, "b")], "z0", capped=True) == "z0"
    assert sync._next_mark([], "m", capped=False) == "m"


# ------------------------------------------------------------------ coexistence sync: logged in the tenant database

@pytest.mark.integration
def test_every_sync_action_is_logged_and_conflicts_follow_the_rule(client: Any, admin: H,
                                                                    tenant_factory: Any) -> None:
    tenant = tenant_factory()
    pid = uuid.UUID(client.post(f"/api/v1/tenants/{tenant['id']}/projects", headers=admin,
                                json={"name": "Sync"}).json()["id"])
    with session_scope() as s:
        t = s.get(Tenant, uuid.UUID(tenant["id"]))
        assert t is not None
        s.expunge(t)
    reviews: list[str] = []

    def raise_review(entity: str, a: sync.Action) -> uuid.UUID:
        reviews.append(a.key)
        return uuid.uuid4()

    sent: list[list[str]] = []
    failing = {"9"}

    def write_target(changes: list[sync.Change]) -> list[tuple[str, str | None]]:
        sent.append([c.key for c in changes])
        return [("rejected", "HTTP 400: bad amount") if c.key in failing else ("loaded", None) for c in changes]

    feeds: dict[str, list[sync.Change]] = {"source": [], "target": []}

    def reader(side: str) -> sync.Reader:
        def read(mark: str | None) -> tuple[list[sync.Change], str | None]:
            items = [c for c in feeds[side] if mark is None or (c.changed_at or "") > mark]
            return items, max((c.changed_at for c in items if c.changed_at), default=mark)
        return read

    sides = sync.Sides(reader("source"), reader("target"), write_target, None,
                       {"write_source": sync.SOURCE_WRITE_BLOCKED})
    with tenant_connection(t, get_vault()) as tc:
        migrate_tenant_schema(tc)
        sync._mark(tc, pid, "policy", "1", _c("1", 1).digest)  # what an earlier load delivered
        feeds["source"] = [_c("1", 1, "2026-12-08T09:00:00"), _c("2", 2, "2026-12-08T09:01:00"),
                           _c("3", 5, "2026-12-08T09:02:00"), _c("9", -1, "2026-12-08T09:03:00")]
        feeds["target"] = [_c("3", 6, "2026-12-08T09:05:00"), _c("4", 4, "2026-12-08T09:06:00")]
        counts = sync.sync_entity(tc, pid, None, "policy", "both", "review", sides, raise_review)
        assert counts["echo"] == 1 and counts["applied"] == 1 and counts["failed"] == 1
        assert counts["blocked"] == 1 and counts["sent_to_review"] == 1 and reviews == ["3"]
        log = {(k, a, o) for k, a, o in tc.execute(
            "SELECT record_key, action, outcome FROM estate.sync_actions WHERE project_id = %s", (pid,)).fetchall()}
        assert log == {("2", "to_target", "applied"), ("9", "to_target", "failed"), ("4", "to_source", "blocked"),
                       ("3", "conflict", "sent_to_review")}
        reason = tc.execute("SELECT detail->>'reason' FROM estate.sync_actions WHERE project_id = %s AND "
                            "record_key = '4'", (pid,)).fetchone()
        assert reason is not None and "read-only" in reason[0]
        # A failed write keeps the source watermark, so the record is read again; the target side moved on.
        assert sync._watermark(tc, pid, "policy", "source") is None
        assert sync._watermark(tc, pid, "policy", "target") == "2026-12-08T09:06:00"

        # Second run: the applied record is now an echo; the failed one is retried and succeeds; the record waiting
        # for review is not touched.
        failing.clear()
        feeds["target"] = []
        counts2 = sync.sync_entity(tc, pid, None, "policy", "both", "review", sides, raise_review)
        assert counts2["echo"] == 2 and counts2["applied"] == 1 and counts2["conflict"] == 1
        assert sent[-1] == ["9"] and reviews == ["3"]
        assert sync._watermark(tc, pid, "policy", "source") == "2026-12-08T09:03:00"

        # The reviewer keeps the source version: it is written to the target and logged as resolved by review.
        item = tc.execute("SELECT pending_review FROM estate.sync_records WHERE project_id = %s AND record_key = '3'",
                          (pid,)).fetchone()
        assert item is not None and item[0] is not None
        done = sync.resolved(tc, pid, None, "policy", sides, {item[0]: "source"})
        assert done["applied"] == 1 and sent[-1] == ["3"]
        row = tc.execute("SELECT pending_review, synced_digest FROM estate.sync_records WHERE project_id = %s AND "
                         "record_key = '3'", (pid,)).fetchone()
        assert row is not None and row[0] is None and row[1] == _c("3", 5).digest
        last = tc.execute("SELECT action, rule, outcome FROM estate.sync_actions WHERE project_id = %s AND "
                          "record_key = '3' ORDER BY id DESC LIMIT 1", (pid,)).fetchone()
        assert last == ("to_target", "review", "applied")

        # A side that cannot be read is logged as Blocked for the entity, with the reason.
        blocked = sync.Sides(None, None, None, None, {"read_source": "Blocked: no change column."})
        sync.sync_entity(tc, pid, None, "claim", "source_to_target", "source_wins", blocked, raise_review)
        why = tc.execute("SELECT record_key, outcome, detail->>'why' FROM estate.sync_actions WHERE project_id = %s "
                         "AND entity = 'claim'", (pid,)).fetchall()
        assert why == [("*", "blocked", "Blocked: no change column.")]


@pytest.mark.integration
def test_sync_rules_apply_to_shared_entities_and_show_what_is_blocked(client: Any, admin: H, tenant_factory: Any,
                                                                      user_factory: Any) -> None:
    tenant = tenant_factory()
    tid = tenant["id"]
    pid = client.post(f"/api/v1/tenants/{tid}/projects", headers=admin, json={"name": "Sync rules"}).json()["id"]
    me = client.get("/api/v1/me", headers=admin).json()["id"]
    with session_scope() as s:
        conn = SourceConnection(tenant_id=uuid.UUID(tid), name="legacy", adapter="none@1.0.0", engine="sqlserver",
                                host="localhost", port=1433, database="legacy", username="ro",
                                password_ref="secret://none", created_by=uuid.UUID(me))
        s.add(conn)
        s.flush()
        conn_id = str(conn.id)
        t = s.get(Tenant, uuid.UUID(tid))
        assert t is not None
        s.expunge(t)
    with tenant_connection(t, get_vault()) as tc:
        migrate_tenant_schema(tc)
        tc.execute("INSERT INTO estate.plan_items(project_id, kind, key, body, updated_by) VALUES "
                   "(%s, 'coexistence', 'policy:w1', %s, %s)",
                   (uuid.UUID(pid), json.dumps({"entity": "policy", "wave": "w1", "system_of_record": "source"}),
                    uuid.UUID(me)))
    lead_h, _ = user_factory(("migration_lead", "project", pid))
    owner_h, _ = user_factory(("customer_data_owner", "project", pid))
    rule = {"direction": "both", "conflict_rule": "review"}
    assert client.put(f"/api/v1/projects/{pid}/sync-rules/policy", headers=owner_h, json=rule).status_code == 403
    not_shared = client.put(f"/api/v1/projects/{pid}/sync-rules/claim", headers=lead_h, json=rule)
    assert not_shared.status_code == 422 and "shared entities" in not_shared.text
    bad = client.put(f"/api/v1/projects/{pid}/sync-rules/policy", headers=lead_h,
                     json={"direction": "both", "conflict_rule": "coin_toss"})
    assert bad.status_code == 422
    assert client.put(f"/api/v1/projects/{pid}/sync-rules/policy", headers=lead_h, json=rule).status_code == 200
    settings = client.put(f"/api/v1/projects/{pid}/coexistence-sync", headers=lead_h,
                          json={"source_connection_id": conn_id, "enabled": True, "interval_minutes": 30})
    assert settings.status_code == 200, settings.text
    assert settings.json()["next_run_at"] is not None
    view = client.get(f"/api/v1/projects/{pid}/coexistence-sync", headers=owner_h).json()
    assert view["can_manage"] is False and view["can_run"] is False
    ent = view["entities"][0]
    assert ent["entity"] == "policy" and ent["shared"] and ent["rule"]["conflict_rule"] == "review"
    assert "read-only" in ent["readiness"]["write_source"]
    assert "no target connection" in ent["readiness"]["write_target"]
    assert client.post(f"/api/v1/projects/{pid}/coexistence-sync/run", headers=owner_h).status_code == 403
    log = client.get(f"/api/v1/projects/{pid}/sync-actions", headers=owner_h)
    assert log.status_code == 200 and log.json()["actions"] == []
    assert client.delete(f"/api/v1/projects/{pid}/sync-rules/policy", headers=lead_h).status_code == 204
