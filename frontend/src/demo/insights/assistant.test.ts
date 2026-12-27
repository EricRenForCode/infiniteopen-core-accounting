import { describe, expect, it, vi } from 'vitest'
import { createDemoState, handleLedger } from '../ledger'
import { handleInsights } from './index'
import { dashboard } from './ledgers'

describe('demo samples', () => {
  it('offers the editable sample only while present in the selected month', () => {
    const state = createDemoState()
    const [june, may] = state.periods
    expect(dashboard(state, may).demo_draft).toBeUndefined()
    const sample = dashboard(state, june).demo_draft!
    expect(sample).toMatchObject({ summary: '办公用品采购', amount: '1000.00' })
    handleLedger(state, { method: 'DELETE', path: '/vouchers/' + sample.id, params: {}, body: null })
    expect(dashboard(state, june).demo_draft).toBeUndefined()
  })

  it('answers sample questions from the active books without a backend, model call or chat storage', () => {
    const state = createDemoState()
    const before = JSON.stringify(state)
    const post = (path: string, body: object) => handleInsights(state, {
      method: 'POST', path, params: { period_id: '2026-06' }, body,
    })
    const network = vi.spyOn(globalThis, 'fetch')
    try {
      expect(post('/ai/query', { question: '本月管理费用多少？' })).toMatchObject({
        rows: [['2026-06', '412600.00']], conversation_id: 'sample-management',
      })
      expect(post('/ai/query', { question: '那上个月呢？', conversation_id: 'sample-management' })).toMatchObject({
        rows: [['2026-05', '412300.00']],
      })
      expect(post('/ai/query', { question: '未审核的凭证有几张' })).toMatchObject({ rows: [['2026-06', 1]] })
      expect(post('/ai/query', { question: '库存现金余额' })).toMatchObject({ rows: [['2026-06', '40100.00']] })
      expect(post('/ai/reports/interpret', { period_id: '2026-06', report_type: 'income' })).toMatchObject({
        interpretation: expect.stringContaining('本地示例'), warnings: [expect.stringContaining('1 张凭证未记账')],
      })
      expect(post('/ai/voucher/generate', { period_id: '2026-06', description: '银行支付差旅费 500.25 元' })).toMatchObject({
        entries: [{ debit_amount: 500.25 }, { credit_amount: 500.25 }],
      })
      expect(post('/ai/period/check', {})).toMatchObject({
        can_close: false, checks: expect.arrayContaining([expect.objectContaining({ id: 1, status: 'fail' })]),
      })
      expect(() => post('/ai/query', { question: '明天的天气' })).toThrow('本地示例')
      expect(post('/ai/unknown', {})).toBeUndefined()
      expect(network).not.toHaveBeenCalled()
      expect(JSON.stringify(state)).toBe(before)
    } finally {
      network.mockRestore()
    }
  })
})
