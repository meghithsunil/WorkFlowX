"""Isolated SQLite migration tests for the Phase 6 workflow foundation."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, event, inspect, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

import app.models  # noqa: F401
from app.database.base import Base
from app.modules.access.models import Permission
from app.modules.identity.models import User
from app.modules.organizations.models import Organization, OrganizationMembership
from app.modules.requests.models import RequestType
from app.modules.workflows.models import WorkflowDefinition, WorkflowStep, WorkflowVersion


MIGRATIONS = Path(__file__).parents[1] / "migrations" / "versions"


def _load_revision(name: str, module_name: str):
    spec = importlib.util.spec_from_file_location(module_name, MIGRATIONS / name)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


PHASE5 = _load_revision("f5a91c7d32e4_phase5_request_management.py", "phase5_parent_for_phase6_tests")
MIGRATION = _load_revision(
    "d4c7a18f9b62_phase6_workflow_foundation.py", "phase6_workflow_migration_test"
)


class _PreflightResult:
    def __init__(self, row=None, values=()):
        self._row = row
        self._values = values

    def one(self):
        return self._row

    def scalars(self):
        return iter(self._values)

    def all(self):
        return list(self._values)


class _MySQLPreflightBind:
    class _Dialect:
        name = "mysql"

    dialect = _Dialect()

    def __init__(self, *, grants, log_bin=1, trust=0, grants_error=None):
        self.grants = grants
        self.log_bin = log_bin
        self.trust = trust
        self.grants_error = grants_error

    def execute(self, statement):
        sql = str(statement).upper()
        if "SELECT DATABASE()" in sql:
            return _PreflightResult(("workflowx_phase6_test", self.log_bin, self.trust))
        if "SHOW GRANTS" in sql:
            if self.grants_error is not None:
                raise self.grants_error
            return _PreflightResult(values=self.grants)
        raise AssertionError(f"Unexpected preflight statement: {sql}")


class Phase6WorkflowMigrationTests:
    @pytest.fixture(autouse=True)
    def setup_migrated_schema(self):
        self.engine = create_engine("sqlite+pysqlite:///:memory:")

        @event.listens_for(self.engine, "connect")
        def _foreign_keys_on(connection, _record):
            cursor = connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

        excluded = set(PHASE5.REQUEST_TABLES) | set(MIGRATION.WORKFLOW_TABLES)
        base_tables = [table for name, table in Base.metadata.tables.items() if name not in excluded]
        Base.metadata.create_all(self.engine, tables=base_tables)
        self.connection = self.engine.connect()
        self.connection.exec_driver_sql("PRAGMA foreign_keys=OFF")
        self.connection.commit()
        self.operations = Operations.context(MigrationContext.configure(self.connection))
        self.operations.__enter__()
        PHASE5._create_tables()
        PHASE5._seed_permissions_and_owner_grants(self.connection)
        PHASE5._create_immutability_triggers()
        self.connection.commit()
        MIGRATION.upgrade()
        self.connection.commit()
        self.connection.exec_driver_sql("PRAGMA foreign_keys=ON")
        self.connection.commit()
        yield
        self.operations.__exit__(None, None, None)
        self.connection.close()
        self.engine.dispose()

    def test_revision_chain_tables_defaults_permissions_and_tenant_constraints(self):
        assert MIGRATION.revision == "d4c7a18f9b62"
        assert MIGRATION.down_revision == "f5a91c7d32e4"
        inspector = inspect(self.connection)
        assert set(MIGRATION.WORKFLOW_TABLES).issubset(set(inspector.get_table_names()))
        assert "approval_required" in {
            column["name"] for column in inspector.get_columns("request_types")
        }
        default = next(
            column["default"] for column in inspector.get_columns("request_types")
            if column["name"] == "approval_required"
        )
        assert str(default).strip("()'") in {"0", "false", "False"}
        permission_codes = set(self.connection.execute(text("SELECT code FROM permissions")).scalars())
        assert set(PHASE5.REQUEST_PERMISSION_CODES).issubset(permission_codes)
        assert {code for code, _description in MIGRATION.APPROVER_PERMISSIONS}.issubset(permission_codes)
        fk_names = {
            fk["name"] for table in MIGRATION.WORKFLOW_TABLES
            for fk in inspector.get_foreign_keys(table)
        }
        assert "fk_approval_candidate_membership_same_org" in fk_names
        assert "fk_approval_task_step_same_version" in fk_names
        checks = {
            constraint["name"] for table in MIGRATION.WORKFLOW_TABLES
            for constraint in inspector.get_check_constraints(table)
        }
        assert "ck_approval_candidate_not_requester" in checks
        assert "ck_workflow_step_permission_scope_pair" in checks
        foreign_key_errors = self.connection.exec_driver_sql("PRAGMA foreign_key_check").all()
        assert foreign_key_errors == []

    def test_phase6_triggers_allow_draft_edits_and_reject_published_edits(self):
        org = Organization(
            name="Trigger tenant", slug=f"trigger-{uuid4().hex[:10]}",
            status="active", is_active=True,
        )
        user = User(
            email=f"trigger-{uuid4().hex}@example.test", password_hash="test-hash",
            display_name="Trigger actor",
        )
        self.connection.commit()
        with Session(self.connection, expire_on_commit=False) as db:
            db.add_all([org, user])
            db.flush()
            membership = OrganizationMembership(
                organization_id=org.id, user_id=user.id, status="active"
            )
            request_type = RequestType(
                organization_id=org.id, code="trigger", name="Trigger"
            )
            permission = db.scalar(select(Permission).where(
                Permission.code == "approvals.approve.department"
            ))
            definition = WorkflowDefinition(
                organization_id=org.id, request_type_id=request_type.id,
                code="sequence", name="Sequence",
            )
            db.add_all([membership, request_type, definition])
            db.flush()
            draft = WorkflowVersion(
                organization_id=org.id, workflow_definition_id=definition.id,
                version_number=1, status="DRAFT", created_by_membership_id=membership.id,
            )
            db.add(draft)
            db.flush()
            step = WorkflowStep(
                organization_id=org.id, workflow_version_id=draft.id,
                sequence_number=1, label="Draft step",
                approver_permission_code=permission.code,
                approver_scope="REQUEST_DEPARTMENT", rejection_behavior="REJECT_REQUEST",
            )
            published_without_steps = WorkflowVersion(
                organization_id=org.id, workflow_definition_id=definition.id,
                version_number=2, status="DRAFT", created_by_membership_id=membership.id,
            )
            db.add_all([step, published_without_steps])
            db.commit()
            draft_id, step_id = draft.id.hex, step.id.hex
            published_id = published_without_steps.id.hex

        self.connection.execute(
            text("UPDATE workflow_steps SET label='Draft edited' WHERE id=:id"),
            {"id": step_id},
        )
        self.connection.execute(
            text("UPDATE workflow_versions SET version_number=3 WHERE id=:id"),
            {"id": draft_id},
        )
        self.connection.commit()

        self.connection.execute(
            text("UPDATE workflow_versions SET status='PUBLISHED', published_at=CURRENT_TIMESTAMP WHERE id=:id"),
            {"id": draft_id},
        )
        self.connection.execute(
            text("UPDATE workflow_versions SET status='PUBLISHED', published_at=CURRENT_TIMESTAMP WHERE id=:id"),
            {"id": published_id},
        )
        self.connection.commit()
        with pytest.raises(DBAPIError):
            self.connection.execute(
                text("UPDATE workflow_versions SET version_number=4 WHERE id=:id"),
                {"id": draft_id},
            )
        self.connection.rollback()
        with pytest.raises(DBAPIError):
            self.connection.execute(
                text("UPDATE workflow_steps SET label='Published edit' WHERE id=:id"),
                {"id": step_id},
            )
        self.connection.rollback()
        with pytest.raises(DBAPIError):
            self.connection.execute(
                text("DELETE FROM workflow_versions WHERE id=:id"),
                {"id": published_id},
            )
        self.connection.rollback()

    def test_downgrade_guard_refuses_workflow_data_without_dropping_anything(self):
        definition = WorkflowDefinition(
            organization_id=uuid4(), request_type_id=uuid4(),
            code="unused", name="unused",
        )
        # A deterministic fake stops at the first data-bearing workflow table;
        # this test does not invoke downgrade or destructive operations.
        class _HasWorkflowData:
            dialect = type("Dialect", (), {"name": "sqlite"})()

            def execute(self, statement):
                sql = str(statement)
                assert "SELECT 1 FROM workflow_definitions LIMIT 1" in sql
                return type("Result", (), {"first": lambda _self: (1,)})()

        with pytest.raises(RuntimeError, match="workflow_definitions contains"):
            MIGRATION._assert_safe_downgrade(_HasWorkflowData())


def test_mysql_trigger_preflight_checks_trigger_and_conditional_super():
    with pytest.raises(RuntimeError, match="TRIGGER on"):
        MIGRATION._preflight_trigger_privileges(_MySQLPreflightBind(grants=[]))
    schema_trigger = ["GRANT TRIGGER ON `workflowx_phase6_test`.* TO `migration`@`localhost`"]
    with pytest.raises(RuntimeError, match="global SUPER"):
        MIGRATION._preflight_trigger_privileges(_MySQLPreflightBind(grants=schema_trigger))
    MIGRATION._preflight_trigger_privileges(_MySQLPreflightBind(
        grants=schema_trigger, log_bin=1, trust=1
    ))


def test_mysql_trigger_preflight_rejects_schema_revoked_global_super():
    # MySQL partial revokes can coexist with a global grant. Trigger creation
    # must not proceed when the effective SUPER privilege is revoked for the
    # selected schema while binary logging is on and trust is disabled.
    grants = [
        "GRANT SUPER ON *.* TO `migration`@`localhost`",
        "GRANT TRIGGER ON `workflowx_phase6_test`.* TO `migration`@`localhost`",
        "REVOKE SUPER ON `workflowx_phase6_test`.* FROM `migration`@`localhost`",
    ]
    with pytest.raises(RuntimeError, match="global SUPER"):
        MIGRATION._preflight_trigger_privileges(_MySQLPreflightBind(grants=grants))


def test_mysql_trigger_preflight_fails_closed_when_show_grants_is_unavailable():
    bind = _MySQLPreflightBind(
        grants=[], grants_error=RuntimeError("SHOW GRANTS denied")
    )
    with pytest.raises(RuntimeError, match="could not inspect SHOW GRANTS"):
        MIGRATION._preflight_trigger_privileges(bind)
