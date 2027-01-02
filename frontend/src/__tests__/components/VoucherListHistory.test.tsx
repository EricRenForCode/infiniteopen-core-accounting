import { afterEach, expect, it, vi } from 'vitest'
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import {
  createBrowserHistory, createRootRoute, createRoute, createRouter, RouterProvider,
} from '@tanstack/react-router'
import VoucherListPage from '@/features/vouchers/VoucherListPage'
import api from '@/lib/api'
import { useUserStore } from '@/stores/userStore'
import { useAppStore } from '@/stores/appStore'

const user = {
  id: 'reviewer', username: 'manager', display_name: '张经理', role_id: 'mgr', is_enabled: true,
  permissions: ['voucher:post' as const], created_at: '', updated_at: '',
}
const periods = [
  { id: 'jan', year: 2027, month: 1, status: 'open' },
  { id: 'dec', year: 2026, month: 12, status: 'closed' },
]
const row = {
  id: 'v1', voucher_no: '记-001', date: '2026-12-15', period_id: 'dec', attachments: 0,
  status: 'audited', entries: [{ summary: '货款', debit_amount: '1.00', credit_amount: '0' }],
}
let history: ReturnType<typeof createBrowserHistory>

async function show() {
  vi.spyOn(window, 'scrollTo').mockImplementation(() => {})
  window.history.replaceState(null, '', '/vouchers')
  useUserStore.getState().setUser(user)
  const get = vi.spyOn(api, 'get').mockResolvedValue({ data: { items: [row], total: 102 } })
  const client = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity, retry: false } } })
  client.setQueryData(['periods'], { periods })
  history = createBrowserHistory()
  const root = createRootRoute()
  const routeTree = root.addChildren([
    createRoute({ getParentRoute: () => root, path: '/vouchers', component: VoucherListPage }),
    createRoute({ getParentRoute: () => root, path: '/vouchers/$voucherId', component: () =>
      <button onClick={() => history.back()}>返回凭证列表</button> }),
  ])
  const router = createRouter({ routeTree, history })
  render(<QueryClientProvider client={client}><RouterProvider router={router} /></QueryClientProvider>)
  await screen.findByText('记-001')
  return get
}

afterEach(() => {
  cleanup()
  history.destroy()
  vi.restoreAllMocks()
  useAppStore.setState({ periodSelection: null })
  useUserStore.setState(useUserStore.getInitialState())
})

it.each(['凭证号', '整行'])('restores cross-year filters and pagination after opening via %s without restoring selections', async via => {
  const get = await show()
  fireEvent.change(screen.getByLabelText('查询范围'), { target: { value: '2026' } })
  fireEvent.change(screen.getByLabelText('结束日期'), { target: { value: '2027-01-10' } })
  fireEvent.change(screen.getByPlaceholderText('凭证号/摘要...'), { target: { value: '货款' } })
  fireEvent.change(screen.getByLabelText('状态'), { target: { value: 'audited' } })
  fireEvent.click(await screen.findByText('凭证号'))
  fireEvent.change(await screen.findByDisplayValue('20 条/页'), { target: { value: '50' } })
  fireEvent.click(await screen.findByRole('button', { name: '2' }))
  fireEvent.click(await screen.findByLabelText('全选本页可操作记录'))
  expect(screen.getByText('批量记账')).toBeVisible()
  const push = vi.spyOn(history, 'push')
  fireEvent.click(screen.getByText(via === '凭证号' ? '记-001' : '货款'))
  const back = await screen.findByText('返回凭证列表')
  expect(history.location.href).toBe('/vouchers/v1')
  expect(history.location.state.fromVoucherList).toBe(true)
  expect(push).toHaveBeenCalledTimes(1)
  get.mockClear()
  if (via === '凭证号') fireEvent.click(back)
  else window.history.back()
  await screen.findByText('记-001')
  expect(history.location.href).toBe('/vouchers')
  expect(screen.getByLabelText('查询范围')).toHaveDisplayValue('自定义日期')
  expect(screen.getByPlaceholderText('凭证号/摘要...')).toHaveValue('货款')
  expect(screen.getByLabelText('状态')).toHaveValue('audited')
  expect(screen.getByLabelText('全选本页可操作记录')).not.toBeChecked()
  expect(get).toHaveBeenCalledExactlyOnceWith('/vouchers', { params: {
    date_from: '2026-01-01', date_to: '2027-01-10', keyword: '货款', status: 'audited',
    sort: 'voucher_no', order: 'asc', page: 2, page_size: 50,
  } })
})

it.each(['user', 'period'])('discards saved filters when the %s changes', async change => {
  await show()
  fireEvent.change(screen.getByPlaceholderText('凭证号/摘要...'), { target: { value: '货款' } })
  fireEvent.click(await screen.findByText('记-001'))
  await screen.findByText('返回凭证列表')
  act(() => {
    if (change === 'user') useUserStore.getState().setUser({ ...user, id: 'other' })
    else useAppStore.setState({ periodSelection: { id: 'dec', userId: user.id } })
  })
  window.history.back()
  await screen.findByText('记-001')
  expect(screen.getByPlaceholderText('凭证号/摘要...')).toHaveValue('')
  expect(screen.getByLabelText('查询范围')).toHaveValue(change === 'period' ? 'dec' : 'jan')
})
