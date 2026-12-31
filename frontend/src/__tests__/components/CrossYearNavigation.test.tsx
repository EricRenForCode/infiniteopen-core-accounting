import type { ReactNode } from 'react'
import { afterEach, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { Header } from '@/components/layout/Header'
import VoucherList from '@/features/vouchers/VoucherList'
import api from '@/lib/api'
import { useAppStore } from '@/stores/appStore'
import { useUserStore } from '@/stores/userStore'

vi.mock('@tanstack/react-router', () => ({
  Link: ({ children }: { children: ReactNode }) => <a>{children}</a>,
  useSearch: () => ({}),
  useNavigate: () => vi.fn(),
}))

const calendar = [
  { id: 'current', year: 2026, month: 12, status: 'open' },
  { id: 'nov', year: 2026, month: 11, status: 'closed' },
  { id: 'previous', year: 2025, month: 12, status: 'closed' },
  { id: 'old', year: 2023, month: 1, status: 'closed' },
]

function show(children: ReactNode, periods = calendar) {
  const client = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity, retry: false } } })
  client.setQueryData(['periods'], { periods })
  render(<QueryClientProvider client={client}>{children}</QueryClientProvider>)
}

afterEach(() => {
  useAppStore.setState({ periodSelection: null })
  useUserStore.setState(useUserStore.getInitialState())
  vi.restoreAllMocks()
})

it('browses a calendar without changing the working month and supports keyboard dismissal', async () => {
  const user = userEvent.setup()
  show(<Header />)
  const open = screen.getByRole('button', { name: /工作期间.*2026年12月.*未结账/ })
  await user.click(open)
  const panel = within(screen.getByRole('dialog', { name: '切换工作期间' }))
  const years = panel.getByRole('combobox', { name: '工作年度' })
  expect(years).toHaveFocus()
  expect(panel.getByRole('option', { name: /2024年.*无会计期间/ })).toBeDisabled()
  expect(panel.getAllByRole('button', { name: /月/ })).toHaveLength(12)
  expect(panel.getByRole('button', { name: /12月.*未结账/ })).toHaveAttribute('aria-pressed', 'true')
  await user.selectOptions(years, '2025')
  expect(panel.getByRole('button', { name: /^1月.*无期间/ })).toBeDisabled()
  expect(open).toHaveTextContent('2026年12月')
  await user.keyboard('{Escape}')
  expect(screen.queryByRole('dialog')).toBeNull()
  expect(open).toHaveFocus()
  expect(useAppStore.getState().periodSelection).toBeNull()

  await user.click(open)
  expect(screen.getByLabelText('工作年度')).toHaveValue('2026')
  await user.click(document.body)
  expect(screen.queryByRole('dialog')).toBeNull()
  await user.click(open)
  await user.selectOptions(screen.getByLabelText('工作年度'), '2025')
  await user.click(screen.getByRole('button', { name: /12月.*已结账/ }))
  expect(open).toHaveTextContent('2025年12月已结账')
  expect(open).toHaveFocus()
  expect(useAppStore.getState().periodSelection?.id).toBe('previous')
})

function showVouchers(periods = calendar) {
  useUserStore.setState({ permissions: new Set(['voucher:post', 'report:export']) })
  const voucher = {
    id: 'v', voucher_no: 'TEST-1', date: '2026-12-10', period_id: 'current', status: 'audited',
    creator_id: 'u', creator_name: '测试', review_version: 'a'.repeat(64), attachments: 0,
    entries: ['1001', '1002'].map((code, i) => ({
      row_number: i + 1, account_id: code, account: { id: code, name: '测试', code },
      debit_amount: i ? '0' : '25', credit_amount: i ? '25' : '0', summary: '测试', auxiliaries: [],
    })),
  }
  const get = vi.spyOn(api, 'get').mockImplementation(async url => {
    if (url === '/vouchers/export') return { data: new Blob([]) }
    return { data: { items: [voucher], total: 23 } }
  })
  show(<><Header /><VoucherList /></>, periods)
  return get
}

it('queries the working year, previous year and older years without changing the posting month', async () => {
  const get = showVouchers()
  await screen.findByText('TEST-1')
  const scope = screen.getByLabelText('查询范围')
  expect(scope).toHaveValue('current')
  expect(within(scope).getByRole('option', { name: /2024年.*无会计期间/ })).toBeDisabled()
  const latest = (url: string) => get.mock.calls.filter(([path]) => path === url).at(-1)?.[1]?.params
  fireEvent.change(screen.getByPlaceholderText('凭证号/摘要...'), { target: { value: '测试' } })
  fireEvent.change(screen.getByLabelText('状态'), { target: { value: 'audited' } })
  fireEvent.click(await screen.findByRole('button', { name: '2' }))
  for (const year of ['2026', '2025', '2023']) {
    fireEvent.click(await screen.findByLabelText('全选本页可操作记录'))
    expect(screen.getByText('批量记账')).toBeEnabled()
    fireEvent.change(scope, { target: { value: year } })
    await screen.findByText('TEST-1')
    expect(screen.queryByText('批量记账')).toBeNull()
    expect(screen.getByLabelText('开始日期')).toHaveValue(year + '-01-01')
    expect(screen.getByLabelText('结束日期')).toHaveValue(year + '-12-31')
    expect(latest('/vouchers')).toEqual({
      page: 1, page_size: 20, keyword: '测试', status: 'audited', sort: 'date', order: 'desc',
      date_from: year + '-01-01', date_to: year + '-12-31',
    })
  }
  expect(screen.getByText(/2023 年仅有 1 个会计期间/)).toBeVisible()
  fireEvent.click(screen.getByText('导出 Excel'))
  await waitFor(() => expect(latest('/vouchers/export')).toBeDefined())
  expect(latest('/vouchers')).toEqual({ ...latest('/vouchers/export'), page: 1, page_size: 20 })
  expect(useAppStore.getState().periodSelection).toBeNull()
  fireEvent.change(screen.getByLabelText('结束日期'), { target: { value: '2025-02-01' } })
  expect(scope).toHaveDisplayValue('自定义日期')
  expect(latest('/vouchers')).toMatchObject({ date_from: '2023-01-01', date_to: '2025-02-01' })
  fireEvent.change(scope, { target: { value: '' } })
  expect(latest('/vouchers')).toEqual({
    page: 1, page_size: 20, keyword: '测试', status: 'audited', sort: 'date', order: 'desc',
  })
  fireEvent.click(screen.getByText('清除筛选'))
  expect(scope).toHaveValue('current')
  expect(screen.getByLabelText('开始日期')).toHaveValue('')
  expect(screen.getByLabelText('结束日期')).toHaveValue('')
  expect(latest('/vouchers')).toEqual({ period_id: 'current', page: 1, page_size: 20, sort: 'date', order: 'desc' })
})

it('distinguishes missing years from years with no matching vouchers and blocks inverted ranges', async () => {
  const get = showVouchers(calendar.slice(0, 2))
  await screen.findByText('TEST-1')
  expect(screen.getByRole('option', { name: /上年.*2025年.*无会计期间/ })).toBeDisabled()
  fireEvent.change(screen.getByLabelText('查询范围'), { target: { value: '2026' } })
  await screen.findByText('TEST-1')
  get.mockClear()
  fireEvent.change(screen.getByLabelText('结束日期'), { target: { value: '2025-12-31' } })
  expect(screen.getByRole('alert')).toHaveTextContent('开始日期不能晚于结束日期')
  fireEvent.change(screen.getByLabelText('开始日期'), { target: { value: '2025-01-01' } })
  expect(screen.getByRole('alert')).toHaveTextContent('2025 年无会计期间')
  expect(screen.getByText('导出 Excel')).toBeDisabled()
  expect(get).not.toHaveBeenCalled()
})
