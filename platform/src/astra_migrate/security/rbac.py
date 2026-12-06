"""Roles, permissions and scope resolution (E01.F2.S2).

A role is granted at a scope: platform, programme, partner, tenant or project. A grant applies to
everything inside its scope: a programme grant covers all tenants in the programme, a partner grant
covers only the tenants assigned to that partner. Partners never see each other's tenants (IB-04).

Later increments add permissions to this table; the scope model does not change.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from enum import StrEnum


class P(StrEnum):
    """Permissions. Values are stable API strings used by the web app for navigation."""

    TENANT_READ = "tenant:read"
    TENANT_CREATE = "tenant:create"
    TENANT_DELETE = "tenant:delete"
    TENANT_POLICY = "tenant:update_policy"
    TENANT_REGION_MIGRATE = "tenant:region_migrate"
    ACCESS_READ = "access:read"
    ACCESS_MANAGE = "access:manage"
    SECRETS_READ = "secrets:read"
    SECRETS_MANAGE = "secrets:manage"
    AUDIT_READ = "audit:read"
    AUDIT_EXPORT = "audit:export"
    AUDIT_VERIFY = "audit:verify"
    OBSERVABILITY_READ = "observability:read"
    PROGRAMME_MANAGE = "programme:manage"
    PACK_PUBLISH = "pack:publish"
    PACK_REVIEW = "pack:review"
    PROJECT_CREATE = "project:create"
    BLUEPRINT_EDIT = "blueprint:edit"
    BLUEPRINT_APPROVE = "blueprint:approve"
    DECIDE_CONFLICT = "decision:conflict"
    APPROVE_LOOSENING = "decision:loosening"
    TEMPLATE_MANAGE = "template:manage"
    MODEL_MANAGE = "model:manage"
    AGENT_MANAGE = "agent:manage"
    AGENT_RUN = "agent:run"
    AGENT_PIN = "agent:pin"
    REVIEW_RESOLVE = "review:resolve"
    STAGE_MANAGE = "stage:manage"
    SOURCE_MANAGE = "source:manage"
    TRAP_CURATE = "trap:curate"
    BASELINE_MANAGE = "baseline:manage"
    TARGET_LOAD = "target:load"
    GOLDEN_RUN = "golden:run"
    PRESALES = "presales:estimate"
    PLAN_APPROVE = "plan:approve"
    WORKER_DESIGN = "worker:design"
    WORKER_APPROVE = "worker:approve"
    WORKER_TEST = "worker:test"
    WORKER_OPERATE = "worker:operate"
    SKILL_APPROVE = "skill:approve"
    ONTOLOGY_CURATE = "ontology:curate"
    MEMORY_CURATE = "memory:curate"


@dataclass(frozen=True)
class RoleDef:
    key: str
    label: str
    description: str
    permissions: frozenset[P]
    allowed_scopes: frozenset[str] = field(default_factory=lambda: frozenset(
        {"platform", "programme", "partner", "tenant", "project"}))


ALL_SCOPES = frozenset({"platform", "programme", "partner", "tenant", "project"})


def _r(key: str, label: str, desc: str, perms: set[P], scopes: set[str] | None = None) -> RoleDef:
    return RoleDef(key, label, desc, frozenset(perms), frozenset(scopes) if scopes else ALL_SCOPES)


ROLES: dict[str, RoleDef] = {r.key: r for r in [
    _r("platform_admin", "Platform administrator", "Runs the platform: tenants, access, secrets and audit.",
       set(P), {"platform"}),
    _r("platform_engineer", "Platform engineer", "Builds and operates the platform; reads traces and cost.",
       {P.TENANT_READ, P.OBSERVABILITY_READ, P.AUDIT_READ, P.MODEL_MANAGE, P.AGENT_MANAGE}, {"platform"}),
    _r("pack_developer", "Pack developer", "Builds adapters and packs.",
       {P.TENANT_READ, P.PACK_PUBLISH, P.TRAP_CURATE, P.BASELINE_MANAGE, P.GOLDEN_RUN}, {"platform"}),
    _r("ontology_curator", "Ontology and pack curator", "Maintains the ontology, domain packs and shared skills.",
       {P.TENANT_READ, P.PACK_PUBLISH, P.TEMPLATE_MANAGE, P.TRAP_CURATE, P.GOLDEN_RUN, P.ONTOLOGY_CURATE,
        P.MEMORY_CURATE}, {"platform"}),
    _r("compliance_curator", "Compliance curator", "Maintains compliance packs and control rules.",
       {P.TENANT_READ, P.AUDIT_READ, P.PACK_PUBLISH, P.PACK_REVIEW, P.DECIDE_CONFLICT, P.APPROVE_LOOSENING,
        P.REVIEW_RESOLVE, P.GOLDEN_RUN},
       {"platform", "programme", "tenant", "project"}),
    _r("auditor", "Auditor", "Checks evidence, the audit log and the proof pack.",
       {P.TENANT_READ, P.AUDIT_READ, P.AUDIT_EXPORT, P.AUDIT_VERIFY, P.ACCESS_READ}),
    _r("programme_owner", "Programme owner", "Owns an installed-base programme at the product company.",
       {P.TENANT_READ, P.TENANT_CREATE, P.ACCESS_READ, P.ACCESS_MANAGE, P.AUDIT_READ, P.PROGRAMME_MANAGE,
        P.OBSERVABILITY_READ}, {"platform", "programme"}),
    _r("partner_delivery_lead", "Partner delivery lead", "Leads one partner's migrations within a programme.",
       {P.TENANT_READ, P.ACCESS_READ, P.ACCESS_MANAGE, P.AUDIT_READ, P.SECRETS_READ},
       {"programme", "partner"}),
    _r("migration_lead", "Migration lead", "Runs a customer migration from set-up to sign-off.",
       {P.TENANT_READ, P.ACCESS_READ, P.SECRETS_READ, P.SECRETS_MANAGE, P.AUDIT_READ, P.OBSERVABILITY_READ,
        P.PROJECT_CREATE, P.BLUEPRINT_EDIT, P.BLUEPRINT_APPROVE, P.DECIDE_CONFLICT, P.AGENT_RUN, P.AGENT_PIN,
        P.REVIEW_RESOLVE, P.STAGE_MANAGE, P.SOURCE_MANAGE, P.TARGET_LOAD, P.PRESALES, P.PLAN_APPROVE,
        P.WORKER_DESIGN, P.WORKER_APPROVE, P.WORKER_TEST, P.WORKER_OPERATE, P.SKILL_APPROVE}),
    _r("data_sme", "Data subject expert", "Reviews data, mappings, code lists and data quality.",
       {P.TENANT_READ, P.REVIEW_RESOLVE, P.SOURCE_MANAGE, P.SKILL_APPROVE}),
    _r("solution_architect", "Solution architect", "Owns target design, customizations, integrations and gaps.",
       {P.TENANT_READ, P.SECRETS_READ, P.BLUEPRINT_EDIT, P.REVIEW_RESOLVE, P.SOURCE_MANAGE, P.TRAP_CURATE,
        P.BASELINE_MANAGE, P.WORKER_DESIGN}),
    _r("customer_data_owner", "Customer data owner", "Makes business data decisions and signs off reconciliation.",
       {P.TENANT_READ, P.AUDIT_READ, P.BLUEPRINT_APPROVE, P.REVIEW_RESOLVE, P.PLAN_APPROVE, P.WORKER_APPROVE},
       {"tenant", "project"}),
    _r("customer_it_security_lead", "Customer IT security lead", "Owns the customer's security set-up.",
       {P.TENANT_READ, P.TENANT_POLICY, P.ACCESS_READ, P.AUDIT_READ, P.AUDIT_EXPORT, P.SECRETS_READ,
        P.SECRETS_MANAGE, P.APPROVE_LOOSENING, P.REVIEW_RESOLVE, P.WORKER_APPROVE}, {"tenant"}),
    _r("customer_operations_manager", "Operations manager (customer)", "Owns Digital Workers in production.",
       {P.TENANT_READ, P.WORKER_OPERATE}, {"tenant", "project"}),
    _r("sales_engineer", "Sales engineer", "Runs pre-sales estimates and fleet scans.",
       {P.TENANT_READ, P.PRESALES}, {"platform", "programme", "partner"}),
    _r("commercial_manager", "Commercial manager", "Prices work and tracks milestone billing.",
       {P.TENANT_READ}, {"platform", "programme", "partner"}),
    _r("reviewer", "Reviewer", "Approves, rejects or changes proposals in the review workbench.",
       {P.TENANT_READ, P.REVIEW_RESOLVE}),
    _r("test_engineer", "Test engineer", "Owns tests, parity checks and golden datasets.",
       {P.TENANT_READ, P.REVIEW_RESOLVE, P.GOLDEN_RUN, P.WORKER_TEST}),
]}

ADMIN_ROLE = "platform_admin"


@dataclass(frozen=True)
class Grant:
    role: str
    scope_type: str
    scope_id: uuid.UUID | None
    tenant_id: uuid.UUID | None = None  # for project grants: the project's tenant


@dataclass(frozen=True)
class TenantScope:
    """What a tenant sits inside, used to decide whether a grant covers it."""

    tenant_id: uuid.UUID
    programme_id: uuid.UUID | None
    partner_id: uuid.UUID | None


def grant_covers_tenant(g: Grant, t: TenantScope) -> bool:
    match g.scope_type:
        case "platform":
            return True
        case "programme":
            return t.programme_id is not None and g.scope_id == t.programme_id
        case "partner":
            return t.partner_id is not None and g.scope_id == t.partner_id
        case "tenant":
            return g.scope_id == t.tenant_id
        case "project":
            # A project grant gives its permissions on the project; on the tenant it only allows reading.
            return False
        case _:
            return False


def grant_covers_project(g: Grant, t: TenantScope, project_id: uuid.UUID) -> bool:
    if g.scope_type == "project":
        return g.scope_id == project_id
    return grant_covers_tenant(g, t)


def has_project_permission(grants: list[Grant], perm: P, t: TenantScope, project_id: uuid.UUID) -> bool:
    return any(perm in ROLES[g.role].permissions and grant_covers_project(g, t, project_id)
               for g in grants if g.role in ROLES)


def roles_on_project(grants: list[Grant], t: TenantScope, project_id: uuid.UUID) -> set[str]:
    return {g.role for g in grants if grant_covers_project(g, t, project_id)}


def can_read_tenant(grants: list[Grant], t: TenantScope) -> bool:
    return has_tenant_permission(grants, P.TENANT_READ, t) or any(
        g.scope_type == "project" and g.tenant_id == t.tenant_id for g in grants)


def permissions_for(grants: list[Grant]) -> set[P]:
    out: set[P] = set()
    for g in grants:
        rd = ROLES.get(g.role)
        if rd:
            out |= rd.permissions
    return out


def has_platform_permission(grants: list[Grant], perm: P) -> bool:
    return any(g.scope_type == "platform" and perm in ROLES[g.role].permissions for g in grants if g.role in ROLES)


def has_tenant_permission(grants: list[Grant], perm: P, t: TenantScope) -> bool:
    return any(perm in ROLES[g.role].permissions and grant_covers_tenant(g, t) for g in grants if g.role in ROLES)


def can_grant(granter: list[Grant], role: str, scope_type: str, scope_id: uuid.UUID | None,
              scope_tenant: TenantScope | None, scope_programme_of_partner: uuid.UUID | None) -> bool:
    """A person may grant a role only inside a scope they manage access for, and never platform_admin
    unless they are platform_admin themselves."""
    if role == ADMIN_ROLE:
        return has_platform_permission(granter, P.ACCESS_MANAGE) and any(g.role == ADMIN_ROLE for g in granter)
    if has_platform_permission(granter, P.ACCESS_MANAGE):
        return True
    for g in granter:
        if g.role not in ROLES or P.ACCESS_MANAGE not in ROLES[g.role].permissions:
            continue
        if scope_type == "platform":
            continue
        if g.scope_type == scope_type and g.scope_id == scope_id:
            return True
        if g.scope_type == "programme" and scope_type == "partner" and scope_programme_of_partner == g.scope_id:
            return True
        if scope_tenant is not None and scope_type in ("tenant", "project") and grant_covers_tenant(g, scope_tenant):
            return True
    return False
