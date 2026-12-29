import { act, render, screen } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { IdleLogout } from '@/components/IdleLogout'
import { useUserStore } from '@/stores/userStore'
import { LoginPage } from '@/routePages'
import api from '@/lib/api'

const navigate = vi.hoisted(() => vi.fn())
vi.mock('@tanstack/react-router', () => ({ useNavigate: () => navigate }))
vi.mock('@/features/vouchers/VoucherForm', () => ({ default: () => null }))

afterEach(() => {
  vi.restoreAllMocks()
  vi.useRealTimers()
  useUserStore.getState().logout()
  sessionStorage.clear()
})

it('登录页会解释会话被撤销的原因', () => {
  sessionStorage.setItem('session_revoked', '1')
  render(<QueryClientProvider client={new QueryClient()}><LoginPage /></QueryClientProvider>)
  expect(screen.getByText('您的账户权限已变更，请重新登录。')).toBeInTheDocument()
})

it('页面可见时检查权限，后台停用轮询，检查本身不延长空闲时间', () => {
  vi.useFakeTimers()
  const visible = vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('hidden')
  const check = vi.spyOn(api, 'get').mockResolvedValue({
    data: { id: 'a', role: 'manager', permissions: ['voucher:audit'] },
    config: { headers: { Authorization: 'Bearer abc' } },
  })
  localStorage.setItem('access_token', 'abc')
  useUserStore.getState().setUser({
    id: 'a', username: 'a', display_name: 'A', role_id: 'mgr', role_name: 'manager', is_enabled: true,
    created_at: '', updated_at: '', permissions: ['voucher:audit'],
  })
  render(<IdleLogout />)
  act(() => vi.advanceTimersByTime(60_000))
  expect(check).not.toHaveBeenCalled()
  visible.mockReturnValue('visible')
  document.dispatchEvent(new Event('visibilitychange'))
  expect(check).toHaveBeenCalledWith('/auth/me')
  window.dispatchEvent(new StorageEvent('storage', { key: 'access_token', newValue: 'abc' }))
  expect(check).toHaveBeenCalledTimes(2)
  act(() => vi.advanceTimersByTime(8 * 60_000))
  expect(check).toHaveBeenCalledTimes(10)
  expect(screen.getByText('即将自动登出')).toBeInTheDocument()
  act(() => vi.advanceTimersByTime(60_000))
  expect(navigate).toHaveBeenCalledWith({ to: '/login' })
  expect(localStorage.getItem('access_token')).toBeNull()
})
