"""Conservative reconciliation for private attachment storage."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Callable

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modules.requests.attachment_storage import AttachmentStorage
from app.modules.requests.models import RequestAttachment

MINIMUM_ORPHAN_AGE = timedelta(hours=24)


@dataclass(frozen=True)
class ReconciliationReport:
    candidate_keys: tuple[str, ...]
    deleted_keys: tuple[str, ...]


def reconcile_unreferenced_files(
    session_factory: Callable[[], Session],
    storage: AttachmentStorage,
    *,
    now: datetime | None = None,
    delete_unreferenced: bool = False,
) -> ReconciliationReport:
    """Report old unreferenced blobs; deletion is explicit and DB-reference checked.

    The normal upload protocol commits a QUARANTINED attachment row before it
    finalizes a blob. This means an in-flight upload already has a durable DB
    reference. A fresh session is used per check to avoid a stale repeatable-read
    snapshot. Run destructive reconciliation only after all pre-reservation
    application workers have been drained. Dry-run is the default.
    """
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        raise ValueError("Reconciliation time must be timezone-aware.")
    cutoff = now.astimezone(timezone.utc) - MINIMUM_ORPHAN_AGE
    candidates: list[str] = []
    deleted: list[str] = []

    for stored_file in storage.list_finalized_files():
        if stored_file.modified_at > cutoff:
            continue
        with session_factory() as db:
            is_referenced = db.scalar(
                select(RequestAttachment.id).where(
                    RequestAttachment.storage_key == stored_file.storage_key
                )
            )
        if is_referenced is not None:
            continue
        candidates.append(stored_file.storage_key)
        if delete_unreferenced:
            # Recheck immediately before removal; never infer orphanhood from age.
            with session_factory() as db:
                is_referenced = db.scalar(
                    select(RequestAttachment.id).where(
                        RequestAttachment.storage_key == stored_file.storage_key
                    )
                )
            if is_referenced is None:
                storage.delete(stored_file.storage_key)
                deleted.append(stored_file.storage_key)

    return ReconciliationReport(tuple(candidates), tuple(deleted))
