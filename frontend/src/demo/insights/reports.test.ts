import { describe, expect, it } from 'vitest'
import { cents, createDemoState } from '../ledger'
import type { DemoState } from '../contract'
import { handleInsights } from './index'
import { balanceSheet, income } from './statements'
import { cashFlow } from './cashFlow'

const get = (state: DemoState, path: string, params = {}) => handleInsights(state, {
  method: 'GET', path, params: { period_id: '2026-06', ...params }, body: undefined,
})

describe('demo books and statements', () => {
  it('excludes drafts and reclassifies closing transfers without removing monthly profits', () => {
    const state = createDemoState()
    for (const period of state.periods) {
      const sheet = balanceSheet(state, period)
      expect(sheet.totals.assets).toEqual(sheet.totals.liabilities_equity)
      const profit = income(state, period).totals.net_profit!
      expect(cents(profit.closing)).toBeGreaterThan(0)
      const retained = sheet.sections.at(-1)!.items.find(i => i.name === '未分配利润')!
      expect(profit.opening).toEqual(retained.closing)
      expect(profit.closing).toBe(((cents(retained.closing) - cents(retained.opening)) / 100).toFixed(2))
      const cash = sheet.sections[0].items.find(i => i.name === '货币资金')!
      expect(cents(cashFlow(state, period).totals.net_increase!.closing)).toBe(cents(cash.closing) - cents(cash.opening))
    }
    expect(get(state, '/dashboard/summary')).toMatchObject({
      voucher_counts: { total: 19, posted: 18, draft: 1 }, trial_balance: { is_balanced: true },
    })
    expect(get(state, '/reports/trial-balance')).toMatchObject({
      rows: expect.arrayContaining([expect.objectContaining({ code: '6602', current_debit: '412600.00' })]),
    })
    expect(get(state, '/statements/income')).toMatchObject({
      totals: { revenue: { closing: '2724000.00', prior: '2595000.00' } },
    })
  })

  it('keeps the selected date range opening, quantity, journal and multi-column totals in sync', () => {
    const state = createDemoState()
    const quantity = get(state, '/reports/quantity-ledger/a-1405')
    expect(quantity).toMatchObject({
      total_quantity_in: '1534.0000', total_quantity_out: '1442.0000',
      total_amount_in: '1534000.00', total_amount_out: '1442000.00',
    })
    expect(get(state, '/reports/detail-ledger/a-1405', { date_from: '2026-06-05' })).toMatchObject({
      opening_balance: '1889000.00', current_debit: '0.00', current_credit: '1442000.00', closing_balance: '447000.00',
    })
    expect(get(state, '/reports/general-ledger', { account_id: 'a-1405' })).toMatchObject({
      opening_balance: '355000.00', closing_balance: '447000.00',
    })
    expect(get(state, '/reports/multi-column-ledger/a-1405')).toMatchObject({
      columns: [{ account_code: '2202' }, { account_code: '6401' }],
      total_debit: '1534000.00', total_credit: '1442000.00',
    })
    expect(get(state, '/reports/journal', { date_to: '2026-06-02' })).toMatchObject({
      total_debit: '1742000.00', total_credit: '1742000.00',
    })
    expect(() => get(state, '/reports/journal', { date_from: '2026-06-08', date_to: '2026-06-02' })).toThrow()
  })

  it('cancels the original cash payment on its own row after a reversal', () => {
    const state = createDemoState()
    const period = state.periods[0]
    const original = state.vouchers.find(v => v.status === 'draft')!
    const before = cashFlow(state, period)
    original.status = 'reversed'
    state.vouchers.push({
      ...original, id: 'reversal', status: 'posted', reversed_voucher_id: original.id,
      entries: original.entries.map(e => ({ ...e, debit_amount: e.credit_amount, credit_amount: e.debit_amount })),
    })
    expect(cashFlow(state, period)).toEqual(before)
    expect(get(state, '/reports/journal')).toMatchObject({
      rows: expect.arrayContaining([expect.objectContaining({ voucher_no: original.voucher_no })]),
    })
  })

  it('aggregates child balances once even when limiting the displayed depth', () => {
    const state = createDemoState()
    const parent = state.accounts.find(a => a.code === '6602')!
    const child = { ...parent, level: 2, parent_id: parent.id, id: 'office', code: '660201' }
    state.accounts.push(child)
    for (const v of state.vouchers) for (const entry of v.entries) {
      if (entry.account_id === parent.id) entry.account_id = child.id
    }
    expect(get(state, '/reports/general-ledger', { account_id: parent.id })).toMatchObject({
      current_debit: '412600.00', closing_balance: '412600.00',
    })
    expect(get(state, '/reports/detail-ledger/' + parent.id, { date_from: '2026-06-28' })).toMatchObject({
      opening_balance: '395900.00', current_debit: '16700.00',
    })
    expect(get(state, '/reports/trial-balance', { level: '1' })).toMatchObject({
      rows: expect.arrayContaining([expect.objectContaining({ code: parent.code, current_debit: '412600.00', children: [] })]),
    })
    expect(get(state, '/reports/trial-balance')).toMatchObject({
      rows: expect.arrayContaining([expect.objectContaining({
        code: parent.code, children: [expect.objectContaining({ code: child.code, current_debit: '412600.00' })],
      })]),
    })
  })
})
