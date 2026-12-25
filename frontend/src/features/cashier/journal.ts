import { isAxiosError } from 'axios'

export interface JournalRow {
  id: string
  date: string
  voucher_id: string | null
  voucher_no: string | null
  summary: string
  debit: string
  credit: string
  balance: string
  counterparty: string | null
  serial_no: string | null
}

export interface JournalData {
  account: { id: string; code: string; name: string }
  can_set_opening: boolean
  opening_balance: string
  rows: JournalRow[]
  total_debit: string
  total_credit: string
  closing_balance: string
}

export function journalError(error: unknown): string {
  if (isAxiosError(error)) {
    const detail = error.response?.data?.error
    return detail?.detail?.message || detail?.message || '请求失败，请检查后重试'
  }
  return '请求失败，请检查后重试'
}
