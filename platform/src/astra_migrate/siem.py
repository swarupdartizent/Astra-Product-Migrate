"""Audit log streaming to a tenant's own security monitoring tool (E01.F3.S3).

A tenant's IT security lead registers a stream: Splunk (HTTP Event Collector) or Microsoft Sentinel (Azure Monitor
Logs Ingestion API through a data collection rule). The streamer thread in the API process wakes every
`TICK_SECONDS`, takes each enabled stream under a row lock (so several API replicas never send the same batch), and
sends the tenant's audit events after the stream's cursor in sequence order. The cursor moves only after the tool
accepted the batch, so delivery is at least once and in order; every event carries its `seq` and chain `hash`, so the
tool can drop duplicates and check the chain.

A failed delivery raises a security alert for the tenant at once; an undelivered event older than `MAX_DELAY` raises
a delay alert. Both alerts resolve when the stream catches up. The credential (HEC token, or the Entra application's
client secret) is a tenant connector secret; it is read from the vault at most every `SECRET_TTL`, because every read
is itself an audit event that would otherwise keep the stream busy forever.
"""

from __future__ import annotations

import ipaddress
import json
import logging
import re
import threading
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import httpx
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from astra_migrate import audit
from astra_migrate.connector_secrets import SecretError, read_for_connector
from astra_migrate.db.control import session_scope
from astra_migrate.db.models import AuditEvent, AuditStream, SecurityAlert, Tenant
from astra_migrate.logging import register_secret
from astra_migrate.vault import VaultClient, get_vault

log = logging.getLogger(__name__)

KINDS = ("splunk", "sentinel")
TICK_SECONDS = 30
MAX_DELAY = timedelta(minutes=5)
BATCH = 500
MAX_BODY = 900_000  # bytes; the Logs Ingestion API accepts at most 1 MB per call
TIME_BUDGET = 20.0  # seconds of sending per stream per tick, so one large backlog cannot starve the others
SECRET_TTL = timedelta(minutes=15)
HTTP_TIMEOUT = 30.0
SENTINEL_API_VERSION = "2023-01-01"
DEFAULT_AUTHORITY = "https://login.microsoftonline.com"

_UUID = r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
_SETTINGS: dict[str, dict[str, tuple[bool, str]]] = {
    # name: (required, pattern)
    "splunk": {"index": (False, r"[A-Za-z0-9_\-]{1,80}"), "source": (False, r"[\w:./\-]{1,100}"),
               "sourcetype": (False, r"[\w:./\-]{1,100}")},
    "sentinel": {"dcr_immutable_id": (True, r"dcr-[0-9a-f]{32}"), "stream_name": (True, r"Custom-[A-Za-z0-9_]{1,90}"),
                 "entra_tenant_id": (True, _UUID), "client_id": (True, _UUID),
                 "authority": (False, r"https://[A-Za-z0-9.\-]+")},
}


class StreamError(Exception):
    """A refused stream configuration or a failed delivery; the message is shown to people as is."""


@dataclass
class Delivery:
    sent: int
    batches: int
    caught_up: bool
    error: str | None


# ------------------------------------------------------------------ configuration

def check_config(kind: str, endpoint: str, settings: dict[str, Any], *, allow_insecure: bool = False
                 ) -> tuple[str, dict[str, str]]:
    """Validate a stream's endpoint and settings. Returns the normalised endpoint and settings. Endpoints must be
    HTTPS; plain HTTP is accepted only for a loopback address when `allow_insecure` is set (local test stacks)."""
    if kind not in KINDS:
        raise StreamError(f"The kind must be one of: {', '.join(KINDS)}.")
    parts = urlsplit(endpoint.strip())
    if not parts.hostname or parts.username or parts.password or parts.query or parts.fragment:
        raise StreamError("Give the endpoint as a plain URL, without credentials, query or fragment.")
    if parts.scheme != "https" and not (parts.scheme == "http" and allow_insecure and _loopback(parts.hostname)):
        raise StreamError("The endpoint must use HTTPS.")
    path = parts.path.rstrip("/")
    if kind == "splunk" and not path.endswith("/services/collector/event"):
        if path not in ("", "/services/collector"):
            raise StreamError("Give the Splunk HTTP Event Collector address, e.g. https://host:8088.")
        path = "/services/collector/event"
    if kind == "sentinel" and path:
        raise StreamError("Give the data collection endpoint's logs ingestion address only, with no path.")
    out: dict[str, str] = {}
    spec = _SETTINGS[kind]
    unknown = sorted(set(settings) - set(spec))
    if unknown:
        raise StreamError(f"Unknown settings for {kind}: {', '.join(unknown)}.")
    for name, (required, pattern) in spec.items():
        v = settings.get(name)
        if v is None or v == "":
            if required:
                raise StreamError(f"{kind} needs the setting {name}.")
            continue
        if not isinstance(v, str) or not re.fullmatch(pattern, v.strip()):
            raise StreamError(f"The setting {name} is not valid.")
        out[name] = v.strip()
    return urlunsplit((parts.scheme, parts.netloc.lower(), path, "", "")), out


def _loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


# ------------------------------------------------------------------ payloads

def splunk_body(events: list[dict[str, Any]], settings: dict[str, str]) -> bytes:
    lines = []
    for e in events:
        item: dict[str, Any] = {"time": datetime.fromisoformat(e["occurred_at"]).timestamp(), "host": "astra-migrate",
                                "source": settings.get("source", "astra-migrate:audit"),
                                "sourcetype": settings.get("sourcetype", "astra:audit"), "event": e}
        if settings.get("index"):
            item["index"] = settings["index"]
        lines.append(json.dumps(item, separators=(",", ":"), default=str))
    return "\n".join(lines).encode()


def sentinel_rows(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """One row per event, in the column layout the data collection rule's stream declares (docs/siem.md)."""
    return [{"TimeGenerated": e["occurred_at"], "Seq": e["seq"], "ActorType": e["actor_type"],
             "ActorId": e["actor_id"], "ActorName": e["actor_name"], "Action": e["action"], "Outcome": e["outcome"],
             "TenantId": e["tenant_id"], "ProjectId": e["project_id"], "TargetType": e["target_type"],
             "TargetId": e["target_id"], "Details": e["details"], "TraceId": e["trace_id"], "PrevHash": e["prev_hash"],
             "Hash": e["hash"]} for e in events]


def _chunks(rows: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    """Split rows so each JSON array stays under MAX_BODY bytes."""
    out: list[list[dict[str, Any]]] = []
    cur: list[dict[str, Any]] = []
    size = 2
    for r in rows:
        n = len(json.dumps(r, separators=(",", ":"), default=str).encode()) + 1
        if cur and size + n > MAX_BODY:
            out.append(cur)
            cur, size = [], 2
        cur.append(r)
        size += n
    if cur:
        out.append(cur)
    return out


# ------------------------------------------------------------------ sending

_secrets: dict[uuid.UUID, tuple[str, str, datetime]] = {}  # stream id -> (secret ref, value, read at)
_tokens: dict[uuid.UUID, tuple[str, float]] = {}  # stream id -> (access token, expires at, monotonic)
_lock = threading.Lock()


def _secret(vault: VaultClient, t: Tenant, st: AuditStream, now: datetime) -> str:
    with _lock:
        hit = _secrets.get(st.id)
    if hit and hit[0] == st.secret_ref and now - hit[2] < SECRET_TTL:
        return hit[1]
    # The read is audited, and every audit insert takes the audit log's transaction lock until commit. Reading in its
    # own short transaction keeps that lock from being held while batches are sent.
    with session_scope() as s2:
        t2 = s2.get(Tenant, t.id)
        if t2 is None:
            raise StreamError("The tenant no longer exists.")
        value = read_for_connector(s2, vault, t2, st.secret_ref, f"audit-stream:{st.name}")
    register_secret(value)
    with _lock:
        _secrets[st.id] = (st.secret_ref, value, now)
    return value


def forget(stream_id: uuid.UUID) -> None:
    """Drop cached credentials, e.g. after the stream's secret reference or settings change."""
    with _lock:
        _secrets.pop(stream_id, None)
        _tokens.pop(stream_id, None)


def _sentinel_token(http: httpx.Client, st: AuditStream, secret: str) -> str:
    with _lock:
        hit = _tokens.get(st.id)
    if hit and hit[1] - 60 > time.monotonic():
        return hit[0]
    authority = st.settings.get("authority") or DEFAULT_AUTHORITY
    r = http.post(f"{authority}/{st.settings['entra_tenant_id']}/oauth2/v2.0/token",
                  data={"grant_type": "client_credentials", "client_id": st.settings["client_id"],
                        "client_secret": secret, "scope": "https://monitor.azure.com/.default"})
    if r.status_code != 200:
        raise StreamError(f"Microsoft Entra ID refused the token request (HTTP {r.status_code}): {_reason(r)}")
    body = r.json()
    token = str(body.get("access_token") or "")
    if not token:
        raise StreamError("Microsoft Entra ID returned no access token.")
    register_secret(token)
    with _lock:
        _tokens[st.id] = (token, time.monotonic() + float(body.get("expires_in") or 300))
    return token


def _reason(r: httpx.Response) -> str:
    text = r.text.strip().replace("\n", " ")
    return text[:300] or r.reason_phrase


def send(http: httpx.Client, st: AuditStream, secret: str, events: list[dict[str, Any]]) -> None:
    """Send one batch; raises StreamError unless the tool accepted all of it."""
    try:
        if st.kind == "splunk":
            r = http.post(st.endpoint, content=splunk_body(events, st.settings),
                          headers={"Authorization": f"Splunk {secret}", "Content-Type": "application/json"})
            if r.status_code != 200:
                raise StreamError(f"Splunk refused the batch (HTTP {r.status_code}): {_reason(r)}")
            return
        token = _sentinel_token(http, st, secret)
        url = (f"{st.endpoint}/dataCollectionRules/{st.settings['dcr_immutable_id']}/streams/"
               f"{st.settings['stream_name']}?api-version={SENTINEL_API_VERSION}")
        for chunk in _chunks(sentinel_rows(events)):
            r = http.post(url, content=json.dumps(chunk, separators=(",", ":"), default=str).encode(),
                          headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
            if r.status_code == 401:
                with _lock:
                    _tokens.pop(st.id, None)
            if r.status_code not in (200, 204):
                raise StreamError(f"Microsoft Sentinel refused the batch (HTTP {r.status_code}): {_reason(r)}")
    except httpx.HTTPError as e:
        raise StreamError(f"The tool could not be reached: {type(e).__name__}: {e}") from e


# ------------------------------------------------------------------ delivery

def pending(s: Session, st: AuditStream, limit: int) -> list[AuditEvent]:
    return list(s.scalars(select(AuditEvent).where(AuditEvent.tenant_id == st.tenant_id,
                                                   AuditEvent.seq > st.cursor_seq)
                          .order_by(AuditEvent.seq.asc()).limit(limit)))


def lag(s: Session, st: AuditStream, now: datetime | None = None) -> dict[str, Any]:
    """How far behind the stream is: undelivered events and the age of the oldest one."""
    n, oldest = s.execute(select(func.count(), func.min(AuditEvent.occurred_at))
                          .where(AuditEvent.tenant_id == st.tenant_id, AuditEvent.seq > st.cursor_seq)).one()
    age = ((now or datetime.now(UTC)) - oldest).total_seconds() if oldest else 0.0
    return {"undelivered": int(n), "oldest_undelivered_at": oldest, "delay_seconds": round(max(age, 0.0), 1)}


def head_seq(s: Session) -> int:
    return int(s.scalar(select(func.coalesce(func.max(AuditEvent.seq), 0))) or 0)


def deliver(s: Session, st: AuditStream, *, vault: VaultClient | None = None, http: httpx.Client | None = None,
            now: datetime | None = None, budget: float = TIME_BUDGET) -> Delivery:
    """Send what the stream has not delivered yet, batch by batch, until it has caught up or the time budget is
    spent. Updates the cursor, the counters and the stream's alerts. The caller holds the stream's row lock."""
    now = now or datetime.now(UTC)
    t = s.get(Tenant, st.tenant_id)
    if t is None:
        raise StreamError("The tenant no longer exists.")
    sent = batches = 0
    error: str | None = None
    caught_up = False
    own = http is None
    client = http or httpx.Client(timeout=HTTP_TIMEOUT, follow_redirects=False)
    started = time.monotonic()
    st.last_attempt_at = now
    secret: str | None = None
    try:
        while True:
            events = pending(s, st, BATCH)
            if not events:
                caught_up = True
                break
            # read only when there is something to send: an idle stream causes no secret reads (and no audit events)
            secret = secret or _secret(vault or get_vault(), t, st, now)
            send(client, st, secret, [audit.to_dict(e) for e in events])
            st.cursor_seq = events[-1].seq
            st.delivered_total += len(events)
            sent += len(events)
            batches += 1
            s.flush()
            if time.monotonic() - started > budget:
                break
    except (StreamError, SecretError) as e:
        error = str(e)
    finally:
        if own:
            client.close()
    if error is None:
        recovered = st.consecutive_failures > 0
        st.last_success_at, st.last_error, st.consecutive_failures = now, None, 0
        if _resolve(s, st, "export_failed", now) or recovered:
            audit.record(s, audit.Actor.system("audit-stream"), "audit_stream.recovered", tenant_id=st.tenant_id,
                         target_type="audit_stream", target_id=str(st.id), details={"name": st.name})
    else:
        st.last_error, st.consecutive_failures = error[:2000], st.consecutive_failures + 1
        if _raise(s, st, "export_failed", f"The audit stream {st.name} could not deliver to {st.kind}: {error}",
                  {"error": error[:2000], "cursor_seq": st.cursor_seq}):
            audit.record(s, audit.Actor.system("audit-stream"), "audit_stream.failed", outcome="failure",
                         tenant_id=st.tenant_id, target_type="audit_stream", target_id=str(st.id),
                         details={"name": st.name, "error": error[:500]})
    behind = lag(s, st, now)
    if behind["undelivered"] and behind["delay_seconds"] > MAX_DELAY.total_seconds():
        _raise(s, st, "export_delayed", f"The audit stream {st.name} is {int(behind['delay_seconds'] // 60)} "
               f"minute(s) behind ({behind['undelivered']} event(s) waiting).",
               {"undelivered": behind["undelivered"], "delay_seconds": behind["delay_seconds"]})
    else:
        _resolve(s, st, "export_delayed", now)
    s.flush()
    return Delivery(sent, batches, caught_up, error)


def _raise(s: Session, st: AuditStream, kind: str, message: str, detail: dict[str, Any]) -> bool:
    """Raise an alert unless one is unresolved for this stream and kind; True when a new alert was raised."""
    open_ = s.scalars(select(SecurityAlert).where(SecurityAlert.source_id == st.id, SecurityAlert.kind == kind,
                                                  SecurityAlert.status != "resolved")).first()
    if open_ is not None:
        open_.message, open_.detail = message, detail
        return False
    s.add(SecurityAlert(tenant_id=st.tenant_id, source="audit_stream", source_id=st.id, kind=kind, message=message,
                        detail=detail, status="open"))
    s.flush()
    return True


def _resolve(s: Session, st: AuditStream, kind: str, now: datetime) -> bool:
    n = 0
    for a in s.scalars(select(SecurityAlert).where(SecurityAlert.source_id == st.id, SecurityAlert.kind == kind,
                                                   SecurityAlert.status != "resolved")):
        a.status, a.resolved_at = "resolved", now
        n += 1
    return n > 0


def tick(*, http: httpx.Client | None = None) -> int:
    """Deliver every enabled stream once. Each stream is delivered in its own transaction under a row lock; a
    stream another replica is delivering is skipped. Returns how many events were sent."""
    with session_scope() as s:
        ids = list(s.scalars(select(AuditStream.id).where(AuditStream.enabled.is_(True))))
    total = 0
    for sid in ids:
        try:
            with session_scope() as s:
                st = s.scalars(select(AuditStream).where(AuditStream.id == sid, AuditStream.enabled.is_(True))
                               .with_for_update(skip_locked=True)).first()
                if st is None:
                    continue
                total += deliver(s, st, http=http).sent
        except Exception:  # one stream's problem must not stop the others; the error is logged
            log.exception("audit stream %s delivery failed", sid)
    return total


class Streamer(threading.Thread):
    def __init__(self) -> None:
        super().__init__(name="astra-audit-streamer", daemon=True)
        self.stopping = threading.Event()

    def run(self) -> None:
        while not self.stopping.is_set():
            try:
                tick()
            except Exception:
                log.exception("audit streaming tick failed")
            self.stopping.wait(TICK_SECONDS)

    def stop(self) -> None:
        self.stopping.set()
