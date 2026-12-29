import { beforeEach, describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { useUserStore } from '@/stores/userStore'
import VoucherDetail from '@/features/vouchers/VoucherDetail'
import VoucherForm from '@/features/vouchers/VoucherForm'

const api = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn(), put: vi.fn() }))
const navigate = vi.hoisted(() => vi.fn())
const search = vi.hoisted(() => vi.fn())
vi.mock('@/lib/api', () => ({ default: api }))
vi.mock('@tanstack/react-router', async (importOriginal) => ({
  ...await importOriginal<typeof import('@tanstack/react-router')>(),
  useNavigate: () => navigate,
  useParams: () => ({ voucherId: 'v1' }),
  useSearch: search,
}))

const period = { id: 'p1', year: 2026, month: 6, status: 'open' }
const accounts = [
  { id: 'expense', code: '6602', name: '管理费用', aux_types: [], is_enabled: true },
  { id: 'cash', code: '1001', name: '库存现金', aux_types: [], is_enabled: true },
]
const note = {
  id: 'r1', reviewer_id: 'reviewer', reviewer_name: '王经理',
  rejected_at: '2026-06-10T05:00:00Z', reason: '请注明票号',
}
const initial = {
  id: 'v1', voucher_no: 'JZ-2026-06-001', date: '2026-06-09', period_id: period.id,
  attachments: 2, creator_id: 'maker', creator_name: '小李', source: 'manual',
  status: 'draft', rejections: [], created_at: '2026-06-09T05:00:00Z',
  entries: [
    {
      id: '1', row_number: 1, account_id: 'expense', account: { ...accounts[0], aux_types: ['部门'], quantity_unit: '件' },
      summary: '交通费', debit_amount: '20.00', credit_amount: '0.00', quantity: '2.0000', price: '10.0000',
      auxiliaries: [{ id: 'aux1', aux_type: '部门', department: { id: 'd1', name: '财务部' } }],
    },
    {
      id: '2', row_number: 2, account_id: 'cash', account: accounts[1],
      summary: '现金支付', debit_amount: '0.00', credit_amount: '20.00', auxiliaries: [],
    },
  ],
}
const submitted = { ...initial, status: 'submitted', review_version: 'b'.repeat(64) }
const returned = { ...initial, status: 'rejected', rejections: [note] }
const failure = { response: { data: { error: { message: '期间已结账' } } } }

function openPage(userId: 'maker' | 'reviewer', status = 'draft', create = false) {
  useUserStore.getState().setUser({
    id: userId, username: userId, display_name: userId, role_id: 'user', is_enabled: true,
    permissions: ['voucher:create', 'voucher:edit:own', 'voucher:audit'],
    created_at: '', updated_at: '',
  })
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  api.get.mockImplementation(async (url: string) => {
    if (url === '/vouchers/v1') return { data: status === 'rejected' ? returned : { ...initial, status, review_version: 'a'.repeat(64) } }
    if (url === '/original-documents') return { data: { items: [], total: 0 } }
    if (url === '/periods/current') return { data: period }
    if (url === '/periods') return { data: { periods: [period] } }
    if (url.startsWith('/auxiliaries/')) {
      return { data: { items: [{ id: 'd1', name: '财务部', code: 'D1', is_enabled: true }] } }
    }
    if (url === '/original-documents/doc1') {
      return { data: {
        file_name: '原票.pdf', issue_date: initial.date,
        recognized_fields: {
          suggested_entries: initial.entries.map((e) => ({ ...e, account_code: e.account.code })),
        },
      } }
    }
    if (url.startsWith('/accounts')) return { data: { accounts } }
    throw new Error('Unexpected GET ' + url)
  })
  render(
    <QueryClientProvider client={client}>
      {create ? <VoucherForm /> : <VoucherDetail />}
    </QueryClientProvider>,
  )
}

describe('凭证送审和退回', () => {
  beforeEach(() => {
    vi.resetAllMocks()
    search.mockReturnValue({})
  })

  it.each([['保存草稿', false], ['提交审核', true]] as const)('新凭证 %s 与原票关联一次提交', async (label, submit) => {
    search.mockReturnValue({ documentId: 'doc1' })
    api.post.mockResolvedValue({ data: submit ? submitted : initial })
    openPage('maker', 'draft', true)
    await screen.findByDisplayValue('交通费')
    fireEvent.click(screen.getByRole('button', { name: label }))
    await waitFor(() => expect(navigate).toHaveBeenCalled())
    expect(api.post).toHaveBeenCalledTimes(1)
    expect(api.post).toHaveBeenCalledWith('/vouchers', expect.objectContaining({
      period_id: 'p1', submit_for_review: submit, original_document_id: 'doc1',
    }))
  })

  it('快捷键按最新输入保存草稿，不会送审', async () => {
    api.post.mockResolvedValue({ data: initial })
    search.mockReturnValue({ documentId: 'doc1' })
    openPage('maker', 'draft', true)
    const summary = await screen.findByDisplayValue('交通费')
    fireEvent.change(summary, { target: { value: '交通费 明细补录' } })
    fireEvent.keyDown(window, { ctrlKey: true, key: 'Enter' })
    await waitFor(() => expect(api.post).toHaveBeenCalledTimes(1))
    expect(api.post).toHaveBeenCalledWith('/vouchers', expect.objectContaining({
      submit_for_review: false,
      entries: expect.arrayContaining([expect.objectContaining({ summary: '交通费 明细补录' })]),
    }))
  })

  it('审核预览使用分录快照中的数量单位和单价', async () => {
    openPage('reviewer', 'submitted')
    expect((await screen.findAllByText('数量 2.0000 件')).length).toBeGreaterThan(0)
    expect(screen.getAllByText('单价 10.0000').length).toBeGreaterThan(0)
  })

  it('审核人不能审批或修改未送审的草稿', async () => {
    openPage('reviewer')
    await screen.findByText('草稿')
    for (const name of ['审核通过', '驳回', '修改凭证', '提交审核']) {
      expect(screen.queryByRole('button', { name })).not.toBeInTheDocument()
    }
  })

  it('制单人能提交草稿，不能自审', async () => {
    api.post.mockResolvedValue({ data: submitted })
    openPage('maker')
    fireEvent.click(await screen.findByRole('button', { name: '提交审核' }))
    await screen.findByText('待审核')
    expect(api.post).toHaveBeenCalledWith('/vouchers/v1/submit')
    expect(screen.queryByRole('button', { name: '审核通过' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '修改凭证' })).not.toBeInTheDocument()
  })

  it('驳回失败保留意见，成功后展示服务端返回的人、时间、原因', async () => {
    api.post.mockRejectedValueOnce(failure).mockResolvedValueOnce({ data: returned })
    openPage('reviewer', 'submitted')
    fireEvent.click(await screen.findByRole('button', { name: '驳回' }))
    const confirm = screen.getByRole('button', { name: '确认驳回' })
    const input = screen.getByRole('textbox', { name: /驳回原因/ })
    fireEvent.change(input, { target: { value: '  ' } })
    expect(confirm).toBeDisabled()
    fireEvent.change(input, { target: { value: note.reason } })
    fireEvent.click(confirm)
    expect(await screen.findByRole('alert')).toHaveTextContent('期间已结账')
    expect(input).toHaveValue(note.reason)
    expect(screen.queryByText('已退回')).not.toBeInTheDocument()
    fireEvent.click(confirm)
    await screen.findByText('已退回')
    expect(api.post).toHaveBeenLastCalledWith('/vouchers/v1/reject', { reason: note.reason })
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(screen.getByText(note.reason)).toBeInTheDocument()
    expect(screen.getByText(note.reviewer_name)).toBeInTheDocument()
    expect(document.querySelector('time')).toHaveAttribute('datetime', note.rejected_at)
  })

  it('原单修改失败保留输入，重提时保留辅助、数量、单价和票号', async () => {
    api.put.mockRejectedValueOnce(failure).mockResolvedValueOnce({ data: { ...returned, status: 'submitted' } })
    openPage('maker', 'rejected')
    await screen.findByText(note.reason)
    fireEvent.click(screen.getByRole('button', { name: '修改凭证' }))
    const input = await screen.findByDisplayValue('交通费')
    fireEvent.change(input, { target: { value: '交通费 票号 123' } })
    const submit = screen.getByRole('button', { name: '重新提交审核' })
    fireEvent.click(submit)
    expect(await screen.findByRole('alert')).toHaveTextContent('期间已结账')
    expect(input).toHaveValue('交通费 票号 123')
    expect(navigate).not.toHaveBeenCalled()
    expect(api.post).not.toHaveBeenCalled()
    fireEvent.click(submit)
    await screen.findByText('待审核')
    expect(api.put).toHaveBeenLastCalledWith('/vouchers/v1', expect.objectContaining({
      submit_for_review: true, date: initial.date, attachments: 2,
      entries: expect.arrayContaining([expect.objectContaining({
        row_number: 1, account_id: 'expense', summary: '交通费 票号 123',
        quantity: '2.0000', price: '10.0000', debit_amount: '20.00',
        auxiliaries: [{ aux_type: '部门', department_id: 'd1' }],
      })]),
    }))
    expect(screen.getByText(note.reason)).toBeInTheDocument()
  })
})
