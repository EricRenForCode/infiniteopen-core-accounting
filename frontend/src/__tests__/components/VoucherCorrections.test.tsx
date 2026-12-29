import type { ReactNode } from 'react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import VoucherDetail from '@/features/vouchers/VoucherDetail'
import type { Voucher } from '@/features/vouchers/useVouchers'
import api from '@/lib/api'
import type { Permission } from '@/lib/constants'
import { useUserStore } from '@/stores/userStore'

const navigate = vi.hoisted(() => vi.fn())
vi.mock('@tanstack/react-router', () => ({
  useNavigate: () => navigate,
  useParams: () => ({ voucherId: 'v1' }),
  Link: ({ children, params }: { children: ReactNode; params: { voucherId: string } }) =>
    <a href={'/vouchers/' + params.voucherId}>{children}</a>,
}))

const voucher: Voucher = {
  id: 'v1', voucher_no: 'JZ-004', date: '2026-06-15', period_id: 'june',
  creator_id: 'maker', creator_name: '陈会计', status: 'draft', source: 'manual',
  attachments: 0, rejections: [], review_version: 'a'.repeat(64), created_at: '', updated_at: '',
  entries: ['管理费用', '库存现金'].map((name, i) => ({
    id: 'e' + i, row_number: i + 1, account_id: name, summary: '办公用品',
    account: { id: name, name, code: i ? '1001' : '6602', dc_type: 'D', aux_types: [] },
    debit_amount: i ? '0' : '3468.09', credit_amount: i ? '3468.09' : '0', auxiliaries: [],
  })),
}
const headers = { 'If-Match': '"' + voucher.review_version + '"' }
const posted = { ...voucher, status: 'posted' as const, posted_at: '2026-06-15' }
const reversal = { ...voucher, id: 'v2', voucher_no: 'JZ-005', source: 'reversal', reversed_voucher_id: 'v1' }

beforeEach(() => {
  navigate.mockReset()
  HTMLDialogElement.prototype.showModal = function () { this.open = true }
  HTMLDialogElement.prototype.close = function () { this.open = false }
  vi.spyOn(api, 'post').mockResolvedValue({ data: reversal })
  vi.spyOn(api, 'delete').mockResolvedValue({ data: {} })
})
afterEach(() => {
  useUserStore.setState(useUserStore.getInitialState())
  vi.restoreAllMocks()
})

function open(record: Voucher, permissions: Permission[], options: {
  userId?: string; closed?: boolean; corrections?: Voucher[]
} = {}) {
  useUserStore.getState().setUser({
    id: options.userId ?? 'maker', username: 'user', display_name: '陈会计', role_id: 'r1',
    is_enabled: true, created_at: '', updated_at: '', permissions,
  })
  const june = { id: 'june', year: 2026, month: 6, status: options.closed ? 'closed' : 'open' }
  const july = { id: 'july', year: 2026, month: 7, status: 'open' }
  vi.spyOn(api, 'get').mockImplementation(async (url, config) => {
    if (url === '/periods') return { data: { periods: [july, june] } }
    if (url === '/vouchers/v1') return { data: record }
    if (url === '/original-documents') {
      const items = (record.linked_document_ids ?? []).map(id => ({
        id, voucher_id: record.id, file_name: '发票.pdf', status: 'voucher_created', document_type: 'invoice',
      }))
      return { data: { items, total: items.length } }
    }
    if (url === '/vouchers' && config?.params?.reversed_voucher_id === record.id) {
      return { data: { items: options.corrections ?? [] } }
    }
    throw new Error('Unexpected request ' + url)
  })
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(<QueryClientProvider client={client}><VoucherDetail /></QueryClientProvider>)
  return client
}

it.each(['draft', 'rejected'] as const)('confirms removal of an own %s and refreshes source documents', async status => {
  const client = open({ ...voucher, status, linked_document_ids: ['doc1'] }, ['voucher:delete:draft'])
  const remove = await screen.findByRole('button', { name: status === 'draft' ? '删除草稿' : '删除退回稿' })
  await waitFor(() => expect(remove).toBeEnabled())
  fireEvent.click(remove)
  const modal = within(screen.getByRole('dialog'))
  expect(modal.getByText(/1 张原始凭证/)).toHaveTextContent('待校对')
  expect(modal.getByText(/3,468.09/)).toBeVisible()
  fireEvent.click(modal.getByText('取消'))
  expect(api.delete).not.toHaveBeenCalled()
  fireEvent.click(remove)
  const invalidate = vi.spyOn(client, 'invalidateQueries')
  fireEvent.click(screen.getByText('确认删除'))
  await waitFor(() => expect(navigate).toHaveBeenCalledWith({ to: '/vouchers', replace: true }))
  expect(api.delete).toHaveBeenCalledExactlyOnceWith('/vouchers/v1', { headers })
  expect(invalidate).toHaveBeenCalled()
})

it.each([
  [voucher, 'other', ['voucher:delete:draft']],
  [voucher, 'maker', ['voucher:create']],
  [{ ...voucher, status: 'submitted' as const }, 'maker', ['voucher:delete:draft']],
  [posted, 'maker', ['voucher:delete:draft']],
] as [Voucher, string, Permission[]][])('hides unavailable actions for %s', async (record, userId, permissions) => {
  const client = open(record, permissions, { userId })
  await screen.findByText('JZ-004')
  await waitFor(() => expect(client.isFetching()).toBe(0))
  expect(screen.queryByRole('button', { name: /删除|冲销|记账/ })).toBeNull()
})

it('allows reversal only in the original open month from the voucher date onwards and prevents double clicks', async () => {
  open(posted, ['voucher:reverse', 'voucher:create'], { userId: 'manager' })
  const reverse = await screen.findByRole('button', { name: '冲销' })
  await waitFor(() => expect(reverse).toBeEnabled())
  fireEvent.click(reverse)
  const date = screen.getByLabelText('冲销日期')
  expect(date).toHaveValue(voucher.date)
  expect(date).toHaveAttribute('min', voucher.date)
  expect(date).toHaveAttribute('max', '2026-06-30')
  const confirm = screen.getByText('生成冲销草稿')
  for (const value of ['2026-06-14', '2026-07-01', '']) {
    fireEvent.change(date, { target: { value } })
    expect(confirm).toBeDisabled()
  }
  expect(api.post).not.toHaveBeenCalled()
  fireEvent.change(date, { target: { value: '2026-06-29' } })
  fireEvent.click(confirm)
  fireEvent.click(confirm)
  await waitFor(() => expect(navigate).toHaveBeenCalledWith({ to: '/vouchers/$voucherId', params: { voucherId: 'v2' } }))
  expect(api.post).toHaveBeenCalledExactlyOnceWith('/vouchers/v1/reverse', undefined, {
    params: { reversal_date: '2026-06-29' }, headers,
  })
})

it('links an existing reversal draft instead of offering another', async () => {
  open(posted, ['voucher:reverse', 'voucher:create'], { corrections: [reversal] })
  const link = await screen.findByRole('link', { name: /冲销凭证 JZ-005 · 草稿/ })
  expect(link).toHaveAttribute('href', '/vouchers/v2')
  expect(screen.queryByRole('button', { name: '冲销' })).toBeNull()
})

it('prevents a reverse-only role from creating a draft the maker cannot submit', async () => {
  open(posted, ['voucher:reverse', 'report:read'])
  expect(await screen.findByText(/开通创建凭证权限/)).toBeVisible()
  expect(screen.queryByRole('button', { name: '冲销' })).toBeNull()
  expect(api.post).not.toHaveBeenCalled()
})

it('retries a legacy reversal only when its discarded draft is confirmed by the server', async () => {
  const legacy = { ...posted, status: 'reversed' as const, retry_deleted_reversal: true }
  open(legacy, ['voucher:reverse', 'voucher:create'])
  expect(await screen.findByText(/旧版冲销草稿已删除/)).toBeVisible()
  const button = screen.getByRole('button', { name: '冲销' })
  await waitFor(() => expect(button).toBeEnabled())
  fireEvent.click(button)
  fireEvent.click(screen.getByRole('button', { name: '生成冲销草稿' }))
  await waitFor(() => expect(api.post).toHaveBeenCalledExactlyOnceWith(
    '/vouchers/v1/reverse', undefined, { params: { reversal_date: voucher.date }, headers },
  ))
})

it.each([false, true])('does not retry an unconfirmed or already linked reversal (linked=%s)', async linked => {
  const legacy = { ...posted, status: 'reversed' as const, retry_deleted_reversal: linked || undefined }
  const client = open(legacy, ['voucher:reverse', 'voucher:create'], { corrections: linked ? [reversal] : [] })
  await screen.findByText('JZ-004')
  await waitFor(() => expect(client.isFetching()).toBe(0))
  expect(screen.queryByRole('button', { name: '冲销' })).toBeNull()
})

it('does not let an open working month override a closed original period', async () => {
  open(posted, ['voucher:reverse', 'voucher:create'], { closed: true })
  await screen.findByText(/原凭证期间已结账/)
  expect(screen.queryByRole('button', { name: '冲销' })).toBeNull()
})

it('posts only the displayed audited version, links the original and stops on a stale decision', async () => {
  open({ ...voucher, status: 'audited', reversed_voucher_id: 'original' }, ['voucher:post'])
  vi.mocked(api.post).mockRejectedValueOnce({ response: { status: 412, data: { error: { message: '凭证已变更' } } } })
  const post = await screen.findByRole('button', { name: '记账' })
  expect(screen.getByRole('link', { name: '查看原凭证' })).toHaveAttribute('href', '/vouchers/original')
  await waitFor(() => expect(post).toBeEnabled())
  fireEvent.click(post)
  expect(screen.getByRole('dialog')).toHaveTextContent('记账后将抵销原凭证')
  fireEvent.click(screen.getByText('确认记账'))
  expect(await screen.findByRole('alert')).toHaveTextContent('凭证已变更')
  expect(api.post).toHaveBeenCalledExactlyOnceWith('/vouchers/v1/post', undefined, { headers })
  expect(post).toBeDisabled()
  expect(navigate).not.toHaveBeenCalled()
})
