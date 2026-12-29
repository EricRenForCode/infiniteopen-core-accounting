"""Clients for workflow tests that approve or post the preview they just read."""

from httpx import AsyncClient, Response


async def review_headers(client: AsyncClient, voucher_url: str, headers: dict) -> dict:
    preview = await client.get(voucher_url, headers=headers)
    assert preview.status_code == 200, preview.text
    return {**headers, "If-Match": f'"{preview.json()["review_version"]}"'}


async def voucher_action(client: AsyncClient, url: str, *, headers: dict) -> Response:
    voucher_url, action = url.rsplit("/", 1)
    if action in {"audit", "post"}:
        headers = await review_headers(client, voucher_url, headers)
    return await client.post(url, headers=headers)
