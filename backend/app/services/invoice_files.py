"""Stage untrusted uploads under server-generated names with bounded reads."""

import hashlib
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from fastapi import HTTPException, UploadFile
from starlette.concurrency import run_in_threadpool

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
