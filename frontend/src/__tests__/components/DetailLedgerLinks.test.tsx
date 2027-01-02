import { afterEach, expect, it, vi } from 'vitest'
import { fireEvent, render, screen } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import {
  createMemoryHistory, createRootRoute, createRoute, createRouter, RouterProvider,
} from '@tanstack/react-router'
import DetailLedger from '@/features/ledgers/DetailLedger'
import api from '@/lib/api'
import { useAppStore } from '@/stores/appStore'

const jan = { id: 'jan', year: 2027, month: 1, status: 'open' }
const dec = { id: 'dec', year: 2026, month: 12, status: 'closed' }
const account = { id: 'ar', code: '1122', name: '应收账款', is_enabled: false, aux_types: [] }
const row = { voucher_no: '记-001', account_code: account.code, summary: '收款', debit: '0.00', credit: '8.00' }

function mount(period = dec.id) {
  vi.spyOn(window, 'scrollTo').mockImplementation(() => {})
  const get = vi.spyOn(api, 'get').mockImplementation(async (url, config) => {
    if (url === '/reports/detail-ledger/ar') {
      const month = config?.params.period_id === dec.id ? dec : jan
      return { data: { account, period: month, rows: [{
        ...row, date: month === dec ? '2026-12-08' : '2027-01-08', voucher_id: month.id + '-voucher',
      }] } }
    }
    if (url === '/reports/ledger-range') {
      return { data: {
        months: [{ ...dec, period_id: 'dec', opening: '8.00', closing: '0', debit: '0', credit: '8' }],
        entries: [{ ...row, date: '2026-12-08', voucher_id: 'dec-voucher', row_number: 1 }], total: 1,
      } }
    }
    throw new Error('Unexpected request: ' + url)
  })
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: Infinity } } })
  client.setQueryData(['periods'], { periods: [jan, dec] })
  client.setQueryData(['accounts', 'tree', true], [{ ...account, children: [] }])
  const root = createRootRoute()
  const routeTree = root.addChildren([
    createRoute({ getParentRoute: () => root, path: '/ledgers/detail',
      component: () => <DetailLedger initialAccountId={account.id} initialPeriodId={period} /> }),
    createRoute({ getParentRoute: () => root, path: '/vouchers/$voucherId' }),
  ])
  const router = createRouter({ routeTree, history: createMemoryHistory({ initialEntries: ['/ledgers/detail'] }) })
  render(<QueryClientProvider client={client}><RouterProvider router={router} /></QueryClientProvider>)
  return get
}

afterEach(() => {
  useAppStore.setState({ periodSelection: null })
  vi.restoreAllMocks()
})

it('pins the voucher month, carries its account into cross-period lookup and resolves duplicate numbers by ID', async () => {
  const get = mount()
  const link = await screen.findByRole('link', { name: '记-001' })
  expect(link).toHaveAttribute('href', '/vouchers/dec-voucher')
  expect(link).toHaveAttribute('target', '_blank')
  expect(screen.getByLabelText('账簿期间')).toHaveValue('dec')
  expect(screen.getByText('应收账款（已停用）')).toBeVisible()
  expect(get).toHaveBeenCalledWith('/reports/detail-ledger/ar', { params: { period_id: 'dec' } })
  fireEvent.click(screen.getByRole('button', { name: '跨期查询' }))
  expect(await screen.findByRole('link', { name: '记-001' })).toHaveAttribute('href', '/vouchers/dec-voucher')
  expect(get).toHaveBeenCalledWith('/reports/ledger-range', expect.objectContaining({
    params: expect.objectContaining({ account_id: 'ar', from_period_id: 'dec', to_period_id: 'dec' }),
  }))
  fireEvent.click(screen.getByRole('button', { name: '返回单月' }))
  fireEvent.click(screen.getByRole('button', { name: '返回工作期间' }))
  expect(await screen.findByRole('link', { name: '记-001' })).toHaveAttribute('href', '/vouchers/jan-voucher')
  expect(useAppStore.getState().periodSelection).toBeNull()
})

it('never substitutes the working month for a missing voucher period', async () => {
  const get = mount('missing')
  expect(await screen.findByRole('alert')).toHaveTextContent('凭证所属期间不存在')
  expect(get).not.toHaveBeenCalled()
  fireEvent.click(screen.getByRole('button', { name: '返回工作期间' }))
  expect(await screen.findByRole('link', { name: '记-001' })).toHaveAttribute('href', '/vouchers/jan-voucher')
})
