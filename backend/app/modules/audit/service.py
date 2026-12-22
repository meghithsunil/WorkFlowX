"""Centralized, metadata-restricted audit event writer."""

import json
from uuid import UUID

from sqlalchemy.orm import Session

from app.modules.identity.models import User
from app.modules.organizations.models import AuditEvent

# Preserve the Phase 4 allowlist. Request events use their entity ID and the
# existing safe ``status`` field; payload values never enter audit metadata.
ALLOWED_AUDIT_METADATA = frozenset(
    {"previous_owner_membership_id", "department_id", "role_id", "status", "request_id"}
)


def write_audit_event(
    db: Session,
    actor: User | None,
    organization_id: UUID | None,
    action: str,
    entity_type: str,
    entity_id: UUID | str | None,
    metadata: dict | None = None,
) -> None:
    """Queue a minimized event; caller owns the transaction and commit."""
    safe_metadata = metadata or {}
    if set(safe_metadata) - ALLOWED_AUDIT_METADATA:
        raise ValueError("Unsupported audit metadata field.")
    if any(
        not isinstance(value, (str, int, bool)) or len(str(value)) > 100
        for value in safe_metadata.values()
    ):
        raise ValueError("Audit metadata values must be short scalar identifiers.")
    db.add(
        AuditEvent(
            organization_id=organization_id,
            actor_user_id=actor.id if actor else None,
            action=action,
            entity_type=entity_type,
            entity_id=str(entity_id) if entity_id else None,
            metadata_json=json.dumps(safe_metadata, separators=(",", ":")),
        )
    )
