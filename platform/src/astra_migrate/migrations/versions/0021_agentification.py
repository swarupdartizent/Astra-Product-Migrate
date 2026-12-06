"""Agentification (I15).

- Process-log imports (E08.F2.S4): one row per imported file; the events stay in the tenant database.
- Digital Workers (E20): the worker, its append-only design versions, approvals (never by the author, never of an
  incomplete design), signed test range certificates, autonomy changes and alerts to the worker's owner.

Revision ID: 0021
Revises: 0020
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0021"
down_revision = "0020"
branch_labels = None
depends_on = None

JSONB = postgresql.JSONB(astext_type=sa.Text())


def upgrade() -> None:
    op.create_table(
        "process_log_imports",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("tenant_id", sa.UUID(), sa.ForeignKey("tenants.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("connection_id", sa.UUID(), sa.ForeignKey("source_connections.id", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("filename", sa.String(255), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("records", sa.Integer(), nullable=False),
        sa.Column("cases", sa.Integer(), nullable=False),
        sa.Column("processes", JSONB, nullable=False),
        sa.Column("first_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by", sa.UUID(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
    )
    op.create_index("ix_process_log_conn", "process_log_imports", ["connection_id", "created_at"])

    op.create_table(
        "digital_workers",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("tenant_id", sa.UUID(), sa.ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False),
        sa.Column("project_id", sa.UUID(), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("process", sa.String(300), nullable=False),
        sa.Column("candidate", JSONB, nullable=True),
        sa.Column("owner_id", sa.UUID(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="draft"),
        sa.Column("autonomy_level", sa.Integer(), nullable=True),
        sa.Column("confirmed_level", sa.Integer(), nullable=True),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("endpoint_url", sa.String(500), nullable=True),
        sa.Column("endpoint_secret", sa.String(300), nullable=True),
        sa.Column("token_hash", sa.String(64), nullable=True),
        sa.Column("created_by", sa.UUID(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.UniqueConstraint("project_id", "name", name="uq_worker_name"),
        sa.CheckConstraint("status in ('draft', 'approved', 'certified', 'in_production', 'retired')",
                           name="ck_worker_status"),
        sa.CheckConstraint("autonomy_level is null or autonomy_level between 0 and 4", name="ck_worker_level"),
        sa.CheckConstraint("status <> 'in_production' OR (autonomy_level IS NOT NULL AND token_hash IS NOT NULL)",
                           name="ck_worker_production"),
    )
    op.create_table(
        "worker_designs",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("worker_id", sa.UUID(), sa.ForeignKey("digital_workers.id", ondelete="CASCADE"), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("outcome_contract", JSONB, nullable=True),
        sa.Column("guardrails", JSONB, nullable=True),
        sa.Column("autonomy", JSONB, nullable=True),
        sa.Column("risk_record", JSONB, nullable=True),
        sa.Column("complete", sa.Boolean(), nullable=False),
        sa.Column("digest", sa.String(64), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("created_by", sa.UUID(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.UniqueConstraint("worker_id", "version", name="uq_worker_design_version"),
    )
    op.create_table(
        "worker_design_approvals",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("design_id", sa.UUID(), sa.ForeignKey("worker_designs.id", ondelete="CASCADE"), nullable=False,
                  unique=True),
        sa.Column("approved_by", sa.UUID(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("note", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("length(note) >= 10", name="ck_worker_approval_note"),
    )
    op.create_table(
        "worker_certificates",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("worker_id", sa.UUID(), sa.ForeignKey("digital_workers.id", ondelete="CASCADE"), nullable=False),
        sa.Column("design_id", sa.UUID(), sa.ForeignKey("worker_designs.id"), nullable=False),
        sa.Column("design_digest", sa.String(64), nullable=False),
        sa.Column("run_id", sa.UUID(), nullable=False, unique=True),
        sa.Column("scenario_digest", sa.String(64), nullable=False),
        sa.Column("max_level", sa.Integer(), nullable=False),
        sa.Column("summary", JSONB, nullable=False),
        sa.Column("signature", sa.Text(), nullable=False),
        sa.Column("key_version", sa.Integer(), nullable=False),
        sa.Column("issued_for", sa.UUID(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("issued_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("max_level between 0 and 4", name="ck_worker_cert_level"),
    )
    op.create_table(
        "worker_autonomy_changes",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("worker_id", sa.UUID(), sa.ForeignKey("digital_workers.id", ondelete="CASCADE"), nullable=False),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("from_level", sa.Integer(), nullable=True),
        sa.Column("to_level", sa.Integer(), nullable=False),
        sa.Column("certificate_id", sa.UUID(), sa.ForeignKey("worker_certificates.id"), nullable=True),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("changed_by", sa.UUID(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("kind in ('release', 'raise', 'rollback', 'automatic_rollback', 'retire')",
                           name="ck_worker_change_kind"),
        sa.CheckConstraint("kind = 'automatic_rollback' OR changed_by IS NOT NULL", name="ck_worker_change_by"),
        sa.CheckConstraint("kind NOT IN ('release', 'raise') OR certificate_id IS NOT NULL",
                           name="ck_worker_change_certificate"),
        sa.CheckConstraint("length(reason) >= 5", name="ck_worker_change_reason"),
    )
    op.create_index("ix_worker_changes", "worker_autonomy_changes", ["worker_id", "created_at"])
    op.create_table(
        "worker_alerts",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("worker_id", sa.UUID(), sa.ForeignKey("digital_workers.id", ondelete="CASCADE"), nullable=False),
        sa.Column("tenant_id", sa.UUID(), sa.ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False),
        sa.Column("kind", sa.String(30), nullable=False),
        sa.Column("key", sa.String(120), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("detail", JSONB, nullable=False),
        sa.Column("owner_id", sa.UUID(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="open"),
        sa.Column("acknowledged_by", sa.UUID(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("acknowledged_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("kind in ('guardrail_breach', 'drift', 'override_rate', 'error_rate')",
                           name="ck_worker_alert_kind"),
        sa.CheckConstraint("status in ('open', 'acknowledged')", name="ck_worker_alert_status"),
    )
    op.create_index("ix_worker_alerts_owner", "worker_alerts", ["owner_id", "status"])
    op.create_index("uq_worker_alert_open", "worker_alerts", ["worker_id", "kind", "key"], unique=True,
                    postgresql_where=sa.text("status = 'open'"))
    op.execute(r"""
CREATE TRIGGER process_log_imports_append_only BEFORE UPDATE OR DELETE ON process_log_imports
  FOR EACH ROW EXECUTE FUNCTION learning_append_only();
CREATE TRIGGER worker_designs_append_only BEFORE UPDATE OR DELETE ON worker_designs
  FOR EACH ROW EXECUTE FUNCTION learning_append_only();
CREATE TRIGGER worker_design_approvals_append_only BEFORE UPDATE OR DELETE ON worker_design_approvals
  FOR EACH ROW EXECUTE FUNCTION learning_append_only();
CREATE TRIGGER worker_certificates_append_only BEFORE UPDATE OR DELETE ON worker_certificates
  FOR EACH ROW EXECUTE FUNCTION learning_append_only();
CREATE TRIGGER worker_autonomy_changes_append_only BEFORE UPDATE OR DELETE ON worker_autonomy_changes
  FOR EACH ROW EXECUTE FUNCTION learning_append_only();
CREATE TRIGGER worker_designs_no_agent BEFORE INSERT ON worker_designs
  FOR EACH ROW EXECUTE FUNCTION forbid_agent_decider('created_by');
CREATE TRIGGER worker_design_approvals_no_agent BEFORE INSERT ON worker_design_approvals
  FOR EACH ROW EXECUTE FUNCTION forbid_agent_decider('approved_by');

-- A design is approved only when all four parts are present, and never by its author.
CREATE OR REPLACE FUNCTION worker_approval_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE d worker_designs%ROWTYPE;
BEGIN
  SELECT * INTO d FROM worker_designs WHERE id = NEW.design_id;
  IF NOT d.complete OR d.outcome_contract IS NULL OR d.guardrails IS NULL OR d.autonomy IS NULL
     OR d.risk_record IS NULL OR jsonb_array_length(d.guardrails) = 0 THEN
    RAISE EXCEPTION 'a design cannot be approved without all four parts' USING ERRCODE = 'check_violation';
  END IF;
  IF d.created_by = NEW.approved_by THEN
    RAISE EXCEPTION 'a design is approved by someone other than its author' USING ERRCODE = 'check_violation';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER worker_approval_guard BEFORE INSERT ON worker_design_approvals
  FOR EACH ROW EXECUTE FUNCTION worker_approval_guard();

-- Release and raising autonomy need a certificate for this worker that covers the level.
CREATE OR REPLACE FUNCTION worker_change_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE c worker_certificates%ROWTYPE;
BEGIN
  IF NEW.kind IN ('release', 'raise') THEN
    SELECT * INTO c FROM worker_certificates WHERE id = NEW.certificate_id;
    IF c.worker_id IS DISTINCT FROM NEW.worker_id OR NEW.to_level > c.max_level THEN
      RAISE EXCEPTION 'release needs a test range certificate covering the level' USING ERRCODE = 'check_violation';
    END IF;
  END IF;
  IF NEW.kind IN ('rollback', 'automatic_rollback') AND NEW.to_level >= NEW.from_level THEN
    RAISE EXCEPTION 'a rollback lowers the autonomy level' USING ERRCODE = 'check_violation';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER worker_change_guard BEFORE INSERT ON worker_autonomy_changes
  FOR EACH ROW EXECUTE FUNCTION worker_change_guard();

GRANT SELECT, INSERT ON process_log_imports, worker_designs, worker_design_approvals, worker_certificates,
  worker_autonomy_changes TO astra_control_app;
GRANT SELECT, INSERT, UPDATE ON digital_workers, worker_alerts TO astra_control_app;
""")


def downgrade() -> None:
    op.execute("""
DROP FUNCTION IF EXISTS worker_change_guard() CASCADE;
DROP FUNCTION IF EXISTS worker_approval_guard() CASCADE;
""")
    op.drop_index("uq_worker_alert_open", "worker_alerts")
    op.drop_index("ix_worker_alerts_owner", "worker_alerts")
    op.drop_table("worker_alerts")
    op.drop_index("ix_worker_changes", "worker_autonomy_changes")
    op.drop_table("worker_autonomy_changes")
    op.drop_table("worker_certificates")
    op.drop_table("worker_design_approvals")
    op.drop_table("worker_designs")
    op.drop_table("digital_workers")
    op.drop_index("ix_process_log_conn", "process_log_imports")
    op.drop_table("process_log_imports")
