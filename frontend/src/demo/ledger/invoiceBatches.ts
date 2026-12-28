import type { Apply, Batch, BatchItem, Choices, Patch, Preview } from '@/features/invoiceBatches/batch'
import type { DemoRequest, DemoState } from '../contract'
import { cents, money } from './balances'
import { ensure, find, openPeriod } from './common'
import { batchSample, sampleFile } from './samples'
import { demoUser, requirePermission } from './users'
import { createVoucher } from './vouchers'

function classify(state: DemoState, item: BatchItem, choices: Choices) {
  const index = Number(item.client_file_id)
  const total = item.fields.total_amount
  item.status = 'review'
  if (!total) {
    item.issues = [{ code: 'OCR_FIELD', message: '样票模糊，无法确认金额，请暂缓' }]
    return
  }
  if (index >= 46) {
    const match = state.documents.find((d) => d.id === 'sample-' + (index % 2))
    item.issues = [
      {
        code: 'DUPLICATE',
        message: '疑似与历史样票重复，请核对后排除',
        blocked: true,
        matches: match
          ? [{ document_id: match.id, file_name: match.file_name, reason: '销售方、日期及金额相同' }]
          : [],
      },
    ]
    return
  }
  item.decision = { ...item.decision, ...choices }
  const template = state.templates.find((t) => t.id === item.decision.template_id && t.is_enabled)
  const debitId = template?.entries.find((e) => e.dc_side === 'debit')?.account_id
  const debit =
    item.decision.debit_code || state.accounts.find((a) => a.id === debitId)?.code || (index < 42 ? '6602' : '')
  if (!debit) {
    item.issues = [{ code: 'RULE_MISSING', message: '会议用品费用科目待核对' }]
    return
  }
  const summary = item.fields.summary!
  item.entries = [
    {
      summary,
      account_code: debit,
      debit_amount: total,
      credit_amount: '0.00',
      auxiliaries: item.decision.auxiliaries,
    },
    { summary, account_code: item.decision.credit_code || '1002', debit_amount: '0.00', credit_amount: total },
  ]
  item.issues = []
  item.evidence.basis = '演示规则 · 公司银行支付办公费用'
  item.status = 'ready'
}

function start(state: DemoState): Batch {
  const actor = demoUser(state)
  const now = new Date().toISOString()
  const items = Array.from({ length: 50 }, (_, i) => {
    const id = 'batch-demo-' + i
    const sample = batchSample(i)
    const fields = {
      summary: sample.title,
      issue_date: sample.date,
      counterparty_name: sample.vendor,
      invoice_no: 'BATCH-' + i,
      voucher_date: sample.date,
      ...(i < 49 && { amount: sample.amount, tax_amount: '0.00', total_amount: sample.amount }),
    }
    const file_name = sample.title + '-' + (i + 1) + '.svg'
    state.documents.push({
      ...fields,
      id,
      file_name,
      document_type: 'invoice',
      content_type: 'image/svg+xml',
      file_size: sampleFile(id)!.size,
      status: 'needs_review',
      created_at: now,
      updated_at: now,
      uploader_id: actor.id,
      uploader_name: actor.display_name,
    })
    const item: BatchItem = {
      id,
      client_file_id: String(i),
      file_name,
      document_id: id,
      fields,
      status: 'review',
      version: 1,
      issues: [],
      evidence: {},
      decision: {},
      entries: [],
    }
    classify(state, item, {})
    return item
  })
  return {
    id: 'sample-batch',
    created_at: now,
    period_id: '2026-06',
    status: 'review',
    context: { credit_code: '1002' },
    items,
    version: 1,
  }
}

// Only the fixed exercise is available. Never create an upload slot or accept arbitrary files.
export function invoiceBatches(state: DemoState, { path, method, body, params }: DemoRequest) {
  if (!path.startsWith('/invoice-batches')) return
  requirePermission(state, 'voucher:create')
  const batch = state.extras.batch as Batch | undefined
  const root = '/invoice-batches'
  if (method === 'GET') {
    if (path === root + '/capabilities') return { enabled: true, write_enabled: true, ocr_configured: false }
    if (path === root) return batch && !Number(params.offset) ? [batch] : []
    if (batch && path === root + '/' + batch.id) return batch
    return
  }
  if (path === root && method === 'POST') {
    const request = body as { files: unknown[]; period_id: string }
    ensure(request.files.length === 0 && request.period_id === '2026-06', '仅可使用 6 月内置样票')
    openPeriod(state, request.period_id)
    return batch ?? (state.extras.batch = start(state))
  }
  if (!batch || !path.startsWith(root + '/' + batch.id + '/')) return
  openPeriod(state, batch.period_id)
  const action = path.slice((root + '/' + batch.id + '/').length)
  function editable(id: string, version: number) {
    const row = find(batch!.items, id, '票据')
    ensure(row.version === version && !row.voucher_id, '票据已变更，请刷新核对')
    return row
  }
  if (method === 'PATCH' && action.startsWith('items/')) {
    const input = body as Patch
    const row = editable(action.slice(6), input.version)
    if (input.action === 'exclude' || input.action === 'defer') {
      ensure(input.reason?.trim(), '请填写原因')
      row.status = input.action === 'exclude' ? 'excluded' : 'deferred'
      row.decision.reason = input.reason
    } else {
      delete row.decision.reason
      const { credit_code, debit_code, auxiliaries, template_id } = input.fields ?? {}
      classify(
        state,
        row,
        input.action === 'restore'
          ? {}
          : {
              credit_code: credit_code ?? undefined,
              debit_code: debit_code ?? undefined,
              auxiliaries: auxiliaries ?? undefined,
              template_id: template_id ?? undefined,
            },
      )
    }
    row.version++
    batch.version++
    return batch
  }
  if (method !== 'POST') return
  if (action === 'apply') {
    const { items, ...choices } = body as Apply
    const rows = items.map((i) => editable(i.id, i.version))
    for (const row of rows) {
      ensure(['ready', 'review'].includes(row.status), '请先恢复票据')
      classify(state, row, choices)
      row.version++
    }
    batch.version++
    return batch
  }
  if (action === 'preview') {
    const ids = (body as { item_ids: string[] }).item_ids
    const selected = batch.items.filter((i) => ids.includes(i.id) && i.status === 'ready')
    ensure(selected.length === ids.length && selected.length > 0, '请重新核对制单清单')
    const total = money(selected.reduce((n, i) => n + cents(i.fields.total_amount!), 0))
    const data: Preview = {
      id: crypto.randomUUID(),
      expires_at: new Date(Date.now() + 600000).toISOString(),
      total_amount: total,
      total_debit: total,
      total_credit: total,
      items: selected.map((i) => ({
        item_id: i.id,
        file_name: i.file_name,
        voucher_date: i.fields.issue_date!,
        total_amount: i.fields.total_amount!,
        entries: i.entries,
      })),
    }
    state.extras.batchPreview = { version: batch.version, data }
    return data
  }
  if (action === 'confirm') {
    const { confirmation_id } = body as { confirmation_id: string }
    const snapshot = state.extras.batchPreview as { version: number; data: Preview } | undefined
    ensure(
      snapshot &&
        snapshot.data.id === confirmation_id &&
        snapshot.version === batch.version &&
        Date.parse(snapshot.data.expires_at) > Date.now(),
      '演示预览已失效，请重新核对',
    )
    for (const line of snapshot.data.items) {
      const row = find(batch.items, line.item_id, '票据')
      const doc = find(state.documents, row.id, '样票')
      ensure(
        row.status === 'ready' && !doc.voucher_id && doc.total_amount === line.total_amount,
        '票据已变化，请刷新',
      )
      const entries = line.entries.map((e, index) => {
        const account = state.accounts.find((a) => a.code === e.account_code)
        ensure(account, '示例科目不可用')
        return { ...e, account_id: account.id, row_number: index + 1 }
      })
      const voucher = createVoucher(state, {
        date: line.voucher_date,
        issue_date: doc.issue_date,
        period_id: batch.period_id,
        attachments: 1,
        original_document_id: row.id,
        entries,
      })
      row.status = 'generated'
      row.voucher_id = voucher.id
      row.voucher_no = voucher.voucher_no
      row.version++
    }
    batch.version++
    delete state.extras.batchPreview
    return { id: confirmation_id, status: 'completed' }
  }
}
