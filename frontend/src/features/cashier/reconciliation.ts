import { fen, yuan } from '@/lib/money'

interface Movement {
  date: string
  direction: 'debit' | 'credit'
  amount: string
}

interface Pending extends Movement {
  id: string
  reserved_voucher_id?: string | null
  summary: string
  ambiguous: boolean
  auto_blocked: boolean
}

export interface BankItem extends Pending {
  counterparty: string | null
  serial_no: string | null
}

export interface VoucherItem extends Pending {
  voucher_no: string
  row_number: number
}

export interface Pair {
  bank_entry_id: string
  voucher_entry_id: string
}

export type Change = Pair & { action: 'match' | 'unmatch' }

interface Link extends Pair, Movement {
  source: 'auto' | 'manual' | 'import'
  description: string
  voucher_no: string
  row_number: number
}

export interface Matched extends Link {
  voucher_date: string
  voucher_summary: string
  counterparty: string | null
  serial_no: string | null
}

export interface MatchEvent extends Link {
  action: Change['action']
  release_reason?: 'manual' | 'refresh' | null
  operator: string
  created_at: string
}

export interface ReconData {
  can_edit: boolean
  matched: Matched[]
  bank_only: BankItem[]
  voucher_only: VoucherItem[]
  history: MatchEvent[]
  bank_balance: string
  voucher_balance: string
  reconciled_balance: string
  bank_opening: string
  voucher_opening: string
  opening_difference: string
  bank_closing: string
  voucher_closing: string
  closing_difference: string
}

export const sourceName = { auto: '自动匹配', manual: '手动匹配', import: '导入指定' }

export function amount(value: string) {
  return yuan(fen(value))
}

export function movement(item: Movement) {
  const direction = item.direction === 'debit' ? '收款' : item.direction === 'credit' ? '付款' : ''
  return direction + ' ' + amount(item.amount)
}

export function voucherName(item: { voucher_no: string; row_number: number }) {
  return item.voucher_no + (item.row_number ? ' · 第 ' + item.row_number + ' 行' : '')
}

export function paymentKey(item: Pending) {
  return (item.reserved_voucher_id ?? '') + ':' + item.direction + ':' + fen(item.amount)
}
