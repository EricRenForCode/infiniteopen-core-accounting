import type { OriginalDocument, UpdateDocumentRequest } from '@/features/documents/useOriginalDocuments'
import { DemoError, type DemoRequest, type DemoState } from '../contract'
import { cents } from './balances'
import { ensure, find, matches, openPeriod, page } from './common'
import { recognition, sampleFile } from './samples'
import { requirePermission } from './users'
import { attach, createVoucher } from './vouchers'

interface Draft {
  period_id: string
  voucher_date: string
  issue_date: string | null
  confirm_date_change: boolean
}

function draft(state: DemoState, doc: OriginalDocument, input: Draft) {
  const suggestions = doc.recognized_fields?.suggested_entries
  ensure(suggestions && suggestions.length >= 2, '请先运行识别并校对建议分录')
  const entries = suggestions.map((row, index) => {
    const account = state.accounts.find(a => a.code === row.account_code)
    ensure(account, '建议分录中的科目不存在，请先校对')
    return {
      row_number: index + 1, account_id: account.id, summary: row.summary || doc.summary || '',
      debit_amount: row.debit_amount || '0', credit_amount: row.credit_amount || '0',
    }
  })
  const voucher = createVoucher(state, {
    period_id: input.period_id, date: input.voucher_date, issue_date: input.issue_date,
    confirm_date_change: input.confirm_date_change, original_document_id: doc.id, attachments: 1, entries,
  })
  return { voucher_id: voucher.id, voucher_no: voucher.voucher_no, message: '已生成凭证草稿' }
}

function update(doc: OriginalDocument, input: UpdateDocumentRequest) {
  for (const amount of [input.amount, input.total_amount, input.tax_amount]) {
    if (amount != null) ensure(cents(amount) >= 0, '请输入非负金额')
  }
  const allowed = ['document_type', 'issue_date', 'amount', 'total_amount', 'tax_amount', 'summary',
    'invoice_no', 'counterparty_name', 'recognized_fields']
  const fields = Object.fromEntries(Object.entries(input).filter(([key]) => allowed.includes(key)))
  return Object.assign(doc, fields, { status: 'needs_review', updated_at: new Date().toISOString() })
}

export function documents(state: DemoState, { method, path, body, params }: DemoRequest) {
  if (path === '/original-documents' && method === 'GET') {
    return page(state.documents.filter(doc =>
      (!params.voucher_id || doc.voucher_id === params.voucher_id) &&
      (!params.document_type || doc.document_type === params.document_type) &&
      (!params.status || doc.status === params.status) &&
      matches(params.keyword, doc.file_name, doc.summary, doc.invoice_no, doc.counterparty_name)
    ), params)
  }
  if (path === '/original-documents/upload') throw new DemoError('请使用内置示例票据，演示模式不接收上传', 403)
  const match = /^\/original-documents\/([^/]+)(?:\/(file|recognize|create-voucher-draft|link-voucher))?$/.exec(path)
  if (!match) return
  const [, id, action] = match
  const doc = find(state.documents, id, '原始票据')
  if (method === 'GET' && !action) return doc
  if (method === 'GET' && action === 'file') return sampleFile(id)
  requirePermission(state, 'voucher:create')
  ensure(!doc.voucher_id && doc.status !== 'archived', '票据已关联或已归档', 409)
  if (method === 'DELETE' && !action) {
    state.documents = state.documents.filter(d => d !== doc)
    return { message: '已删除示例票据' }
  }
  if (method === 'PUT' && !action) return update(doc, body as UpdateDocumentRequest)
  if (method !== 'POST') return
  if (action === 'recognize') {
    return Object.assign(doc, recognition(id), { status: 'recognized', updated_at: new Date().toISOString() })
  }
  if (action === 'create-voucher-draft') return draft(state, doc, body as Draft)
  if (action === 'link-voucher') {
    const voucher = find(state.vouchers, (body as { voucher_id: string }).voucher_id, '凭证')
    openPeriod(state, voucher.period_id)
    attach(doc, voucher)
    return doc
  }
}
