import { type ReactNode } from 'react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import VoucherList from '@/features/vouchers/VoucherList'
import { VoucherPrintButton } from '@/features/vouchers/VoucherPrintButton'
import type { Voucher } from '@/features/vouchers/useVouchers'
import api from '@/lib/api'
import { useUserStore } from '@/stores/userStore'

vi.mock('@tanstack/react-router', () => ({
  useNavigate: () => vi.fn(),
  useSearch: () => ({}),
  Link: ({ children }: { children: ReactNode }) => <a>{children}</a>,
}))

const voucher: Voucher = {
  id: 'v1', voucher_no: 'JZ-001', date: '2026-06-15', period_id: 'june', status: 'posted',
  review_version: 'a'.repeat(64), attachments: 2, source: 'manual', creator_id: 'u1', rejections: [],
  created_at: '', updated_at: '', creator_name: '陈会计', auditor_name: '张经理',
  entries: ['管理费用', '库存现金'].map((name, i) => ({
    id: String(i), row_number: i + 1, account_id: name, summary: i ? '支付' : '<img src=x>',
    account: { id: name, name, code: i ? '1001' : '6602', aux_types: [], dc_type: 'D' },
    auxiliaries: i ? [] : [{ id: 'd', aux_type: '部门', department: { id: 'd1', name: '销售部' } }],
    debit_amount: i ? '0' : '1000.05', credit_amount: i ? '1000.05' : '0',
  })),
}

beforeEach(() => {
  useUserStore.setState({ permissions: new Set(['report:export']) })
})
afterEach(() => {
  useUserStore.setState(useUserStore.getInitialState())
  vi.restoreAllMocks()
})

function mountList() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(<QueryClientProvider client={client}><VoucherList /></QueryClientProvider>)
}

function page(url: string) {
  return url === '/periods'
    ? { periods: [{ id: 'june', year: 2026, month: 6, status: 'open' }] }
    : { items: [voucher], total: 42 }
}

it('downloads every filtered page using the exact list scope, dates, status, keyword and order', async () => {
  const file = new Blob(['workbook'], { type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet' })
  const href = vi.spyOn(URL, 'createObjectURL').mockReturnValue('blob:vouchers')
  const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
  const get = vi.spyOn(api, 'get').mockImplementation(async url => url === '/vouchers/export'
    ? { data: file, headers: { 'content-disposition': 'attachment; filename="vouchers-20260621-103010.xlsx"' } }
    : { data: page(url) })
  const { container } = mountList()
  await screen.findByText('JZ-001')
  expect(screen.getByText(/所有页的筛选结果/)).toBeVisible()
  fireEvent.change(screen.getByPlaceholderText('凭证号/摘要...'), { target: { value: '支付' } })
  fireEvent.change(screen.getByLabelText('状态'), { target: { value: 'posted' } })
  const dates = container.querySelectorAll('input[type="date"]')
  fireEvent.change(dates[0], { target: { value: '2026-06-01' } })
  fireEvent.change(dates[1], { target: { value: '2026-06-30' } })
  async function download() {
    const button = await screen.findByRole('button', { name: '导出 Excel' })
    await waitFor(() => expect(button).toBeEnabled())
    fireEvent.click(button)
    await waitFor(() => expect(button).toBeEnabled())
    const params = get.mock.calls.filter(([url]) => url === '/vouchers').at(-1)?.[1]?.params
    const exported = get.mock.calls.filter(([url]) => url === '/vouchers/export').at(-1)?.[1]
    expect(exported?.responseType).toBe('blob')
    expect(params).toEqual({ ...exported?.params, page: 1, page_size: 20 })
    return exported?.params
  }
  expect(await download()).toEqual({
    keyword: '支付', period_id: 'june', status: 'posted', date_from: '2026-06-01',
    date_to: '2026-06-30', sort: 'date', order: 'desc',
  })
  expect(href).toHaveBeenCalledWith(file)
  expect(click.mock.instances[0]).toHaveProperty('download', 'vouchers-20260621-103010.xlsx')
  fireEvent.change(screen.getByLabelText('查询范围'), { target: { value: '' } })
  expect(await download()).not.toHaveProperty('period_id')
})

it('keeps the list usable after an export failure and hides both controls without permission', async () => {
  vi.spyOn(api, 'get').mockImplementation(async url => {
    if (url === '/vouchers/export') throw { response: { status: 403 } }
    return { data: page(url) }
  })
  mountList()
  render(<VoucherPrintButton voucher={voucher} />)
  await screen.findByText('JZ-001')
  fireEvent.click(screen.getByText('导出 Excel'))
  expect(await screen.findByRole('alert')).toHaveTextContent('没有凭证导出权限')
  expect(screen.getByText('导出 Excel')).toBeEnabled()
  useUserStore.setState({ permissions: new Set(['report:read']) })
  await waitFor(() => expect(screen.queryByText('打印凭证')).toBeNull())
  expect(screen.queryByText('导出 Excel')).toBeNull()
})

it('prints the server preview with literal user text, status, totals and signatures only after confirmation', async () => {
  const print = vi.spyOn(window, 'print').mockImplementation(() => {})
  vi.spyOn(api, 'get').mockResolvedValue({ data: {
    ...voucher, total_debit: '1000.05', total_credit: '1000.05', company_name: '甲公司', currency: 'CNY',
  } })
  render(<VoucherPrintButton voucher={voucher} />)
  fireEvent.click(screen.getByText('打印凭证'))
  const dialog = await screen.findByRole('dialog')
  expect(api.get).toHaveBeenCalledWith('/vouchers/v1/print')
  expect(dialog).toHaveTextContent(/甲公司.*JZ-001.*已记账.*附单据 2 张.*CNY/)
  expect(dialog).toHaveTextContent(/<img src=x>.*6602.*销售部.*1001.*合计.*陈会计.*张经理/)
  expect(within(dialog).getAllByText('1,000.05')).toHaveLength(4)
  expect(dialog.querySelector('img')).toBeNull()
  expect(print).not.toHaveBeenCalled()
  fireEvent.click(within(dialog).getByText('打印或另存为 PDF'))
  expect(print).toHaveBeenCalledOnce()
  fireEvent.click(within(dialog).getByText('关闭预览'))
  expect(screen.queryByRole('dialog')).toBeNull()
})

it('blocks stale print previews and reports deleted vouchers', async () => {
  vi.spyOn(api, 'get').mockResolvedValueOnce({ data: { ...voucher, review_version: 'new' } })
    .mockRejectedValueOnce({ response: { data: { error: { message: '凭证不存在' } } } })
  render(<VoucherPrintButton voucher={voucher} />)
  fireEvent.click(screen.getByText('打印凭证'))
  expect(await screen.findByRole('alert')).toHaveTextContent('凭证已变更')
  fireEvent.click(screen.getByText('打印凭证'))
  expect(await screen.findByRole('alert')).toHaveTextContent('凭证不存在')
  expect(screen.queryByRole('dialog')).toBeNull()
})
