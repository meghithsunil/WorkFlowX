"""Sequential approval workflow model foundation.

Revision ID: d4c7a18f9b62
Revises: f5a91c7d32e4
"""

from collections.abc import Sequence
import re
from typing import Union
from uuid import uuid4

from alembic import op
import sqlalchemy as sa


revision: str = "d4c7a18f9b62"
down_revision: Union[str, None] = "f5a91c7d32e4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

APPROVER_PERMISSIONS = (
    ("approvals.approve.department", "Approve requests assigned through department scope."),
    ("approvals.approve.finance", "Approve requests assigned through organization finance scope."),
)
WORKFLOW_TABLES = (
    "workflow_definitions",
    "workflow_versions",
    "workflow_steps",
    "workflow_runs",
    "approval_tasks",
    "approval_task_candidates",
    "approval_decisions",
    "workflow_history",
)
TABLE_OPTIONS = {"mysql_engine": "InnoDB", "mysql_charset": "utf8mb4"}
TRIGGERS = {
    "workflow_version_update": "trg_workflow_version_no_upd_published",
    "workflow_version_delete": "trg_workflow_version_no_del_published",
    "workflow_step_insert": "trg_workflow_step_no_ins_published",
    "workflow_step_update": "trg_workflow_step_no_upd_published",
    "workflow_step_delete": "trg_workflow_step_no_del_published",
    "decision_update": "trg_approval_decision_no_update",
    "decision_delete": "trg_approval_decision_no_delete",
    "candidate_update": "trg_approval_candidate_no_update",
    "candidate_delete": "trg_approval_candidate_no_delete",
    "history_update": "trg_workflow_history_no_update",
    "history_delete": "trg_workflow_history_no_delete",
}


def _preflight_trigger_privileges(bind) -> None:
    """Fail before any schema/catalog changes if MySQL trigger prerequisites are absent."""
    if bind.dialect.name == "sqlite":
        return
    if bind.dialect.name != "mysql":
        raise RuntimeError(
            "Phase 6 migration supports MySQL and isolated SQLite tests only; "
            f"unsupported dialect: {bind.dialect.name}. No migration changes were made."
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
            "Phase 6 trigger preflight could not inspect MySQL prerequisites. "
            "No migration changes were made."
        ) from None
    if not database:
        raise RuntimeError("Phase 6 migration requires a selected MySQL schema. No changes were made.")
    try:
        grants = [str(value).strip() for value in bind.execute(sa.text("SHOW GRANTS")).scalars()]
    except Exception:
        raise RuntimeError(
            "Phase 6 trigger preflight could not inspect SHOW GRANTS. No migration changes were made."
        ) from None

    parsed = []
    pattern = re.compile(r"^(GRANT|REVOKE)\s+(.+?)\s+ON\s+(.+?)\s+(?:TO|FROM)\s+", re.IGNORECASE)
    for grant in grants:
        match = pattern.match(grant)
        if match:
            operation, privileges, scope = match.groups()
            parsed.append((
                operation.upper() == "REVOKE",
                {item.strip().upper() for item in privileges.split(",")},
                scope.replace("`", "").replace('"', "").replace("'", "").strip(),
            ))

    def has(privilege: str, *, global_only: bool = False) -> bool:
        found = False
        for revoked, privileges, scope in parsed:
            global_scope = scope == "*.*"
            schema_scope = scope.endswith(".*") and scope[:-2].casefold() == str(database).casefold()
            if global_only:
                # MySQL can report a partial revoke at schema scope even when
                # the privilege was granted globally. Such a revoke changes
                # the effective privilege for this schema, so do not accept a
                # global grant without considering it.
                if schema_scope and revoked and (
                    "ALL PRIVILEGES" in privileges or privilege in privileges
                ):
                    return False
                if not global_scope:
                    continue
            if not global_only and not (global_scope or schema_scope):
                continue
            if "ALL PRIVILEGES" in privileges or privilege in privileges:
                if revoked:
                    return False
                found = True
        return found

    missing = []
    if not has("TRIGGER"):
        missing.append(f"TRIGGER on `{database}`")
    if bool(log_bin) and not bool(trust_creators) and not has("SUPER", global_only=True):
        missing.append("global SUPER because binary logging is enabled and log_bin_trust_function_creators is OFF")
    if missing:
        raise RuntimeError(
            "Phase 6 migration trigger preflight failed before any schema or permission changes: "
            + "; ".join(missing)
            + ". Use a DBA-controlled migration identity; do not grant SUPER to the application account."
        )


def _expand_request_status_constraints() -> None:
    new_values = "'DRAFT', 'SUBMITTED', 'WITHDRAWN', 'CANCELLED', 'APPROVED', 'REJECTED'"
    if op.get_bind().dialect.name == "sqlite":
        with op.batch_alter_table("business_requests", recreate="always") as batch:
            batch.drop_constraint("ck_business_request_status", type_="check")
            batch.create_check_constraint("ck_business_request_status", f"status IN ({new_values})")
        with op.batch_alter_table("request_status_history", recreate="always") as batch:
            batch.drop_constraint("ck_request_history_to_status", type_="check")
            batch.drop_constraint("ck_request_history_from_status", type_="check")
            batch.create_check_constraint("ck_request_history_to_status", f"to_status IN ({new_values})")
            batch.create_check_constraint(
                "ck_request_history_from_status",
                "from_status IS NULL OR from_status IN (" + new_values + ")",
            )
    else:
        op.drop_constraint("ck_business_request_status", "business_requests", type_="check")
        op.create_check_constraint("ck_business_request_status", "business_requests", f"status IN ({new_values})")
        op.drop_constraint("ck_request_history_to_status", "request_status_history", type_="check")
        op.drop_constraint("ck_request_history_from_status", "request_status_history", type_="check")
        op.create_check_constraint("ck_request_history_to_status", "request_status_history", f"to_status IN ({new_values})")
        op.create_check_constraint(
            "ck_request_history_from_status", "request_status_history",
            "from_status IS NULL OR from_status IN (" + new_values + ")",
        )


def _shrink_request_status_constraints() -> None:
    old_values = "'DRAFT', 'SUBMITTED', 'WITHDRAWN', 'CANCELLED'"
    if op.get_bind().dialect.name == "sqlite":
        with op.batch_alter_table("business_requests", recreate="always") as batch:
            batch.drop_constraint("ck_business_request_status", type_="check")
            batch.create_check_constraint("ck_business_request_status", f"status IN ({old_values})")
        with op.batch_alter_table("request_status_history", recreate="always") as batch:
            batch.drop_constraint("ck_request_history_to_status", type_="check")
            batch.drop_constraint("ck_request_history_from_status", type_="check")
            batch.create_check_constraint("ck_request_history_to_status", f"to_status IN ({old_values})")
            batch.create_check_constraint(
                "ck_request_history_from_status",
                "from_status IS NULL OR from_status IN (" + old_values + ")",
            )
    else:
        op.drop_constraint("ck_business_request_status", "business_requests", type_="check")
        op.create_check_constraint("ck_business_request_status", "business_requests", f"status IN ({old_values})")
        op.drop_constraint("ck_request_history_to_status", "request_status_history", type_="check")
        op.drop_constraint("ck_request_history_from_status", "request_status_history", type_="check")
        op.create_check_constraint("ck_request_history_to_status", "request_status_history", f"to_status IN ({old_values})")
        op.create_check_constraint(
            "ck_request_history_from_status", "request_status_history",
            "from_status IS NULL OR from_status IN (" + old_values + ")",
        )


def _create_tables() -> None:
    op.create_table(
        "workflow_definitions",
        sa.Column("id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("organization_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("request_type_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("code", sa.String(80), nullable=False),
        sa.Column("name", sa.String(150), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], name="fk_workflow_definition_org", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["organization_id", "request_type_id"], ["request_types.organization_id", "request_types.id"], name="fk_workflow_definition_request_type_same_org", ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("organization_id", "id", name="uq_workflow_definition_org_id"),
        sa.UniqueConstraint("organization_id", "code", name="uq_workflow_definition_org_code"),
        sa.UniqueConstraint("organization_id", "request_type_id", name="uq_workflow_definition_request_type"),
        **TABLE_OPTIONS,
    )
    op.create_index("ix_workflow_definition_org_active", "workflow_definitions", ["organization_id", "is_active"])

    op.create_table(
        "workflow_versions",
        sa.Column("id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("organization_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("workflow_definition_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("version_number", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("created_by_membership_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("published_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.CheckConstraint("status IN ('DRAFT', 'PUBLISHED')", name="ck_workflow_version_status"),
        sa.CheckConstraint("(status = 'DRAFT' AND published_at IS NULL) OR (status = 'PUBLISHED' AND published_at IS NOT NULL)", name="ck_workflow_version_publication_state"),
        sa.CheckConstraint("version_number > 0", name="ck_workflow_version_positive_number"),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], name="fk_workflow_version_org", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["organization_id", "workflow_definition_id"], ["workflow_definitions.organization_id", "workflow_definitions.id"], name="fk_workflow_version_definition_same_org", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["organization_id", "created_by_membership_id"], ["organization_memberships.organization_id", "organization_memberships.id"], name="fk_workflow_version_creator_same_org", ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("organization_id", "workflow_definition_id", "version_number", name="uq_workflow_version_number"),
        sa.UniqueConstraint("organization_id", "workflow_definition_id", "id", name="uq_workflow_version_scope"),
        sa.UniqueConstraint("organization_id", "id", name="uq_workflow_version_org_id"),
        **TABLE_OPTIONS,
    )
    op.create_index("ix_workflow_version_org_definition_status", "workflow_versions", ["organization_id", "workflow_definition_id", "status", "version_number"])
    op.create_index("ix_workflow_version_org_creator", "workflow_versions", ["organization_id", "created_by_membership_id"])

    op.create_table(
        "workflow_steps",
        sa.Column("id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("organization_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("workflow_version_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("sequence_number", sa.Integer(), nullable=False),
        sa.Column("label", sa.String(150), nullable=False),
        sa.Column("approver_permission_code", sa.String(120), nullable=False),
        sa.Column("approver_scope", sa.String(32), nullable=False),
        sa.Column("department_id", sa.Uuid(native_uuid=False), nullable=True),
        sa.Column("rejection_behavior", sa.String(32), nullable=False),
        sa.CheckConstraint("sequence_number > 0", name="ck_workflow_step_positive_sequence"),
        sa.CheckConstraint("approver_permission_code IN ('approvals.approve.department', 'approvals.approve.finance')", name="ck_workflow_step_approver_permission"),
        sa.CheckConstraint("approver_scope IN ('ORGANIZATION', 'REQUEST_DEPARTMENT')", name="ck_workflow_step_approver_scope"),
        sa.CheckConstraint("(approver_permission_code = 'approvals.approve.department' AND approver_scope = 'REQUEST_DEPARTMENT') OR (approver_permission_code = 'approvals.approve.finance' AND approver_scope = 'ORGANIZATION')", name="ck_workflow_step_permission_scope_pair"),
        sa.CheckConstraint("approver_scope = 'REQUEST_DEPARTMENT' OR department_id IS NULL", name="ck_workflow_step_department_scope"),
        sa.CheckConstraint("rejection_behavior IN ('REJECT_REQUEST', 'RETURN_TO_REQUESTER')", name="ck_workflow_step_rejection_behavior"),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], name="fk_workflow_step_org", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["organization_id", "workflow_version_id"], ["workflow_versions.organization_id", "workflow_versions.id"], name="fk_workflow_step_version_same_org", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["organization_id", "department_id"], ["departments.organization_id", "departments.id"], name="fk_workflow_step_department_same_org", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["approver_permission_code"], ["permissions.code"], name="fk_workflow_step_permission", ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("organization_id", "workflow_version_id", "sequence_number", name="uq_workflow_step_sequence"),
        sa.UniqueConstraint("organization_id", "workflow_version_id", "id", name="uq_workflow_step_scope"),
        **TABLE_OPTIONS,
    )
    op.create_index("ix_workflow_step_org_permission", "workflow_steps", ["organization_id", "approver_permission_code"])
    op.create_index("ix_workflow_step_permission", "workflow_steps", ["approver_permission_code"])
    op.create_index("ix_workflow_step_org_department", "workflow_steps", ["organization_id", "department_id"])

    op.create_table(
        "workflow_runs",
        sa.Column("id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("organization_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("request_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("requester_membership_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("workflow_version_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("current_step_number", sa.Integer(), nullable=False),
        sa.Column("started_at", sa.DateTime(), nullable=False),
        sa.Column("closed_at", sa.DateTime(), nullable=True),
        sa.CheckConstraint("state IN ('ACTIVE', 'APPROVED', 'REJECTED', 'CANCELLED')", name="ck_workflow_run_state"),
        sa.CheckConstraint("current_step_number > 0", name="ck_workflow_run_positive_step"),
        sa.CheckConstraint("(state = 'ACTIVE' AND closed_at IS NULL) OR (state <> 'ACTIVE' AND closed_at IS NOT NULL)", name="ck_workflow_run_lifecycle"),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], name="fk_workflow_run_org", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["organization_id", "request_id", "requester_membership_id"], ["business_requests.organization_id", "business_requests.id", "business_requests.requester_membership_id"], name="fk_workflow_run_requester_request_same_org", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["organization_id", "workflow_version_id"], ["workflow_versions.organization_id", "workflow_versions.id"], name="fk_workflow_run_version_same_org", ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("organization_id", "request_id", name="uq_workflow_run_request"),
        sa.UniqueConstraint("organization_id", "id", name="uq_workflow_run_org_id"),
        sa.UniqueConstraint("organization_id", "id", "workflow_version_id", "requester_membership_id", name="uq_workflow_run_task_scope"),
        **TABLE_OPTIONS,
    )
    op.create_index("ix_workflow_run_org_state_started", "workflow_runs", ["organization_id", "state", "started_at"])
    op.create_index("ix_workflow_run_requester_scope", "workflow_runs", ["organization_id", "request_id", "requester_membership_id"])
    op.create_index("ix_workflow_run_version_scope", "workflow_runs", ["organization_id", "workflow_version_id"])

    op.create_table(
        "approval_tasks",
        sa.Column("id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("organization_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("workflow_run_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("workflow_version_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("step_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("requester_membership_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("decided_at", sa.DateTime(), nullable=True),
        sa.Column("cancelled_at", sa.DateTime(), nullable=True),
        sa.CheckConstraint("status IN ('PENDING', 'APPROVED', 'REJECTED', 'CANCELLED')", name="ck_approval_task_status"),
        sa.CheckConstraint("(status = 'PENDING' AND decided_at IS NULL AND cancelled_at IS NULL) OR (status IN ('APPROVED', 'REJECTED') AND decided_at IS NOT NULL AND cancelled_at IS NULL) OR (status = 'CANCELLED' AND decided_at IS NULL AND cancelled_at IS NOT NULL)", name="ck_approval_task_lifecycle"),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], name="fk_approval_task_org", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["organization_id", "workflow_run_id", "workflow_version_id", "requester_membership_id"], ["workflow_runs.organization_id", "workflow_runs.id", "workflow_runs.workflow_version_id", "workflow_runs.requester_membership_id"], name="fk_approval_task_run_version_requester_same_org", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["organization_id", "workflow_version_id", "step_id"], ["workflow_steps.organization_id", "workflow_steps.workflow_version_id", "workflow_steps.id"], name="fk_approval_task_step_same_version", ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("organization_id", "workflow_run_id", "step_id", name="uq_approval_task_run_step"),
        sa.UniqueConstraint("organization_id", "id", "requester_membership_id", name="uq_approval_task_candidate_scope"),
        sa.UniqueConstraint("organization_id", "id", name="uq_approval_task_org_id"),
        sa.UniqueConstraint("organization_id", "workflow_run_id", "id", name="uq_approval_task_run_id_scope"),
        **TABLE_OPTIONS,
    )
    op.create_index("ix_approval_task_org_status_created", "approval_tasks", ["organization_id", "status", "created_at"])
    op.create_index("ix_approval_task_org_run", "approval_tasks", ["organization_id", "workflow_run_id"])
    op.create_index("ix_approval_task_run_scope", "approval_tasks", ["organization_id", "workflow_run_id", "workflow_version_id", "requester_membership_id"])
    op.create_index("ix_approval_task_step_scope", "approval_tasks", ["organization_id", "workflow_version_id", "step_id"])

    op.create_table(
        "approval_task_candidates",
        sa.Column("organization_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("task_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("membership_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("requester_membership_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.CheckConstraint("membership_id <> requester_membership_id", name="ck_approval_candidate_not_requester"),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], name="fk_approval_candidate_org", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["organization_id", "task_id", "requester_membership_id"], ["approval_tasks.organization_id", "approval_tasks.id", "approval_tasks.requester_membership_id"], name="fk_approval_candidate_task_requester_same_org", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["organization_id", "membership_id"], ["organization_memberships.organization_id", "organization_memberships.id"], name="fk_approval_candidate_membership_same_org", ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("organization_id", "task_id", "membership_id"),
        **TABLE_OPTIONS,
    )
    op.create_index("ix_approval_candidate_org_member", "approval_task_candidates", ["organization_id", "membership_id"])
    op.create_index("ix_approval_candidate_task_requester", "approval_task_candidates", ["organization_id", "task_id", "requester_membership_id"])

    op.create_table(
        "approval_decisions",
        sa.Column("id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("organization_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("task_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("actor_membership_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("decision", sa.String(16), nullable=False),
        sa.Column("decided_at", sa.DateTime(), nullable=False),
        sa.CheckConstraint("decision IN ('APPROVED', 'REJECTED')", name="ck_approval_decision_value"),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], name="fk_approval_decision_org", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["organization_id", "task_id"], ["approval_tasks.organization_id", "approval_tasks.id"], name="fk_approval_decision_task_same_org", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["organization_id", "task_id", "actor_membership_id"], ["approval_task_candidates.organization_id", "approval_task_candidates.task_id", "approval_task_candidates.membership_id"], name="fk_approval_decision_candidate_same_org", ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("organization_id", "task_id", name="uq_approval_decision_task"),
        **TABLE_OPTIONS,
    )
    op.create_index("ix_approval_decision_org_actor", "approval_decisions", ["organization_id", "actor_membership_id"])

    op.create_table(
        "workflow_history",
        sa.Column("id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("organization_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("workflow_run_id", sa.Uuid(native_uuid=False), nullable=False),
        sa.Column("task_id", sa.Uuid(native_uuid=False), nullable=True),
        sa.Column("sequence_number", sa.Integer(), nullable=False),
        sa.Column("event_type", sa.String(24), nullable=False),
        sa.Column("actor_membership_id", sa.Uuid(native_uuid=False), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.CheckConstraint("event_type IN ('RUN_CREATED', 'TASK_CREATED', 'APPROVED', 'REJECTED', 'CANCELLED', 'COMPLETED')", name="ck_workflow_history_event_type"),
        sa.CheckConstraint("sequence_number > 0", name="ck_workflow_history_positive_sequence"),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], name="fk_workflow_history_org", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["organization_id", "workflow_run_id"], ["workflow_runs.organization_id", "workflow_runs.id"], name="fk_workflow_history_run_same_org", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["organization_id", "workflow_run_id", "task_id"], ["approval_tasks.organization_id", "approval_tasks.workflow_run_id", "approval_tasks.id"], name="fk_workflow_history_task_same_run", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["organization_id", "actor_membership_id"], ["organization_memberships.organization_id", "organization_memberships.id"], name="fk_workflow_history_actor_same_org", ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("organization_id", "workflow_run_id", "sequence_number", name="uq_workflow_history_sequence"),
        **TABLE_OPTIONS,
    )
    op.create_index("ix_workflow_history_org_run_time", "workflow_history", ["organization_id", "workflow_run_id", "created_at"])
    op.create_index("ix_workflow_history_org_run_task", "workflow_history", ["organization_id", "workflow_run_id", "task_id"])
    op.create_index("ix_workflow_history_org_actor", "workflow_history", ["organization_id", "actor_membership_id"])


def _seed_approver_permissions(bind) -> None:
    for code, description in APPROVER_PERMISSIONS:
        values = {"id": uuid4().hex, "code": code, "description": description}
        if bind.dialect.name == "mysql":
            bind.execute(sa.text(
                "INSERT INTO permissions (id, code, description) VALUES (:id, :code, :description) "
                "ON DUPLICATE KEY UPDATE code = VALUES(code)"
            ), values)
        else:
            bind.execute(sa.text(
                "INSERT INTO permissions (id, code, description) VALUES (:id, :code, :description) "
                "ON CONFLICT(code) DO NOTHING"
            ), values)


def _trigger_sql() -> list[str]:
    names = TRIGGERS
    return [
        f"""CREATE TRIGGER {names['workflow_version_update']} BEFORE UPDATE ON workflow_versions
        FOR EACH ROW BEGIN
          IF OLD.status = 'PUBLISHED' THEN
            SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Published workflow versions are immutable';
          END IF;
        END""",
        f"""CREATE TRIGGER {names['workflow_version_delete']} BEFORE DELETE ON workflow_versions
        FOR EACH ROW BEGIN
          IF OLD.status = 'PUBLISHED' THEN
            SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Published workflow versions are immutable';
          END IF;
        END""",
        f"""CREATE TRIGGER {names['workflow_step_insert']} BEFORE INSERT ON workflow_steps
        FOR EACH ROW BEGIN
          IF (SELECT status FROM workflow_versions WHERE organization_id = NEW.organization_id AND id = NEW.workflow_version_id) = 'PUBLISHED' THEN
            SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Published workflow steps are immutable';
          END IF;
        END""",
        f"""CREATE TRIGGER {names['workflow_step_update']} BEFORE UPDATE ON workflow_steps
        FOR EACH ROW BEGIN
          IF (SELECT status FROM workflow_versions WHERE organization_id = OLD.organization_id AND id = OLD.workflow_version_id) = 'PUBLISHED' THEN
            SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Published workflow steps are immutable';
          END IF;
          IF (SELECT status FROM workflow_versions WHERE organization_id = NEW.organization_id AND id = NEW.workflow_version_id) = 'PUBLISHED' THEN
            SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Published workflow steps are immutable';
          END IF;
        END""",
        f"""CREATE TRIGGER {names['workflow_step_delete']} BEFORE DELETE ON workflow_steps
        FOR EACH ROW BEGIN
          IF (SELECT status FROM workflow_versions WHERE organization_id = OLD.organization_id AND id = OLD.workflow_version_id) = 'PUBLISHED' THEN
            SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Published workflow steps are immutable';
          END IF;
        END""",
        f"CREATE TRIGGER {names['decision_update']} BEFORE UPDATE ON approval_decisions FOR EACH ROW BEGIN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Approval decisions are append-only'; END",
        f"CREATE TRIGGER {names['decision_delete']} BEFORE DELETE ON approval_decisions FOR EACH ROW BEGIN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Approval decisions are append-only'; END",
        f"CREATE TRIGGER {names['candidate_update']} BEFORE UPDATE ON approval_task_candidates FOR EACH ROW BEGIN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Approval candidate snapshots are append-only'; END",
        f"CREATE TRIGGER {names['candidate_delete']} BEFORE DELETE ON approval_task_candidates FOR EACH ROW BEGIN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Approval candidate snapshots are append-only'; END",
        f"CREATE TRIGGER {names['history_update']} BEFORE UPDATE ON workflow_history FOR EACH ROW BEGIN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Workflow history is append-only'; END",
        f"CREATE TRIGGER {names['history_delete']} BEFORE DELETE ON workflow_history FOR EACH ROW BEGIN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Workflow history is append-only'; END",
    ]


def _create_triggers() -> None:
    dialect = op.get_bind().dialect.name
    for sql in _trigger_sql():
        if dialect == "mysql":
            op.execute(sql)
        elif dialect == "sqlite":
            # SQLite trigger bodies use RAISE and do not accept MySQL SIGNAL.
            name = next(key for key, value in TRIGGERS.items() if value in sql)
            trigger_name = TRIGGERS[name]
            if name.startswith("workflow_version"):
                table = "workflow_versions"
                event_name = "UPDATE" if name.endswith("update") else "DELETE"
                when = "OLD.status = 'PUBLISHED'"
            elif name.startswith("workflow_step"):
                table = "workflow_steps"
                event_name = {"workflow_step_insert": "INSERT", "workflow_step_update": "UPDATE", "workflow_step_delete": "DELETE"}[name]
                ref = "NEW" if event_name == "INSERT" else "OLD"
                when = (
                    f"EXISTS (SELECT 1 FROM workflow_versions WHERE organization_id={ref}.organization_id "
                    f"AND id={ref}.workflow_version_id AND status='PUBLISHED')"
                ) if event_name != "UPDATE" else (
                    "EXISTS (SELECT 1 FROM workflow_versions WHERE organization_id=OLD.organization_id AND id=OLD.workflow_version_id AND status='PUBLISHED') "
                    "OR EXISTS (SELECT 1 FROM workflow_versions WHERE organization_id=NEW.organization_id AND id=NEW.workflow_version_id AND status='PUBLISHED')"
                )
            elif name.startswith("decision") or name.startswith("candidate") or name.startswith("history"):
                table = (
                    "approval_decisions" if name.startswith("decision")
                    else "approval_task_candidates" if name.startswith("candidate")
                    else "workflow_history"
                )
                event_name = "UPDATE" if name.endswith("update") else "DELETE"
                when = "1"
            op.execute(
                f"CREATE TRIGGER {trigger_name} BEFORE {event_name} ON {table} "
                f"WHEN {when} BEGIN SELECT RAISE(ABORT, 'Workflow record is immutable or append-only'); END"
            )
        else:
            raise RuntimeError(f"Workflow protection triggers do not support {dialect}.")


def upgrade() -> None:
    bind = op.get_bind()
    _preflight_trigger_privileges(bind)
    op.add_column("request_types", sa.Column("approval_required", sa.Boolean(), nullable=False, server_default=sa.false()))
    _expand_request_status_constraints()
    if bind.dialect.name == "sqlite":
        with op.batch_alter_table("business_requests", recreate="always") as batch:
            batch.create_unique_constraint(
                "uq_business_request_requester_scope",
                ["organization_id", "id", "requester_membership_id"],
            )
    else:
        op.create_unique_constraint(
            "uq_business_request_requester_scope", "business_requests",
            ["organization_id", "id", "requester_membership_id"],
        )
    _create_tables()
    _seed_approver_permissions(bind)
    _create_triggers()


def _assert_safe_downgrade(bind) -> None:
    for table_name in WORKFLOW_TABLES:
        if bind.execute(sa.text(f"SELECT 1 FROM {table_name} LIMIT 1")).first():
            raise RuntimeError(f"Downgrade stopped: {table_name} contains workflow history or configuration.")
    if bind.execute(sa.text("SELECT 1 FROM request_types WHERE approval_required = 1 LIMIT 1")).first():
        raise RuntimeError("Downgrade stopped: a request type requires approvals.")
    if bind.execute(sa.text(
        "SELECT 1 FROM business_requests WHERE status IN ('APPROVED', 'REJECTED') LIMIT 1"
    )).first():
        raise RuntimeError("Downgrade stopped: approved/rejected request status history would be lost.")
    if bind.execute(sa.text(
        "SELECT 1 FROM request_status_history WHERE to_status IN ('APPROVED', 'REJECTED') "
        "OR from_status IN ('APPROVED', 'REJECTED') LIMIT 1"
    )).first():
        raise RuntimeError("Downgrade stopped: approval request status history would be lost.")


def downgrade() -> None:
    bind = op.get_bind()
    _assert_safe_downgrade(bind)
    for name in reversed(tuple(TRIGGERS.values())):
        if bind.dialect.name == "mysql":
            op.execute(f"DROP TRIGGER IF EXISTS {name}")
        elif bind.dialect.name == "sqlite":
            op.execute(f"DROP TRIGGER IF EXISTS {name}")
        else:
            raise RuntimeError(f"Workflow trigger removal is unsupported for {bind.dialect.name}.")
    for table_name in reversed(WORKFLOW_TABLES):
        op.drop_table(table_name)
    if bind.dialect.name == "sqlite":
        with op.batch_alter_table("business_requests", recreate="always") as batch:
            batch.drop_constraint("uq_business_request_requester_scope", type_="unique")
    else:
        op.drop_constraint("uq_business_request_requester_scope", "business_requests", type_="unique")
    _shrink_request_status_constraints()
    op.drop_column("request_types", "approval_required")
    # Permission catalog entries are retained to avoid deleting grants that may
    # have been assigned after this revision.

