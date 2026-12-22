"""Private local attachment storage with an object-storage-ready interface."""

from __future__ import annotations

import hashlib
import os
import re
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import BinaryIO, Protocol


class AttachmentStorageError(Exception):
    """Storage failure with no filesystem path in its public message."""


class AttachmentTooLargeError(Exception):
    """Streamed attachment exceeded its configured size limit."""


@dataclass(frozen=True)
class StagedAttachment:
    temporary_path: Path
    size_bytes: int
    sha256_hex: str
    signature_prefix: bytes


@dataclass(frozen=True)
class StoredAttachmentFile:
    storage_key: str
    modified_at: datetime


class AttachmentStorage(Protocol):
    def stage_upload(self, source: BinaryIO, *, max_bytes: int) -> StagedAttachment: ...

    def finalize(self, staged: StagedAttachment, storage_key: str) -> None: ...

    def discard(self, staged: StagedAttachment) -> None: ...

    def delete(self, storage_key: str) -> None: ...

    def open(self, storage_key: str) -> BinaryIO: ...

    def list_finalized_files(self) -> list[StoredAttachmentFile]: ...


_STORAGE_KEY_PATTERN = re.compile(r"^[a-f0-9]{32}\.(?:pdf|png|jpg)$")


class PrivateLocalAttachmentStorage:
    """Store files below a private root, never below a static/public directory."""

    def __init__(self, root: Path) -> None:
        self.root = root.expanduser().resolve()
        if any(part.casefold() in {"public", "static"} for part in self.root.parts):
            raise AttachmentStorageError("Attachment storage must be outside public/static directories.")
        self.staging_root = self.root / ".staging"

    def _ensure_directories(self) -> None:
        try:
            self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
            self.staging_root.mkdir(mode=0o700, parents=True, exist_ok=True)
            if self.root.is_symlink() or self.staging_root.is_symlink():
                raise OSError
            if os.name != "nt":
                os.chmod(self.root, 0o700)
                os.chmod(self.staging_root, 0o700)
        except OSError:
            raise AttachmentStorageError("Private attachment storage is unavailable.") from None

    def stage_upload(self, source: BinaryIO, *, max_bytes: int) -> StagedAttachment:
        self._ensure_directories()
        file_descriptor = -1
        temporary_path: Path | None = None
        complete = False
        try:
            file_descriptor, raw_path = tempfile.mkstemp(
                prefix="upload-", suffix=".part", dir=self.staging_root
            )
            temporary_path = Path(raw_path)
            digest = hashlib.sha256()
            prefix = bytearray()
            size = 0
            with os.fdopen(file_descriptor, "wb") as target:
                file_descriptor = -1
                while True:
                    chunk = source.read(64 * 1024)
                    if not chunk:
                        break
                    if not isinstance(chunk, bytes):
                        raise AttachmentStorageError("Attachment stream is invalid.")
                    if size + len(chunk) > max_bytes:
                        raise AttachmentTooLargeError
                    size += len(chunk)
                    digest.update(chunk)
                    if len(prefix) < 32:
                        prefix.extend(chunk[: 32 - len(prefix)])
                    target.write(chunk)
                target.flush()
                os.fsync(target.fileno())
            if size == 0:
                raise AttachmentStorageError("Empty files are not accepted.")
            complete = True
            return StagedAttachment(
                temporary_path=temporary_path,
                size_bytes=size,
                sha256_hex=digest.hexdigest(),
                signature_prefix=bytes(prefix),
            )
        except AttachmentTooLargeError:
            raise
        except AttachmentStorageError:
            raise
        except Exception:
            raise AttachmentStorageError("Attachment could not be staged safely.") from None
        finally:
            if file_descriptor >= 0:
                os.close(file_descriptor)
            if not complete and temporary_path is not None:
                try:
                    temporary_path.unlink(missing_ok=True)
                except OSError:
                    pass

    def finalize(self, staged: StagedAttachment, storage_key: str) -> None:
        self._ensure_directories()
        destination = self._path_for_key(storage_key)
        try:
            if staged.temporary_path.parent.resolve() != self.staging_root.resolve():
                raise AttachmentStorageError("Staged attachment is invalid.")
            os.replace(staged.temporary_path, destination)
        except AttachmentStorageError:
            raise
        except OSError:
            raise AttachmentStorageError("Attachment could not be finalized safely.") from None

    def delete(self, storage_key: str) -> None:
        try:
            self._path_for_key(storage_key).unlink(missing_ok=True)
        except OSError:
            raise AttachmentStorageError("Attachment cleanup failed.") from None

    def discard(self, staged: StagedAttachment) -> None:
        try:
            if staged.temporary_path.parent.resolve() == self.staging_root.resolve():
                staged.temporary_path.unlink(missing_ok=True)
        except OSError:
            # This best-effort cleanup is intentionally silent; callers fail closed.
            pass

    def open(self, storage_key: str) -> BinaryIO:
        try:
            return self._path_for_key(storage_key).open("rb")
        except OSError:
            raise AttachmentStorageError("Attachment is unavailable.") from None

    def list_finalized_files(self) -> list[StoredAttachmentFile]:
        """List only generated regular files directly below the private root."""
        self._ensure_directories()
        result: list[StoredAttachmentFile] = []
        try:
            for candidate in self.root.iterdir():
                if not _STORAGE_KEY_PATTERN.fullmatch(candidate.name):
                    continue
                if candidate.is_symlink() or not candidate.is_file():
                    continue
                metadata = candidate.stat(follow_symlinks=False)
                result.append(
                    StoredAttachmentFile(
                        storage_key=candidate.name,
                        modified_at=datetime.fromtimestamp(metadata.st_mtime, timezone.utc),
                    )
                )
        except OSError:
            raise AttachmentStorageError("Private attachment storage is unavailable.") from None
        return result

    def _path_for_key(self, storage_key: str) -> Path:
        if not _STORAGE_KEY_PATTERN.fullmatch(storage_key):
            raise AttachmentStorageError("Attachment is unavailable.")
        candidate = self.root / storage_key
        try:
            if candidate.resolve().parent != self.root:
                raise AttachmentStorageError("Attachment is unavailable.")
        except OSError:
            raise AttachmentStorageError("Attachment is unavailable.") from None
        return candidate
