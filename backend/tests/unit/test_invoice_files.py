"""No client name or unbounded reads enter storage during batch upload."""

import hashlib
from io import BytesIO

import pytest
from fastapi import HTTPException, UploadFile

from app.services.document_duplicates import content_key
from app.services.invoice_files import stage_file


@pytest.mark.parametrize(("name", "data", "status"), [
    ("empty.pdf", b"", 422),
    ("spoof.jpg", b"%PDF-1.1", 422),
    ("x.txt", b"%PDF-1.1", 422),
    ("big.pdf", b"%PDF-" + bytes(32), 413),
])
async def test_reject_invalid_and_clean_partial(tmp_path, name, data, status):
    with pytest.raises(HTTPException) as err:
        async with stage_file(UploadFile(BytesIO(data)), name, tmp_path, 32):
            pytest.fail("Should not publish an invalid upload")
    assert err.value.status_code == status
    assert not list(tmp_path.iterdir())


async def test_stream_digest_and_replay_cleanup(tmp_path):
    class BoundedReader(BytesIO):
        def read(self, size=-1):
            assert 0 < size <= 128 * 1024
            return super().read(size)

    data = b"\x89PNG\r\n\x1a\n" + bytes(300000)
    async with stage_file(UploadFile(BoundedReader(data)), "../actual-name.PNG", tmp_path, len(data)) as file:
        target = file.publish()
    assert "actual-name" not in target.name
    assert target.parent == tmp_path
    assert target.read_bytes() == data
    assert await content_key(target.name) == hashlib.sha256(data).hexdigest()
    async with stage_file(UploadFile(BytesIO(data)), "copy.png", tmp_path, len(data)):
        pass  # Another request committed the same slot first.
    assert list(tmp_path.iterdir()) == [target]
