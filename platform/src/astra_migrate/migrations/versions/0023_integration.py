"""Integration (I17).

- Audit streams (E01.F3.S3): a tenant's audit log streamed to its own security monitoring tool (Splunk or Microsoft
  Sentinel), with a delivery cursor and failure counters.
- Security alerts: raised when a stream fails or falls behind; one unresolved alert per stream and kind.
- Coexistence synchronisation (E15.F2.S1): per-project sync settings and per-entity direction and conflict rule.

Revision ID: 0023
Revises: 0022
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0023"
down_revision = "0022"
branch_labels = None
depends_on = None

JSONB = postgresql.JSONB(astext_type=sa.Text())


def _ts(name: str, nullable: bool = False) -> sa.Column:  # type: ignore[type-arg]
    return sa.Column(name, sa.DateTime(timezone=True), nullable=nullable,
                     server_default=None if nullable else sa.text("now()"))


def upgrade() -> None:
    op.create_table(
        "audit_streams",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("tenant_id", sa.UUID(), sa.ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.String(80), nullable=False),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("endpoint", sa.String(500), nullable=False),
        sa.Column("settings", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("secret_ref", sa.String(300), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("cursor_seq", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("delivered_total", sa.BigInteger(), nullable=False, server_default="0"),
        _ts("last_attempt_at", True),
        _ts("last_success_at", True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("consecutive_failures", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_by", sa.UUID(), sa.ForeignKey("users.id"), nullable=False),
        _ts("created_at"),
        sa.Column("updated_by", sa.UUID(), sa.ForeignKey("users.id"), nullable=False),
        _ts("updated_at"),
        sa.UniqueConstraint("tenant_id", "name", name="uq_audit_stream_name"),
        sa.CheckConstraint("kind in ('splunk', 'sentinel')", name="ck_audit_stream_kind"),
    )
    op.create_table(
        "security_alerts",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("tenant_id", sa.UUID(), sa.ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False),
        sa.Column("source", sa.String(40), nullable=False),
        sa.Column("source_id", sa.UUID(), nullable=False),
        sa.Column("kind", sa.String(30), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("detail", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("status", sa.String(20), nullable=False, server_default="open"),
        sa.Column("acknowledged_by", sa.UUID(), sa.ForeignKey("users.id"), nullable=True),
        _ts("acknowledged_at", True),
        _ts("resolved_at", True),
        _ts("created_at"),
        sa.CheckConstraint("status in ('open', 'acknowledged', 'resolved')", name="ck_security_alert_status"),
    )
    op.create_index("uq_security_alert_unresolved", "security_alerts", ["source_id", "kind"], unique=True,
                    postgresql_where=sa.text("status <> 'resolved'"))
    op.create_index("ix_security_alert_tenant", "security_alerts", ["tenant_id", "status"])
    op.create_table(
        "coexistence_sync",
        sa.Column("project_id", sa.UUID(), sa.ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("tenant_id", sa.UUID(), sa.ForeignKey("tenants.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("source_connection_id", sa.UUID(), sa.ForeignKey("source_connections.id", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("target_connection_id", sa.UUID(), sa.ForeignKey("target_connections.id", ondelete="SET NULL"),
                  nullable=True),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("interval_minutes", sa.Integer(), nullable=False, server_default="15"),
        _ts("last_run_at", True),
        _ts("next_run_at", True),
        sa.Column("updated_by", sa.UUID(), sa.ForeignKey("users.id"), nullable=False),
        _ts("updated_at"),
        sa.CheckConstraint("interval_minutes between 5 and 1440", name="ck_sync_interval"),
    )
    op.create_table(
        "sync_rules",
        sa.Column("project_id", sa.UUID(), sa.ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("entity", sa.String(100), primary_key=True),
        sa.Column("tenant_id", sa.UUID(), sa.ForeignKey("tenants.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("direction", sa.String(20), nullable=False),
        sa.Column("conflict_rule", sa.String(20), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("updated_by", sa.UUID(), sa.ForeignKey("users.id"), nullable=False),
        _ts("updated_at"),
        sa.CheckConstraint("direction in ('source_to_target', 'target_to_source', 'both')",
                           name="ck_sync_direction"),
        sa.CheckConstraint("conflict_rule in ('source_wins', 'target_wins', 'newest_wins', 'review')",
                           name="ck_sync_conflict_rule"),
    )
    op.execute("GRANT SELECT, INSERT, UPDATE ON audit_streams, security_alerts, coexistence_sync TO "
               "astra_control_app")
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON sync_rules TO astra_control_app")


def downgrade() -> None:
    op.drop_table("sync_rules")
    op.drop_table("coexistence_sync")
    op.drop_index("ix_security_alert_tenant", table_name="security_alerts")
    op.drop_index("uq_security_alert_unresolved", table_name="security_alerts")
    op.drop_table("security_alerts")
    op.drop_table("audit_streams")
