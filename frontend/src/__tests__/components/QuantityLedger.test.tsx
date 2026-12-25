import { beforeEach, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import QuantityLedger from '@/features/ledgers/QuantityLedger'
import VoucherForm from '@/features/vouchers/VoucherForm'

const api = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn() }))
vi.mock('@/lib/api', () => ({ default: api }))
vi.mock('@tanstack/react-router', async (original) => ({
  ...await original<typeof import('@tanstack/react-router')>(),
  useNavigate: () => vi.fn(), useSearch: () => ({}),
}))

const period = { id: 'july', year: 2026, month: 7, status: 'open' }
const stock = { id: 'stock', code: '1405', name: '库存商品', is_quantity: true }
const payable = { id: 'ap', code: '2202', name: '应付账款', is_quantity: false }
vi.mock('@/hooks/useCurrentPeriod', () => ({
  useCurrentPeriod: () => ({ periodId: period.id, currentPeriod: period, periods: [period] }),
}))

function show(view: React.ReactElement) {
  render(<QueryClientProvider client={new QueryClient()}>{view}</QueryClientProvider>)
}

beforeEach(() => {
  vi.resetAllMocks()
  api.get.mockImplementation(async (url) => {
    if (url === '/accounts/tree') return { data: { accounts: [stock, payable] } }
    if (url === '/reports/quantity-ledger/stock') return { data: {
      period, account: stock, unit: '件', rows: [],
      opening_quantity: '10.0000', opening_amount: '1000.00',
      closing_quantity: '10.0000', closing_amount: '1000.00',
      total_quantity_in: '0', total_amount_in: '0', total_quantity_out: '0', total_amount_out: '0',
    } }
    throw new Error(url)
  })
})

it('shows inherited balances in a period without movements', async () => {
  show(<QuantityLedger />)
  fireEvent.click(screen.getByRole('button', { name: /选择数量核算科目/ }))
  fireEvent.click(await screen.findByRole('button', { name: /库存商品/ }))
  expect(await screen.findByText('本期无发生额')).toBeVisible()
  expect(screen.getAllByText('10.0000')).toHaveLength(2)
  expect(screen.getAllByText('1,000.00')).toHaveLength(2)
})

it('requires quantity on inventory only and submits quantity and price as decimal strings', async () => {
  api.post.mockResolvedValue({ data: { id: 'v1', status: 'draft' } })
  show(<VoucherForm />)
  for (const name of [/库存商品/, /应付账款/]) {
    fireEvent.click(screen.getAllByRole('button', { name: /选择科目/ })[0])
    fireEvent.click(await screen.findByRole('button', { name }))
  }
  expect(screen.queryByLabelText('第 2 行数量')).toBeNull()
  for (const input of screen.getAllByPlaceholderText('请输入摘要')) {
    fireEvent.change(input, { target: { value: '采购' } })
  }
  for (const label of ['第 1 行借方金额', '第 2 行贷方金额']) {
    fireEvent.change(screen.getByLabelText(label), { target: { value: '250' } })
  }
  fireEvent.click(screen.getByRole('button', { name: '保存草稿' }))
  expect(screen.getByText('第 1 行请填写正数数量')).toBeVisible()
  expect(api.post).not.toHaveBeenCalled()
  fireEvent.change(screen.getByLabelText('第 1 行数量'), { target: { value: '2.5000' } })
  fireEvent.change(screen.getByLabelText('第 1 行单价'), { target: { value: '100' } })
  fireEvent.click(screen.getByRole('button', { name: '保存草稿' }))
  await waitFor(() => expect(api.post).toHaveBeenCalledWith('/vouchers', expect.objectContaining({
    entries: expect.arrayContaining([expect.objectContaining({ account_id: 'stock', quantity: '2.5000', price: '100' })]),
  })))
})
