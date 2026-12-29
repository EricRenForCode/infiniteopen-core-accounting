"""Private, atomically published PostgreSQL and receipt archives."""

import asyncio
import hashlib
import os
import re
import stat
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID, uuid4
from zipfile import BadZipFile, ZipFile

from fastapi import HTTPException
from sqlalchemy import select, text
from sqlalchemy.engine import URL
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession
from starlette.concurrency import run_in_threadpool

from app.config import Settings
from app.models.original_document import OriginalDocument
from app.schemas.period import BackupResponse
from app.services.document_duplicates import storage_digest


def _directory() -> Path:
    path = Path(Settings().WEB_BACKUP_DIR)
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    if path.is_symlink() or not path.is_dir() or path.stat().st_mode & 0o077:
        raise HTTPException(503, "备份目录须为仅应用账户可访问的独立目录（权限 700）")
    return path


def _metadata(path: Path) -> BackupResponse | None:
    match = re.fullmatch(r"accounting-([a-f0-9]{32})\.zip", path.name)
    if not match:
        return None
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or not info.st_size:
        return None
    return BackupResponse(
        id=str(UUID(hex=match[1])), name=path.name, size_bytes=info.st_size,
        created_at=datetime.fromtimestamp(info.st_mtime, timezone.utc),
    )


def list_archives() -> list[BackupResponse]:
    try:
        rows = [item for path in _directory().iterdir() if (item := _metadata(path))]
        return sorted(rows, key=lambda item: item.created_at, reverse=True)
    except OSError:
        raise HTTPException(503, "无法读取备份目录，请检查磁盘和目录权限") from None


def archive_path(backup_id: UUID) -> Path:
    try:
        path = _directory() / f"accounting-{backup_id.hex}.zip"
        if _metadata(path):
            return path
    except OSError:
        raise HTTPException(503, "暂时无法读取备份目录") from None
    raise HTTPException(404, "备份不存在或不可用")


async def _dump(url: URL, snapshot: str, schema: str, target: Path) -> None:
    # Pass no user-supplied command text or credentials on the command line.
    env = {
        "PATH": os.environ["PATH"],
        "PGHOST": str(url.query.get("host") or url.host or ""),
        "PGPORT": str(url.query.get("port") or url.port or 5432),
        "PGUSER": url.username or "", "PGPASSWORD": url.password or "",
        "PGDATABASE": url.database or "", "PGCONNECT_TIMEOUT": "10",
    }
    if "sslmode" in url.query:
        env["PGSSLMODE"] = str(url.query["sslmode"])
    if not re.fullmatch(r"[a-z_][a-z0-9_]*", schema):
        raise HTTPException(503, "数据库模式名不受支持，请使用服务器备份")
    try:
        process = await asyncio.create_subprocess_exec(
            "pg_dump", "--format=custom", "--no-owner", "--no-privileges", "--no-password",
            "--schema", schema, "--snapshot", snapshot, "--file", str(target),
            env=env, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
        )
    except FileNotFoundError:
        raise HTTPException(503, "服务器缺少 pg_dump，请安装匹配的 PostgreSQL 客户端") from None
    try:
        if await asyncio.wait_for(process.wait(), 600) != 0 or not target.stat().st_size:
            raise HTTPException(503, "数据库备份失败，请核对数据库连接、客户端版本和可用空间")
    except TimeoutError:
        raise HTTPException(504, "数据库备份超时，请在维护窗口使用服务器备份") from None
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()


def _package(target: Path, dump: Path, documents: list) -> None:
    root = Path(Settings().UPLOAD_DIR) / "original_documents"
    checksums = []
    with ZipFile(target, "x") as archive:
        def copy(path, name, size, expected=None):
            digest = hashlib.sha256()
            with path.open("rb") as source, archive.open(name, "w", force_zip64=True) as dest:
                while block := source.read(1024 * 1024):
                    digest.update(block)
                    dest.write(block)
                if source.tell() != size or (expected and digest.hexdigest() != expected):
                    raise HTTPException(409, "备份时原始票据校验失败，请核对附件后重试")
            checksums.append(f"{digest.hexdigest()}  {name}\n")

        copy(dump, "database.dump", dump.stat().st_size)
        for key, size, expected in documents:
            # Only immutable keys referenced in this same database snapshot.
            path = root / key
            if root.is_symlink() or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", key):
                raise HTTPException(409, "原始票据路径异常，请检查上传目录")
            try:
                info = path.lstat()
                if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size != size:
                    raise HTTPException(409, "原始票据文件异常，请核对上传目录")
                copy(path, f"uploads/original_documents/{key}", size, expected or storage_digest(key))
            except FileNotFoundError:
                raise HTTPException(409, "原始票据缺失或备份时被删除，请核对附件后重试") from None
        archive.writestr("SHA256SUMS", "".join(checksums))
    target.chmod(0o600)
    with ZipFile(target) as check:
        if check.testzip() is not None:
            raise BadZipFile("backup verification failed")


async def _archive_schema(connection: AsyncConnection) -> str:
    # current_schema() alone can name an empty schema earlier on search_path.
    # Every table used by this instance must resolve inside the exported one.
    schema = await connection.scalar(text("SELECT current_schema()"))
    available = set(await connection.scalars(text("""
        SELECT c.relname FROM pg_catalog.pg_class AS c
        JOIN pg_catalog.pg_namespace AS n ON n.oid = c.relnamespace
        WHERE n.nspname = current_schema() AND c.relkind IN ('r', 'p')
          AND pg_catalog.pg_table_is_visible(c.oid)
    """)))
    if not schema or not ({"alembic_version"} | set(OriginalDocument.metadata.tables)) <= available:
        raise HTTPException(503, "账套表缺失或跨数据库模式，已取消备份，请检查迁移版本和搜索路径")
    return schema


async def create_archive(db: AsyncSession) -> BackupResponse:
    engine = (await db.connection()).engine
    if engine.dialect.name != "postgresql":
        raise HTTPException(503, "网页备份需要 PostgreSQL 数据库")
    try:
        root = _directory()
        name = f"accounting-{uuid4().hex}.zip"
        with tempfile.TemporaryDirectory(dir=root) as work:
            dump, partial = Path(work) / "database.dump", Path(work) / name
            # One backup per database across workers. The transaction owns both
            # the advisory lock and the MVCC snapshot imported by pg_dump.
            async with engine.connect() as connection:
                await connection.execution_options(isolation_level="REPEATABLE READ")
                async with connection.begin():
                    if not await connection.scalar(text("SELECT pg_try_advisory_xact_lock(474106903)")):
                        raise HTTPException(409, "已有备份正在执行，请稍后刷新列表")
                    schema = await _archive_schema(connection)
                    snapshot = await connection.scalar(text("SELECT pg_export_snapshot()"))
                    docs = (await connection.execute(select(
                        OriginalDocument.storage_key, OriginalDocument.file_size, OriginalDocument.content_key,
                    ).distinct())).all()
                    await _dump(engine.url, snapshot, schema, dump)
                    await run_in_threadpool(_package, partial, dump, docs)
            final = partial.replace(root / name)
            result = _metadata(final)
            if result is None:
                raise HTTPException(503, "未能生成可用备份")
            return result
    except (OSError, BadZipFile):
        raise HTTPException(503, "备份写入或校验失败，请检查目录权限和磁盘空间") from None
