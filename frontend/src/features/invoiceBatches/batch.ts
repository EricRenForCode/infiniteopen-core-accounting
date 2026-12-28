import type { AuxiliaryInput } from '@/features/vouchers/auxiliary'

export const path = '/invoice-batches'
export const batchRoute = '/original-documents/batches'

export const batchLabels = {
  uploading: '待上传',
  processing: '正在分析',
  review: '分析完成',
  generating: '生成草稿中',
  completed: '处理完成',
  cancelled: '已取消',
}

export const itemLabels = {
  pending: '待上传',
  uploaded: '已接收',
  processing: '识别中',
  recognized: '检查中',
  review: '需核对',
  ready: '待确认',
  deferred: '已暂缓',
  excluded: '已排除',
  generating: '生成中',
  generated: '已生成',
  failed: '失败',
}

export interface Capabilities {
  enabled: boolean
  ocr_configured: boolean
  write_enabled: boolean
}

export interface Entry {
  account_name?: string
  account_code: string
  summary: string
  debit_amount: string
  credit_amount: string
  auxiliaries?: (AuxiliaryInput & { code?: string; name?: string })[]
  quantity?: string | null
  price?: string | null
}

export interface Template {
  id: string
  name: string
  is_enabled: boolean
  entries: { account_id: string; summary: string; dc_side: 'debit' | 'credit' }[]
}

export const labels = {
  invoice_no: '发票号码',
  invoice_code: '发票代码',
  issue_date: '开票日期',
  summary: '项目名称',
  counterparty_name: '销售方',
  seller_tax_id: '销售方税号',
  buyer_name: '购买方',
  buyer_tax_id: '购买方税号',
  amount: '不含税金额',
  tax_amount: '税额',
  total_amount: '价税合计',
}
export const fieldNames = Object.keys(labels) as (keyof typeof labels)[]

export interface Choices {
  template_id?: string
  debit_code?: string
  credit_code?: string
  auxiliaries?: AuxiliaryInput[]
}
export type Fields = Partial<Record<keyof typeof labels, string>> & {
  voucher_date?: string
  confirm_date_change?: boolean
}
interface Match {
  document_id?: string
  invoice_no?: string
  file_name?: string
  voucher_id?: string
  voucher_no?: string
  reason?: string
}
export interface BatchItem {
  id: string
  client_file_id: string
  file_name: string
  document_id?: string | null
  status: keyof typeof itemLabels
  version: number
  fields: Fields
  entries: Entry[]
  decision: Choices & { reason?: string; upload_excluded?: boolean; manual_entries?: Entry[] }
  issues: { code: string; message: string; blocked?: boolean; matches?: Match[] }[]
  evidence: {
    ocr_fields?: Record<string, { raw: string; score?: string }>
    basis?: string
    recommendation?: { debit_code?: string; basis?: string; voucher_id?: string }
  }
  voucher_id?: string | null
  voucher_no?: string | null
  error?: string | null
}

export interface Batch {
  id: string
  created_at: string
  period_id: string
  status: keyof typeof batchLabels
  context: Choices
  items: BatchItem[]
  version: number
}

export interface Preview {
  id: string
  expires_at: string
  total_amount: string
  total_debit: string
  total_credit: string
  items: {
    item_id: string
    file_name: string
    invoice_no?: string
    issue_date?: string
    basis?: string
    voucher_date: string
    total_amount: string
    entries: Entry[]
  }[]
}

export interface Patch {
  version: number
  action: 'exclude' | 'defer' | 'edit' | 'restore'
  reason?: string
  fields?: Fields & { [K in keyof Choices]?: Choices[K] | null }
  entries?: Entry[]
  confirm_entries?: boolean
  confirm_duplicate?: boolean
}
export type Apply = Choices & { items: { id: string; version: number }[] }

export function isException(item: BatchItem) {
  return item.status === 'review' || item.status === 'failed'
}

// Keep amounts in integer cents, including aggregates beyond Number.MAX_SAFE_INTEGER.
function cents(value: string) {
  const match = /^(\d+)(?:\.(\d{1,2})0*)?$/.exec(String(value))
  if (!match) throw new Error('金额格式有误，请重新核对')
  return BigInt(match[1] + (match[2] ?? '').padEnd(2, '0'))
}

export function currency(value?: string | bigint) {
  if (value == null || value === '') return '金额未知'
  const amount = typeof value === 'bigint' ? value : cents(value)
  return '¥' + (amount / 100n).toLocaleString('zh-CN') + '.' + String(amount % 100n).padStart(2, '0')
}

export function totals(preview: Preview) {
  const grouped = new Map<string, { debit: bigint; credit: bigint }>()
  for (const { entries } of preview.items) {
    for (const entry of entries) {
      const row = grouped.get(entry.account_code) ?? { debit: 0n, credit: 0n }
      row.debit += cents(entry.debit_amount)
      row.credit += cents(entry.credit_amount)
      grouped.set(entry.account_code, row)
    }
  }
  return [...grouped]
}

export function errorText(error: unknown): string {
  const response = (
    error as { response?: { status?: number; data?: { detail?: unknown; error?: { message?: string } } } }
  )?.response
  const detail = response?.data?.detail
  if (typeof detail === 'string') return detail
  if (Array.isArray(detail)) return detail.map((d) => d.msg).join('，')
  if (response?.status === 413) return '文件超过上传限制'
  if (response?.status === 429) return '请求较多，请稍后重试'
  if (response?.status === 403) return '权限不足或批量制单已被停用'
  return response?.data?.error?.message || '请求未完成，请刷新核实最新状态后重试'
}
