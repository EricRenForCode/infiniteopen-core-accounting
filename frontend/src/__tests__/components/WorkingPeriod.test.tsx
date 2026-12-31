import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { useAppStore } from '@/stores/appStore'
import { Header } from '@/components/layout/Header'
import DashboardPage from '@/features/dashboard/DashboardPage'
import GeneralLedger from '@/features/ledgers/GeneralLedger'
import IncomeStatement from '@/features/reports/IncomeStatement'
import PeriodClose from '@/features/period/PeriodClose'
import VoucherForm from '@/features/vouchers/VoucherForm'
import VoucherList from '@/features/vouchers/VoucherList'
import DocumentDetail from '@/features/documents/DocumentDetail'
import DraftPeriodDialog from '@/features/documents/DraftPeriodDialog'
import api from '@/lib/api'
import { periodDates } from '@/lib/periodDates'

const navigate = vi.hoisted(() => vi.fn())
vi.mock('@tanstack/react-router', () => ({
  Link: ({ children }: { children: React.ReactNode }) => <>{children}</>,
  useNavigate: () => navigate,
  useParams: () => ({ documentId: 'doc' }),
  useSearch: () => ({}),
}))

const periods = [
  { id: 'jul', year: 2026, month: 7, status: 'open' },
  { id: 'jun', year: 2026, month: 6, status: 'open' },
  { id: 'may', year: 2026, month: 5, status: 'closed' },
]

function show(ui: React.ReactNode) {
  const client = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity, retry: false } } })
  client.setQueryData(['periods'], { periods })
  return render(<QueryClientProvider client={client}><Header />{ui}</QueryClientProvider>)
}

// jsdom does not implement native modal dialogs.
beforeEach(() => {
  if (typeof HTMLDialogElement.prototype.showModal === 'function') return
  HTMLDialogElement.prototype.showModal = function () { this.open = true }
  HTMLDialogElement.prototype.close = function () { this.open = false }
})

afterEach(() => {
  vi.restoreAllMocks()
  navigate.mockReset()
  useAppStore.setState({ periodSelection: null })
})

it('follows the work month until a local ledger lookup, without changing the voucher date', async () => {
  const get = vi.spyOn(api, 'get').mockImplementation(() => new Promise(() => {}))
  const post = vi.spyOn(api, 'post')
  show(<><DashboardPage /><GeneralLedger /><IncomeStatement /><PeriodClose /><VoucherForm /></>)
  const work = screen.getByLabelText('工作期间')
  const ledger = screen.getByLabelText('账簿期间')
  const date = screen.getByLabelText('凭证日期') as HTMLInputElement
  async function expectMonth(id: string) {
    expect(work).toHaveValue(id)
    expect(ledger).toHaveValue(id)
    await waitFor(() => {
      for (const endpoint of ['/dashboard/summary', '/statements/income', '/carry-forward/check']) {
        expect(get).toHaveBeenCalledWith(endpoint, { params: { period_id: id } })
      }
    })
  }
  await expectMonth('jun')
  expect(date.value).toMatch(/^2026-06-/)
  fireEvent.change(work, { target: { value: 'jul' } })
  await expectMonth('jul')
  expect(date.value).toMatch(/^2026-07-/)
  expect(screen.getByText(/前期未结/)).toBeInTheDocument()
  fireEvent.change(date, { target: { value: '2026-07-16' } })
  fireEvent.change(ledger, { target: { value: 'jun' } })
  expect(ledger).toHaveValue('jun')
  expect(work).toHaveValue('jul')
  expect(date).toHaveValue('2026-07-16')
  fireEvent.change(work, { target: { value: 'jun' } })
  expect(date).toHaveValue('2026-07-16')
  expect(screen.getByText(/2026-06-01 至 2026-06-30/)).toBeInTheDocument()
  fireEvent.keyDown(window, { key: 'Enter', ctrlKey: true })
  fireEvent.change(work, { target: { value: 'may' } })
  expect(screen.getByText(/所选期间已结账/)).toBeInTheDocument()
  expect(post).not.toHaveBeenCalled()
})

it('scopes the voucher list to the work month until all periods are explicitly chosen', async () => {
  const get = vi.spyOn(api, 'get').mockImplementation(() => new Promise(() => {}))
  show(<VoucherList />)
  const scope = screen.getByLabelText(/查询范围/)
  expect(scope).toHaveValue('jun')
  await waitFor(() => expect(get).toHaveBeenCalledWith('/vouchers', {
    params: expect.objectContaining({ period_id: 'jun' }),
  }))
  fireEvent.change(scope, { target: { value: '' } })
  await waitFor(() => expect(get).toHaveBeenLastCalledWith('/vouchers', {
    params: expect.not.objectContaining({ period_id: expect.anything() }),
  }))
  fireEvent.change(screen.getByLabelText('工作期间'), { target: { value: 'jul' } })
  expect(screen.getByLabelText(/查询范围/)).toHaveValue('jul')
  await waitFor(() => expect(get).toHaveBeenLastCalledWith('/vouchers', {
    params: expect.objectContaining({ period_id: 'jul' }),
  }))
})

it('requires an explicit reviewed date before creating an out-of-month draft', async () => {
  const cancel = vi.fn()
  const post = vi.spyOn(api, 'post').mockResolvedValue({ data: { voucher_id: 'v1' } })
  const open = () => show(<DraftPeriodDialog documentId="doc" issueDate="2026-08-16" onCancel={cancel} />)
  const first = open()
  expect(screen.getByText('2026-08-16')).toBeInTheDocument()
  expect(screen.getByText(/票据日期不在所选期间/)).toBeInTheDocument()
  expect(screen.getByLabelText('拟制凭证日期')).toHaveValue('')
  expect(screen.getByText('确认生成草稿')).toBeDisabled()
  fireEvent.change(screen.getByLabelText('入账期间'), { target: { value: 'jul' } })
  fireEvent.click(screen.getByText('取消'))
  expect(cancel).toHaveBeenCalledOnce()
  expect(post).not.toHaveBeenCalled()
  expect(screen.getByLabelText('工作期间')).toHaveValue('jun')
  first.unmount()
  open()
  const date = screen.getByLabelText('拟制凭证日期')
  const confirm = screen.getByText('确认生成草稿')
  fireEvent.change(date, { target: { value: '2026-06-25' } })
  expect(confirm).toBeDisabled()
  fireEvent.click(screen.getByRole('checkbox'))
  expect(confirm).toBeEnabled()
  fireEvent.change(screen.getByLabelText('入账期间'), { target: { value: 'jul' } })
  expect(date).toHaveValue('2026-06-25')
  expect(confirm).toBeDisabled()
  fireEvent.change(date, { target: { value: '2026-07-25' } })
  expect(screen.getByRole('checkbox')).not.toBeChecked()
  fireEvent.click(screen.getByRole('checkbox'))
  fireEvent.click(confirm)
  await waitFor(() => expect(post).toHaveBeenCalledWith('/original-documents/doc/create-voucher-draft', {
    period_id: 'jul', voucher_date: '2026-07-25', issue_date: '2026-08-16', confirm_date_change: true,
  }))
  expect(post).toHaveBeenCalledOnce()
  await waitFor(() => expect(screen.getByLabelText('工作期间')).toHaveValue('jul'))
  expect(navigate).toHaveBeenCalledWith({ to: '/vouchers/$voucherId', params: { voucherId: 'v1' } })
})

it('preserves the original issue date in an open work month and handles leap days', () => {
  expect(periodDates({ id: 'feb', year: 2024, month: 2, status: 'open' }).max).toBe('2024-02-29')
  show(<DraftPeriodDialog documentId="doc" issueDate="2026-06-15" onCancel={vi.fn()} />)
  expect(screen.getByLabelText('拟制凭证日期')).toHaveValue('2026-06-15')
  expect(screen.getByText('确认生成草稿')).toBeEnabled()
  expect(screen.queryByRole('checkbox')).not.toBeInTheDocument()
})


it('only requests attachable drafts and reports a concurrent submission', async () => {
  const get = vi.spyOn(api, 'get').mockImplementation(async path => ({
    data: path === '/vouchers'
      ? { items: [{ id: 'v1', voucher_no: '记-001', date: '2026-06-15', status: 'draft' }] }
      : { id: 'doc', file_name: '发票', status: 'recognized', issue_date: '2026-06-15',
          content_type: 'text/plain', document_type: 'invoice', recognized_fields: { suggested_entries: [] } },
  }))
  const message = '仅草稿和已退回的凭证可以追加原始凭证'
  vi.spyOn(api, 'post').mockRejectedValue({ response: { data: { error: { message } } } })
  show(<DocumentDetail />)
  fireEvent.click(await screen.findByText('关联已有凭证'))
  fireEvent.click(await screen.findByText('记-001'))
  expect(get).toHaveBeenCalledWith('/vouchers', { params: expect.objectContaining({ attachable_only: true }) })
  expect(await screen.findByText(message)).toBeVisible()
})

it('requires unsaved document corrections to be saved before reviewing the posting date', async () => {
  const doc = {
    id: 'doc', file_name: '差旅报销', status: 'recognized', issue_date: '2026-08-16',
    content_type: 'text/plain', document_type: 'invoice', recognized_fields: { suggested_entries: [] },
  }
  vi.spyOn(api, 'get').mockImplementation(async () => ({ data: { ...doc } }))
  const save = vi.spyOn(api, 'put').mockImplementation(async () => {
    doc.issue_date = '2026-07-15'
    return { data: { ...doc } }
  })
  const post = vi.spyOn(api, 'post')
  show(<DocumentDetail />)
  const create = await screen.findByText('生成凭证草稿')
  fireEvent.change(screen.getByLabelText('票据日期'), { target: { value: '2026-07-15' } })
  expect(create).toBeDisabled()
  expect(screen.getByText(/请先保存校对/)).toBeInTheDocument()
  fireEvent.click(screen.getByText('保存校对'))
  await waitFor(() => expect(create).toBeEnabled())
  expect(save).toHaveBeenCalledWith('/original-documents/doc', expect.objectContaining({ issue_date: '2026-07-15' }))
  fireEvent.click(create)
  expect(screen.getByText('2026-07-15')).toBeInTheDocument()
  fireEvent.click(screen.getByText('取消'))
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  expect(post).not.toHaveBeenCalled()
})
