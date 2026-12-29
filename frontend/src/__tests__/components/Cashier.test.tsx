import { afterEach, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import CashJournal from '@/features/cashier/CashJournal'
import BankJournal from '@/features/cashier/BankJournal'
import BankReconcile from '@/features/cashier/BankReconcile'
import api from '@/lib/api'

afterEach(() => { vi.restoreAllMocks() })

function open(Page: typeof CashJournal) {
  const client = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity } } })
  client.setQueryData(['periods'], { periods: [
    { id: 'june', year: 2026, month: 6, status: 'open' },
    { id: 'may', year: 2026, month: 5, status: 'closed' },
  ] })
  client.setQueryData(Page === BankReconcile ? ['accounts', 'tree', true] : ['accounts', 'tree'], [
    { id: 'funds', code: '100201', name: '银行存款', children: [], is_cash: true },
  ])
  vi.spyOn(api, 'get').mockResolvedValue({ data: {
    opening_balance: '300.00', can_set_opening: true,
    rows: [{ id: '1', date: '2026-06-01', summary: '收款', debit: '1.00', credit: '0', balance: '1', voucher_no: null }],
  } })
  render(<QueryClientProvider client={client}><Page /></QueryClientProvider>)
  fireEvent.click(screen.getByText('选择现金或银行科目'))
  fireEvent.click(screen.getByText('银行存款'))
  fireEvent.change(screen.getByLabelText('会计期间'), { target: { value: 'june' } })
}

it('shows unlinked cash rows and sends exact amounts with an optional voucher number', async () => {
  const post = vi.spyOn(api, 'post').mockResolvedValue({ data: {} })
  open(CashJournal)
  expect(await screen.findByText('未关联')).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: '录入' }))
  fireEvent.change(screen.getByLabelText('实际现金期初'), { target: { value: '0' } })
  fireEvent.change(screen.getByLabelText('摘要'), { target: { value: '付款' } })
  fireEvent.change(screen.getByLabelText('贷方金额'), { target: { value: '13.35' } })
  fireEvent.change(screen.getByLabelText('凭证号（可选）'), { target: { value: 'JZ-123' } })
  fireEvent.click(screen.getByRole('button', { name: '保存' }))
  await waitFor(() => expect(post).toHaveBeenCalledWith('/cash-journals', expect.objectContaining({
    account_id: 'funds', opening_balance: '0', voucher_no: 'JZ-123', debit: '0', credit: '13.35',
  }), { params: { period_id: 'june' } }))
})

it('blocks closed-period imports and submits valid bank JSON only', async () => {
  const post = vi.spyOn(api, 'post').mockResolvedValue({ data: { imported: 1 } })
  open(BankJournal)
  const period = screen.getByLabelText('会计期间')
  fireEvent.change(period, { target: { value: 'may' } })
  expect(screen.getByRole('button', { name: '导入流水' })).toBeDisabled()
  fireEvent.change(period, { target: { value: 'june' } })
  fireEvent.click(screen.getByRole('button', { name: '导入流水' }))
  const rows = [{ date: '2026-06-03', summary: '收款', debit: '10.01' }]
  fireEvent.change(screen.getByLabelText('流水 JSON'), { target: { value: JSON.stringify(rows) } })
  fireEvent.click(screen.getByRole('button', { name: '确认导入' }))
  expect(await screen.findByText('已导入 1 条流水')).toBeInTheDocument()
  expect(post).toHaveBeenCalledWith('/bank-journals/import', { account_id: 'funds', period_id: 'june', rows })
})

it('clears a reconciliation result when switching periods', async () => {
  vi.spyOn(api, 'post').mockResolvedValue({ data: {
    matched: [], bank_only: [], voucher_only: [],
    bank_balance: '0', voucher_balance: '500', reconciled_balance: '500',
  } })
  open(BankReconcile)
  fireEvent.click(screen.getByRole('button', { name: '开始对账' }))
  expect(await screen.findByText('差额（企业减银行）')).toBeInTheDocument()
  fireEvent.change(screen.getByLabelText('会计期间'), { target: { value: 'may' } })
  expect(screen.queryByText('差额（企业减银行）')).not.toBeInTheDocument()
})

it('confirms only the reviewed ambiguous bank row and never overrides a serial conflict', async () => {
  const post = vi.spyOn(api, 'post').mockRejectedValueOnce({
    isAxiosError: true, response: { data: { error: {
      code: 'BANK_REVIEW_REQUIRED', detail: { row: 2, matches: 1 }, message: '第2行疑似重复',
    } } },
  }).mockRejectedValueOnce({
    isAxiosError: true, response: { data: { error: {
      code: 'BANK_SERIAL_CONFLICT', message: '流水号已存在',
    } } },
  })
  open(BankJournal)
  fireEvent.click(screen.getByRole('button', { name: '导入流水' }))
  const row = { date: '2026-06-09', summary: '收款', debit: '500.00' }
  const input = screen.getByLabelText('流水 JSON')
  fireEvent.change(input, { target: { value: JSON.stringify([row, row]) } })
  fireEvent.click(screen.getByRole('button', { name: '确认导入' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('第2行疑似重复')
  fireEvent.click(screen.getByRole('button', { name: /已核实第2行为不同交易/ }))
  expect(await screen.findByText('流水号已存在')).toBeInTheDocument()
  expect(post).toHaveBeenLastCalledWith('/bank-journals/import', {
    account_id: 'funds', period_id: 'june', rows: [row, { ...row, confirmed_matches: 1 }],
  })
  expect(screen.queryByRole('button', { name: /已核实/ })).not.toBeInTheDocument()
  fireEvent.change(input, { target: { value: JSON.stringify([row]) } })
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
})

it('submits the actual statement opening separately from bank movements', async () => {
  const post = vi.spyOn(api, 'post').mockResolvedValue({ data: { imported: 1 } })
  open(BankJournal)
  await screen.findByText('未关联')
  fireEvent.click(screen.getByRole('button', { name: '导入流水' }))
  const rows = [{ date: '2026-06-09', summary: '收款', debit: '200' }]
  fireEvent.change(screen.getByLabelText('银行对账单期初'), { target: { value: '950.00' } })
  fireEvent.change(screen.getByLabelText('流水 JSON'), { target: { value: JSON.stringify(rows) } })
  fireEvent.click(screen.getByRole('button', { name: '确认导入' }))
  await waitFor(() => expect(post).toHaveBeenCalledWith('/bank-journals/import', {
    account_id: 'funds', period_id: 'june', opening_balance: '950.00', rows,
  }))
})

it('distinguishes a balance discrepancy from completely matched movements', async () => {
  vi.spyOn(api, 'post').mockResolvedValue({ data: {
    matched: [{ bank_entry_id: '1', date: '2026-06-09', description: '收款', amount: '200' }],
    bank_only: [], voucher_only: [], bank_balance: '200', voucher_balance: '200', reconciled_balance: '0',
    bank_opening: '950', voucher_opening: '1000', opening_difference: '50',
    bank_closing: '1150', voucher_closing: '1200', closing_difference: '50',
  } })
  open(BankReconcile)
  fireEvent.click(screen.getByRole('button', { name: '开始对账' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('余额存在差额')
  expect(screen.getByText('本期已匹配流水 (1 笔)')).toBeInTheDocument()
  expect(screen.getByText('1,150.00')).toBeInTheDocument()
  expect(screen.getByText('1,200.00')).toBeInTheDocument()
  expect(screen.getAllByText('50.00')).toHaveLength(2)
})
