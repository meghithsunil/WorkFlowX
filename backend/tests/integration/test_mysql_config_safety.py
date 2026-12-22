"""Offline checks for the MySQL integration URL and write-confirmation gates."""

from __future__ import annotations

import pytest

from .mysql_config import (
    MySQLURLValidationError,
    sanitize_mysql_test_url,
    validate_database_confirmation,
)
from . import conftest as integration_fixtures

DATABASE = "workflowx_p5_it_abcdefgh"
HOST = "localhost"
PORT = 3306


def _url(query: str = "charset=utf8mb4") -> str:
    suffix = f"?{query}" if query else ""
    return f"mysql+pymysql://test_user:private-test-password@localhost:3306/{DATABASE}{suffix}"


def test_url_is_rebuilt_with_only_fixed_connection_options() -> None:
    urls = sanitize_mysql_test_url(
        _url(), expected_database=DATABASE, approved_host=HOST, approved_port=PORT
    )

    assert urls.identity.database is None
    assert urls.selected.database == DATABASE
    assert dict(urls.identity.query) == {"charset": "utf8mb4"}
    assert dict(urls.selected.query) == {"charset": "utf8mb4"}
    assert urls.identity.drivername == urls.selected.drivername == "mysql+pymysql"


def test_missing_charset_is_replaced_with_fixed_utf8mb4() -> None:
    urls = sanitize_mysql_test_url(
        _url(""), expected_database=DATABASE, approved_host=HOST, approved_port=PORT
    )
    assert dict(urls.identity.query) == {"charset": "utf8mb4"}
    assert dict(urls.selected.query) == {"charset": "utf8mb4"}


@pytest.mark.parametrize(
    "query",
    [
        "init_command=DELETE%20FROM%20business_requests",
        "database=workflowx_db",
        "db=workflowx_migration_test",
        "read_default_file=C%3A%5C%5Cmysql.cnf",
        "charset=UTF8MB4",
        "charset=utf8mb4&charset=utf8mb4",
        "charset=utf8mb4&init_command=SELECT%201",
    ],
)
def test_url_rejects_driver_options_wrong_charset_and_duplicate_parameters(query: str) -> None:
    with pytest.raises(MySQLURLValidationError):
        sanitize_mysql_test_url(
            _url(query), expected_database=DATABASE, approved_host=HOST, approved_port=PORT
        )


def test_confirmation_is_exact_and_case_sensitive() -> None:
    assert validate_database_confirmation(DATABASE, DATABASE) == DATABASE
    for confirmation in (DATABASE.upper(), f"{DATABASE} ", f" {DATABASE}"):
        with pytest.raises(MySQLURLValidationError):
            validate_database_confirmation(DATABASE, confirmation)


def test_url_validation_errors_do_not_echo_credentials_or_url() -> None:
    secret_url = _url("init_command=DELETE%20FROM%20business_requests")
    with pytest.raises(MySQLURLValidationError) as failure:
        sanitize_mysql_test_url(
            secret_url, expected_database=DATABASE, approved_host=HOST, approved_port=PORT
        )
    assert "private-test-password" not in str(failure.value)
    assert secret_url not in str(failure.value)


class _Result:
    def __init__(self, *, row=None, values=()) -> None:
        self.row = row
        self.values = values

    def one(self):
        return self.row

    def first(self):
        return self.row

    def scalars(self):
        return iter(self.values)


class _TargetIdentityConnection:
    def __init__(self, identity_row) -> None:
        self.identity_row = identity_row
        self.statements: list[str] = []

    def execute(self, statement, _params=None):
        sql = str(statement)
        self.statements.append(sql)
        assert "SELECT DATABASE(), VERSION(), @@hostname, @@port, @@server_uuid" in sql
        return _Result(row=self.identity_row)


def test_target_server_identity_is_checked_before_schema_preflight() -> None:
    connection = _TargetIdentityConnection(
        (DATABASE, "8.0.46", "mysql-test-host", 3306, "123e4567-e89b-12d3-a456-426614174000")
    )
    calls: list[str] = []

    with (
        pytest.MonkeyPatch.context() as monkeypatch,
    ):
        monkeypatch.setattr(
            integration_fixtures,
            "_check_target_schema",
            lambda *_args: calls.append("schema"),
        )
        monkeypatch.setattr(
            integration_fixtures,
            "_assert_no_existing_records",
            lambda *_args: calls.append("records"),
        )
        integration_fixtures._preflight_target_connection(
            connection,
            database_name=DATABASE,
            expected_hostname="mysql-test-host",
            expected_port=3306,
            expected_server_uuid="123e4567-e89b-12d3-a456-426614174000",
        )

    assert len(connection.statements) == 1
    assert calls == ["schema", "records"]


def test_target_identity_mismatch_stops_before_schema_or_data_checks() -> None:
    connection = _TargetIdentityConnection(
        (DATABASE, "8.0.45", "mysql-test-host", 3306, "123e4567-e89b-12d3-a456-426614174000")
    )
    with (
        pytest.MonkeyPatch.context() as monkeypatch,
        pytest.raises(integration_fixtures.IntegrationConfigurationError),
    ):
        monkeypatch.setattr(
            integration_fixtures,
            "_check_target_schema",
            lambda *_args: pytest.fail("schema inspection ran before identity validation"),
        )
        monkeypatch.setattr(
            integration_fixtures,
            "_assert_no_existing_records",
            lambda *_args: pytest.fail("data inspection ran before identity validation"),
        )
        integration_fixtures._preflight_target_connection(
            connection,
            database_name=DATABASE,
            expected_hostname="mysql-test-host",
            expected_port=3306,
            expected_server_uuid="123e4567-e89b-12d3-a456-426614174000",
        )
    assert len(connection.statements) == 1


class _RecordProbeConnection:
    def __init__(self, *, populated_table: str | None = None, permission_codes=()) -> None:
        self.populated_table = populated_table
        self.permission_codes = tuple(permission_codes)
        self.probed_tables: list[str] = []

    def execute(self, statement, _params=None):
        sql = str(statement)
        if sql == "SELECT code FROM permissions":
            return _Result(values=self.permission_codes)
        table_name = sql.split("FROM `", 1)[1].split("`", 1)[0]
        self.probed_tables.append(table_name)
        return _Result(row=(1,) if table_name == self.populated_table else None)


def test_pristine_data_check_allows_only_migration_permission_seeds() -> None:
    from migrations.versions.f5a91c7d32e4_phase5_request_management import (
        REQUEST_PERMISSION_CODES,
    )

    connection = _RecordProbeConnection(permission_codes=REQUEST_PERMISSION_CODES)
    integration_fixtures._assert_no_existing_records(connection)
    assert "permissions" not in connection.probed_tables
    assert set(connection.probed_tables) == (
        integration_fixtures.PHASE4_TABLES | integration_fixtures.REQUEST_TABLES
    ) - {"permissions"}


def test_pristine_data_check_rejects_existing_application_or_test_rows() -> None:
    connection = _RecordProbeConnection(populated_table="business_requests")
    with pytest.raises(
        integration_fixtures.IntegrationConfigurationError,
        match="existing application or test records",
    ):
        integration_fixtures._assert_no_existing_records(connection)
    assert "permissions" not in connection.probed_tables
