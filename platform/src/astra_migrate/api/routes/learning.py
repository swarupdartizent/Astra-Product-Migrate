"""Shared learning and assistants (I16): the sharing contract, shared-memory batches, project skills, the decision
model, ontology proposals and the blueprint assistant. See docs/adr/0015-shared-learning-and-assistants.md."""

from __future__ import annotations

import uuid
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from astra_migrate.api.errors import conflict, invalid, not_found
from astra_migrate.db.control import get_session
from astra_migrate.db.models import MemoryBatch, OntologyProposal, ProjectSkill, SharedPattern, User
from astra_migrate.learning import assistant, decisions, memory, proposals, skills
from astra_migrate.security.principal import CurrentPrincipal, project_for, require_platform, tenant_for
from astra_migrate.security.rbac import P

router = APIRouter(tags=["learning"])
DB = Annotated[Session, Depends(get_session)]


def _name(s: Session, uid: uuid.UUID | None) -> str | None:
    u = s.get(User, uid) if uid else None
    return u.display_name if u else None


# ------------------------------------------------------------------ sharing contract and shared memory (E21.F1.S2)

class AgreementIn(BaseModel):
    allowed: bool
    reference: str = Field(min_length=3, max_length=200, description="Contract or clause reference")
    note: str | None = Field(default=None, max_length=2000)


def _agreement_out(s: Session, a: Any) -> dict[str, Any] | None:
    if a is None:
        return None
    return {"id": a.id, "allowed": a.allowed, "reference": a.reference, "note": a.note,
            "recorded_by": _name(s, a.recorded_by), "recorded_at": a.recorded_at}


@router.get("/tenants/{tenant_id}/sharing-agreement")
def get_agreement(tenant_id: uuid.UUID, principal: CurrentPrincipal, s: DB) -> dict[str, Any]:
    t = tenant_for(s, principal, tenant_id, P.TENANT_READ)
    return {"agreement": _agreement_out(s, memory.agreement(s, t.id))}


@router.post("/tenants/{tenant_id}/sharing-agreement", status_code=201)
def put_agreement(tenant_id: uuid.UUID, body: AgreementIn, principal: CurrentPrincipal, s: DB) -> dict[str, Any]:
    """Record what the customer's contract says about sharing anonymised patterns. Each record is kept; the latest
    one applies."""
    t = tenant_for(s, principal, tenant_id, P.TENANT_POLICY)
    a = memory.record_agreement(s, t, body.allowed, body.reference.strip(), body.note, principal.user,
                                principal.actor)
    return {"agreement": _agreement_out(s, a)}


def _batch_out(s: Session, b: MemoryBatch, *, full: bool = False) -> dict[str, Any]:
    done = memory.checks(s, b)
    out: dict[str, Any] = {
        "id": b.id, "tenant_id": b.tenant_id, "status": b.status, "patterns": len(b.patterns), "sample": b.sample,
        "checked": len(done), "built_by": _name(s, b.built_by), "built_at": b.built_at,
        "decided_by": _name(s, b.decided_by), "decided_at": b.decided_at, "decision_note": b.decision_note}
    if full:
        out["sample_patterns"] = [{"index": i, "pattern": b.patterns[i],
                                   "check": {"clean": done[i].clean, "note": done[i].note,
                                             "checked_by": _name(s, done[i].checked_by)} if i in done else None}
                                  for i in b.sample]
    return out


def _batch(s: Session, principal: Any, batch_id: uuid.UUID) -> MemoryBatch:
    b = s.get(MemoryBatch, batch_id)
    if b is None:
        raise not_found("Batch")
    tenant_for(s, principal, b.tenant_id, P.MEMORY_CURATE)
    return b


@router.get("/tenants/{tenant_id}/memory-batches")
def list_batches(tenant_id: uuid.UUID, principal: CurrentPrincipal, s: DB) -> dict[str, Any]:
    t = tenant_for(s, principal, tenant_id, P.MEMORY_CURATE)
    rows = s.scalars(select(MemoryBatch).where(MemoryBatch.tenant_id == t.id).order_by(MemoryBatch.built_at.desc()))
    return {"agreement": _agreement_out(s, memory.agreement(s, t.id)), "batches": [_batch_out(s, b) for b in rows]}


@router.post("/tenants/{tenant_id}/memory-batches", status_code=201)
def build_batch(tenant_id: uuid.UUID, principal: CurrentPrincipal, s: DB) -> dict[str, Any]:
    """Collect anonymised patterns from the customer's decided review items and pick a sample to check."""
    t = tenant_for(s, principal, tenant_id, P.MEMORY_CURATE)
    try:
        b = memory.build_batch(s, t, principal.user, principal.actor)
    except memory.MemoryError_ as e:
        raise conflict("Cannot build a batch", str(e)) from e
    return _batch_out(s, b, full=True)


@router.get("/memory-batches/{batch_id}")
def get_batch(batch_id: uuid.UUID, principal: CurrentPrincipal, s: DB) -> dict[str, Any]:
    return _batch_out(s, _batch(s, principal, batch_id), full=True)


class SampleCheckIn(BaseModel):
    index: int = Field(ge=0)
    clean: bool
    note: str | None = Field(default=None, max_length=2000)


@router.post("/memory-batches/{batch_id}/checks", status_code=201)
def check_sample(batch_id: uuid.UUID, body: SampleCheckIn, principal: CurrentPrincipal, s: DB) -> dict[str, Any]:
    b = _batch(s, principal, batch_id)
    try:
        memory.check_sample(s, b, body.index, body.clean, body.note, principal.user, principal.actor)
    except memory.MemoryError_ as e:
        raise conflict("Cannot record the check", str(e)) from e
    return _batch_out(s, b, full=True)


class BatchDecisionIn(BaseModel):
    action: Literal["promote", "reject"]
    note: str = Field(min_length=5, max_length=2000)


@router.post("/memory-batches/{batch_id}/decision")
def decide_batch(batch_id: uuid.UUID, body: BatchDecisionIn, principal: CurrentPrincipal, s: DB) -> dict[str, Any]:
    b = _batch(s, principal, batch_id)
    try:
        memory.decide(s, b, body.action == "promote", body.note, principal.user, principal.actor)
    except memory.MemoryError_ as e:
        raise conflict("Cannot decide the batch", str(e)) from e
    return _batch_out(s, b, full=True)


@router.get("/shared-memory")
def shared_memory(principal: CurrentPrincipal, s: DB, subject_type: str | None = None,
                  limit: int = 200) -> dict[str, Any]:
    """Promoted patterns across customers. No tenant appears."""
    require_platform(principal, P.MEMORY_CURATE)
    q = select(SharedPattern).order_by(SharedPattern.created_at.desc()).limit(max(1, min(limit, 1000)))
    if subject_type:
        q = q.where(SharedPattern.subject_type == subject_type)
    return {"patterns": [{"id": p.id, "subject_type": p.subject_type, "pattern_key": p.pattern_key, **p.content,
                          "created_at": p.created_at} for p in s.scalars(q)]}


# ------------------------------------------------------------------ project skills (E21.F2.S1)

def _skill_out(s: Session, k: ProjectSkill) -> dict[str, Any]:
    return {"id": k.id, "origin": k.origin, "agent_name": k.agent_name, "title": k.title, "text": k.text,
            "evidence": k.evidence, "status": k.status, "digest": k.digest, "created_at": k.created_at,
            "decided_by": _name(s, k.decided_by), "decided_at": k.decided_at, "decision_note": k.decision_note}


@router.get("/projects/{project_id}/skills")
def list_skills(project_id: uuid.UUID, principal: CurrentPrincipal, s: DB) -> dict[str, Any]:
    _, p = project_for(s, principal, project_id, None)
    rows = s.scalars(select(ProjectSkill).where(ProjectSkill.project_id == p.id)
                     .order_by(ProjectSkill.created_at.desc()))
    return {"skills": [_skill_out(s, k) for k in rows], "min_repeats": skills.MIN_REPEATS}


@router.post("/projects/{project_id}/skills/draft", status_code=201)
def draft_skills(project_id: uuid.UUID, principal: CurrentPrincipal, s: DB) -> dict[str, Any]:
    """Draft skills from repeated corrections and refused tool requests not drafted before."""
    t, p = project_for(s, principal, project_id, P.SKILL_APPROVE)
    new = skills.draft(s, t.id, p.id, principal.actor)
    return {"drafted": [_skill_out(s, k) for k in new]}


class SkillDecisionIn(BaseModel):
    action: Literal["approve", "reject", "retire"]
    note: str = Field(min_length=5, max_length=2000)
    text: str | None = Field(default=None, max_length=4000, description="Edited advice, when approving")


@router.post("/skills/{skill_id}/decision")
def decide_skill(skill_id: uuid.UUID, body: SkillDecisionIn, principal: CurrentPrincipal, s: DB) -> dict[str, Any]:
    k = s.get(ProjectSkill, skill_id)
    if k is None:
        raise not_found("Skill")
    project_for(s, principal, k.project_id, P.SKILL_APPROVE)
    try:
        skills.decide(s, k, body.action, body.note, body.text, principal.user, principal.actor)
    except skills.SkillError as e:
        raise conflict("Cannot decide the skill", str(e)) from e
    return _skill_out(s, k)


# ------------------------------------------------------------------ decision model (E21.F3.S1)

class DecisionItem(BaseModel):
    key: str = Field(min_length=1, max_length=200, description="Your identifier for the record")
    input: dict[str, Any]


class DecisionsIn(BaseModel):
    question: str = Field(min_length=10, max_length=1000)
    options: list[str] = Field(min_length=2, max_length=20)
    pack: str = Field(min_length=3, max_length=110, description="The pack version the question comes from")
    threshold: float = Field(default=decisions.DEFAULT_THRESHOLD, ge=0.5, le=1.0)
    items: list[DecisionItem] = Field(min_length=1, max_length=decisions.MAX_ITEMS)


@router.post("/projects/{project_id}/decisions")
def decide_items(project_id: uuid.UUID, body: DecisionsIn, principal: CurrentPrincipal, s: DB) -> dict[str, Any]:
    """Answer each record from the cache, the decision model, the reasoning model or, below the confidence
    threshold, a person (a review item is raised; ask again later for the person's answer)."""
    t, p = project_for(s, principal, project_id, P.AGENT_RUN)
    opts = [o.strip() for o in body.options]
    if len(set(opts)) != len(opts) or any(not o for o in opts):
        raise invalid("options", "Options must be distinct and not empty.")
    keys = [i.key for i in body.items]
    if len(set(keys)) != len(keys):
        raise invalid("items", "Each item needs its own key.")
    out = decisions.decide(s, t, p.id, body.question.strip(), opts, body.pack.strip(),
                           [i.model_dump() for i in body.items], body.threshold)
    return {"results": out, "summary": {st: sum(1 for r in out if r["status"] == st) for st in ("answered", "pending")}}


@router.get("/projects/{project_id}/decisions/stats")
def decision_stats(project_id: uuid.UUID, principal: CurrentPrincipal, s: DB) -> dict[str, Any]:
    t, p = project_for(s, principal, project_id, None)
    return decisions.stats(t, p.id)


# ------------------------------------------------------------------ ontology proposals (E06.F3.S1)

class ProposalIn(BaseModel):
    pack: str = Field(min_length=3, max_length=64, description="Domain pack name")
    kind: Literal["new_concept", "new_property", "new_synonym", "change_definition"]
    concept: str | None = Field(default=None, max_length=200)
    label: str = Field(min_length=2, max_length=200)
    definition: str = Field(min_length=20, max_length=4000)
    node_ids: list[str] = Field(min_length=1, max_length=proposals.MAX_EVIDENCE)


@router.post("/projects/{project_id}/ontology-proposals", status_code=201)
def propose(project_id: uuid.UUID, body: ProposalIn, principal: CurrentPrincipal, s: DB) -> dict[str, Any]:
    t, p = project_for(s, principal, project_id, P.SOURCE_MANAGE)
    try:
        prop = proposals.create(s, t, p, body.pack, body.kind, body.concept, body.label, body.definition,
                                body.node_ids, principal.user, principal.actor)
    except proposals.ProposalError as e:
        raise conflict("Cannot propose this change", str(e)) from e
    return proposals.view(prop, curator=False)


@router.get("/projects/{project_id}/ontology-proposals")
def project_proposals(project_id: uuid.UUID, principal: CurrentPrincipal, s: DB) -> dict[str, Any]:
    _, p = project_for(s, principal, project_id, None)
    rows = s.scalars(select(OntologyProposal).where(OntologyProposal.project_id == p.id)
                     .order_by(OntologyProposal.created_at.desc()))
    return {"proposals": [proposals.view(x, curator=False) for x in rows]}


@router.get("/ontology-proposals")
def curator_queue(principal: CurrentPrincipal, s: DB, status: str | None = None) -> dict[str, Any]:
    """Proposals for curators. The customer and project are not shown."""
    require_platform(principal, P.ONTOLOGY_CURATE)
    q = select(OntologyProposal).order_by(OntologyProposal.created_at)
    if status:
        q = q.where(OntologyProposal.status == status)
    return {"proposals": [proposals.view(x, curator=True) for x in s.scalars(q)]}


class ProposalDecisionIn(BaseModel):
    action: Literal["accept", "reject"]
    note: str = Field(min_length=5, max_length=2000)


def _proposal(s: Session, principal: Any, proposal_id: uuid.UUID) -> OntologyProposal:
    require_platform(principal, P.ONTOLOGY_CURATE)
    x = s.get(OntologyProposal, proposal_id)
    if x is None:
        raise not_found("Proposal")
    return x


@router.post("/ontology-proposals/{proposal_id}/decision")
def decide_proposal(proposal_id: uuid.UUID, body: ProposalDecisionIn, principal: CurrentPrincipal,
                    s: DB) -> dict[str, Any]:
    x = _proposal(s, principal, proposal_id)
    try:
        proposals.decide(s, x, body.action == "accept", body.note, principal.user, principal.actor)
    except proposals.ProposalError as e:
        raise conflict("Cannot decide the proposal", str(e)) from e
    return proposals.view(x, curator=True)


class ReleaseIn(BaseModel):
    pack: str = Field(min_length=5, max_length=110, description="The published pack version, name@x.y.z")


@router.post("/ontology-proposals/{proposal_id}/release")
def release_proposal(proposal_id: uuid.UUID, body: ReleaseIn, principal: CurrentPrincipal, s: DB) -> dict[str, Any]:
    x = _proposal(s, principal, proposal_id)
    try:
        proposals.release(s, x, body.pack.strip(), principal.actor)
    except proposals.ProposalError as e:
        raise conflict("Cannot release the proposal", str(e)) from e
    return proposals.view(x, curator=True)


# ------------------------------------------------------------------ blueprint assistant (E03.F1.S3)

class AssistIn(BaseModel):
    answers: dict[str, Any] = Field(default_factory=dict)


@router.post("/projects/{project_id}/blueprint-assistant")
def blueprint_assistant(project_id: uuid.UUID, body: AssistIn, principal: CurrentPrincipal,
                        s: DB) -> dict[str, Any]:
    """Questions answered from the published packs, suggestions with reasons, and a checked draft. Nothing is
    saved."""
    t, p = project_for(s, principal, project_id, P.BLUEPRINT_EDIT)
    return assistant.assist(s, t, p, body.answers)
