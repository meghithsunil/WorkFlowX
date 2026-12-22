"""Offline-only safety tests for the two-stage Phase 6 MySQL provisioner."""

from __future__ import annotations

from datetime import UTC, datetime
import importlib.util
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import patch

import pytest


BACKEND = Path(__file__).parents[1]
SCRIPT = BACKEND / "scripts" / "provision_phase6_mysql.py"
SPEC = importlib.util.spec_from_file_location("phase6_mysql_provisioner_test", SCRIPT)
assert SPEC and SPEC.loader
PROVISIONER = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = PROVISIONER
SPEC.loader.exec_module(PROVISIONER)

TARGET = "workflowx_p6_it_20261215_123456_a1b2c3d4e5"
ESCAPED_TARGET = TARGET.replace("_", r"\_")
MALFORMED_ESCAPED_TARGET = TARGET.replace("_", r"\q")
UUID = "123e4567-e89b-12d3-a456-426614174000"


class _Result:
    def __init__(self, *, value=None, row=None, values=()):
        self.value = value
        self.row = row
        self.values = list(values)

    def scalar_one_or_none(self):
        return self.value

    def scalar_one(self):
        return self.value

    def scalars(self):
        return _ScalarResult(self.values)

    def all(self):
        return self.values

    def one(self):
        return self.row

    def first(self):
        return self.values[0] if self.values else None


class _ScalarResult(list):
    """Mirror SQLAlchemy ScalarResult's ``all()`` method."""

    def all(self):
        return list(self)


class _Connection:
    def __init__(
        self,
        *,
        database=None,
        identity_ok=True,
        grants=(),
        tables=(),
        partial_revokes=1,
        log_bin=0,
        trust_creators=0,
    ):
        self.database = database
        self.identity_ok = identity_ok
        self.grants = list(grants)
        self.tables = list(tables)
        self.partial_revokes = partial_revokes
        self.log_bin = log_bin
        self.trust_creators = trust_creators
        self.statements = []
        self.events = []

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def execute(self, statement, params=None):
        sql = str(statement)
        self.statements.append((sql, params))
        if "VERSION()" in sql:
            self.events.append("identity")
            return _Result(row=(
                self.database if self.identity_ok else "workflowx_db",
                "8.0.46", "approved-host", 3306, UUID,
            ))
        if "partial_revokes" in sql:
            return _Result(
                value=self.partial_revokes,
                row=(self.partial_revokes, self.log_bin, self.trust_creators),
            )
        if sql == "SHOW GRANTS":
            return _Result(values=self.grants)
        if "information_schema.schemata" in sql:
            return _Result(value=None)
        if "SELECT DATABASE()" in sql:
            return _Result(value=self.database)
        if "information_schema.tables" in sql:
            if "alembic_version" in sql:
                return _Result(values=[row for row in self.tables if row[0] == "alembic_version"])
            return _Result(values=self.tables)
        raise AssertionError(f"Unexpected offline query: {sql}")

    def exec_driver_sql(self, sql):
        self.statements.append((sql, None))
        self.events.append("create" if sql.startswith("CREATE DATABASE") else "use")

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
        endpoint_host="127.0.0.1", endpoint_port=3306,
        server_hostname="approved-host", server_port=3306,
        server_uuid=UUID, version="8.0.46",
    )


def _direct_grants(database=TARGET):
    return [
        f"GRANT {privilege} ON `{database}`.* TO 'migration'@'%'"
        for privilege in sorted(PROVISIONER.REQUIRED_SCHEMA_PRIVILEGES)
    ]


def _stage_a_grants(database=TARGET):
    return [f"GRANT CREATE ON `{database}`.* TO 'creator'@'%'"]


def test_generated_name_exact_confirmation_and_protected_names():
    fixed = datetime(2026, 12, 15, 10, 11, 12, tzinfo=UTC)
    first = PROVISIONER.generate_database_name(now=fixed, suffix="a1b2c3d4e5")
    second = PROVISIONER.generate_database_name(now=fixed, suffix="f1e2d3c4b5")
    assert first != second and first.startswith("workflowx_p6_it_")
    PROVISIONER.validate_confirmation(TARGET, TARGET)
    for name in ("workflowx_db", "workflowx_migration_test", "workflowx_p5_it_20261215_abcdef_12345678"):
        with pytest.raises(PROVISIONER.ProvisioningStop):
            PROVISIONER.validate_database_name(name)
    for confirmation in (TARGET.upper(), f" {TARGET}", TARGET + "x"):
        with pytest.raises(PROVISIONER.ProvisioningStop, match="exactly match"):
            PROVISIONER.validate_confirmation(TARGET, confirmation)


def test_identity_validation_requires_no_selected_database_and_exact_server():
    actual = PROVISIONER.ActualMySQLIdentity(None, "8.0.46", "approved-host", 3306, UUID)
    PROVISIONER.verify_server_identity(actual, _approved())
    with pytest.raises(PROVISIONER.ProvisioningStop, match="unexpectedly selected"):
        PROVISIONER.verify_server_identity(
            PROVISIONER.ActualMySQLIdentity("workflowx_db", "8.0.46", "approved-host", 3306, UUID),
            _approved(),
        )
    with pytest.raises(PROVISIONER.ProvisioningStop, match="other than"):
        PROVISIONER.verify_server_identity(
            PROVISIONER.ActualMySQLIdentity("workflowx_p6_it_wrong", "8.0.46", "approved-host", 3306, UUID),
            _approved(), expected_database=TARGET,
        )


def test_existing_target_collision_stops_before_create():
    class CollisionConnection:
        def execute(self, statement, params=None):
            sql = str(statement)
            if "SELECT DATABASE()" in sql:
                return _Result(value=None)
            if "information_schema.schemata" in sql:
                return _Result(value=TARGET)
            raise AssertionError(sql)

    with pytest.raises(PROVISIONER.ProvisioningStop, match="already exists"):
        PROVISIONER.assert_target_absent(CollisionConnection(), TARGET)


def test_urls_are_sanitized_and_separate_stage_database_selection():
    stage_a = PROVISIONER.build_dba_url(
        username="creator", password="never-print", host="127.0.0.1", port=3306
    )
    stage_b = PROVISIONER.build_migration_url(
        username="migrator", password="never-print", host="127.0.0.1", port=3306,
        database_name=TARGET,
    )
    assert stage_a.database is None
    assert stage_b.database == TARGET
    assert dict(stage_a.query) == dict(stage_b.query) == {"charset": "utf8mb4"}
    assert "never-print" not in stage_a.render_as_string(hide_password=True)
    assert "never-print" not in stage_b.render_as_string(hide_password=True)


def test_stage_a_creates_only_and_never_invokes_alembic():
    connection = _Connection(grants=_stage_a_grants())
    engine = _Engine(connection)
    answers = iter((TARGET, "", "", "creator"))
    with (
        patch.object(PROVISIONER, "load_approved_identity", return_value=_approved()),
        patch.object(PROVISIONER, "generate_database_name", return_value=TARGET),
        patch.object(PROVISIONER, "_connection_engine", return_value=engine),
        patch.object(PROVISIONER, "build_dba_url", return_value=object()),
        patch("builtins.input", side_effect=lambda *_args: next(answers)),
        patch.object(PROVISIONER, "getpass", return_value="hidden"),
        patch.object(PROVISIONER.command, "upgrade") as upgrade,
    ):
        assert PROVISIONER.provision_stage_a() == TARGET
    assert connection.events == ["identity", "create"]
    assert sum("CREATE DATABASE" in sql for sql, _ in connection.statements) == 1
    assert not any("USE `" in sql for sql, _ in connection.statements)
    upgrade.assert_not_called()


def test_stage_a_identity_failure_stops_before_create():
    connection = _Connection(identity_ok=False, grants=_stage_a_grants())
    engine = _Engine(connection)
    answers = iter((TARGET, "", "", "creator"))
    with (
        patch.object(PROVISIONER, "load_approved_identity", return_value=_approved()),
        patch.object(PROVISIONER, "generate_database_name", return_value=TARGET),
        patch.object(PROVISIONER, "_connection_engine", return_value=engine),
        patch.object(PROVISIONER, "build_dba_url", return_value=object()),
        patch("builtins.input", side_effect=lambda *_args: next(answers)),
        patch.object(PROVISIONER, "getpass", return_value="hidden"),
        pytest.raises(PROVISIONER.ProvisioningStop),
    ):
        PROVISIONER.provision_stage_a()
    assert not any("CREATE DATABASE" in sql for sql, _ in connection.statements)


def test_stage_a_grant_requires_exact_scope_and_literal_underscore_handling():
    PROVISIONER.verify_stage_a_create_grant(
        _stage_a_grants(), database_name=TARGET, partial_revokes=True
    )
    escaped = [f"GRANT CREATE ON `{TARGET.replace('_', r'\_')}`.* TO 'creator'@'%'"]
    PROVISIONER.verify_stage_a_create_grant(
        escaped, database_name=TARGET, partial_revokes=False
    )
    for grants in (
        ["GRANT CREATE ON *.* TO 'creator'@'%'"] ,
        ["GRANT CREATE ON `workflowx_p6_it_%`.* TO 'creator'@'%'"] ,
        _stage_a_grants(),
    ):
        with pytest.raises(PROVISIONER.ProvisioningStop):
            PROVISIONER.verify_stage_a_create_grant(
                grants, database_name=TARGET, partial_revokes=False
            )


def test_grant_parser_accepts_exact_schema_and_rejects_wildcard_or_role_only():
    PROVISIONER.verify_direct_schema_grants(
        _direct_grants(), database_name=TARGET, partial_revokes=True,
        log_bin=False, trust_function_creators=False,
    )
    wildcard = [row.replace(f"`{TARGET}`.*", "`workflowx_p6_it_%`.*") for row in _direct_grants()]
    with pytest.raises(PROVISIONER.ProvisioningStop, match="wildcard|outside the exact target|lacks direct"):
        PROVISIONER.verify_direct_schema_grants(
            wildcard, database_name=TARGET, partial_revokes=True,
            log_bin=False, trust_function_creators=False,
        )
    with pytest.raises(PROVISIONER.ProvisioningStop, match="Role grants"):
        PROVISIONER.verify_direct_schema_grants(
            ["GRANT 'p6_migration_role'@'%' TO 'migration'@'%'"],
            database_name=TARGET, partial_revokes=True,
            log_bin=False, trust_function_creators=False,
        )


def test_partial_revokes_off_rejects_ambiguous_underscore_scopes():
    with pytest.raises(PROVISIONER.ProvisioningStop, match="unsupported|wildcard"):
        PROVISIONER.verify_direct_schema_grants(
            _direct_grants(), database_name=TARGET, partial_revokes=False,
            log_bin=False, trust_function_creators=False,
        )
    escaped = [
        f"GRANT {privilege} ON `{ESCAPED_TARGET}`.* TO 'migration'@'localhost'"
        for privilege in sorted(PROVISIONER.REQUIRED_SCHEMA_PRIVILEGES)
    ]
    PROVISIONER.verify_direct_schema_grants(
        escaped, database_name=TARGET, partial_revokes=False,
        log_bin=False, trust_function_creators=False,
    )


def test_shared_grant_validator_accepts_schema_only_grants_for_supported_configs():
    grants = [
        f"GRANT {privilege} ON `{TARGET}`.* TO 'migration'@'localhost'"
        for privilege in sorted(PROVISIONER.REQUIRED_SCHEMA_PRIVILEGES)
    ]
    PROVISIONER.verify_phase6_migration_grants(
        grants,
        database_name=TARGET,
        partial_revokes=True,
        log_bin=True,
        trust_function_creators=True,
        required_schema_privileges=PROVISIONER.REQUIRED_SCHEMA_PRIVILEGES,
    )
    escaped = [
        f"GRANT {privilege} ON `{ESCAPED_TARGET}`.* TO 'migration'@'localhost'"
        for privilege in sorted(PROVISIONER.REQUIRED_SCHEMA_PRIVILEGES)
    ]
    PROVISIONER.verify_phase6_migration_grants(
        escaped,
        database_name=TARGET,
        partial_revokes=False,
        log_bin=False,
        trust_function_creators=False,
        required_schema_privileges=PROVISIONER.REQUIRED_SCHEMA_PRIVILEGES,
    )


@pytest.mark.parametrize(
    "scope",
    [
        f"`{TARGET}`.*",  # underscores are wildcards when partial_revokes is OFF
        "`workflowx_p6_it_%`.*",
        f"`{MALFORMED_ESCAPED_TARGET}`.*",
        f"`{TARGET}`.`table_name`",
        "`workflowx_p6_it_OTHER`.*",
    ],
)
def test_shared_grant_validator_rejects_ambiguous_or_non_target_scopes(scope):
    grants = [f"GRANT {privilege} ON {scope} TO 'migration'@'localhost'"
              for privilege in sorted(PROVISIONER.REQUIRED_SCHEMA_PRIVILEGES)]
    with pytest.raises(PROVISIONER.MySQLGrantError):
        PROVISIONER.verify_phase6_migration_grants(
            grants,
            database_name=TARGET,
            partial_revokes=False,
            log_bin=False,
            trust_function_creators=False,
            required_schema_privileges=PROVISIONER.REQUIRED_SCHEMA_PRIVILEGES,
        )


@pytest.mark.parametrize(
    "extra_grant",
    [
        "GRANT 'migration_role'@'%' TO 'migration'@'localhost'",
        f"REVOKE TRIGGER ON `{TARGET}`.* FROM 'migration'@'localhost'",
        "GRANT CREATE ON *.* TO 'migration'@'localhost'",
        "GRANT SUPER ON *.* TO 'migration'@'localhost'",
        "GRANT SET_USER_ID ON *.* TO 'migration'@'localhost'",
    ],
)
def test_shared_grant_validator_rejects_roles_revokes_and_unapproved_globals(extra_grant):
    grants = [
        f"GRANT {privilege} ON `{ESCAPED_TARGET}`.* TO 'migration'@'localhost'"
        for privilege in sorted(PROVISIONER.REQUIRED_SCHEMA_PRIVILEGES)
    ]
    # SET_USER_ID is intentionally unnecessary in this configuration.
    grants.append(extra_grant)
    with pytest.raises(PROVISIONER.MySQLGrantError):
        PROVISIONER.verify_phase6_migration_grants(
            grants,
            database_name=TARGET,
            partial_revokes=False,
            log_bin=False,
            trust_function_creators=False,
            required_schema_privileges=PROVISIONER.REQUIRED_SCHEMA_PRIVILEGES,
        )


@pytest.mark.parametrize(
    "tail",
    [
        "WITH GRANT OPTION",
        "WITH ROLE 'admin'@'%'",
        "WITH FUTURE OPTION",
    ],
)
def test_shared_grant_parser_rejects_grant_option_and_trailing_syntax(tail):
    scope = f"{chr(96)}workflowx_p6_it_exact{chr(96)}.*"
    grant = f"GRANT SELECT ON {scope} TO 'migration'@'localhost' {tail}"
    with pytest.raises(PROVISIONER.ProvisioningStop):
        PROVISIONER.parse_show_grants([grant], partial_revokes=True)


def test_shared_grant_validator_requires_trust_creators_when_binlog_on_and_rejects_missing_or_global():
    exact = [
        f"GRANT {privilege} ON `{TARGET}`.* TO 'migration'@'localhost'"
        for privilege in sorted(PROVISIONER.REQUIRED_SCHEMA_PRIVILEGES)
    ]
    args = dict(
        database_name=TARGET,
        partial_revokes=True,
        log_bin=True,
        trust_function_creators=False,
        required_schema_privileges=PROVISIONER.REQUIRED_SCHEMA_PRIVILEGES,
    )
    with pytest.raises(PROVISIONER.MySQLGrantError, match="log_bin_trust_function_creators=ON"):
        PROVISIONER.verify_phase6_migration_grants(exact, **args)
    with pytest.raises(PROVISIONER.MySQLGrantError, match="log_bin_trust_function_creators=ON"):
        PROVISIONER.verify_phase6_migration_grants(
            exact + ["GRANT SET_USER_ID ON *.* TO 'migration'@'localhost'"], **args
        )
    with pytest.raises(PROVISIONER.MySQLGrantError, match="exact-schema"):
        PROVISIONER.verify_phase6_migration_grants(
            exact[:-1],
            database_name=TARGET,
            partial_revokes=True,
            log_bin=True,
            trust_function_creators=True,
            required_schema_privileges=PROVISIONER.REQUIRED_SCHEMA_PRIVILEGES,
        )
    with pytest.raises(PROVISIONER.MySQLGrantError, match="global privileges"):
        PROVISIONER.verify_phase6_migration_grants(
            exact + ["GRANT SUPER ON *.* TO 'migration'@'localhost'"],
            database_name=TARGET,
            partial_revokes=True,
            log_bin=True,
            trust_function_creators=True,
            required_schema_privileges=PROVISIONER.REQUIRED_SCHEMA_PRIVILEGES,
        )


def test_unnecessary_global_create_or_super_is_rejected():
    with pytest.raises(PROVISIONER.ProvisioningStop, match="unapproved global"):
        PROVISIONER.verify_direct_schema_grants(
            _direct_grants() + ["GRANT CREATE ON *.* TO 'migration'@'%'"] ,
            database_name=TARGET, partial_revokes=True,
            log_bin=False, trust_function_creators=False,
        )
    with pytest.raises(PROVISIONER.ProvisioningStop, match="unapproved global"):
        PROVISIONER.verify_direct_schema_grants(
            _direct_grants() + ["GRANT SUPER ON *.* TO 'migration'@'%'"] ,
            database_name=TARGET, partial_revokes=True,
            log_bin=False, trust_function_creators=False,
        )


def test_partial_revoke_cannot_be_masked_by_direct_grant():
    grants = _direct_grants() + [f"REVOKE TRIGGER ON `{TARGET}`.* FROM 'migration'@'%'"]
    with pytest.raises(PROVISIONER.ProvisioningStop, match="REVOKE"):
        PROVISIONER.verify_direct_schema_grants(
            grants, database_name=TARGET, partial_revokes=True,
            log_bin=False, trust_function_creators=False,
        )


def test_binlog_requires_trust_function_creators_and_rejects_set_user_id_and_super():
    base = _direct_grants()
    PROVISIONER.verify_direct_schema_grants(
        base, database_name=TARGET, partial_revokes=True,
        log_bin=False, trust_function_creators=False,
    )
    PROVISIONER.verify_direct_schema_grants(
        base, database_name=TARGET, partial_revokes=True,
        log_bin=True, trust_function_creators=True,
    )
    with pytest.raises(PROVISIONER.ProvisioningStop, match="log_bin_trust_function_creators=ON"):
        PROVISIONER.verify_direct_schema_grants(
            base, database_name=TARGET, partial_revokes=True,
            log_bin=True, trust_function_creators=False,
        )
    with pytest.raises(PROVISIONER.ProvisioningStop, match="log_bin_trust_function_creators=ON"):
        PROVISIONER.verify_direct_schema_grants(
            base + ["GRANT SET_USER_ID ON *.* TO 'migration'@'%'"],
            database_name=TARGET, partial_revokes=True,
            log_bin=True, trust_function_creators=False,
        )
    with pytest.raises(PROVISIONER.ProvisioningStop, match="unapproved global"):
        PROVISIONER.verify_direct_schema_grants(
            base + ["GRANT SET_USER_ID ON *.* TO 'migration'@'%'"],
            database_name=TARGET, partial_revokes=True,
            log_bin=True, trust_function_creators=True,
        )
    with pytest.raises(PROVISIONER.ProvisioningStop, match="unapproved global"):
        PROVISIONER.verify_direct_schema_grants(
            base + ["GRANT SUPER ON *.* TO 'migration'@'%'"],
            database_name=TARGET, partial_revokes=True,
            log_bin=True, trust_function_creators=True,
        )


def test_stage_b_reuses_supplied_connection_for_upgrade_and_verification():
    connection = _Connection(database=TARGET, grants=_direct_grants())
    engine = _Engine(connection)
    config = SimpleNamespace(attributes={})
    answers = iter((TARGET, "", "", "migrator"))
    upgrades = []
    with (
        patch.object(PROVISIONER, "load_approved_identity", return_value=_approved()),
        patch.object(PROVISIONER, "_connection_engine", return_value=engine),
        patch.object(PROVISIONER, "build_migration_url", return_value=object()),
        patch.object(PROVISIONER, "_load_alembic_config", return_value=config),
        patch.object(PROVISIONER, "_verify_schema", return_value={"application_tables": 28}),
        patch.object(PROVISIONER.command, "upgrade", side_effect=lambda cfg, rev: upgrades.append((cfg, rev))),
        patch("builtins.input", side_effect=lambda *_args: next(answers)),
        patch.object(PROVISIONER, "getpass", return_value="hidden"),
    ):
        assert PROVISIONER.provision_stage_b(TARGET) == TARGET
    assert config.attributes["connection"] is connection
    assert upgrades == [(config, PROVISIONER.TARGET_REVISION)]
    assert connection.events == ["identity"]
    assert engine.disposed


def test_stage_b_fails_before_alembic_when_target_is_not_empty():
    connection = _Connection(
        database=TARGET,
        grants=_direct_grants(),
        tables=[("existing_table",)],
    )
    engine = _Engine(connection)
    answers = iter((TARGET, "", "", "migrator"))
    with (
        patch.object(PROVISIONER, "verify_revision_chain"),
        patch.object(PROVISIONER, "load_approved_identity", return_value=_approved()),
        patch.object(PROVISIONER, "_connection_engine", return_value=engine),
        patch.object(PROVISIONER, "build_migration_url", return_value=object()),
        patch("builtins.input", side_effect=lambda *_args: next(answers)),
        patch.object(PROVISIONER, "getpass", return_value="hidden"),
        patch.object(PROVISIONER.command, "upgrade") as upgrade,
        pytest.raises(PROVISIONER.ProvisioningStop, match="not empty"),
    ):
        PROVISIONER.provision_stage_b(TARGET)
    upgrade.assert_not_called()


def test_stage_b_missing_exact_schema_privilege_fails_before_alembic():
    connection = _Connection(database=TARGET, grants=_direct_grants()[:-1])
    engine = _Engine(connection)
    answers = iter((TARGET, "", "", "migrator"))
    with (
        patch.object(PROVISIONER, "verify_revision_chain"),
        patch.object(PROVISIONER, "load_approved_identity", return_value=_approved()),
        patch.object(PROVISIONER, "_connection_engine", return_value=engine),
        patch.object(PROVISIONER, "build_migration_url", return_value=object()),
        patch("builtins.input", side_effect=lambda *_args: next(answers)),
        patch.object(PROVISIONER, "getpass", return_value="hidden"),
        patch.object(PROVISIONER.command, "upgrade") as upgrade,
        pytest.raises(PROVISIONER.ProvisioningStop, match="lacks direct exact-schema privileges"),
    ):
        PROVISIONER.provision_stage_b(TARGET)
    upgrade.assert_not_called()


def test_stage_b_rejects_partial_revokes_off_before_alembic():
    escaped = [
        f"GRANT {privilege} ON `{ESCAPED_TARGET}`.* TO 'migration'@'%'"
        for privilege in sorted(PROVISIONER.REQUIRED_SCHEMA_PRIVILEGES)
    ]
    connection = _Connection(
        database=TARGET,
        grants=escaped,
        partial_revokes=0,
        log_bin=1,
        trust_creators=1,
    )
    engine = _Engine(connection)
    answers = iter((TARGET, "", "", "migrator"))
    with (
        patch.object(PROVISIONER, "verify_revision_chain"),
        patch.object(PROVISIONER, "load_approved_identity", return_value=_approved()),
        patch.object(PROVISIONER, "_connection_engine", return_value=engine),
        patch.object(PROVISIONER, "build_migration_url", return_value=object()),
        patch("builtins.input", side_effect=lambda *_args: next(answers)),
        patch.object(PROVISIONER, "getpass", return_value="hidden"),
        patch.object(PROVISIONER.command, "upgrade") as upgrade,
        pytest.raises(PROVISIONER.ProvisioningStop, match="partial_revokes=ON"),
    ):
        PROVISIONER.provision_stage_b(TARGET)
    upgrade.assert_not_called()


def test_stage_b_failure_retains_database_without_destructive_sql(capsys):
    connection = _Connection(database=TARGET, grants=_direct_grants())
    engine = _Engine(connection)
    answers = iter((TARGET, "", "", "migrator"))
    with (
        patch.object(PROVISIONER, "verify_revision_chain"),
        patch.object(PROVISIONER, "load_approved_identity", return_value=_approved()),
        patch.object(PROVISIONER, "_connection_engine", return_value=engine),
        patch.object(PROVISIONER, "build_migration_url", return_value=object()),
        patch.object(PROVISIONER, "_load_alembic_config", return_value=SimpleNamespace(attributes={})),
        patch.object(PROVISIONER.command, "upgrade", side_effect=RuntimeError("offline failure")),
        patch("builtins.input", side_effect=lambda *_args: next(answers)),
        patch.object(PROVISIONER, "getpass", return_value="hidden"),
        pytest.raises(PROVISIONER.ProvisioningStop, match="no cleanup or downgrade"),
    ):
        PROVISIONER.provision_stage_b(TARGET)
    assert TARGET in capsys.readouterr().err
    assert not any(any(token in sql.upper() for token in ("DROP", "TRUNCATE", "DELETE")) for sql, _ in connection.statements)


def test_mysql_column_matches_treats_boolean_and_tinyint1_as_equivalent_only_for_booleans():
    from sqlalchemy import Boolean, Column, Integer, String
    from sqlalchemy.dialects import mysql

    dialect = mysql.dialect()
    bool_col = Column("is_active", Boolean(), nullable=False)
    assert PROVISIONER._mysql_column_matches(
        bool_col, {"type": mysql.TINYINT(display_width=1), "nullable": False}, dialect
    )
    assert PROVISIONER._mysql_column_matches(
        bool_col, {"type": Boolean(), "nullable": False}, dialect
    )
    assert not PROVISIONER._mysql_column_matches(
        bool_col, {"type": mysql.TINYINT(display_width=1), "nullable": True}, dialect
    )
    assert not PROVISIONER._mysql_column_matches(
        Column("count", Integer(), nullable=False),
        {"type": mysql.TINYINT(display_width=1), "nullable": False},
        dialect,
    )
    assert not PROVISIONER._mysql_column_matches(
        Column("code", String(80), nullable=False),
        {"type": mysql.VARCHAR(150), "nullable": False},
        dialect,
    )
    assert not PROVISIONER._mysql_column_matches(
        Column("seq", Integer(), nullable=False),
        {"type": mysql.BIGINT(), "nullable": False},
        dialect,
    )


def test_normalize_check_sql_handles_mysql_utf8mb4_and_redundant_parens_strictly():
    norm = PROVISIONER._normalize_check_sql
    # MySQL 8.0.46 reflected form vs SQLAlchemy metadata form
    assert norm("((`status` = _utf8mb4'DRAFT') and (`published_at` is null)) or ((`status` = _utf8mb4'PUBLISHED') and (`published_at` is not null))") == norm(
        "(status = 'DRAFT' AND published_at IS NULL) OR (status = 'PUBLISHED' AND published_at IS NOT NULL)"
    )
    assert norm("(size_bytes > 0)") == norm("size_bytes > 0")
    assert norm("(decision in (_utf8mb4'APPROVED', _utf8mb4'REJECTED'))") == norm(
        "decision IN ('APPROVED', 'REJECTED')"
    )
    # Precedence-significant parentheses must NOT be conflated
    assert norm("a AND (b OR c)") != norm("(a AND b) OR c")
    # Genuinely different expressions must NOT match
    assert norm("status IN ('DRAFT', 'PUBLISHED')") != norm("status IN ('DRAFT')")
    assert norm("size_bytes > 0") != norm("size_bytes >= 0")

