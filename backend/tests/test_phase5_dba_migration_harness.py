"""No-credential unit tests for DBA migration connection and harness safety."""

from __future__ import annotations

import importlib.util
from collections import namedtuple
from contextlib import chdir, nullcontext, redirect_stderr, redirect_stdout
from datetime import UTC, datetime
from dataclasses import replace
from io import StringIO
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import Mock, patch

from alembic import context as alembic_context
from sqlalchemy.exc import InvalidRequestError


BACKEND_ROOT = Path(__file__).parents[1]
HARNESS_PATH = BACKEND_ROOT / "scripts" / "run_phase5_clean_mysql_verification.py"
HARNESS_SPEC = importlib.util.spec_from_file_location("phase5_dba_harness_test", HARNESS_PATH)
assert HARNESS_SPEC is not None and HARNESS_SPEC.loader is not None
HARNESS = importlib.util.module_from_spec(HARNESS_SPEC)
sys.modules[HARNESS_SPEC.name] = HARNESS
HARNESS_SPEC.loader.exec_module(HARNESS)


class _ScalarResult:
    def __init__(self, value) -> None:
        self.value = value

    def scalar_one(self):
        return self.value

    def scalar_one_or_none(self):
        return self.value


class _SchemaLookupConnection:
    def __init__(self, *, current_database=None, existing_database=None) -> None:
        self.current_database = current_database
        self.existing_database = existing_database
        self.statements = []

    def execute(self, statement, params=None):
        sql = str(statement)
        self.statements.append((sql, params))
        if "SELECT DATABASE()" in sql:
            return _ScalarResult(self.current_database)
        if "information_schema.schemata" in sql:
            return _ScalarResult(self.existing_database)
        raise AssertionError(f"Unexpected safety-check query: {sql}")


class _IdentityResult:
    def one(self):
        return (
            None,
            "8.0.46",
            "workflowx-mysql-test",
            3306,
            "123e4567-e89b-12d3-a456-426614174000",
        )


class _IdentityConnection:
    def __init__(self) -> None:
        self.statement = None

    def execute(self, statement):
        self.statement = str(statement)
        return _IdentityResult()


class _FakeTransaction:
    def __init__(self, connection) -> None:
        self.connection = connection

    def __enter__(self):
        if self.connection.in_transaction():
            raise InvalidRequestError("This connection has already initialized a transaction")
        self.connection.active_transaction = True
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        self.connection.active_transaction = False
        return False


class _AutobeginConnection:
    """Small connection fake that models SQLAlchemy's implicit transaction start."""

    def __init__(self) -> None:
        self.active_transaction = False
        self.statements = []

    def in_transaction(self) -> bool:
        return self.active_transaction

    def begin(self):
        return _FakeTransaction(self)

    def execute(self, statement, params=None):
        if not self.active_transaction:
            self.active_transaction = True
        sql = str(statement)
        self.statements.append(sql)
        if "SELECT COUNT(*) FROM roles" in sql:
            return _ScalarResult(0)
        return _ScalarResult(None)

    def rollback(self) -> None:
        self.active_transaction = False


class DBAHarnessSafetyTests(unittest.TestCase):
    def _approved_identity(self):
        return HARNESS.ApprovedMySQLIdentity(
            endpoint_host="127.0.0.1",
            endpoint_port=3307,
            server_hostname="workflowx-mysql-test",
            server_port=3306,
            server_uuid="123e4567-e89b-12d3-a456-426614174000",
            version="8.0.46",
        )

    def _actual_identity(self):
        return HARNESS.ActualMySQLIdentity(
            selected_database=None,
            version="8.0.46",
            hostname="workflowx-mysql-test",
            port=3306,
            server_uuid="123e4567-e89b-12d3-a456-426614174000",
        )

    def test_identity_configuration_is_required_and_contains_no_defaults(self) -> None:
        with self.assertRaisesRegex(HARNESS.VerificationStop, "Approved MySQL test-server identity is incomplete"):
            HARNESS.load_approved_mysql_identity(environ={})

    def test_identity_configuration_loads_reviewed_values(self) -> None:
        values = {
            "WORKFLOWX_APPROVED_MYSQL_TEST_HOST": "127.0.0.1",
            "WORKFLOWX_APPROVED_MYSQL_TEST_PORT": "3307",
            "WORKFLOWX_APPROVED_MYSQL_TEST_SERVER_HOSTNAME": "workflowx-mysql-test",
            "WORKFLOWX_APPROVED_MYSQL_TEST_SERVER_PORT": "3306",
            "WORKFLOWX_APPROVED_MYSQL_TEST_SERVER_UUID": "123e4567-e89b-12d3-a456-426614174000",
            "WORKFLOWX_APPROVED_MYSQL_TEST_VERSION": "8.0.46",
        }
        identity = HARNESS.load_approved_mysql_identity(environ=values)
        self.assertEqual(identity, self._approved_identity())

    def test_approved_identity_rejects_non_required_mysql_version(self) -> None:
        values = {
            "WORKFLOWX_APPROVED_MYSQL_TEST_HOST": "127.0.0.1",
            "WORKFLOWX_APPROVED_MYSQL_TEST_PORT": "3307",
            "WORKFLOWX_APPROVED_MYSQL_TEST_SERVER_HOSTNAME": "workflowx-mysql-test",
            "WORKFLOWX_APPROVED_MYSQL_TEST_SERVER_PORT": "3306",
            "WORKFLOWX_APPROVED_MYSQL_TEST_SERVER_UUID": "123e4567-e89b-12d3-a456-426614174000",
            "WORKFLOWX_APPROVED_MYSQL_TEST_VERSION": "8.0.45",
        }
        with self.assertRaisesRegex(HARNESS.VerificationStop, "must be 8.0.46"):
            HARNESS.load_approved_mysql_identity(environ=values)

    def test_requested_host_and_port_must_match_approved_endpoint(self) -> None:
        approved = self._approved_identity()
        HARNESS.validate_requested_endpoint("127.0.0.1", 3307, approved)
        with self.assertRaisesRegex(HARNESS.VerificationStop, "host or port"):
            HARNESS.validate_requested_endpoint("production.example", 3307, approved)
        with self.assertRaisesRegex(HARNESS.VerificationStop, "host or port"):
            HARNESS.validate_requested_endpoint("127.0.0.1", 3306, approved)

    def test_reported_server_identity_must_match_host_port_version_and_uuid(self) -> None:
        approved = self._approved_identity()
        HARNESS.verify_mysql_identity(self._actual_identity(), approved)
        mismatches = (
            replace(self._actual_identity(), hostname="workflowx-production"),
            replace(self._actual_identity(), port=3307),
            replace(self._actual_identity(), version="8.0.45"),
            replace(self._actual_identity(), server_uuid="aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"),
        )
        for actual in mismatches:
            with self.subTest(actual=actual), self.assertRaises(HARNESS.VerificationStop):
                HARNESS.verify_mysql_identity(actual, approved)

    def test_actual_identity_query_reads_unselected_schema_and_all_server_markers(self) -> None:
        connection = _IdentityConnection()
        actual = HARNESS.read_actual_mysql_identity(connection)
        self.assertIsNone(actual.selected_database)
        self.assertEqual(actual.version, "8.0.46")
        self.assertIn("DATABASE()", connection.statement)
        self.assertIn("VERSION()", connection.statement)
        self.assertIn("@@hostname", connection.statement)
        self.assertIn("@@port", connection.statement)
        self.assertIn("@@server_uuid", connection.statement)

    def test_missing_server_uuid_or_selected_database_is_rejected(self) -> None:
        approved = self._approved_identity()
        for actual in (
            replace(self._actual_identity(), server_uuid=""),
            replace(self._actual_identity(), selected_database="workflowx_db"),
        ):
            with self.subTest(actual=actual), self.assertRaises(HARNESS.VerificationStop):
                HARNESS.verify_mysql_identity(actual, approved)

    def test_generated_database_name_is_unique_and_valid(self) -> None:
        fixed_time = datetime(2026, 12, 14, 10, 11, 12, tzinfo=UTC)
        first = HARNESS.generate_database_name(now=fixed_time, suffix="a1b2c3d4e5")
        second = HARNESS.generate_database_name(now=fixed_time, suffix="f1e2d3c4b5")
        self.assertNotEqual(first, second)
        HARNESS.validate_database_name(first)
        self.assertRegex(first, r"^workflowx_p5_clean_20261214_101112_[a-f0-9]{10}$")

    def test_protected_and_malformed_database_names_are_rejected(self) -> None:
        for name in HARNESS.PROTECTED_DATABASE_NAMES:
            with self.subTest(name=name), self.assertRaises(HARNESS.VerificationStop):
                HARNESS.validate_database_name(name)
        for name in ("workflowx;DROP DATABASE x", "1bad", "x" * 65, "other-db"):
            with self.subTest(name=name), self.assertRaises(HARNESS.VerificationStop):
                HARNESS.validate_database_name(name)

    def test_existing_database_stops_before_any_creation_operation(self) -> None:
        database_name = "workflowx_p5_clean_20261214_101112_a1b2c3d4e5"
        connection = _SchemaLookupConnection(existing_database=database_name)
        with self.assertRaisesRegex(HARNESS.VerificationStop, "already exists"):
            HARNESS.assert_database_absent(connection, database_name)
        self.assertEqual(len(connection.statements), 2)
        self.assertTrue(all("CREATE DATABASE" not in sql.upper() for sql, _ in connection.statements))

    def test_selected_existing_database_stops_before_schema_lookup(self) -> None:
        database_name = "workflowx_p5_clean_20261214_101112_a1b2c3d4e5"
        connection = _SchemaLookupConnection(current_database="workflowx_db")
        with self.assertRaisesRegex(HARNESS.VerificationStop, "already selected"):
            HARNESS.assert_database_absent(connection, database_name)
        self.assertEqual(len(connection.statements), 1)

    def test_database_creation_statement_uses_utf8mb4_and_validated_name(self) -> None:
        statement = HARNESS.create_database_sql(
            "workflowx_p5_clean_20261214_101112_a1b2c3d4e5"
        )
        self.assertIn("CHARACTER SET utf8mb4", statement)
        self.assertIn("COLLATE utf8mb4_0900_ai_ci", statement)

    def test_owner_fixture_query_autobegin_does_not_nest_fixture_transaction(self) -> None:
        connection = _AutobeginConnection()

        # This is the failure mode from the old implementation: a SELECT
        # starts an implicit transaction, so starting an explicit one fails.
        connection.execute(
            "SELECT COUNT(*) FROM roles WHERE name = 'Owner' AND is_system = 1"
        )
        with self.assertRaises(InvalidRequestError):
            with connection.begin():
                pass
        connection.rollback()

        fixture = HARNESS._insert_owner_fixture(connection)

        self.assertTrue(fixture["organization_id"])
        self.assertEqual(
            sum(statement.startswith("INSERT INTO") for statement in connection.statements),
            4,
        )
        self.assertFalse(connection.in_transaction())

    def test_table_storage_check_handles_mysql_uppercase_information_schema_keys(self) -> None:
        MySQLTableRow = namedtuple(
            "MySQLTableRow", ("TABLE_NAME", "ENGINE", "TABLE_COLLATION")
        )
        rows = [
            MySQLTableRow(f"app_table_{index}", "InnoDB", "utf8mb4_0900_ai_ci")
            for index in range(20)
        ]

        # PyMySQL exposes INFORMATION_SCHEMA's uppercase field names, so
        # attribute access via row.engine / row.table_collation is not portable.
        HARNESS._assert_innodb_utf8mb4(rows)

        rows[0] = MySQLTableRow("app_table_0", "MyISAM", "utf8mb4_0900_ai_ci")
        with self.assertRaisesRegex(HARNESS.VerificationStop, "InnoDB/utf8mb4"):
            HARNESS._assert_innodb_utf8mb4(rows)

    def test_trigger_metadata_handles_mysql_uppercase_information_schema_keys(self) -> None:
        MySQLTriggerRow = namedtuple(
            "MySQLTriggerRow",
            ("TRIGGER_NAME", "EVENT_MANIPULATION", "ACTION_TIMING", "EVENT_OBJECT_TABLE"),
        )
        rows = [
            MySQLTriggerRow(
                "trg_req_template_version_no_upd_published",
                "UPDATE",
                "BEFORE",
                "request_template_versions",
            ),
            MySQLTriggerRow(
                "trg_req_template_version_no_del_published",
                "DELETE",
                "BEFORE",
                "request_template_versions",
            ),
        ]

        self.assertEqual(
            HARNESS._trigger_descriptors(rows),
            {
                (
                    "trg_req_template_version_no_upd_published",
                    "UPDATE",
                    "BEFORE",
                    "request_template_versions",
                ),
                (
                    "trg_req_template_version_no_del_published",
                    "DELETE",
                    "BEFORE",
                    "request_template_versions",
                ),
            },
        )

    def test_generic_error_handler_prints_redacted_traceback(self) -> None:
        def fail_verification(*, diagnostic_secrets):
            diagnostic_secrets.extend(("dba-user", "dba-password"))
            raise AttributeError(
                "missing trigger field; "
                "mysql+pymysql://dba-user:dba-password@localhost/test "
                "token=token-secret"
            )

        stdout, stderr = StringIO(), StringIO()
        with (
            patch.object(HARNESS, "run_verification", side_effect=fail_verification),
            redirect_stdout(stdout),
            redirect_stderr(stderr),
        ):
            exit_code = HARNESS.main()

        self.assertEqual(exit_code, 2)
        self.assertIn("STOP: verification failed (AttributeError)", stdout.getvalue())
        self.assertIn("No automatic database cleanup or downgrade was attempted.", stdout.getvalue())
        diagnostic = stderr.getvalue()
        self.assertIn("Traceback (most recent call last)", diagnostic)
        self.assertIn("missing trigger field", diagnostic)
        self.assertIn("[REDACTED CONNECTION URL]", diagnostic)
        self.assertNotIn("dba-user", diagnostic)
        self.assertNotIn("dba-password", diagnostic)
        self.assertNotIn("token-secret", diagnostic)

    def test_alembic_upgrade_diagnostics_are_labeled_and_redact_credentials(self) -> None:
        config = object()
        cases = (
            ("c4e2bfa61d83", "Phase 4 baseline initialization"),
            ("f5a91c7d32e4", "Phase 5 migration upgrade"),
        )
        for revision, label in cases:
            with self.subTest(revision=revision):
                stderr = StringIO()
                with (
                    patch.object(
                        HARNESS.command,
                        "upgrade",
                        side_effect=RuntimeError(
                            "migration exploded for dba at "
                            "mysql+pymysql://dba:pw-value@db/schema "
                            "token=token-value refresh_token=refresh-value"
                        ),
                    ) as upgrade,
                    redirect_stderr(stderr),
                    self.assertRaisesRegex(HARNESS.VerificationStop, label),
                ):
                    HARNESS._run_alembic_upgrade(
                        config,
                        revision,
                        operation_label=label,
                        sensitive_values=("dba", "pw-value", "token-value"),
                    )

                diagnostic = stderr.getvalue()
                self.assertIn(label, diagnostic)
                self.assertIn("Traceback (most recent call last)", diagnostic)
                self.assertIn("migration exploded", diagnostic)
                self.assertIn("[REDACTED CONNECTION URL]", diagnostic)
                self.assertNotIn("pw-value", diagnostic)
                self.assertNotIn("dba", diagnostic)
                self.assertNotIn("token-value", diagnostic)
                self.assertNotIn("refresh-value", diagnostic)
                upgrade.assert_called_once_with(config, revision)

    def test_alembic_script_location_is_anchored_to_ini_from_any_cwd(self) -> None:
        expected = (BACKEND_ROOT / "migrations").resolve()
        repository_root = BACKEND_ROOT.parent.resolve()

        with chdir(repository_root):
            from_repository_root = HARNESS._load_alembic_config()
        self.assertEqual(
            Path(from_repository_root.get_main_option("script_location")), expected
        )

        with tempfile.TemporaryDirectory() as other_directory:
            with chdir(other_directory):
                from_other_directory = HARNESS._load_alembic_config()
        location = Path(from_other_directory.get_main_option("script_location"))
        self.assertTrue(location.is_absolute())
        self.assertEqual(location, expected)


class AlembicSuppliedConnectionTests(unittest.TestCase):
    def _load_env(self, config, *, app_engine_module=None, expect_unselected_schema=False):
        env_path = BACKEND_ROOT / "migrations" / "env.py"
        spec = importlib.util.spec_from_file_location(
            f"phase5_env_test_{id(config)}", env_path
        )
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        modules = {"app.database.connection": app_engine_module} if app_engine_module else {}
        with (
            patch.object(alembic_context, "config", config, create=True),
            patch.object(alembic_context, "is_offline_mode", return_value=False),
            patch.object(alembic_context, "configure") as configure,
            patch.object(alembic_context, "begin_transaction", return_value=nullcontext()),
            patch.object(alembic_context, "run_migrations") as run_migrations,
            patch.dict(sys.modules, modules),
        ):
            if expect_unselected_schema:
                with self.assertRaisesRegex(RuntimeError, "selected MySQL database"):
                    spec.loader.exec_module(module)
            else:
                spec.loader.exec_module(module)
        return configure, run_migrations

    def test_supplied_connection_is_used_without_app_engine_fallback(self) -> None:
        supplied = Mock()
        supplied.dialect.name = "sqlite"
        config = types.SimpleNamespace(config_file_name=None, attributes={"connection": supplied})
        fallback_engine = Mock()
        fallback_module = types.ModuleType("app.database.connection")
        fallback_module.engine = fallback_engine

        configure, run_migrations = self._load_env(config, app_engine_module=fallback_module)

        self.assertIs(configure.call_args.kwargs["connection"], supplied)
        supplied.exec_driver_sql.assert_not_called()
        self.assertNotIn("version_table_schema", configure.call_args.kwargs)
        fallback_engine.connect.assert_not_called()
        run_migrations.assert_called_once_with()

    def test_mysql_supplied_connection_passes_selected_schema_to_alembic(self) -> None:
        supplied = Mock()
        supplied.dialect.name = "mysql"
        supplied.exec_driver_sql.return_value.scalar_one_or_none.return_value = (
            "workflowx_p5_clean_unit_test"
        )
        config = types.SimpleNamespace(config_file_name=None, attributes={"connection": supplied})

        configure, run_migrations = self._load_env(config)

        supplied.exec_driver_sql.assert_called_once_with("SELECT DATABASE()")
        self.assertIs(configure.call_args.kwargs["connection"], supplied)
        self.assertEqual(
            configure.call_args.kwargs["version_table_schema"],
            "workflowx_p5_clean_unit_test",
        )
        run_migrations.assert_called_once_with()

    def test_mysql_supplied_connection_without_schema_fails_before_migrations(self) -> None:
        supplied = Mock()
        supplied.dialect.name = "mysql"
        supplied.exec_driver_sql.return_value.scalar_one_or_none.return_value = None
        config = types.SimpleNamespace(config_file_name=None, attributes={"connection": supplied})

        configure, run_migrations = self._load_env(
            config, expect_unselected_schema=True
        )

        supplied.exec_driver_sql.assert_called_once_with("SELECT DATABASE()")
        configure.assert_not_called()
        run_migrations.assert_not_called()

    def test_normal_application_engine_fallback_remains_available(self) -> None:
        app_connection = Mock()
        app_connection.dialect.name = "mysql"
        app_connection.exec_driver_sql.return_value.scalar_one_or_none.return_value = (
            "workflowx_app_db"
        )
        engine = Mock()
        connection_manager = Mock()
        connection_manager.__enter__ = Mock(return_value=app_connection)
        connection_manager.__exit__ = Mock(return_value=False)
        engine.connect.return_value = connection_manager
        fallback_module = types.ModuleType("app.database.connection")
        fallback_module.engine = engine
        config = types.SimpleNamespace(config_file_name=None, attributes={})

        configure, run_migrations = self._load_env(config, app_engine_module=fallback_module)

        engine.connect.assert_called_once_with()
        self.assertIs(configure.call_args.kwargs["connection"], app_connection)
        self.assertEqual(
            configure.call_args.kwargs["version_table_schema"], "workflowx_app_db"
        )
        run_migrations.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
