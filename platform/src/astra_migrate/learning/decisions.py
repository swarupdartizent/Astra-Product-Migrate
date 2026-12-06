"""The decision model (E21.F3.S1): high-volume, fixed-option questions answered by a fast model, cached by input,
question and pack version. Answers below the confidence threshold go to the reasoning model, then to a person."""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.orm import Session

from astra_migrate.agents.guardrails import DATA_POLICY, wrap_untrusted
from astra_migrate.db.models import ReviewItem, Tenant
from astra_migrate.gateway import service as gateway
from astra_migrate.gateway.types import Message, ModelRequest, TextPart
from astra_migrate.review import service as review
from astra_migrate.tenancy.service import migrate_tenant_schema, tenant_connection
from astra_migrate.vault import get_vault

TIERS = ("decision", "reasoning")
DEFAULT_THRESHOLD = 0.8
MAX_ITEMS = 100
MAX_INPUT_CHARS = 4000
Complete = Callable[[str, ModelRequest, gateway.CallContext], gateway.CallResult]

SYSTEM = (f"{DATA_POLICY}\n\nYou answer one question with a fixed set of options about one record. Reply with JSON "
          'only, in the form {"option": "<one of the options, exactly>", "confidence": <0 to 1>}. Give a low '
          "confidence when the record does not clearly decide the answer.")


def canonical(v: Any) -> str:
    return json.dumps(v, sort_keys=True, separators=(",", ":"), default=str)


def cache_key(question: str, options: list[str], pack_ref: str, value: Any) -> str:
    return hashlib.sha256(canonical({"q": question.strip(), "o": options, "p": pack_ref, "i": value}).encode()
                          ).hexdigest()


def parse(text: str, options: list[str]) -> tuple[str, float] | None:
    m = re.search(r"\{.*\}", text, re.DOTALL)
    if not m:
        return None
    try:
        obj = json.loads(m.group(0))
        opt, conf = str(obj["option"]), float(obj["confidence"])
    except (ValueError, KeyError, TypeError):
        return None
    return (opt, max(0.0, min(1.0, conf))) if opt in options else None


def ask_models(question: str, options: list[str], value: Any, threshold: float, ctx: gateway.CallContext,
               complete: Complete) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    """Try each model tier. Returns the accepted answer (or None) and every attempt."""
    body = (f"Question: {question}\nOptions: {json.dumps(options)}\n\n"
            + wrap_untrusted(canonical(value)[:MAX_INPUT_CHARS], "record"))
    attempts: list[dict[str, Any]] = []
    for alias in TIERS:
        req = ModelRequest(system=SYSTEM, messages=[Message("user", [TextPart(body)])], max_tokens=200, effort="low")
        try:
            res = complete(alias, req, ctx)
        except gateway.GatewayError as e:
            attempts.append({"tier": alias, "outcome": "unavailable", "detail": str(e)})
            continue
        got = parse(res.response.text, options)
        if got is None:
            attempts.append({"tier": alias, "outcome": "unusable", "model": res.served_model})
            continue
        opt, conf = got
        attempts.append({"tier": alias, "outcome": "answered", "option": opt, "confidence": conf,
                         "model": res.served_model})
        if conf >= threshold:
            return {"answer": opt, "confidence": conf, "source": alias, "model": res.served_model}, attempts
    return None, attempts


def _row(r: Any) -> dict[str, Any]:
    return {"status": r[0], "answer": r[1], "confidence": float(r[2]) if r[2] is not None else None,
            "source": r[3], "model": r[4], "review_item_id": r[5], "attempts": r[6]}


def decide(s: Session, t: Tenant, project_id: uuid.UUID, question: str, options: list[str], pack_ref: str,
           items: list[dict[str, Any]], threshold: float = DEFAULT_THRESHOLD,
           complete: Complete = gateway.complete) -> list[dict[str, Any]]:
    """Answer each item: from the cache, from a model, or by raising a review item for a person."""
    ctx = gateway.CallContext(tenant_id=t.id, project_id=project_id, region_code=t.region_code, stage="decision")
    out: list[dict[str, Any]] = []
    with tenant_connection(t, get_vault()) as tc:
        migrate_tenant_schema(tc)
        for it in items:
            key = cache_key(question, options, pack_ref, it["input"])
            row = tc.execute("SELECT status, answer, confidence, source, model, review_item_id, attempts "
                             "FROM estate.decision_cache WHERE key = %s", (key,)).fetchone()
            if row is not None:
                cached = _row(row)
                if cached["status"] == "pending" and cached["review_item_id"]:
                    ri = s.get(ReviewItem, cached["review_item_id"])
                    if ri is not None and ri.status == "resolved" and ri.resolution in options:
                        with tc.transaction():
                            tc.execute("UPDATE estate.decision_cache SET status = 'answered', answer = %s, "
                                       "source = 'person', confidence = 1, answered_at = now() WHERE key = %s",
                                       (ri.resolution, key))
                        cached.update(status="answered", answer=ri.resolution, source="person", confidence=1.0)
                out.append({"key": it["key"], "cache_key": key, "cached": True, **cached})
                continue
            answer, attempts = ask_models(question, options, it["input"], threshold, ctx, complete)
            if answer is not None:
                with tc.transaction():
                    tc.execute("INSERT INTO estate.decision_cache(key, project_id, question, pack_ref, input_digest, "
                               "status, answer, confidence, source, model, attempts, answered_at) VALUES "
                               "(%s,%s,%s,%s,%s,'answered',%s,%s,%s,%s,%s,now())",
                               (key, project_id, question, pack_ref, key, answer["answer"], answer["confidence"],
                                answer["source"], answer["model"], json.dumps(attempts)))
                out.append({"key": it["key"], "cache_key": key, "cached": False, "status": "answered",
                            "review_item_id": None, "attempts": attempts, **answer})
                continue
            ri = review.new_item(
                s, tenant_id=t.id, project_id=project_id, kind="decision", title=f"Decide: {question}"[:300],
                question=f"{question}\n\nRecord: {canonical(it['input'])[:MAX_INPUT_CHARS]}", options=options,
                owner_role="data_sme", subject_type="decision", stream="data",
                requested_by={"type": "system", "id": "system:decision-model", "name": "Decision model"},
                context={"decision_key": key, "pack": pack_ref, "attempts": attempts,
                         "suggested": next((a["option"] for a in reversed(attempts) if a.get("option")), None)},
                confidence=next((a["confidence"] for a in reversed(attempts) if "confidence" in a), None),
                pattern=review.pattern_key("decision", question, pack_ref))
            s.flush()
            with tc.transaction():
                tc.execute("INSERT INTO estate.decision_cache(key, project_id, question, pack_ref, input_digest, "
                           "status, review_item_id, attempts) VALUES (%s,%s,%s,%s,%s,'pending',%s,%s)",
                           (key, project_id, question, pack_ref, key, ri.id, json.dumps(attempts)))
            out.append({"key": it["key"], "cache_key": key, "cached": False, "status": "pending", "answer": None,
                        "confidence": None, "source": None, "model": None, "review_item_id": ri.id,
                        "attempts": attempts})
    return out


def stats(t: Tenant, project_id: uuid.UUID) -> dict[str, Any]:
    with tenant_connection(t, get_vault()) as tc:
        migrate_tenant_schema(tc)
        rows = tc.execute("SELECT status, coalesce(source, 'person'), count(*) FROM estate.decision_cache "
                          "WHERE project_id = %s GROUP BY 1, 2", (project_id,)).fetchall()
    by: dict[str, int] = {}
    pending = 0
    for status, source, n in rows:
        if status == "pending":
            pending += int(n)
        else:
            by[str(source)] = by.get(str(source), 0) + int(n)
    return {"answered": by, "pending": pending, "at": datetime.now(UTC).isoformat()}
