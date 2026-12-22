"""InnoDB concurrency checks; require an approved disposable MySQL schema."""

from __future__ import annotations

import io
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from sqlalchemy import func, select

pytestmark = pytest.mark.mysql_integration


class BlockingCleanScanner:
    """Block scanning while a separate observer connection remains checked out.

    The observer connection proves the racing submit operation obtains a
    different live MySQL connection. It is not the upload service's connection.
    The upload service releases its DB connection while it scans.
    """

    def __init__(self, started, release, sessions, connection_id_checker) -> None:
        from app.modules.requests.attachment_scanner import ScanVerdict

        self.started = started
        self.release = release
        self.sessions = sessions
        self.connection_id_checker = connection_id_checker
        self.observer_connection_id: int | None = None

    def scan(self, path: Path) -> ScanVerdict:
        from app.modules.requests.attachment_scanner import ScanVerdict

        # Hold a distinct checked-out connection while scanning is blocked so
        # the racing submit worker can prove it has another server connection.
        with self.sessions() as db:
            self.observer_connection_id = self.connection_id_checker(db)
            self.started.set()
            if not self.release.wait(timeout=30):
                raise RuntimeError("Integration scanner barrier timed out.")
            return ScanVerdict.CLEAN


def _threaded_transition(
    sessions,
    factory,
    request_id,
    connection_id_checker,
    barrier,
    operation: str,
):
    with sessions() as db:
        from app.modules.requests.lifecycle import RequestLifecycleError
        from app.modules.requests.lifecycle import submit_request, withdraw_request

        connection_id = connection_id_checker(db)
        barrier.wait(timeout=30)
        organization, membership, user = factory.actor_context(db)
        try:
            if operation == "submit":
                result = submit_request(
                    db, organization=organization, membership=membership,
                    actor=user, request_id=request_id,
                )
            elif operation == "withdraw":
                result = withdraw_request(
                    db, organization=organization, membership=membership,
                    actor=user, request_id=request_id,
                )
            else:
                raise AssertionError("Unknown integration operation.")
            return connection_id, ("ok", result.status)
        except RequestLifecycleError as exc:
            db.rollback()
            return connection_id, ("error", exc.status_code)


def _history(sessions, request_id):
    from app.modules.requests.models import RequestStatusHistory

    with sessions() as db:
        rows = db.scalars(
            select(RequestStatusHistory)
            .where(RequestStatusHistory.request_id == request_id)
            .order_by(RequestStatusHistory.sequence_number)
        ).all()
        return [(row.sequence_number, row.from_status, row.to_status) for row in rows]


def test_duplicate_submissions_serialize_and_allocate_one_history_sequence(
    mysql_session_factory, request_fixture_factory, mysql_connection_id_checker
):
    from app.modules.requests.lifecycle import RequestLifecycleError
    from app.modules.requests.models import BusinessRequest

    sessions = mysql_session_factory
    with sessions() as db:
        request_row = request_fixture_factory.create_request(db)
        request_id = request_row.id

    barrier = threading.Barrier(2)
    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [
            executor.submit(
                _threaded_transition,
                sessions, request_fixture_factory, request_id,
                mysql_connection_id_checker, barrier, "submit",
            )
            for _ in range(2)
        ]
        results = [future.result(timeout=60) for future in futures]

    connection_ids = [item[0] for item in results]
    assert len(set(connection_ids)) == 2, "Concurrent workers shared one MySQL connection."
    assert sorted(item[1][0] for item in results) == ["error", "ok"]
    assert [item[1][1] for item in results if item[1][0] == "error"] == [409]
    assert _history(sessions, request_id) == [(1, "DRAFT", "SUBMITTED")]
    with sessions() as db:
        assert db.get(BusinessRequest, request_id).status == "SUBMITTED"


def test_concurrent_submit_and_withdraw_have_serial_history(
    mysql_session_factory, request_fixture_factory, mysql_connection_id_checker
):
    sessions = mysql_session_factory
    with sessions() as db:
        request_id = request_fixture_factory.create_request(db).id

    barrier = threading.Barrier(2)
    with ThreadPoolExecutor(max_workers=2) as executor:
        submit_future = executor.submit(
            _threaded_transition, sessions, request_fixture_factory, request_id,
            mysql_connection_id_checker, barrier, "submit",
        )
        withdraw_future = executor.submit(
            _threaded_transition, sessions, request_fixture_factory, request_id,
            mysql_connection_id_checker, barrier, "withdraw",
        )
        submit_result = submit_future.result(timeout=60)
        withdraw_result = withdraw_future.result(timeout=60)

    assert submit_result[0] != withdraw_result[0]
    assert submit_result[1] == ("ok", "SUBMITTED")
    assert withdraw_result[1] in {("error", 409), ("ok", "WITHDRAWN")}
    transitions = _history(sessions, request_id)
    assert transitions[0] == (1, "DRAFT", "SUBMITTED")
    if withdraw_result[1][0] == "ok":
        assert transitions == [
            (1, "DRAFT", "SUBMITTED"),
            (2, "SUBMITTED", "WITHDRAWN"),
        ]
    else:
        assert transitions == [(1, "DRAFT", "SUBMITTED")]


def test_comment_creation_racing_with_withdrawal_obeys_terminal_policy(
    mysql_session_factory, request_fixture_factory, mysql_connection_id_checker
):
    from app.modules.requests.comments import RequestCommentError, create_request_comment
    from app.modules.requests.lifecycle import submit_request
    from app.modules.requests.models import RequestComment, BusinessRequest
    from app.modules.requests.schemas import RequestCommentCreate

    sessions = mysql_session_factory
    with sessions() as db:
        request_id = request_fixture_factory.create_request(db).id
        organization, membership, user = request_fixture_factory.actor_context(db)
        submit_request(
            db, organization=organization, membership=membership,
            actor=user, request_id=request_id,
        )

    barrier = threading.Barrier(2)

    def add_comment():
        with sessions() as db:
            connection_id = mysql_connection_id_checker(db)
            barrier.wait(timeout=30)
            organization, membership, user = request_fixture_factory.actor_context(db)
            try:
                create_request_comment(
                    db, organization=organization, membership=membership, actor=user,
                    request_id=request_id,
                    payload=RequestCommentCreate(body="mysql concurrency comment"),
                )
                return connection_id, ("ok", 201)
            except RequestCommentError as exc:
                db.rollback()
                return connection_id, ("error", exc.status_code)

    def withdraw():
        return _threaded_transition(
            sessions, request_fixture_factory, request_id,
            mysql_connection_id_checker, barrier, "withdraw",
        )

    with ThreadPoolExecutor(max_workers=2) as executor:
        comment_future = executor.submit(add_comment)
        withdraw_future = executor.submit(withdraw)
        comment_result = comment_future.result(timeout=60)
        withdraw_result = withdraw_future.result(timeout=60)

    assert comment_result[0] != withdraw_result[0]
    assert withdraw_result[1] == ("ok", "WITHDRAWN")
    assert comment_result[1] in {("ok", 201), ("error", 409)}
    with sessions() as db:
        count = db.scalar(
            select(func.count()).select_from(RequestComment).where(
                RequestComment.request_id == request_id,
                RequestComment.deleted_at.is_(None),
            )
        )
        assert count == (1 if comment_result[1][0] == "ok" else 0)
        assert db.get(BusinessRequest, request_id).status == "WITHDRAWN"


def test_required_file_upload_racing_with_submit_fails_closed_until_clean_reference(
    mysql_session_factory, request_fixture_factory, mysql_connection_id_checker, tmp_path
):
    from app.modules.requests.attachments import upload_request_attachment
    from app.modules.requests.attachment_storage import PrivateLocalAttachmentStorage
    from app.modules.requests.lifecycle import RequestLifecycleError, submit_request, update_request_draft
    from app.modules.requests.models import BusinessRequest
    from app.modules.requests.schemas import BusinessRequestUpdate

    sessions = mysql_session_factory
    storage = PrivateLocalAttachmentStorage(tmp_path / "required-file-private")
    started, release = threading.Event(), threading.Event()
    scanner = BlockingCleanScanner(started, release, sessions, mysql_connection_id_checker)
    with sessions() as db:
        request_id = request_fixture_factory.create_request(db, "required_file").id

    def upload():
        with sessions() as db:
            mysql_connection_id_checker(db)
            organization, membership, user = request_fixture_factory.actor_context(db)
            return upload_request_attachment(
                db, organization=organization, membership=membership, actor=user,
                request_id=request_id, source=io.BytesIO(b"%PDF-1.7\nrequired proof"),
                original_filename="proof.pdf", storage=storage, scanner=scanner,
            )

    with ThreadPoolExecutor(max_workers=1) as executor:
        upload_future = executor.submit(upload)
        assert started.wait(timeout=30)
        with sessions() as db:
            connection_id = mysql_connection_id_checker(db)
            organization, membership, user = request_fixture_factory.actor_context(db)
            with pytest.raises(RequestLifecycleError) as failure:
                submit_request(
                    db, organization=organization, membership=membership,
                    actor=user, request_id=request_id,
                )
            assert failure.value.status_code == 422
            db.rollback()
            submit_connection_id = mysql_connection_id_checker(db)
            assert submit_connection_id != scanner.observer_connection_id
        release.set()
        attachment = upload_future.result(timeout=60)

    assert attachment.scan_status == "CLEAN"
    with sessions() as db:
        request_row = db.get(BusinessRequest, request_id)
        organization, membership, user = request_fixture_factory.actor_context(db)
        updated = update_request_draft(
            db, organization=organization, membership=membership, actor=user,
            request_id=request_id,
            payload=BusinessRequestUpdate(form_data={"proof": str(attachment.id)}),
        )
        assert updated.form_data["proof"] == str(attachment.id)
        submit_request(
            db, organization=organization, membership=membership,
            actor=user, request_id=request_id,
        )
        assert request_row.status == "SUBMITTED"
    assert connection_id > 0


def test_quarantined_attachment_reference_cannot_submit_until_clean(
    mysql_session_factory, request_fixture_factory
):
    """Exercise lifecycle validation against a durable quarantined reservation."""
    from uuid import uuid4

    from app.modules.requests.lifecycle import RequestLifecycleError, submit_request
    from app.modules.requests.models import RequestAttachment

    with mysql_session_factory() as db:
        request_row = request_fixture_factory.create_request(db, "required_file")
        organization, membership, user = request_fixture_factory.actor_context(db)
        attachment = RequestAttachment(
            organization_id=organization.id,
            request_id=request_row.id,
            uploaded_by_membership_id=membership.id,
            storage_key=f"{uuid4().hex}.pdf",
            original_filename="reserved-proof.pdf",
            media_type="application/pdf",
            size_bytes=128,
            sha256_hex="a" * 64,
            scan_status="QUARANTINED",
        )
        db.add(attachment)
        db.flush()
        # Seed the exact owner/request-scoped reference as if a draft update
        # raced after reservation. This deliberately bypasses draft validation
        # so the submission-time validation is independently exercised.
        request_row.form_data = {"proof": str(attachment.id)}
        db.commit()

        with pytest.raises(RequestLifecycleError) as failure:
            submit_request(
                db,
                organization=organization,
                membership=membership,
                actor=user,
                request_id=request_row.id,
            )
        assert failure.value.status_code == 422
        db.rollback()

        clean_attachment = db.get(RequestAttachment, attachment.id)
        assert clean_attachment is not None
        clean_attachment.scan_status = "CLEAN"
        db.commit()

        submitted = submit_request(
            db,
            organization=organization,
            membership=membership,
            actor=user,
            request_id=request_row.id,
        )
        assert submitted.status == "SUBMITTED"


def test_optional_file_upload_racing_with_submit_preserves_both_commits(
    mysql_session_factory, request_fixture_factory, mysql_connection_id_checker, tmp_path
):
    from app.modules.requests.attachments import upload_request_attachment
    from app.modules.requests.attachment_storage import PrivateLocalAttachmentStorage
    from app.modules.requests.lifecycle import submit_request
    from app.modules.requests.models import BusinessRequest

    sessions = mysql_session_factory
    storage = PrivateLocalAttachmentStorage(tmp_path / "optional-file-private")
    started, release = threading.Event(), threading.Event()
    scanner = BlockingCleanScanner(started, release, sessions, mysql_connection_id_checker)
    with sessions() as db:
        request_id = request_fixture_factory.create_request(db, "optional_file").id

    def upload():
        with sessions() as db:
            mysql_connection_id_checker(db)
            organization, membership, user = request_fixture_factory.actor_context(db)
            return upload_request_attachment(
                db, organization=organization, membership=membership, actor=user,
                request_id=request_id, source=io.BytesIO(b"%PDF-1.7\noptional proof"),
                original_filename="optional.pdf", storage=storage, scanner=scanner,
            )

    with ThreadPoolExecutor(max_workers=1) as executor:
        upload_future = executor.submit(upload)
        assert started.wait(timeout=30)
        with sessions() as db:
            connection_id = mysql_connection_id_checker(db)
            organization, membership, user = request_fixture_factory.actor_context(db)
            submitted = submit_request(
                db, organization=organization, membership=membership,
                actor=user, request_id=request_id,
            )
            assert submitted.status == "SUBMITTED"
            submit_connection_id = mysql_connection_id_checker(db)
            assert submit_connection_id != scanner.observer_connection_id
        release.set()
        attachment = upload_future.result(timeout=60)

    assert attachment.scan_status == "CLEAN"
    assert attachment.request_id == request_id
    assert connection_id > 0
    with sessions() as db:
        assert db.get(BusinessRequest, request_id).status == "SUBMITTED"
