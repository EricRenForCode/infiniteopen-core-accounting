"""Write one spreadsheet row per entry without loading the entire ledger into memory."""

from datetime import date
from decimal import Decimal
from io import BytesIO

from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE, WriteOnlyCell
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import contains_eager, joinedload, selectinload
from starlette.concurrency import run_in_threadpool

from app.models.auxiliary import EntryAuxiliary
from app.models.voucher import Voucher, VoucherEntry

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
_STATUS = {
    "draft": "草稿", "submitted": "待审核", "rejected": "已退回",
    "audited": "已审核", "posted": "已记账", "reversed": "已冲销",
}
_HEADERS = (
    "凭证号", "日期", "状态", "科目编码", "科目名称", "摘要", "借方金额", "贷方金额",
    "行号", "辅助核算", "数量", "单价", "附单据数", "制单人", "审核人", "冲销原凭证号",
)
_WIDTHS = (24, 15, 12, 22, 25, 38, 24, 24, 8, 35, 23, 23, 13, 18, 18, 24)


def _cell(sheet, value, column):
    cell = WriteOnlyCell(sheet)
    if isinstance(value, Decimal):
        # Excel keeps 15 significant digits. Preserve longer values exactly as text.
        if len(value.normalize().as_tuple().digits) > 15:
            value = format(value, "f")
        else:
            cell.number_format = "#,##0.00" if column in (7, 8) else "#,##0.0000"
    if isinstance(value, str):
        # Explicit text also keeps leading zeroes and literal strings such as #REF!.
        cell.value = ILLEGAL_CHARACTERS_RE.sub(" ", value)
        cell.data_type = "s"
        cell.alignment = Alignment(vertical="center", wrap_text=True)
    else:
        cell.value = value
        if isinstance(value, date):
            cell.number_format = "yyyy-mm-dd"
    return cell


def _sheet(book):
    sheet = book.create_sheet("凭证导出")
    sheet.freeze_panes = "B2"
    header = []
    for column, (title, width) in enumerate(zip(_HEADERS, _WIDTHS, strict=True), 1):
        sheet.column_dimensions[get_column_letter(column)].width = width
        cell = WriteOnlyCell(sheet, value=title)
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="214B60")
        cell.alignment = Alignment(horizontal="center")
        header.append(cell)
    sheet.append(header)
    return sheet


def _row(entry: VoucherEntry):
    voucher = entry.voucher
    auxiliary = []
    for ref in sorted(entry.auxiliaries, key=lambda a: a.aux_type):
        item = ref.department or ref.individual or ref.counterparty or ref.project
        if item:
            auxiliary.append(f"{ref.aux_type}　{item.code or ''} {item.name}")
    return (
        voucher.voucher_no, voucher.date, _STATUS.get(voucher.status, voucher.status),
        entry.account.code, entry.account.name, entry.summary, entry.debit_amount, entry.credit_amount,
        entry.row_number, "\n".join(auxiliary), entry.quantity, entry.price, voucher.attachments,
        voucher.creator.display_name, voucher.auditor.display_name if voucher.auditor else None,
        voucher.reversed_voucher.voucher_no if voucher.reversed_voucher else None,
    )


async def export_entries(db: AsyncSession, query) -> bytes:
    parent = contains_eager(VoucherEntry.voucher)
    refs = selectinload(VoucherEntry.auxiliaries)
    query = query.order_by(VoucherEntry.row_number, VoucherEntry.id).options(
        parent.joinedload(Voucher.creator), parent.joinedload(Voucher.auditor),
        parent.joinedload(Voucher.reversed_voucher),
        joinedload(VoucherEntry.account),
        refs.joinedload(EntryAuxiliary.department), refs.joinedload(EntryAuxiliary.individual),
        refs.joinedload(EntryAuxiliary.counterparty), refs.joinedload(EntryAuxiliary.project),
    ).execution_options(yield_per=500)

    book = Workbook(write_only=True)
    sheet = _sheet(book)
    count = 1

    def append(rows):
        nonlocal sheet, count
        for row in rows:
            if count == 1_048_576:  # Excel's limit includes the header.
                sheet = _sheet(book)
                count = 1
            sheet.append([_cell(sheet, value, col) for col, value in enumerate(row, 1)])
            count += 1

    stream = await db.stream_scalars(query)
    try:
        async for entries in stream.partitions():
            await run_in_threadpool(append, [_row(entry) for entry in entries])
    finally:
        await stream.close()
    output = BytesIO()
    await run_in_threadpool(book.save, output)
    return output.getvalue()
