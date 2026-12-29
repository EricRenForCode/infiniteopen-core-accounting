import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import type { ReactNode } from 'react'
import VoucherDetail from '@/features/vouchers/VoucherDetail'
import VoucherList from '@/features/vouchers/VoucherList'
import { reviewIssues } from '@/features/vouchers/reviewReadiness'
import type { Voucher } from '@/features/vouchers/useVouchers'
import api from '@/lib/api'
import { useUserStore } from '@/stores/userStore'

vi.mock('@tanstack/react-router', () => ({
  useNavigate: () => vi.fn(),
  useSearch: () => ({}),
  useParams: () => ({ voucherId: 'v1' }),
  Link: ({ children }: { children: ReactNode }) => <a>{children}</a>,
}))

function record(): Voucher {
  return {
    id: 'v1', voucher_no: 'JZ-001', date: '2026-06-15', period_id: 'june',
    review_version: 'a'.repeat(64),
    attachments: 1, source: 'manual', status: 'submitted', rejections: [], creator_id: 'staff', creator_name: '陈会计',
    created_at: '2026-06-15', updated_at: '2026-06-15',
    entries: [
      {
        id: 'e1', row_number: 1, account_id: 'a1', summary: '报销',
        account: { id: 'a1', code: '6602', name: '管理费用', dc_type: 'D', aux_types: ['部门'] },
        debit_amount: '258.00', credit_amount: '0.00',
        auxiliaries: [{ id: 'd', aux_type: '部门', department: { id: 'd1', name: '销售部' } }],
      },
      {
        id: 'e2', row_number: 2, account_id: 'a2', summary: '现金支付',
        account: { id: 'a2', code: '1001', name: '库存现金', dc_type: 'D', aux_types: [] },
        debit_amount: '0.00', credit_amount: '258.00', auxiliaries: [],
      },
    ],
  }
}

function mount(component: ReactNode) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(<QueryClientProvider client={client}>{component}</QueryClientProvider>)
}

beforeEach(() => {
  useUserStore.getState().setUser({
    id: 'reviewer', username: 'manager', display_name: '张经理', role_id: 'mgr', is_enabled: true,
    permissions: ['voucher:audit'], created_at: '', updated_at: '',
  })
  useUserStore.setState({ permissions: new Set(['voucher:audit']) })
  vi.spyOn(api, 'post').mockRejectedValue(new Error('No audit should run'))
})
afterEach(() => {
  useUserStore.setState(useUserStore.getInitialState())
  vi.restoreAllMocks()
})

const document = { id: 'doc', file_name: '发票.pdf', status: 'voucher_created', document_type: 'invoice', voucher_id: 'v1' }
const approval = () => screen.getByRole('button', { name: '审核通过' })

it('requires an explicit reload and a new decision after stale approval', async () => {
  let voucher = record()
  vi.spyOn(api, 'get').mockImplementation(async url => ({
    data: url === '/original-documents' ? { items: [], total: 0 } : voucher,
  }))
  vi.mocked(api.post).mockRejectedValueOnce({
    response: { status: 412, data: { error: { message: '凭证已变更，请重新加载并核对后再操作' } } },
  })
  mount(<VoucherDetail />)
  await waitFor(() => expect(approval()).toBeEnabled())
  fireEvent.click(approval())
  expect(await screen.findByRole('alert')).toHaveTextContent('凭证已变更')
  expect(api.post).toHaveBeenCalledExactlyOnceWith('/vouchers/v1/audit', undefined, {
    headers: { 'If-Match': '"' + voucher.review_version + '"' },
  })
  expect(approval()).toBeDisabled()
  voucher = { ...record(), review_version: 'b'.repeat(64) }
  voucher.entries[0].summary = '更正后报销'
  fireEvent.click(screen.getByText('重新加载'))
  expect(await screen.findByText('更正后报销')).toBeVisible()
  await waitFor(() => expect(approval()).toBeEnabled())
  expect(api.post).toHaveBeenCalledTimes(1)
  vi.mocked(api.post).mockResolvedValueOnce({ data: { ...voucher, status: 'audited' } })
  fireEvent.click(approval())
  await screen.findByText('已审核')
  expect(api.post).toHaveBeenLastCalledWith('/vouchers/v1/audit', undefined, {
    headers: { 'If-Match': '"' + voucher.review_version + '"' },
  })
})

it('cannot approve a formal voucher with no review version', async () => {
  vi.spyOn(api, 'get').mockImplementation(async url => ({
    data: url === '/original-documents' ? { items: [], total: 0 } : { ...record(), review_version: undefined },
  }))
  mount(<VoucherDetail />)
  expect(await screen.findByRole('alert')).toHaveTextContent('凭证版本缺失')
  expect(approval()).toBeDisabled()
  expect(api.post).not.toHaveBeenCalled()
})

it('renders the nested accounts, people, auxiliaries and electronic original', async () => {
  const voucher = { ...record(), status: 'audited', auditor_id: 'mgr', auditor_name: '张经理' }
  vi.spyOn(api, 'get').mockImplementation(async url => ({
    data: url === '/original-documents' ? { items: [document], total: 1 } : voucher,
  }))
  mount(<VoucherDetail />)
  expect(await screen.findByText('发票.pdf')).toBeVisible()
  for (const text of ['6602', '管理费用', '1001', '库存现金', '销售部', '陈会计', '张经理']) {
    expect(screen.getByText(text)).toBeVisible()
  }
  expect(screen.queryByRole('alert')).toBeNull()
})

it('blocks missing account metadata, then enables approval after a successful retry', async () => {
  const incomplete = record()
  incomplete.entries[0].account = null
  let voucher = incomplete
  vi.spyOn(api, 'get').mockImplementation(async url => ({
    data: url === '/original-documents' ? { items: [], total: 0 } : voucher,
  }))
  mount(<VoucherDetail />)
  expect(await screen.findByRole('alert')).toHaveTextContent('第 1 行科目')
  expect(approval()).toBeDisabled()
  fireEvent.click(approval())
  expect(api.post).not.toHaveBeenCalled()
  voucher = record()
  fireEvent.click(screen.getByText('重新加载'))
  await waitFor(() => expect(approval()).toBeEnabled())
})

it('keeps approval disabled while original documents load, fail or are missing', async () => {
  let attempt = 0
  vi.spyOn(api, 'get').mockImplementation(async url => {
    if (url !== '/original-documents') return { data: { ...record(), source: 'document' } }
    attempt++
    if (attempt === 1) throw new Error('offline')
    return { data: { items: attempt === 2 ? [] : [document], total: attempt === 2 ? 0 : 1 } }
  })
  mount(<VoucherDetail />)
  expect(await screen.findByRole('alert')).toHaveTextContent('关联原始凭证加载失败')
  expect(approval()).toBeDisabled()
  fireEvent.click(screen.getByText('重新加载'))
  expect(await screen.findByText('缺少关联的原始凭证')).toBeVisible()
  expect(approval()).toBeDisabled()
  fireEvent.click(screen.getByText('重新加载'))
  await waitFor(() => expect(approval()).toBeEnabled())
})

it('displays all pages of a voucher’s attachments before enabling review', async () => {
  vi.spyOn(api, 'get').mockImplementation(async (url, config) => {
    if (url !== '/original-documents') return { data: { ...record(), source: 'document' } }
    const page = config?.params.page
    const item = { ...document, id: 'doc' + page, file_name: '发票' + page + '.pdf' }
    return { data: { items: [item], total: 2, pages: 2 } }
  })
  mount(<VoucherDetail />)
  expect(await screen.findByText('发票2.pdf')).toBeVisible()
  expect(screen.getByText('发票1.pdf')).toBeVisible()
  expect(approval()).toBeEnabled()
})

it('blocks batch audit when even one selected voucher lacks its preparer', async () => {
  const items = [record(), { ...record(), id: 'v2', voucher_no: 'JZ-002', creator_name: null }]
  vi.spyOn(api, 'get').mockImplementation(async url => ({
    data: url === '/periods' ? { periods: [{ id: 'june', year: 2026, month: 6, status: 'open' }] } : { items, total: 2 },
  }))
  mount(<VoucherList />)
  fireEvent.click((await screen.findAllByRole('checkbox'))[0])
  expect(screen.getByRole('alert')).toHaveTextContent('JZ-002 制单人资料缺失')
  const batch = screen.getByRole('button', { name: '批量审核' })
  expect(batch).toBeDisabled()
  fireEvent.click(batch)
  expect(api.post).not.toHaveBeenCalled()
})

it('checks required archives and exact cents without treating zero attachments as an error', () => {
  const v = record()
  v.attachments = 0
  expect(reviewIssues(v)).toEqual([])
  v.entries[0].auxiliaries = []
  v.entries[0].debit_amount = '9999999999999999.01'
  v.entries[1].credit_amount = '9999999999999999.02'
  expect(reviewIssues(v)).toEqual(['第 1 行缺少部门辅助核算', '借贷金额不平衡'])
})
