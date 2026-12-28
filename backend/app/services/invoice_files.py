"""Stage untrusted uploads under server-generated names with bounded reads."""

import hashlib
import os
import stat
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from fastapi import HTTPException, UploadFile
from starlette.concurrency import run_in_threadpool

from app.config import Settings
from app.services.document_duplicates import storage_digest

FORMATS = {
    ".jpg": ("image/jpeg", b"\xff\xd8\xff"),
    ".jpeg": ("image/jpeg", b"\xff\xd8\xff"),
    ".png": ("image/png", b"\x89PNG\r\n\x1a\n"),
    ".pdf": ("application/pdf", b"%PDF-"),
}


@dataclass(frozen=True)
class StagedFile:
    path: Path
    suffix: str
    media_type: str
    digest: str
    size: int

    def publish(self) -> Path:
        # Same immutable format used by document_duplicates.content_key.
        return self.path.rename(self.path.with_name(f"{uuid4().hex}-{self.digest}{self.suffix}"))


def _read_upload(file: UploadFile, path: Path, suffix: str, limit: int) -> StagedFile:
    if suffix not in FORMATS:
        raise HTTPException(422, "仅支持 JPG、PNG 和 PDF")
    media_type, header = FORMATS[suffix]
    digest = hashlib.sha256()
    size = 0
    with path.open("xb") as stream:
        while block := file.file.read(128 * 1024):
            if size + len(block) > limit:
                raise HTTPException(413, "文件超过大小限制")
            if not size and not block.startswith(header):
                raise HTTPException(422, "文件内容与格式不符")
            size += len(block)
            digest.update(block)
            stream.write(block)
    if not size:
        raise HTTPException(422, "不支持空文件")
    return StagedFile(path, suffix, media_type, digest.hexdigest(), size)


@asynccontextmanager
async def stage_file(file: UploadFile, name: str, root: Path, limit: int):
    root.mkdir(parents=True, exist_ok=True)
    path = root / f".{uuid4().hex}.partial"
    try:
        yield await run_in_threadpool(_read_upload, file, path, Path(name).suffix.lower(), limit)
    finally:
        path.unlink(missing_ok=True)


def _revision(stats):
    return (stats.st_dev, stats.st_ino, stats.st_size, stats.st_mtime_ns, stats.st_ctime_ns)


@dataclass(frozen=True)
class VerifiedInvoice:
    """Use the exact bytes that were verified, even if the file is replaced."""

    name: str
    suffix: str
    content: bytes
    revision: tuple

    def read_bytes(self) -> bytes:
        return self.content


def verified_source(key: str, size: int) -> VerifiedInvoice | None:
    digest = storage_digest(key)
    settings = Settings()
    if not digest or not 0 < size <= settings.UPLOAD_MAX_BYTES:
        return None
    root = Path(settings.UPLOAD_DIR) / "original_documents"
    path = root / key
    try:
        if root.is_symlink():
            return None
        before = path.lstat()
        if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1 or before.st_size != size:
            return None
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        with os.fdopen(os.open(path, flags), "rb") as stream:
            if not os.path.samestat(before, os.fstat(stream.fileno())):
                return None
            content = stream.read(size + 1)
    except OSError:
        return None
    if len(content) != size or hashlib.sha256(content).hexdigest() != digest:
        return None
    return VerifiedInvoice(key, path.suffix, content, _revision(before))


def attachment_unchanged(root: Path, key: str, verified: tuple | None) -> bool:
    """Detect replacements and concurrent edits since the out-of-lock read."""
    if not verified or key != verified[0] or root.is_symlink():
        return False
    try:
        return _revision((root / key).lstat()) == verified[1]
    except OSError:
        return False
