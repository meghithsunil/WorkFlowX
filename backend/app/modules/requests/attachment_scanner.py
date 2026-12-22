"""Fail-closed malware scanner interface with optional ClamAV daemon support."""

from __future__ import annotations

import socket
import struct
from enum import StrEnum
from pathlib import Path
from typing import Protocol

from app.core.config import Settings, settings


class ScanVerdict(StrEnum):
    CLEAN = "CLEAN"
    INFECTED = "INFECTED"


class AttachmentScannerError(Exception):
    """Scanner is unavailable or returned an unrecognized response."""


class AttachmentScanner(Protocol):
    def scan(self, path: Path) -> ScanVerdict: ...


class DisabledAttachmentScanner:
    """No scanner configured; never reports a file as clean."""

    def scan(self, path: Path) -> ScanVerdict:
        raise AttachmentScannerError("No malware scanner is configured.")


class ClamAVAttachmentScanner:
    """Scan using clamd's INSTREAM protocol without logging file content."""

    def __init__(self, host: str, port: int, timeout_seconds: float) -> None:
        self.host = host
        self.port = port
        self.timeout_seconds = timeout_seconds

    def scan(self, path: Path) -> ScanVerdict:
        try:
            with socket.create_connection(
                (self.host, self.port), timeout=self.timeout_seconds
            ) as connection, path.open("rb") as source:
                connection.settimeout(self.timeout_seconds)
                connection.sendall(b"zINSTREAM\0")
                while chunk := source.read(64 * 1024):
                    connection.sendall(struct.pack("!I", len(chunk)))
                    connection.sendall(chunk)
                connection.sendall(struct.pack("!I", 0))
                response = bytearray()
                while len(response) <= 4096:
                    block = connection.recv(1024)
                    if not block:
                        break
                    response.extend(block)
                    if b"\0" in response or b"\n" in response:
                        break
            result = bytes(response).decode("ascii", errors="strict").strip("\0\r\n ")
        except Exception:
            raise AttachmentScannerError("Malware scanner is unavailable.") from None

        if result.endswith(": OK"):
            return ScanVerdict.CLEAN
        if result.endswith(" FOUND"):
            return ScanVerdict.INFECTED
        raise AttachmentScannerError("Malware scanner returned an invalid response.")


def build_attachment_scanner(config: Settings = settings) -> AttachmentScanner:
    if config.attachment_scanner_backend == "clamav":
        # Settings validation requires a host for this backend.
        assert config.attachment_clamav_host is not None
        return ClamAVAttachmentScanner(
            config.attachment_clamav_host,
            config.attachment_clamav_port,
            config.attachment_scanner_timeout_seconds,
        )
    return DisabledAttachmentScanner()
