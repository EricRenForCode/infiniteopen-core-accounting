import { fen, yuan } from '@/lib/money'
import type { Period } from '@/types/period'

export interface Amounts {
  opening: string
  debit: string
  credit: string
  closing: string
}

export interface Month extends Amounts {
  period_id: string
  year: number
  month: number
  status: Period['status']
}

export interface RangeAccount extends Amounts {
  id: string
  code: string
  name: string
  level: number
  parent_id: string | null
}

export interface LedgerRangeData {
  months: Month[]
  accounts: RangeAccount[]
  entries: {
    voucher_id: string
    voucher_no: string
    date: string
    row_number: number
    summary: string
    code: string
    name: string
    debit: string
    credit: string
  }[]
  total: number
  warning: string | null
}

export function totals(months: Month[]): Amounts {
  return {
    opening: months[0].opening,
    debit: yuan(months.reduce((v, m) => v + fen(m.debit), 0n), false),
    credit: yuan(months.reduce((v, m) => v + fen(m.credit), 0n), false),
    closing: months[months.length - 1].closing,
  }
}

export function periodKey(p: Pick<Period, 'year' | 'month'>) {
  return p.year + '-' + String(p.month).padStart(2, '0')
}

export function rangeIssue(periods: Period[], from: string, to: string) {
  if (!from || !to) return '请选择起止月份'
  if (from > to) return '起始月份不能晚于截止月份'
  const available = new Set(periods.map(periodKey))
  const [year, month] = from.split('-').map(Number)
  const [lastYear, lastMonth] = to.split('-').map(Number)
  for (let i = year * 12 + month - 1; i <= lastYear * 12 + lastMonth - 1; i++) {
    const y = Math.floor(i / 12)
    const m = i % 12 + 1
    if (!available.has(periodKey({ year: y, month: m }))) {
      return y + '年' + m + '月没有会计期间，请选择连续的月份'
    }
  }
  return ''
}
