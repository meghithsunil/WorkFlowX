"""Business-request draft, submission, and status lifecycle services."""

from __future__ import annotations

import hashlib
from typing import Any
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.database.types import utc_now
from app.modules.audit.service import write_audit_event
from app.modules.identity.models import User
from app.modules.notifications.service import create_notifications
from app.modules.organizations.models import (
    Department,
    DepartmentMembership,
    Organization,
    OrganizationMembership,
)
from app.modules.requests.models import (
    BusinessRequest,
    RequestAttachment,
    RequestStatusHistory,
    RequestTemplate,
    RequestTemplateVersion,
    RequestType,
)
from app.modules.requests.schemas import (
    BusinessRequestCreate,
    BusinessRequestUpdate,
    RequestStatus,
)
from app.modules.requests.validation import (
    FormDefinitionValidationError,
    FormSubmissionValidationError,
    validate_form_definition,
    validate_submission_data,
)
from app.modules.requests.visibility import (
    RequestVisibilityError,
    get_visible_request,
    require_explicit_permission,
    visible_request_statement,
)
from app.modules.workflows.service import (
    WorkflowServiceError,
    cancel_workflow_for_withdrawal,
    initialize_workflow_for_submission,
)


class RequestLifecycleError(Exception):
    """Expected request lifecycle error safe to return to an API caller."""

    def __init__(self, message: str, *, status_code: int = 409) -> None:
        super().__init__(message)
        self.status_code = status_code


def _rollback_raise(db: Session, message: str, status_code: int = 409) -> None:
    db.rollback()
    raise RequestLifecycleError(message, status_code=status_code)


def _commit(db: Session, message: str) -> None:
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise RequestLifecycleError(message) from None


def _audit(
    db: Session,
    *,
    actor: User,
    organization: Organization,
    request: BusinessRequest,
    action: str,
    status_value: str,
) -> None:
    write_audit_event(
        db,
        actor,
        organization.id,
        action,
        "business_request",
        request.id,
        {"status": status_value},
    )


def _published_version(
    db: Session, *, organization_id: UUID, version_id: UUID
) -> RequestTemplateVersion | None:
    return db.scalar(
        select(RequestTemplateVersion)
        .join(
            RequestTemplate,
            (RequestTemplate.organization_id == RequestTemplateVersion.organization_id)
            & (RequestTemplate.id == RequestTemplateVersion.template_id),
        )
        .join(
            RequestType,
            (RequestType.organization_id == RequestTemplate.organization_id)
            & (RequestType.id == RequestTemplate.request_type_id),
        )
        .where(
            RequestTemplateVersion.organization_id == organization_id,
            RequestTemplateVersion.id == version_id,
            RequestTemplateVersion.status == "PUBLISHED",
            RequestTemplate.is_active.is_(True),
            RequestType.is_active.is_(True),
        )
    )


def _validate_form_data(
    db: Session,
    *,
    organization_id: UUID,
    form_definition: dict[str, Any],
    form_data: dict[str, Any],
    request: BusinessRequest | None = None,
    allow_missing_required_file_fields: bool = False,
) -> dict[str, Any]:
    try:
        validated = validate_submission_data(
            form_definition,
            form_data,
            allow_missing_required_file_fields=allow_missing_required_file_fields,
        )
    except FormSubmissionValidationError as exc:
        raise RequestLifecycleError(str(exc), status_code=422) from None
    try:
        definition = validate_form_definition(form_definition, require_fields=True)
    except FormDefinitionValidationError as exc:
        raise RequestLifecycleError("Pinned form definition is invalid.", status_code=409) from None

    referenced_by_field: dict[str, list[UUID]] = {}
    for field in definition.fields:
        if field.type != "file" or field.id not in validated:
            continue
        values = validated[field.id] if field.multiple else [validated[field.id]]
        max_items = field.max_items if field.max_items is not None else (20 if field.multiple else 1)
        if len(values) > max_items:
            raise RequestLifecycleError(
                f"File field '{field.id}' exceeds its maximum attachment count.", status_code=422
            )
        try:
            referenced_by_field[field.id] = [UUID(value) for value in values]
        except (ValueError, TypeError):
            raise RequestLifecycleError(
                f"Invalid attachment reference for file field '{field.id}'.", status_code=422
            ) from None

    all_attachment_ids = {
        attachment_id
        for attachment_ids in referenced_by_field.values()
        for attachment_id in attachment_ids
    }
    if all_attachment_ids and request is None:
        raise RequestLifecycleError(
            "Upload files after creating the request draft, then add their IDs to the draft.",
            status_code=422,
        )

    if all_attachment_ids:
        attachments = list(
            db.scalars(
                select(RequestAttachment)
                .where(
                    RequestAttachment.organization_id == organization_id,
                    RequestAttachment.request_id == request.id,
                    RequestAttachment.uploaded_by_membership_id == request.requester_membership_id,
                    RequestAttachment.id.in_(all_attachment_ids),
                    RequestAttachment.scan_status == "CLEAN",
                    RequestAttachment.deleted_at.is_(None),
                )
                .with_for_update()
            ).all()
        )
        if {attachment.id for attachment in attachments} != all_attachment_ids:
            raise RequestLifecycleError(
                "One or more attachments are unavailable for this request.", status_code=422
            )
        by_id = {attachment.id: attachment for attachment in attachments}
        for field in definition.fields:
            if field.type != "file" or field.id not in referenced_by_field:
                continue
            if field.allowed_mime_types:
                for attachment_id in referenced_by_field[field.id]:
                    media_type = by_id[attachment_id].media_type.casefold()
                    allowed = any(
                        media_type == item.casefold()
                        or (item.endswith("/*") and media_type.startswith(item[:-1].casefold()))
                        for item in field.allowed_mime_types
                    )
                    if not allowed:
                        raise RequestLifecycleError(
                            f"Attachment type is not allowed for file field '{field.id}'.",
                            status_code=422,
                        )
    return validated


def _owned_request(
    db: Session,
    *,
    organization_id: UUID,
    membership_id: UUID,
    request_id: UUID,
    lock: bool = False,
) -> BusinessRequest | None:
    statement = select(BusinessRequest).where(
        BusinessRequest.organization_id == organization_id,
        BusinessRequest.requester_membership_id == membership_id,
        BusinessRequest.id == request_id,
    )
    if lock:
        statement = statement.with_for_update()
    return db.scalar(statement)


def _active_requester_department_ids(
    db: Session, *, organization_id: UUID, membership_id: UUID, lock: bool = False
) -> list[UUID]:
    statement = (
        select(DepartmentMembership.department_id)
        .join(
            Department,
            (Department.organization_id == DepartmentMembership.organization_id)
            & (Department.id == DepartmentMembership.department_id),
        )
        .where(
            DepartmentMembership.organization_id == organization_id,
            DepartmentMembership.membership_id == membership_id,
            Department.is_active.is_(True),
        )
        .order_by(DepartmentMembership.department_id)
    )
    if lock:
        statement = statement.with_for_update()
    return list(db.scalars(statement).all())


def create_request_draft(
    db: Session,
    *,
    organization: Organization,
    membership: OrganizationMembership,
    actor: User,
    payload: BusinessRequestCreate,
) -> tuple[BusinessRequest, bool]:
    if membership.organization_id != organization.id or membership.user_id != actor.id:
        raise RequestLifecycleError("Active organization membership is required.", status_code=403)
    version = _published_version(
        db, organization_id=organization.id, version_id=payload.template_version_id
    )
    if version is None:
        raise RequestLifecycleError("Published request-template version not found.", status_code=404)
    form_data = _validate_form_data(
        db,
        organization_id=organization.id,
        form_definition=version.form_definition,
        form_data=payload.form_data,
        allow_missing_required_file_fields=True,
    )
    assigned_departments = _active_requester_department_ids(
        db, organization_id=organization.id, membership_id=membership.id
    )
    if payload.department_id is not None and payload.department_id not in assigned_departments:
        raise RequestLifecycleError(
            "The selected department is not an active assignment for this membership.",
            status_code=422,
        )
    department_id = payload.department_id
    if department_id is None and len(assigned_departments) == 1:
        department_id = assigned_departments[0]

    key_hash = None
    if payload.idempotency_key is not None:
        material = f"{organization.id}:{membership.id}:{payload.idempotency_key}".encode("utf-8")
        key_hash = hashlib.sha256(material).hexdigest()
        existing = db.scalar(
            select(BusinessRequest).where(
                BusinessRequest.organization_id == organization.id,
                BusinessRequest.submission_key_hash == key_hash,
            )
        )
        if existing is not None:
            if (
                existing.requester_membership_id == membership.id
                and existing.template_version_id == version.id
                and existing.title == payload.title
                and existing.form_data == form_data
                and existing.department_id == department_id
            ):
                return existing, False
            raise RequestLifecycleError("Idempotency key was already used for a different request.")

    request = BusinessRequest(
        organization_id=organization.id,
        requester_membership_id=membership.id,
        department_id=department_id,
        template_id=version.template_id,
        template_version_id=version.id,
        title=payload.title,
        form_data=form_data,
        status="DRAFT",
        submission_key_hash=key_hash,
        submitted_at=None,
        closed_at=None,
    )
    db.add(request)
    try:
        db.flush()
        _audit(
            db,
            actor=actor,
            organization=organization,
            request=request,
            action="business_request.draft_created",
            status_value="DRAFT",
        )
        db.commit()
    except IntegrityError:
        db.rollback()
        # A simultaneous request using the same idempotency key loses safely to
        # the unique constraint. The client can retry and read the committed row.
        raise RequestLifecycleError("Request creation conflicted with another operation.") from None
    return request, True


def update_request_draft(
    db: Session,
    *,
    organization: Organization,
    membership: OrganizationMembership,
    actor: User,
    request_id: UUID,
    payload: BusinessRequestUpdate,
) -> BusinessRequest:
    request = _owned_request(
        db,
        organization_id=organization.id,
        membership_id=membership.id,
        request_id=request_id,
        lock=True,
    )
    if request is None:
        raise RequestLifecycleError("Request not found.", status_code=404)
    if request.status != "DRAFT":
        raise RequestLifecycleError("Only draft requests can be edited.")
    version = db.scalar(
        select(RequestTemplateVersion).where(
            RequestTemplateVersion.organization_id == organization.id,
            RequestTemplateVersion.template_id == request.template_id,
            RequestTemplateVersion.id == request.template_version_id,
            RequestTemplateVersion.status == "PUBLISHED",
        )
    )
    if version is None:
        raise RequestLifecycleError("Pinned published template version is unavailable.", status_code=409)
    changes = payload.model_dump(exclude_unset=True)
    if "department_id" in changes:
        assignments = _active_requester_department_ids(
            db,
            organization_id=organization.id,
            membership_id=membership.id,
            lock=True,
        )
        selected_department_id = changes["department_id"]
        if selected_department_id is not None and selected_department_id not in assignments:
            raise RequestLifecycleError(
                "The selected department is not an active assignment for this membership.",
                status_code=422,
            )
        if selected_department_id is None and len(assignments) == 1:
            selected_department_id = assignments[0]
        changes["department_id"] = selected_department_id
    if "form_data" in changes:
        changes["form_data"] = _validate_form_data(
            db,
            organization_id=organization.id,
            form_definition=version.form_definition,
            form_data=changes["form_data"],
            request=request,
            allow_missing_required_file_fields=True,
        )
    for key, value in changes.items():
        setattr(request, key, value)
    try:
        db.flush()
        _audit(
            db,
            actor=actor,
            organization=organization,
            request=request,
            action="business_request.draft_updated",
            status_value="DRAFT",
        )
        _commit(db, "Request draft update conflicted with another operation.")
    except IntegrityError:
        db.rollback()
        raise RequestLifecycleError("Request draft update conflicted with another operation.") from None
    except RequestLifecycleError:
        raise
    return request


def list_visible_requests(
    db: Session,
    *,
    organization_id: UUID,
    membership_id: UUID,
    page: int,
    page_size: int,
    status_filter: RequestStatus | None = None,
) -> tuple[list[BusinessRequest], int]:
    statement = visible_request_statement(
        db,
        organization_id=organization_id,
        membership_id=membership_id,
        action="read",
    )
    visibility = statement.whereclause
    filters = [BusinessRequest.organization_id == organization_id, visibility]
    if status_filter is not None:
        filters.append(BusinessRequest.status == status_filter)
    total = db.scalar(select(func.count()).select_from(BusinessRequest).where(*filters)) or 0
    items = list(
        db.scalars(
            select(BusinessRequest)
            .where(*filters)
            .order_by(BusinessRequest.created_at.desc(), BusinessRequest.id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        ).all()
    )
    return items, total


def list_visible_status_history(
    db: Session, *, organization_id: UUID, membership_id: UUID, request_id: UUID
) -> list[RequestStatusHistory]:
    request = get_visible_request(
        db,
        organization_id=organization_id,
        membership_id=membership_id,
        request_id=request_id,
        action="read",
    )
    if request is None:
        raise RequestLifecycleError("Request not found.", status_code=404)
    return list(
        db.scalars(
            select(RequestStatusHistory)
            .where(
                RequestStatusHistory.organization_id == organization_id,
                RequestStatusHistory.request_id == request_id,
            )
            .order_by(RequestStatusHistory.sequence_number, RequestStatusHistory.created_at)
        ).all()
    )


def _transition(
    db: Session,
    *,
    organization: Organization,
    membership: OrganizationMembership,
    actor: User,
    request_id: UUID,
    target_status: str,
    allowed_from: set[str],
    requester_only: bool = True,
    required_permission: str | None = None,
) -> BusinessRequest:
    if requester_only:
        request = _owned_request(
            db,
            organization_id=organization.id,
            membership_id=membership.id,
            request_id=request_id,
            lock=True,
        )
    else:
        if required_permission:
            try:
                require_explicit_permission(
                    db,
                    organization_id=organization.id,
                    membership_id=membership.id,
                    permission_code=required_permission,
                )
            except RequestVisibilityError as exc:
                raise RequestLifecycleError(str(exc), status_code=exc.status_code) from None
        request = get_visible_request(
            db,
            organization_id=organization.id,
            membership_id=membership.id,
            request_id=request_id,
            action="read",
            lock=True,
        )
    if request is None:
        raise RequestLifecycleError("Request not found.", status_code=404)
    previous_status = request.status
    if previous_status not in allowed_from:
        raise RequestLifecycleError(
            f"Transition from {previous_status} to {target_status} is not allowed."
        )

    if target_status in {"WITHDRAWN", "CANCELLED"}:
        try:
            cancel_workflow_for_withdrawal(
                db,
                organization_id=organization.id,
                request_id=request.id,
                actor=actor,
                actor_membership_id=membership.id,
                event_type=(
                    "REQUEST_WITHDRAWN"
                    if target_status == "WITHDRAWN"
                    else "REQUEST_CANCELLED"
                ),
            )
        except Exception:
            db.rollback()
            raise

    if target_status == "SUBMITTED":
        version = db.scalar(
            select(RequestTemplateVersion).where(
                RequestTemplateVersion.organization_id == organization.id,
                RequestTemplateVersion.template_id == request.template_id,
                RequestTemplateVersion.id == request.template_version_id,
                RequestTemplateVersion.status == "PUBLISHED",
            )
        )
        if version is None:
            raise RequestLifecycleError("Pinned published template version is unavailable.", status_code=409)
        _validate_form_data(
            db,
            organization_id=organization.id,
            form_definition=version.form_definition,
            form_data=request.form_data,
            request=request,
        )
        try:
            workflow_initialization = initialize_workflow_for_submission(
                db,
                organization_id=organization.id,
                request_id=request.id,
                requester_membership_id=membership.id,
                actor=actor,
            )
        except WorkflowServiceError as exc:
            db.rollback()
            raise RequestLifecycleError(
                str(exc), status_code=exc.status_code
            ) from None
        except IntegrityError:
            db.rollback()
            raise RequestLifecycleError(
                "Workflow initialization conflicted with a concurrent submission."
            ) from None
        except Exception:
            # Initialization may have flushed part of a workflow before an
            # unexpected failure. Roll back the shared submission transaction
            # and preserve the original exception for diagnostics.
            db.rollback()
            raise
    else:
        workflow_initialization = None

    now = utc_now()
    values: dict[str, Any] = {"status": target_status, "updated_at": now}
    if target_status == "SUBMITTED":
        values["submitted_at"] = now
        if workflow_initialization is not None:
            values["department_id"] = workflow_initialization.department_id
    if target_status in {"WITHDRAWN", "CANCELLED"}:
        values["closed_at"] = now

    # The parent row lock serializes MySQL transitions. The status predicate is
    # an additional compare-and-swap guard for databases that do not honor FOR UPDATE.
    conditions = [
        BusinessRequest.organization_id == organization.id,
        BusinessRequest.id == request.id,
        BusinessRequest.status == previous_status,
    ]
    if requester_only:
        conditions.append(BusinessRequest.requester_membership_id == membership.id)
    result = db.execute(
        update(BusinessRequest)
        .where(*conditions)
        .values(**values)
        .execution_options(synchronize_session=False)
    )
    if result.rowcount != 1:
        _rollback_raise(db, "Request status changed concurrently; reload and retry.")

    if target_status == "CANCELLED" and request.requester_membership_id != membership.id:
        create_notifications(
            db,
            organization_id=organization.id,
            recipient_membership_ids=[request.requester_membership_id],
            event_type="REQUEST_CANCELLED",
            title="Request cancelled",
            message=f"Your request '{request.title}' was cancelled by an administrator.",
            request_id=request.id,
        )

    next_sequence = (
        db.scalar(
            select(func.max(RequestStatusHistory.sequence_number)).where(
                RequestStatusHistory.organization_id == organization.id,
                RequestStatusHistory.request_id == request.id,
            )
        )
        or 0
    ) + 1
    db.add(
        RequestStatusHistory(
            organization_id=organization.id,
            request_id=request.id,
            sequence_number=next_sequence,
            from_status=previous_status,
            to_status=target_status,
            actor_membership_id=membership.id,
            reason=None,
        )
    )
    _audit(
        db,
        actor=actor,
        organization=organization,
        request=request,
        action="business_request.status_changed",
        status_value=f"{previous_status}->{target_status}",
    )
    try:
        _commit(db, "Request transition conflicted with another operation.")
    except RequestLifecycleError:
        raise
    db.refresh(request)
    return request


def submit_request(
    db: Session,
    *,
    organization: Organization,
    membership: OrganizationMembership,
    actor: User,
    request_id: UUID,
) -> BusinessRequest:
    return _transition(
        db,
        organization=organization,
        membership=membership,
        actor=actor,
        request_id=request_id,
        target_status="SUBMITTED",
        allowed_from={"DRAFT"},
    )


def withdraw_request(
    db: Session,
    *,
    organization: Organization,
    membership: OrganizationMembership,
    actor: User,
    request_id: UUID,
) -> BusinessRequest:
    return _transition(
        db,
        organization=organization,
        membership=membership,
        actor=actor,
        request_id=request_id,
        target_status="WITHDRAWN",
        allowed_from={"SUBMITTED"},
    )


def cancel_request(
    db: Session,
    *,
    organization: Organization,
    membership: OrganizationMembership,
    actor: User,
    request_id: UUID,
) -> BusinessRequest:
    # Cancellation requires its explicit action permission and the shared read
    # visibility policy. This lets explicitly authorized department/all readers
    # cancel only requests they can already see.
    return _transition(
        db,
        organization=organization,
        membership=membership,
        actor=actor,
        request_id=request_id,
        target_status="CANCELLED",
        allowed_from={"DRAFT", "SUBMITTED"},
        requester_only=False,
        required_permission="requests.cancel",
    )
