import { auxiliaryEntity } from '@/features/vouchers/auxiliary'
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
    if (!value && !account.aux_types.length) continue
    const summary = '期末结转' + account.name
    if (!account.aux_types.length) rows.push(entry(account, value, summary, rows.length + 1, id))
    else {
      // Carry an auxiliary account at the same granularity as the individual postings.
      const groups = new Map<string, { value: number; auxiliaries: VoucherEntry['auxiliaries'] }>()
      for (const v of state.vouchers) {
        if (v.period_id > periodId || !['posted', 'reversed'].includes(v.status)) continue
        for (const item of v.entries.filter(e => e.account_id === account.id)) {
          const key = JSON.stringify(item.auxiliaries.map(a => [a.aux_type, auxiliaryEntity(a)?.id]).sort())
          const before = groups.get(key)?.value ?? 0
          const total = before + cents(item.credit_amount) - cents(item.debit_amount)
          groups.set(key, { value: total, auxiliaries: item.auxiliaries })
        }
      }
      for (const group of groups.values()) {
        if (!group.value) continue
        const line = entry(account, group.value, summary, rows.length + 1, id)
        line.auxiliaries = group.auxiliaries
        rows.push(line)
      }
    }
    net += value
  }
  if (net) {
    const profit = state.accounts.find(a => a.code === '4103')!
    rows.push(entry(profit, -net, '结转本期损益', rows.length + 1, id))
  }
  return rows
}
