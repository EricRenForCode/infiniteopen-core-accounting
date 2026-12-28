"""Owner-scoped, versioned corrections to an analyzed batch."""

from decimal import Decimal
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field, StrictBool, ValidationError
from sqlalchemy import select

from app.ai.invoice_ocr import FIELD_KEYS, LABELS, normalize_field
from app.api.v1.invoice_batches import Actor, Database, commit_batch_response, owned_batch
from app.models.audit import AuditLog
from app.models.invoice_batch import InvoiceBatchItem
from app.models.original_document import OriginalDocument
from app.schemas.voucher import AuxiliaryRef
from app.services.invoice_matches import find_matches, match_signature
from app.services.invoice_review import CHECKABLE, MANUAL_OCR_CODES, refresh_batch, save_document, unchanged
from app.services.voucher_numbering import lock_period_for_write

router = APIRouter()


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Choices(Input):
    debit_code: str | None = Field(None, min_length=1, max_length=50)
    credit_code: str | None = Field(None, min_length=1, max_length=50)
    template_id: UUID | None = None
    auxiliaries: list[AuxiliaryRef] | None = Field(None, max_length=4)


class CorrectionLine(Input):
    account_code: str = Field(min_length=1, max_length=50)
    summary: str = Field(min_length=1, max_length=200)
    debit_amount: Decimal = Field(ge=0, max_digits=18, decimal_places=2)
    credit_amount: Decimal = Field(ge=0, max_digits=18, decimal_places=2)
    quantity: Decimal | None = Field(None, ge=0, max_digits=18, decimal_places=4)
    price: Decimal | None = Field(None, ge=0, max_digits=18, decimal_places=4)
    auxiliaries: list[AuxiliaryRef] = Field(default_factory=list, max_length=4)


class Revision(Input):
    version: int = Field(ge=1)


class Review(Revision):
    action: Literal["edit", "exclude", "defer", "restore"]
    fields: dict = Field(default_factory=dict, max_length=24)
    entries: list[CorrectionLine] | None = Field(None, max_length=100)
    reason: str | None = Field(None, max_length=500)
    confirm_duplicate: StrictBool = False
    confirm_entries: StrictBool = False


class Selection(Revision):
    id: UUID


class Apply(Choices):
    items: list[Selection] = Field(min_length=1, max_length=50)


def _audit(db, batch, item, previous, action):
    db.add(AuditLog(
        user_id=batch.owner_id, resource_type="invoice_batch_items", resource_id=item.id,
        action=f"INVOICE_{action.upper()}", old_values=previous,
        new_values={"decision": item.decision, "fields": item.fields, "version": item.version},
    ))


def _snapshot(item):
    return {"decision": item.decision, "fields": item.fields, "version": item.version}


async def _locked(db, batch_id, user_id, wanted: list[Selection]):
    batch = await owned_batch(db, batch_id, user_id, lock=True)
    if batch.status not in {"review", "completed"}:
        raise HTTPException(409, "批次尚未检查完成、正在生成或已取消")
    versions = {row.id: row.version for row in wanted}
    items = list(await db.scalars(select(InvoiceBatchItem).where(
        InvoiceBatchItem.batch_id == batch.id, InvoiceBatchItem.id.in_(versions),
    ).order_by(InvoiceBatchItem.id).with_for_update()))
    if len(items) != len(wanted) or any(
        i.version != versions[i.id] or i.voucher_id or i.status in {"generating", "generated"}
        or i.decision.get("upload_excluded") for i in items
    ):
        raise HTTPException(409, "票据已变化或无法编辑，请刷新后重试")
    return batch, items


def _edit(item: InvoiceBatchItem, body: Review) -> None:
    fields = dict(item.fields)
    decision = dict(item.decision)
    incoming = dict(body.fields)
    reviewed = set(decision.get("reviewed_fields", []))
    for key in FIELD_KEYS:
        if key not in incoming:
            continue
        raw = incoming.pop(key)
        if raw is None or raw == "":
            fields.pop(key, None)
            reviewed.discard(key)
            continue
        value = normalize_field(key, raw)
        if value is None:
            raise HTTPException(422, f"{LABELS[key]}格式无效")
        fields[key] = value
        reviewed.add(key)
    decision["reviewed_fields"] = sorted(reviewed)
    if fields.get("issue_date") != item.fields.get("issue_date"):
        fields["voucher_date"] = fields.get("issue_date")
        fields["confirm_date_change"] = False
    voucher_date = incoming.pop("voucher_date", None)
    if voucher_date:
        value = normalize_field("issue_date", voucher_date)
        if not value:
            raise HTTPException(422, "凭证日期格式无效")
        if fields.get("voucher_date") != value:
            fields["confirm_date_change"] = False
        fields["voucher_date"] = value
    if "confirm_date_change" in incoming:
        confirm = incoming.pop("confirm_date_change")
        if type(confirm) is not bool:
            raise HTTPException(422, "请明确核对日期变更")
        fields["confirm_date_change"] = confirm
    try:
        choices = Choices.model_validate(incoming).model_dump(mode="json", exclude_unset=True)
    except ValidationError as exc:
        raise HTTPException(422, "科目、模板或辅助核算格式错误") from exc
    if choices.get("debit_code") and choices.get("template_id"):
        raise HTTPException(422, "请在借方科目和凭证模板中选择一项")
    if choices.get("template_id"):
        decision.pop("debit_code", None)
    if choices.get("debit_code"):
        decision.pop("template_id", None)
    if choices:
        decision.pop("manual_entries", None)
    decision.update(choices)
    if body.entries is not None:
        if body.entries:
            decision["manual_entries"] = [line.model_dump(mode="json", exclude_none=True) for line in body.entries]
        else:
            decision.pop("manual_entries", None)
    changed = any(fields.get(key) != item.fields.get(key) for key in FIELD_KEYS)
    if changed:
        decision.pop("duplicate_matches", None)
        item.evidence = {**item.evidence, "recommendation": {}}
        # The editor sends back existing entries and choices even when only the
        # source changed. Matching gross totals cannot prove a tax split remains
        # correct. Show the revised proposal before accepting a new decision.
        previous = ("manual_entries", "debit_code", "credit_code", "template_id", "auxiliaries")
        if any(item.decision.get(key) for key in previous) or (item.entries and body.entries):
            decision["entries_stale"] = True
    if body.confirm_entries:
        if changed or not item.decision.get("entries_stale"):
            raise HTTPException(409, "请先保存票面修改，再核对更新后的分录")
        decision.pop("entries_stale")
    item.fields, item.decision = fields, decision


async def _confirm_matches(db, batch, item, doc, reason):
    if not reason:
        raise HTTPException(422, "请说明核实重复项的依据")
    peers = list(await db.scalars(select(InvoiceBatchItem).where(InvoiceBatchItem.batch_id == batch.id)))
    matches = (await find_matches(db, [doc], peers)).get(doc.id, [])
    if not matches or match_signature(matches) != item.evidence.get("match_signature"):
        raise HTTPException(409, "重复记录已变化，请先保存并重新核对")
    if any(m["blocked"] for m in matches):
        raise HTTPException(409, "请先排除重复副本，已关联凭证的拆分需从单票入口核实")
    item.decision = {**item.decision, "duplicate_matches": match_signature(matches), "reason": reason}


@router.patch("/{batch_id}/items/{item_id}")
async def review_one(batch_id: UUID, item_id: UUID, body: Review, db: Database, user: Actor):
    batch, [item] = await _locked(db, batch_id, user.id, [Selection(id=item_id, version=body.version)])
    previous = _snapshot(item)
    if body.action in {"defer", "exclude"}:
        if item.status in {"deferred", "excluded"}:
            raise HTTPException(409, "请先恢复该票据")
        if not body.reason:
            raise HTTPException(422, "请填写暂缓或排除原因")
        item.decision = {**item.decision, "reason": body.reason, "previous_status": item.status}
        item.status = "deferred" if body.action == "defer" else "excluded"
    elif body.action == "restore":
        if item.status not in {"excluded", "deferred"} or not item.document_id:
            raise HTTPException(409, "仅可恢复已暂缓或排除且原件仍存在的票据")
        decision = dict(item.decision)
        item.status = "failed" if decision.pop("previous_status", None) == "failed" else "recognized"
        decision.pop("reason", None)
        item.decision = decision
    else:
        if item.status not in CHECKABLE | {"failed"}:
            raise HTTPException(409, "请先恢复该票据")
        if item.status == "failed" and not (
            item.evidence.get("pages") == 1 and any(i["code"] in MANUAL_OCR_CODES for i in item.issues)
        ):
            raise HTTPException(409, "识别失败，请先重试或暂缓")
        await lock_period_for_write(db, batch.period_id)
        doc = await db.scalar(select(OriginalDocument).where(
            OriginalDocument.id == item.document_id,
        ).with_for_update())
        if not unchanged(doc, item):
            raise HTTPException(409, "原件已变更，请核对原件")
        _edit(item, body)
        await save_document(db, doc, item)
        if body.confirm_duplicate:
            await _confirm_matches(db, batch, item, doc, body.reason)
        item.status, item.error = "recognized", None
    item.version += 1
    batch.version += 1
    _audit(db, batch, item, previous, body.action)
    await refresh_batch(db, batch)
    return await commit_batch_response(db, batch)


@router.post("/{batch_id}/apply")
async def apply_choices(batch_id: UUID, body: Apply, db: Database, user: Actor):
    choices = body.model_dump(mode="json", exclude={"items"}, exclude_none=True)
    if not choices or (body.debit_code and body.template_id):
        raise HTTPException(422, "请核对要应用的科目、模板或辅助核算")
    batch, selected = await _locked(db, batch_id, user.id, body.items)
    for item in selected:
        if item.status not in CHECKABLE:
            raise HTTPException(409, "所选票据包含已暂缓、已排除或失败项")
        if (item.decision.get("manual_entries")
            or any(key in item.decision and item.decision[key] != value for key, value in choices.items())
            or (body.template_id and item.decision.get("debit_code"))
            or (body.debit_code and item.decision.get("template_id"))):
            raise HTTPException(409, "所选票据包含人工指定的分录或不同的核算选择，请单独核对")
        previous = _snapshot(item)
        item.decision = {**item.decision, **choices}
        item.version += 1
        _audit(db, batch, item, previous, "apply")
    batch.version += 1
    await refresh_batch(db, batch)
    return await commit_batch_response(db, batch)
