import { afterEach, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import api from '@/lib/api'
import { exportStatement } from '@/lib/exportStatement'
import { useAppStore } from '@/stores/appStore'
import BalanceSheet from './BalanceSheet'
import IncomeStatement from './IncomeStatement'
import CashFlowStatement from './CashFlowStatement'

const search = vi.hoisted(() => ({ period_id: undefined as string | undefined }))
const mode = vi.hoisted(() => ({ isDemo: false, routerBase: '/' }))
vi.mock('@/demo/mode', () => mode)
vi.mock('@tanstack/react-router', () => ({
  useSearch: () => search,
  Link: ({ to, children }: { to: string; children: React.ReactNode }) => <a href={to}>{children}</a>,
}))
vi.mock('@/lib/exportStatement', () => ({ exportStatement: vi.fn() }))

const periods = [
  { id: 'work', year: 2026, month: 2, status: 'open' },
  { id: 'feb', year: 2025, month: 2, status: 'closed' },
  { id: 'jan', year: 2025, month: 1, status: 'closed' },
  { id: 'old', year: 2024, month: 2, status: 'closed' },
  { id: 'oldJan', year: 2024, month: 1, status: 'closed' },
  { id: 'first', year: 2014, month: 1, status: 'closed' },
]

function response(id: string) {
  const previous = id === 'old'
  const amounts = previous ? { closing: '-0.10', opening: '5.99' } : { closing: '0.20', opening: '3.00' }
  return {
    period: { ...periods.find(p => p.id === id), warning: previous ? '比较期前期未结' : '查询期前期未结' },
    template: { id: 'default', name: '测试' },
    sections: [{
      label: '示例项目',
      items: [
        ...(previous ? [{ name: '仅上年', closing: '0.00', opening: '2' }] : []),
        { name: '共同项目', ...amounts },
      ],
      subtotal: amounts,
    }],
    totals: {
      assets: amounts, liabilities_equity: amounts, net_profit: amounts, net_increase: amounts,
    },
  }
}

function mount(Page: typeof IncomeStatement, options: {
  omit?: string
  failPrevious?: boolean
  customize?: (report: ReturnType<typeof response>, id: string) => void
} = {}) {
  const client = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity, retry: false } } })
  client.setQueryData(['periods'], { periods: periods.filter(p => p.id !== options.omit) })
  const get = vi.spyOn(api, 'get').mockImplementation(async (_url, config) => {
    const id = config?.params.period_id
    if (options.failPrevious && id === 'old') throw new Error('加载失败')
    const data = response(id)
    options.customize?.(data, id)
    return { data }
  })
  render(<QueryClientProvider client={client}><Page /></QueryClientProvider>)
  return get
}

function cells(name: string) {
  return within(screen.getByRole('row', { name: new RegExp(name) }))
    .getAllByRole('cell').map(cell => cell.textContent)
}

afterEach(() => {
  search.period_id = undefined
  mode.isDemo = false
  vi.restoreAllMocks()
  vi.clearAllMocks()
})

it('uses local year and month choices, exports the query month and returns to the work month', async () => {
  const work = useAppStore.getState().periodSelection
  const get = mount(IncomeStatement, { omit: 'oldJan' })
  await screen.findByText(/2026年2月/)
  fireEvent.change(screen.getByLabelText('报表年份'), { target: { value: '2025' } })
  await screen.findByText(/2025年2月/)
  fireEvent.change(screen.getByLabelText('报表月份'), { target: { value: 'jan' } })
  await screen.findByText(/2025年1月/)
  expect(get).toHaveBeenLastCalledWith('/statements/income', { params: { period_id: 'jan' } })
  fireEvent.click(screen.getByLabelText('对比上年同期'))
  expect(screen.getByText(/未找到上年同期会计期间/)).toBeVisible()
  expect(screen.queryByRole('table', { name: '上年同期对比' })).toBeNull()
  expect(get).toHaveBeenCalledTimes(3)
  expect(screen.getByText('仅导出查询月单期报表')).toBeVisible()
  fireEvent.click(screen.getByRole('button', { name: '导出' }))
  expect(exportStatement).toHaveBeenCalledWith('income', 'jan')
  expect(useAppStore.getState().periodSelection).toBe(work)
  fireEvent.click(screen.getByRole('button', { name: '返回工作期间' }))
  expect(screen.getByLabelText('报表月份')).toHaveValue('work')
})

it.each([
  [BalanceSheet, 'balance-sheet', '资产总计', '期末余额'],
  [IncomeStatement, 'income', '净利润', '本月金额'],
  [CashFlowStatement, 'cash-flow', '现金及现金等价物净增加额', '本月金额'],
] as const)('compares the linked period with the same month last year in %s', async (Page, path, total, metric) => {
  search.period_id = 'feb'
  const get = mount(Page)
  await screen.findByText(/正在查看指定期间 2025年2月/)
  expect(screen.getByRole('link', { name: '返回工作期间' })).toHaveAttribute('href', '/reports/' + path)
  expect(get).toHaveBeenCalledTimes(1)
  fireEvent.click(screen.getByLabelText('对比上年同期'))
  await screen.findByRole('table', { name: '上年同期对比' })
  expect(get).toHaveBeenLastCalledWith('/statements/' + path, { params: { period_id: 'old' } })
  expect(screen.getByText('查询期前期未结')).toBeVisible()
  expect(screen.getByText(/上年同期 · 比较期前期未结/)).toBeVisible()
  expect(screen.getByText(metric)).toBeVisible()
  const expected = ['0.20', '-0.10', '0.30']
  if (path === 'income') expected.push('3.00', '5.99', '-2.99')
  else expect(screen.queryByText('本年累计')).toBeNull()
  expect(cells('共同项目')).toEqual(expected)
  expect(cells(total)).toEqual(expected)
  expect(cells('仅上年').slice(0, 3)).toEqual(['—', '0.00', '—'])
  fireEvent.click(screen.getByLabelText('对比上年同期'))
  expect(screen.queryByText('仅上年')).toBeNull()
})

it('keeps the query report visible when the comparison is unavailable', async () => {
  search.period_id = 'feb'
  mount(CashFlowStatement, { failPrevious: true })
  await screen.findByText(/正在查看指定期间/)
  fireEvent.click(screen.getByLabelText('对比上年同期'))
  expect(await screen.findByText(/上年同期报表加载失败/)).toBeVisible()
  expect(screen.getByText('共同项目')).toBeVisible()
  expect(screen.queryByText('差额')).toBeNull()
})

it('keeps demo comparisons on the standard report reader and disables export', async () => {
  mode.isDemo = true
  search.period_id = 'feb'
  const get = mount(IncomeStatement)
  await screen.findByText(/正在查看指定期间/)
  fireEvent.click(screen.getByLabelText('对比上年同期'))
  await screen.findByRole('table', { name: '上年同期对比' })
  expect(get.mock.calls.map(([url]) => url)).toEqual(['/statements/income', '/statements/income'])
  expect(screen.getByText('演示不提供文件导出')).toBeVisible()
  expect(screen.queryByRole('button', { name: '导出' })).toBeNull()
  expect(exportStatement).not.toHaveBeenCalled()
})

it.each([['jan', 2025], ['oldJan', 2024]] as const)(
  'compares monthly income only if the year is missing %s',
  async (omit, year) => {
    search.period_id = 'feb'
    mount(IncomeStatement, { omit })
    await screen.findByText(/正在查看指定期间/)
    fireEvent.click(screen.getByLabelText('对比上年同期'))
    await screen.findByRole('table', { name: '上年同期对比' })
    expect(screen.getByText(new RegExp('缺少' + year + '年1月.*仅比较本月金额'))).toBeVisible()
    expect(screen.queryByText('本年累计')).toBeNull()
    expect(cells('净利润')).toEqual(['0.20', '-0.10', '0.30'])
  },
)

it.each(['section', 'name', 'code'])('falls back to one month on a duplicate %s', async kind => {
  search.period_id = 'feb'
  mount(IncomeStatement, { customize: (data, id) => {
    const section = data.sections[0]
    if (kind === 'section' && id === 'old') data.sections.push(section)
    if (kind === 'name' && id === 'feb') section.items.push(section.items[0])
    if (kind === 'code' && id === 'old') {
      section.items = section.items.map(item => ({ ...item, code: '1001' }))
    }
  } })
  await screen.findByText(/正在查看指定期间/)
  fireEvent.click(screen.getByLabelText('对比上年同期'))
  expect(await screen.findByText(/分组或项目标识重复/)).toBeVisible()
  expect(screen.queryByRole('table', { name: '上年同期对比' })).toBeNull()
  expect(screen.getAllByText('共同项目')).toHaveLength(kind === 'name' ? 2 : 1)
})

it('does not match an item code to another line’s name', async () => {
  search.period_id = 'feb'
  mount(IncomeStatement, { customize: (data, id) => {
    if (id === 'feb') {
      Object.assign(data.sections[0].items[0], { code: '共同项目', name: '本期项目' })
    }
  } })
  await screen.findByText(/正在查看指定期间/)
  fireEvent.click(screen.getByLabelText('对比上年同期'))
  await screen.findByRole('table', { name: '上年同期对比' })
  expect(cells('本期项目').slice(0, 3)).toEqual(['0.20', '—', '—'])
  expect(cells('共同项目').slice(0, 3)).toEqual(['—', '-0.10', '—'])
})

it.each([
  ['0.29', '0.28', '0.01'],
  ['1000000000000000.00', '1000000000000000.01', '-0.01'],
])('detects a one-fen imbalance between %s and %s', async (assets, other, difference) => {
  mount(BalanceSheet, { customize: data => {
    data.totals.assets = { closing: assets, opening: '0' }
    data.totals.liabilities_equity = { closing: other, opening: '0' }
  } })
  expect(await screen.findByText(/资产负债表不平衡/)).toHaveTextContent('差额: ' + difference + ' 元')
})

it('does not treat absent totals as zero', async () => {
  mount(BalanceSheet, { customize: data => {
    data.totals.assets = { closing: '', opening: '0' }
    data.totals.liabilities_equity = { closing: '0', opening: '0' }
  } })
  expect(await screen.findByText(/无法核对平衡/)).toBeVisible()
})
