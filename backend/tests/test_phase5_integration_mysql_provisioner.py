"""Offline-only safety tests for the Phase 5 integration DB provisioner."""

from __future__ import annotations

import ast
import importlib.util
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import patch

import pytest


BACKEND = Path(__file__).parents[1]
SCRIPT = BACKEND / "scripts" / "provision_phase5_integration_mysql.py"
SPEC = importlib.util.spec_from_file_location("phase5_integration_provisioner_test", SCRIPT)
assert SPEC and SPEC.loader
PROVISIONER = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = PROVISIONER
SPEC.loader.exec_module(PROVISIONER)


class _Result:
    def __init__(self, value=None, row=None):
        self.value = value
        self.row = row

    def scalar_one_or_none(self):
        return self.value

    def scalar_one(self):
        return self.value

    def one(self):
        return self.row


class _Connection:
    def __init__(self):
        self.database = None
        self.statements = []

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def execute(self, statement, params=None):
        sql = str(statement)
        self.statements.append((sql, params))
        if "VERSION()" in sql:
            return _Result(row=(None, "8.0.46", "approved-host", 3306,
                                "123e4567-e89b-12d3-a456-426614174000"))
        if "SELECT DATABASE()" in sql:
            return _Result(value=self.database)
        if "information_schema.schemata" in sql:
            return _Result(value=None)
        raise AssertionError(f"Unexpected query in offline fake: {sql}")

    def exec_driver_sql(self, sql):
        self.statements.append((sql, None))
        if sql.startswith("USE `"):
            self.database = sql[5:-1]

    def in_transaction(self):
        return False


class _Engine:
    def __init__(self, connection):
        self.connection = connection
        self.disposed = False

    def connect(self):
        return self.connection

    def dispose(self):
        self.disposed = True


def _approved():
    return PROVISIONER.ApprovedMySQLIdentity(
        endpoint_host="127.0.0.1",
        endpoint_port=3306,
        server_hostname="approved-host",
        server_port=3306,
        server_uuid="123e4567-e89b-12d3-a456-426614174000",
        version="8.0.46",
    )


def test_generated_name_uses_integration_namespace_and_is_valid():
    name = PROVISIONER.generate_database_name(
        suffix="a1b2c3d4e5"
    )
    assert name.startswith("workflowx_p5_it_")
    PROVISIONER.validate_database_name(name)


def test_name_validation_rejects_protected_and_malformed_targets():
    for name in PROVISIONER.PROTECTED_DATABASE_NAMES:
        with pytest.raises(PROVISIONER.ProvisioningStop):
            PROVISIONER.validate_database_name(name)
    for name in ("workflowx_p5_clean_abc12345", "workflowx_p5_it_bad;drop", "workflowx_db"):
        with pytest.raises(PROVISIONER.ProvisioningStop):
            PROVISIONER.validate_database_name(name)


def test_confirmation_requires_exact_generated_name():
    target = "workflowx_p5_it_20261215_123456_a1b2c3d4e5"
    PROVISIONER.validate_confirmation(target, target)
    for incorrect in (target.upper(), f" {target}", target + "x"):
        with pytest.raises(PROVISIONER.ProvisioningStop, match="exactly match"):
            PROVISIONER.validate_confirmation(target, incorrect)


def test_identity_requires_complete_approved_values_and_exact_version():
    with pytest.raises(PROVISIONER.ProvisioningStop, match="incomplete"):
        PROVISIONER.load_approved_identity(environ={})
    values = {
        name: value
        for name, value in zip(
            PROVISIONER.APPROVED_IDENTITY_ENV.values(),
            ("127.0.0.1", "3306", "approved-host", "3306",
             "123e4567-e89b-12d3-a456-426614174000", "8.0.46"),
        )
    }
    assert PROVISIONER.load_approved_identity(values) == _approved()
    values[PROVISIONER.APPROVED_IDENTITY_ENV["version"]] = "8.0.45"
    with pytest.raises(PROVISIONER.ProvisioningStop, match="exactly 8.0.46"):
        PROVISIONER.load_approved_identity(values)


@pytest.mark.parametrize(
    "field,value",
    [
        ("selected_database", "workflowx_db"),
        ("version", "8.0.45"),
        ("hostname", "other-host"),
        ("port", 3307),
        ("server_uuid", "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"),
    ],
)
def test_identity_mismatch_fails_closed(field, value):
    actual = PROVISIONER.ActualMySQLIdentity(
        None, "8.0.46", "approved-host", 3306,
        "123e4567-e89b-12d3-a456-426614174000",
    )
    actual = actual.__class__(
        **{**actual.__dict__, field: value}
    )
    with pytest.raises(PROVISIONER.ProvisioningStop):
        PROVISIONER.verify_server_identity(actual, _approved())


def test_connection_url_is_database_free_and_has_only_fixed_charset():
    url = PROVISIONER.build_dba_url(
        username="migration-user", password="never-display-this", host="127.0.0.1", port=3306
    )
    assert url.drivername == "mysql+pymysql"
    assert url.database is None
    assert dict(url.query) == {"charset": "utf8mb4"}
    assert "never-display-this" not in url.render_as_string(hide_password=True)


def test_create_database_identifier_is_validated_and_utf8mb4():
    sql = PROVISIONER.create_database_sql("workflowx_p5_it_20261215_123456_a1b2c3d4e5")
    assert sql.endswith("CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci")
    with pytest.raises(PROVISIONER.ProvisioningStop):
        PROVISIONER.create_database_sql("workflowx_db")


def test_target_collision_stops_before_creation():
    connection = _Connection()
    connection.execute = lambda statement, params=None: _Result(
        value="workflowx_p5_it_20261215_123456_a1b2c3d4e5"
        if "information_schema.schemata" in str(statement) else None
    )
    with pytest.raises(PROVISIONER.ProvisioningStop, match="already exists"):
        PROVISIONER.assert_target_absent(
            connection, "workflowx_p5_it_20261215_123456_a1b2c3d4e5"
        )
    assert not any("CREATE DATABASE" in statement for statement, _ in connection.statements)


def test_provision_reuses_unselected_identity_connection_and_supplied_alembic_connection():
    target = "workflowx_p5_it_20261215_123456_a1b2c3d4e5"
    connection = _Connection()
    engine = _Engine(connection)
    config = SimpleNamespace(attributes={})
    upgrades = []
    answers = iter((target, "", "", "migration-user"))
    with (
        patch.object(PROVISIONER, "load_approved_identity", return_value=_approved()),
        patch.object(PROVISIONER, "generate_database_name", return_value=target),
        patch.object(PROVISIONER, "create_engine", return_value=engine) as create_engine,
        patch.object(PROVISIONER, "_load_alembic_config", return_value=config),
        patch.object(PROVISIONER.command, "upgrade", side_effect=lambda cfg, rev: upgrades.append((cfg, rev))),
        patch.object(PROVISIONER, "_verify_schema", return_value={"application_tables": 20}),
        patch("builtins.input", side_effect=lambda _prompt="": next(answers)),
        patch.object(PROVISIONER, "getpass", return_value="hidden-password"),
    ):
        assert PROVISIONER.provision() == target

    assert create_engine.call_args.args[0].database is None
    assert config.attributes["connection"] is connection
    assert upgrades == [(config, PROVISIONER.TARGET_REVISION)]
    assert connection.database == target
    assert sum("CREATE DATABASE" in statement for statement, _ in connection.statements) == 1
    assert not any("INSERT" in statement.upper() for statement, _ in connection.statements)
    assert engine.disposed


def test_failure_after_creation_retains_database_without_cleanup(capsys):
    target = "workflowx_p5_it_20261215_123456_a1b2c3d4e5"
    connection = _Connection()
    engine = _Engine(connection)
    config = SimpleNamespace(attributes={})
    answers = iter((target, "", "", "migration-user"))
    with (
        patch.object(PROVISIONER, "load_approved_identity", return_value=_approved()),
        patch.object(PROVISIONER, "generate_database_name", return_value=target),
        patch.object(PROVISIONER, "create_engine", return_value=engine),
        patch.object(PROVISIONER, "_load_alembic_config", return_value=config),
        patch.object(PROVISIONER.command, "upgrade", side_effect=RuntimeError("safe fake failure")),
        patch("builtins.input", side_effect=lambda _prompt="": next(answers)),
        patch.object(PROVISIONER, "getpass", return_value="hidden-password"),
        pytest.raises(PROVISIONER.ProvisioningStop, match="no cleanup or downgrade"),
    ):
        PROVISIONER.provision()

    assert "target may exist and is retained untouched" in capsys.readouterr().err
    sql = [statement.upper() for statement, _ in connection.statements]
    assert not any("DROP" in statement or "TRUNCATE" in statement for statement in sql)
    assert engine.disposed


def test_script_has_no_application_url_fallback_or_destructive_operations():
    tree = ast.parse(SCRIPT.read_text(encoding="utf-8"))
    calls = [node for node in ast.walk(tree) if isinstance(node, ast.Call)]
    attributes = [node.func.attr for node in calls if isinstance(node.func, ast.Attribute)]
    assert "downgrade" not in attributes
    assert "drop_all" not in attributes
    assert "truncate" not in {attribute.casefold() for attribute in attributes}
    names = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}
    assert "Settings" not in names
    assert "DATABASE_URL" not in SCRIPT.read_text(encoding="utf-8")
    assert "command.upgrade" in SCRIPT.read_text(encoding="utf-8")
