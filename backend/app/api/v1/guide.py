"""Finance guide downloads require a signed-in account."""

from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse

from app.core.security import get_current_user

router = APIRouter(dependencies=[Depends(get_current_user)])
GUIDE_PDF = Path(__file__).resolve().parents[2] / "resources" / "user-guide.pdf"


@router.get("/user-guide.pdf", response_class=FileResponse)
async def download_guide() -> FileResponse:
    if not GUIDE_PDF.is_file():
        raise HTTPException(status_code=404, detail="使用指南暂不可用")
    return FileResponse(
        GUIDE_PDF,
        media_type="application/pdf",
        filename="Core-Accounting-财务人员使用指南.pdf",
        headers={"Cache-Control": "private, no-store"},
    )
