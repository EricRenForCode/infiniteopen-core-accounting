import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import api from '@/lib/api'
import { createDemoState, handleLedger } from '@/demo/ledger'
import { currency, isException, totals, type Batch, type Preview } from './batch'
import { fileError, manifest, uploadFiles } from './upload'
import Workbench from './Workbench'
import { EntryList } from './Fields'
import { readRetry } from './catalog'

vi.mock('@tanstack/react-router', () => ({
  Link: ({ children }: { children: React.ReactNode }) => <span>{children}</span>,
  useNavigate: () => vi.fn(),
}))

beforeEach(() => {
  HTMLDialogElement.prototype.showModal = function () {
    this.open = true
  }
  HTMLDialogElement.prototype.close = function () {
    this.open = false
  }
})
afterEach(() => vi.restoreAllMocks())

it('recovers a limited batch read after reload without retrying authorization failures', async () => {
  const throttled = { response: { status: 503 } }
  const queryFn = vi
    .fn()
    .mockRejectedValueOnce(throttled)
    .mockRejectedValueOnce(throttled)
    .mockResolvedValue('ready')
  const client = new QueryClient()
  const result = await client.fetchQuery({
    queryKey: ['batch'],
    queryFn,
    ...readRetry,
    retryDelay: 0,
  })
  expect(result).toBe('ready')
  expect(queryFn).toHaveBeenCalledTimes(3)
  expect(readRetry.retry(3, throttled)).toBe(false)
  expect(readRetry.retry(0, { response: { status: 403 } })).toBe(false)
  expect(readRetry.retryDelay(1, throttled)).toBe(4000)
  expect(readRetry.retryDelay(0, { response: { headers: { 'retry-after': '10' } } })).toBe(10000)
  client.clear()
})

it('shows the auxiliary code and name from the confirmation without a live lookup', () => {
  render(
    <EntryList
      catalog={{ accounts: [], templates: [], failed: false }}
      entries={[
        {
          account_code: '6602',
          summary: '办公用品',
          debit_amount: '100.00',
          credit_amount: '0.00',
          auxiliaries: [{ aux_type: '部门', department_id: 'dept-id', code: 'D01', name: '研发部' }],
        },
      ]}
    />,
  )
  expect(screen.getByText('部门 · D01 研发部')).toBeInTheDocument()
})

function demo() {
  const state = createDemoState()
  function send<T = Batch>(method: string, route: string, body?: unknown) {
    return handleLedger(state, { method, path: '/invoice-batches' + route, body, params: {} }) as T
  }
  const batch = send('POST', '', { period_id: '2026-06', files: [] })
  const url = '/' + batch.id
  function preview() {
    const ids = batch.items.filter((i) => i.status === 'ready').map((i) => i.id)
    return send<Preview>('POST', url + '/preview', { item_ids: ids })
  }
  return { state, batch, send, preview, url }
}

describe('batch exercise in the isolated demo ledger', () => {
  it.each([true, false])('creates exactly 46 linked drafts in either order, early approval=%s', (early) => {
    const { state, batch, send, preview, url } = demo()
    const initial = state.vouchers.length
    expect(batch.items.filter(isException)).toHaveLength(8)
    const snap = preview()
    expect(snap.items).toHaveLength(42)
    expect(state.vouchers).toHaveLength(initial)
    if (early) send('POST', url + '/confirm', { confirmation_id: snap.id })
    send('POST', url + '/apply', {
      items: batch.items.slice(42, 46).map(({ id, version }) => ({ id, version })),
      debit_code: '6602',
    })
    for (const i of batch.items.slice(46)) {
      send('PATCH', url + '/items/' + i.id, {
        version: i.version,
        action: i.fields.total_amount ? 'exclude' : 'defer',
        reason: '已核实',
      })
    }
    expect(() => send('POST', url + '/confirm', { confirmation_id: snap.id })).toThrow()
    const reviewed = preview()
    expect(reviewed.items).toHaveLength(early ? 4 : 46)
    send('POST', url + '/confirm', { confirmation_id: reviewed.id })
    expect(() => send('POST', url + '/confirm', { confirmation_id: reviewed.id })).toThrow()
    expect(batch.items.filter((i) => i.status === 'excluded')).toHaveLength(3)
    expect(batch.items.filter((i) => i.status === 'deferred')).toHaveLength(1)
    const drafts = state.vouchers.slice(initial)
    expect(drafts).toHaveLength(46)
    expect(drafts.every((d) => d.status === 'draft' && d.linked_document_ids?.length === 1)).toBe(true)
    expect(new Set(drafts.map((d) => d.voucher_no)).size).toBe(46)
    expect(state.documents.filter((d) => d.voucher_id)).toHaveLength(46)
  })
  it('never creates file slots from external files in demo', () => {
    const { send } = demo()
    expect(() => send('POST', '', { files: [{ file_name: 'secret.pdf' }], period_id: '2026-06' })).toThrow()
    expect(send('PUT', '/sample-batch/files/slot-1')).toBeUndefined()
  })
})

describe('file queue', () => {
  it('bounds concurrency and finalizes only after all distinct slots are received', async () => {
    const files = Array.from({ length: 50 }, () => new File(['abc'], 'same.pdf'))
    expect(fileError(files)).toBeUndefined()
    expect(fileError([...files, files[0]])).toMatch(/50/)
    expect(fileError([new File(['test'], 'invoice.exe')])).toBeTruthy()
    const slots = manifest(files)
    expect(new Set(slots.map((s) => s.client_file_id)).size).toBe(50)
    const batch = { id: 'b', items: slots.map((s) => ({ ...s, status: 'pending' })) } as Batch
    const ready = {
      ...batch,
      status: 'uploading',
      items: batch.items.map((i) => ({ ...i, document_id: i.client_file_id })),
    }
    let active = 0,
      max = 0
    const put = vi.spyOn(api, 'put').mockImplementation(async () => {
      max = Math.max(max, ++active)
      await Promise.resolve()
      active--
      return { data: ready }
    })
    vi.spyOn(api, 'get').mockResolvedValue({ data: ready })
    const post = vi.spyOn(api, 'post').mockResolvedValue({ data: { ...ready, status: 'processing' } })
    const result = await uploadFiles(
      batch,
      new Map(slots.map((s, i) => [s.client_file_id, files[i]])),
      new AbortController().signal,
      vi.fn(),
    )
    expect(max).toBe(2)
    expect(put).toHaveBeenCalledTimes(50)
    expect(post).toHaveBeenCalledTimes(1)
    expect(result.batch.status).toBe('processing')
  })

  it('keeps failed slots for explicit re-upload or exclusion', async () => {
    const { batch } = demo()
    batch.status = 'uploading'
    const slot = batch.items[0]
    slot.document_id = null
    slot.status = 'pending'
    vi.spyOn(api, 'put').mockRejectedValue({ response: { status: 413 } })
    vi.spyOn(api, 'get').mockResolvedValue({ data: batch })
    const post = vi.spyOn(api, 'post')
    const result = await uploadFiles(
      batch,
      new Map([[slot.client_file_id, new File(['x'], 'bill.jpg')]]),
      new AbortController().signal,
      vi.fn(),
    )
    expect(result.errors[slot.client_file_id]).toMatch(/限制/)
    expect(post).not.toHaveBeenCalled()
  })
})

it('never rounds cents or treats an unreadable amount as zero', () => {
  const p = demo().preview()
  p.items[0].entries[0].debit_amount = '9999999999999999.99'
  expect(currency(totals(p)[0][1].debit)).toBe('¥10,000,000,000,009,224.99')
  expect(currency()).toBe('金额未知')
})

function view(write: boolean) {
  const { batch, preview } = demo()
  const data = preview()
  const post = vi
    .spyOn(api, 'post')
    .mockResolvedValueOnce({ data })
    .mockResolvedValue({ data: { id: data.id } })
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={queryClient}>
      <Workbench
        batch={batch}
        catalog={{ accounts: [], templates: [], failed: false }}
        period="2026年6月"
        canWrite={write}
        refresh={vi.fn()}
        update={vi.fn()}
      />
    </QueryClientProvider>,
  )
  return { post, data }
}

it('shows exceptions first and requires a separate snapshot approval', async () => {
  const { post, data } = view(true)
  expect(screen.getAllByRole('button', { name: '核对' })).toHaveLength(8)
  expect(screen.queryByText('日常办公耗材-1.svg')).not.toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: '预览 42 张凭证草稿' }))
  const button = await screen.findByRole('button', { name: '确认生成 42 张凭证草稿' })
  expect(post).toHaveBeenCalledTimes(1)
  fireEvent.click(button)
  await waitFor(() => expect(post).toHaveBeenCalledTimes(2))
  expect(post.mock.calls[1][1]).toEqual({ confirmation_id: data.id, idempotency_key: data.id })
})

it('supports preview with writes disabled', async () => {
  const { post } = view(false)
  fireEvent.click(screen.getByRole('button', { name: '预览 42 张凭证草稿' }))
  const button = await screen.findByRole('button', { name: '确认生成 42 张凭证草稿' })
  expect(button).toBeDisabled()
  fireEvent.click(button)
  expect(post).toHaveBeenCalledTimes(1)
})
