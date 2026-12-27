import type { Voucher, VoucherEntry } from '@/features/vouchers/useVouchers'
import type { Period } from '@/types/period'
import { DemoError, type DemoState } from '../contract'
import { balances, cents } from '../ledger'

export function reportPeriod(state: DemoState, id: string) {
  const period = state.periods.find(p => p.id === id)
  if (!period) throw new DemoError('会计期间不存在', 404)
  const pending = state.periods.filter(p => p.status === 'open' && p.id < id).sort((a, b) => a.id.localeCompare(b.id))[0]
  return pending ? {
    ...period, provisional: true, pending_close: pending,
    warning: pending.year + '年' + pending.month + '月尚未结账，以下数据为暂估值。',
  } : period
}

export function getAccount(state: DemoState, id: string) {
  const account = state.accounts.find(a => a.id === id)
  if (!account) throw new DemoError('会计科目不存在', 404)
  return account
}

export function posted(state: DemoState, period?: Period) {
  return state.vouchers
    .filter(v => (!period || v.period_id === period.id) && (v.status === 'posted' || v.status === 'reversed'))
    .sort((a, b) => a.date.localeCompare(b.date) || a.voucher_no.localeCompare(b.voucher_no))
}

export function net(entry: VoucherEntry) {
  return cents(entry.debit_amount) - cents(entry.credit_amount)
}

export function isIncomeClosing(state: DemoState, v: Voucher): boolean {
  // A zero-profit close has no 4103 line. Reversing it must still leave the income statement unchanged.
  const visited = new Set<string>()
  while (v.reversed_voucher_id) {
    const source = state.vouchers.find(s => s.id === v.reversed_voucher_id)
    if (!source || visited.has(source.id)) throw new DemoError('冲销关系不完整，请核对原凭证')
    visited.add(source.id)
    v = source
  }
  const accounts = v.entries.map(e => getAccount(state, e.account_id))
  const isResult = (a: typeof accounts[number]) => a.type === 'revenue' || a.type === 'expense'
  const isProfit = (a: typeof accounts[number]) => a.type === 'equity' && a.code.startsWith('4103')
  return accounts.some(isResult) && accounts.every(a => isResult(a) || isProfit(a))
    && (accounts.some(isProfit) || v.source === 'carry_forward')
}

export function openingBalance(state: DemoState, period: Period, accountId: string) {
  const balance = balances(state, period.id).find(b => b.account_id === accountId)
  return balance ? cents(balance.opening_debit) - cents(balance.opening_credit) : 0
}

export function sum<T>(rows: T[], value: (row: T) => number) {
  return rows.reduce((acc, row) => acc + value(row), 0)
}

export function validateRange(from?: string, to?: string) {
  if (from && to && from > to) throw new DemoError('开始日期不能晚于结束日期')
}
