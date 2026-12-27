from urllib.parse import unquote

import pytest
from httpx import AsyncClient

from app.api.v1.guide import GUIDE_PDF

PATH = "/api/v1/help/user-guide.pdf"


@pytest.mark.asyncio
@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer demo"}])
async def test_guide_requires_login(client: AsyncClient, headers: dict):
    response = await client.get(PATH, headers=headers)
    assert response.status_code in (401, 403)
    assert not response.content.startswith(b"%PDF-")


@pytest.mark.asyncio
async def test_guide_download(client: AsyncClient, auth_headers: dict):
    response = await client.get(PATH, headers=auth_headers)
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/pdf"
    assert response.headers["cache-control"] == "private, no-store"
    disposition = unquote(response.headers["content-disposition"])
    assert disposition.startswith("attachment;")
    assert "财务人员使用指南.pdf" in disposition
    assert response.content.startswith(b"%PDF-")
    assert response.content == GUIDE_PDF.read_bytes()
