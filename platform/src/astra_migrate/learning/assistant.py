"""Blueprint assistant (E03.F1.S3): a few questions answered from the published pack library, a suggested pack
for each answer with the reason it was suggested, and a draft blueprint checked like any other. Nothing is saved:
people review the draft and save it in the editor."""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from astra_migrate.blueprints import service as blueprints
from astra_migrate.db.models import Pack, Project, Tenant
from astra_migrate.packs import registry
from astra_migrate.packs.schema import PackType

PATTERNS = {"cross_product": "Move from one product to a different product",
            "same_family_upgrade": "Upgrade to a newer release of the same product family",
            "consolidation": "Combine several source systems into one target"}


def _latest(s: Session, kind: PackType) -> list[Pack]:
    latest: dict[str, Pack] = {}
    for p in s.scalars(select(Pack).where(Pack.type == kind.value, Pack.status == "published")):
        if p.name not in latest or p.version_sort > latest[p.name].version_sort:
            latest[p.name] = p
    return sorted(latest.values(), key=lambda p: p.name)


def _opt(p: Pack) -> dict[str, Any]:
    m = p.manifest
    return {"value": p.name, "ref": f"{p.name}@{p.version}", "label": m.get("title") or p.name,
            "description": (m.get("description") or "")[:400], "standards": m.get("standards") or []}


def _closure(s: Session, names: list[str], kind: PackType) -> tuple[list[Pack], list[dict[str, Any]], list[str]]:
    """The chosen packs plus every pack they require, latest matching version each."""
    chosen: dict[str, Pack] = {}
    reasons: list[dict[str, Any]] = []
    missing: list[str] = []
    todo: list[tuple[str, str, str | None]] = [(n, ">=0", None) for n in names]
    while todo:
        name, spec, by = todo.pop(0)
        if name in chosen:
            continue
        p = registry.latest_published(s, name, spec)
        if p is None or p.type != kind.value:
            missing.append(f"{name} {spec}" + (f" (required by {by})" if by else ""))
            continue
        chosen[name] = p
        if by:
            reasons.append({"slot": f"{kind.value}_packs", "ref": f"{p.name}@{p.version}",
                            "reason": f"Required by {by}."})
        for r in p.manifest.get("requires") or []:
            dep = registry.latest_published(s, r["name"], r.get("versions", ">=0"))
            if dep is not None and dep.type == kind.value:
                todo.append((r["name"], r.get("versions", ">=0"), f"{p.name}@{p.version}"))
    return list(chosen.values()), reasons, missing


def assist(s: Session, t: Tenant, project: Project, answers: dict[str, Any]) -> dict[str, Any]:
    sources, targets = _latest(s, PackType.SOURCE_ADAPTER), _latest(s, PackType.TARGET_ADAPTER)
    domains, compliance = _latest(s, PackType.DOMAIN), _latest(s, PackType.COMPLIANCE)
    pattern_packs = _latest(s, PackType.PATTERN)
    standards = sorted({st for p in compliance for st in (p.manifest.get("standards") or [])})

    questions = [
        {"key": "source", "question": "Which system are you moving from?", "multiple": False,
         "options": [_opt(p) for p in sources]},
        {"key": "target", "question": "Which system are you moving to?", "multiple": False,
         "options": [_opt(p) for p in targets]},
        {"key": "pattern", "question": "What kind of move is it?", "multiple": False,
         "options": [{"value": k, "label": v} for k, v in PATTERNS.items()]},
        {"key": "domains", "question": "Which business areas does the data cover?", "multiple": True,
         "options": [_opt(p) for p in domains]},
        {"key": "standards", "question": "Which regulations or standards apply to this customer?", "multiple": True,
         "options": [{"value": st, "label": st} for st in standards]},
        {"key": "patterns", "question": "Which delivery patterns should the plan use?", "multiple": True,
         "options": [_opt(p) for p in pattern_packs]},
    ]
    for q in questions:
        q["answer"] = answers.get(str(q["key"]))

    suggestions: list[dict[str, Any]] = []
    problems: list[str] = []

    def one(key: str, packs: list[Pack]) -> Pack | None:
        v = answers.get(key)
        if not v:
            return None
        p = next((x for x in packs if x.name == v), None)
        if p is None:
            problems.append(f"{v} is not a published pack for '{key}'.")
        return p

    src, tgt = one("source", sources), one("target", targets)
    if src:
        suggestions.append({"slot": "source.adapter", "ref": f"{src.name}@{src.version}",
                            "reason": "Latest published version of the source system you chose."})
    if tgt:
        suggestions.append({"slot": "target.adapter", "ref": f"{tgt.name}@{tgt.version}",
                            "reason": "Latest published version of the target system you chose."})
    pattern = answers.get("pattern")
    if pattern and pattern not in PATTERNS:
        problems.append(f"{pattern} is not a known kind of move.")
        pattern = None

    dom, dom_reasons, dom_missing = _closure(s, list(answers.get("domains") or []), PackType.DOMAIN)
    for p in dom:
        if p.name in (answers.get("domains") or []):
            suggestions.append({"slot": "domain_packs", "ref": f"{p.name}@{p.version}",
                                "reason": "Covers a business area you chose."})
    suggestions += dom_reasons
    problems += [f"No published domain pack matches {m}." for m in dom_missing]

    chosen_standards = set(answers.get("standards") or [])
    comp: list[Pack] = []
    for p in compliance:
        covers = sorted(chosen_standards & set(p.manifest.get("standards") or []))
        if covers:
            comp.append(p)
            suggestions.append({"slot": "compliance_packs", "ref": f"{p.name}@{p.version}",
                                "reason": f"Draws on {', '.join(covers)}, which you said applies."})
    for st in sorted(chosen_standards - {x for p in comp for x in (p.manifest.get("standards") or [])}):
        problems.append(f"No published compliance pack draws on {st}; a person must cover it.")

    pat: list[Pack] = []
    for v in answers.get("patterns") or []:
        found = [x for x in pattern_packs if x.name == v]
        if not found:
            problems.append(f"{v} is not a published pattern pack.")
            continue
        pat.append(found[0])
        suggestions.append({"slot": "pattern_packs", "ref": f"{found[0].name}@{found[0].version}",
                            "reason": "A delivery pattern you chose."})

    draft: dict[str, Any] | None = None
    check: dict[str, Any] | None = None
    if src and tgt and pattern:
        name = "".join(c if c.isalnum() else "-" for c in project.name.lower()).strip("-")[:100] or "blueprint"
        draft = {"apiVersion": "astra.blueprints/v1", "name": name if len(name) >= 3 else f"{name}-bp",
                 "description": "Drafted by the blueprint assistant; review every section before saving.",
                 "pattern": pattern,
                 "source": {"adapter": f"{src.name}@{src.version}"},
                 "target": {"adapter": f"{tgt.name}@{tgt.version}"},
                 "domain_packs": [f"{p.name}@{p.version}" for p in dom],
                 "compliance_packs": [f"{p.name}@{p.version}" for p in comp],
                 "pattern_packs": [f"{p.name}@{p.version}" for p in pat]}
        check = blueprints.validate(s, t, project, draft).to_json()
    return {"questions": questions, "suggestions": suggestions, "problems": problems, "draft": draft,
            "draft_yaml": blueprints.to_yaml(draft) if draft else None, "check": check,
            "complete": draft is not None}
