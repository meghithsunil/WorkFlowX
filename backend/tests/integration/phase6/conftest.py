"""Consumption-only fixture for a freshly provisioned Phase 6 MySQL schema.

This fixture never creates, migrates, resets, or cleans a database. It rejects
known project schemas and requires a pristine revision d4c7a18f9b62 schema.
The Phase 6 provisioner is the only supported way to generate a new database.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from typing import Iterator
from uuid import UUID

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from ..mysql_config import (
    MySQLURLValidationError,
    PHASE6_DATABASE_PATTERN,
    sanitize_mysql_test_url,
    validate_database_confirmation,
)

MYSQL_VERSION = "8.0.46"
PHASE6_REVISION = "d4c7a18f9b62"
PHASE6_IDENTITY_ENV = {
    "endpoint_host": "WORKFLOWX_APPROVED_MYSQL_TEST_HOST",
    "endpoint_port": "WORKFLOWX_APPROVED_MYSQL_TEST_PORT",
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
        "workflowx_p5_clean_20261214_183211_7eaed35550",
        "workflowx_p5_clean_20261214_184559_8d01c938a6",
        "workflowx_p5_clean_20261214_191608_20ef7be88c",
        "workflowx_p5_it_20261215_104856_5c73a606f5",
    }
)


class Phase6MySQLFixtureError(RuntimeError):
    """Safe setup error that never includes a URL, password, or SQL parameters."""


def validate_phase6_target(database_name: str, confirmation: str) -> str:
    """Require exact confirmation of a new Phase 6-only target name."""
    try:
        validate_database_confirmation(
            database_name,
            confirmation,
            database_pattern=PHASE6_DATABASE_PATTERN,
            label="workflowx_p6_it_*",
        )
    except MySQLURLValidationError as exc:
        raise Phase6MySQLFixtureError(str(exc)) from None
    normalized = database_name.casefold()
    if normalized in PROTECTED_DATABASES or normalized.startswith("workflowx_p5_"):
        raise Phase6MySQLFixtureError("Protected project databases cannot be integration targets.")
    return database_name


def _required_setting(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise Phase6MySQLFixtureError(
            f"Required Phase 6 integration setting is missing: {name}. No connection was attempted."
        )
    return value


def _host(value: str) -> str:
    result = value.strip().casefold().rstrip(".")
    if not result or not re.fullmatch(r"[a-z0-9_.:-]+", result):
        raise Phase6MySQLFixtureError("Approved MySQL host identity is missing or invalid.")
    return result


def _port(value: str, setting: str) -> int:
    try:
        result = int(value)
    except (TypeError, ValueError):
        raise Phase6MySQLFixtureError(f"{setting} must be a TCP port.") from None
    if not 1 <= result <= 65535:
        raise Phase6MySQLFixtureError(f"{setting} must be a TCP port.")
    return result


def _approved_identity() -> tuple[str, int, str, int, str]:
    endpoint_host = _host(_required_setting(PHASE6_IDENTITY_ENV["endpoint_host"]))
    endpoint_port = _port(
        _required_setting(PHASE6_IDENTITY_ENV["endpoint_port"]),
        PHASE6_IDENTITY_ENV["endpoint_port"],
    )
    hostname = _host(_required_setting(PHASE6_IDENTITY_ENV["server_hostname"]))
    server_port = _port(
        _required_setting(PHASE6_IDENTITY_ENV["server_port"]),
        PHASE6_IDENTITY_ENV["server_port"],
    )
    raw_uuid = _required_setting(PHASE6_IDENTITY_ENV["server_uuid"]).casefold()
    try:
        server_uuid = str(UUID(raw_uuid))
    except (TypeError, ValueError):
        raise Phase6MySQLFixtureError("Approved MySQL server UUID is invalid.") from None
    if server_uuid == "00000000-0000-0000-0000-000000000000":
        raise Phase6MySQLFixtureError("Approved MySQL server UUID is ambiguous.")
    if _required_setting(PHASE6_IDENTITY_ENV["version"]) != MYSQL_VERSION:
        raise Phase6MySQLFixtureError(f"Approved MySQL version must be exactly {MYSQL_VERSION}.")
    return endpoint_host, endpoint_port, hostname, server_port, server_uuid


def _verify_server_row(row, *, hostname: str, port: int, server_uuid: str) -> None:
    _selected, version, actual_hostname, actual_port, actual_uuid = row
    try:
        actual_uuid = str(UUID(str(actual_uuid)))
        actual_port = int(actual_port)
    except (TypeError, ValueError):
        raise Phase6MySQLFixtureError("MySQL returned malformed server identity information.") from None
    if (
        str(version) != MYSQL_VERSION
        or _host(str(actual_hostname)) != hostname
        or actual_port != port
        or actual_uuid != server_uuid
    ):
        raise Phase6MySQLFixtureError("Connected MySQL server identity differs from approved identity.")


def _verify_unselected_identity(engine: Engine, *, hostname: str, port: int, server_uuid: str) -> None:
    try:
        with engine.connect() as connection:
            row = connection.execute(
                text("SELECT DATABASE(), VERSION(), @@hostname, @@port, @@server_uuid")
            ).one()
    except Phase6MySQLFixtureError:
        raise
    except Exception:
        raise Phase6MySQLFixtureError(
            "Could not verify unselected MySQL identity; connection details are redacted."
        ) from None
    if row[0] is not None:
        raise Phase6MySQLFixtureError("Identity connection unexpectedly selected a database.")
    _verify_server_row(row, hostname=hostname, port=port, server_uuid=server_uuid)


def _verify_phase6_target(
    engine: Engine,
    *,
    database_name: str,
    hostname: str,
    port: int,
    server_uuid: str,
) -> None:
    try:
        with engine.connect() as connection:
            row = connection.execute(
                text("SELECT DATABASE(), VERSION(), @@hostname, @@port, @@server_uuid")
            ).one()
            _verify_server_row(row, hostname=hostname, port=port, server_uuid=server_uuid)
            if row[0] != database_name:
                raise Phase6MySQLFixtureError("Connected schema is not the confirmed Phase 6 target.")

            # The provisioner validator checks exact revision, the complete
            # metadata-derived schema/constraints, triggers, engine/charset,
            # exact seed catalog, and absence of prior application records.
            from scripts.provision_phase6_mysql import ProvisioningStop, _verify_schema

            _verify_schema(connection, database_name)
    except Phase6MySQLFixtureError:
        raise
    except ProvisioningStop as exc:
        raise Phase6MySQLFixtureError(str(exc)) from None
    except Exception:
        raise Phase6MySQLFixtureError(
            "Phase 6 schema preflight failed; details are redacted and no writes were made."
        ) from None


@dataclass(frozen=True)
class Phase6MySQLTarget:
    database_name: str
    expected_server_hostname: str
    expected_server_port: int
    expected_server_uuid: str
    engine: Engine
    sessions: sessionmaker[Session]


@pytest.fixture(scope="session")
def phase6_mysql_target(request: pytest.FixtureRequest) -> Iterator[Phase6MySQLTarget]:
    if not request.config.getoption("--run-phase6-mysql-integration"):
        pytest.fail("Phase 6 MySQL fixture used without explicit Phase 6 integration opt-in.")

    database_name = validate_phase6_target(
        os.environ.get("WORKFLOWX_PHASE6_MYSQL_TEST_DATABASE", ""),
        os.environ.get("WORKFLOWX_PHASE6_MYSQL_TEST_CONFIRM_TARGET", ""),
    )
    raw_url = _required_setting("WORKFLOWX_PHASE6_MYSQL_TEST_DATABASE_URL")
    verify_raw_url = os.environ.get("WORKFLOWX_PHASE6_MYSQL_TEST_VERIFY_DATABASE_URL", "").strip()
    endpoint_host, endpoint_port, hostname, server_port, server_uuid = _approved_identity()
    try:
        urls = sanitize_mysql_test_url(
            raw_url,
            expected_database=database_name,
            approved_host=endpoint_host,
            approved_port=endpoint_port,
            database_pattern=PHASE6_DATABASE_PATTERN,
            database_label="workflowx_p6_it_*",
        )
        verify_urls = (
            sanitize_mysql_test_url(
                verify_raw_url,
                expected_database=database_name,
                approved_host=endpoint_host,
                approved_port=endpoint_port,
                database_pattern=PHASE6_DATABASE_PATTERN,
                database_label="workflowx_p6_it_*",
            )
            if verify_raw_url
            else None
        )
    except MySQLURLValidationError as exc:
        raise Phase6MySQLFixtureError(str(exc)) from None

    identity_engine = create_engine(
        urls.identity, pool_pre_ping=True, hide_parameters=True, echo=False,
        pool_size=1, max_overflow=0, connect_args={"connect_timeout": 5},
    )
    try:
        _verify_unselected_identity(
            identity_engine, hostname=hostname, port=server_port, server_uuid=server_uuid
        )
    finally:
        identity_engine.dispose()

    if verify_urls is not None:
        verify_engine = create_engine(
            verify_urls.selected, pool_pre_ping=True, hide_parameters=True, echo=False,
            pool_size=1, max_overflow=0, connect_args={"connect_timeout": 5},
        )
        try:
            _verify_phase6_target(
                verify_engine,
                database_name=database_name,
                hostname=hostname,
                port=server_port,
                server_uuid=server_uuid,
            )
        finally:
            verify_engine.dispose()

    engine = create_engine(
        urls.selected, pool_pre_ping=True, hide_parameters=True, echo=False,
        pool_size=8, max_overflow=0, connect_args={"connect_timeout": 5},
    )
    try:
        if verify_urls is None:
            _verify_phase6_target(
                engine,
                database_name=database_name,
                hostname=hostname,
                port=server_port,
                server_uuid=server_uuid,
            )
        else:
            try:
                with engine.connect() as connection:
                    row = connection.execute(
                        text("SELECT DATABASE(), VERSION(), @@hostname, @@port, @@server_uuid")
                    ).one()
                    _verify_server_row(row, hostname=hostname, port=server_port, server_uuid=server_uuid)
                    if row[0] != database_name:
                        raise Phase6MySQLFixtureError("Connected schema is not the confirmed Phase 6 target.")
            except Phase6MySQLFixtureError:
                raise
            except Exception:
                raise Phase6MySQLFixtureError(
                    "Phase 6 test connection identity check failed; details are redacted."
                ) from None
        yield Phase6MySQLTarget(
            database_name=database_name,
            expected_server_hostname=hostname,
            expected_server_port=server_port,
            expected_server_uuid=server_uuid,
            engine=engine,
            sessions=sessionmaker(bind=engine, class_=Session, expire_on_commit=False),
        )
    finally:
        # Disposing client-side pooled connections does not delete or mutate
        # the retained integration database or its tagged test rows.
        engine.dispose()


@pytest.fixture(scope="session")
def phase6_mysql_sessions(phase6_mysql_target: Phase6MySQLTarget) -> sessionmaker[Session]:
    return phase6_mysql_target.sessions


@pytest.fixture(scope="session")
def phase6_connection_id_checker(phase6_mysql_target: Phase6MySQLTarget):
    def check(db: Session) -> int:
        row = db.execute(
            text("SELECT DATABASE(), CONNECTION_ID(), VERSION(), @@hostname, @@port, @@server_uuid")
        ).one()
        if row[0] != phase6_mysql_target.database_name:
            raise Phase6MySQLFixtureError("Worker connected to an unexpected database.")
        _verify_server_row(
            (row[0], row[2], row[3], row[4], row[5]),
            hostname=phase6_mysql_target.expected_server_hostname,
            port=phase6_mysql_target.expected_server_port,
            server_uuid=phase6_mysql_target.expected_server_uuid,
        )
        return int(row[1])

    return check


@dataclass(frozen=True)
class WorkflowCase:
    suffix: str
    organization_id: UUID
    manager_membership_id: UUID
    manager_user_id: UUID
    requester_membership_id: UUID
    requester_user_id: UUID
    department_approver_ids: tuple[UUID, ...]
    department_approver_user_ids: tuple[UUID, ...]
    finance_membership_id: UUID
    finance_user_id: UUID
    request_type_id: UUID
    template_id: UUID
    template_version_id: UUID
    department_id: UUID
    workflow_definition_id: UUID
    workflow_version_id: UUID
    request_id: UUID

    def actor(self, db: Session, member: str):
        from app.modules.identity.models import User
        from app.modules.organizations.models import Organization, OrganizationMembership

        membership_ids = {
            "manager": (self.manager_membership_id, self.manager_user_id),
            "requester": (self.requester_membership_id, self.requester_user_id),
            "finance": (self.finance_membership_id, self.finance_user_id),
        }
        if member.startswith("approver"):
            index = int(member.removeprefix("approver") or "1") - 1
            membership_id = self.department_approver_ids[index]
            user_id = self.department_approver_user_ids[index]
        else:
            membership_id, user_id = membership_ids[member]
        return (
            db.get(Organization, self.organization_id),
            db.get(OrganizationMembership, membership_id),
            db.get(User, user_id),
        )


@pytest.fixture(scope="session")
def workflow_case_factory(phase6_mysql_sessions):
    """Build tagged tenant/workflow/request rows; deliberately retain all rows."""
    import secrets
    from app.database.types import utc_now
    from app.modules.access.models import MembershipRole, Permission, Role
    from app.modules.identity.models import User
    from app.modules.organizations.models import (
        Department, DepartmentMembership, Organization, OrganizationMembership,
    )
    from app.modules.requests.models import (
        BusinessRequest, RequestTemplate, RequestTemplateVersion, RequestType,
    )
    from app.modules.requests.lifecycle import submit_request
    from app.modules.workflows.service import (
        WorkflowStepConfig, create_workflow_definition, create_workflow_version,
        configure_workflow_steps, publish_workflow_version,
    )

    class Factory:
        def create(self, db: Session, *, two_steps: bool = False, approver_count: int = 1) -> WorkflowCase:
            if approver_count not in {1, 2}:
                raise ValueError("Integration cases support one or two department candidates.")
            suffix = secrets.token_hex(10)
            organization = Organization(
                name=f"Phase6 MySQL {suffix}", slug=f"p6-mysql-{suffix}",
                company_email=f"p6-org-{suffix}@workflowx-test.com",
                registration_mode="self_service", status="active", is_active=True,
            )
            db.add(organization)
            db.flush()
            members: dict[str, tuple[User, OrganizationMembership]] = {}
            for role_name in ("manager", "requester", "approver1", "approver2", "finance"):
                user = User(
                    email=f"p6-{role_name}-{suffix}@workflowx-test.com",
                    password_hash="integration-test-unused-hash",
                    display_name=f"Phase6 {role_name} {suffix}", is_active=True, email_verified=True,
                )
                db.add(user)
                db.flush()
                membership = OrganizationMembership(
                    organization_id=organization.id, user_id=user.id, status="active"
                )
                db.add(membership)
                members[role_name] = (user, membership)
            db.flush()

            # Permission rows are migration seeds; do not create duplicates or
            # silently invent a permission absent from the required revision.
            permission_codes = {
                "request_types.manage",
                "approvals.approve.department",
                "approvals.approve.finance",
            }
            permissions = {
                code: db.query(Permission).filter(Permission.code == code).one_or_none()
                for code in permission_codes
            }
            missing = {code for code, row in permissions.items() if row is None}
            if missing:
                raise Phase6MySQLFixtureError("Required workflow permission seeds are missing.")

            roles: dict[str, Role] = {}
            assignments = {
                "manager": ("manager", "request_types.manage"),
                "department": ("approver1", "approvals.approve.department"),
                "department2": ("approver2", "approvals.approve.department"),
                "finance": ("finance", "approvals.approve.finance"),
                "requester": ("requester", "approvals.approve.department"),
            }
            for key, (member_key, permission_code) in assignments.items():
                role = Role(
                    organization_id=organization.id,
                    name=f"{key}-{suffix}", is_active=True, is_system=False,
                )
                role.permissions.append(permissions[permission_code])
                db.add(role)
                db.flush()
                user, membership = members[member_key]
                db.add(MembershipRole(
                    organization_id=organization.id,
                    membership_id=membership.id,
                    role_id=role.id,
                ))
                roles[key] = role

            department = Department(
                organization_id=organization.id, name=f"Operations {suffix}", is_active=True
            )
            request_type = RequestType(
                organization_id=organization.id, code=f"purchase-{suffix}",
                name=f"Purchase {suffix}", is_active=True, approval_required=True,
            )
            db.add_all([department, request_type])
            db.flush()
            for member_key in ("requester", "approver1", "approver2")[: approver_count + 1]:
                db.add(DepartmentMembership(
                    organization_id=organization.id,
                    membership_id=members[member_key][1].id,
                    department_id=department.id,
                ))

            template = RequestTemplate(
                organization_id=organization.id, request_type_id=request_type.id,
                slug=f"purchase-{suffix}", name=f"Purchase {suffix}", is_active=True,
            )
            db.add(template)
            db.flush()
            template_version = RequestTemplateVersion(
                organization_id=organization.id, template_id=template.id,
                version_number=1, definition_version=1,
                form_definition={"fields": [{"id": "purpose", "label": "Purpose", "type": "text", "required": True}]},
                status="PUBLISHED", created_by_membership_id=members["manager"][1].id,
                published_at=utc_now(),
            )
            db.add(template_version)
            db.flush()

            manager_user, manager_membership = members["manager"]
            definition = create_workflow_definition(
                db, organization=organization, membership=manager_membership,
                actor=manager_user, request_type_id=request_type.id,
                code=f"purchase-{suffix}", name=f"Purchase workflow {suffix}",
            )
            version = create_workflow_version(
                db, organization=organization, membership=manager_membership,
                actor=manager_user, definition_id=definition.id,
            )
            steps = [WorkflowStepConfig(
                sequence_number=1, label="Department approval",
                approver_permission_code="approvals.approve.department",
                approver_scope="REQUEST_DEPARTMENT",
            )]
            if two_steps:
                steps.append(WorkflowStepConfig(
                    sequence_number=2, label="Finance approval",
                    approver_permission_code="approvals.approve.finance",
                    approver_scope="ORGANIZATION",
                ))
            configure_workflow_steps(
                db, organization=organization, membership=manager_membership,
                actor=manager_user, version_id=version.id, steps=steps,
            )
            publish_workflow_version(
                db, organization=organization, membership=manager_membership,
                actor=manager_user, version_id=version.id,
            )
            request_row = BusinessRequest(
                organization_id=organization.id,
                requester_membership_id=members["requester"][1].id,
                department_id=department.id,
                template_id=template.id, template_version_id=template_version.id,
                title=f"Phase6 request {suffix}", form_data={"purpose": "integration"},
                status="DRAFT",
            )
            db.add(request_row)
            db.commit()

            return WorkflowCase(
                suffix=suffix,
                organization_id=organization.id,
                manager_membership_id=manager_membership.id,
                manager_user_id=manager_user.id,
                requester_membership_id=members["requester"][1].id,
                requester_user_id=members["requester"][0].id,
                department_approver_ids=tuple(members[f"approver{i}"][1].id for i in range(1, approver_count + 1)),
                department_approver_user_ids=tuple(members[f"approver{i}"][0].id for i in range(1, approver_count + 1)),
                finance_membership_id=members["finance"][1].id,
                finance_user_id=members["finance"][0].id,
                request_type_id=request_type.id, template_id=template.id,
                template_version_id=template_version.id, department_id=department.id,
                workflow_definition_id=definition.id, workflow_version_id=version.id,
                request_id=request_row.id,
            )

        def submit(self, db: Session, case: WorkflowCase) -> None:
            organization, membership, actor = case.actor(db, "requester")
            submit_request(
                db, organization=organization, membership=membership,
                actor=actor, request_id=case.request_id,
            )

    return Factory()
