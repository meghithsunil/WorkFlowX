"""DBA-run, isolated MySQL verification for Phase 5 request migrations.

This script prompts for connection details only when run interactively. It never
uses DATABASE_URL, writes a URL to disk, drops a database, or runs a downgrade.
The DBA identity must be authorized to create the disposable schema and meet the
schema DDL/DML, TRIGGER, and conditional SUPER requirements in the recovery guide.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from getpass import getpass
import importlib
import os
import re
import secrets
import sys
import traceback
from pathlib import Path
from uuid import UUID, uuid4

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import Connection, URL
from sqlalchemy.exc import DBAPIError


BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.database.base import Base  # noqa: E402
import app.models  # noqa: E402,F401


PARENT_REVISION = "c4e2bfa61d83"
TARGET_REVISION = "f5a91c7d32e4"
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
PHASE4_TABLES = frozenset(
    {
        "organizations",
        "permissions",
        "users",
        "departments",
        "organization_memberships",
        "roles",
        "department_memberships",
        "membership_roles",
        "role_permissions",
        "platform_administrators",
        "organization_applications",
        "organization_invitations",
        "audit_events",
    }
)


class VerificationStop(RuntimeError):
    """Safe, user-facing stop condition with no connection details."""


def _redact_diagnostic_text(value: str, sensitive_values=()) -> str:
    """Redact connection URLs and credential-like values from exception output."""
    # Redact complete URLs first, including percent-encoded usernames/passwords.
    value = re.sub(
        r"(?i)\b[a-z][a-z0-9+.-]*://[^\s)\]}'\"]+",
        "[REDACTED CONNECTION URL]",
        value,
    )
    value = re.sub(
        r"(?i)\b(password|passwd|pwd|token|secret|api[_-]?key|access[_-]?token|"
        r"refresh[_-]?token|authorization)(\s*[=:]\s*)(?:\"[^\"]*\"|'[^']*'|[^\s,;]+)",
        r"\1\2[REDACTED]",
        value,
    )
    for secret in sorted((item for item in sensitive_values if item), key=len, reverse=True):
        value = value.replace(str(secret), "[REDACTED]")
    return value


def _run_alembic_upgrade(
    alembic_config: Config,
    revision: str,
    *,
    operation_label: str,
    sensitive_values=(),
) -> None:
    """Run one labeled Alembic upgrade and emit a redacted full traceback on failure."""
    try:
        command.upgrade(alembic_config, revision)
    except Exception as exc:
        diagnostic = "".join(traceback.format_exception(exc))
        diagnostic = _redact_diagnostic_text(diagnostic, sensitive_values)
        print(
            f"{operation_label} failed; redacted diagnostic traceback follows:",
            file=sys.stderr,
        )
        print(diagnostic, file=sys.stderr, end="" if diagnostic.endswith("\n") else "\n")
        raise VerificationStop(
            f"{operation_label} failed; see redacted traceback above."
        ) from None


def _load_alembic_config() -> Config:
    """Load Alembic configuration with paths anchored to the ini file."""
    config_path = (BACKEND_ROOT / "alembic.ini").resolve()
    config = Config(str(config_path))
    migrations_path = (config_path.parent / "migrations").resolve()
    config.set_main_option("script_location", str(migrations_path))
    return config


@dataclass(frozen=True)
class ApprovedMySQLIdentity:
    """Reviewed connection endpoint and server identity, separate from credentials."""

    endpoint_host: str
    endpoint_port: int
    server_hostname: str
    server_port: int
    server_uuid: str
    version: str


@dataclass(frozen=True)
class ActualMySQLIdentity:
    """Server identity reported by the no-database MySQL connection."""

    selected_database: str | None
    version: str
    hostname: str
    port: int
    server_uuid: str


def _normalize_host(value: str, *, label: str) -> str:
    host = value.strip()
    if not host or not re.fullmatch(r"[A-Za-z0-9_.:-]+", host):
        raise VerificationStop(f"{label} is missing or invalid in the approved server identity.")
    return host.casefold()


def _parse_port(value: str, *, label: str) -> int:
    try:
        port = int(value)
    except (TypeError, ValueError) as exc:
        raise VerificationStop(f"{label} must be an integer from 1 to 65535.") from exc
    if not 1 <= port <= 65535:
        raise VerificationStop(f"{label} must be an integer from 1 to 65535.")
    return port


def _normalize_server_uuid(value: str, *, label: str) -> str:
    try:
        normalized = str(UUID(value))
    except (TypeError, ValueError) as exc:
        raise VerificationStop(f"{label} is missing or invalid.") from exc
    if normalized == "00000000-0000-0000-0000-000000000000":
        raise VerificationStop(f"{label} is ambiguous.")
    return normalized


def load_approved_mysql_identity(environ=None) -> ApprovedMySQLIdentity:
    """Load reviewed, non-secret server identity values from process environment."""
    source = os.environ if environ is None else environ
    values = {field: source.get(name, "").strip() for field, name in APPROVED_IDENTITY_ENV.items()}
    missing = [APPROVED_IDENTITY_ENV[field] for field, value in values.items() if not value]
    if missing:
        raise VerificationStop(
            "Approved MySQL test-server identity is incomplete; configure and review: "
            + ", ".join(missing)
        )
    if values["version"] != REQUIRED_MYSQL_VERSION:
        raise VerificationStop(
            f"Approved MySQL test-server version must be {REQUIRED_MYSQL_VERSION}."
        )
    return ApprovedMySQLIdentity(
        endpoint_host=_normalize_host(
            values["endpoint_host"], label=APPROVED_IDENTITY_ENV["endpoint_host"]
        ),
        endpoint_port=_parse_port(
            values["endpoint_port"], label=APPROVED_IDENTITY_ENV["endpoint_port"]
        ),
        server_hostname=_normalize_host(
            values["server_hostname"], label=APPROVED_IDENTITY_ENV["server_hostname"]
        ),
        server_port=_parse_port(
            values["server_port"], label=APPROVED_IDENTITY_ENV["server_port"]
        ),
        server_uuid=_normalize_server_uuid(
            values["server_uuid"], label=APPROVED_IDENTITY_ENV["server_uuid"]
        ),
        version=values["version"],
    )


def validate_requested_endpoint(host: str, port: int, approved: ApprovedMySQLIdentity) -> None:
    """Reject unapproved endpoints before opening a network connection."""
    normalized_host = _normalize_host(host, label="Requested MySQL host")
    if normalized_host != approved.endpoint_host or port != approved.endpoint_port:
        raise VerificationStop("Requested MySQL host or port does not match the approved test endpoint.")


def read_actual_mysql_identity(connection: Connection) -> ActualMySQLIdentity:
    """Read identity before selecting/creating any database, without exposing errors."""
    try:
        row = connection.execute(
            text(
                "SELECT DATABASE(), VERSION(), @@hostname, @@port, @@server_uuid"
            )
        ).one()
    except Exception:
        raise VerificationStop(
            "Could not read the MySQL server identity; no database was created."
        ) from None
    selected_database, version, hostname, port, server_uuid = row
    if not version or not hostname or port is None or not server_uuid:
        raise VerificationStop("MySQL returned incomplete server identity information.")
    return ActualMySQLIdentity(
        selected_database=selected_database,
        version=str(version),
        hostname=str(hostname),
        port=int(port),
        server_uuid=str(server_uuid),
    )


def verify_mysql_identity(
    actual: ActualMySQLIdentity, approved: ApprovedMySQLIdentity
) -> None:
    """Require an unselected database and exact approved server identity match."""
    if actual.selected_database is not None:
        raise VerificationStop("Refusing to continue: MySQL selected a database before verification.")
    if actual.version != REQUIRED_MYSQL_VERSION or actual.version != approved.version:
        raise VerificationStop(f"MySQL server version must match {REQUIRED_MYSQL_VERSION} exactly.")
    if _normalize_host(actual.hostname, label="Reported MySQL hostname") != approved.server_hostname:
        raise VerificationStop("Reported MySQL server hostname does not match the approved identity.")
    if actual.port != approved.server_port:
        raise VerificationStop("Reported MySQL server port does not match the approved identity.")
    if _normalize_server_uuid(actual.server_uuid, label="Reported MySQL server UUID") != approved.server_uuid:
        raise VerificationStop("Reported MySQL server UUID does not match the approved identity.")


def generate_database_name(*, now: datetime | None = None, suffix: str | None = None) -> str:
    """Generate a unique, safe MySQL identifier for this disposable verification."""
    timestamp = (now or datetime.now(UTC)).strftime("%Y%m%d_%H%M%S")
    unique_suffix = suffix or secrets.token_hex(5)
    name = f"workflowx_p5_clean_{timestamp}_{unique_suffix}".lower()
    validate_database_name(name)
    return name


def validate_database_name(database_name: str) -> None:
    """Reject protected schemas and identifiers unsafe to interpolate as SQL names."""
    if not re.fullmatch(r"[a-z][a-z0-9_]{0,63}", database_name):
        raise VerificationStop("Disposable database name is not a valid MySQL identifier.")
    if database_name.casefold() in PROTECTED_DATABASE_NAMES:
        raise VerificationStop("Refusing to use a protected development or migration-test database.")


def assert_database_absent(connection: Connection, database_name: str) -> None:
    """Require a no-default-schema connection and verify the target does not exist."""
    validate_database_name(database_name)
    current = connection.execute(text("SELECT DATABASE()")).scalar_one()
    if current is not None:
        raise VerificationStop("Refusing to continue: the server connection already selected a database.")
    found = connection.execute(
        text("SELECT schema_name FROM information_schema.schemata WHERE schema_name = :name"),
        {"name": database_name},
    ).scalar_one_or_none()
    if found is not None:
        raise VerificationStop("Disposable database already exists; no database changes were made.")


def create_database_sql(database_name: str) -> str:
    """Build CREATE DATABASE SQL only after strict identifier validation."""
    validate_database_name(database_name)
    return (
        f"CREATE DATABASE `{database_name}` "
        "CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci"
    )


def assert_selected_database(connection: Connection, database_name: str) -> None:
    """Require the active schema to equal the generated disposable target."""
    selected = connection.execute(text("SELECT DATABASE()")).scalar_one()
    if selected != database_name:
        raise VerificationStop("Selected MySQL database does not match the disposable target.")


def _commit_if_active(connection: Connection) -> None:
    if connection.in_transaction():
        connection.commit()


def _migration_module():
    return importlib.import_module(
        "migrations.versions.f5a91c7d32e4_phase5_request_management"
    )


def _revision(connection: Connection) -> str | None:
    return connection.execute(
        text("SELECT version_num FROM alembic_version")
    ).scalar_one_or_none()


def _assert_table_set(connection: Connection, expected: frozenset[str]) -> None:
    actual = frozenset(
        connection.execute(
            text(
                "SELECT table_name FROM information_schema.tables "
                "WHERE table_schema = DATABASE() AND table_type = 'BASE TABLE' "
                "AND table_name <> 'alembic_version'"
            )
        ).scalars()
    )
    if actual != expected:
        raise VerificationStop("Application table set differs from the expected migration state.")


def _assert_innodb_utf8mb4(table_rows) -> None:
    """Validate table engine/charset without relying on driver column casing."""
    if len(table_rows) != 20 or any(
        row[1] != "InnoDB" or not str(row[2]).startswith("utf8mb4")
        for row in table_rows
    ):
        raise VerificationStop("One or more application tables are not InnoDB/utf8mb4.")


def _trigger_descriptors(trigger_rows) -> set[tuple[str, str, str, str]]:
    """Extract trigger metadata by position to tolerate MySQL's uppercase keys."""
    return {(row[0], row[1], row[2], row[3]) for row in trigger_rows}


def _insert_owner_fixture(connection: Connection) -> dict[str, str]:
    """Create uniquely tagged organization and system Owner after Phase 4 baseline."""
    tag = uuid4().hex
    org_id, user_id, membership_id, owner_id = (uuid4().hex for _ in range(4))
    now = datetime.now(UTC).replace(tzinfo=None)
    with connection.begin():
        # Keep the read and fixture writes in one explicit transaction. A
        # standalone SELECT would trigger SQLAlchemy autobegin, making the
        # following connection.begin() fail with InvalidRequestError.
        owner_count = connection.execute(
            text("SELECT COUNT(*) FROM roles WHERE name = 'Owner' AND is_system = 1")
        ).scalar_one()
        if owner_count != 0:
            raise VerificationStop(
                "Fresh Phase 4 baseline unexpectedly contains system Owner roles; stopping before fixture creation."
            )

        connection.execute(
            text(
                "INSERT INTO organizations "
                "(id,name,slug,status,is_active,created_at,updated_at) "
                "VALUES (:id,:name,:slug,'pending_verification',0,:now,:now)"
            ),
            {
                "id": org_id,
                "name": f"Phase 5 disposable verification {tag[:8]}",
                "slug": f"p5-verify-{tag[:20]}",
                "now": now,
            },
        )
        connection.execute(
            text(
                "INSERT INTO users "
                "(id,email,password_hash,display_name,is_active,email_verified,created_at,updated_at) "
                "VALUES (:id,:email,'verification-only-placeholder',:name,1,0,:now,:now)"
            ),
            {
                "id": user_id,
                "email": f"p5-verify-{tag}@example.invalid",
                "name": "Disposable Phase 5 verification fixture",
                "now": now,
            },
        )
        connection.execute(
            text(
                "INSERT INTO organization_memberships "
                "(id,organization_id,user_id,status,created_at,updated_at) "
                "VALUES (:id,:org,:user,'active',:now,:now)"
            ),
            {"id": membership_id, "org": org_id, "user": user_id, "now": now},
        )
        connection.execute(
            text(
                "INSERT INTO roles "
                "(id,organization_id,name,is_system,is_active,created_at,updated_at) "
                "VALUES (:id,:org,'Owner',1,1,:now,:now)"
            ),
            {"id": owner_id, "org": org_id, "now": now},
        )
    return {
        "tag": tag,
        "organization_id": org_id,
        "user_id": user_id,
        "membership_id": membership_id,
        "owner_role_id": owner_id,
    }


def _verify_schema_objects(connection: Connection, fixture: dict[str, str]) -> dict[str, int]:
    migration = _migration_module()
    expected_tables = PHASE4_TABLES | frozenset(migration.REQUEST_TABLES)
    _assert_table_set(connection, expected_tables)

    tables = connection.execute(
        text(
            "SELECT table_name, engine, table_collation FROM information_schema.tables "
            "WHERE table_schema = DATABASE() AND table_type = 'BASE TABLE' "
            "AND table_name <> 'alembic_version'"
        )
    ).all()
    _assert_innodb_utf8mb4(tables)

    inspector = inspect(connection)
    request_tables = migration.REQUEST_TABLES
    for table_name in request_tables:
        expected_columns = set(Base.metadata.tables[table_name].columns.keys())
        actual_columns = {column["name"] for column in inspector.get_columns(table_name)}
        if actual_columns != expected_columns:
            raise VerificationStop(f"Column set mismatch in {table_name}.")

    expected_fks = {
        constraint.name
        for table_name in request_tables
        for constraint in Base.metadata.tables[table_name].foreign_key_constraints
        if constraint.name
    }
    actual_fks = {
        fk["name"]
        for table_name in request_tables
        for fk in inspector.get_foreign_keys(table_name)
        if fk["name"]
    }
    if not expected_fks.issubset(actual_fks):
        raise VerificationStop("One or more tenant-aware request foreign keys are missing.")

    expected_indexes = {
        index.name
        for table_name in request_tables
        for index in Base.metadata.tables[table_name].indexes
        if index.name
    }
    actual_indexes = {
        index["name"]
        for table_name in request_tables
        for index in inspector.get_indexes(table_name)
        if index["name"]
    }
    if not expected_indexes.issubset(actual_indexes):
        raise VerificationStop("One or more request indexes are missing.")

    expected_unique = {
        constraint.name
        for table_name in request_tables
        for constraint in Base.metadata.tables[table_name].constraints
        if constraint.__class__.__name__ == "UniqueConstraint" and constraint.name
    }
    actual_unique = {
        constraint["name"]
        for table_name in request_tables
        for constraint in inspector.get_unique_constraints(table_name)
        if constraint["name"]
    }
    if not expected_unique.issubset(actual_unique):
        raise VerificationStop("One or more request unique constraints are missing.")

    expected_checks = {
        constraint.name
        for table_name in request_tables
        for constraint in Base.metadata.tables[table_name].constraints
        if constraint.__class__.__name__ == "CheckConstraint" and constraint.name
    }
    actual_checks = set(
        connection.execute(
            text(
                "SELECT constraint_name FROM information_schema.table_constraints "
                "WHERE constraint_schema = DATABASE() AND constraint_type = 'CHECK' "
                "AND table_name IN (" + ",".join(f":t{i}" for i in range(len(request_tables))) + ")"
            ),
            {f"t{i}": name for i, name in enumerate(request_tables)},
        ).scalars()
    )
    if not expected_checks.issubset(actual_checks):
        raise VerificationStop("One or more request CHECK constraints are missing.")

    expected_codes = set(migration.REQUEST_PERMISSION_CODES)
    code_params = {f"p{i}": code for i, code in enumerate(expected_codes)}
    code_marks = ",".join(f":{key}" for key in code_params)
    actual_codes = set(
        connection.execute(
            text(f"SELECT code FROM permissions WHERE code IN ({code_marks})"), code_params
        ).scalars()
    )
    if actual_codes != expected_codes:
        raise VerificationStop("The request permission catalog does not contain all nine codes.")

    owner_codes = set(
        connection.execute(
            text(
                "SELECT p.code FROM role_permissions rp "
                "JOIN permissions p ON p.id = rp.permission_id "
                "WHERE rp.role_id = :role_id"
            ),
            {"role_id": fixture["owner_role_id"]},
        ).scalars()
    )
    if not expected_codes.issubset(owner_codes):
        raise VerificationStop("The test system Owner is missing one or more request permissions.")

    trigger_rows = connection.execute(
        text(
            "SELECT trigger_name, event_manipulation, action_timing, event_object_table "
            "FROM information_schema.triggers WHERE trigger_schema = DATABASE()"
        )
    ).all()
    actual_triggers = _trigger_descriptors(trigger_rows)
    expected_triggers = {
        (migration.UPDATE_TRIGGER, "UPDATE", "BEFORE", "request_template_versions"),
        (migration.DELETE_TRIGGER, "DELETE", "BEFORE", "request_template_versions"),
    }
    if not expected_triggers.issubset(actual_triggers):
        raise VerificationStop("Both published-template immutability triggers were not found.")

    if _revision(connection) != TARGET_REVISION:
        raise VerificationStop("Alembic did not record the Phase 5 target revision.")

    return {
        "application_tables": len(tables),
        "request_foreign_keys": len(actual_fks),
        "request_indexes": len(actual_indexes),
        "request_unique_constraints": len(actual_unique),
        "request_check_constraints": len(actual_checks),
        "request_permissions": len(actual_codes),
        "owner_request_permissions": len(expected_codes & owner_codes),
        "published_template_triggers": len(expected_triggers),
    }


def _expected_mysql_constraint_error(operation: str, callback) -> None:
    try:
        callback()
    except DBAPIError as exc:
        code = exc.orig.args[0] if getattr(exc.orig, "args", ()) else None
        if code == 1644:
            return
        raise VerificationStop(
            f"Published-version {operation} probe failed with an unexpected MySQL error code."
        ) from None
    raise VerificationStop(f"Published-version {operation} was not rejected by its trigger.")


def _verify_trigger_behavior(connection: Connection, fixture: dict[str, str]) -> None:
    """Exercise draft updates and published immutability in rollback-only transactions."""
    now = datetime.now(UTC).replace(tzinfo=None)
    for operation in ("update", "delete"):
        type_id, template_id, version_id = (uuid4().hex for _ in range(3))
        _commit_if_active(connection)
        transaction = connection.begin()
        try:
            connection.execute(
                text(
                    "INSERT INTO request_types "
                    "(id,organization_id,code,name,is_active,created_at,updated_at) "
                    "VALUES (:id,:org,:code,'Trigger verification',1,:now,:now)"
                ),
                {
                    "id": type_id,
                    "org": fixture["organization_id"],
                    "code": f"probe-{uuid4().hex[:16]}",
                    "now": now,
                },
            )
            connection.execute(
                text(
                    "INSERT INTO request_templates "
                    "(id,organization_id,request_type_id,slug,name,is_active,created_at,updated_at) "
                    "VALUES (:id,:org,:type,:slug,'Trigger verification',1,:now,:now)"
                ),
                {
                    "id": template_id,
                    "org": fixture["organization_id"],
                    "type": type_id,
                    "slug": f"probe-{uuid4().hex[:16]}",
                    "now": now,
                },
            )
            connection.execute(
                text(
                    "INSERT INTO request_template_versions "
                    "(id,organization_id,template_id,version_number,definition_version,"
                    "form_definition,status,created_by_membership_id,published_at,created_at,updated_at) "
                    "VALUES (:id,:org,:template,1,1,:definition,'DRAFT',:member,NULL,:now,:now)"
                ),
                {
                    "id": version_id,
                    "org": fixture["organization_id"],
                    "template": template_id,
                    "definition": '{"type":"object"}',
                    "member": fixture["membership_id"],
                    "now": now,
                },
            )
            changed = connection.execute(
                text(
                    "UPDATE request_template_versions "
                    "SET form_definition = :definition WHERE id = :id AND status = 'DRAFT'"
                ),
                {"definition": '{"type":"object","description":"draft changed"}', "id": version_id},
            )
            if changed.rowcount != 1:
                raise VerificationStop("A draft template version could not be updated.")
            connection.execute(
                text(
                    "UPDATE request_template_versions SET status='PUBLISHED', "
                    "published_at=:now WHERE id=:id"
                ),
                {"now": now, "id": version_id},
            )

            if operation == "update":
                _expected_mysql_constraint_error(
                    operation,
                    lambda: connection.execute(
                        text("UPDATE request_template_versions SET version_number=99 WHERE id=:id"),
                        {"id": version_id},
                    ),
                )
            else:
                _expected_mysql_constraint_error(
                    operation,
                    lambda: connection.execute(
                        text("DELETE FROM request_template_versions WHERE id=:id"),
                        {"id": version_id},
                    ),
                )
        finally:
            transaction.rollback()


def _verify_downgrade_guards(connection: Connection, fixture: dict[str, str]) -> None:
    """Call safety guards only; all synthetic rows live in rolled-back transactions."""
    migration = _migration_module()
    _commit_if_active(connection)
    try:
        migration._assert_safe_downgrade(connection)
    except RuntimeError:
        raise VerificationStop("Downgrade guard rejected an empty request schema unexpectedly.") from None

    now = datetime.now(UTC).replace(tzinfo=None)
    for guard_kind in ("request_data", "unsafe_role_permission"):
        _commit_if_active(connection)
        transaction = connection.begin()
        try:
            if guard_kind == "request_data":
                connection.execute(
                    text(
                        "INSERT INTO request_types "
                        "(id,organization_id,code,name,is_active,created_at,updated_at) "
                        "VALUES (:id,:org,:code,'Downgrade probe',1,:now,:now)"
                    ),
                    {
                        "id": uuid4().hex,
                        "org": fixture["organization_id"],
                        "code": f"guard-{uuid4().hex[:16]}",
                        "now": now,
                    },
                )
                expected_message = "request_types contains"
            else:
                role_id = uuid4().hex
                connection.execute(
                    text(
                        "INSERT INTO roles "
                        "(id,organization_id,name,is_system,is_active,created_at,updated_at) "
                        "VALUES (:id,:org,:name,0,1,:now,:now)"
                    ),
                    {
                        "id": role_id,
                        "org": fixture["organization_id"],
                        "name": f"Downgrade probe {uuid4().hex[:12]}",
                        "now": now,
                    },
                )
                permission_id = connection.execute(
                    text("SELECT id FROM permissions WHERE code=:code"),
                    {"code": migration.REQUEST_PERMISSION_CODES[0]},
                ).scalar_one()
                connection.execute(
                    text(
                        "INSERT INTO role_permissions (role_id,permission_id) "
                        "VALUES (:role,:permission)"
                    ),
                    {"role": role_id, "permission": permission_id},
                )
                expected_message = "non-Owner role"

            try:
                migration._assert_safe_downgrade(connection)
            except RuntimeError as exc:
                if expected_message not in str(exc):
                    raise VerificationStop("Downgrade guard returned an unexpected refusal.") from None
            else:
                raise VerificationStop(f"Downgrade guard did not refuse {guard_kind}.")
        finally:
            transaction.rollback()


def run_verification(*, diagnostic_secrets: list[str] | None = None) -> str:
    """Run the clean disposable test using DBA-entered credentials in memory."""
    approved_identity = load_approved_mysql_identity()
    database_name = generate_database_name()
    print(f"Disposable verification target: {database_name}")
    host = (
        input(f"DBA MySQL host [{approved_identity.endpoint_host}]: ").strip()
        or approved_identity.endpoint_host
    )
    raw_port = input(f"DBA MySQL port [{approved_identity.endpoint_port}]: ").strip()
    raw_port = raw_port or str(approved_identity.endpoint_port)
    try:
        port = int(raw_port)
    except ValueError as exc:
        raise VerificationStop("MySQL port must be an integer.") from exc
    validate_requested_endpoint(host, port, approved_identity)
    username = input("DBA migration username: ").strip()
    password = getpass("DBA password (hidden): ")
    if diagnostic_secrets is not None:
        diagnostic_secrets.extend((username, password))
    if not username or not password or not 1 <= port <= 65535:
        raise VerificationStop("Host, port, username, and hidden password are required.")

    # No database is embedded in this URL. It exists only in memory and is
    # never sent to logs, shell history, a config file, or subprocess env.
    dba_url = URL.create(
        "mysql+pymysql",
        username=username,
        password=password,
        host=host,
        port=port,
        query={"charset": "utf8mb4"},
    )
    engine = create_engine(
        dba_url,
        pool_pre_ping=True,
        hide_parameters=True,
        connect_args={"connect_timeout": 5},
    )
    try:
        with engine.connect() as connection:
            actual_identity = read_actual_mysql_identity(connection)
            verify_mysql_identity(actual_identity, approved_identity)
            print("MySQL server identity verified before database creation.")
            assert_database_absent(connection, database_name)
            _commit_if_active(connection)
            connection.exec_driver_sql(create_database_sql(database_name))
            _commit_if_active(connection)
            connection.exec_driver_sql(f"USE `{database_name}`")
            _commit_if_active(connection)
            assert_selected_database(connection, database_name)

            alembic_config = _load_alembic_config()
            alembic_config.attributes["connection"] = connection
            _run_alembic_upgrade(
                alembic_config,
                PARENT_REVISION,
                operation_label="Phase 4 baseline initialization",
                sensitive_values=(username, password),
            )
            _commit_if_active(connection)
            assert_selected_database(connection, database_name)
            if _revision(connection) != PARENT_REVISION:
                raise VerificationStop("Clean schema did not initialize at the Phase 4 revision.")
            _assert_table_set(connection, PHASE4_TABLES)
            print(f"Phase 4 baseline verified at {PARENT_REVISION}.")

            _commit_if_active(connection)
            fixture = _insert_owner_fixture(connection)
            _commit_if_active(connection)

            migration = _migration_module()
            try:
                migration._preflight_immutability_triggers(connection)
            except Exception as exc:
                raise VerificationStop(
                    "Phase 5 preflight failed; no Phase 5 DDL or permission writes were run. "
                    f"Reason: {exc}"
                ) from None
            print("Phase 5 migration preflight passed.")

            _run_alembic_upgrade(
                alembic_config,
                TARGET_REVISION,
                operation_label="Phase 5 migration upgrade",
                sensitive_values=(username, password),
            )
            _commit_if_active(connection)
            assert_selected_database(connection, database_name)
            if _revision(connection) != TARGET_REVISION:
                raise VerificationStop("Alembic did not record the target Phase 5 revision.")

            counts = _verify_schema_objects(connection, fixture)
            _commit_if_active(connection)
            _verify_trigger_behavior(connection, fixture)
            _verify_downgrade_guards(connection, fixture)
            print(
                "Verified: "
                + ", ".join(f"{name}={value}" for name, value in counts.items())
                + "; draft update=allowed; published update/delete=rejected; "
                + "downgrade guards=passed without downgrade."
            )
            print(f"Final revision: {TARGET_REVISION}; disposable database retained: {database_name}")
            return database_name
    finally:
        engine.dispose()


def main() -> int:
    diagnostic_secrets: list[str] = []
    try:
        run_verification(diagnostic_secrets=diagnostic_secrets)
        return 0
    except VerificationStop as exc:
        print(f"STOP: {exc}")
        print("No automatic database cleanup or downgrade was attempted.")
        return 2
    except Exception as exc:
        # Preserve diagnostic context while redacting all connection URLs and
        # the in-memory DBA username/password captured by run_verification.
        print(f"STOP: verification failed ({type(exc).__name__}).")
        diagnostic = "".join(traceback.format_exception(exc))
        print(
            _redact_diagnostic_text(diagnostic, diagnostic_secrets),
            file=sys.stderr,
            end="" if diagnostic.endswith("\n") else "\n",
        )
        print("No automatic database cleanup or downgrade was attempted.")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
