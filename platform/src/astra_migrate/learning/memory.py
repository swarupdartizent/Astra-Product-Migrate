"""Shared memory (E21.F1.S2): anonymised patterns from decided review items, shared only when the tenant's contract
allows it and only after a person checks a sample of each batch."""

from __future__ import annotations

import math
import random
import re
import uuid
from collections import defaultdict
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from astra_migrate import audit
from astra_migrate.db.models import (
    MemoryBatch,
    MemorySampleCheck,
    Project,
    ReviewItem,
    SharedPattern,
    SharingAgreement,
    SourceConnection,
    Tenant,
    User,
)

MIN_SAMPLE = 5
MAX_PATTERNS = 2000

_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)+")
_QUOTED = re.compile(r"'[^']*'|\"[^\"]*\"|\[[^\]]*\]|`[^`]*`")
_NUMBER = re.compile(r"\d+")
_IDENT = re.compile(r"\b(?:[A-Za-z]+[_.][\w.]*|[a-z]+[A-Z]\w*|[A-Z]{2,}[a-z]*\w*)\b")


class MemoryError_(Exception):
    """An expected refusal; the message is shown to people as is."""


def scrub(text: str, names: list[str]) -> str:
    """Remove what could identify a customer: e-mail addresses, quoted values, numbers, identifier-like words
    (with underscores or dots, camelCase, ALL CAPS) and any of the given names."""
    out = _EMAIL.sub("<email>", text)
    for n in sorted((n for n in names if n and len(n) >= 3), key=len, reverse=True):
        out = re.sub(re.escape(n), "<name>", out, flags=re.IGNORECASE)
    out = _QUOTED.sub("<value>", out)
    out = _IDENT.sub("<identifier>", out)
    out = _NUMBER.sub("<n>", out)
    return re.sub(r"\s+", " ", out).strip()


def tenant_names(s: Session, t: Tenant) -> list[str]:
    names = [t.name, getattr(t, "slug", "") or ""]
    names += [p.name for p in s.scalars(select(Project).where(Project.tenant_id == t.id))]
    for c in s.scalars(select(SourceConnection).where(SourceConnection.tenant_id == t.id)):
        names += [c.name, c.database, c.host, c.username]
    return [n for n in names if n]


def agreement(s: Session, tenant_id: uuid.UUID) -> SharingAgreement | None:
    return s.scalar(select(SharingAgreement).where(SharingAgreement.tenant_id == tenant_id)
                    .order_by(SharingAgreement.recorded_at.desc(), SharingAgreement.id.desc()).limit(1))


def record_agreement(s: Session, t: Tenant, allowed: bool, reference: str, note: str | None, user: User,
                     actor: audit.Actor) -> SharingAgreement:
    a = SharingAgreement(tenant_id=t.id, allowed=allowed, reference=reference, note=note, recorded_by=user.id)
    s.add(a)
    s.flush()
    audit.record(s, actor, "memory.sharing_recorded", tenant_id=t.id, target_type="sharing_agreement",
                 target_id=str(a.id), details={"allowed": allowed, "reference": reference})
    return a


def patterns_of(s: Session, t: Tenant) -> list[dict[str, Any]]:
    """One anonymised pattern per (subject type, evidence pattern, chosen option) over decided items."""
    names = tenant_names(s, t)
    groups: dict[tuple[str, str, str], dict[str, Any]] = defaultdict(lambda: {"decisions": 0, "options": set()})
    for r in s.scalars(select(ReviewItem).where(ReviewItem.tenant_id == t.id, ReviewItem.status == "resolved",
                                                ReviewItem.pattern_key.is_not(None),
                                                ReviewItem.resolution.is_not(None))):
        key = (r.subject_type, str(r.pattern_key), str(r.resolution))
        g = groups[key]
        g["decisions"] += 1
        g["options"] |= set(r.options or [])
        g["kind"] = r.kind
    out = []
    for (subject, pattern, chosen), g in sorted(groups.items()):
        out.append({"subject_type": subject, "pattern_key": pattern, "kind": g["kind"],
                    "chosen": scrub(chosen, names), "options": sorted({scrub(o, names) for o in g["options"]}),
                    "decisions": g["decisions"]})
    return out[:MAX_PATTERNS]


def sample_indexes(batch_id: uuid.UUID, n: int) -> list[int]:
    k = min(n, max(MIN_SAMPLE, math.ceil(math.sqrt(n))))
    return sorted(random.Random(batch_id.int).sample(range(n), k))  # noqa: S311 - reproducible sample, not security


def build_batch(s: Session, t: Tenant, user: User, actor: audit.Actor) -> MemoryBatch:
    a = agreement(s, t.id)
    if a is None or not a.allowed:
        raise MemoryError_("Sharing is off for this customer: no contract record allows it.")
    pats = patterns_of(s, t)
    if not pats:
        raise MemoryError_("The customer has no decided review items with an evidence pattern to share.")
    bid = uuid.uuid4()
    b = MemoryBatch(id=bid, tenant_id=t.id, agreement_id=a.id, patterns=pats,
                    sample=sample_indexes(bid, len(pats)), built_by=user.id)
    s.add(b)
    s.flush()
    audit.record(s, actor, "memory.batch_built", tenant_id=t.id, target_type="memory_batch", target_id=str(b.id),
                 details={"patterns": len(pats), "sample": len(b.sample)})
    return b


def checks(s: Session, b: MemoryBatch) -> dict[int, MemorySampleCheck]:
    return {c.pattern_index: c for c in s.scalars(select(MemorySampleCheck).where(MemorySampleCheck.batch_id == b.id))}


def check_sample(s: Session, b: MemoryBatch, index: int, clean: bool, note: str | None, user: User,
                 actor: audit.Actor) -> MemorySampleCheck:
    if b.status != "sampling":
        raise MemoryError_(f"The batch is {b.status}.")
    if index not in b.sample:
        raise MemoryError_("Only sampled patterns are checked.")
    if index in checks(s, b):
        raise MemoryError_("This pattern is already checked.")
    if not clean and not (note and len(note.strip()) >= 5):
        raise MemoryError_("Say what is wrong with the pattern.")
    c = MemorySampleCheck(batch_id=b.id, pattern_index=index, clean=clean, note=note, checked_by=user.id)
    s.add(c)
    s.flush()
    audit.record(s, actor, "memory.sample_checked", tenant_id=b.tenant_id, target_type="memory_batch",
                 target_id=str(b.id), details={"index": index, "clean": clean})
    return c


def decide(s: Session, b: MemoryBatch, promote: bool, note: str, user: User, actor: audit.Actor) -> MemoryBatch:
    if b.status != "sampling":
        raise MemoryError_(f"The batch is already {b.status}.")
    done = checks(s, b)
    if promote:
        a = agreement(s, b.tenant_id)
        if a is None or not a.allowed:
            raise MemoryError_("The customer contract no longer allows sharing.")
        missing = [i for i in b.sample if i not in done]
        if missing:
            raise MemoryError_(f"{len(missing)} sampled pattern(s) are not checked yet.")
        if any(not done[i].clean for i in b.sample):
            raise MemoryError_("A sampled pattern was not clean; reject the batch.")
    b.status, b.decided_by, b.decided_at, b.decision_note = ("promoted" if promote else "rejected", user.id,
                                                              datetime.now(UTC), note)
    s.flush()
    if promote:
        for p in b.patterns:
            s.add(SharedPattern(batch_id=b.id, subject_type=p["subject_type"], pattern_key=p["pattern_key"],
                                content={k: p[k] for k in ("kind", "chosen", "options", "decisions")}))
        s.flush()
    audit.record(s, actor, "memory.batch_promoted" if promote else "memory.batch_rejected", tenant_id=b.tenant_id,
                 target_type="memory_batch", target_id=str(b.id), details={"patterns": len(b.patterns), "note": note})
    return b
