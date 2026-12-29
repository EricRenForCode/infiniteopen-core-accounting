"""Verify real pg_dump snapshots and restrict downloads to published backups."""

import hashlib
import os
from io import BytesIO
from uuid import uuid4
from zipfile import ZipFile

import pytest
from fastapi import HTTPException
from sqlalchemy import select, text

from app.models.audit import AuditLog
from app.models.original_document import OriginalDocument
from app.services import web_backups
from app.services.document_duplicates import storage_name

BASE = "/api/v1/admin/backup"


@pytest.fixture
def storage(tmp_path, monkeypatch):
    root = tmp_path / "backups"
    root.mkdir(mode=0o700)
    monkeypatch.setenv("WEB_BACKUP_DIR", str(root))
    monkeypatch.setenv("UPLOAD_DIR", str(tmp_path / "uploads"))
    return root


async def test_backup_checks_live_permission_and_ignores_partial_or_linked_files(
    storage, client, auth_headers, async_session, test_role,
):
    file_id = uuid4()
    url = f"{BASE}s/{file_id}/download"
    partial = storage / ".interrupted"
    partial.write_bytes(b"partial")
    (storage / f"accounting-{file_id.hex}.zip").symlink_to(partial)
    assert (await client.get(BASE + "s", headers=auth_headers)).json() == []
    assert (await client.get(url, headers=auth_headers)).status_code == 404
    assert (await client.get(url)).status_code in (401, 403)
    test_role.permissions = {**test_role.permissions, "admin:backup": False}
    await async_session.commit()
    for method, path in [("GET", BASE + "s"), ("POST", BASE), ("GET", url)]:
        response = await client.request(method, path, headers=auth_headers)
        assert response.status_code == 403, response.text


async def test_backup_refuses_insecure_directory(storage, client, auth_headers):
    storage.chmod(0o755)
    response = await client.get(BASE + "s", headers=auth_headers)
    assert response.status_code == 503 and "700" in response.text


@pytest.mark.skipif(not os.getenv("CA_TEST_POSTGRES_URL"), reason="Requires PostgreSQL snapshots")
async def test_empty_schema_ahead_of_the_ledger_is_not_a_valid_backup(engine):
    async with engine.begin() as connection:
        schema = await web_backups._archive_schema(connection)
        assert schema.startswith("case_")
        await connection.execute(text(f'SET LOCAL search_path TO public, "{schema}"'))
        assert await connection.scalar(text("SELECT current_schema()")) == "public"
        assert await connection.scalar(text("SELECT to_regclass('vouchers') IS NOT NULL"))
        with pytest.raises(HTTPException, match="跨数据库模式"):
            await web_backups._archive_schema(connection)


@pytest.mark.skipif(not os.getenv("CA_TEST_POSTGRES_URL"), reason="Requires PostgreSQL snapshots")
async def test_backup_archive_includes_referenced_files_and_valid_dump_only(
    storage, client, auth_headers, async_session, test_user, engine,
):
    docs = storage.parent / "uploads" / "original_documents"
    docs.mkdir(parents=True)
    content = b"%PDF-1.4 receipt"
    key = storage_name(content, ".pdf")
    (docs / key).write_bytes(content)
    (docs / ".env").write_bytes(b"not a receipt")
    async_session.add(OriginalDocument(
        storage_key=key, file_name="一张收据.pdf", file_size=len(content),
        content_type="application/pdf", uploader_id=test_user.id,
    ))
    await async_session.commit()
    async with engine.begin() as gate:
        await gate.execute(text("SELECT pg_advisory_xact_lock(474106903)"))
        assert (await client.post(BASE, headers=auth_headers)).status_code == 409
    result = await client.post(BASE, headers=auth_headers)
    assert result.status_code == 201, result.text
    item = result.json()
    assert (storage / item["name"]).stat().st_mode & 0o777 == 0o600
    assert (await client.get(BASE + "s", headers=auth_headers)).json() == [item]
    download = await client.get(f"{BASE}s/{item['id']}/download", headers=auth_headers)
    assert download.status_code == 200 and len(download.content) == item["size_bytes"]
    assert "no-store" in download.headers["cache-control"]
    with ZipFile(BytesIO(download.content)) as archive:
        path = f"uploads/original_documents/{key}"
        assert set(archive.namelist()) == {"database.dump", path, "SHA256SUMS"}
        assert archive.read("database.dump").startswith(b"PGDMP")
        assert archive.read(path) == content
        for entry in archive.read("SHA256SUMS").decode().splitlines():
            digest, name = entry.split("  ")
            assert digest == hashlib.sha256(archive.read(name)).hexdigest()
    actions = await async_session.scalars(select(AuditLog.action).where(AuditLog.resource_type == "backup"))
    assert sorted(actions.all()) == ["BACKUP", "DOWNLOAD"]
    (docs / key).write_bytes(b"x" * len(content))
    assert (await client.post(BASE, headers=auth_headers)).status_code == 409
    assert (await client.get(BASE + "s", headers=auth_headers)).json() == [item]
    assert [p.name for p in storage.iterdir()] == [item["name"]]


async def test_failed_dump_never_publishes(storage, client, auth_headers, monkeypatch):
    async def fail(*args, **kwargs):
        raise FileNotFoundError("private path")
    monkeypatch.setattr(web_backups.asyncio, "create_subprocess_exec", fail)
    response = await client.post(BASE, headers=auth_headers)
    assert response.status_code == 503 and "private path" not in response.text
    assert not list(storage.iterdir())
