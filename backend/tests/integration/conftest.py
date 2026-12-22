"""Fail-closed MySQL integration fixtures. Never reads application settings/.env."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from typing import Iterator
from uuid import UUID

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL, Engine
from sqlalchemy.orm import Session, sessionmaker
from .mysql_config import (
    MySQLURLValidationError,
    sanitize_mysql_test_url,
    validate_database_confirmation,
)

MYSQL_VERSION = "8.0.46"
REQUEST_REVISION = "f5a91c7d32e4"
APPROVED_IDENTITY_ENV = {
    "host": "WORKFLOWX_APPROVED_MYSQL_TEST_HOST",
    "port": "WORKFLOWX_APPROVED_MYSQL_TEST_PORT",
    "server_hostname": "WORKFLOWX_APPROVED_MYSQL_TEST_SERVER_HOSTNAME",
    "server_port": "WORKFLOWX_APPROVED_MYSQL_TEST_SERVER_PORT",
    "server_uuid": "WORKFLOWX_APPROVED_MYSQL_TEST_SERVER_UUID",
    "version": "WORKFLOWX_APPROVED_MYSQL_TEST_VERSION",
}
PROTECTED_DATABASES = frozenset(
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
REQUEST_TABLES = frozenset(
    {
        "request_types", "request_templates", "request_template_versions",
        "business_requests", "request_status_history", "request_comments",
        "request_attachments",
    }
)
EXPECTED_TABLES = PHASE4_TABLES | REQUEST_TABLES | {"alembic_version"}
_DATABASE_NAME = re.compile(r"^workflowx_p5_it_[a-z0-9_]{8,48}$")


class IntegrationConfigurationError(RuntimeError):
    """Safe test setup error; contains no URL, credentials, or driver detail."""


def _disable_application_dotenv() -> None:
    """Prevent application imports in this process from reading backend/.env."""
    os.environ["WORKFLOWX_DISABLE_DOTENV"] = "1"


@dataclass(frozen=True)
class MySQLTestTarget:
    url: URL
    database_name: str
    expected_host: str
    expected_port: int
    expected_server_hostname: str
    expected_server_port: int
    expected_server_uuid: str
    engine: Engine
    sessions: sessionmaker[Session]


def _required(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise IntegrationConfigurationError(
            f"Required integration setting is missing: {name}. No database connection was attempted."
        )
    return value


def _host(value: str) -> str:
    normalized = value.strip().casefold().rstrip(".")
    if not normalized or not re.fullmatch(r"[a-z0-9_.:-]+", normalized):
        raise IntegrationConfigurationError("MySQL host identity is missing or invalid.")
    return normalized


def _port(value: str, name: str) -> int:
    try:
        result = int(value)
    except (TypeError, ValueError):
        raise IntegrationConfigurationError(f"{name} must be a valid TCP port.") from None
    if not 1 <= result <= 65535:
        raise IntegrationConfigurationError(f"{name} must be a valid TCP port.")
    return result


def _read_approved_identity() -> tuple[str, int, str, int, str]:
    host = _host(_required(APPROVED_IDENTITY_ENV["host"]))
    port = _port(_required(APPROVED_IDENTITY_ENV["port"]), APPROVED_IDENTITY_ENV["port"])
    server_hostname = _host(_required(APPROVED_IDENTITY_ENV["server_hostname"]))
    server_port = _port(
        _required(APPROVED_IDENTITY_ENV["server_port"]), APPROVED_IDENTITY_ENV["server_port"]
    )
    server_uuid = _required(APPROVED_IDENTITY_ENV["server_uuid"]).casefold()
    try:
        server_uuid = str(UUID(server_uuid))
    except ValueError:
        raise IntegrationConfigurationError("Approved MySQL server UUID is invalid.") from None
    if server_uuid == "00000000-0000-0000-0000-000000000000":
        raise IntegrationConfigurationError("Approved MySQL server UUID is ambiguous.")
    if _required(APPROVED_IDENTITY_ENV["version"]) != MYSQL_VERSION:
        raise IntegrationConfigurationError("Approved MySQL version must be exactly 8.0.46.")
    return host, port, server_hostname, server_port, server_uuid


def _verify_identity_values(row, *, hostname: str, port: int, server_uuid: str) -> None:
    selected_database, version, actual_hostname, actual_port, actual_uuid = row
    if (
        version != MYSQL_VERSION
        or _host(str(actual_hostname)) != hostname
        or int(actual_port) != port
        or str(UUID(str(actual_uuid))) != server_uuid
    ):
        raise IntegrationConfigurationError("Connected MySQL server identity does not match the approved identity.")


def _check_target_schema(connection, database_name: str) -> None:
    selected = connection.execute(text("SELECT DATABASE()")).scalar_one_or_none()
    if selected != database_name:
        raise IntegrationConfigurationError("Connected schema differs from the explicitly confirmed test database.")

    revisions = list(connection.execute(text("SELECT version_num FROM alembic_version")).scalars())
    if revisions != [REQUEST_REVISION]:
        raise IntegrationConfigurationError("Test schema revision must be exactly f5a91c7d32e4.")

    rows = connection.execute(
        text(
            "SELECT TABLE_NAME, ENGINE, TABLE_COLLATION "
            "FROM information_schema.TABLES "
            "WHERE TABLE_SCHEMA = :schema AND TABLE_TYPE = 'BASE TABLE'"
        ),
        {"schema": database_name},
    ).all()
    observed = {str(row[0]) for row in rows}
    if observed != EXPECTED_TABLES:
        raise IntegrationConfigurationError("Test schema tables do not match the Phase 5 baseline.")
    for row in rows:
        engine_name = str(row[1] or "").casefold()
        collation = str(row[2] or "").casefold()
        if engine_name != "innodb" or not collation.startswith("utf8mb4_"):
            raise IntegrationConfigurationError("Every test table must use InnoDB and utf8mb4.")


def _assert_no_existing_records(connection) -> None:
    """Reject reused/populated schemas, allowing only Phase 5 permission seeds."""
    for table_name in sorted((PHASE4_TABLES | REQUEST_TABLES) - {"permissions"}):
        result = connection.execute(text(f"SELECT 1 FROM `{table_name}` LIMIT 1"))
        if result.first() is not None:
            raise IntegrationConfigurationError(
                "Disposable schema contains existing application or test records."
            )

    from migrations.versions.f5a91c7d32e4_phase5_request_management import (
        REQUEST_PERMISSION_CODES,
    )

    actual_codes = set(connection.execute(text("SELECT code FROM permissions")).scalars())
    if actual_codes != set(REQUEST_PERMISSION_CODES):
        raise IntegrationConfigurationError(
            "Disposable schema permission rows do not match the Phase 5 migration seeds."
        )


def _preflight_target_connection(
    connection,
    *,
    database_name: str,
    expected_hostname: str,
    expected_port: int,
    expected_server_uuid: str,
) -> None:
    """Verify this physical target connection before any schema inspection."""
    identity_row = connection.execute(
        text("SELECT DATABASE(), VERSION(), @@hostname, @@port, @@server_uuid")
    ).one()
    _verify_identity_values(
        identity_row,
        hostname=expected_hostname,
        port=expected_port,
        server_uuid=expected_server_uuid,
    )
    if identity_row[0] != database_name:
        raise IntegrationConfigurationError(
            "Connected schema differs from the explicitly confirmed test database."
        )
    _check_target_schema(connection, database_name)
    _assert_no_existing_records(connection)


def _safe_engine(url: URL, *, pool_size: int = 8) -> Engine:
    return create_engine(
        url,
        pool_pre_ping=True,
        hide_parameters=True,
        echo=False,
        pool_size=pool_size,
        max_overflow=0,
        connect_args={"connect_timeout": 5},
    )


@pytest.fixture(scope="session")
def mysql_test_target(request: pytest.FixtureRequest) -> Iterator[MySQLTestTarget]:
    if not request.config.getoption("--run-mysql-integration") and not request.config.getoption(
        "--run-clamav-integration"
    ):
        pytest.fail("Integration fixture used without an explicit integration opt-in.")

    raw_url = _required("WORKFLOWX_MYSQL_TEST_DATABASE_URL")
    expected_database = os.environ.get("WORKFLOWX_MYSQL_TEST_EXPECTED_DATABASE", "")
    write_confirmation = os.environ.get("WORKFLOWX_MYSQL_TEST_CONFIRM_WRITES", "")
    try:
        validate_database_confirmation(expected_database, write_confirmation)
    except MySQLURLValidationError as exc:
        raise IntegrationConfigurationError(str(exc)) from None
    if not _DATABASE_NAME.fullmatch(expected_database) or expected_database in PROTECTED_DATABASES:
        raise IntegrationConfigurationError("Only a uniquely named workflowx_p5_it_* database is allowed.")

    host, port, server_hostname, server_port, server_uuid = _read_approved_identity()
    try:
        safe_urls = sanitize_mysql_test_url(
            raw_url,
            expected_database=expected_database,
            approved_host=host,
            approved_port=port,
        )
    except MySQLURLValidationError as exc:
        raise IntegrationConfigurationError(str(exc)) from None

    identity_engine = _safe_engine(safe_urls.identity, pool_size=1)
    try:
        try:
            with identity_engine.connect() as connection:
                identity_row = connection.execute(
                    text("SELECT DATABASE(), VERSION(), @@hostname, @@port, @@server_uuid")
                ).one()
                if identity_row[0] is not None:
                    raise IntegrationConfigurationError(
                        "Identity connection unexpectedly selected a database."
                    )
                _verify_identity_values(
                    identity_row,
                    hostname=server_hostname,
                    port=server_port,
                    server_uuid=server_uuid,
                )
        except IntegrationConfigurationError:
            raise
        except Exception:
            raise IntegrationConfigurationError(
                "Could not verify the unselected MySQL connection; connection details are redacted."
            ) from None
    finally:
        identity_engine.dispose()

    engine = _safe_engine(safe_urls.selected)
    sessions = sessionmaker(bind=engine, class_=Session, expire_on_commit=False)
    target = MySQLTestTarget(
        url=safe_urls.selected,
        database_name=expected_database,
        expected_host=host,
        expected_port=port,
        expected_server_hostname=server_hostname,
        expected_server_port=server_port,
        expected_server_uuid=server_uuid,
        engine=engine,
        sessions=sessions,
    )
    try:
        try:
            with engine.connect() as connection:
                _preflight_target_connection(
                    connection,
                    database_name=expected_database,
                    expected_hostname=server_hostname,
                    expected_port=server_port,
                    expected_server_uuid=server_uuid,
                )
        except IntegrationConfigurationError:
            raise
        except Exception:
            raise IntegrationConfigurationError(
                "Disposable database preflight failed; details are redacted and no writes were made."
            ) from None
        yield target
    finally:
        engine.dispose()


@pytest.fixture(scope="session")
def mysql_session_factory(mysql_test_target: MySQLTestTarget) -> sessionmaker[Session]:
    return mysql_test_target.sessions


@pytest.fixture(scope="session")
def mysql_connection_id_checker(mysql_test_target: MySQLTestTarget):
    """Verify every worker's selected schema/server identity and return its ID."""
    def check(db: Session) -> int:
        row = db.execute(
            text("SELECT DATABASE(), CONNECTION_ID(), VERSION(), @@hostname, @@port, @@server_uuid")
        ).one()
        if row[0] != mysql_test_target.database_name:
            raise IntegrationConfigurationError("Worker connected to an unexpected database.")
        _verify_identity_values(
            (row[0], row[2], row[3], row[4], row[5]),
            hostname=mysql_test_target.expected_server_hostname,
            port=mysql_test_target.expected_server_port,
            server_uuid=mysql_test_target.expected_server_uuid,
        )
        return int(row[1])

    return check


@pytest.fixture(scope="session")
def real_clamav_scanner(request: pytest.FixtureRequest):
    if not (
        request.config.getoption("--run-clamav-integration")
        or request.config.getoption("--run-clamav-scanner")
    ):
        pytest.fail("ClamAV fixture used without an explicit ClamAV integration opt-in.")
    _disable_application_dotenv()
    from app.modules.requests.attachment_scanner import ClamAVAttachmentScanner

    host = _host(_required("WORKFLOWX_CLAMAV_TEST_HOST"))
    confirmed_host = _host(_required("WORKFLOWX_CLAMAV_TEST_CONFIRM_HOST"))
    if host != confirmed_host:
        raise IntegrationConfigurationError("ClamAV host confirmation does not match the configured host.")
    port = _port(_required("WORKFLOWX_CLAMAV_TEST_PORT"), "WORKFLOWX_CLAMAV_TEST_PORT")
    try:
        timeout = float(_required("WORKFLOWX_CLAMAV_TEST_TIMEOUT_SECONDS"))
    except ValueError:
        raise IntegrationConfigurationError("ClamAV test timeout must be numeric.") from None
    if not 0 < timeout <= 120:
        raise IntegrationConfigurationError("ClamAV test timeout is outside the supported range.")
    return ClamAVAttachmentScanner(host, port, timeout)


@pytest.fixture(scope="session")
def mysql_run_tag() -> str:
    import secrets

    return secrets.token_hex(10)


@pytest.fixture(scope="session")
def request_fixture_factory(
    mysql_session_factory: sessionmaker[Session], mysql_run_tag: str
):
    """Create uniquely tagged request fixtures in the approved one-use schema.

    Test rows, comments, histories, attachments, and append-only audit events are
    deliberately retained. The suite never deletes records or schemas.
    """
    import secrets
    from dataclasses import dataclass
    from uuid import uuid4

    _disable_application_dotenv()
    import app.models  # noqa: F401
    from app.database.types import utc_now
    from app.modules.identity.models import User
    from app.modules.identity.security import hash_password
    from app.modules.organizations.models import Organization, OrganizationMembership
    from app.modules.requests.models import (
        BusinessRequest,
        RequestTemplate,
        RequestTemplateVersion,
        RequestType,
    )

    @dataclass(frozen=True)
    class FixtureIds:
        organization_id: UUID
        membership_id: UUID
        user_id: UUID
        other_membership_id: UUID
        other_user_id: UUID
        template_id: UUID
        standard_version_id: UUID
        required_file_version_id: UUID
        optional_file_version_id: UUID

    class RequestFixtureFactory:
        def __init__(self, ids: FixtureIds) -> None:
            self.ids = ids

        def create_request(self, db: Session, kind: str = "standard") -> BusinessRequest:
            versions = {
                "standard": self.ids.standard_version_id,
                "required_file": self.ids.required_file_version_id,
                "optional_file": self.ids.optional_file_version_id,
            }
            version_id = versions[kind]
            form_data = {"purpose": f"integration-{mysql_run_tag}"} if kind == "standard" else {}
            request_row = BusinessRequest(
                organization_id=self.ids.organization_id,
                requester_membership_id=self.ids.membership_id,
                department_id=None,
                template_id=self.ids.template_id,
                template_version_id=version_id,
                title=f"mysql-it-{mysql_run_tag}-{uuid4().hex[:10]}",
                form_data=form_data,
                status="DRAFT",
            )
            db.add(request_row)
            db.commit()
            db.refresh(request_row)
            return request_row

        def actor_context(self, db: Session):
            return (
                db.get(Organization, self.ids.organization_id),
                db.get(OrganizationMembership, self.ids.membership_id),
                db.get(User, self.ids.user_id),
            )

    with mysql_session_factory() as db:
        suffix = mysql_run_tag
        organization = Organization(
            name=f"MySQL Integration {suffix}",
            slug=f"workflowx-mysql-it-{suffix}",
            company_email=f"mysql-it-{suffix}@example.invalid",
            registration_mode="self_service",
            status="active",
            is_active=True,
        )
        password = secrets.token_urlsafe(32)
        user = User(
            email=f"mysql-it-owner-{suffix}@example.invalid",
            password_hash=hash_password(password),
            display_name=f"Integration Owner {suffix}",
            is_active=True,
            email_verified=True,
        )
        other_user = User(
            email=f"mysql-it-outsider-{suffix}@example.invalid",
            password_hash=hash_password(secrets.token_urlsafe(32)),
            display_name=f"Integration Outsider {suffix}",
            is_active=True,
            email_verified=True,
        )
        db.add_all([organization, user, other_user])
        db.flush()
        membership = OrganizationMembership(
            organization_id=organization.id, user_id=user.id, status="active"
        )
        other_membership = OrganizationMembership(
            organization_id=organization.id, user_id=other_user.id, status="active"
        )
        db.add_all([membership, other_membership])
        db.flush()
        request_type = RequestType(
            organization_id=organization.id,
            code=f"mysql-it-{suffix}",
            name=f"MySQL Integration {suffix}",
            is_active=True,
        )
        db.add(request_type)
        db.flush()
        template = RequestTemplate(
            organization_id=organization.id,
            request_type_id=request_type.id,
            slug=f"mysql-it-{suffix}",
            name=f"MySQL Integration {suffix}",
            is_active=True,
        )
        db.add(template)
        db.flush()
        definitions = (
            {"fields": [{"id": "purpose", "label": "Purpose", "type": "text", "required": True}]},
            {"fields": [{"id": "proof", "label": "Proof", "type": "file", "required": True, "allowed_mime_types": ["application/pdf"]}]},
            {"fields": [{"id": "evidence", "label": "Evidence", "type": "file", "required": False, "allowed_mime_types": ["application/pdf"]}]},
        )
        versions = [
            RequestTemplateVersion(
                organization_id=organization.id,
                template_id=template.id,
                version_number=index,
                definition_version=1,
                form_definition=definition,
                ui_schema=None,
                status="PUBLISHED",
                created_by_membership_id=membership.id,
                published_at=utc_now(),
            )
            for index, definition in enumerate(definitions, start=1)
        ]
        db.add_all(versions)
        db.commit()
        ids = FixtureIds(
            organization_id=organization.id,
            membership_id=membership.id,
            user_id=user.id,
            other_membership_id=other_membership.id,
            other_user_id=other_user.id,
            template_id=template.id,
            standard_version_id=versions[0].id,
            required_file_version_id=versions[1].id,
            optional_file_version_id=versions[2].id,
        )
    yield RequestFixtureFactory(ids)
