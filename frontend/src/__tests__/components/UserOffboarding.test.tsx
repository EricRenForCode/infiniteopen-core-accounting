import { afterEach, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import api from '@/lib/api'
import UsersPage from '@/features/admin/UsersPage'

function mount() {
  const user = {
    id: 'u', username: 'operator', display_name: '用户甲', role_id: 'a',
    is_enabled: true, created_at: '2026-01-01',
  }
  vi.spyOn(api, 'get').mockImplementation(async (path) => ({
    data: path === '/admin/users' ? { items: [user], total: 1 } : [{ id: 'a', name: 'admin' }],
  }))
  render(<QueryClientProvider client={new QueryClient()}><UsersPage /></QueryClientProvider>)
}

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
})

it('keeps the editor open and explains why the last admin cannot be disabled', async () => {
  mount()
  const message = '必须保留至少一名启用的管理员'
  const put = vi.spyOn(api, 'put').mockRejectedValue({ response: { data: { error: { message } } } })
  fireEvent.click(await screen.findByTitle('编辑'))
  fireEvent.click(screen.getByLabelText('启用账户'))
  fireEvent.click(screen.getByText('保存'))
  expect(await screen.findByRole('alert')).toHaveTextContent(message)
  expect(put).toHaveBeenCalledWith('/admin/users/u', expect.objectContaining({ is_enabled: false }))
  expect(screen.getByText('保存')).toBeVisible()
})

it('shows the pending voucher number on a rejected deactivation', async () => {
  mount()
  const message = '该用户还有未记账凭证（JZ-2026-06-001）'
  vi.spyOn(api, 'delete').mockRejectedValue({ response: { data: { error: { message } } } })
  fireEvent.click(await screen.findByTitle('删除'))
  fireEvent.click(screen.getByText('删除'))
  expect(await screen.findByRole('alert')).toHaveTextContent(message)
  expect(screen.getByText('用户甲')).toBeVisible()
})
