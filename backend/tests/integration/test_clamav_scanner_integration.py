"""ClamAV scanner-interface tests; these do not use MySQL or application storage."""

from __future__ import annotations

import socketserver
import struct
import threading

import pytest

pytestmark = pytest.mark.clamav_scanner

PDF_CLEAN = b"%PDF-1.7\nWorkFlowX scanner-only clean sample.\n%%EOF\n"
EICAR_SAMPLE = (
    b"%PDF-1.7\n"
    b"X5O!P%@AP[4\\PZX54(P^)7CC)7}$EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*\n"
    b"%%EOF\n"
)


@pytest.mark.parametrize(
    ("content", "expected"),
    [(PDF_CLEAN, "CLEAN"), (EICAR_SAMPLE, "INFECTED")],
)
def test_real_clamav_classifies_samples_without_mysql(
    real_clamav_scanner, tmp_path, content: bytes, expected: str
):
    from app.modules.requests.attachment_scanner import ScanVerdict

    path = tmp_path / "clamav-scanner-sample.pdf"
    path.write_bytes(content)
    assert real_clamav_scanner.scan(path) == ScanVerdict(expected)


class _MalformedClamdHandler(socketserver.BaseRequestHandler):
    """Consume INSTREAM framing without retaining or printing file bytes."""

    def _read_exact(self, size: int) -> None:
        remaining = size
        while remaining:
            block = self.request.recv(remaining)
            if not block:
                raise ConnectionError("scanner test client disconnected")
            remaining -= len(block)

    def handle(self) -> None:
        command = bytearray()
        while not command.endswith(b"\0"):
            command.extend(self.request.recv(1))
        while True:
            size = struct.unpack("!I", self._read_exact_bytes(4))[0]
            if size == 0:
                break
            self._read_exact(size)
        self.request.sendall(b"stream: NOT_A_CLAMAV_VERDICT\0")

    def _read_exact_bytes(self, size: int) -> bytes:
        chunks = bytearray()
        while len(chunks) < size:
            block = self.request.recv(size - len(chunks))
            if not block:
                raise ConnectionError("scanner test client disconnected")
            chunks.extend(block)
        return bytes(chunks)


class _LocalMalformedClamd(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


def test_malformed_clamd_response_is_rejected_without_mysql(tmp_path):
    from app.modules.requests.attachment_scanner import (
        AttachmentScannerError,
        ClamAVAttachmentScanner,
    )

    path = tmp_path / "scanner-protocol-sample.pdf"
    path.write_bytes(PDF_CLEAN)
    with _LocalMalformedClamd(("127.0.0.1", 0), _MalformedClamdHandler) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        scanner = ClamAVAttachmentScanner("127.0.0.1", server.server_address[1], 5)
        try:
            with pytest.raises(AttachmentScannerError):
                scanner.scan(path)
        finally:
            server.shutdown()
            thread.join(timeout=10)
            server.server_close()
