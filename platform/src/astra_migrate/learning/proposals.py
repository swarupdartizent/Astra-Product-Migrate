"""Ontology proposals (E06.F3.S1): a project proposes a change to a published domain pack with anonymised evidence
from its knowledge graph; curators accept or reject it without seeing the customer, and accepted proposals are
released only in a new, tested version of the pack."""

from __future__ import annotations

import re
import uuid
from collections import Counter
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from astra_migrate import audit
from astra_migrate.db.models import DiscoveryRun, OntologyProposal, Pack, Project, Tenant, User
from astra_migrate.learning.memory import tenant_names
from astra_migrate.packs import registry
from astra_migrate.packs.schema import PackType
from astra_migrate.tenancy.service import migrate_tenant_schema, tenant_connection
from astra_migrate.vault import get_vault

KINDS = ("new_concept", "new_property", "new_synonym", "change_definition")
MAX_EVIDENCE = 20


class ProposalError(Exception):
    """An expected refusal; the message is shown to people as is."""


def _concepts(pack: Pack) -> set[str]:
    onto = ((pack.manifest.get("content") or {}).get("ontology") or {})
    return {str(c.get("id")) for c in onto.get("concepts", [])}


def evidence(t: Tenant, project_id: uuid.UUID, run_id: uuid.UUID, node_ids: list[str]) -> tuple[list[dict[str, Any]],
                                                                                                  list[str]]:
    """Anonymised evidence for graph nodes: kind, stream, size, column types and usage. Returns the evidence and the
    element names it was built from (to refuse a label or definition that repeats them)."""
    with tenant_connection(t, get_vault()) as tc:
        migrate_tenant_schema(tc)
        rows = tc.execute("SELECT node_id, kind, stream, element, usage, props FROM estate.kg_nodes "
                          "WHERE run_id = %s AND node_id = ANY(%s)", (run_id, node_ids)).fetchall()
        cols = tc.execute("SELECT e.src, n.props FROM estate.kg_edges e JOIN estate.kg_nodes n "
                          "ON n.run_id = e.run_id AND n.node_id = e.dst WHERE e.run_id = %s AND e.kind = 'has_column' "
                          "AND e.src = ANY(%s)", (run_id, node_ids)).fetchall()
    if len(rows) != len(set(node_ids)):
        raise ProposalError("Some of the chosen elements are not in the project's latest discovery.")
    types: dict[str, Counter[str]] = {}
    for src, props in cols:
        types.setdefault(src, Counter())[str((props or {}).get("type") or "unknown").lower()] += 1
    out, names = [], []
    for node_id, kind, stream, element, use, props in rows:
        names.append(element)
        props, use = props or {}, use or {}
        item: dict[str, Any] = {"kind": kind, "stream": stream}
        size = {k: props[k] for k in ("rows", "columns", "values", "distinct") if props.get(k) is not None}
        if size:
            item["size"] = size
        if kind == "column":
            item["column_type"] = str(props.get("type") or "unknown").lower()
            if props.get("null_rate") is not None:
                item["null_rate"] = props["null_rate"]
        if node_id in types:
            item["column_types"] = dict(sorted(types[node_id].items()))
        u = {k: use[k] for k in ("reads", "writes", "executions", "unused") if use.get(k) is not None}
        if u:
            item["usage"] = u
        out.append(item)
    return out, names


def _leaks(text: str, names: list[str]) -> list[str]:
    parts: set[str] = set()
    for n in names:
        if not n:
            continue
        parts.add(n)
        parts.update(p.strip() for p in re.split(r"[./\\:]+", n) if p.strip())  # schema.table.column parts
    return sorted({p for p in parts if len(p) >= 3 and re.search(rf"(?<!\w){re.escape(p)}(?!\w)", text, re.I)})


def create(s: Session, t: Tenant, p: Project, pack_name: str, kind: str, concept: str | None, label: str,
           definition: str, node_ids: list[str], user: User, actor: audit.Actor) -> OntologyProposal:
    if kind not in KINDS:
        raise ProposalError(f"The kind must be one of: {', '.join(KINDS)}.")
    pack = registry.latest_published(s, pack_name)
    if pack is None or pack.type != PackType.DOMAIN.value:
        raise ProposalError("Choose a published domain pack.")
    if kind == "new_concept":
        concept = None
    elif not concept or concept not in _concepts(pack):
        raise ProposalError(f"Choose a concept that {pack.name}@{pack.version} defines.")
    if len(label.strip()) < 2 or len(definition.strip()) < 20:
        raise ProposalError("Give a label and a definition of at least 20 characters.")
    if not 1 <= len(node_ids) <= MAX_EVIDENCE:
        raise ProposalError(f"Choose between 1 and {MAX_EVIDENCE} elements as evidence.")
    run = s.scalar(select(DiscoveryRun).where(DiscoveryRun.project_id == p.id, DiscoveryRun.status == "succeeded")
                   .order_by(DiscoveryRun.created_at.desc()).limit(1))
    if run is None:
        raise ProposalError("The project has no finished discovery to take evidence from.")
    ev, element_names = evidence(t, p.id, run.id, node_ids)
    leaked = _leaks(f"{label}\n{definition}", tenant_names(s, t) + element_names)
    if leaked:
        raise ProposalError("The label or definition names the customer, the project or a legacy element ("
                            + ", ".join(leaked[:5]) + "). Describe the meaning in general terms.")
    prop = OntologyProposal(tenant_id=t.id, project_id=p.id, pack_name=pack.name, base_version=pack.version,
                            kind=kind, concept=concept, label=label.strip(), definition=definition.strip(), evidence=ev,
                            created_by=user.id)
    s.add(prop)
    s.flush()
    audit.record(s, actor, "ontology.proposed", tenant_id=t.id, project_id=p.id, target_type="ontology_proposal",
                 target_id=str(prop.id), details={"pack": f"{pack.name}@{pack.version}", "kind": kind})
    return prop


def view(p: OntologyProposal, *, curator: bool) -> dict[str, Any]:
    """What a person sees. Curators see no tenant, project or proposer."""
    out = {"id": p.id, "pack_name": p.pack_name, "base_version": p.base_version, "kind": p.kind, "concept": p.concept,
           "label": p.label, "definition": p.definition, "evidence": p.evidence, "status": p.status,
           "created_at": p.created_at, "decided_at": p.decided_at, "decision_note": p.decision_note,
           "released_in": p.released_in}
    if not curator:
        out["project_id"] = p.project_id
    return out


def decide(s: Session, p: OntologyProposal, accept: bool, note: str, user: User,
           actor: audit.Actor) -> OntologyProposal:
    if p.status != "open":
        raise ProposalError(f"The proposal is already {p.status}.")
    if len(note.strip()) < 5:
        raise ProposalError("Say why.")
    p.status, p.decided_by, p.decided_at, p.decision_note = ("accepted" if accept else "rejected", user.id,
                                                              datetime.now(UTC), note.strip())
    s.flush()
    audit.record(s, actor, f"ontology.proposal_{p.status}", target_type="ontology_proposal", target_id=str(p.id),
                 details={"pack": p.pack_name})
    return p


def release(s: Session, p: OntologyProposal, ref: str, actor: audit.Actor) -> OntologyProposal:
    if p.status != "accepted":
        raise ProposalError("Only an accepted proposal can be released.")
    try:
        pack = registry.get_by_ref(s, ref)
    except ValueError as e:
        raise ProposalError(str(e)) from e
    if pack is None or pack.status != "published":
        raise ProposalError(f"{ref} is not a published pack.")
    base = registry.get_by_ref(s, f"{p.pack_name}@{p.base_version}")
    if pack.name != p.pack_name or pack.type != PackType.DOMAIN.value or (
            base is not None and pack.version_sort <= base.version_sort):
        raise ProposalError(f"Release it in a newer version of {p.pack_name} than {p.base_version}.")
    p.status, p.released_in = "released", f"{pack.name}@{pack.version}"
    s.flush()
    audit.record(s, actor, "ontology.proposal_released", target_type="ontology_proposal", target_id=str(p.id),
                 details={"pack": p.released_in})
    return p
