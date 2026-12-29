import { afterEach, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import AccountsPage from '@/features/admin/AccountsPage'
import api from '@/lib/api'

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
})

it('inherits the revenue category and credit direction and shows conflicts without losing input', async () => {
  const parent = {
    id: 'sales', code: '6001', name: '主营业务收入', type: 'revenue', dc_type: 'C', level: 1,
    is_enabled: true, is_cash: false, aux_types: [], children: [],
  }
  vi.spyOn(api, 'get').mockResolvedValue({ data: { accounts: [parent] } })
  const message = '科目 6001 已有余额、发生额或凭证'
  const post = vi.spyOn(api, 'post').mockRejectedValue({ response: { data: { error: { message } } } })
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(<QueryClientProvider client={client}><AccountsPage /></QueryClientProvider>)
  fireEvent.click(await screen.findByRole('button', { name: '新增科目' }))
  fireEvent.click(screen.getByRole('button', { name: /无（一级科目）/ }))
  fireEvent.click(await screen.findByRole('button', { name: /6001.*主营业务收入/ }))
  expect(screen.getByRole('combobox')).toHaveValue('revenue')
  expect(screen.getByRole('combobox')).toBeDisabled()
  expect(screen.getByRole('radio', { name: /贷/ })).toBeChecked()
  fireEvent.change(screen.getByPlaceholderText('例如：1001'), { target: { value: '600101' } })
  fireEvent.change(screen.getByPlaceholderText('例如：库存现金'), { target: { value: '服务收入' } })
  fireEvent.click(screen.getByRole('button', { name: '保存' }))
  expect(await screen.findByText(message)).toBeVisible()
  expect(screen.getByDisplayValue('服务收入')).toBeVisible()
  expect(post).toHaveBeenCalledWith('/accounts', expect.objectContaining({
    code: '600101', parent_id: 'sales', level: 2, type: 'revenue', dc_type: 'C',
  }))
})
