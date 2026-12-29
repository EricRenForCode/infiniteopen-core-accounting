import { afterEach, expect, it, vi } from 'vitest'
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import OpeningBalances from '@/features/period/OpeningBalances'
import api from '@/lib/api'
import { useUserStore } from '@/stores/userStore'

const period = { id: 'may', year: 2026, month: 5, status: 'open' }
const view = {
  period,
  editable: true,
  rows: [
    { account_id: 'cash', code: '1001', name: '现金', is_leaf: true, opening_debit: '100.00', opening_credit: '0.00' },
    { account_id: 'bank', code: '1002', name: '银行', is_leaf: true, opening_debit: '0.00', opening_credit: '0.00' },
    { account_id: 'capital', code: '4001', name: '资本', is_leaf: true, opening_debit: '0.00', opening_credit: '100.00' },
  ],
  total_debit: '100.00',
  total_credit: '100.00',
  is_balanced: true,
}

afterEach(() => {
  vi.restoreAllMocks()
  useUserStore.setState(useUserStore.getInitialState())
})

function show(overrides = {}) {
  useUserStore.setState({ permissions: new Set(['account:manage']) })
  const client = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity } } })
  client.setQueryData(['periods'], { periods: [period] })
  client.setQueryData(['opening-balances', period.id], { ...view, ...overrides })
  client.setQueryData(['opening-balances', 'june'], {})
  client.setQueryData(['period-check', period.id], {})
  render(<QueryClientProvider client={client}><OpeningBalances /></QueryClientProvider>)
  return client
}

function change(label: string, value: string) {
  fireEvent.change(screen.getByLabelText(label), { target: { value } })
}

it('omits cleared rows, keeps unedited amounts and invalidates affected periods', async () => {
  const client = show()
  const rows = view.rows.map((row) => ({
    ...row, opening_debit: row.account_id === 'bank' ? '100.00' : '0.00',
  }))
  const put = vi.spyOn(api, 'put').mockResolvedValue({ data: { ...view, rows } })
  change('现金期初借方', '')
  change('银行期初借方', '99.99')
  const save = screen.getByRole('button', { name: '保存期初余额' })
  expect(save).toBeDisabled()
  change('银行期初借方', '100.00')
  fireEvent.click(save)
  expect(await screen.findByText('期初余额已保存')).toBeInTheDocument()
  expect(put).toHaveBeenCalledWith('/periods/may/opening-balances', { entries: [
    { account_id: 'bank', opening_debit: '100.00', opening_credit: '0.00' },
    { account_id: 'capital', opening_debit: '0.00', opening_credit: '100.00' },
  ] })
  expect(screen.getByLabelText('现金期初借方')).toHaveValue('')
  expect(screen.getByLabelText('银行期初借方')).toHaveValue('100.00')
  expect(client.getQueryState(['opening-balances', 'june'])?.isInvalidated).toBe(true)
  expect(client.getQueryState(['period-check', period.id])?.isInvalidated).toBe(true)
})

it('sends an explicit empty list when all rows are cleared and explains conflicts', async () => {
  show()
  const reason = '本期已有记账记录，期初余额不可再修改'
  const put = vi.spyOn(api, 'put').mockRejectedValue({ response: { data: { error: { message: reason } } } })
  change('现金期初借方', '')
  change('资本期初贷方', '')
  fireEvent.click(screen.getByRole('button', { name: '保存期初余额' }))
  await waitFor(() => expect(put).toHaveBeenCalledWith('/periods/may/opening-balances', { entries: [] }))
  expect(await screen.findByText(reason)).toBeInTheDocument()
  expect(screen.queryByText('期初余额已保存')).not.toBeInTheDocument()
})

it('never combines edited rows with a newly fetched version of the opening', async () => {
  const client = show({ opening_version: 'before' })
  const put = vi.spyOn(api, 'put').mockRejectedValue({ response: { data: { detail: '请刷新' } } })
  change('现金期初借方', '75.00')
  change('资本期初贷方', '75.00')
  const save = screen.getByRole('button', { name: '保存期初余额' })
  fireEvent.click(save)
  expect(await screen.findByText('请刷新')).toBeVisible()
  expect(put).toHaveBeenCalledWith('/periods/may/opening-balances', expect.objectContaining({
    opening_version: 'before',
  }))
  act(() => { client.setQueryData(['opening-balances', period.id], { ...view, opening_version: 'after' }) })
  expect(await screen.findByText(/期初余额或档案已变更/)).toBeVisible()
  expect(screen.getByLabelText('现金期初借方')).toHaveValue('75.00')
  expect(save).toBeDisabled()
})

it('explains why a carried opening cannot be changed', () => {
  const reason = '本期期初承接前期余额，仅账套首个期间可录入期初'
  show({ editable: false, readonly_reason: reason })
  expect(screen.getByText(reason)).toBeInTheDocument()
  expect(screen.getByLabelText('现金期初借方')).toBeDisabled()
  expect(screen.getByRole('button', { name: '保存期初余额' })).toBeDisabled()
})

it('shows the original customer on locked openings without loading editable archives', () => {
  const get = vi.spyOn(api, 'get')
  show({ editable: false, rows: [{
    ...view.rows[0], aux_types: ['单位'], auxiliary_labels: { A: '01 - 客户甲（已停用）' },
    details: [{ original_date: '2026-04-01', quantity: null, auxiliaries: { 单位: 'A' },
      opening_debit: '100.00', opening_credit: '0.00' }],
  }] })
  fireEvent.click(screen.getByRole('button', { name: /期初明细/ }))
  expect(screen.getByText('01 - 客户甲（已停用）')).toBeVisible()
  expect(get).not.toHaveBeenCalled()
})

it('keeps customer allocations and quantity with the original date, even when the account nets to zero', async () => {
  const detail = {
    original_date: '2026-04-01', quantity: '1.2000', auxiliaries: { 单位: 'A' },
    opening_debit: '100.00', opening_credit: '0.00',
  }
  const lots = [detail, {
    ...detail, auxiliaries: { 单位: 'B' }, opening_debit: '0.00', opening_credit: '100.00',
  }]
  const row = { ...view.rows[1], aux_types: ['单位'], is_quantity: true, details: lots }
  const current = { ...view, rows: [row, view.rows[0], view.rows[2]] }
  show(current)
  const put = vi.spyOn(api, 'put').mockResolvedValue({ data: current })
  fireEvent.click(screen.getByRole('button', { name: '保存期初余额' }))
  await waitFor(() => expect(put).toHaveBeenCalledWith('/periods/may/opening-balances', {
    entries: expect.arrayContaining([{
      account_id: 'bank', opening_debit: '0.00', opening_credit: '0.00', details: lots,
    }]),
  }))
})

it('checks the customer, date, quantity and detail net and confirms full removal', async () => {
  const row = { ...view.rows[0], aux_types: ['单位'], is_quantity: true, quantity_unit: '件' }
  const entry = {
    original_date: '2026-04-30', quantity: '0.0001', auxiliaries: { 单位: 'A' },
    opening_debit: '100.00', opening_credit: '0.00',
  }
  const initial = { ...view, rows: [row, view.rows[2]] }
  vi.spyOn(api, 'get').mockResolvedValue({ data: { pages: 1, items: [{ id: 'A', code: '01', name: '客户甲' }] } })
  const put = vi.spyOn(api, 'put').mockResolvedValue({ data: { ...initial, rows: [
    { ...row, details: [entry] }, view.rows[2],
  ] } })
  show(initial)
  const save = screen.getByRole('button', { name: '保存期初余额' })
  expect(save).toBeDisabled()
  fireEvent.click(screen.getByRole('button', { name: /期初明细/ }))
  fireEvent.click(screen.getByText(/添加明细/))
  await screen.findByRole('option', { name: /客户甲/ })
  change('单位辅助核算', 'A')
  change('原始业务日期', '2026-05-01')
  expect(screen.getByText(/业务日期必须早于/)).toBeVisible()
  change('原始业务日期', entry.original_date)
  change('数量（件）', '0.00001')
  expect(save).toBeDisabled()
  change('数量（件）', entry.quantity)
  change('明细借方', '99.99')
  expect(screen.getByText('明细净额与科目余额不符')).toBeVisible()
  change('明细借方', '100.00')
  fireEvent.click(save)
  expect(await screen.findByText('期初余额已保存')).toBeVisible()
  expect(put).toHaveBeenCalledWith('/periods/may/opening-balances', { entries: [
    { account_id: 'cash', opening_debit: '100.00', opening_credit: '0.00', details: [entry] },
    { account_id: 'capital', opening_debit: '0.00', opening_credit: '100.00' },
  ] })
  fireEvent.click(screen.getByText('移除明细'))
  fireEvent.click(screen.getByText('将明细净额填入科目'))
  change('资本期初贷方', '')
  fireEvent.click(save)
  fireEvent.click(screen.getByText('取消'))
  expect(put).toHaveBeenCalledTimes(1)
  fireEvent.click(save)
  fireEvent.click(screen.getByText('清空并保存'))
  await waitFor(() => expect(put).toHaveBeenLastCalledWith('/periods/may/opening-balances',
    { entries: [], confirm_clear_details: true }))
})
