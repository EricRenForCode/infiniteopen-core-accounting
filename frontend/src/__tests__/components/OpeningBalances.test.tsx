import { afterEach, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import OpeningBalances from '@/features/period/OpeningBalances'
import api from '@/lib/api'
import { useUserStore } from '@/stores/userStore'

const period = { id: 'may', year: 2026, month: 5, status: 'open' }
const view = {
  period,
  editable: true,
  rows: [
    { account_id: 'cash', code: '1001', name: '现金', is_leaf: true, opening_debit: '100.00', opening_credit: '0.00' },
    { account_id: 'bank', code: '1002', name: '银行', is_leaf: true, opening_debit: '0.00', opening_credit: '0.00' },
    { account_id: 'capital', code: '4001', name: '资本', is_leaf: true, opening_debit: '0.00', opening_credit: '100.00' },
  ],
  total_debit: '100.00',
  total_credit: '100.00',
  is_balanced: true,
}

afterEach(() => {
  vi.restoreAllMocks()
  useUserStore.setState(useUserStore.getInitialState())
})

function show(overrides = {}) {
  useUserStore.setState({ permissions: new Set(['account:manage']) })
  const client = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity } } })
  client.setQueryData(['periods'], { periods: [period] })
  client.setQueryData(['opening-balances', period.id], { ...view, ...overrides })
  client.setQueryData(['opening-balances', 'june'], {})
  client.setQueryData(['period-check', period.id], {})
  render(<QueryClientProvider client={client}><OpeningBalances /></QueryClientProvider>)
  return client
}

function change(label: string, value: string) {
  fireEvent.change(screen.getByLabelText(label), { target: { value } })
}

it('omits cleared rows, keeps unedited amounts and invalidates affected periods', async () => {
  const client = show()
  const rows = view.rows.map((row) => ({
    ...row, opening_debit: row.account_id === 'bank' ? '100.00' : '0.00',
  }))
  const put = vi.spyOn(api, 'put').mockResolvedValue({ data: { ...view, rows } })
  change('现金期初借方', '')
  change('银行期初借方', '99.99')
  const save = screen.getByRole('button', { name: '保存期初余额' })
  expect(save).toBeDisabled()
  change('银行期初借方', '100.00')
  fireEvent.click(save)
  expect(await screen.findByText('期初余额已保存')).toBeInTheDocument()
  expect(put).toHaveBeenCalledWith('/periods/may/opening-balances', { entries: [
    { account_id: 'bank', opening_debit: '100.00', opening_credit: '0.00' },
    { account_id: 'capital', opening_debit: '0.00', opening_credit: '100.00' },
  ] })
  expect(screen.getByLabelText('现金期初借方')).toHaveValue('')
  expect(screen.getByLabelText('银行期初借方')).toHaveValue('100.00')
  expect(client.getQueryState(['opening-balances', 'june'])?.isInvalidated).toBe(true)
  expect(client.getQueryState(['period-check', period.id])?.isInvalidated).toBe(true)
})

it('sends an explicit empty list when all rows are cleared and explains conflicts', async () => {
  show()
  const reason = '本期已有记账记录，期初余额不可再修改'
  const put = vi.spyOn(api, 'put').mockRejectedValue({ response: { data: { error: { message: reason } } } })
  change('现金期初借方', '')
  change('资本期初贷方', '')
  fireEvent.click(screen.getByRole('button', { name: '保存期初余额' }))
  await waitFor(() => expect(put).toHaveBeenCalledWith('/periods/may/opening-balances', { entries: [] }))
  expect(await screen.findByText(reason)).toBeInTheDocument()
  expect(screen.queryByText('期初余额已保存')).not.toBeInTheDocument()
})

it('explains why a carried opening cannot be changed', () => {
  const reason = '本期期初承接前期余额，仅账套首个期间可录入期初'
  show({ editable: false, readonly_reason: reason })
  expect(screen.getByText(reason)).toBeInTheDocument()
  expect(screen.getByLabelText('现金期初借方')).toBeDisabled()
  expect(screen.getByRole('button', { name: '保存期初余额' })).toBeDisabled()
})
