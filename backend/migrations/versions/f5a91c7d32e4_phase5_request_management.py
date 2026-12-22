"""Phase 5 request management schema and Owner permissions.

Revision ID: f5a91c7d32e4
Revises: c4e2bfa61d83
Create Date: 2026-12-14 22:08:58.627364
"""

from collections.abc import Sequence
import re
from typing import Union
from uuid import uuid4

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'f5a91c7d32e4'
down_revision: Union[str, None] = 'c4e2bfa61d83'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

REQUEST_PERMISSIONS = (
    ("requests.read.department", "Read requests for assigned departments."),
    ("requests.comment.department", "Comment on requests for assigned departments."),
    ("requests.attachments.read.department", "Download clean attachments for assigned departments."),
    ("requests.read.all", "Read all requests in the organization."),
    ("requests.comment.all", "Comment on any request in the organization."),
    ("requests.attachments.read.all", "Download clean attachments for any organization request."),
    ("requests.cancel", "Cancel requests in the organization."),
    ("request_types.manage", "Create and manage organization request types."),
    ("request_templates.manage", "Create, version, publish, and deactivate request templates."),
)
REQUEST_PERMISSION_CODES = tuple(code for code, _ in REQUEST_PERMISSIONS)
REQUEST_TABLES = (
    "request_types",
    "request_templates",
    "request_template_versions",
    "business_requests",
    "request_status_history",
    "request_comments",
    "request_attachments",
)
UPDATE_TRIGGER = "trg_req_template_version_no_upd_published"
DELETE_TRIGGER = "trg_req_template_version_no_del_published"
MYSQL_TABLE_OPTIONS = {"mysql_engine": "InnoDB", "mysql_charset": "utf8mb4"}


def _create_tables() -> None:
    op.create_table(
        "request_types",
        sa.Column("id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("organization_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("code", sa.String(length=80), nullable=False),
        sa.Column("name", sa.String(length=150), nullable=False),
        sa.Column("description", sa.String(length=1000), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["organization_id"], ["organizations.id"],
            name="fk_request_type_org", ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("organization_id", "code", name="uq_request_type_org_code"),
        sa.UniqueConstraint("organization_id", "id", name="uq_request_type_org_id"),
        **MYSQL_TABLE_OPTIONS,
    )
    op.create_index(
        "ix_request_type_org_active", "request_types", ["organization_id", "is_active"]
    )

    op.create_table(
        "request_templates",
        sa.Column("id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("organization_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("request_type_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("slug", sa.String(length=100), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("description", sa.String(length=2000), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["organization_id"], ["organizations.id"],
            name="fk_request_template_org", ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "request_type_id"],
            ["request_types.organization_id", "request_types.id"],
            name="fk_request_template_type_same_org", ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "organization_id", "request_type_id", "slug",
            name="uq_request_template_type_slug",
        ),
        sa.UniqueConstraint("organization_id", "id", name="uq_request_template_org_id"),
        **MYSQL_TABLE_OPTIONS,
    )
    op.create_index(
        "ix_request_template_org_active", "request_templates", ["organization_id", "is_active"]
    )

    op.create_table(
        "request_template_versions",
        sa.Column("id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("organization_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("template_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("version_number", sa.Integer(), nullable=False),
        sa.Column("definition_version", sa.Integer(), nullable=False),
        sa.Column("form_definition", sa.JSON(), nullable=False),
        sa.Column("ui_schema", sa.JSON(), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("created_by_membership_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("published_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.CheckConstraint(
            "status IN ('DRAFT', 'PUBLISHED')",
            name="ck_request_template_version_status",
        ),
        sa.CheckConstraint(
            "(status = 'DRAFT' AND published_at IS NULL) OR "
            "(status = 'PUBLISHED' AND published_at IS NOT NULL)",
            name="ck_request_template_version_publication_state",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"], ["organizations.id"],
            name="fk_request_template_version_org", ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "template_id"],
            ["request_templates.organization_id", "request_templates.id"],
            name="fk_request_template_version_template_same_org", ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "created_by_membership_id"],
            ["organization_memberships.organization_id", "organization_memberships.id"],
            name="fk_request_template_version_creator_same_org", ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "organization_id", "template_id", "version_number",
            name="uq_request_template_version_number",
        ),
        sa.UniqueConstraint(
            "organization_id", "template_id", "id",
            name="uq_request_template_version_scope",
        ),
        **MYSQL_TABLE_OPTIONS,
    )
    op.create_index(
        "ix_request_template_version_org_template_status",
        "request_template_versions",
        ["organization_id", "template_id", "status", "version_number"],
    )
    op.create_index(
        "ix_request_template_version_org_creator",
        "request_template_versions",
        ["organization_id", "created_by_membership_id"],
    )

    op.create_table(
        "business_requests",
        sa.Column("id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("organization_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("requester_membership_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("department_id", sa.Uuid(native_uuid=False), nullable=True),
        sa.Column("template_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("template_version_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("form_data", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("submission_key_hash", sa.String(length=64), nullable=True),
        sa.Column("submitted_at", sa.DateTime(), nullable=True),
        sa.Column("closed_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.CheckConstraint(
            "status IN ('DRAFT', 'SUBMITTED', 'WITHDRAWN', 'CANCELLED')",
            name="ck_business_request_status",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"], ["organizations.id"],
            name="fk_business_request_org", ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "requester_membership_id"],
            ["organization_memberships.organization_id", "organization_memberships.id"],
            name="fk_business_request_requester_same_org", ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "department_id"],
            ["departments.organization_id", "departments.id"],
            name="fk_business_request_department_same_org", ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "template_id", "template_version_id"],
            [
                "request_template_versions.organization_id",
                "request_template_versions.template_id",
                "request_template_versions.id",
            ],
            name="fk_business_request_template_version_same_org",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "organization_id", "submission_key_hash",
            name="uq_business_request_submission_key",
        ),
        sa.UniqueConstraint("organization_id", "id", name="uq_business_request_org_id"),
        **MYSQL_TABLE_OPTIONS,
    )
    for index_name, columns in (
        ("ix_business_request_org_status_created", ["organization_id", "status", "created_at", "id"]),
        ("ix_business_request_org_requester_created", ["organization_id", "requester_membership_id", "created_at", "id"]),
        ("ix_business_request_org_department_status", ["organization_id", "department_id", "status", "created_at"]),
        ("ix_business_request_org_template_version", ["organization_id", "template_id", "template_version_id"]),
        ("ix_business_request_org_template_created", ["organization_id", "template_id", "created_at"]),
    ):
        op.create_index(index_name, "business_requests", columns)

    op.create_table(
        "request_status_history",
        sa.Column("id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("organization_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("request_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("sequence_number", sa.Integer(), nullable=False),
        sa.Column("from_status", sa.String(length=16), nullable=True),
        sa.Column("to_status", sa.String(length=16), nullable=False),
        sa.Column("actor_membership_id", sa.Uuid(native_uuid=False), nullable=True),
        sa.Column("reason", sa.String(length=500), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.CheckConstraint(
            "to_status IN ('DRAFT', 'SUBMITTED', 'WITHDRAWN', 'CANCELLED')",
            name="ck_request_history_to_status",
        ),
        sa.CheckConstraint(
            "from_status IS NULL OR from_status IN ('DRAFT', 'SUBMITTED', 'WITHDRAWN', 'CANCELLED')",
            name="ck_request_history_from_status",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"], ["organizations.id"],
            name="fk_request_history_org", ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "request_id"],
            ["business_requests.organization_id", "business_requests.id"],
            name="fk_request_history_request_same_org", ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "actor_membership_id"],
            ["organization_memberships.organization_id", "organization_memberships.id"],
            name="fk_request_history_actor_same_org", ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "organization_id", "request_id", "sequence_number",
            name="uq_request_history_sequence",
        ),
        **MYSQL_TABLE_OPTIONS,
    )
    op.create_index(
        "ix_request_history_request_time", "request_status_history",
        ["organization_id", "request_id", "created_at"],
    )
    op.create_index(
        "ix_request_history_org_actor", "request_status_history",
        ["organization_id", "actor_membership_id"],
    )

    op.create_table(
        "request_comments",
        sa.Column("id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("organization_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("request_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("author_membership_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("deleted_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(
            ["organization_id"], ["organizations.id"],
            name="fk_request_comment_org", ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "request_id"],
            ["business_requests.organization_id", "business_requests.id"],
            name="fk_request_comment_request_same_org", ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "author_membership_id"],
            ["organization_memberships.organization_id", "organization_memberships.id"],
            name="fk_request_comment_author_same_org", ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        **MYSQL_TABLE_OPTIONS,
    )
    op.create_index(
        "ix_request_comment_org_request_time", "request_comments",
        ["organization_id", "request_id", "created_at", "id"],
    )
    op.create_index(
        "ix_request_comment_org_author", "request_comments",
        ["organization_id", "author_membership_id"],
    )

    op.create_table(
        "request_attachments",
        sa.Column("id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("organization_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("request_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("uploaded_by_membership_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("storage_key", sa.String(length=128), nullable=False),
        sa.Column("original_filename", sa.String(length=255), nullable=False),
        sa.Column("media_type", sa.String(length=150), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("sha256_hex", sa.String(length=64), nullable=False),
        sa.Column("scan_status", sa.String(length=16), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("deleted_at", sa.DateTime(), nullable=True),
        sa.CheckConstraint("size_bytes > 0", name="ck_request_attachment_positive_size"),
        sa.CheckConstraint(
            "scan_status IN ('QUARANTINED', 'CLEAN', 'REJECTED', 'SCAN_FAILED')",
            name="ck_request_attachment_scan_status",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"], ["organizations.id"],
            name="fk_request_attachment_org", ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "request_id"],
            ["business_requests.organization_id", "business_requests.id"],
            name="fk_request_attachment_request_same_org", ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "uploaded_by_membership_id"],
            ["organization_memberships.organization_id", "organization_memberships.id"],
            name="fk_request_attachment_uploader_same_org", ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("storage_key", name="uq_request_attachment_storage_key"),
        **MYSQL_TABLE_OPTIONS,
    )
    op.create_index(
        "ix_request_attachment_org_request_time", "request_attachments",
        ["organization_id", "request_id", "created_at"],
    )
    op.create_index(
        "ix_request_attachment_org_uploader", "request_attachments",
        ["organization_id", "uploaded_by_membership_id"],
    )


def _seed_permissions_and_owner_grants(bind) -> None:
    """Idempotently seed the global catalog and add grants to system Owners."""
    dialect = bind.dialect.name
    if dialect not in {"mysql", "sqlite"}:
        raise RuntimeError(f"Phase 5 permission seeding is unsupported for {dialect}.")

    for code, description in REQUEST_PERMISSIONS:
        values = {"id": uuid4().hex, "code": code, "description": description}
        if dialect == "mysql":
            bind.execute(
                sa.text(
                    "INSERT INTO permissions (id, code, description) "
                    "VALUES (:id, :code, :description) "
                    "ON DUPLICATE KEY UPDATE code = VALUES(code)"
                ),
                values,
            )
        else:
            bind.execute(
                sa.text(
                    "INSERT INTO permissions (id, code, description) "
                    "VALUES (:id, :code, :description) "
                    "ON CONFLICT(code) DO NOTHING"
                ),
                values,
            )

    owners = bind.execute(
        sa.text("SELECT id FROM roles WHERE name = 'Owner' AND is_system = 1")
    ).scalars().all()
    for owner_id in owners:
        for code, _description in REQUEST_PERMISSIONS:
            permission_id = bind.execute(
                sa.text("SELECT id FROM permissions WHERE code = :code"), {"code": code}
            ).scalar_one()
            values = {"role_id": owner_id, "permission_id": permission_id}
            if dialect == "mysql":
                bind.execute(
                    sa.text(
                        "INSERT INTO role_permissions (role_id, permission_id) "
                        "VALUES (:role_id, :permission_id) "
                        "ON DUPLICATE KEY UPDATE role_id = VALUES(role_id)"
                    ),
                    values,
                )
            else:
                bind.execute(
                    sa.text(
                        "INSERT INTO role_permissions (role_id, permission_id) "
                        "VALUES (:role_id, :permission_id) "
                        "ON CONFLICT(role_id, permission_id) DO NOTHING"
                    ),
                    values,
                )


def _create_immutability_triggers(bind) -> None:
    """Protect published definitions at the DB boundary as well as the ORM."""
    if bind.dialect.name == "mysql":
        op.execute(
            f"""CREATE TRIGGER {UPDATE_TRIGGER}
            BEFORE UPDATE ON request_template_versions FOR EACH ROW
            BEGIN
                IF OLD.status = 'PUBLISHED' THEN
                    SIGNAL SQLSTATE '45000'
                    SET MESSAGE_TEXT = 'Published request-template versions are immutable';
                END IF;
            END"""
        )
        op.execute(
            f"""CREATE TRIGGER {DELETE_TRIGGER}
            BEFORE DELETE ON request_template_versions FOR EACH ROW
            BEGIN
                IF OLD.status = 'PUBLISHED' THEN
                    SIGNAL SQLSTATE '45000'
                    SET MESSAGE_TEXT = 'Published request-template versions are immutable';
                END IF;
            END"""
        )
    elif bind.dialect.name == "sqlite":
        op.execute(
            f"""CREATE TRIGGER {UPDATE_TRIGGER}
            BEFORE UPDATE ON request_template_versions
            WHEN OLD.status = 'PUBLISHED'
            BEGIN
                SELECT RAISE(ABORT, 'Published request-template versions are immutable');
            END"""
        )
        op.execute(
            f"""CREATE TRIGGER {DELETE_TRIGGER}
            BEFORE DELETE ON request_template_versions
            WHEN OLD.status = 'PUBLISHED'
            BEGIN
                SELECT RAISE(ABORT, 'Published request-template versions are immutable');
            END"""
        )
    else:
        raise RuntimeError(
            f"Phase 5 published-version triggers are unsupported for {bind.dialect.name}."
        )


def _grant_scopes(bind) -> list[tuple[bool, set[str], str]]:
    """Return effective privilege lists and scopes from the current MySQL account."""
    try:
        grants = bind.execute(sa.text("SHOW GRANTS")).scalars().all()
    except Exception:
        raise RuntimeError(
            "Phase 5 migration preflight could not inspect the current MySQL grants. "
            "Run this revision with a DBA-approved migration identity that can run SHOW GRANTS."
        ) from None

    parsed: list[tuple[bool, set[str], str]] = []
    privilege_pattern = re.compile(
        r"^(GRANT|REVOKE)\s+(.+?)\s+ON\s+(.+?)\s+(?:TO|FROM)\s+", re.IGNORECASE
    )
    for grant in grants:
        match = privilege_pattern.match(str(grant).strip())
        if not match:
            continue
        operation, privilege_text, scope = match.groups()
        privileges = {item.strip().upper() for item in privilege_text.split(",")}
        parsed.append(
            (operation.upper() == "REVOKE", privileges, scope.strip().rstrip(";"))
        )
    return parsed


def _scope_matches_database(scope: str, database: str) -> bool:
    """Match global or current-schema grants, handling MySQL identifier quotes."""
    normalized = scope.replace("`", "").replace('"', "").replace("'", "")
    if normalized == "*.*":
        return True
    if normalized.endswith(".*"):
        return normalized[:-2].casefold() == database.casefold()
    return False


def _has_mysql_privilege(
    grants: list[tuple[bool, set[str], str]],
    privilege: str,
    database: str,
    *,
    global_only: bool = False,
) -> bool:
    """Check direct/effective SHOW GRANTS output conservatively."""
    privilege = privilege.upper()
    granted = False
    for is_revoke, privileges, scope in grants:
        is_global = scope.replace("`", "").replace('"', "").replace("'", "") == "*.*"
        matches_scope = is_global or _scope_matches_database(scope, database)
        if global_only:
            # The grant itself must be global, but a partial revoke scoped to
            # this database can still make it ineffective for migration work.
            if (is_revoke and not matches_scope) or (not is_revoke and not is_global):
                continue
        elif not matches_scope:
            continue
        covers_privilege = "ALL PRIVILEGES" in privileges or privilege in privileges
        if not covers_privilege:
            continue
        if is_revoke:
            # Partial revokes can restrict broader grants. Fail closed if a
            # matching revoke applies to the target scope.
            return False
        granted = True
    return granted


def _preflight_immutability_triggers(bind) -> None:
    """Fail before DDL unless this connection can create both MySQL triggers."""
    dialect = bind.dialect.name
    if dialect == "sqlite":
        return
    if dialect != "mysql":
        raise RuntimeError(
            "Phase 5 migration requires MySQL (or SQLite for isolated tests); "
            f"trigger preflight does not support {dialect}. No migration changes were made."
        )

    try:
        database, log_bin, trust_creators = bind.execute(
            sa.text(
                "SELECT DATABASE(), @@GLOBAL.log_bin, "
                "@@GLOBAL.log_bin_trust_function_creators"
            )
        ).one()
    except Exception:
        raise RuntimeError(
            "Phase 5 migration preflight could not read the MySQL trigger prerequisites. "
            "Verify this is MySQL 8.0+ and use a DBA-approved migration identity. "
            "No migration changes were made."
        ) from None

    if not database:
        raise RuntimeError(
            "Phase 5 migration preflight found no selected MySQL database. "
            "Select the intended disposable or deployment schema before migration. "
            "No migration changes were made."
        )

    grants = _grant_scopes(bind)
    missing: list[str] = []
    if not _has_mysql_privilege(grants, "TRIGGER", database):
        missing.append(f"TRIGGER on schema `{database}`")
    if bool(log_bin) and not bool(trust_creators):
        if not _has_mysql_privilege(grants, "SUPER", database, global_only=True):
            missing.append("global SUPER (required because binary logging is enabled and trust is OFF)")

    if missing:
        missing_text = "; ".join(missing)
        raise RuntimeError(
            "Phase 5 migration preflight failed before any schema or permission changes. "
            f"The current MySQL identity is missing: {missing_text}. "
            "Use a DBA-controlled migration identity with the listed privileges; "
            "do not grant SUPER to the application account or weaken the server trust setting."
        )


def upgrade() -> None:
    bind = op.get_bind()
    _preflight_immutability_triggers(bind)
    _create_tables()
    _seed_permissions_and_owner_grants(bind)
    _create_immutability_triggers(bind)


def _assert_safe_downgrade(bind) -> None:
    """Check all data-loss conditions before the first DDL operation."""
    for table_name in REQUEST_TABLES:
        if bind.execute(sa.text(f"SELECT 1 FROM {table_name} LIMIT 1")).first():
            raise RuntimeError(
                f"Downgrade stopped: {table_name} contains request-management data."
            )

    request_audit = bind.execute(
        sa.text(
            "SELECT id FROM audit_events WHERE action LIKE 'request.%' "
            "OR action LIKE 'requests.%' OR entity_type IN "
            "('request_type', 'request_template', 'request_template_version', "
            "'business_request', 'request_status', 'request_comment', 'request_attachment') "
            "LIMIT 1"
        )
    ).first()
    if request_audit:
        raise RuntimeError("Downgrade stopped: request-related audit history exists.")

    permission_codes = ", ".join(f"'{code}'" for code in REQUEST_PERMISSION_CODES)
    unsafe_assignment = bind.execute(
        sa.text(
            "SELECT rp.role_id FROM role_permissions AS rp "
            "JOIN permissions AS p ON p.id = rp.permission_id "
            "JOIN roles AS r ON r.id = rp.role_id "
            f"WHERE p.code IN ({permission_codes}) "
            "AND NOT (r.name = 'Owner' AND r.is_system = 1) LIMIT 1"
        )
    ).first()
    if unsafe_assignment:
        raise RuntimeError(
            "Downgrade stopped: request permissions are assigned to a non-Owner role."
        )


def downgrade() -> None:
    bind = op.get_bind()
    _assert_safe_downgrade(bind)

    # Permissions and Owner grants are intentionally retained. The catalog is
    # global, may have predated this revision, and removing grants could erase
    # organization configuration. These entries are inert without Phase 5 APIs.
    if bind.dialect.name == "mysql":
        op.execute(f"DROP TRIGGER IF EXISTS {UPDATE_TRIGGER}")
        op.execute(f"DROP TRIGGER IF EXISTS {DELETE_TRIGGER}")
    elif bind.dialect.name == "sqlite":
        op.execute(f"DROP TRIGGER IF EXISTS {UPDATE_TRIGGER}")
        op.execute(f"DROP TRIGGER IF EXISTS {DELETE_TRIGGER}")
    else:
        raise RuntimeError(
            f"Phase 5 trigger removal is unsupported for {bind.dialect.name}."
        )

    for table_name in reversed(REQUEST_TABLES):
        op.drop_table(table_name)
