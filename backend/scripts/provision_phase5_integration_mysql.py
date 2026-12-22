"""Provision a fresh, disposable MySQL schema for Phase 5 integration tests.

This DBA-run utility uses only its interactive credentials and explicitly
approved server identity. It never reads application settings, creates test
records, or removes a database. A partially provisioned schema is retained.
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
from pathlib import Path
from uuid import UUID

# Set this before importing application modules: the provisioner never consumes
# backend/.env, even if an imported application setting is added later.
os.environ["WORKFLOWX_DISABLE_DOTENV"] = "1"

from alembic import command
from alembic.config import Config
from sqlalchemy import CheckConstraint, UniqueConstraint, create_engine, inspect, text
from sqlalchemy.engine import Connection, URL


BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.database.base import Base  # noqa: E402
import app.models  # noqa: E402,F401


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
        "organizations", "permissions", "users", "departments",
        "organization_memberships", "roles", "department_memberships",
        "membership_roles", "role_permissions", "platform_administrators",
        "organization_applications", "organization_invitations", "audit_events",
    }
)
DATABASE_NAME_PATTERN = re.compile(r"^workflowx_p5_it_[a-z0-9_]{8,48}$")


class ProvisioningStop(RuntimeError):
    """Safe provisioning error without connection details."""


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


def _host(value: str, label: str) -> str:
    host = value.strip()
    if not host or not re.fullmatch(r"[A-Za-z0-9_.:-]+", host):
        raise ProvisioningStop(f"{label} is missing or invalid.")
    return host.casefold()


def _port(value: str, label: str) -> int:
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
        raise ProvisioningStop(
            "Approved MySQL test-server identity is incomplete: " + ", ".join(missing)
        )
    if values["version"] != REQUIRED_MYSQL_VERSION:
        raise ProvisioningStop(f"Approved MySQL version must be exactly {REQUIRED_MYSQL_VERSION}.")
    try:
        server_uuid = str(UUID(values["server_uuid"]))
    except (TypeError, ValueError):
        raise ProvisioningStop("Approved MySQL server UUID is invalid.") from None
    if server_uuid == "00000000-0000-0000-0000-000000000000":
        raise ProvisioningStop("Approved MySQL server UUID is ambiguous.")
    return ApprovedMySQLIdentity(
        endpoint_host=_host(values["endpoint_host"], APPROVED_IDENTITY_ENV["endpoint_host"]),
        endpoint_port=_port(values["endpoint_port"], APPROVED_IDENTITY_ENV["endpoint_port"]),
        server_hostname=_host(values["server_hostname"], APPROVED_IDENTITY_ENV["server_hostname"]),
        server_port=_port(values["server_port"], APPROVED_IDENTITY_ENV["server_port"]),
        server_uuid=server_uuid,
        version=values["version"],
    )


def validate_endpoint(host: str, port: int, approved: ApprovedMySQLIdentity) -> None:
    if _host(host, "Requested MySQL host") != approved.endpoint_host or port != approved.endpoint_port:
        raise ProvisioningStop("Requested MySQL host or port differs from the approved endpoint.")


def generate_database_name(*, now: datetime | None = None, suffix: str | None = None) -> str:
    timestamp = (now or datetime.now(UTC)).strftime("%Y%m%d_%H%M%S")
    name = f"workflowx_p5_it_{timestamp}_{suffix or secrets.token_hex(5)}".lower()
    validate_database_name(name)
    return name


def validate_database_name(name: str) -> None:
    if not DATABASE_NAME_PATTERN.fullmatch(name):
        raise ProvisioningStop("Target must be a valid unique workflowx_p5_it_* identifier.")
    if name.casefold() in PROTECTED_DATABASE_NAMES:
        raise ProvisioningStop("Refusing to use a protected development or migration-test database.")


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
    """Build a database-free URL with only the fixed charset driver option."""
    return URL.create(
        "mysql+pymysql", username=username, password=password,
        host=_host(host, "Requested MySQL host"), port=port,
        query={"charset": "utf8mb4"},
    )


def read_server_identity(connection: Connection) -> ActualMySQLIdentity:
    try:
        row = connection.execute(
            text("SELECT DATABASE(), VERSION(), @@hostname, @@port, @@server_uuid")
        ).one()
    except Exception:
        raise ProvisioningStop("Could not read MySQL identity; no database was created.") from None
    selected, version, hostname, port, server_uuid = row
    if not version or not hostname or port is None or not server_uuid:
        raise ProvisioningStop("MySQL returned incomplete server identity information.")
    return ActualMySQLIdentity(selected, str(version), str(hostname), int(port), str(server_uuid))


def verify_server_identity(actual: ActualMySQLIdentity, approved: ApprovedMySQLIdentity) -> None:
    if actual.selected_database is not None:
        raise ProvisioningStop("Refusing to proceed: identity connection selected a database.")
    if actual.version != REQUIRED_MYSQL_VERSION or actual.version != approved.version:
        raise ProvisioningStop(f"MySQL version must match {REQUIRED_MYSQL_VERSION} exactly.")
    if _host(actual.hostname, "Reported MySQL hostname") != approved.server_hostname:
        raise ProvisioningStop("Reported MySQL hostname does not match the approved identity.")
    if actual.port != approved.server_port:
        raise ProvisioningStop("Reported MySQL port does not match the approved identity.")
    try:
        actual_uuid = str(UUID(actual.server_uuid))
    except (TypeError, ValueError):
        raise ProvisioningStop("Reported MySQL server UUID is invalid.") from None
    if actual_uuid != approved.server_uuid:
        raise ProvisioningStop("Reported MySQL server UUID does not match the approved identity.")


def assert_target_absent(connection: Connection, database_name: str) -> None:
    validate_database_name(database_name)
    if connection.execute(text("SELECT DATABASE()")).scalar_one_or_none() is not None:
        raise ProvisioningStop("Refusing to proceed: database unexpectedly selected before creation.")
    exists = connection.execute(
        text("SELECT schema_name FROM information_schema.schemata WHERE schema_name=:name"),
        {"name": database_name},
    ).scalar_one_or_none()
    if exists is not None:
        raise ProvisioningStop("Generated target already exists; no database changes were made.")


def _migration_module():
    return importlib.import_module(
        "migrations.versions.f5a91c7d32e4_phase5_request_management"
    )


def _load_alembic_config() -> Config:
    config_path = (BACKEND_ROOT / "alembic.ini").resolve()
    config = Config(str(config_path))
    config.set_main_option("script_location", str((config_path.parent / "migrations").resolve()))
    return config


def _verify_schema(connection: Connection, database_name: str) -> dict[str, int]:
    migration = _migration_module()
    expected_tables = PHASE4_TABLES | frozenset(migration.REQUEST_TABLES)
    selected = connection.execute(text("SELECT DATABASE()")).scalar_one_or_none()
    if selected != database_name:
        raise ProvisioningStop("Selected schema differs from the generated integration database.")
    revision = connection.execute(text("SELECT version_num FROM alembic_version")).scalars().all()
    if revision != [TARGET_REVISION]:
        raise ProvisioningStop("Alembic revision is not the required Phase 5 revision.")

    table_rows = connection.execute(
        text(
            "SELECT table_name, engine, table_collation FROM information_schema.tables "
            "WHERE table_schema=DATABASE() AND table_type='BASE TABLE' "
            "AND table_name <> 'alembic_version'"
        )
    ).all()
    if {str(row[0]) for row in table_rows} != expected_tables:
        raise ProvisioningStop("Application table set differs from the complete migration chain.")
    if any(row[1] != "InnoDB" or not str(row[2]).casefold().startswith("utf8mb4_") for row in table_rows):
        raise ProvisioningStop("Every application table must use InnoDB and utf8mb4.")

    inspector = inspect(connection)
    request_tables = migration.REQUEST_TABLES
    for table_name in request_tables:
        expected_columns = set(Base.metadata.tables[table_name].columns.keys())
        actual_columns = {
            column["name"] for column in inspector.get_columns(table_name)
        }
        if actual_columns != expected_columns:
            raise ProvisioningStop(f"Column set differs for request table {table_name}.")
        expected_pk = list(Base.metadata.tables[table_name].primary_key.columns.keys())
        actual_pk = inspector.get_pk_constraint(table_name).get("constrained_columns") or []
        if actual_pk != expected_pk:
            raise ProvisioningStop(f"Primary key differs for request table {table_name}.")
    expected_fks = {}
    for table_name in request_tables:
        for constraint in Base.metadata.tables[table_name].foreign_key_constraints:
            if constraint.name:
                elements = list(constraint.elements)
                expected_fks[constraint.name] = (
                    [element.parent.name for element in elements],
                    elements[0].column.table.name,
                    [element.column.name for element in elements],
                )
    actual_fks = {}
    for table_name in request_tables:
        for foreign_key in inspector.get_foreign_keys(table_name):
            if foreign_key.get("name"):
                actual_fks[foreign_key["name"]] = (
                    foreign_key["constrained_columns"],
                    foreign_key["referred_table"],
                    foreign_key["referred_columns"],
                )
    if any(actual_fks.get(name) != signature for name, signature in expected_fks.items()):
        raise ProvisioningStop("One or more Phase 5 foreign keys are missing.")
    expected_indexes = {
        index.name: [column.name for column in index.columns]
        for name in request_tables
        for index in Base.metadata.tables[name].indexes if index.name
    }
    actual_indexes = {
        index["name"]: index.get("column_names")
        for name in request_tables
        for index in inspector.get_indexes(name) if index.get("name")
    }
    if any(actual_indexes.get(name) != columns for name, columns in expected_indexes.items()):
        raise ProvisioningStop("One or more Phase 5 indexes are missing.")
    expected_unique = {
        constraint.name: list(constraint.columns.keys()) for name in request_tables
        for constraint in Base.metadata.tables[name].constraints
        if isinstance(constraint, UniqueConstraint) and constraint.name
    }
    actual_unique = {
        item["name"]: item.get("column_names") for name in request_tables
        for item in inspector.get_unique_constraints(name) if item.get("name")
    }
    if any(actual_unique.get(name) != columns for name, columns in expected_unique.items()):
        raise ProvisioningStop("One or more Phase 5 unique constraints are missing.")
    expected_checks = {
        constraint.name for name in request_tables
        for constraint in Base.metadata.tables[name].constraints
        if isinstance(constraint, CheckConstraint) and constraint.name
    }
    actual_checks = set(connection.execute(
        text(
            "SELECT constraint_name FROM information_schema.table_constraints "
            "WHERE constraint_schema=DATABASE() AND constraint_type='CHECK' "
            "AND table_name IN (" + ",".join(f":t{i}" for i in range(len(request_tables))) + ")"
        ),
        {f"t{i}": name for i, name in enumerate(request_tables)},
    ).scalars())
    if not expected_checks.issubset(actual_checks):
        raise ProvisioningStop("One or more Phase 5 CHECK constraints are missing.")

    # A fresh migration has no request or organization fixtures. The migration
    # itself may only seed the permission catalog; refuse to hand a populated
    # schema to the integration fixture.
    for table_name in sorted((PHASE4_TABLES | frozenset(request_tables)) - {"permissions"}):
        if connection.execute(text(f"SELECT 1 FROM `{table_name}` LIMIT 1")).first():
            raise ProvisioningStop("Unexpected application records exist in the new integration schema.")

    expected_codes = set(migration.REQUEST_PERMISSION_CODES)
    permission_rows = set(connection.execute(text("SELECT code FROM permissions")).scalars())
    if permission_rows != expected_codes:
        raise ProvisioningStop("Permission catalog does not exactly match this migration's seed codes.")

    trigger_rows = connection.execute(text(
        "SELECT trigger_name, event_manipulation, action_timing, event_object_table, action_statement "
        "FROM information_schema.triggers WHERE trigger_schema=DATABASE()"
    )).all()
    expected_trigger_specs = {
        (migration.UPDATE_TRIGGER, "UPDATE"),
        (migration.DELETE_TRIGGER, "DELETE"),
    }
    observed = {
        (row[0], row[1]) for row in trigger_rows
        if row[2] == "BEFORE" and row[3] == "request_template_versions"
    }
    if not expected_trigger_specs.issubset(observed):
        raise ProvisioningStop("Published-template protection triggers are missing or misconfigured.")
    for row in trigger_rows:
        if (row[0], row[1]) in expected_trigger_specs:
            definition = str(row[4]).casefold()
            if "old.status" not in definition or "published" not in definition or "signal" not in definition:
                raise ProvisioningStop("Published-template trigger definition lacks its rejection guard.")

    return {
        "application_tables": len(table_rows),
        "request_foreign_keys": len(expected_fks),
        "request_indexes": len(expected_indexes),
        "request_unique_constraints": len(expected_unique),
        "request_check_constraints": len(actual_checks),
        "migration_permission_seeds": len(expected_codes),
        "published_template_triggers": len(expected_trigger_specs),
    }


def provision() -> str:
    approved = load_approved_identity()
    database_name = generate_database_name()
    print(f"Generated integration database: {database_name}")
    confirmation = input("Type the complete database name to authorize creation: ")
    validate_confirmation(database_name, confirmation)

    host = input(f"DBA MySQL host [{approved.endpoint_host}]: ").strip() or approved.endpoint_host
    raw_port = input(f"DBA MySQL port [{approved.endpoint_port}]: ").strip() or str(approved.endpoint_port)
    port = _port(raw_port, "Requested MySQL port")
    validate_endpoint(host, port, approved)
    username = input("DBA migration username: ").strip()
    password = getpass("DBA password (hidden): ")
    if not username or not password:
        raise ProvisioningStop("DBA username and hidden password are required.")

    # Construct from checked components. No application URL or selected schema
    # can influence this privileged connection.
    dba_url = build_dba_url(username=username, password=password, host=host, port=port)
    engine = create_engine(
        dba_url, pool_pre_ping=True, hide_parameters=True, echo=False,
        connect_args={"connect_timeout": 5},
    )
    creation_attempted = False
    try:
        with engine.connect() as connection:
            verify_server_identity(read_server_identity(connection), approved)
            assert_target_absent(connection, database_name)
            creation_attempted = True
            connection.exec_driver_sql(create_database_sql(database_name))
            if connection.in_transaction():
                connection.commit()
            connection.exec_driver_sql(f"USE `{database_name}`")
            if connection.in_transaction():
                connection.commit()
            if connection.execute(text("SELECT DATABASE()")).scalar_one_or_none() != database_name:
                raise ProvisioningStop("Could not select the generated integration database.")

            alembic_config = _load_alembic_config()
            alembic_config.attributes["connection"] = connection
            command.upgrade(alembic_config, TARGET_REVISION)
            if connection.in_transaction():
                connection.commit()
            counts = _verify_schema(connection, database_name)
            print(
                f"Provisioning verified at {TARGET_REVISION}: "
                + ", ".join(f"{key}={value}" for key, value in counts.items())
            )
            print(f"Retained integration database: {database_name}")
            return database_name
    except ProvisioningStop:
        if creation_attempted:
            print(f"Database retained for DBA inspection: {database_name}", file=sys.stderr)
        raise
    except Exception:
        if creation_attempted:
            print(
                f"Provisioning failed; target may exist and is retained untouched: {database_name}",
                file=sys.stderr,
            )
        raise ProvisioningStop(
            "Provisioning failed. Inspect the generated database manually; no cleanup or downgrade was attempted."
        ) from None
    finally:
        engine.dispose()


def main() -> int:
    try:
        provision()
        return 0
    except ProvisioningStop as exc:
        print(f"STOP: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
