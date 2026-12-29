import { type ReactNode } from 'react'
import { afterEach, beforeEach, it, vi, expect } from 'vitest'
import { screen, render, fireEvent, waitFor, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import VoucherList from '@/features/vouchers/VoucherList'
import api from '@/lib/api'
import { useUserStore } from '@/stores/userStore'

vi.mock('@tanstack/react-router', () => ({
  useNavigate: () => vi.fn(),
  useSearch: () => ({}),
  Link: ({ children }: { children: ReactNode }) => <a>{children}</a>,
}))

function row(id: string, status = 'submitted') {
  return {
    id, voucher_no: 'JZ-' + id, date: '2026-06-15', period_id: 'june', attachments: 0, status,
    review_version: id.padStart(64, '0'),
    linked_document_ids: [] as string[], creator_id: 'u1', creator_name: '陈会计', source: 'manual',
    entries: ['管理费用', '库存现金'].map((name, i) => ({
      id: String(i), row_number: i + 1, account: { id: name, name, code: i ? '1001' : '6602' },
      account_id: name, auxiliaries: [], summary: '办公费' + id,
      debit_amount: i ? '0' : '1000.05', credit_amount: i ? '1000.05' : '0',
    })),
  }
}

beforeEach(() => {
  useUserStore.getState().setUser({
    id: 'reviewer', username: 'manager', display_name: '张经理', role_id: 'mgr', is_enabled: true,
    permissions: ['voucher:audit'], created_at: '', updated_at: '',
  })
  useUserStore.setState({ permissions: new Set(['voucher:audit', 'voucher:post']) })
  HTMLDialogElement.prototype.showModal = function() { this.open = true }
  HTMLDialogElement.prototype.close = function() { this.open = false }
  vi.spyOn(api, 'post').mockResolvedValue({ data: {} })
})
afterEach(() => {
  useUserStore.setState(useUserStore.getInitialState())
  vi.restoreAllMocks()
})

async function show(rows = [row('001'), row('002')]) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  vi.spyOn(api, 'get').mockImplementation(async (url, config) => ({
    data: url === '/periods' ? { periods: [{ id: 'june', year: 2026, month: 6, status: 'open' }] } : { items: rows.filter(r => r.id.includes(config?.params?.keyword ?? '')), total: 25 },
  }))
  render(<QueryClientProvider client={client}><VoucherList /></QueryClientProvider>)
  await screen.findByText('JZ-001')
  return client
}

it('cannot act on a hidden row after changing search, status, date, sort or page', async () => {
  await show()
  const search = screen.getByPlaceholderText('凭证号/摘要...')
  fireEvent.click(screen.getAllByRole('checkbox')[1])
  fireEvent.change(search, { target: { value: '002' } })
  await screen.findByText('JZ-002')
  expect(screen.queryByText('JZ-001')).toBeNull()
  expect(screen.queryByText('批量审核')).toBeNull()
  expect(screen.getAllByRole('checkbox')[1]).not.toBeChecked()
  for (const change of [
    () => fireEvent.change(screen.getByLabelText('查询范围'), { target: { value: '' } }),
    () => fireEvent.change(screen.getByLabelText('状态'), { target: { value: 'draft' } }),
    () => fireEvent.change(document.querySelector('input[type=date]')!, { target: { value: '2026-06-01' } }),
    () => fireEvent.click(screen.getByText('凭证号')),
    () => fireEvent.click(screen.getByRole('button', { name: '2' })),
    () => fireEvent.click(screen.getByText('清除筛选')),
  ]) {
    fireEvent.click((await screen.findAllByRole('checkbox'))[1])
    expect(screen.getByText('批量审核')).toBeEnabled()
    change()
    await screen.findByText('JZ-002')
    expect(screen.queryByText('批量审核')).toBeNull()
  }
  expect(api.post).not.toHaveBeenCalled()
})

it('previews the exact eligible rows, submits only these and reports partial success', async () => {
  await show([row('001'), row('002'), row('003', 'posted')])
  vi.mocked(api.post).mockRejectedValueOnce({ response: { data: { error: { message: '已结账' } } } })
  expect(screen.getAllByRole('checkbox')[3]).toBeDisabled()
  fireEvent.click(screen.getAllByRole('checkbox')[0])
  fireEvent.click(screen.getByText('批量审核'))
  const modal = within(screen.getByRole('dialog'))
  expect(modal.getByText('JZ-001')).toBeVisible()
  expect(modal.getByText('JZ-002')).toBeVisible()
  expect(modal.queryByText('JZ-003')).toBeNull()
  expect(modal.getByText(/借方合计 2,000.10/)).toHaveTextContent(/贷方合计 2,000.10/)
  expect(api.post).not.toHaveBeenCalled()
  fireEvent.click(modal.getByText('确认审核'))
  expect(await modal.findByText('已结账')).toBeVisible()
  expect(modal.getByRole('status')).toHaveTextContent('已审核 1 张，未成功 1 张')
  expect(vi.mocked(api.post).mock.calls).toEqual(['001', '002'].map(id => [
    '/vouchers/' + id + '/audit', undefined, { headers: { 'If-Match': '"' + row(id).review_version + '"' } },
  ]))
  fireEvent.click(modal.getByText('关闭'))
  expect(screen.queryByText('批量审核')).toBeNull()
})

it('posts the version shown in the dialog and never retries a stale posting', async () => {
  const voucher = row('001', 'audited')
  await show([voucher])
  vi.mocked(api.post).mockRejectedValueOnce({
    response: { status: 412, data: { error: { message: '凭证已变更，请重新核对' } } },
  })
  fireEvent.click(screen.getAllByRole('checkbox')[1])
  fireEvent.click(screen.getByText('批量记账'))
  fireEvent.click(screen.getByText('确认记账'))
  expect(await screen.findByText('凭证已变更，请重新核对')).toBeVisible()
  expect(api.post).toHaveBeenCalledExactlyOnceWith('/vouchers/001/post', undefined, {
    headers: { 'If-Match': '"' + voucher.review_version + '"' },
  })
})

it('blocks a stale preview, and only offers posting on audited rows', async () => {
  const client = await show([row('001', 'audited')])
  fireEvent.click(screen.getAllByRole('checkbox')[1])
  expect(screen.queryByText('批量审核')).toBeNull()
  fireEvent.click(screen.getByText('批量记账'))
  client.setQueriesData({ queryKey: ['vouchers'] }, { items: [row('001', 'posted')], total: 1 })
  await waitFor(() => expect(screen.getByText('确认记账')).toBeDisabled())
  expect(api.post).not.toHaveBeenCalled()
})

it('hides selection from a preparer without batch permissions', async () => {
  useUserStore.setState({ permissions: new Set(['voucher:create']) })
  await show()
  expect(screen.queryAllByRole('checkbox')).toHaveLength(0)
})

it('cannot confirm a document voucher with missing electronic originals', async () => {
  await show([{ ...row('001'), source: 'document' }])
  vi.mocked(api.get).mockResolvedValue({ data: { total: 0, items: [] } })
  fireEvent.click(screen.getAllByRole('checkbox')[1])
  fireEvent.click(screen.getByText('批量审核'))
  expect(await screen.findByText(/原单缺失或加载失败/)).toBeVisible()
  expect(screen.getByText('确认审核')).toBeDisabled()
})

it('checks later-linked originals on manual vouchers even with no paper attachments', async () => {
  await show([{ ...row('001'), linked_document_ids: ['invoice'] }])
  const file = { id: 'invoice', voucher_id: '001', file_name: '办公用品.pdf', total_amount: '1000.05' }
  vi.mocked(api.get)
    .mockResolvedValueOnce({ data: { total: 1, items: [{ ...file, id: 'wrong' }] } })
    .mockResolvedValueOnce({ data: { total: 1, items: [file] } })
  fireEvent.click(screen.getAllByRole('checkbox')[1])
  fireEvent.click(screen.getByText('批量审核'))
  const retry = await screen.findByText(/原单缺失或加载失败/)
  expect(screen.getByText('确认审核')).toBeDisabled()
  fireEvent.click(retry)
  await waitFor(() => expect(screen.getByText('确认审核')).toBeEnabled())
  expect(screen.getByText(/办公用品.pdf/)).toHaveTextContent('1,000.05')
  expect(api.post).not.toHaveBeenCalled()
})
