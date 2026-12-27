import { beforeEach, describe, expect, it } from 'vitest'
import { reviewIssues } from '@/features/vouchers/reviewReadiness'
import type { Voucher } from '@/features/vouchers/useVouchers'
import type { PeriodCheckResponse } from '@/types/period'
import { DemoError, type DemoState } from '../contract'
import { balances, cents, createDemoState, demoUser, handleLedger, money } from '.'

const june = '2026-06'
const draft = '/vouchers/seed-2026-06-19'
const expense = {
  period_id: june, date: '2026-06-30',
  entries: [
    { account_id: 'a-6602', summary: '会务费', debit_amount: '17.32', credit_amount: '0' },
    { account_id: 'a-1002', summary: '会务费', debit_amount: '0', credit_amount: '17.32' },
  ],
}
let state: DemoState

function send<T = unknown>(method: string, path: string, body?: unknown, params = {}) {
  return handleLedger(state, { method, path, body, params }) as T
}

function rejected(run: () => unknown, reason: RegExp) {
  const before = JSON.stringify(state)
  expect(run).toThrow(reason)
  expect(JSON.stringify(state)).toBe(before)
}

function closing(account: string, id = june) {
  const row = balances(state, id).find(b => b.account_id === account)!
  return cents(row.closing_debit) - cents(row.closing_credit)
}

function postDraft() {
  send('POST', draft + '/submit')
  state.role = 'finance_manager'
  send('POST', draft + '/audit')
  send('POST', draft + '/post')
}

beforeEach(() => { state = createDemoState() })

describe('browser-only standard ledger', () => {
  it('seeds six balanced months of complete reviewable vouchers, with one staff draft', () => {
    expect(state.periods.map(p => p.status)).toEqual(['open', ...Array(5).fill('closed')])
    expect(state.vouchers.filter(v => v.status === 'posted')).toHaveLength(98)
    expect(state.vouchers.filter(v => v.status === 'draft')).toHaveLength(1)
    expect(state.vouchers.flatMap(reviewIssues)).toEqual([])
    expect(send('GET', draft)).toMatchObject({ creator_id: demoUser(state).id, status: 'draft' })
    for (const p of state.periods) {
      expect(send('GET', '/periods/' + p.id + '/trial-balance')).toMatchObject({ is_balanced: true, difference: '0.00' })
    }
    expect(closing('a-1601')).toBe(240_000_000)
    expect(closing('a-1602')).toBe(-40_000_000)
    expect(closing('a-6001', '2026-05')).toBe(0)
    expect(closing('a-6001')).toBeLessThan(0)
    expect(send('GET', '/vouchers', null, { period_id: june, page_size: '5' }))
      .toMatchObject({ total: 19, pages: 4, items: expect.any(Array) })
    expect(send('GET', '/vouchers', null, { keyword: '办公用品', status: 'draft' })).toMatchObject({ total: 1 })
  })

  it('never shares mutable state, even after a JSON round-trip', () => {
    const other = createDemoState()
    const initial = JSON.stringify(other)
    expect(JSON.stringify(state)).toEqual(initial)
    state = JSON.parse(JSON.stringify(state))
    postDraft()
    send('PUT', '/accounts/a-6602', { name: '管理费用明细' })
    send('DELETE', '/original-documents/sample-1')
    expect(JSON.stringify(other)).toEqual(initial)
    expect(JSON.stringify(createDemoState())).toEqual(initial)
    expect(demoUser(state).permissions.every(p => !p.startsWith('admin:'))).toBe(true)
    expect(send('POST', '/admin/users', {})).toBeUndefined()
    expect(send('POST', '/auth/login', {})).toBeUndefined()
    expect(send('GET', '/reports/trial-balance')).toBeUndefined()
  })

  it('keeps decimals exact and rejects unsafe or overly precise input', () => {
    expect(cents('0.0100')).toBe(1)
    expect(money(cents('0.10') + cents('0.20'))).toBe('0.30')
    expect(money(-1)).toBe('-0.01')
    for (const x of ['1.001', '1e30', 'Infinity', 'NaN', '9999999999999999999']) {
      expect(() => cents(x)).toThrow(DemoError)
    }
    expect(() => money(1.5)).toThrow(DemoError)
  })
})

describe('voucher workflow', () => {
  it('requires two different actors, supports rejection and resubmission, and posts only once', () => {
    const before = balances(state, june)
    const office = closing('a-6602')
    const bank = closing('a-1002')
    send('POST', draft + '/submit')
    rejected(() => send('POST', draft + '/audit'), /制单人/)
    rejected(() => send('POST', draft + '/reject', { reason: '缺信息' }), /制单人/)
    state.role = 'finance_manager'
    rejected(() => send('POST', draft + '/reject', { reason: '  ' }), /驳回原因/)
    send('POST', draft + '/reject', { reason: '补充摘要' })
    rejected(() => send('PUT', draft, expense), /制单人/)
    state.role = 'finance_staff'
    send('PUT', draft, { ...expense, submit_for_review: true })
    state.role = 'finance_manager'
    expect(send('POST', draft + '/audit')).toMatchObject({
      status: 'audited', rejections: [expect.objectContaining({ reason: '补充摘要' })],
    })
    expect(balances(state, june)).toEqual(before)
    send('POST', draft + '/unaudit')
    state.role = 'finance_staff'
    send('POST', draft + '/submit')
    state.role = 'finance_manager'
    send('POST', draft + '/audit')
    state.role = 'finance_staff'
    rejected(() => send('POST', draft + '/post'), /权限/)
    state.role = 'finance_manager'
    send('POST', draft + '/post')
    expect(closing('a-6602')).toBe(office + 1732)
    expect(closing('a-1002')).toBe(bank - 1732)
    rejected(() => send('POST', draft + '/post'), /审核/)
    rejected(() => send('POST', draft + '/unaudit'), /反审核/)
    rejected(() => send('DELETE', draft), /制单人/)
  })

  it('changes original status only after a unique, immutable matching reversal posts', () => {
    const original = closing('a-1002')
    postDraft()
    expect(closing('a-1002')).toBe(original - 100000)
    const reverse = send<Voucher>('POST', draft + '/reverse')
    const path = '/vouchers/' + reverse.id
    expect(send('GET', draft)).toMatchObject({ status: 'posted' })
    rejected(() => send('POST', draft + '/reverse'), /已有冲销/)
    rejected(() => send('PUT', path, expense), /不可修改/)
    send('POST', path + '/submit')
    state.role = 'finance_staff'
    send('POST', path + '/audit')
    state.role = 'finance_manager'
    send('POST', path + '/post')
    expect(send('GET', draft)).toMatchObject({ status: 'reversed' })
    expect(closing('a-1002')).toBe(original)
    expect(send('GET', '/periods/2026-06/trial-balance')).toMatchObject({ is_balanced: true })
  })

  it('validates period, amount, auxiliary, quantity and account at creation and review', () => {
    rejected(() => send('POST', '/vouchers', { ...expense, date: '2026-06-31' }), /日期/)
    rejected(() => send('POST', '/vouchers', { ...expense, period_id: '2026-03' }), /结账/)
    for (const [override, error] of [
      [{ debit_amount: '17.31' }, /不平衡/], [{ debit_amount: '17.321' }, /金额/],
      [{ credit_amount: '1' }, /正数/], [{ account_id: 'a-1122' }, /辅助/],
      [{ account_id: 'a-1405' }, /数量/], [{ account_id: 'bad' }, /科目/],
    ] as const) {
      const entries = [{ ...expense.entries[0], ...override }, expense.entries[1]]
      rejected(() => send('POST', '/vouchers', { ...expense, entries }), error)
    }
    const line = { ...expense.entries[0], account_id: 'a-1122',
      auxiliaries: [{ aux_type: '单位', counterparty_id: 'entity-C001' }] }
    const v = send<Voucher>('POST', '/vouchers', { ...expense,
      submit_for_review: true, entries: [line, expense.entries[1]] })
    expect(reviewIssues(v)).toEqual([])
    state.role = 'finance_manager'
    send('PUT', '/accounts/a-1122', { is_enabled: false })
    rejected(() => send('POST', '/vouchers/' + v.id + '/audit'), /停用/)
  })
})

describe('period lifecycle', () => {
  const check = () => send<PeriodCheckResponse>('GET', '/carry-forward/check', {}, { period_id: june })
  const carry = () => send('POST', '/carry-forward/execute', { period_id: june, template_ids: ['profit'] })
  const close = () => send('POST', '/periods/2026-06/close')

  it('guards close, posts a single carry, rolls balances forward and allows reopening only in order', () => {
    expect(check().checks).toHaveLength(10)
    expect(check().summary.fail).toBe(2)
    rejected(close, /权限/)
    state.role = 'finance_manager'
    rejected(close, /未记账/)
    rejected(carry, /未记账/)
    rejected(() => send('POST', '/periods/2026-05/reopen'), /后续期间/)
    rejected(() => send('PUT', '/periods/2026-06/opening-balances', { entries: [] }), /承接/)
    state.role = 'finance_staff'
    postDraft()
    expect(check().checks.filter(c => c.status === 'fail').map(c => c.id)).toEqual([7])
    rejected(close, /损益结转/)
    expect(carry()).toMatchObject({ executed: 1 })
    expect(carry()).toEqual({ executed: 0, details: [] })
    expect(reviewIssues(state.vouchers.at(-1)!)).toEqual([])
    expect(closing('a-6001')).toBe(0)
    expect(closing('a-6602')).toBe(0)
    expect(check().can_close).toBe(true)
    expect(close()).toMatchObject({ status: 'closed' })
    expect(send('GET', '/periods/current')).toMatchObject({ id: '2026-07' })
    expect(closing('a-1002', '2026-07')).toBe(closing('a-1002'))
    rejected(() => send('POST', draft + '/reverse'), /结账/)
    expect(send('POST', '/periods/2026-06/reopen')).toMatchObject({ status: 'open' })
    rejected(() => send('POST', '/periods/2026-07/close'), /前期/)
  })

  it('validates opening balances before replacing an unused first period', () => {
    state.role = 'finance_manager'
    state.periods = [state.periods[0]]
    state.vouchers = []
    const route = '/periods/2026-06/opening-balances'
    const entries = [{ account_id: 'a-1002', opening_debit: '2.03', opening_credit: '0' }]
    rejected(() => send('PUT', route, { entries }), /不平衡/)
    entries.push({ account_id: 'a-4001', opening_debit: '0', opening_credit: '2.03' })
    expect(send('PUT', route, { entries })).toMatchObject({ total_debit: '2.03', total_credit: '2.03' })
    expect(closing('a-1002')).toBe(203)
  })
})

describe('document and catalog flows', () => {
  it('previews only built-in samples, verifies dates, links and releases a corrected document', () => {
    const doc = '/original-documents/sample-1'
    rejected(() => send('POST', '/original-documents/upload', new FormData()), /上传/)
    expect(send('GET', doc + '/file')).toBeInstanceOf(Blob)
    expect(send('POST', doc + '/recognize')).toMatchObject({ total_amount: '580.00' })
    send('PUT', doc, { summary: '校对后摘要' })
    const input = { period_id: june, issue_date: '2026-06-21', voucher_date: '2026-06-22' }
    rejected(() => send('POST', doc + '/create-voucher-draft', input), /凭证日期/)
    const result = send<{ voucher_id: string }>('POST', doc + '/create-voucher-draft',
      { ...input, confirm_date_change: true })
    expect(send('GET', '/original-documents', null, { voucher_id: result.voucher_id })).toMatchObject({ total: 1 })
    expect(send('GET', '/vouchers/' + result.voucher_id)).toMatchObject({ source: 'document', linked_document_ids: ['sample-1'] })
    rejected(() => send('DELETE', doc), /关联/)
    send('DELETE', '/vouchers/' + result.voucher_id)
    expect(send('GET', doc)).toMatchObject({ status: 'needs_review', voucher_id: null })
    expect(send('POST', doc + '/link-voucher', { voucher_id: 'seed-2026-06-19' }))
      .toMatchObject({ status: 'voucher_created' })
    rejected(() => send('POST', doc + '/recognize'), /关联/)
  })

  it('preserves the chart references of independent cash and bank journals', () => {
    state.role = 'finance_manager'
    for (const [i, prefix] of ['cash:', 'bank:'].entries()) {
      const { id } = send<{ id: string }>('POST', '/accounts', {
        code: '109' + i, name: '备用金', type: 'asset', dc_type: 'D', is_cash: true,
      })
      state.extras[prefix + id] = { rows: [{ amount: '1.00' }] }
      rejected(() => send('DELETE', '/accounts/' + id), /日记账/)
      rejected(() => send('PUT', '/accounts/' + id, { is_cash: false }), /核算方式/)
    }
  })

  it('supports templates, account hierarchy and auxiliary archives without touching seeded records', () => {
    const input = { name: '其他费用', code: '6699', type: 'expense', dc_type: 'D' }
    rejected(() => send('POST', '/accounts', input), /权限/)
    state.role = 'finance_manager'
    const parent = send<{ id: string }>('POST', '/accounts', input)
    const child = send<{ id: string }>('POST', '/accounts', { ...input, code: '669901', parent_id: parent.id })
    expect(send('GET', '/accounts/tree')).toMatchObject({
      accounts: expect.arrayContaining([expect.objectContaining({
        id: parent.id, children: [expect.objectContaining({ id: child.id })],
      })]),
    })
    rejected(() => send('DELETE', '/accounts/' + parent.id), /下级/)
    const template = send<{ id: string }>('POST', '/voucher-templates', {
      name: '登记其他费用',
      entries: [{ account_id: '669901', dc_side: 'debit' }, { account_id: '1002', dc_side: 'credit' }],
    })
    rejected(() => send('DELETE', '/accounts/' + child.id), /模板/)
    send('DELETE', '/voucher-templates/' + template.id)
    send('DELETE', '/accounts/' + child.id)
    send('DELETE', '/accounts/' + parent.id)
    const path = '/auxiliaries/projects'
    const item = send<{ id: string }>('POST', path, { code: 'P004', name: '演示项目' })
    expect(send('PUT', path + '/' + item.id, { name: '项目测试' })).toMatchObject({ name: '项目测试' })
    send('DELETE', path + '/' + item.id)
    rejected(() => send('DELETE', '/auxiliaries/counterparties/entity-C001'), /使用/)
  })
})
