"""A flush reads only the authenticated actor of its own session."""

import asyncio
from uuid import uuid4

from fastapi import Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import _write_audit_log, bind_audit_actor
from app.models.account import Account


def record(db):
    account = Account(id=uuid4(), code="1001", name="现金", level=1, type="asset", dc_type="D")
    _write_audit_log(db.sync_session, "INSERT", account)
    entry, = db.new
    return entry.user_id, entry.ip_address


async def test_isolated_actors_during_overlapping_flushes():
    both_bound = asyncio.Barrier(2)

    async def write(actor, addr):
        async with AsyncSession() as db:
            req = Request({"type": "http", "headers": [(b"x-forwarded-for", addr.encode())]})
            bind_audit_actor(db, actor, req)
            await both_bound.wait()
            return record(db)

    maker, reviewer = uuid4(), uuid4()
    assert await asyncio.gather(
        write(maker, "192.0.2.1, 192.0.2.2"),
        write(reviewer, "invalid"),
    ) == [(maker, "192.0.2.1"), (reviewer, None)]
    async with AsyncSession() as unbound:
        assert record(unbound) == (None, None)
