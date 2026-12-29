import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, within } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import AuxList from '@/features/auxiliary/AuxList'
import type { Permission } from '@/lib/constants'
import { useAppStore } from '@/stores/appStore'
import { useUserStore } from '@/stores/userStore'

const { mode, get, put } = vi.hoisted(() => ({ mode: { isDemo: false }, get: vi.fn(), put: vi.fn() }))
vi.mock('@/demo/mode', () => mode)
vi.mock('@/lib/api', () => ({ default: { get, put } }))

const periods = [
  { id: 'march', year: 2028, month: 3, status: 'open' },
  { id: 'feb', year: 2028, month: 2, status: 'open' },
]
const entity = { id: 'c1', code: 'C1', name: '历史客户', is_enabled: false, created_at: '2027-01-10' }
const path = '/auxiliaries/counterparties/c1'
const warning = '科目 1122 的启账期初未分配到单位，仅显示已分配的数据，请先核对期初明细。'
const accounts = [
  { account_id: 'ar', account_code: '1122', account_name: '应收账款', opening_balance: '90071992547409.91', closing_balance: '90071992547409.70' },
  { account_id: 'ap', account_code: '2202', account_name: '应付账款', opening_balance: '-80.01', closing_balance: '-80.01' },
]
const rows = Array.from({ length: 21 }, (_, i) => ({
  account_code: '1122', account_name: '应收账款', date: '2028-02-12T00:00:00', voucher_no: '记-' + (i + 1),
  debit: '0.00', credit: '0.01', summary: '收款', balance: '0', account_balance: '90071992547409.' + (90 - i),
}))

function show(permissions: Permission[] = ['aux:manage', 'ledger:read', 'report:read']) {
  useUserStore.setState({ permissions: new Set(permissions) })
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: Infinity } } })
  client.setQueryData(['periods'], { periods })
  render(<QueryClientProvider client={client}><AuxList /></QueryClientProvider>)
}

function mockData(ledger = {}, aging = {}) {
  get.mockImplementation(async (url, { params }) => {
    if (url.endsWith('/ledger')) return { data: { accounts: [], rows: [], opening_warning: null, ...ledger } }
    if (url.endsWith('/aging')) return {
      data: {
        as_of_date: params.as_of_date, basis: '按科目先进先出估算。', opening_warning: null,
        total_count: 0, total_amount: '-80.01',
        buckets: [{ label: '>365天', debit: '0.00', credit: '80.01', amount: '-80.01', count: 0, movement_amount: '0' }],
        ...aging,
      },
    }
    return { data: { items: [entity], page: params.page, total: 21, pages: 2 } }
  })
}

afterEach(() => {
  mode.isDemo = false
  get.mockReset()
  put.mockReset()
  useAppStore.setState({ periodSelection: null })
  useUserStore.setState(useUserStore.getInitialState())
})

it('explains the historical reference when an archive rename is refused', async () => {
  mockData()
  const message = '该档案已被记账凭证引用，不能修改编码或名称，请另建档案'
  put.mockRejectedValue({ response: { data: { error: { message } } } })
  show()
  fireEvent.click(screen.getByRole('button', { name: '往来单位' }))
  fireEvent.click(await screen.findByTitle('编辑'))
  fireEvent.change(screen.getByDisplayValue('历史客户'), { target: { value: '其他客户' } })
  fireEvent.click(screen.getByText('保存'))
  expect(await screen.findByRole('alert')).toHaveTextContent(message)
  expect(put).toHaveBeenCalledWith(path, expect.objectContaining({ name: '其他客户' }))
})

it('opens a disabled counterparty from page two, keeps precise account balances and filters FIFO as of period end', async () => {
  mockData({ accounts, rows })
  show()
  fireEvent.click(screen.getByRole('button', { name: '往来单位' }))
  fireEvent.click(await screen.findByRole('button', { name: '下一页' }))
  expect(await screen.findByText('2 / 2')).toBeVisible()
  expect(get).toHaveBeenCalledWith('/auxiliaries/counterparties', { params: { page: 2, page_size: 20 } })
  fireEvent.click(screen.getByRole('button', { name: '辅助账与账龄 C1 历史客户' }))
  const balances = await screen.findByRole('table', { name: /科目余额/ })
  expect(screen.getByText('C1 历史客户（停用）')).toBeVisible()
  expect(get).toHaveBeenCalledWith(path + '/ledger', expect.objectContaining({ params: { period_id: 'feb' } }))
  expect(get).toHaveBeenCalledWith(path + '/aging', expect.objectContaining({ params: { as_of_date: '2028-02-29' } }))
  expect(within(balances).getByText('借 90,071,992,547,409.91')).toBeVisible()
  expect(within(balances).getByText('借 90,071,992,547,409.70')).toBeVisible()
  expect(within(balances).getByText('0.21')).toBeVisible()
  expect(within(balances).getAllByText('贷 80.01')).toHaveLength(2)
  expect(screen.queryByText('记-21')).not.toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: '下一页' }))
  expect(screen.getByText('记-21')).toBeVisible()
  expect(within(screen.getByRole('table', { name: /本期已记账分录/ })).getByText('借 90,071,992,547,409.70')).toBeVisible()
  fireEvent.change(screen.getByLabelText('核对科目'), { target: { value: 'ap' } })
  expect(screen.queryByText('记-21')).not.toBeInTheDocument()
  expect(screen.getByText('本期无已记账分录。')).toBeVisible()
  const ages = await screen.findByRole('table', { name: /2028-02-29.*2202 应付账款/ })
  expect(get).toHaveBeenCalledWith(path + '/aging', expect.objectContaining({ params: { as_of_date: '2028-02-29', account_id: 'ap' } }))
  expect(within(ages).getByRole('row', { name: '>365天 0.00 80.01 -80.01 0 0.00' })).toBeVisible()
  fireEvent.change(screen.getByLabelText('账簿期间'), { target: { value: 'march' } })
  expect(await screen.findByText('记-1')).toBeVisible()
  expect(screen.getByLabelText('核对科目')).toHaveValue('')
  expect(get).toHaveBeenCalledWith(path + '/ledger', expect.objectContaining({ params: { period_id: 'march' } }))
  expect(get).toHaveBeenCalledWith(path + '/aging', expect.objectContaining({ params: { as_of_date: '2028-03-31' } }))
  fireEvent.click(screen.getByRole('button', { name: '返回辅助核算档案' }))
  expect(screen.getByText('2 / 2')).toBeVisible()
})

it('renders the ledger warning with no assigned balances and never requests aging without permission', async () => {
  mockData({ opening_warning: warning })
  show(['aux:manage', 'ledger:read'])
  fireEvent.click(await screen.findByRole('button', { name: '辅助账 C1 历史客户' }))
  expect(await screen.findByRole('alert')).toHaveTextContent(warning)
  expect(get).toHaveBeenCalledWith('/auxiliaries/departments/c1/ledger', expect.anything())
  expect(get).not.toHaveBeenCalledWith(expect.stringMatching(/\/aging$/), expect.anything())
})

it('shows unallocated opening warning and both outstanding sides when only aging is readable', async () => {
  mockData({}, {
    opening_warning: warning, total_amount: '0.00',
    buckets: [{ label: '31-90天', debit: '25.01', credit: '25.01', amount: '0.00', count: 0, movement_amount: '0' }],
  })
  show(['aux:manage', 'report:read'])
  fireEvent.click(screen.getByRole('button', { name: '往来单位' }))
  fireEvent.click(await screen.findByRole('button', { name: '往来账龄 C1 历史客户' }))
  expect(await screen.findByRole('alert')).toHaveTextContent(warning)
  expect(screen.getByRole('row', { name: '合计 25.01 25.01 0.00 0 0.00' })).toBeVisible()
  expect(screen.getByText(/净额为零不代表已结清/)).toBeVisible()
  expect(get).not.toHaveBeenCalledWith(expect.stringMatching(/\/ledger$/), expect.anything())
})

it('keeps demo archives readable without unsupported formal reports', async () => {
  mode.isDemo = true
  mockData()
  show(['ledger:read', 'report:read'])
  fireEvent.click(screen.getByRole('button', { name: '往来单位' }))
  expect(await screen.findByText('历史客户')).toBeVisible()
  expect(screen.queryByRole('button', { name: /辅助账|账龄/ })).not.toBeInTheDocument()
  expect(screen.getByRole('button', { name: '新增往来单位' })).toBeDisabled()
})

it('keeps the opening warning visible when both responses have no assigned activity', async () => {
  mockData({ opening_warning: warning }, { opening_warning: warning, total_amount: '0.00', buckets: [] })
  show()
  fireEvent.click(screen.getByRole('button', { name: '往来单位' }))
  fireEvent.click(await screen.findByRole('button', { name: '辅助账与账龄 C1 历史客户' }))
  expect(await screen.findByRole('table', { name: /往来账龄.*全部科目/ })).toBeVisible()
  expect(screen.getByRole('alert')).toHaveTextContent(warning)
  expect(screen.getByText('暂无分配到此档案的期初和已记账分录。')).toBeVisible()
})

it('does not fetch formal archives without management permission', () => {
  show(['ledger:read', 'report:read'])
  expect(screen.getByRole('alert')).toHaveTextContent('没有辅助核算档案管理权限')
  expect(get).not.toHaveBeenCalled()
})
