"""Add organization onboarding and platform application review.

Revision ID: a71c4f8d9b20
Revises: 2dc56712a832
Create Date: 2026-12-10
"""

from collections.abc import Sequence
from typing import Union

from alembic import op
import sqlalchemy as sa


revision: str = "a71c4f8d9b20"
down_revision: Union[str, None] = "2dc56712a832"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # MySQL DDL may commit statement by statement. Check existing lifecycle rows
    # before making any schema change so incompatible legacy data fails cleanly.
    connection = op.get_bind()
    invalid_lifecycle_row = connection.execute(
        sa.text(
            "SELECT id FROM organizations WHERE NOT "
            "((status = 'active' AND is_active = 1) OR "
            "(status IN ('pending_verification', 'suspended') AND is_active = 0)) "
            "LIMIT 1"
        )
    ).first()
    if invalid_lifecycle_row is not None:
        raise RuntimeError(
            "Organization onboarding migration stopped: existing organization "
            "status/is_active values need a separately reviewed remediation."
        )

    # Keep new company metadata nullable so existing organization rows are not
    # rewritten or assigned fabricated contact details.
    op.add_column("organizations", sa.Column("company_email", sa.String(320)))
    op.add_column("organizations", sa.Column("company_phone", sa.String(40)))
    op.add_column("organizations", sa.Column("website", sa.String(255)))
    op.add_column("organizations", sa.Column("registration_mode", sa.String(32)))
    op.create_unique_constraint(
        "uq_organizations_company_email", "organizations", ["company_email"]
    )
    op.create_check_constraint(
        "ck_organizations_status_active_consistency",
        "organizations",
        "(status = 'active' AND is_active = 1) OR "
        "(status IN ('pending_verification', 'suspended') AND is_active = 0)",
    )
    op.create_check_constraint(
        "ck_organizations_registration_mode",
        "organizations",
        "registration_mode IS NULL OR "
        "registration_mode IN ('self_service', 'enterprise')",
    )

    op.create_table(
        "platform_administrators",
        sa.Column("id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("user_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name="fk_platform_admin_user", ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", name="uq_platform_admin_user"),
        mysql_engine="InnoDB",
        mysql_charset="utf8mb4",
    )

    op.create_table(
        "organization_applications",
        sa.Column("id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("company_name", sa.String(200), nullable=False),
        sa.Column("company_email", sa.String(320), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column(
            "pending_company_email",
            sa.String(320),
            sa.Computed(
                "CASE WHEN status = 'PENDING' THEN company_email ELSE NULL END"
            ),
            nullable=True,
        ),
        sa.Column("company_phone", sa.String(40), nullable=True),
        sa.Column("website", sa.String(255), nullable=True),
        sa.Column("applicant_user_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("applicant_name", sa.String(200), nullable=False),
        sa.Column("applicant_email", sa.String(320), nullable=False),
        sa.Column("submitted_at", sa.DateTime(), nullable=False),
        sa.Column("reviewed_at", sa.DateTime(), nullable=True),
        sa.Column(
            "reviewed_by_platform_admin_id",
            sa.Uuid(native_uuid=False),
            nullable=True,
        ),
        sa.Column("rejection_reason", sa.String(1000), nullable=True),
        sa.Column("organization_id", sa.Uuid(native_uuid=False), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.CheckConstraint(
            "status IN ('PENDING', 'APPROVED', 'REJECTED')",
            name="ck_org_app_status",
        ),
        sa.CheckConstraint(
            "(status = 'PENDING' AND reviewed_at IS NULL "
            "AND reviewed_by_platform_admin_id IS NULL AND organization_id IS NULL "
            "AND rejection_reason IS NULL) OR "
            "(status = 'APPROVED' AND reviewed_at IS NOT NULL "
            "AND reviewed_by_platform_admin_id IS NOT NULL AND organization_id IS NOT NULL "
            "AND rejection_reason IS NULL) OR "
            "(status = 'REJECTED' AND reviewed_at IS NOT NULL "
            "AND reviewed_by_platform_admin_id IS NOT NULL AND organization_id IS NULL "
            "AND rejection_reason IS NOT NULL)",
            name="ck_org_app_review_state",
        ),
        sa.ForeignKeyConstraint(
            ["applicant_user_id"],
            ["users.id"],
            name="fk_org_app_applicant_user",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["reviewed_by_platform_admin_id"],
            ["platform_administrators.id"],
            name="fk_org_app_reviewer",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name="fk_org_app_organization",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "pending_company_email", name="uq_org_app_pending_company_email"
        ),
        sa.UniqueConstraint("organization_id", name="uq_org_app_organization"),
        mysql_engine="InnoDB",
        mysql_charset="utf8mb4",
    )
    op.create_index(
        "ix_org_app_status_submitted",
        "organization_applications",
        ["status", "submitted_at"],
        unique=False,
    )
    op.create_index(
        "ix_org_app_applicant",
        "organization_applications",
        ["applicant_user_id", "submitted_at"],
        unique=False,
    )
    op.create_index(
        "ix_org_app_reviewer",
        "organization_applications",
        ["reviewed_by_platform_admin_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        "ix_org_app_reviewer", table_name="organization_applications"
    )
    op.drop_index("ix_org_app_applicant", table_name="organization_applications")
    op.drop_index(
        "ix_org_app_status_submitted", table_name="organization_applications"
    )
    op.drop_table("organization_applications")
    op.drop_table("platform_administrators")
    op.drop_constraint(
        "ck_organizations_registration_mode", "organizations", type_="check"
    )
    op.drop_constraint(
        "ck_organizations_status_active_consistency", "organizations", type_="check"
    )
    op.drop_constraint(
        "uq_organizations_company_email", "organizations", type_="unique"
    )
    op.drop_column("organizations", "registration_mode")
    op.drop_column("organizations", "website")
    op.drop_column("organizations", "company_phone")
    op.drop_column("organizations", "company_email")
