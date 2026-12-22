"""Provision a fresh disposable MySQL database and verify the Phase 6 schema.

This DBA-run utility is deliberately separate from the Phase 5 provisioner.
It never reads application settings, creates application fixtures, or removes
the generated database. A failure after CREATE DATABASE leaves that schema in
place for manual DBA inspection.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
import argparse
from getpass import getpass
import importlib
import os
import re
import secrets
import sys
from pathlib import Path
from uuid import UUID

# Do this before importing app modules so even future imports cannot load the
# application's dotenv configuration in this privileged helper.
os.environ["WORKFLOWX_DISABLE_DOTENV"] = "1"

from alembic import command
from alembic.config import Config
from sqlalchemy import Boolean, CheckConstraint, UniqueConstraint, create_engine, inspect, text
from sqlalchemy.engine import Connection, URL


BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.database.base import Base  # noqa: E402
from app.core.mysql_grants import (  # noqa: E402
    MySQLGrantError,
    parse_show_grants as _parse_mysql_show_grants,
    verify_phase6_migration_grants,
)
import app.models  # noqa: E402,F401


PARENT_REVISION = "f5a91c7d32e4"
PHASE5_PARENT_REVISION = "c4e2bfa61d83"
TARGET_REVISION = "d4c7a18f9b62"
REQUIRED_MYSQL_VERSION = "8.0.46"
APPROVED_IDENTITY_ENV = {
    "endpoint_host": "WORKFLOWX_APPROVED_MYSQL_TEST_HOST",
    "endpoint_port": "WORKFLOWX_APPROVED_MYSQL_TEST_PORT",
    "server_hostname": "WORKFLOWX_APPROVED_MYSQL_TEST_SERVER_HOSTNAME",
    "server_port": "WORKFLOWX_APPROVED_MYSQL_TEST_SERVER_PORT",
    "server_uuid": "WORKFLOWX_APPROVED_MYSQL_TEST_SERVER_UUID",
    "version": "WORKFLOWX_APPROVED_MYSQL_TEST_VERSION",
}
PROTECTED_DATABASE_NAMES = frozenset(
    {
        "workflowx_db",
        "workflowx_migration_test",
        "workflowx_migration_test_stage2_clean",
        "workflowx_phase5_clean_test",
    }
)
DATABASE_NAME_PATTERN = re.compile(r"^workflowx_p6_it_[a-z0-9_]{8,48}$")
TABLE_OPTIONS = {"mysql_engine": "InnoDB", "mysql_charset": "utf8mb4"}
REQUIRED_SCHEMA_PRIVILEGES = frozenset(
    {"CREATE", "ALTER", "INDEX", "REFERENCES", "SELECT", "INSERT", "UPDATE", "TRIGGER"}
)


class ProvisioningStop(RuntimeError):
    """Safe user-facing stop condition that does not contain credentials."""


@dataclass(frozen=True)
class ApprovedMySQLIdentity:
    endpoint_host: str
    endpoint_port: int
    server_hostname: str
    server_port: int
    server_uuid: str
    version: str


@dataclass(frozen=True)
class ActualMySQLIdentity:
    selected_database: str | None
    version: str
    hostname: str
    port: int
    server_uuid: str


def _normalize_host(value: str, label: str) -> str:
    host = value.strip()
    if not host or not re.fullmatch(r"[A-Za-z0-9_.:-]+", host):
        raise ProvisioningStop(f"{label} is missing or invalid.")
    return host.casefold()


def _parse_port(value: str | int, label: str) -> int:
    try:
        port = int(value)
    except (TypeError, ValueError):
        raise ProvisioningStop(f"{label} must be a TCP port from 1 to 65535.") from None
    if not 1 <= port <= 65535:
        raise ProvisioningStop(f"{label} must be a TCP port from 1 to 65535.")
    return port


def load_approved_identity(environ=None) -> ApprovedMySQLIdentity:
    source = os.environ if environ is None else environ
    values = {key: source.get(name, "").strip() for key, name in APPROVED_IDENTITY_ENV.items()}
    missing = [APPROVED_IDENTITY_ENV[key] for key, value in values.items() if not value]
    if missing:
        raise ProvisioningStop("Approved MySQL identity is incomplete: " + ", ".join(missing))
    if values["version"] != REQUIRED_MYSQL_VERSION:
        raise ProvisioningStop(f"Approved MySQL version must be exactly {REQUIRED_MYSQL_VERSION}.")
    try:
        server_uuid = str(UUID(values["server_uuid"]))
    except (TypeError, ValueError):
        raise ProvisioningStop("Approved MySQL server UUID is invalid.") from None
    if server_uuid == "00000000-0000-0000-0000-000000000000":
        raise ProvisioningStop("Approved MySQL server UUID is ambiguous.")
    return ApprovedMySQLIdentity(
        endpoint_host=_normalize_host(values["endpoint_host"], "Approved endpoint host"),
        endpoint_port=_parse_port(values["endpoint_port"], "Approved endpoint port"),
        server_hostname=_normalize_host(values["server_hostname"], "Approved server hostname"),
        server_port=_parse_port(values["server_port"], "Approved server port"),
        server_uuid=server_uuid,
        version=values["version"],
    )


def validate_requested_endpoint(host: str, port: int, approved: ApprovedMySQLIdentity) -> None:
    if (
        _normalize_host(host, "Requested MySQL host") != approved.endpoint_host
        or _parse_port(port, "Requested MySQL port") != approved.endpoint_port
    ):
        raise ProvisioningStop("Requested MySQL host or port differs from approved identity.")


def generate_database_name(*, now: datetime | None = None, suffix: str | None = None) -> str:
    timestamp = (now or datetime.now(UTC)).strftime("%Y%m%d_%H%M%S")
    database_name = f"workflowx_p6_it_{timestamp}_{suffix or secrets.token_hex(5)}".lower()
    validate_database_name(database_name)
    return database_name


def validate_database_name(database_name: str) -> None:
    if not DATABASE_NAME_PATTERN.fullmatch(database_name):
        raise ProvisioningStop("Target must be a valid workflowx_p6_it_* database identifier.")
    normalized = database_name.casefold()
    if normalized in PROTECTED_DATABASE_NAMES or normalized.startswith("workflowx_p5_it_"):
        raise ProvisioningStop("Refusing a protected development or Phase 5 integration database.")


def validate_confirmation(database_name: str, confirmation: str) -> None:
    validate_database_name(database_name)
    if confirmation != database_name:
        raise ProvisioningStop("Confirmation must exactly match the generated database name.")


def create_database_sql(database_name: str) -> str:
    validate_database_name(database_name)
    return (
        f"CREATE DATABASE `{database_name}` "
        "CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci"
    )


def build_dba_url(*, username: str, password: str, host: str, port: int) -> URL:
    """Create a database-free URL with only the fixed PyMySQL charset option."""
    return URL.create(
        "mysql+pymysql",
        username=username,
        password=password,
        host=_normalize_host(host, "Requested MySQL host"),
        port=_parse_port(port, "Requested MySQL port"),
        query={"charset": "utf8mb4"},
    )


def build_migration_url(
    *, username: str, password: str, host: str, port: int, database_name: str
) -> URL:
    validate_database_name(database_name)
    return URL.create(
        "mysql+pymysql",
        username=username,
        password=password,
        host=_normalize_host(host, "Requested MySQL host"),
        port=_parse_port(port, "Requested MySQL port"),
        database=database_name,
        query={"charset": "utf8mb4"},
    )


@dataclass(frozen=True)
class GrantRecord:
    revoked: bool
    privileges: frozenset[str]
    raw_scope: str


def parse_show_grants(lines, *, partial_revokes: bool = True) -> list[GrantRecord]:
    """Use the shared strict parser; never treat unknown grants as no-ops."""
    try:
        parsed = _parse_mysql_show_grants(lines, partial_revokes=partial_revokes)
    except MySQLGrantError:
        raise ProvisioningStop(
            "SHOW GRANTS contains unsupported, ambiguous, or unsafe privilege syntax."
        ) from None
    return [
        GrantRecord(record.revoked, record.privileges, record.raw_scope)
        for record in parsed
    ]


def _reject_role_grants(grant_lines) -> None:
    for value in grant_lines:
        line = str(value).strip()
        if line.upper().startswith("GRANT ") and " ON " not in line.upper():
            raise ProvisioningStop("Role grants are not accepted; use direct reviewed grants only.")


def verify_direct_schema_grants(
    grant_lines,
    *,
    database_name: str,
    partial_revokes: bool,
    log_bin: bool,
    trust_function_creators: bool,
) -> None:
    """Require direct exact-schema grants with no global privileges.

    When binary logging is enabled, log_bin_trust_function_creators=ON is
    required so trigger creation succeeds without global SUPER.
    """
    validate_database_name(database_name)
    _reject_role_grants(grant_lines)
    try:
        verify_phase6_migration_grants(
            grant_lines,
            database_name=database_name,
            partial_revokes=partial_revokes,
            log_bin=log_bin,
            trust_function_creators=trust_function_creators,
            required_schema_privileges=REQUIRED_SCHEMA_PRIVILEGES,
        )
    except MySQLGrantError as exc:
        raise ProvisioningStop(str(exc)) from None


def _canonical_stage_a_schema_scope(scope: str, *, partial_revokes: bool) -> str | None:
    """Decode an exact Stage A schema grant, requiring explicit escaping if needed."""
    value = scope.strip()
    if not value.endswith(".*"):
        return None
    prefix = value[:-2].strip()
    if prefix.startswith("`") and prefix.endswith("`"):
        prefix = prefix[1:-1].replace("``", "`")
    elif prefix.startswith('"') and prefix.endswith('"'):
        prefix = prefix[1:-1].replace('""', '"')
    if partial_revokes:
        if "\\" in prefix:
            return None
        return prefix

    # Without partial_revokes, every grant-pattern wildcard must be escaped.
    decoded: list[str] = []
    index = 0
    while index < len(prefix):
        char = prefix[index]
        if char == "\\":
            index += 1
            if index >= len(prefix) or prefix[index] not in {"_", "%", "\\"}:
                return None
            decoded.append(prefix[index])
        elif char in {"_", "%"}:
            return None
        else:
            decoded.append(char)
        index += 1
    return "".join(decoded)


def verify_stage_a_create_grant(
    grant_lines, *, database_name: str, partial_revokes: bool
) -> None:
    """Require a direct CREATE grant scoped only to this future database."""
    validate_database_name(database_name)
    found = False
    grant_lines = list(grant_lines)
    _reject_role_grants(grant_lines)
    for record in parse_show_grants(grant_lines, partial_revokes=partial_revokes):
        scope = _canonical_stage_a_schema_scope(
            record.raw_scope, partial_revokes=partial_revokes
        )
        if scope == "*" and not record.revoked and not record.privileges.issubset({"USAGE"}):
            raise ProvisioningStop("Stage A rejects global privileges; grant CREATE only on the exact target.")
        if scope == database_name and not record.revoked:
            if not record.privileges.issubset({"CREATE"}):
                raise ProvisioningStop("Stage A identity has privileges beyond exact-schema CREATE.")
        if scope != database_name:
            continue
        if "CREATE" not in record.privileges:
            continue
        if record.revoked:
            raise ProvisioningStop("Stage A CREATE privilege is revoked for the exact target schema.")
        found = True
    if not found:
        raise ProvisioningStop(
            "Stage A requires a direct CREATE grant on the exact generated schema; "
            "global, wildcard, role-only, or ambiguous grants are not accepted."
        )


def verify_empty_target(connection: Connection, database_name: str) -> None:
    selected = connection.execute(text("SELECT DATABASE()")).scalar_one_or_none()
    if selected != database_name:
        raise ProvisioningStop("Migration connection is not selected on the approved target database.")
    revision = connection.execute(text(
        "SELECT table_name FROM information_schema.tables "
        "WHERE table_schema=DATABASE() AND table_name='alembic_version'"
    )).first()
    if revision is not None:
        raise ProvisioningStop("Stage B target already has Alembic state; no migration was started.")
    rows = connection.execute(text(
        "SELECT table_name FROM information_schema.tables WHERE table_schema=DATABASE()"
    )).all()
    if rows:
        raise ProvisioningStop("Stage B target is not empty; no migration was started.")


def _mysql_bool(value) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value == 1
    return str(value).strip().casefold() in {"1", "on", "true", "yes"}


def read_server_identity(connection: Connection) -> ActualMySQLIdentity:
    try:
        row = connection.execute(
            text("SELECT DATABASE(), VERSION(), @@hostname, @@port, @@server_uuid")
        ).one()
    except Exception:
        raise ProvisioningStop("Could not verify MySQL server identity.") from None
    selected_database, version, hostname, port, server_uuid = row
    if not version or not hostname or port is None or not server_uuid:
        raise ProvisioningStop("MySQL returned incomplete identity information.")
    return ActualMySQLIdentity(
        selected_database,
        str(version),
        str(hostname),
        int(port),
        str(server_uuid),
    )


def verify_server_identity(
    actual: ActualMySQLIdentity,
    approved: ApprovedMySQLIdentity,
    *,
    expected_database: str | None = None,
) -> None:
    if actual.selected_database != expected_database:
        if expected_database is None:
            raise ProvisioningStop("Identity connection unexpectedly selected a database.")
        raise ProvisioningStop("Migration connection selected a database other than the approved target.")
    if actual.version != REQUIRED_MYSQL_VERSION or actual.version != approved.version:
        raise ProvisioningStop(f"MySQL server must be exactly version {REQUIRED_MYSQL_VERSION}.")
    if _normalize_host(actual.hostname, "Reported MySQL hostname") != approved.server_hostname:
        raise ProvisioningStop("Reported MySQL hostname differs from approved identity.")
    if actual.port != approved.server_port:
        raise ProvisioningStop("Reported MySQL port differs from approved identity.")
    try:
        actual_uuid = str(UUID(actual.server_uuid))
    except (TypeError, ValueError):
        raise ProvisioningStop("Reported MySQL server UUID is invalid.") from None
    if actual_uuid != approved.server_uuid:
        raise ProvisioningStop("Reported MySQL server UUID differs from approved identity.")


def assert_target_absent(connection: Connection, database_name: str) -> None:
    validate_database_name(database_name)
    if connection.execute(text("SELECT DATABASE()")).scalar_one_or_none() is not None:
        raise ProvisioningStop("Refusing database creation from a selected-schema connection.")
    exists = connection.execute(
        text("SELECT schema_name FROM information_schema.schemata WHERE schema_name=:name"),
        {"name": database_name},
    ).scalar_one_or_none()
    if exists is not None:
        raise ProvisioningStop("Generated target already exists; no database changes were made.")


def _phase5_migration():
    return importlib.import_module("migrations.versions.f5a91c7d32e4_phase5_request_management")


def _phase6_migration():
    return importlib.import_module("migrations.versions.d4c7a18f9b62_phase6_workflow_foundation")


def verify_revision_chain() -> None:
    phase5 = _phase5_migration()
    phase6 = _phase6_migration()
    if (
        phase5.revision != PARENT_REVISION
        or phase5.down_revision != PHASE5_PARENT_REVISION
        or phase6.down_revision != PARENT_REVISION
    ):
        raise ProvisioningStop("Phase 6 migration chain does not descend from Phase 5 revision.")
    if phase6.revision != TARGET_REVISION:
        raise ProvisioningStop("Phase 6 migration revision differs from the approved target.")


def _load_alembic_config() -> Config:
    config_path = (BACKEND_ROOT / "alembic.ini").resolve()
    config = Config(str(config_path))
    config.set_main_option("script_location", str((config_path.parent / "migrations").resolve()))
    return config


def _expected_trigger_tables(phase5, phase6) -> dict[str, tuple[str, str]]:
    expected = {
        phase5.UPDATE_TRIGGER: ("request_template_versions", "UPDATE"),
        phase5.DELETE_TRIGGER: ("request_template_versions", "DELETE"),
    }
    phase6_tables = {
        "workflow_version_update": "workflow_versions",
        "workflow_version_delete": "workflow_versions",
        "workflow_step_insert": "workflow_steps",
        "workflow_step_update": "workflow_steps",
        "workflow_step_delete": "workflow_steps",
        "decision_update": "approval_decisions",
        "decision_delete": "approval_decisions",
        "candidate_update": "approval_task_candidates",
        "candidate_delete": "approval_task_candidates",
        "history_update": "workflow_history",
        "history_delete": "workflow_history",
    }
    for key, trigger_name in phase6.TRIGGERS.items():
        event_name = "INSERT" if key.endswith("insert") else "UPDATE" if key.endswith("update") else "DELETE"
        expected[trigger_name] = (phase6_tables[key], event_name)
    return expected


def _strip_outer_parens(expr: str) -> str:
    while expr.startswith("(") and expr.endswith(")"):
        depth = 0
        in_quote = False
        wrapped = True
        for index, char in enumerate(expr):
            if char == "'" and (index == 0 or expr[index - 1] != "\\"):
                in_quote = not in_quote
            elif not in_quote:
                if char == "(":
                    depth += 1
                elif char == ")":
                    depth -= 1
                    if depth == 0 and index < len(expr) - 1:
                        wrapped = False
                        break
        if not wrapped or depth != 0:
            break
        expr = expr[1:-1]
    return expr


def _split_top_level(expr: str, keyword: str) -> list[str]:
    parts: list[str] = []
    depth = 0
    in_quote = False
    start = 0
    index = 0
    kw_len = len(keyword)
    while index < len(expr):
        char = expr[index]
        if char == "'" and (index == 0 or expr[index - 1] != "\\"):
            in_quote = not in_quote
        elif not in_quote:
            if char == "(":
                depth += 1
            elif char == ")":
                depth -= 1
            elif depth == 0 and expr[index : index + kw_len] == keyword:
                prev_ok = index == 0 or not (expr[index - 1].isalnum() or expr[index - 1] == "_")
                next_ok = index + kw_len == len(expr) or not (
                    expr[index + kw_len].isalnum() or expr[index + kw_len] == "_"
                )
                if prev_ok and next_ok:
                    parts.append(expr[start:index])
                    start = index + kw_len
                    index += kw_len
                    continue
        index += 1
    parts.append(expr[start:])
    return parts


def _canonicalize_boolean_expr(expr: str) -> str:
    expr = _strip_outer_parens(expr)
    or_parts = _split_top_level(expr, "or")
    if len(or_parts) > 1:
        return "or".join(_canonicalize_boolean_expr(part) for part in or_parts)
    and_parts = _split_top_level(expr, "and")
    if len(and_parts) > 1:
        rendered: list[str] = []
        for part in and_parts:
            canon = _canonicalize_boolean_expr(part)
            if len(_split_top_level(canon, "or")) > 1:
                rendered.append(f"({canon})")
            else:
                rendered.append(canon)
        return "and".join(rendered)
    return expr


def _normalize_check_sql(value: str) -> str:
    compact = re.sub(r"\s+|`", "", value).casefold()
    compact = re.sub(r"_utf8mb4(?=')", "", compact)
    return _canonicalize_boolean_expr(compact)


def _mysql_column_matches(expected_column, actual_column, dialect) -> bool:
    expected_type = expected_column.type.compile(dialect=dialect).casefold()
    actual_type = actual_column["type"].compile(dialect=dialect).casefold()
    if expected_column.nullable != actual_column["nullable"]:
        return False
    if expected_type == actual_type:
        return True
    # MySQL stores SQLAlchemy Boolean (BOOL) as TINYINT(1).
    return (
        isinstance(expected_column.type, Boolean)
        and expected_type == "bool"
        and actual_type == "tinyint(1)"
    )


def _verify_schema(connection: Connection, database_name: str) -> dict[str, int]:
    phase5 = _phase5_migration()
    phase6 = _phase6_migration()
    expected_tables = set(Base.metadata.tables)
    selected = connection.execute(text("SELECT DATABASE()")).scalar_one_or_none()
    if selected != database_name:
        raise ProvisioningStop("Selected schema differs from the generated Phase 6 database.")
    revisions = connection.execute(text("SELECT version_num FROM alembic_version")).scalars().all()
    if revisions != [TARGET_REVISION]:
        raise ProvisioningStop("Alembic revision is not the required Phase 6 revision.")

    table_rows = connection.execute(
        text(
            "SELECT table_name, engine, table_collation FROM information_schema.tables "
            "WHERE table_schema=DATABASE() AND table_type='BASE TABLE' "
            "AND table_name <> 'alembic_version'"
        )
    ).all()
    if {str(row[0]) for row in table_rows} != expected_tables:
        raise ProvisioningStop("Application table set differs from shared SQLAlchemy metadata.")
    if any(
        row[1] != "InnoDB" or not str(row[2]).casefold().startswith("utf8mb4_")
        for row in table_rows
    ):
        raise ProvisioningStop("Every application table must use InnoDB and utf8mb4.")

    inspector = inspect(connection)
    expected_fks = {}
    expected_indexes = {}
    expected_unique = {}
    expected_checks = {}
    for table_name in sorted(expected_tables):
        table = Base.metadata.tables[table_name]
        reflected_columns = inspector.get_columns(table_name)
        actual_columns = {column["name"] for column in reflected_columns}
        if actual_columns != set(table.columns.keys()):
            raise ProvisioningStop(f"Column set differs for application table {table_name}.")
        reflected_by_name = {column["name"]: column for column in reflected_columns}
        for expected_column in table.columns:
            actual_column = reflected_by_name[expected_column.name]
            if not _mysql_column_matches(expected_column, actual_column, connection.dialect):
                raise ProvisioningStop(
                    f"Type or nullability differs for {table_name}.{expected_column.name}."
                )
        actual_pk = inspector.get_pk_constraint(table_name).get("constrained_columns") or []
        expected_pk = list(table.primary_key.columns.keys())
        if actual_pk != expected_pk:
            raise ProvisioningStop(f"Primary key differs for application table {table_name}.")
        for constraint in table.foreign_key_constraints:
            if constraint.name:
                elements = list(constraint.elements)
                expected_fks[constraint.name] = (
                    [element.parent.name for element in elements],
                    elements[0].column.table.name,
                    [element.column.name for element in elements],
                )
        for index in table.indexes:
            if index.name:
                expected_indexes[index.name] = [column.name for column in index.columns]
        for constraint in table.constraints:
            if isinstance(constraint, UniqueConstraint) and constraint.name:
                expected_unique[constraint.name] = list(constraint.columns.keys())
            elif isinstance(constraint, CheckConstraint) and constraint.name:
                expected_checks[constraint.name] = _normalize_check_sql(str(constraint.sqltext))

    actual_fks = {}
    actual_indexes = {}
    actual_unique = {}
    for table_name in sorted(expected_tables):
        for fk in inspector.get_foreign_keys(table_name):
            if fk.get("name"):
                actual_fks[fk["name"]] = (
                    fk["constrained_columns"], fk["referred_table"], fk["referred_columns"]
                )
        for index in inspector.get_indexes(table_name):
            if index.get("name"):
                actual_indexes[index["name"]] = index.get("column_names")
        for unique in inspector.get_unique_constraints(table_name):
            if unique.get("name"):
                actual_unique[unique["name"]] = unique.get("column_names")
    if any(actual_fks.get(name) != signature for name, signature in expected_fks.items()):
        raise ProvisioningStop("One or more tenant-aware application foreign keys are missing or incorrect.")
    if any(actual_indexes.get(name) != columns for name, columns in expected_indexes.items()):
        raise ProvisioningStop("One or more application indexes are missing or incorrect.")
    if any(actual_unique.get(name) != columns for name, columns in expected_unique.items()):
        raise ProvisioningStop("One or more application unique constraints are missing or incorrect.")
    reflected_checks = {
        constraint["name"]: _normalize_check_sql(str(constraint["sqltext"]))
        for table_name in sorted(expected_tables)
        for constraint in inspector.get_check_constraints(table_name)
        if constraint.get("name")
    }
    if any(reflected_checks.get(name) != expression for name, expression in expected_checks.items()):
        raise ProvisioningStop("One or more application CHECK constraints are missing or incorrect.")

    # A freshly migrated test schema must contain migration catalog seeds only.
    for table_name in sorted(expected_tables - {"permissions"}):
        if connection.execute(text(f"SELECT 1 FROM `{table_name}` LIMIT 1")).first():
            raise ProvisioningStop("Unexpected application data exists in the fresh Phase 6 database.")
    expected_permissions = {
        code for code, _description in phase5.REQUEST_PERMISSIONS
    } | {code for code, _description in phase6.APPROVER_PERMISSIONS}
    actual_permissions = set(connection.execute(text("SELECT code FROM permissions")).scalars())
    if actual_permissions != expected_permissions:
        raise ProvisioningStop("Permission catalog does not exactly match Phase 5 and Phase 6 seeds.")

    trigger_specs = _expected_trigger_tables(phase5, phase6)
    trigger_rows = connection.execute(text(
        "SELECT trigger_name, event_manipulation, action_timing, event_object_table, action_statement "
        "FROM information_schema.triggers WHERE trigger_schema=DATABASE()"
    )).all()
    observed = {str(row[0]): (str(row[3]), str(row[1])) for row in trigger_rows}
    if observed != trigger_specs or any(str(row[2]).upper() != "BEFORE" for row in trigger_rows):
        raise ProvisioningStop("Phase 5/6 trigger set, timing, or table mapping is incorrect.")
    for name, table_event in trigger_specs.items():
        row = next(row for row in trigger_rows if row[0] == name)
        body = str(row[4]).casefold()
        if "signal" not in body:
            raise ProvisioningStop(f"Trigger {name} does not contain a MySQL rejection action.")
        if table_event[0] in {"workflow_versions", "workflow_steps", "request_template_versions"}:
            if "published" not in body:
                raise ProvisioningStop(f"Published-object trigger {name} lacks its publication guard.")

    return {
        "application_tables": len(table_rows),
        "foreign_keys": len(expected_fks),
        "indexes": len(expected_indexes),
        "unique_constraints": len(expected_unique),
        "check_constraints": len(expected_checks),
        "permission_seeds": len(expected_permissions),
        "verified_triggers": len(trigger_specs),
    }


def _connection_engine(url: URL):
    try:
        return create_engine(
            url,
            pool_pre_ping=True,
            hide_parameters=True,
            echo=False,
            connect_args={"connect_timeout": 5},
        )
    except Exception:
        raise ProvisioningStop("Could not initialize the MySQL connection.") from None


def _prompt_endpoint(approved: ApprovedMySQLIdentity) -> tuple[str, int]:
    host = input(f"Approved MySQL host [{approved.endpoint_host}]: ").strip() or approved.endpoint_host
    port = _parse_port(
        input(f"Approved MySQL port [{approved.endpoint_port}]: ").strip() or str(approved.endpoint_port),
        "Requested MySQL port",
    )
    validate_requested_endpoint(host, port, approved)
    return host, port


def _prompt_credentials(label: str) -> tuple[str, str]:
    username = input(f"{label} username: ").strip()
    password = getpass(f"{label} password (hidden): ")
    if not username or not password:
        raise ProvisioningStop(f"{label} username and hidden password are required.")
    return username, password


def provision_stage_a() -> str:
    """Create an empty database only. This stage never invokes Alembic."""
    approved = load_approved_identity()
    database_name = generate_database_name()
    print(f"Generated Phase 6 integration database: {database_name}")
    validate_confirmation(database_name, input("Type the complete database name to authorize creation: "))
    host, port = _prompt_endpoint(approved)
    username, password = _prompt_credentials("Stage A database-creation DBA")
    engine = _connection_engine(build_dba_url(
        username=username, password=password, host=host, port=port
    ))
    creation_attempted = False
    try:
        with engine.connect() as connection:
            verify_server_identity(read_server_identity(connection), approved)
            assert_target_absent(connection, database_name)
            try:
                partial_revokes = connection.execute(text(
                    "SELECT @@GLOBAL.partial_revokes"
                )).scalar_one()
                grants = connection.execute(text("SHOW GRANTS")).scalars().all()
            except Exception:
                raise ProvisioningStop(
                    "Could not verify the Stage A exact-schema CREATE grant; no database was created."
                ) from None
            verify_stage_a_create_grant(
                grants,
                database_name=database_name,
                partial_revokes=_mysql_bool(partial_revokes),
            )
            creation_attempted = True
            connection.exec_driver_sql(create_database_sql(database_name))
            if connection.in_transaction():
                connection.commit()
        print(f"Created empty utf8mb4 database: {database_name}")
        print("Stage A complete. No Alembic migration was run.")
        return database_name
    except ProvisioningStop:
        if creation_attempted:
            print(f"Database retained for manual inspection: {database_name}", file=sys.stderr)
        raise
    except Exception:
        if creation_attempted:
            print(f"Stage A failed; database may exist and is retained: {database_name}", file=sys.stderr)
        raise ProvisioningStop(
            "Stage A failed. Inspect the target manually; no cleanup or migration was attempted."
        ) from None
    finally:
        engine.dispose()


def provision_stage_b(database_name: str) -> str:
    """Migrate a Stage A schema using distinct credentials and exact grants."""
    verify_revision_chain()
    validate_database_name(database_name)
    validate_confirmation(database_name, input("Type the complete Stage A database name to authorize migration: "))
    approved = load_approved_identity()
    host, port = _prompt_endpoint(approved)
    username, password = _prompt_credentials("Stage B migration")
    engine = _connection_engine(build_migration_url(
        username=username, password=password, host=host, port=port,
        database_name=database_name,
    ))
    try:
        with engine.connect() as connection:
            actual = read_server_identity(connection)
            verify_server_identity(
                ActualMySQLIdentity(
                    actual.selected_database, actual.version, actual.hostname,
                    actual.port, actual.server_uuid,
                ),
                approved,
                expected_database=database_name,
            )
            verify_empty_target(connection, database_name)
            try:
                partial_revokes, log_bin, trust_creators = connection.execute(text(
                    "SELECT @@GLOBAL.partial_revokes, @@GLOBAL.log_bin, "
                    "@@GLOBAL.log_bin_trust_function_creators"
                )).one()
                grants = connection.execute(text("SHOW GRANTS")).scalars().all()
            except Exception:
                raise ProvisioningStop(
                    "Could not inspect migration identity grant scope and trigger prerequisites; "
                    "Alembic was not started."
                ) from None
            if not _mysql_bool(partial_revokes):
                raise ProvisioningStop(
                    "Stage B requires @@GLOBAL.partial_revokes=ON so exact schema grants "
                    "with underscores are unambiguous for the Phase 5/6 migration preflights; "
                    "Alembic was not started."
                )
            verify_direct_schema_grants(
                grants,
                database_name=database_name,
                partial_revokes=_mysql_bool(partial_revokes),
                log_bin=_mysql_bool(log_bin),
                trust_function_creators=_mysql_bool(trust_creators),
            )
            alembic_config = _load_alembic_config()
            alembic_config.attributes["connection"] = connection
            command.upgrade(alembic_config, TARGET_REVISION)
            if connection.in_transaction():
                connection.commit()
            counts = _verify_schema(connection, database_name)
            print(
                f"Verified revision {TARGET_REVISION}: "
                + ", ".join(f"{key}={value}" for key, value in counts.items())
            )
            print(f"Database retained: {database_name}")
            return database_name
    except ProvisioningStop:
        print(f"Database retained for manual inspection: {database_name}", file=sys.stderr)
        raise
    except Exception:
        print(f"Migration failed; database retained for manual inspection: {database_name}", file=sys.stderr)
        raise ProvisioningStop(
            "Stage B failed. Inspect the database manually; no cleanup or downgrade was attempted."
        ) from None
    finally:
        engine.dispose()


def main() -> int:
    try:
        parser = argparse.ArgumentParser(description="Two-stage Phase 6 MySQL provisioner")
        parser.add_argument("stage", choices=("create", "migrate"))
        parser.add_argument("--database-name", help="Stage A generated name, required for migrate")
        args = parser.parse_args()
        if args.stage == "create":
            if args.database_name:
                raise ProvisioningStop("--database-name is accepted only for the migrate stage.")
            provision_stage_a()
        else:
            if not args.database_name:
                raise ProvisioningStop("Stage B requires --database-name from Stage A.")
            provision_stage_b(args.database_name)
        return 0
    except ProvisioningStop as exc:
        print(f"STOP: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
