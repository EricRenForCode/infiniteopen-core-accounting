import { afterEach, expect, it, vi } from 'vitest'
import { fireEvent, render, screen } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import api from '@/lib/api'
import { AccountPicker } from '@/components/AccountPicker'
import BankReconcile from './BankReconcile'

afterEach(() => { vi.restoreAllMocks() })

function bankTree(enabled = true) {
  return [{
    id: 'parent', code: '1002', name: '银行存款', is_cash: true, is_enabled: true,
    children: [
      { id: 'child', code: 'ICBC01', name: '工行基本户', children: [], is_cash: true, is_enabled: enabled },
    ],
  }]
}

function openBank(enabled = true) {
  const client = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity, retry: false } } })
  client.setQueryData(['periods'], { periods: [{ id: 'june', year: 2026, month: 6, status: 'open' }] })
  const get = vi.spyOn(api, 'get').mockResolvedValue({ data: { accounts: bankTree(enabled) } })
  const post = vi.spyOn(api, 'post').mockResolvedValue({ data: {
    matched: [], bank_only: [], voucher_only: [], bank_balance: '49900', voucher_balance: '50000',
    bank_closing: '49900', voucher_closing: '50000', closing_difference: '100', can_edit: enabled,
  } })
  render(<QueryClientProvider client={client}><BankReconcile /></QueryClientProvider>)
  fireEvent.click(screen.getByText('选择现金或银行科目'))
  return { get, post }
}

it('expands a bank parent without selecting it and reconciles the selected leaf only', async () => {
  const { post } = openBank()
  fireEvent.click(await screen.findByText('银行存款'))
  const start = screen.getByRole('button', { name: '开始对账' })
  expect(start).toBeDisabled()
  expect(post).not.toHaveBeenCalled()
  fireEvent.click(screen.getByText('工行基本户'))
  fireEvent.click(screen.getByRole('button', { name: '开始对账' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('余额存在差额')
  expect(screen.getByRole('table')).toHaveTextContent('49,900.00')
  expect(screen.getByRole('table')).toHaveTextContent('50,000.00')
  expect(screen.getByRole('table')).toHaveTextContent('100.00')
  expect(post).toHaveBeenCalledExactlyOnceWith('/bank-reconcile', expect.objectContaining({ account_id: 'child' }))
})

it('finds a disabled historical detail by code without presenting its parent as a leaf', async () => {
  const { get, post } = openBank(false)
  fireEvent.change(screen.getByPlaceholderText('搜索科目编码/名称...'), { target: { value: 'ICBC' } })
  fireEvent.click(await screen.findByText('工行基本户'))
  expect(get).toHaveBeenCalledWith('/accounts/tree', { params: { include_disabled: true } })
  fireEvent.click(screen.getByRole('button', { name: '开始对账' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('余额存在差额')
  expect(post).toHaveBeenCalledExactlyOnceWith('/bank-reconcile', expect.objectContaining({ account_id: 'child' }))
  expect(screen.getByText(/停用/)).toBeInTheDocument()
  expect(screen.getByText(/请选择开放期间及启用的银行科目以修改匹配/)).toBeInTheDocument()
})

it('keeps parent selection available for unfiltered ledger views', () => {
  const client = new QueryClient()
  client.setQueryData(['accounts', 'tree'], bankTree())
  const onChange = vi.fn()
  render(<QueryClientProvider client={client}><AccountPicker onChange={onChange} /></QueryClientProvider>)
  fireEvent.click(screen.getByText('选择科目...'))
  fireEvent.click(screen.getByText('银行存款'))
  expect(onChange).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ id: 'parent' }))
})
