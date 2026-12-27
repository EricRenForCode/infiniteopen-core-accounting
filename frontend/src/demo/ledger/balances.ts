import type { AccountBalance } from '@/types/period'
import { DemoError, type DemoState } from '../contract'

/** Parse currency without performing arithmetic on fractional yuan. */
export function cents(value: string | number): number {
  const match = /^(-?)(\d+)(?:\.(\d{1,2})0*)?$/.exec(String(value).trim())
  if (!match) throw new DemoError('金额格式错误，请输入精确到分的数字')
  const n = Number(match[2] + (match[3] ?? '').padEnd(2, '0'))
  if (!Number.isSafeInteger(n)) throw new DemoError('金额超出演示范围')
  return match[1] ? -n : n
}

export function money(n: number): string {
  if (!Number.isSafeInteger(n)) throw new DemoError('金额超出演示范围')
  const parts = String(Math.abs(n)).padStart(3, '0')
  return (n < 0 ? '-' : '') + parts.slice(0, -2) + '.' + parts.slice(-2)
}

/** Return unrolled account balances. Reversals have swapped sides, so include both postings. */
export function balances(state: DemoState, periodId: string): AccountBalance[] {
  if (!state.periods.some(p => p.id === periodId)) throw new DemoError('会计期间不存在', 404)
  const totals = new Map(state.accounts.map(a => [a.id, {
    opening: state.opening[a.id] ?? 0, debit: 0, credit: 0,
  }]))
  for (const voucher of state.vouchers) {
    if (voucher.period_id > periodId || !['posted', 'reversed'].includes(voucher.status)) continue
    for (const line of voucher.entries) {
      const row = totals.get(line.account_id)
      if (!row) throw new DemoError('已过账凭证的会计科目不存在')
      const debit = cents(line.debit_amount)
      const credit = cents(line.credit_amount)
      if (voucher.period_id < periodId) row.opening += debit - credit
      else {
        row.debit += debit
        row.credit += credit
      }
    }
  }
  return Array.from(totals, ([account_id, { opening, debit, credit }]) => {
    const closing = opening + debit - credit
    return {
      id: periodId + '-' + account_id, account_id, period_id: periodId,
      opening_debit: money(Math.max(0, opening)), opening_credit: money(Math.max(0, -opening)),
      current_debit: money(debit), current_credit: money(credit),
      closing_debit: money(Math.max(0, closing)), closing_credit: money(Math.max(0, -closing)),
    }
  })
}
