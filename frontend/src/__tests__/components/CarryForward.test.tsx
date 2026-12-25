import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import {
  createMemoryHistory, createRootRoute, createRoute, createRouter, Outlet, RouterProvider,
} from '@tanstack/react-router'
import CarryForwardPage from '@/features/period/CarryForward'
import PeriodClose from '@/features/period/PeriodClose'
import PeriodManage from '@/features/admin/PeriodManage'
import { PeriodReviewReturn } from '@/features/period/PeriodChecklist'
import { useUserStore } from '@/stores/userStore'
import api from '@/lib/api'
import type { Period, PeriodCheckResponse } from '@/types/period'

const period: Period = { id: 'june', year: 2026, month: 6, status: 'open' }
const balanced = { is_balanced: true, total_debit: '1200.00', total_credit: '1200.00', difference: '0.00' }
const assets = Array.from({ length: 5 }, (_, i) => `FA-0${i + 1} 设备${i + 1}`)

vi.mock('@/hooks/useCurrentPeriod', () => ({
  useCurrentPeriod: () => ({ currentPeriod: period, isLoading: false }),
}))

function report(blocked = false): PeriodCheckResponse {
  const names = ['未记账凭证', '未审核凭证', '折旧计提', '试算平衡', '异常科目余额',
    '银行未达账', '结转模板执行', '税金计提', '暂估清理', '期间状态']
  return {
    period_id: period.id,
    can_close: !blocked,
    summary: { pass: blocked ? 5 : 6, warn: 4, fail: blocked ? 1 : 0 },
    checks: names.map((name, i) => ({
      id: i + 1, name,
      status: i === 0 && blocked ? 'fail' : [2, 4, 7, 8].includes(i) ? 'warn' : 'pass',
      detail: i === 0 && blocked ? '有未记账凭证' : i === 2 ? '5 项资产缺少本期折旧记录' : '检查明细',
      items: i === 2 ? assets : [],
    })),
  }
}

const closePath = '/period/close'
const carryPath = '/period/carry-forward'
const adminPath = '/admin/periods'

function mount(path: string) {
  const client = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity, retry: false } } })
  client.setQueryData(['periods'], { periods: [period] })
  client.setQueryData(['carry-templates'], [{ id: 'expense', name: '费用结转', sort_order: 1 }])
  const root = createRootRoute({ component: () => <><PeriodReviewReturn /><Outlet /></> })
  const routeTree = root.addChildren([
    createRoute({ getParentRoute: () => root, path: carryPath, component: CarryForwardPage }),
    createRoute({ getParentRoute: () => root, path: closePath, component: PeriodClose }),
    createRoute({ getParentRoute: () => root, path: adminPath, component: PeriodManage }),
    createRoute({ getParentRoute: () => root, path: '/assets/list', component: () => <div>卡片管理</div> }),
  ])
  const router = createRouter({ routeTree, history: createMemoryHistory({ initialEntries: [path] }) })
  render(<QueryClientProvider client={client}><RouterProvider router={router} /></QueryClientProvider>)
}

beforeEach(() => {
  vi.spyOn(window, 'scrollTo').mockImplementation(() => {})
  // jsdom does not implement native modal methods.
  Object.defineProperties(HTMLDialogElement.prototype, {
    showModal: { configurable: true, value(this: HTMLDialogElement) { this.open = true } },
    close: { configurable: true, value(this: HTMLDialogElement) { this.open = false } },
  })
  useUserStore.setState({ permissions: new Set(['period:close', 'assets:manage', 'ledger:read']) })
})

afterEach(() => {
  cleanup()
  Reflect.deleteProperty(HTMLDialogElement.prototype, 'showModal')
  Reflect.deleteProperty(HTMLDialogElement.prototype, 'close')
  vi.restoreAllMocks()
  useUserStore.setState(useUserStore.getInitialState())
})

it('shows four warnings with asset details and rechecks on return from processing', async () => {
  const get = vi.spyOn(api, 'get').mockResolvedValueOnce({ data: report() }).mockResolvedValue({ data: report(true) })
  mount(carryPath)
  expect(await screen.findByText('无阻断项，另有 4 项待核对')).toBeVisible()
  expect(screen.queryByText(/所有检查通过/)).toBeNull()
  expect(screen.getByText('需人工核对（4）')).toBeVisible()
  expect(screen.getByText('已通过（6）')).toBeVisible()
  fireEvent.click(screen.getByText('折旧计提'))
  for (const item of assets) expect(screen.getByText(item)).toBeVisible()
  fireEvent.click(screen.getByRole('link', { name: '查看资产卡片' }))
  expect(await screen.findByText('卡片管理')).toBeVisible()
  fireEvent.click(screen.getByRole('link', { name: /返回 2026年6月期末检查并复核/ }))
  expect(await screen.findByText('阻止结账（1）')).toBeVisible()
  expect(get).toHaveBeenCalledTimes(2)
  fireEvent.click(screen.getByRole('checkbox'))
  expect(screen.getByRole('button', { name: /执行结转/ })).toBeDisabled()
})

it('confirms the period and warnings before carrying, then handles server validation and retry', async () => {
  vi.spyOn(api, 'get').mockResolvedValue({ data: report() })
  const message = '结转模板 费用结转：目标科目 1122 缺少单位辅助核算'
  const post = vi.spyOn(api, 'post').mockRejectedValue({ response: { data: { error: { message } } } })
  mount(carryPath)
  fireEvent.click(await screen.findByRole('checkbox'))
  const button = screen.getByRole('button', { name: /执行结转/ })
  await waitFor(() => expect(button).toBeEnabled())
  fireEvent.click(button)
  const dialog = within(screen.getByRole('dialog', { name: '确认2026年6月结转' }))
  expect(dialog.getByText('仍有 4 项需人工核对')).toBeVisible()
  expect(dialog.getByText(/费用结转/)).toBeVisible()
  expect(post).not.toHaveBeenCalled()
  fireEvent.click(dialog.getByRole('button', { name: /确认结转/ }))
  expect(await screen.findByText(message)).toBeVisible()
  expect(post).toHaveBeenCalledWith('/carry-forward/execute', { period_id: 'june', template_ids: ['expense'] })
  await waitFor(() => expect(button).toBeEnabled())
})

it('keeps close disabled until a complete check and explicitly confirms remaining warnings', async () => {
  const check = report()
  vi.spyOn(api, 'get').mockImplementation(async (url) => ({
    data: url.includes('trial-balance') ? balanced : check,
  }))
  const post = vi.spyOn(api, 'post').mockResolvedValue({})
  mount(closePath)
  expect(await screen.findByText('借方合计 1,200.00')).toBeVisible()
  const button = screen.getByRole('button', { name: '执行结账' })
  fireEvent.click(button)
  const dialog = within(screen.getByRole('dialog', { name: '确认2026年6月结账' }))
  expect(dialog.getAllByRole('listitem')).toHaveLength(4)
  expect(dialog.getByText(/5 项资产/)).toBeVisible()
  fireEvent.click(dialog.getByRole('button', { name: '返回核对' }))
  expect(post).not.toHaveBeenCalled()
  fireEvent.click(button)
  fireEvent.click(screen.getByRole('button', { name: /已核对，确认结账/ }))
  await waitFor(() => expect(post).toHaveBeenCalledWith('/periods/june/close'))
})

it.each([closePath, adminPath])('blocks closing from %s when trial or preflight fails', async (path) => {
  const get = vi.spyOn(api, 'get').mockRejectedValue(new Error('offline'))
  mount(path)
  if (path === adminPath) fireEvent.click(await screen.findByRole('button', { name: '结账' }))
  expect(await screen.findByText('期末检查未完成，请重新检查。')).toBeVisible()
  const button = screen.getByRole('button', { name: /执行结账|确认结账/ })
  expect(button).toBeDisabled()
  get.mockImplementation(async (url) => ({
    data: url.includes('trial-balance') ? balanced : report(true),
  }))
  fireEvent.click(screen.getByRole('button', { name: '重新检查' }))
  expect(await screen.findByText('阻止结账（1）')).toBeVisible()
  expect(screen.getByText(/有未记账凭证/)).toBeVisible()
  expect(button).toBeDisabled()
  get.mockImplementation(async (url) => ({
    data: url.includes('trial-balance') ? { ...balanced, is_balanced: false } : report(),
  }))
  fireEvent.click(screen.getByRole('button', { name: '重新检查' }))
  expect(await screen.findByText(/试算不平衡/)).toBeVisible()
  expect(button).toBeDisabled()
})

it.each([
  { ...report(), period_id: 'may' },
  { ...report(), checks: [] },
  { ...report(), summary: { pass: 10, warn: 0, fail: 0 } },
])('denies carrying on an incomplete or mismatched report', async (data) => {
  vi.spyOn(api, 'get').mockResolvedValue({ data })
  mount(carryPath)
  fireEvent.click(await screen.findByRole('checkbox'))
  expect(await screen.findByText('期末检查未完成，请重新检查。')).toBeVisible()
  expect(screen.getByRole('button', { name: /执行结转/ })).toBeDisabled()
})

it('hides prior success and disables carrying during a refresh and after its failure', async () => {
  let fail!: () => void
  vi.spyOn(api, 'get').mockResolvedValueOnce({ data: report() }).mockImplementationOnce(
    () => new Promise((_, reject) => { fail = () => reject(new Error('offline')) }),
  )
  mount(carryPath)
  fireEvent.click(await screen.findByRole('checkbox'))
  const button = screen.getByRole('button', { name: /执行结转/ })
  await waitFor(() => expect(button).toBeEnabled())
  fireEvent.click(screen.getByRole('button', { name: '重新检查' }))
  expect(await screen.findByText(/正在检查本期数据/)).toBeVisible()
  expect(button).toBeDisabled()
  expect(screen.queryByText(/无阻断项/)).toBeNull()
  fail()
  expect(await screen.findByText('期末检查未完成，请重新检查。')).toBeVisible()
  expect(button).toBeDisabled()
})

it('allows the corrective carry when it is the only closing blocker', async () => {
  const pending = report()
  pending.can_close = false
  pending.checks[6] = { id: 7, name: '结转模板执行', status: 'fail', detail: '尚余 100.00 元' }
  pending.summary = { pass: 5, fail: 1, warn: 4 }
  vi.spyOn(api, 'get').mockResolvedValueOnce({ data: pending }).mockResolvedValue({ data: report() })
  const post = vi.spyOn(api, 'post').mockResolvedValue({ data: { executed: 1, details: [] } })
  mount(carryPath)
  expect(await screen.findByText('阻止结账（1）')).toBeVisible()
  fireEvent.click(screen.getByRole('checkbox'))
  fireEvent.click(screen.getByRole('button', { name: /执行结转/ }))
  fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: /确认结转/ }))
  expect(await screen.findByText('无阻断项，另有 4 项待核对')).toBeVisible()
  expect(post).toHaveBeenCalledWith('/carry-forward/execute', { period_id: 'june', template_ids: ['expense'] })
})
