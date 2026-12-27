import { describe, expect, it } from 'vitest'
import type { FixedAsset } from '@/types/asset'
import type { Voucher } from '@/features/vouchers/useVouchers'
import type { DemoState } from '../contract'
import { cents, createDemoState, handleLedger } from '../ledger'
import { balanceSheet, income } from './statements'
import { cashFlow } from './cashFlow'
import { handleInsights } from './index'
import { dashboard } from './ledgers'

const period_id = '2026-06'
const bank = { period_id, account_id: 'a-1002' }
function workbench() {
  const state = createDemoState()
  const get = (path: string, params = {}) => handleInsights(state, {
    method: 'GET', path, params: { period_id, ...params }, body: undefined,
  })
  const post = (path: string, body: unknown = {}) => {
    const req = { method: 'POST', path, params: { period_id }, body }
    return handleLedger(state, req) ?? handleInsights(state, req)
  }
  return { state, get, post }
}

function impact(state: DemoState) {
  const period = state.periods.find(p => p.id === period_id)!
  const sheet = balanceSheet(state, period).totals
  const profit = income(state, period).totals
  const flow = cashFlow(state, period).totals
  const trial = dashboard(state, period).trial_balance
  return [
    sheet.assets.closing, sheet.liabilities_equity.closing, profit.net_profit!.closing,
    flow.operating!.closing, flow.net_increase!.closing, trial.total_debit, trial.total_credit,
  ].map(cents)
}

describe('demo workflow across financial modules', () => {
  it('posts the office expense exactly once, reconciles a separate receipt and reverses its effect', () => {
    const { state, post } = workbench()
    const start = impact(state)
    const draft = state.vouchers.find(v => v.status === 'draft')!
    const path = '/vouchers/' + draft.id
    post(path + '/submit')
    expect(() => post(path + '/audit')).toThrow()
    state.role = 'finance_manager'
    post(path + '/audit')
    expect(impact(state)).toEqual(start)
    expect(post('/bank-reconcile', bank)).toMatchObject({ voucher_only: [], bank_only: [], closing_difference: '0.00' })
    post(path + '/post')
    expect(impact(state).map((n, i) => n - start[i])).toEqual([
      -100000, -100000, -100000, -100000, -100000, 100000, 100000,
    ])
    expect(post('/bank-reconcile', bank)).toMatchObject({
      voucher_only: [{ amount: '1000.00' }], closing_difference: '-1000.00',
    })
    post('/bank-journals/import', { ...bank, rows: [{
      date: draft.date, voucher_no: draft.voucher_no, credit: '1000.00', summary: '采购办公用品',
    }] })
    expect(post('/bank-reconcile', bank)).toMatchObject({ voucher_only: [], closing_difference: '0.00' })
    state.role = 'finance_staff'
    const reverse = post(path + '/reverse') as Voucher
    post('/vouchers/' + reverse.id + '/submit')
    state.role = 'finance_manager'
    post('/vouchers/' + reverse.id + '/audit')
    post('/vouchers/' + reverse.id + '/post')
    expect(impact(state).slice(0, 5)).toEqual(start.slice(0, 5))
    expect(impact(createDemoState())).toEqual(start)
  })

  it('keeps the income statement stable through closing and reports a new month from actual postings', () => {
    const { state, post } = workbench()
    const path = '/vouchers/' + state.vouchers.find(v => v.status === 'draft')!.id
    post(path + '/submit')
    state.role = 'finance_manager'
    post(path + '/audit')
    post(path + '/post')
    const before = impact(state).slice(0, 5)
    post('/carry-forward/execute', { period_id, template_ids: ['profit'] })
    post('/periods/' + period_id + '/close')
    expect(impact(state).slice(0, 5)).toEqual(before)
    expect(income(state, state.periods[0]).totals.net_profit).toMatchObject({ closing: '0.00' })
    expect(cents(balanceSheet(state, state.periods[0]).totals.assets.opening)).toEqual(before[0])
  })

  it('enforces access and periods, imports atomically and keeps journal activity separate', () => {
    const { state, get, post } = workbench()
    const row = { date: '2026-06-05', summary: '收货款', debit: '209.35', serial_no: 'abc' }
    const start = impact(state)
    expect(() => post('/bank-journals/import', { ...bank, rows: [row] })).toThrow()
    state.role = 'finance_manager'
    expect(() => post('/bank-journals/import', { ...bank, rows: [row, row] })).toThrow('重复')
    expect(() => post('/bank-journals/import', { ...bank, rows: [row, { ...row, date: '2026-07-01' }] })).toThrow()
    expect(() => post('/bank-journals/import', { ...bank, period_id: '2026-05', rows: [row] })).toThrow('结账')
    expect(post('/bank-journals/import', { ...bank, rows: [row] })).toEqual({ imported: 1 })
    expect(post('/bank-reconcile', bank)).toMatchObject({ bank_only: [{ amount: '209.35' }], closing_difference: '-209.35' })
    post('/cash-journals', { ...row, account_id: 'a-1001' })
    expect(get('/cash-journals', { account_id: 'a-1001', date_to: row.date })).toMatchObject({
      rows: [{ debit: '209.35' }], total_debit: '209.35',
    })
    expect(impact(state)).toEqual(start)
  })

  it('records depreciation to the cent and preserves historical reports on disposal', () => {
    const { state, get, post } = workbench()
    expect(() => get('/fixed-assets')).toThrow()
    state.role = 'finance_manager'
    expect(get('/fixed-assets/reports')).toMatchObject({
      total_original_value: '2400000.00', total_accumulated_depreciation: '400000.00',
    })
    const before = get('/fixed-assets/reports', { period_id: '2026-05' })
    const card = post('/fixed-assets', {
      code: 'FA-002', name: '打印机', category: '办公设备', purchase_date: '2026-06-03',
      purchase_amount: '1000.00', salvage_value: '0', depreciation_method: 'straight', useful_life_months: 3,
    }) as FixedAsset
    const path = '/fixed-assets/' + card.id
    expect(post(path + '/depreciate', { period_id })).toMatchObject({
      accumulated_depreciation: '333.33', net_value: '666.67', depreciation_status: 'recorded',
    })
    expect(() => post(path + '/depreciate', { period_id })).toThrow()
    const disposal = { period_id, disposal_date: '2026-06-22', disposal_amount: '590' }
    expect(post(path + '/dispose', disposal)).toMatchObject({ status: 'disposed', disposal_amount: '590.00' })
    expect(() => post(path + '/dispose', disposal)).toThrow()
    expect(get('/fixed-assets/reports', { period_id: '2026-05' })).toEqual(before)
    expect(get('/fixed-assets/reports')).toMatchObject({
      total_assets: 2, total_net_value: '2000666.67',
      by_status: expect.arrayContaining([expect.objectContaining({ status: 'disposed', count: 1 })]),
    })
  })
})
