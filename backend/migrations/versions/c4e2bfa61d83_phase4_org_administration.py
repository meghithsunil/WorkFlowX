"""Organization context, administration, invitations and audit trail.

Revision ID: c4e2bfa61d83
Revises: a71c4f8d9b20
"""
from collections.abc import Sequence
from typing import Union

from alembic import op
import sqlalchemy as sa

revision: str = "c4e2bfa61d83"
down_revision: Union[str, None] = "a71c4f8d9b20"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    invalid = bind.execute(sa.text("SELECT id FROM organization_memberships WHERE status NOT IN ('active','inactive','removed') LIMIT 1")).first()
    if invalid:
        raise RuntimeError("Phase 4 migration stopped: membership status needs reviewed remediation.")
    self_parent = bind.execute(sa.text("SELECT id FROM departments WHERE parent_department_id = id LIMIT 1")).first()
    if self_parent:
        raise RuntimeError("Phase 4 migration stopped: self-parent department data needs reviewed remediation.")

    op.add_column("users", sa.Column("email_verified", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column("organization_memberships", sa.Column("deactivated_at", sa.DateTime(), nullable=True))
    op.add_column("organization_memberships", sa.Column("removed_at", sa.DateTime(), nullable=True))
    op.create_check_constraint("ck_membership_status", "organization_memberships", "status IN ('active','inactive','removed')")
    op.add_column("roles", sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()))
    op.create_check_constraint("ck_department_not_self_parent", "departments", "parent_department_id IS NULL OR parent_department_id <> id")

    op.create_table(
        "organization_invitations",
        sa.Column("id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("organization_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("email", sa.String(320), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("pending_email", sa.String(320), sa.Computed("CASE WHEN status = 'pending' THEN email ELSE NULL END"), nullable=True),
        sa.Column("token_hash", sa.String(64), nullable=False),
        sa.Column("invited_by_membership_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.Column("accepted_by_user_id", sa.Uuid(native_uuid=False), nullable=True),
        sa.Column("accepted_at", sa.DateTime(), nullable=True),
        sa.Column("membership_id", sa.Uuid(native_uuid=False), nullable=True),
        sa.Column("role_ids_json", sa.String(4000), nullable=False),
        sa.Column("department_ids_json", sa.String(4000), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.CheckConstraint("status IN ('pending','accepted','revoked','expired')", name="ck_org_invitation_status"),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["organization_id", "invited_by_membership_id"], ["organization_memberships.organization_id", "organization_memberships.id"], name="fk_org_invitation_inviter", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["organization_id", "membership_id"], ["organization_memberships.organization_id", "organization_memberships.id"], name="fk_org_invitation_membership", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["accepted_by_user_id"], ["users.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("token_hash", name="uq_org_invitation_token_hash"),
        sa.UniqueConstraint("organization_id", "pending_email", name="uq_org_invitation_pending_email"),
        mysql_engine="InnoDB", mysql_charset="utf8mb4",
    )
    op.create_index("ix_org_invitation_org_status", "organization_invitations", ["organization_id", "status"])
    op.create_index("ix_org_invitation_email_status", "organization_invitations", ["organization_id", "email", "status"])
    op.create_index("ix_org_invitation_inviter", "organization_invitations", ["organization_id", "invited_by_membership_id"])
    op.create_index("ix_org_invitation_membership", "organization_invitations", ["organization_id", "membership_id"])
    op.create_index("ix_org_invitation_accepted_user", "organization_invitations", ["accepted_by_user_id"])

    op.create_table(
        "audit_events",
        sa.Column("id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("organization_id", sa.Uuid(native_uuid=False), nullable=True),
        sa.Column("actor_user_id", sa.Uuid(native_uuid=False), nullable=True),
        sa.Column("action", sa.String(100), nullable=False),
        sa.Column("entity_type", sa.String(100), nullable=False),
        sa.Column("entity_id", sa.String(36), nullable=True),
        sa.Column("metadata_json", sa.String(4000), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["actor_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"), mysql_engine="InnoDB", mysql_charset="utf8mb4",
    )
    op.create_index("ix_audit_org_created", "audit_events", ["organization_id", "created_at"])
    op.create_index("ix_audit_actor_created", "audit_events", ["actor_user_id", "created_at"])


def downgrade() -> None:
    bind = op.get_bind()
    if bind.execute(sa.text("SELECT id FROM organization_invitations LIMIT 1")).first():
        raise RuntimeError("Downgrade stopped: organization invitation history would be lost.")
    if bind.execute(sa.text("SELECT id FROM audit_events LIMIT 1")).first():
        raise RuntimeError("Downgrade stopped: audit history would be lost.")
    if bind.execute(sa.text("SELECT id FROM users WHERE email_verified = 1 LIMIT 1")).first():
        raise RuntimeError("Downgrade stopped: verified-email state would be lost.")
    if bind.execute(sa.text("SELECT id FROM organization_memberships WHERE deactivated_at IS NOT NULL OR removed_at IS NOT NULL LIMIT 1")).first():
        raise RuntimeError("Downgrade stopped: membership lifecycle history would be lost.")
    if bind.execute(sa.text("SELECT id FROM roles WHERE is_active = 0 LIMIT 1")).first():
        raise RuntimeError("Downgrade stopped: custom role activation state would be lost.")
    op.drop_index("ix_audit_actor_created", table_name="audit_events")
    op.drop_index("ix_audit_org_created", table_name="audit_events")
    op.drop_table("audit_events")
    op.drop_index("ix_org_invitation_email_status", table_name="organization_invitations")
    op.drop_index("ix_org_invitation_org_status", table_name="organization_invitations")
    op.drop_index("ix_org_invitation_accepted_user", table_name="organization_invitations")
    op.drop_index("ix_org_invitation_membership", table_name="organization_invitations")
    op.drop_index("ix_org_invitation_inviter", table_name="organization_invitations")
    op.drop_table("organization_invitations")
    op.drop_constraint("ck_department_not_self_parent", "departments", type_="check")
    op.drop_column("roles", "is_active")
    op.drop_constraint("ck_membership_status", "organization_memberships", type_="check")
    op.drop_column("organization_memberships", "removed_at")
    op.drop_column("organization_memberships", "deactivated_at")
    op.drop_column("users", "email_verified")
