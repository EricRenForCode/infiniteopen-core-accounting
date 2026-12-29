import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import {
  createMemoryHistory, createRootRoute, createRoute, createRouter, RouterProvider,
} from '@tanstack/react-router'
import PeriodManage from '@/features/admin/PeriodManage'
import CarryForwardPage from '@/features/period/CarryForward'
import api from '@/lib/api'
import { useUserStore } from '@/stores/userStore'
import type { Period } from '@/types/period'

const period: Period = { id: 'dec', year: 2026, month: 12, status: 'open' }
vi.mock('@/hooks/useCurrentPeriod', () => ({
  useCurrentPeriod: () => ({ currentPeriod: period, isLoading: false }),
}))

function mount(path: string) {
  const client = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity, retry: false } } })
  client.setQueryData(['periods'], { periods: [period] })
  client.setQueryData(['carry-templates'], [])
  const root = createRootRoute()
  const routeTree = root.addChildren([
    createRoute({ getParentRoute: () => root, path: '/admin/periods', component: PeriodManage }),
    createRoute({ getParentRoute: () => root, path: '/period/carry-forward', component: CarryForwardPage }),
    createRoute({ getParentRoute: () => root, path: '/vouchers/new', component: () => <div>新增凭证</div> }),
  ])
  const router = createRouter({ routeTree, history: createMemoryHistory({ initialEntries: [path] }) })
  render(<QueryClientProvider client={client}><RouterProvider router={router} /></QueryClientProvider>)
}

beforeEach(() => {
  vi.spyOn(window, 'scrollTo').mockImplementation(() => {})
  useUserStore.setState({ permissions: new Set(['period:close', 'report:read', 'voucher:create']) })
})

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
  useUserStore.setState(useUserStore.getInitialState())
})

it('warns before prepending a month and keeps the server explanation available for correction', async () => {
  const message = '账套已有期初余额或记账记录，不能在首期 2026 年 12 月之前创建期间。'
  const post = vi.spyOn(api, 'post').mockRejectedValue({ response: { data: { error: { message } } } })
  mount('/admin/periods')
  fireEvent.click(await screen.findByRole('button', { name: '创建期间' }))
  fireEvent.change(screen.getByRole('spinbutton'), { target: { value: '2026' } })
  fireEvent.change(screen.getByRole('combobox'), { target: { value: '11' } })
  expect(screen.getByText(/此月份早于账套首期/)).toBeVisible()
  fireEvent.click(screen.getByRole('button', { name: '创建' }))
  expect(await screen.findByRole('alert')).toHaveTextContent(message)
  expect(post).toHaveBeenCalledWith('/periods', { year: 2026, month: 11 })
  fireEvent.change(screen.getByRole('spinbutton'), { target: { value: '2027' } })
  expect(screen.queryByRole('alert')).toBeNull()
  expect(screen.queryByText(/此月份早于账套首期/)).toBeNull()
})

it('guides both profit and loss closing without a template and opens an unsaved voucher', async () => {
  vi.spyOn(api, 'get').mockResolvedValue({ data: {
    period_id: period.id, can_close: false, summary: { pass: 9, warn: 0, fail: 1 },
    checks: Array.from({ length: 10 }, (_, i) => ({
      id: i + 1, name: i === 6 ? '年末结转' : '其他检查', detail: '', status: i === 6 ? 'fail' : 'pass',
    })),
  } })
  const post = vi.spyOn(api, 'post').mockResolvedValue({})
  mount('/period/carry-forward')
  expect(await screen.findByText('阻止结账（1）')).toBeVisible()
  expect(screen.getByText('手工办理年末结转')).toBeVisible()
  expect(screen.getByText(/收入和费用分别制单/)).toBeVisible()
  expect(screen.getByText(/借记 4103、贷记 4104 利润分配，借方有余额时方向相反/)).toBeVisible()
  expect(screen.getByRole('link', { name: '核对科目余额表' })).toHaveAttribute('href', '/ledgers/trial-balance')
  expect(screen.queryByRole('button', { name: /执行结转/ })).toBeNull()
  fireEvent.click(screen.getByRole('link', { name: '手工录入结转凭证' }))
  expect(await screen.findByText('新增凭证')).toBeVisible()
  expect(post).not.toHaveBeenCalled()
})
