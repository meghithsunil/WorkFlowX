"""Phase 7 in-app notifications table.

Revision ID: e8a3b2c1d4f5
Revises: d4c7a18f9b62
"""

from collections.abc import Sequence
from typing import Union

from alembic import op
import sqlalchemy as sa


revision: str = "e8a3b2c1d4f5"
down_revision: Union[str, None] = "d4c7a18f9b62"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLE_OPTIONS = {"mysql_engine": "InnoDB", "mysql_charset": "utf8mb4"}


def upgrade() -> None:
    op.create_table(
        "notifications",
        sa.Column("id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("organization_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("recipient_membership_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("event_type", sa.String(40), nullable=False),
        sa.Column("request_id", sa.Uuid(native_uuid=False), nullable=True),
        sa.Column("task_id", sa.Uuid(native_uuid=False), nullable=True),
        sa.Column("title", sa.String(150), nullable=False),
        sa.Column("message", sa.String(500), nullable=False),
        sa.Column("read_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.CheckConstraint(
            "event_type IN ("
            "'APPROVAL_TASK_ASSIGNED', "
            "'REQUEST_APPROVED', "
            "'REQUEST_REJECTED', "
            "'REQUEST_WITHDRAWN', "
            "'REQUEST_CANCELLED'"
            ")",
            name="ck_notification_event_type",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name="fk_notification_org",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "recipient_membership_id"],
            ["organization_memberships.organization_id", "organization_memberships.id"],
            name="fk_notification_recipient_same_org",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "request_id"],
            ["business_requests.organization_id", "business_requests.id"],
            name="fk_notification_request_same_org",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "task_id"],
            ["approval_tasks.organization_id", "approval_tasks.id"],
            name="fk_notification_task_same_org",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        **TABLE_OPTIONS,
    )
    op.create_index(
        "ix_notification_org_recipient_read_created",
        "notifications",
        ["organization_id", "recipient_membership_id", "read_at", "created_at"],
    )
    op.create_index(
        "ix_notification_org_recipient_created",
        "notifications",
        ["organization_id", "recipient_membership_id", "created_at"],
    )
    op.create_index(
        "ix_notification_org_request",
        "notifications",
        ["organization_id", "request_id"],
    )
    op.create_index(
        "ix_notification_org_task",
        "notifications",
        ["organization_id", "task_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_notification_org_task", table_name="notifications")
    op.drop_index("ix_notification_org_request", table_name="notifications")
    op.drop_index("ix_notification_org_recipient_created", table_name="notifications")
    op.drop_index("ix_notification_org_recipient_read_created", table_name="notifications")
    op.drop_table("notifications")
