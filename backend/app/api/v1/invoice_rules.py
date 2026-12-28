"""Company-approved mappings. Disable and replace rules to retain their history."""
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from app.api.v1.invoice_batches import Actor, Database
from app.core.security import get_user_permissions
from app.models.audit import AuditLog
from app.models.invoice_rule import InvoiceRule
from app.models.voucher import VoucherTemplate
from app.services.invoice_rules import clean, digest, sources_for

router = APIRouter()


class RuleCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    seller_tax_id: str = Field(pattern=r"^[a-zA-Z0-9]{15,20}$")
    keyword: str = Field(min_length=1, max_length=100)
    template_id: UUID
    amount_sources: list[Literal["amount", "tax_amount", "total_amount"]] | None = Field(None, max_length=3)


def view(rule):
    return {"id": str(rule.id), "keyword": rule.keyword, "seller_tax_id": rule.seller_tax_id,
            "template_id": str(rule.template_id), "version": rule.version, "enabled": rule.enabled,
            "amount_sources": rule.amount_sources}


def authorize(user):
    if "account:manage" not in get_user_permissions(user):
        raise HTTPException(403, "维护企业制单规则需要科目管理权限")


@router.get("/rules")
async def rules(db: Database, user: Actor):
    rows = await db.scalars(select(InvoiceRule).where(InvoiceRule.enabled.is_(True))
                            .order_by(InvoiceRule.created_at.desc()))
    return [view(r) for r in rows]


@router.post("/rules", status_code=201)
async def create_rule(body: RuleCreate, db: Database, user: Actor):
    authorize(user)
    template = await db.scalar(select(VoucherTemplate).where(
        VoucherTemplate.id == body.template_id, VoucherTemplate.is_enabled.is_(True)
    ).with_for_update(read=True))
    if not template:
        raise HTTPException(409, "凭证模板不存在或未启用")
    if not clean(body.keyword):
        raise HTTPException(422, "项目关键词不能为空")
    try:
        sources = sources_for(template, body.amount_sources)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    rule = InvoiceRule(
        seller_tax_id=body.seller_tax_id.upper(), keyword=body.keyword,
        template_id=body.template_id, template_digest=digest(template.entries),
        amount_sources=sources, creator_id=user.id,
    )
    db.add(rule)
    await db.flush()
    db.add(AuditLog(user_id=user.id, action="CREATE_INVOICE_RULE", resource_type="invoice_rules",
                    resource_id=rule.id, new_values=view(rule)))
    result = view(rule)
    await db.commit()
    return result


@router.delete("/rules/{rule_id}")
async def disable_rule(rule_id: UUID, db: Database, user: Actor):
    authorize(user)
    rule = await db.get(InvoiceRule, rule_id, with_for_update=True)
    if not rule:
        raise HTTPException(404, "规则不存在")
    if rule.enabled:
        previous = view(rule)
        rule.enabled = False
        rule.version += 1
        db.add(AuditLog(user_id=user.id, action="DISABLE_INVOICE_RULE", resource_type="invoice_rules",
                        resource_id=rule.id, old_values=previous, new_values=view(rule)))
    result = view(rule)
    await db.commit()
    return result
