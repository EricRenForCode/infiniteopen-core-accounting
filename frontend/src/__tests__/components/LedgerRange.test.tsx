import { afterEach, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import LedgerRange from '@/features/ledgers/LedgerRange'
import { rangeIssue, totals, type Month } from '@/features/ledgers/rangeTotals'
import api from '@/lib/api'

vi.mock('@tanstack/react-router', () => ({
  Link: ({ children }: { children: React.ReactNode }) => <span>{children}</span>,
}))

const dec = { id: 'a', year: 2024, month: 12, status: 'closed' } as const
const jan = { id: 'b', year: 2025, month: 1, status: 'open' } as const
const months: Month[] = [
  { ...dec, period_id: 'a', opening: '-7.00', debit: '12.20', credit: '0.00', closing: '5.20' },
  { ...jan, period_id: 'b', opening: '5.20', debit: '-0.05', credit: '4.99', closing: '0.16' },
]
const account = { id: 'cash', code: '1001', name: '库存现金', level: 1, parent_id: null, aux_types: [] }
const data = {
  months, accounts: [{ ...account, ...totals(months) }], warning: '未结提醒', total: 51,
  entries: [{ voucher_id: 'v', voucher_no: 'TEST-21', date: '2024-12-28', row_number: 1,
    summary: '冲回', name: '库存现金', code: '1001', debit: '-0.05', credit: '0.00' }],
}

function setup(mode: 'detail' | 'balance' = 'balance') {
  const get = vi.spyOn(api, 'get').mockResolvedValue({ data })
  const onMonth = vi.fn()
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const common = { periods: [jan, dec], initial: jan, onMonth, onBack: vi.fn() }
  render(<QueryClientProvider client={client}>
    {mode === 'detail'
      ? <LedgerRange {...common} mode="detail" account={account} setAccount={vi.fn()} />
      : <LedgerRange {...common} mode="balance" />}
  </QueryClientProvider>)
  return { get, onMonth }
}
afterEach(() => { vi.restoreAllMocks() })

it('uses boundary balances, signed turnover and exact fen through a change of year', () => {
  expect(totals(months)).toEqual({ opening: '-7.00', closing: '0.16', debit: '12.15', credit: '4.99' })
  expect(totals([{ ...months[0], debit: '90071992547409.92' }, months[1]]).debit).toBe('90071992547409.87')
  expect(rangeIssue([dec, jan], '2024-12', '2025-01')).toBe('')
  expect(rangeIssue([jan], '2024-12', '2025-01')).toContain('2024年12月')
  expect(rangeIssue([dec, jan], '2025-01', '2024-12')).toContain('不能晚于')
})

it('queries a custom range, shows actual coverage and drills into a local month', async () => {
  const { get, onMonth } = setup()
  expect(screen.getByText(/未覆盖全年/)).toBeVisible()
  fireEvent.change(screen.getByLabelText('查账范围'), { target: { value: '' } })
  fireEvent.change(screen.getByLabelText('起始月份'), { target: { value: '2024-12' } })
  const table = await screen.findByRole('table', { name: '区间科目余额' })
  expect(get).toHaveBeenCalledWith('/reports/ledger-range', expect.objectContaining({
    params: expect.objectContaining({ mode: 'balance', from_period_id: 'a', to_period_id: 'b' }),
  }))
  expect(within(table).getByText('贷 7.00')).toBeVisible()
  expect(within(table).getByText('借 0.16')).toBeVisible()
  expect(screen.getByText('未结提醒')).toBeVisible()
  fireEvent.click(screen.getByLabelText('查看 2024-12 单月账簿'))
  expect(onMonth).toHaveBeenCalledWith('a')
  get.mockClear()
  fireEvent.change(screen.getByLabelText('起始月份'), { target: { value: '2024-11' } })
  expect(screen.getByRole('alert')).toHaveTextContent('2024年11月')
  expect(get).not.toHaveBeenCalled()
  expect(table).not.toBeInTheDocument()
})

it('sends the selected account, pages through entries and resets on range change', async () => {
  const { get } = setup('detail')
  expect(await screen.findByText('TEST-21')).toBeVisible()
  fireEvent.click(screen.getByRole('button', { name: '下一页' }))
  const requested = (page: number, id: string) => expect(get).toHaveBeenCalledWith(
    '/reports/ledger-range', expect.objectContaining({ params: expect.objectContaining({
      page, mode: 'detail', account_id: 'cash', from_period_id: id, to_period_id: id,
    }) }),
  )
  await waitFor(() => requested(2, 'b'))
  fireEvent.change(screen.getByLabelText('查账范围'), { target: { value: '2024' } })
  await waitFor(() => requested(1, 'a'))
})
