import { afterEach, beforeAll, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import api from '@/lib/api'
import BankReconcile from './BankReconcile'

beforeAll(() => {
  if (!HTMLDialogElement.prototype.showModal) {
    HTMLDialogElement.prototype.showModal = function () { this.open = true }
    HTMLDialogElement.prototype.close = function () { this.open = false }
  }
})
afterEach(() => { vi.restoreAllMocks() })

const bank = {
  date: '2026-06-01', amount: '1000', direction: 'credit', id: 'b1',
  summary: '采购付款', serial_no: 'NO123', counterparty: '演示文具店', ambiguous: true,
}
const entry = {
  id: 'v1', date: '2026-06-20', amount: '1000.00', direction: 'credit',
  row_number: 2, summary: '办公文具', voucher_no: '记-001',
}
const review = {
  matched: [], bank_only: [bank], voucher_only: [
    entry, { ...entry, id: 'v2', row_number: 3 },
    { ...entry, id: 'wrong-side', direction: 'debit' }, { ...entry, id: 'wrong-amount', amount: '1000.01' },
  ], bank_balance: '-1000', voucher_balance: '-2000.01', reconciled_balance: '-1000.01',
}
const ids = { bank_entry_id: bank.id, voucher_entry_id: 'v2' }
const pair = {
  ...ids, source: 'manual', date: bank.date, amount: '1000.00', direction: 'credit', description: bank.summary,
  voucher_no: entry.voucher_no, row_number: 3, voucher_date: entry.date, voucher_summary: entry.summary,
}
const saved = {
  ...review, matched: [pair], bank_only: [], voucher_only: [],
  history: [{ ...pair, operator: '财务主管王', action: 'match', created_at: '2026-06-30T04:30:00Z' }],
}

function open() {
  const client = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity } } })
  client.setQueryData(['periods'], { periods: [
    { id: 'june', year: 2026, month: 6, status: 'open' },
    { id: 'may', year: 2026, month: 5, status: 'closed' },
  ] })
  client.setQueryData(['accounts', 'tree', true], [
    { id: 'funds', code: '1002', name: '银行存款', children: [], is_cash: true },
  ])
  render(<QueryClientProvider client={client}><BankReconcile /></QueryClientProvider>)
  fireEvent.click(screen.getByText('选择现金或银行科目'))
  fireEvent.click(screen.getByText('银行存款'))
  fireEvent.change(screen.getByLabelText('会计期间'), { target: { value: 'june' } })
  fireEvent.click(screen.getByRole('button', { name: '开始对账' }))
}

it('filters eligible lines, confirms a specific line, shows history and confirms removal', async () => {
  const post = vi.spyOn(api, 'post').mockResolvedValueOnce({ data: review }).mockResolvedValueOnce({ data: saved })
    .mockResolvedValueOnce({ data: { ...review, bank_only: [{ ...bank, auto_blocked: true }] } })
  open()
  await screen.findByText('同额交易有多种匹配可能')
  fireEvent.click(screen.getByRole('button', { name: '手动匹配 (2)' }))
  const dialog = within(screen.getByRole('dialog'))
  expect(dialog.getByRole('button', { name: '确认匹配' })).toBeDisabled()
  expect(dialog.getAllByRole('radio')).toHaveLength(2)
  expect(dialog.getAllByText(/相差 19 天/)).toHaveLength(2)
  fireEvent.click(dialog.getByRole('radio', { name: /第 3 行/ }))
  fireEvent.click(dialog.getByRole('button', { name: '确认匹配' }))
  await screen.findByText('手动匹配已保存。')
  const body = { account_id: 'funds', period_id: 'june', ...ids }
  expect(post).toHaveBeenLastCalledWith('/bank-reconcile/match', body)
  fireEvent.click(screen.getByText(/操作记录/))
  expect(screen.getByText(/财务主管王/)).toBeVisible()
  fireEvent.click(screen.getByRole('button', { name: '解除匹配' }))
  fireEvent.click(screen.getByRole('button', { name: '取消' }))
  expect(post).toHaveBeenCalledTimes(2)
  fireEvent.click(screen.getByRole('button', { name: '解除匹配' }))
  fireEvent.click(screen.getByRole('button', { name: '确认解除匹配' }))
  await screen.findByText('已解除 · 需手动匹配')
  expect(post).toHaveBeenLastCalledWith('/bank-reconcile/unmatch', body)
})

it('displays a conflict and requires a fresh reconciliation before retrying', async () => {
  vi.spyOn(api, 'post').mockResolvedValueOnce({ data: saved }).mockRejectedValueOnce({
    isAxiosError: true, response: { data: { error: { message: '匹配已失效' } } },
  })
  open()
  fireEvent.click(await screen.findByRole('button', { name: '解除匹配' }))
  fireEvent.click(screen.getByRole('button', { name: '确认解除匹配' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('匹配已失效')
  expect(screen.getByRole('button', { name: '确认解除匹配' })).toBeDisabled()
  fireEvent.click(screen.getByRole('button', { name: '返回' }))
  expect(screen.queryByRole('button', { name: '解除匹配' })).toBeNull()
  expect(screen.getByRole('button', { name: '开始对账' })).toBeEnabled()
})

it('keeps disabled accounts and closed months read only', async () => {
  vi.spyOn(api, 'post').mockResolvedValueOnce({ data: { ...saved, can_edit: false } }).mockResolvedValueOnce({ data: saved })
  open()
  await screen.findByText('本期已匹配流水 (1 笔)')
  expect(screen.queryByRole('button', { name: '解除匹配' })).toBeNull()
  fireEvent.change(screen.getByLabelText('会计期间'), { target: { value: 'may' } })
  fireEvent.click(screen.getByRole('button', { name: '开始对账' }))
  await screen.findByText('本期已匹配流水 (1 笔)')
  expect(screen.queryByRole('button', { name: '解除匹配' })).toBeNull()
})
