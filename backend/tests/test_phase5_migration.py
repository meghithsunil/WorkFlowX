"""Isolated migration tests for the Phase 5 request-management revision."""

from __future__ import annotations

import importlib.util
import unittest
from unittest.mock import Mock, patch
from pathlib import Path
from uuid import uuid4

from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, event, inspect, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

import app.models  # noqa: F401 - load existing shared metadata
from app.database.base import Base
from app.modules.access.models import Permission, Role
from app.modules.identity.models import User
from app.modules.organizations.models import Organization, OrganizationMembership
from app.modules.requests.models import RequestTemplate, RequestTemplateVersion, RequestType


_MIGRATION_PATH = (
    Path(__file__).parents[1]
    / "migrations"
    / "versions"
    / "f5a91c7d32e4_phase5_request_management.py"
)
_SPEC = importlib.util.spec_from_file_location("phase5_request_migration", _MIGRATION_PATH)
assert _SPEC is not None and _SPEC.loader is not None
MIGRATION = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(MIGRATION)

_PHASE6_MIGRATION_PATH = (
    Path(__file__).parents[1]
    / "migrations"
    / "versions"
    / "d4c7a18f9b62_phase6_workflow_foundation.py"
)
_PHASE6_SPEC = importlib.util.spec_from_file_location(
    "phase6_workflow_foundation_for_phase5_tests", _PHASE6_MIGRATION_PATH
)
assert _PHASE6_SPEC is not None and _PHASE6_SPEC.loader is not None
PHASE6_MIGRATION = importlib.util.module_from_spec(_PHASE6_SPEC)
_PHASE6_SPEC.loader.exec_module(PHASE6_MIGRATION)


class _FakeResult:
    def __init__(self, row=None, values=None) -> None:
        self._row = row
        self._values = values or []

    def one(self):
        return self._row

    def scalars(self):
        return self

    def all(self):
        return self._values


class _FakeMySQLBind:
    class _Dialect:
        name = "mysql"

    dialect = _Dialect()

    def __init__(self, *, log_bin=1, trust_creators=0, grants=None) -> None:
        self.log_bin = log_bin
        self.trust_creators = trust_creators
        self.grants = grants or []

    def execute(self, statement):
        sql = str(statement).upper()
        if "SELECT DATABASE()" in sql:
            return _FakeResult(("workflowx_migration_test", self.log_bin, self.trust_creators))
        if "SHOW GRANTS" in sql:
            return _FakeResult(values=self.grants)
        raise AssertionError(f"Unexpected preflight query: {sql}")


class Phase5MigrationPreflightTests(unittest.TestCase):
    def test_preflight_fails_before_any_migration_changes_when_super_is_missing(self) -> None:
        bind = _FakeMySQLBind(
            log_bin=1,
            trust_creators=0,
            grants=[
                "GRANT ALL PRIVILEGES ON `workflowx_migration_test`.* TO `migration`@`localhost`"
            ],
        )
        create_tables = Mock()
        seed_permissions = Mock()
        create_triggers = Mock()
        with (
            patch.object(MIGRATION.op, "get_bind", return_value=bind),
            patch.object(MIGRATION, "_create_tables", create_tables),
            patch.object(MIGRATION, "_seed_permissions_and_owner_grants", seed_permissions),
            patch.object(MIGRATION, "_create_immutability_triggers", create_triggers),
        ):
            with self.assertRaisesRegex(
                RuntimeError,
                "failed before any schema or permission changes.*global SUPER",
            ):
                MIGRATION.upgrade()

        create_tables.assert_not_called()
        seed_permissions.assert_not_called()
        create_triggers.assert_not_called()

    def test_preflight_fails_before_changes_when_trigger_privilege_is_missing(self) -> None:
        bind = _FakeMySQLBind(
            log_bin=0,
            trust_creators=0,
            grants=["GRANT SELECT, INSERT, UPDATE, DELETE ON `workflowx_migration_test`.* TO `migration`@`localhost`"],
        )
        with patch.object(MIGRATION.op, "get_bind", return_value=bind), patch.object(
            MIGRATION, "_create_tables"
        ) as create_tables:
            with self.assertRaisesRegex(RuntimeError, "TRIGGER on schema"):
                MIGRATION.upgrade()
        create_tables.assert_not_called()

    def test_preflight_respects_partial_revoke_for_target_schema(self) -> None:
        bind = _FakeMySQLBind(
            log_bin=1,
            trust_creators=0,
            grants=[
                "GRANT TRIGGER ON *.* TO `migration`@`localhost`",
                "GRANT SUPER ON *.* TO `migration`@`localhost`",
                "REVOKE SUPER ON `workflowx_migration_test`.* FROM `migration`@`localhost`",
            ],
        )
        with self.assertRaisesRegex(RuntimeError, "global SUPER"):
            MIGRATION._preflight_immutability_triggers(bind)

    def test_preflight_accepts_required_trigger_and_global_super_grants(self) -> None:
        bind = _FakeMySQLBind(
            log_bin=1,
            trust_creators=0,
            grants=[
                "GRANT TRIGGER ON `workflowx_migration_test`.* TO `migration`@`localhost`",
                "GRANT SUPER ON *.* TO `migration`@`localhost`",
            ],
        )
        MIGRATION._preflight_immutability_triggers(bind)

    def test_preflight_does_not_require_super_when_binary_log_trust_is_enabled(self) -> None:
        bind = _FakeMySQLBind(
            log_bin=1,
            trust_creators=1,
            grants=[
                "GRANT TRIGGER ON `workflowx_migration_test`.* TO `migration`@`localhost`"
            ],
        )
        MIGRATION._preflight_immutability_triggers(bind)

    def test_upgrade_runs_schema_and_seed_steps_only_after_successful_preflight(self) -> None:
        bind = _FakeMySQLBind(
            log_bin=1,
            trust_creators=0,
            grants=[
                "GRANT TRIGGER ON `workflowx_migration_test`.* TO `migration`@`localhost`",
                "GRANT SUPER ON *.* TO `migration`@`localhost`",
            ],
        )
        steps = []
        with (
            patch.object(MIGRATION.op, "get_bind", return_value=bind),
            patch.object(MIGRATION, "_create_tables", side_effect=lambda: steps.append("tables")),
            patch.object(
                MIGRATION,
                "_seed_permissions_and_owner_grants",
                side_effect=lambda _bind: steps.append("permissions"),
            ),
            patch.object(
                MIGRATION,
                "_create_immutability_triggers",
                side_effect=lambda _bind: steps.append("triggers"),
            ),
        ):
            MIGRATION.upgrade()
        self.assertEqual(steps, ["tables", "permissions", "triggers"])

    def test_preflight_rejects_unsupported_database_dialect(self) -> None:
        bind = Mock()
        bind.dialect.name = "postgresql"
        with self.assertRaisesRegex(RuntimeError, "does not support postgresql"):
            MIGRATION._preflight_immutability_triggers(bind)


class Phase5MigrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = create_engine("sqlite+pysqlite:///:memory:")

        @event.listens_for(self.engine, "connect")
        def _foreign_keys_on(connection, _record) -> None:
            cursor = connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

        old_tables = [
            table for name, table in Base.metadata.tables.items()
            if name not in (
                set(MIGRATION.REQUEST_TABLES) | set(PHASE6_MIGRATION.WORKFLOW_TABLES)
            )
        ]
        Base.metadata.create_all(self.engine, tables=old_tables)
        self.connection = self.engine.connect()
        self.operation_context = Operations.context(
            MigrationContext.configure(self.connection)
        )
        self.operation_context.__enter__()
        self.session = Session(bind=self.connection)

    def tearDown(self) -> None:
        self.session.close()
        self.operation_context.__exit__(None, None, None)
        self.connection.close()
        self.engine.dispose()

    def _owner_fixture(self) -> tuple[Organization, Role, Role]:
        org = Organization(
            id=uuid4(), name="Migration Owner", slug=f"migration-{uuid4().hex[:12]}"
        )
        owner = Role(
            id=uuid4(), organization_id=org.id, name="Owner", is_system=True
        )
        custom = Role(
            id=uuid4(), organization_id=org.id, name="Custom", is_system=False
        )
        self.session.add_all([org, owner, custom])
        self.session.commit()
        return org, owner, custom

    def _upgrade(self) -> None:
        MIGRATION.upgrade()
        self.session.expire_all()

    def _upgrade_through_phase6_for_current_orm(self) -> None:
        """Keep the Phase 5 migration, then add the schema current ORM expects."""
        self.connection.exec_driver_sql("PRAGMA foreign_keys=OFF")
        self.connection.commit()
        PHASE6_MIGRATION.upgrade()
        self.connection.commit()
        self.connection.exec_driver_sql("PRAGMA foreign_keys=ON")
        self.connection.commit()
        self.session.expire_all()

    def test_upgrade_creates_tables_and_idempotently_backfills_owner_permissions(self) -> None:
        _org, owner, custom = self._owner_fixture()
        first_code, first_description = MIGRATION.REQUEST_PERMISSIONS[0]
        existing_permission = Permission(
            id=uuid4(), code=first_code, description=first_description
        )
        self.session.add(existing_permission)
        self.session.commit()

        self._upgrade()

        inspector = inspect(self.connection)
        self.assertTrue(set(MIGRATION.REQUEST_TABLES).issubset(inspector.get_table_names()))
        codes = set(self.session.scalars(select(Permission.code)))
        self.assertTrue(set(MIGRATION.REQUEST_PERMISSION_CODES).issubset(codes))
        self.assertEqual(
            self.session.scalar(
                select(Permission.id).where(Permission.code == first_code)
            ),
            existing_permission.id,
        )
        owner_codes = set(
            self.session.scalars(
                select(Permission.code)
                .join(Role.permissions)
                .where(Role.id == owner.id)
            )
        )
        custom_codes = set(
            self.session.scalars(
                select(Permission.code)
                .join(Role.permissions)
                .where(Role.id == custom.id)
            )
        )
        self.assertTrue(set(MIGRATION.REQUEST_PERMISSION_CODES).issubset(owner_codes))
        self.assertFalse(custom_codes)
        MIGRATION._seed_permissions_and_owner_grants(self.connection)
        self.session.expire_all()
        self.assertEqual(
            self.session.scalar(
                text("SELECT COUNT(*) FROM permissions WHERE code = :code")
                .bindparams(code=first_code)
            ),
            1,
        )

    def test_sqlite_database_triggers_protect_published_template_versions(self) -> None:
        self._owner_fixture()
        self._upgrade()
        phase5_columns = {
            column["name"] for column in inspect(self.connection).get_columns("request_types")
        }
        self.assertNotIn("approval_required", phase5_columns)
        # Phase 5 migration behavior is tested above and here; upgrade the
        # isolated schema to Phase 6 so current ORM inserts match its columns.
        self._upgrade_through_phase6_for_current_orm()
        phase6_columns = {
            column["name"] for column in inspect(self.connection).get_columns("request_types")
        }
        self.assertIn("approval_required", phase6_columns)
        org = self.session.scalar(select(Organization))
        user = User(
            id=uuid4(), email=f"{uuid4().hex}@migration.test",
            password_hash="test-only-hash", display_name="Migration Test",
        )
        membership = OrganizationMembership(
            id=uuid4(), organization_id=org.id, user_id=user.id, status="active"
        )
        request_type = RequestType(
            id=uuid4(), organization_id=org.id, code="test", name="Test"
        )
        template = RequestTemplate(
            id=uuid4(), organization_id=org.id, request_type_id=request_type.id,
            slug="test", name="Test template",
        )
        version = RequestTemplateVersion(
            id=uuid4(), organization_id=org.id, template_id=template.id,
            version_number=1, form_definition={"type": "object"}, status="DRAFT",
            created_by_membership_id=membership.id,
        )
        self.session.add_all([user, membership, request_type, template, version])
        self.session.commit()

        self.connection.execute(
            text(
                "UPDATE request_template_versions SET status='PUBLISHED', "
                "published_at=CURRENT_TIMESTAMP WHERE id=:id"
            ),
            {"id": version.id.hex},
        )
        self.connection.commit()
        with self.assertRaises(DBAPIError):
            self.connection.execute(
                text("UPDATE request_template_versions SET version_number=2 WHERE id=:id"),
                {"id": version.id.hex},
            )
        self.connection.rollback()
        with self.assertRaises(DBAPIError):
            self.connection.execute(
                text("DELETE FROM request_template_versions WHERE id=:id"),
                {"id": version.id.hex},
            )
        self.connection.rollback()

    def test_downgrade_refuses_request_data_and_keeps_schema_intact(self) -> None:
        org, _owner, _custom = self._owner_fixture()
        self._upgrade()
        # Keep this fixture on the Phase 5 schema: Phase 6's
        # approval_required column must not be assumed by this test.
        phase5_columns = {
            column["name"] for column in inspect(self.connection).get_columns("request_types")
        }
        self.assertNotIn("approval_required", phase5_columns)
        now = "2026-01-01 00:00:00"
        self.connection.execute(
            text(
                "INSERT INTO request_types "
                "(id, organization_id, code, name, is_active, created_at, updated_at) "
                "VALUES (:id, :organization_id, 'retained', 'Retained', 1, :now, :now)"
            ),
            {"id": uuid4().hex, "organization_id": org.id.hex, "now": now},
        )
        self.connection.commit()

        with self.assertRaisesRegex(RuntimeError, "request_types contains"):
            MIGRATION.downgrade()
        self.assertTrue(set(MIGRATION.REQUEST_TABLES).issubset(inspect(self.connection).get_table_names()))

    def test_downgrade_refuses_unsafe_permission_assignment(self) -> None:
        _org, _owner, custom = self._owner_fixture()
        self._upgrade()
        permission = self.session.scalar(
            select(Permission).where(
                Permission.code == MIGRATION.REQUEST_PERMISSION_CODES[0]
            )
        )
        custom.permissions.append(permission)
        self.session.commit()

        with self.assertRaisesRegex(RuntimeError, "non-Owner role"):
            MIGRATION.downgrade()
        self.assertTrue(set(MIGRATION.REQUEST_TABLES).issubset(inspect(self.connection).get_table_names()))

    def test_empty_downgrade_removes_request_schema_but_retains_catalog(self) -> None:
        _org, _owner, _custom = self._owner_fixture()
        self._upgrade()
        MIGRATION.downgrade()
        table_names = set(inspect(self.connection).get_table_names())
        self.assertFalse(set(MIGRATION.REQUEST_TABLES) & table_names)
        self.assertIn("permissions", table_names)
        trigger_names = {
            row[0]
            for row in self.connection.execute(
                text("SELECT name FROM sqlite_master WHERE type='trigger'")
            )
        }
        self.assertNotIn(MIGRATION.UPDATE_TRIGGER, trigger_names)
        self.assertNotIn(MIGRATION.DELETE_TRIGGER, trigger_names)


if __name__ == "__main__":
    unittest.main()
