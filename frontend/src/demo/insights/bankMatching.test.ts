import { expect, it } from 'vitest'
import type { Pair, ReconData } from '@/features/cashier/reconciliation'
import type { JournalData } from '@/features/cashier/journal'
import { createDemoState } from '../ledger'
import { handleInsights } from './index'

const scope = { account_id: 'a-1002', period_id: '2026-06' }
const row = { summary: '采购', credit: '1000', date: '2026-06-27' }

function setup() {
  const state = createDemoState()
  state.role = 'finance_manager'
  const voucher = state.vouchers.find(v => v.status === 'draft')!
  voucher.status = 'posted'
  const entry = voucher.entries.find(e => e.account_id === scope.account_id)!
  const call = (path: string, body = {}) => handleInsights(state, { method: 'POST', path, params: {}, body: { ...scope, ...body } })
  const add = (...rows: object[]) => call('/bank-journals/import', { rows })
  const journal = () => handleInsights(state, {
    method: 'GET', path: '/bank-journals', params: scope, body: null,
  }) as JournalData
  const run = (verb = '', body: Partial<Pair> = {}) => call('/bank-reconcile' + verb, body) as ReconData
  return { state, voucher, entry, call, add, journal, run }
}

it('rechecks both sides of an automatic match when a second bank item arrives', () => {
  const { state, add, run, entry, journal } = setup()
  const original = structuredClone(state.vouchers)
  add(row)
  const result = run()
  expect(result.matched.find(m => m.source === 'auto')).toMatchObject({
    voucher_entry_id: entry.id, direction: 'credit', amount: '1000.00', row_number: entry.row_number,
  })
  expect(run().history).toEqual(result.history)
  add({ ...row, date: '2026-06-30', summary: '第二笔采购' })
  const review = run()
  expect(review.voucher_only).toMatchObject([{ ambiguous: true, id: entry.id }])
  expect(review.bank_only).toMatchObject([{ ambiguous: true }, { ambiguous: true }])
  expect(review.history[0]).toMatchObject({ action: 'unmatch', source: 'auto', release_reason: 'refresh' })
  const ids = { bank_entry_id: review.bank_only[1].id, voucher_entry_id: entry.id }
  const confirmed = run('/match', ids)
  expect(confirmed.history[0]).toMatchObject({ action: 'match', source: 'manual', operator: '演示财务主管', ...ids })
  expect(journal().rows.find(r => r.id === ids.bank_entry_id)?.voucher_no).toEqual(confirmed.history[0].voucher_no)
  expect(() => run('/match', ids)).toThrow('已匹配')
  state.extras = JSON.parse(JSON.stringify(state.extras))
  expect(run().matched).toEqual(confirmed.matched)
  const removed = run('/unmatch', ids)
  expect(removed.history[0]).toMatchObject({ action: 'unmatch', release_reason: 'manual', ...ids })
  expect(removed.bank_only.find(r => r.id === ids.bank_entry_id)?.auto_blocked).toBe(true)
  expect(removed.voucher_only[0].auto_blocked).toBe(true)
  expect(journal().rows.find(r => r.id === ids.bank_entry_id)?.voucher_no).toBeNull()
  expect(() => run('/unmatch', ids)).toThrow('变更')
  expect(run()).toEqual(removed)
  expect(run('/match', ids).voucher_only).toHaveLength(0)
  expect(state.vouchers).toEqual(original)
})

it('leaves one bank transaction with two candidate entries for review and respects import links', () => {
  const { state, entry, voucher, run, add } = setup()
  const extra = structuredClone(voucher)
  extra.id = 'extra'
  extra.voucher_no = '记-2026-06-020'
  extra.entries.forEach(e => { e.id = 'extra-' + e.id })
  state.vouchers.push(extra)
  add(row)
  const review = run()
  expect(review.bank_only).toMatchObject([{ ambiguous: true }])
  expect(review.voucher_only).toMatchObject([{ ambiguous: true }, { ambiguous: true }])
  add({ ...row, voucher_no: extra.voucher_no, date: '2026-06-05' })
  const resolved = run()
  expect(resolved.matched).toContainEqual(expect.objectContaining({ voucher_entry_id: entry.id, source: 'auto' }))
  const imported = resolved.matched.find(m => m.voucher_no === extra.voucher_no)!
  expect(imported.source).toBe('import')
  const after = run('/unmatch', { bank_entry_id: imported.bank_entry_id, voucher_entry_id: imported.voucher_entry_id })
  expect(after.bank_only).toMatchObject([{ auto_blocked: true }])
})

it('permits a manual choice outside three days while enforcing scope, direction and access', () => {
  const { state, entry, add, run, call } = setup()
  add({ ...row, date: '2026-06-26' }, { ...row, date: '2026-06-30', credit: '0', debit: '1000' })
  const result = run()
  expect(result.bank_only).toMatchObject([{ ambiguous: false }, { ambiguous: false }])
  const ids = { bank_entry_id: result.bank_only[0].id, voucher_entry_id: entry.id }
  expect(() => run('/match', { ...ids, bank_entry_id: result.bank_only[1].id })).toThrow('同方向')
  expect(() => call('/bank-reconcile/match', { ...ids, account_id: 'a-1001' })).toThrow('本期本科目')
  expect(() => call('/bank-reconcile/match', { ...ids, period_id: '2026-05' })).toThrow('已结账')
  expect(run('/match', ids).voucher_only).toHaveLength(0)
  state.role = 'finance_staff'
  expect(() => run('/unmatch', ids)).toThrow('权限')
  state.role = 'finance_manager'
  state.periods[0].status = 'closed'
  const frozen = structuredClone(state)
  expect(run().can_edit).toBe(false)
  expect(() => run('/unmatch', ids)).toThrow('已结账')
  expect(state).toEqual(frozen)
})

it('validates each bank balance atomically and rejects duplicate statement lines even after confirmation', () => {
  const { state, journal, add } = setup()
  const before = structuredClone(state)
  const date = '2026-06-30'
  const closing = Math.round(Number(journal().closing_balance))
  const first = { ...row, date, statement_balance: String(closing - 1000) }
  const second = { ...first, summary: '其他', statement_balance: String(closing - 1999) }
  expect(() => add(first, second)).toThrow('第2行银行余额')
  expect(state).toEqual(before)
  expect(add(first)).toEqual({ imported: 1 })
  expect(() => add({ ...first, confirmed_matches: 1 })).toThrow('余额与已有流水重复')
  const similar = { ...first, statement_balance: String(closing - 2000) }
  expect(() => add(similar)).toThrow('相似')
  expect(add({ ...similar, confirmed_matches: 1 })).toEqual({ imported: 1 })
  expect(() => add({ ...similar, statement_balance: String(closing - 3000), confirmed_matches: 1 })).toThrow('相似')
})

it('keeps an older voucher reference pending until the user picks its exact line', () => {
  const { add, run, entry, voucher } = setup()
  add({ ...row, voucher_no: voucher.voucher_no })
  voucher.entries.push({ ...entry, id: 'alternate', row_number: entry.row_number + 1 })
  add({ ...row, summary: '其他采购' })
  const review = run()
  expect(review.voucher_only.map(e => e.reserved_voucher_id)).toEqual([voucher.id, voucher.id])
  expect(review.bank_only[0].reserved_voucher_id).toBe(voucher.id)
  const ids = { bank_entry_id: review.bank_only[0].id, voucher_entry_id: 'alternate' }
  expect(() => run('/match', { ...ids, bank_entry_id: review.bank_only[1].id })).toThrow('指定的凭证')
  run('/match', ids)
  expect(run().matched).toContainEqual(expect.objectContaining({ ...ids, source: 'manual' }))
})

it('rejects an import voucher number that identifies more than one available entry', () => {
  const { add, run, entry, voucher } = setup()
  voucher.entries.push({ ...entry, id: 'another-line', row_number: entry.row_number + 1 })
  expect(() => add({ ...row, voucher_no: voucher.voucher_no })).toThrow('多条可匹配分录')
  add(row)
  const review = run()
  expect(review.bank_only).toMatchObject([{ ambiguous: true }])
  const ids = { bank_entry_id: review.bank_only[0].id, voucher_entry_id: 'another-line' }
  run('/match', ids)
  expect(run().matched).toContainEqual(expect.objectContaining({ ...ids, source: 'manual' }))
  add({ ...row, summary: '补记', voucher_no: voucher.voucher_no })
  expect(run().matched).toContainEqual(expect.objectContaining({ voucher_entry_id: entry.id, source: 'import' }))
})
