import { afterEach, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, createRouter, RouterProvider } from '@tanstack/react-router'
import { routeTree } from '@/routeTree'
import { useAppStore } from '@/stores/appStore'
import { useUserStore } from '@/stores/userStore'
import api from '@/lib/api'
import type { Permission } from '@/lib/constants'
import { lookupPeriods } from '@/features/auxiliary/lookup'

vi.mock('@/components/layout/AppShell', async () => ({
  AppShell: (await import('@tanstack/react-router')).Outlet,
}))

// January 2026 through February 2027. The work month is later than the source voucher.
const periods = Array.from({ length: 14 }, (_, i) => ({
  id: 'p' + i, year: 2026 + Math.floor(i / 12), month: i % 12 + 1, status: 'open' as const,
})).reverse()
const account = { id: 'ar', code: '1122', name: '应收账款', aux_types: ['部门', '单位'], is_enabled: true }
const party = { id: 'c1', code: 'C01', name: '北方公司' }
const dept = { id: 'd1', code: 'D01', name: '销售部' }
const base = '/auxiliaries/counterparties/c1'
const source = {
  id: 'original', period_id: 'p12', date: '2027-01-05', voucher_no: '记-001', status: 'posted',
  attachments: 0, rejections: [], creator_id: 'maker', creator_name: '张会计', source: 'manual',
  entries: [{
    id: 'a', row_number: 1, account_id: 'ar', account, debit_amount: '21', credit_amount: '0', summary: '销售货款',
    auxiliaries: [
      { id: 'dept-ref', aux_type: '部门', department: dept },
      { id: 'party-ref', aux_type: '单位', counterparty: party },
    ],
  }, {
    id: 'b', row_number: 2, account_id: 'rev', account: { ...account, id: 'rev', code: '6001', name: '主营业务收入', aux_types: [] },
    debit_amount: '0', credit_amount: '21', summary: '销售货款', auxiliaries: [],
  }],
}
const rows = Array.from({ length: 21 }, (_, i) => ({
  voucher_id: 'past-' + i, voucher_no: '往来-' + (i + 1), date: '2026-12-12',
  account_code: '1122', account_name: '应收账款', summary: '上年往来', debit: '1', credit: '0', account_balance: String(i + 1),
}))

function show(permissions: Permission[] = ['ledger:read', 'report:read'], url = '/vouchers/original') {
  vi.spyOn(window, 'scrollTo').mockImplementation(() => {})
  useUserStore.getState().setUser({
    id: 'user', username: 'reader', display_name: '会计', role_id: 'r1', is_enabled: true,
    permissions, created_at: '', updated_at: '',
  })
  useAppStore.setState({ periodSelection: { userId: 'user', id: 'p13' } })
  const get = vi.spyOn(api, 'get').mockImplementation(async (path, config) => {
    if (path === '/vouchers/original') return { data: source }
    if (path === '/vouchers/past-20') return { data: { ...source, id: 'past-20', voucher_no: '往来-21', period_id: 'p11' } }
    if (path === '/vouchers') return { data: config?.params.reversed_voucher_id
      ? { items: [], total: 0 } : { items: [source], total: 1 } }
    if (path === '/original-documents') return { data: { items: [], total: 0 } }
    if (path === base + '/ledger' || path === '/auxiliaries/departments/d1/ledger') return { data: {
      start_period_id: config?.params.start_period_id, period_id: config?.params.period_id,
      entity: path.startsWith(base) ? party : dept, rows, accounts: [{
        account_id: 'ar', account_code: '1122', account_name: '应收账款', opening_balance: '0', closing_balance: '21',
      }],
    } }
    if (path === base + '/aging') return { data: {
      entity: party, as_of_date: config?.params.as_of_date, total_amount: '21', total_count: 21, buckets: [],
    } }
    if (path === '/reports/detail-ledger/ar') return { data: { account, period: periods[1], rows: [] } }
    throw new Error('Unexpected request ' + path)
  })
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: Infinity } } })
  client.setQueryData(['periods'], { periods })
  client.setQueryData(['accounts', 'tree', true], [{ ...account, children: [] }])
  const history = createMemoryHistory({ initialEntries: [url] })
  const router = createRouter({ routeTree, history })
  render(<QueryClientProvider client={client}><RouterProvider router={router} /></QueryClientProvider>)
  return { get, history }
}

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
  useAppStore.setState({ periodSelection: null })
  useUserStore.setState(useUserStore.getInitialState())
})

it('goes from a filtered list to the party across years, opens a specific voucher and restores every step', async () => {
  const { get, history } = show(['ledger:read', 'report:read'], '/vouchers')
  fireEvent.change(await screen.findByPlaceholderText('凭证号/摘要...'), { target: { value: '销售' } })
  fireEvent.click(await screen.findByRole('link', { name: '记-001' }))
  fireEvent.click(await screen.findByRole('link', { name: '北方公司' }))
  expect(await screen.findByText('C01 北方公司')).toBeVisible()
  expect(screen.getByLabelText('核对科目')).toHaveValue('')
  expect(screen.getByLabelText('查账范围')).toHaveDisplayValue('近 12 个月')
  expect(screen.getByText('2026-02 至 2027-01')).toBeVisible()
  expect(get).toHaveBeenCalledWith(base + '/ledger', expect.objectContaining({
    params: { start_period_id: 'p1', period_id: 'p12' },
  }))
  expect(get).toHaveBeenCalledWith(base + '/aging', expect.objectContaining({ params: { as_of_date: '2027-01-31' } }))
  expect(get).not.toHaveBeenCalledWith('/auxiliaries/counterparties', expect.anything())
  fireEvent.change(screen.getByLabelText('查账范围'), { target: { value: 'custom' } })
  fireEvent.change(await screen.findByLabelText('起始月份'), { target: { value: 'p11' } })
  await waitFor(() => expect(get).toHaveBeenCalledWith(base + '/ledger', expect.objectContaining({
    params: { start_period_id: 'p11', period_id: 'p12' },
  })))
  fireEvent.change(await screen.findByLabelText('核对科目'), { target: { value: 'ar' } })
  await screen.findByRole('table', { name: /2027-01-31.*1122 应收账款/ })
  fireEvent.click(screen.getByRole('button', { name: '下一页' }))
  fireEvent.click(await screen.findByRole('link', { name: '往来-21' }))
  await screen.findByRole('heading', { name: '往来-21' })
  expect(history.location.pathname).toBe('/vouchers/past-20')
  fireEvent.click(screen.getByText('返回辅助账'))
  expect(await screen.findByRole('link', { name: '往来-21' })).toBeVisible()
  expect(screen.getByLabelText('起始月份')).toHaveValue('p11')
  expect(screen.getByLabelText('截止月份')).toHaveValue('p12')
  expect(screen.getByLabelText('核对科目')).toHaveValue('ar')
  fireEvent.click(screen.getByText('返回原凭证'))
  await screen.findByRole('heading', { name: '记-001' })
  fireEvent.click(screen.getByText('返回凭证列表'))
  expect(await screen.findByPlaceholderText('凭证号/摘要...')).toHaveValue('销售')
  expect(useAppStore.getState().periodSelection?.id).toBe('p13')
})

it('shows all department history without aging, validates the range and links the account separately', async () => {
  const { get } = show()
  fireEvent.click(await screen.findByRole('link', { name: '销售部' }))
  expect(await screen.findByText('D01 销售部')).toBeVisible()
  fireEvent.change(screen.getByLabelText('查账范围'), { target: { value: 'all' } })
  await screen.findByText('2026-01 至 2027-02')
  await waitFor(() => expect(get).toHaveBeenCalledWith('/auxiliaries/departments/d1/ledger',
    expect.objectContaining({ params: { start_period_id: 'p0', period_id: 'p13' } })))
  expect(get).not.toHaveBeenCalledWith(expect.stringMatching(/\/aging$/), expect.anything())
  fireEvent.change(screen.getByLabelText('查账范围'), { target: { value: 'custom' } })
  fireEvent.change(await screen.findByLabelText('起始月份'), { target: { value: 'p13' } })
  await waitFor(() => expect(screen.getByLabelText('起始月份')).toHaveValue('p13'))
  fireEvent.change(screen.getByLabelText('截止月份'), { target: { value: 'p11' } })
  expect(await screen.findByRole('alert')).toHaveTextContent('起始月份不能晚于截止月份')
  expect(screen.queryByRole('table')).not.toBeInTheDocument()
  fireEvent.click(screen.getByText('返回原凭证'))
  fireEvent.click(await screen.findByRole('link', { name: '应收账款' }))
  expect(await screen.findByLabelText('账簿期间')).toHaveValue('p12')
  expect(get).toHaveBeenCalledWith('/reports/detail-ledger/ar', { params: { period_id: 'p12' } })
  fireEvent.click(screen.getByText('返回原凭证'))
  expect(await screen.findByRole('heading', { name: '记-001' })).toBeVisible()
})

it('allows an aging-only user to review the counterparty without opening any ledger or archive', async () => {
  const { get } = show(['report:read'])
  fireEvent.click(await screen.findByRole('link', { name: '北方公司' }))
  await screen.findByRole('table', { name: /2027-01-31/ })
  expect(screen.queryByLabelText('查账范围')).not.toBeInTheDocument()
  expect(get).not.toHaveBeenCalledWith(expect.stringMatching(/\/ledger$/), expect.anything())
  fireEvent.click(screen.getByText('返回原凭证'))
  await screen.findByText('销售部')
  expect(screen.queryByRole('link', { name: /销售部|应收账款/ })).not.toBeInTheDocument()
})

it('keeps unauthorized names readable without creating links and rejects an unauthorized deep link', async () => {
  const { get } = show([])
  await screen.findByText('北方公司')
  expect(screen.queryByRole('link', { name: /北方公司|销售部|应收账款/ })).not.toBeInTheDocument()
  cleanup()
  show([], '/auxiliary/counterparties/c1?source=original')
  expect(await screen.findByRole('alert')).toHaveTextContent('没有查询权限')
  expect(get).not.toHaveBeenCalledWith(expect.stringContaining('/auxiliaries/'), expect.anything())
})

it('detects missing months and truncates recent history at the first available period', () => {
  expect(lookupPeriods(periods.slice(0, 4), 'p13', { range: 'recent' }).start?.id).toBe('p10')
  for (const i of [1, 6]) {
    expect(lookupPeriods(periods.filter(p => p.id !== 'p' + i), 'p12', { range: 'recent' }).issue)
      .toContain('2026年' + (i + 1) + '月')
  }
})

it('does not substitute all accounts for an expired account filter', async () => {
  const { get } = show(['ledger:read', 'report:read'], '/auxiliary/counterparties/c1?period=p12&account=other')
  expect(await screen.findByRole('alert')).toHaveTextContent('所选期间没有该科目')
  expect(screen.queryByRole('table')).not.toBeInTheDocument()
  expect(get).not.toHaveBeenCalledWith(base + '/aging', expect.anything())
  fireEvent.click(screen.getByText('查看全部科目'))
  expect(await screen.findByRole('table', { name: /2027-01-31.*全部科目/ })).toBeVisible()
})

it('does not present a legacy single-month response as a cross-year result', async () => {
  const { get } = show(['ledger:read'])
  const link = await screen.findByRole('link', { name: '北方公司' })
  get.mockResolvedValueOnce({ data: { period_id: 'p12', rows, accounts: [] } })
  fireEvent.click(link)
  expect(await screen.findByText(/辅助账返回的期间与查询范围不符/)).toHaveAttribute('role', 'alert')
  expect(screen.queryByRole('table')).not.toBeInTheDocument()
})
