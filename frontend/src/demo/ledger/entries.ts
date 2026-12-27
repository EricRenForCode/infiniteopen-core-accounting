import type { Voucher, VoucherEntry } from '@/features/vouchers/useVouchers'
import type { Account } from '@/types/account'
import type { DemoState } from '../contract'
import { balances, cents, money } from './balances'

export function entry(account: Account, value: number, summary: string, row: number, id: string): VoucherEntry {
  const { code, name, aux_types, dc_type, is_quantity } = account
  return {
    id: id + '-' + row,
    row_number: row,
    account_id: account.id,
    account: { id: account.id, code, name, aux_types, dc_type, is_quantity },
    summary, debit_amount: money(Math.max(0, value)), credit_amount: money(Math.max(0, -value)),
    auxiliaries: [],
  }
}

/** Offset the remaining P&L accounts, including any postings made after a previous carry. */
export function carryLines(state: DemoState, periodId: string, id: string): Voucher['entries'] {
  const rows: VoucherEntry[] = []
  let net = 0
  const current = balances(state, periodId)
  for (const account of state.accounts.filter(a => ['revenue', 'expense'].includes(a.type))) {
    const row = current.find(b => b.account_id === account.id)!
    const value = cents(row.closing_credit) - cents(row.closing_debit)
    if (!value) continue
    rows.push(entry(account, value, '期末结转' + account.name, rows.length + 1, id))
    net += value
  }
  if (net) {
    const profit = state.accounts.find(a => a.code === '4103')!
    rows.push(entry(profit, -net, '结转本期损益', rows.length + 1, id))
  }
  return rows
}
