"""Real ClamAV and fail-closed scanner integration checks."""

from __future__ import annotations

import io
import socketserver
import struct
import threading
from unittest.mock import patch

import pytest

pytestmark = pytest.mark.clamav_integration

PDF_CLEAN = b"%PDF-1.7\nWorkFlowX integration clean document.\n%%EOF\n"
EICAR_SAMPLE = (
    b"%PDF-1.7\n"
    b"X5O!P%@AP[4\\PZX54(P^)7CC)7}$EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*\n"
    b"%%EOF\n"
)


def _upload(
    db,
    factory,
    request_id,
    storage,
    scanner,
    content: bytes,
    filename: str,
):
    from app.modules.requests.attachments import upload_request_attachment

    organization, membership, user = factory.actor_context(db)
    return upload_request_attachment(
        db,
        organization=organization,
        membership=membership,
        actor=user,
        request_id=request_id,
        source=io.BytesIO(content),
        original_filename=filename,
        storage=storage,
        scanner=scanner,
    )


def _open(db, factory, request_id, attachment_id, storage, *, outsider: bool = False):
    from app.modules.requests.attachments import open_request_attachment

    organization, membership, _user = factory.actor_context(db)
    if outsider:
        from app.modules.organizations.models import OrganizationMembership

        membership = db.get(OrganizationMembership, factory.ids.other_membership_id)
    return open_request_attachment(
        db,
        organization_id=organization.id,
        membership_id=membership.id,
        request_id=request_id,
        attachment_id=attachment_id,
        storage=storage,
    )


@pytest.mark.parametrize("sample", ["clean", "infected"])
def test_real_clamav_classifies_clean_and_eicar_samples_and_download_policy(
    mysql_test_target,
    mysql_session_factory,
    request_fixture_factory,
    real_clamav_scanner,
    tmp_path,
    sample: str,
):
    from app.modules.requests.attachment_storage import PrivateLocalAttachmentStorage
    from app.modules.requests.attachments import RequestAttachmentError

    storage = PrivateLocalAttachmentStorage(tmp_path / f"clamav-private-{sample}")
    content = PDF_CLEAN if sample == "clean" else EICAR_SAMPLE
    with mysql_session_factory() as db:
        request_id = request_fixture_factory.create_request(db, "optional_file").id
        attachment = _upload(
            db, request_fixture_factory, request_id, storage, real_clamav_scanner,
            content, f"{sample}.pdf",
        )
        expected = "CLEAN" if sample == "clean" else "REJECTED"
        assert attachment.scan_status == expected
        stored_path = storage.root / attachment.storage_key
        assert stored_path.is_file() is (sample == "clean")

        if sample == "clean":
            download = _open(db, request_fixture_factory, request_id, attachment.id, storage)
            try:
                assert download.file_object.read() == content
            finally:
                download.file_object.close()
            with pytest.raises(RequestAttachmentError) as failure:
                _open(
                    db, request_fixture_factory, request_id, attachment.id,
                    storage, outsider=True,
                )
            assert failure.value.status_code == 404
        else:
            with pytest.raises(RequestAttachmentError) as failure:
                _open(db, request_fixture_factory, request_id, attachment.id, storage)
            assert failure.value.status_code == 409


def test_quarantined_attachment_is_not_downloadable(
    mysql_test_target, mysql_session_factory, request_fixture_factory, tmp_path
):
    from app.modules.requests.attachment_scanner import DisabledAttachmentScanner
    from app.modules.requests.attachment_storage import PrivateLocalAttachmentStorage
    from app.modules.requests.attachments import RequestAttachmentError

    storage = PrivateLocalAttachmentStorage(tmp_path / "clamav-quarantine-private")
    with mysql_session_factory() as db:
        request_id = request_fixture_factory.create_request(db, "optional_file").id
        attachment = _upload(
            db, request_fixture_factory, request_id, storage,
            DisabledAttachmentScanner(), PDF_CLEAN, "quarantined.pdf",
        )
        assert attachment.scan_status == "QUARANTINED"
        with pytest.raises(RequestAttachmentError) as failure:
            _open(db, request_fixture_factory, request_id, attachment.id, storage)
        assert failure.value.status_code == 409


def test_unavailable_clamd_fails_closed_and_never_allows_download(
    mysql_test_target,
    mysql_session_factory,
    request_fixture_factory,
    real_clamav_scanner,
    tmp_path,
):
    from app.modules.requests.attachment_storage import PrivateLocalAttachmentStorage
    from app.modules.requests.attachments import RequestAttachmentError

    storage = PrivateLocalAttachmentStorage(tmp_path / "clamav-unavailable-private")
    with mysql_session_factory() as db:
        request_id = request_fixture_factory.create_request(db, "optional_file").id
        with patch(
            "app.modules.requests.attachment_scanner.socket.create_connection",
            side_effect=OSError("injected scanner outage; no details are logged"),
        ):
            attachment = _upload(
                db, request_fixture_factory, request_id, storage, real_clamav_scanner,
                PDF_CLEAN, "scanner-unavailable.pdf",
            )
        assert attachment.scan_status == "SCAN_FAILED"
        with pytest.raises(RequestAttachmentError) as failure:
            _open(db, request_fixture_factory, request_id, attachment.id, storage)
        assert failure.value.status_code == 409


class _MalformedClamdHandler(socketserver.BaseRequestHandler):
    """Consume INSTREAM framing without retaining or printing file bytes."""

    def _read_exact(self, size: int) -> bytes:
        chunks = bytearray()
        while len(chunks) < size:
            block = self.request.recv(size - len(chunks))
            if not block:
                raise ConnectionError("scanner test client disconnected")
            chunks.extend(block)
        return bytes(chunks)

    def handle(self) -> None:
        command = bytearray()
        while not command.endswith(b"\0"):
            command.extend(self.request.recv(1))
        while True:
            size = struct.unpack("!I", self._read_exact(4))[0]
            if size == 0:
                break
            self._read_exact(size)
        self.request.sendall(b"stream: NOT_A_CLAMAV_VERDICT\0")


class _LocalMalformedClamd(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


def test_malformed_clamd_response_leaves_attachment_unavailable(
    mysql_test_target, mysql_session_factory, request_fixture_factory, tmp_path
):
    from app.modules.requests.attachment_scanner import ClamAVAttachmentScanner
    from app.modules.requests.attachment_storage import PrivateLocalAttachmentStorage
    from app.modules.requests.attachments import RequestAttachmentError

    storage = PrivateLocalAttachmentStorage(tmp_path / "clamav-malformed-private")
    with _LocalMalformedClamd(("127.0.0.1", 0), _MalformedClamdHandler) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        scanner = ClamAVAttachmentScanner("127.0.0.1", server.server_address[1], 5)
        try:
            with mysql_session_factory() as db:
                request_id = request_fixture_factory.create_request(db, "optional_file").id
                attachment = _upload(
                    db, request_fixture_factory, request_id, storage, scanner,
                    PDF_CLEAN, "malformed-response.pdf",
                )
                assert attachment.scan_status == "SCAN_FAILED"
                with pytest.raises(RequestAttachmentError) as failure:
                    _open(db, request_fixture_factory, request_id, attachment.id, storage)
                assert failure.value.status_code == 409
        finally:
            server.shutdown()
            thread.join(timeout=10)
            server.server_close()


