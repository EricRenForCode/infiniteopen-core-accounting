import type { OriginalDocument } from '@/features/documents/useOriginalDocuments'
import { auxiliaryEntity, type AuxiliaryInput } from '@/features/vouchers/auxiliary'
import { hasReviewDocuments, reviewIssues } from '@/features/vouchers/reviewReadiness'
import type { Voucher, VoucherEntry } from '@/features/vouchers/useVouchers'
import type { CreateVoucherRequest } from '@/types/voucher'
import type { DemoRequest, DemoState } from '../contract'
import { cents, money } from './balances'
import { checkDate, ensure, find, label, matches, openPeriod, page } from './common'
import { entry } from './entries'
import { demoUser, requirePermission } from './users'

const auxFields = { 部门: 'department', 个人: 'individual', 单位: 'counterparty', 项目: 'project' } as const

function auxiliary(state: DemoState, input: AuxiliaryInput, entryId: string) {
  const kind = input.aux_type
  ensure(Object.hasOwn(auxFields, kind), '没有该辅助核算类型')
  const key = auxFields[kind]
  const id = input[`${key}_id`]
  const entity = state.auxiliaries[kind].find(e => e.id === id && e.is_enabled)
  ensure(entity, kind + '档案无效或已停用')
  return { id: entryId + '-' + key, aux_type: kind, [key]: { id: entity.id, name: entity.name } }
}

function makeEntries(state: DemoState, inputs: CreateVoucherRequest['entries'], id: string): VoucherEntry[] {
  ensure(Array.isArray(inputs) && inputs.length >= 2, '凭证至少需要两条分录')
  return inputs.map((input, index) => {
    const account = find(state.accounts, input.account_id, '会计科目')
    const debit = cents(input.debit_amount)
    const credit = cents(input.credit_amount)
    ensure(debit >= 0 && credit >= 0 && (debit > 0) !== (credit > 0), '请仅在借方或贷方填写正数金额')
    const row = entry(account, debit - credit, label(input.summary, '摘要', 200), index + 1, id)
    row.auxiliaries = (input.auxiliaries ?? []).map(a => auxiliary(state, a, row.id))
    ensure(new Set(row.auxiliaries.map(a => a.aux_type)).size === row.auxiliaries.length, '辅助核算类型重复')
    if (input.quantity != null) {
      ensure(Number.isFinite(Number(input.quantity)) && Number(input.quantity) > 0, '请输入正数数量')
      row.quantity = String(input.quantity)
    }
    if (input.price != null) {
      ensure(Number.isFinite(Number(input.price)) && Number(input.price) >= 0, '单价不能为负数')
      row.price = String(input.price)
    }
    return row
  })
}

function checkVoucher(state: DemoState, voucher: Voucher) {
  checkDate(voucher.date, voucher.period_id)
  const issues = reviewIssues(voucher)
  ensure(!issues.length, issues.join('，'))
  let debit = 0
  for (const line of voucher.entries) {
    const account = find(state.accounts, line.account_id, '会计科目')
    ensure(account.is_enabled && !state.accounts.some(a => a.parent_id === account.id),
      '科目 ' + account.code + ' 已停用或为非末级科目')
    ensure(!account.is_quantity || Number(line.quantity) > 0, '数量核算科目必须填写正数数量')
    for (const aux of line.auxiliaries) {
      ensure(state.auxiliaries[aux.aux_type].some(a => a.id === auxiliaryEntity(aux)?.id && a.is_enabled),
        aux.aux_type + '档案无效或已停用')
    }
    debit += cents(line.debit_amount)
  }
  // Bound cumulative totals to the exact integer range of this in-browser ledger.
  money(debit)
}

export function nextNumber(state: DemoState, periodId: string, prefix = '记') {
  const key = prefix + '-' + periodId + '-'
  const previous = state.vouchers.filter(v => v.voucher_no.startsWith(key))
    .reduce((n, v) => Math.max(n, Number(v.voucher_no.slice(key.length))), 0)
  return key + String(previous + 1).padStart(3, '0')
}

export function attach(doc: OriginalDocument, voucher: Voucher) {
  ensure(!doc.voucher_id && doc.status !== 'archived', '该票据已关联或已归档', 409)
  doc.voucher_id = voucher.id
  doc.voucher_no = voucher.voucher_no
  doc.status = 'voucher_created'
  doc.updated_at = new Date().toISOString()
  voucher.linked_document_ids = [...(voucher.linked_document_ids ?? []), doc.id]
}

export function createVoucher(state: DemoState, input: CreateVoucherRequest, original?: Voucher) {
  requirePermission(state, 'voucher:create')
  const period = openPeriod(state, input.period_id)
  const actor = demoUser(state)
  const id = crypto.randomUUID()
  const now = new Date().toISOString()
  const voucher: Voucher = {
    id, period_id: period.id, date: input.date, voucher_no: nextNumber(state, period.id),
    status: input.submit_for_review ? 'submitted' : 'draft',
    source: original ? 'reversal' : input.original_document_id ? 'document' : 'manual',
    attachments: input.attachments ?? 0, rejections: [], creator_id: actor.id,
    creator_name: actor.display_name, created_at: now, updated_at: now,
    reversed_voucher_id: original?.id, auditor_id: null, auditor_name: null, posted_at: null,
    entries: original ? original.entries.map((line, i) => ({
      ...line, id: id + '-' + (i + 1), summary: ('冲销 ' + line.summary).slice(0, 200),
      credit_amount: line.debit_amount, debit_amount: line.credit_amount,
    })) : makeEntries(state, input.entries, id),
  }
  checkVoucher(state, voucher)
  if (input.original_document_id) {
    const doc = find(state.documents, input.original_document_id, '原始票据')
    ensure((input.issue_date ?? null) === (doc.issue_date ?? null), '票据日期已变更，请重新核对', 409)
    ensure(doc.issue_date === input.date || input.confirm_date_change, '凭证日期与票据不同，请核对确认', 409)
    attach(doc, voucher)
  }
  state.vouchers.push(voucher)
  return voucher
}

function updateDraft(state: DemoState, voucher: Voucher, input: Partial<CreateVoucherRequest>) {
  ensure(!voucher.reversed_voucher_id || !input.entries, '全额冲销分录不可修改', 409)
  const next: Voucher = {
    ...voucher, status: input.submit_for_review ? 'submitted' : 'draft', updated_at: new Date().toISOString(),
    date: input.date ?? voucher.date, attachments: input.attachments ?? voucher.attachments,
    entries: input.entries ? makeEntries(state, input.entries, voucher.id) : voucher.entries,
  }
  checkVoucher(state, next)
  return Object.assign(voucher, next)
}

function post(state: DemoState, voucher: Voucher) {
  requirePermission(state, 'voucher:post')
  ensure(voucher.status === 'audited' && voucher.auditor_id && voucher.auditor_id !== voucher.creator_id,
    '只能记账已经他人审核的凭证', 409)
  checkVoucher(state, voucher)
  ensure(hasReviewDocuments(voucher, state.documents.filter(d => d.voucher_id === voucher.id)),
    '请核对关联原始凭证', 409)
  let total = 0
  for (const v of state.vouchers) {
    if (v === voucher || v.posted_at) {
      for (const line of v.entries) total += cents(line.debit_amount)
    }
  }
  for (const n of Object.values(state.opening)) total += Math.abs(n)
  money(total)
  if (voucher.reversed_voucher_id) {
    const original = find(state.vouchers, voucher.reversed_voucher_id, '原凭证')
    ensure(original.period_id === voucher.period_id && original.status === 'posted' &&
      original.entries.length === voucher.entries.length && original.entries.every((e, i) => {
        const reversed = voucher.entries[i]
        return e.account_id === reversed.account_id && e.credit_amount === reversed.debit_amount &&
          e.debit_amount === reversed.credit_amount
      }), '冲销分录与原凭证不一致', 409)
    original.status = 'reversed'
    original.updated_at = new Date().toISOString()
  }
  voucher.posted_at = new Date().toISOString()
  voucher.status = 'posted'
}

function transition(state: DemoState, voucher: Voucher, action: string, body: unknown) {
  const actor = demoUser(state)
  const now = new Date().toISOString()
  if (action === 'audit' || action === 'reject') {
    requirePermission(state, 'voucher:audit')
    ensure(voucher.status === 'submitted', '只能审核或驳回待审核凭证', 409)
    ensure(voucher.creator_id !== actor.id, '制单人不可审核或退回自己的凭证', 403)
    if (action === 'reject') {
      const reason = label((body as { reason?: string })?.reason, '驳回原因', 500)
      voucher.rejections.unshift({
        id: crypto.randomUUID(), reviewer_id: actor.id, reviewer_name: actor.display_name,
        reason, rejected_at: now,
      })
      voucher.status = 'rejected'
    } else {
      checkVoucher(state, voucher)
      ensure(hasReviewDocuments(voucher, state.documents.filter(d => d.voucher_id === voucher.id)),
        '请核对关联原始凭证', 409)
      voucher.status = 'audited'
      voucher.auditor_id = actor.id
      voucher.auditor_name = actor.display_name
    }
  } else if (action === 'unaudit') {
    requirePermission(state, 'voucher:unaudit')
    ensure(voucher.status === 'audited', '只能反审核尚未记账的已审核凭证', 409)
    voucher.status = 'draft'
    voucher.auditor_id = null
    voucher.auditor_name = null
  } else if (action === 'post') post(state, voucher)
  else if (action === 'reverse') {
    requirePermission(state, 'voucher:reverse')
    ensure(voucher.status === 'posted', '只能冲销已记账凭证', 409)
    ensure(!state.vouchers.some(v => v.reversed_voucher_id === voucher.id), '该凭证已有冲销凭证', 409)
    return createVoucher(state, { period_id: voucher.period_id, date: voucher.date, entries: [] }, voucher)
  } else return undefined
  voucher.updated_at = now
  return voucher
}

export function vouchers(state: DemoState, { path, method, params, body }: DemoRequest) {
  if (path === '/vouchers' && method === 'GET') {
    const rows = state.vouchers.filter(v => (!params.period_id || v.period_id === params.period_id)
      && (!params.status || params.status === v.status)
      && (!params.date_from || v.date >= params.date_from)
      && (!params.date_to || v.date <= params.date_to)
      && matches(params.keyword, v.voucher_no, ...v.entries.map(e => e.summary)))
    const key = params.sort === 'voucher_no' ? 'voucher_no' : 'date'
    const direction = params.order === 'asc' ? 1 : -1
    rows.sort((a, b) => direction * (a[key].localeCompare(b[key]) || a.voucher_no.localeCompare(b.voucher_no)))
    return page(rows, params)
  }
  if (path === '/vouchers' && method === 'POST') return createVoucher(state, body as CreateVoucherRequest)
  const route = /^\/vouchers\/([^/]+)(?:\/(submit|audit|reject|unaudit|post|reverse))?$/.exec(path)
  if (!route) return
  const [, id, action] = route
  const v = find(state.vouchers, id, '凭证')
  if (method === 'GET' && !action) return v
  openPeriod(state, v.period_id)
  if ((method === 'PUT' || method === 'DELETE') && !action || method === 'POST' && action === 'submit') {
    ensure(v.creator_id === demoUser(state).id, '请切换至原制单人', 403)
    ensure(['draft', 'rejected'].includes(v.status), '只能操作草稿或已退回的凭证', 409)
    if (method !== 'DELETE') {
      requirePermission(state, 'voucher:create')
      return updateDraft(state, v, action ? { submit_for_review: true } : body as Partial<CreateVoucherRequest>)
    }
    requirePermission(state, 'voucher:delete:draft')
    state.vouchers = state.vouchers.filter(row => row !== v)
    for (const doc of state.documents.filter(d => d.voucher_id === id)) {
      doc.voucher_id = null
      doc.voucher_no = null
      doc.status = 'needs_review'
    }
    return { message: '凭证已删除' }
  }
  if (method === 'POST' && action) return transition(state, v, action, body)
}
