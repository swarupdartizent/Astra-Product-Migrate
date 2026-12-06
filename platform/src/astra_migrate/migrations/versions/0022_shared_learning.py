"""Shared learning and assistants (I16).

- Sharing agreements (E21.F1.S2): append-only; the latest record per tenant decides; none means sharing is off.
- Memory batches, their sampled checks and shared patterns (no tenant reference on shared patterns).
- Project skills (E21.F2.S1) and the skills each agent run used.
- Ontology change proposals (E06.F3.S1).

Revision ID: 0022
Revises: 0021
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0022"
down_revision = "0021"
branch_labels = None
depends_on = None

JSONB = postgresql.JSONB(astext_type=sa.Text())


def _ts(name: str, nullable: bool = False) -> sa.Column:  # type: ignore[type-arg]
    return sa.Column(name, sa.DateTime(timezone=True), nullable=nullable,
                     server_default=None if nullable else sa.text("now()"))


def upgrade() -> None:
    op.create_table(
        "sharing_agreements",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("tenant_id", sa.UUID(), sa.ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False),
        sa.Column("allowed", sa.Boolean(), nullable=False),
        sa.Column("reference", sa.String(500), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("recorded_by", sa.UUID(), sa.ForeignKey("users.id"), nullable=False),
        _ts("recorded_at"),
        sa.CheckConstraint("length(reference) >= 3", name="ck_sharing_reference"),
    )
    op.create_index("ix_sharing_tenant", "sharing_agreements", ["tenant_id", "recorded_at"])
    op.create_table(
        "memory_batches",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("tenant_id", sa.UUID(), sa.ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False),
        sa.Column("agreement_id", sa.UUID(), sa.ForeignKey("sharing_agreements.id"), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="sampling"),
        sa.Column("patterns", JSONB, nullable=False),
        sa.Column("sample", JSONB, nullable=False),
        sa.Column("built_by", sa.UUID(), sa.ForeignKey("users.id"), nullable=False),
        _ts("built_at"),
        sa.Column("decided_by", sa.UUID(), sa.ForeignKey("users.id"), nullable=True),
        _ts("decided_at", nullable=True),
        sa.Column("decision_note", sa.Text(), nullable=True),
        sa.CheckConstraint("status in ('sampling', 'promoted', 'rejected')", name="ck_memory_batch_status"),
        sa.CheckConstraint("jsonb_array_length(patterns) >= 1", name="ck_memory_batch_patterns"),
    )
    op.create_table(
        "memory_sample_checks",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("batch_id", sa.UUID(), sa.ForeignKey("memory_batches.id", ondelete="CASCADE"), nullable=False),
        sa.Column("pattern_index", sa.Integer(), nullable=False),
        sa.Column("clean", sa.Boolean(), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("checked_by", sa.UUID(), sa.ForeignKey("users.id"), nullable=False),
        _ts("checked_at"),
        sa.UniqueConstraint("batch_id", "pattern_index", name="uq_memory_check"),
    )
    op.create_table(
        "shared_patterns",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("batch_id", sa.UUID(), sa.ForeignKey("memory_batches.id"), nullable=False),
        sa.Column("subject_type", sa.String(40), nullable=False),
        sa.Column("pattern_key", sa.String(200), nullable=False),
        sa.Column("content", JSONB, nullable=False),
        _ts("created_at"),
    )
    op.create_index("ix_shared_patterns_key", "shared_patterns", ["subject_type", "pattern_key"])
    op.create_table(
        "project_skills",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("tenant_id", sa.UUID(), sa.ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False),
        sa.Column("project_id", sa.UUID(), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("source_key", sa.String(250), nullable=False),
        sa.Column("origin", sa.String(20), nullable=False),
        sa.Column("agent_name", sa.String(64), nullable=True),
        sa.Column("title", sa.String(300), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("evidence", JSONB, nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="draft"),
        sa.Column("digest", sa.String(64), nullable=False),
        _ts("created_at"),
        sa.Column("decided_by", sa.UUID(), sa.ForeignKey("users.id"), nullable=True),
        _ts("decided_at", nullable=True),
        sa.Column("decision_note", sa.Text(), nullable=True),
        sa.UniqueConstraint("project_id", "source_key", name="uq_skill_source"),
        sa.CheckConstraint("origin in ('corrections', 'errors')", name="ck_skill_origin"),
        sa.CheckConstraint("status in ('draft', 'approved', 'rejected', 'retired')", name="ck_skill_status"),
        sa.CheckConstraint("status = 'draft' OR decided_by IS NOT NULL", name="ck_skill_decided"),
    )
    op.add_column("agent_runs", sa.Column("skills", JSONB, nullable=True))
    op.create_table(
        "ontology_proposals",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("tenant_id", sa.UUID(), sa.ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False),
        sa.Column("project_id", sa.UUID(), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("pack_name", sa.String(64), nullable=False),
        sa.Column("base_version", sa.String(40), nullable=False),
        sa.Column("kind", sa.String(30), nullable=False),
        sa.Column("concept", sa.String(200), nullable=True),
        sa.Column("label", sa.String(200), nullable=False),
        sa.Column("definition", sa.Text(), nullable=False),
        sa.Column("evidence", JSONB, nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="open"),
        sa.Column("created_by", sa.UUID(), sa.ForeignKey("users.id"), nullable=False),
        _ts("created_at"),
        sa.Column("decided_by", sa.UUID(), sa.ForeignKey("users.id"), nullable=True),
        _ts("decided_at", nullable=True),
        sa.Column("decision_note", sa.Text(), nullable=True),
        sa.Column("released_in", sa.String(110), nullable=True),
        sa.CheckConstraint("kind in ('new_concept', 'new_property', 'new_synonym', 'change_definition')",
                           name="ck_proposal_kind"),
        sa.CheckConstraint("status in ('open', 'accepted', 'rejected', 'released')", name="ck_proposal_status"),
        sa.CheckConstraint("status <> 'released' OR released_in IS NOT NULL", name="ck_proposal_released"),
        sa.CheckConstraint("jsonb_array_length(evidence) >= 1", name="ck_proposal_evidence"),
    )
    op.execute(r"""
CREATE TRIGGER sharing_agreements_append_only BEFORE UPDATE OR DELETE ON sharing_agreements
  FOR EACH ROW EXECUTE FUNCTION learning_append_only();
CREATE TRIGGER memory_sample_checks_append_only BEFORE UPDATE OR DELETE ON memory_sample_checks
  FOR EACH ROW EXECUTE FUNCTION learning_append_only();
CREATE TRIGGER shared_patterns_append_only BEFORE UPDATE OR DELETE ON shared_patterns
  FOR EACH ROW EXECUTE FUNCTION learning_append_only();
CREATE TRIGGER sharing_agreements_no_agent BEFORE INSERT ON sharing_agreements
  FOR EACH ROW EXECUTE FUNCTION forbid_agent_decider('recorded_by');
CREATE TRIGGER memory_sample_checks_no_agent BEFORE INSERT ON memory_sample_checks
  FOR EACH ROW EXECUTE FUNCTION forbid_agent_decider('checked_by');

-- A batch is promoted only when every sampled pattern was checked clean and the tenant's latest agreement allows
-- sharing; shared patterns come only from promoted batches.
CREATE OR REPLACE FUNCTION memory_promotion_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE latest boolean; unchecked integer;
BEGIN
  IF NEW.status = 'promoted' AND OLD.status <> 'promoted' THEN
    SELECT allowed INTO latest FROM sharing_agreements WHERE tenant_id = NEW.tenant_id
      ORDER BY recorded_at DESC, id DESC LIMIT 1;
    IF latest IS DISTINCT FROM true THEN
      RAISE EXCEPTION 'the customer contract does not allow sharing' USING ERRCODE = 'check_violation';
    END IF;
    SELECT count(*) INTO unchecked FROM jsonb_array_elements(NEW.sample) s(i)
      WHERE NOT EXISTS (SELECT 1 FROM memory_sample_checks c WHERE c.batch_id = NEW.id
                        AND c.pattern_index = (s.i)::int AND c.clean);
    IF unchecked > 0 THEN
      RAISE EXCEPTION 'every sampled pattern must be checked clean by a person' USING ERRCODE = 'check_violation';
    END IF;
  END IF;
  IF OLD.status <> 'sampling' AND NEW.status IS DISTINCT FROM OLD.status THEN
    RAISE EXCEPTION 'a decided batch does not change' USING ERRCODE = 'check_violation';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER memory_promotion_guard BEFORE UPDATE ON memory_batches
  FOR EACH ROW EXECUTE FUNCTION memory_promotion_guard();
CREATE OR REPLACE FUNCTION shared_pattern_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM memory_batches WHERE id = NEW.batch_id AND status = 'promoted') THEN
    RAISE EXCEPTION 'shared patterns come only from promoted batches' USING ERRCODE = 'check_violation';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER shared_pattern_guard BEFORE INSERT ON shared_patterns
  FOR EACH ROW EXECUTE FUNCTION shared_pattern_guard();
CREATE TRIGGER project_skills_no_agent BEFORE INSERT OR UPDATE ON project_skills
  FOR EACH ROW EXECUTE FUNCTION forbid_agent_decider('decided_by');
CREATE TRIGGER ontology_proposals_no_agent BEFORE INSERT OR UPDATE ON ontology_proposals
  FOR EACH ROW EXECUTE FUNCTION forbid_agent_decider('decided_by');

GRANT SELECT, INSERT ON sharing_agreements, memory_sample_checks, shared_patterns TO astra_control_app;
GRANT SELECT, INSERT, UPDATE ON memory_batches, project_skills, ontology_proposals TO astra_control_app;
""")


def downgrade() -> None:
    op.execute("""
DROP FUNCTION IF EXISTS shared_pattern_guard() CASCADE;
DROP FUNCTION IF EXISTS memory_promotion_guard() CASCADE;
""")
    op.drop_table("ontology_proposals")
    op.drop_column("agent_runs", "skills")
    op.drop_table("project_skills")
    op.drop_index("ix_shared_patterns_key", "shared_patterns")
    op.drop_table("shared_patterns")
    op.drop_table("memory_sample_checks")
    op.drop_table("memory_batches")
    op.drop_index("ix_sharing_tenant", "sharing_agreements")
    op.drop_table("sharing_agreements")
