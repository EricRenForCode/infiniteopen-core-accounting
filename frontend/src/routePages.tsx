import { useState, type FormEvent } from 'react'
import { useNavigate } from '@tanstack/react-router'
import { useQueryClient } from '@tanstack/react-query'
import VoucherForm from '@/features/vouchers/VoucherForm'
import api from '@/lib/api'
import { demoEnabled } from '@/demo/mode'
import { useUserStore } from '@/stores/userStore'
import type { Permission } from '@/lib/constants'

export function LoginPage() {
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [error, setError] = useState(() =>
    sessionStorage.getItem('session_revoked') ? '您的账户权限已变更，请重新登录。' : '',
  )
  const [loading, setLoading] = useState(false)
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const setUser = useUserStore((s) => s.setUser)

  async function handleSubmit(e: FormEvent) {
    e.preventDefault()
    setError('')

    if (!username.trim() || !password.trim()) {
      setError('请输入用户名和密码')
      return
    }

    setLoading(true)
    try {
      const { data } = await api.post('/auth/login', { username, password })

      queryClient.clear()
      sessionStorage.removeItem('session_revoked')
      localStorage.setItem('access_token', data.tokens.access_token)
      localStorage.setItem('refresh_token', data.tokens.refresh_token)

      setUser({
        id: data.user.id,
        username: data.user.username,
        display_name: data.user.display_name,
        role_id: '',
        role_name: data.user.role,
        permissions: data.user.permissions as Permission[],
        is_enabled: data.user.is_enabled,
        created_at: new Date().toISOString(),
        updated_at: new Date().toISOString(),
      })

      navigate({ to: '/dashboard' })
    } catch (err: unknown) {
      const msg =
        (err as { response?: { data?: { detail?: string } } })?.response?.data
          ?.detail || '登录失败，请重试'
      setError(msg)
    } finally {
      setLoading(false)
    }
  }

  return (
    <div className="min-h-screen flex items-center justify-center bg-gray-50">
      <div className="w-full max-w-sm rounded-lg border bg-white p-8 shadow-sm">
        <h1 className="text-2xl font-bold text-center text-primary mb-6">
          <span className="text-accent">Core</span>Accounting
        </h1>
        <form className="space-y-4" onSubmit={handleSubmit}>
          {error && (
            <div className="rounded-md bg-red-50 border border-red-200 px-3 py-2 text-sm text-red-600">
              {error}
            </div>
          )}
          <div>
            <label className="block text-sm font-medium mb-1">用户名</label>
            <input
              type="text"
              value={username}
              onChange={(e) => setUsername(e.target.value)}
              className="w-full rounded-md border px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-accent"
              placeholder="请输入用户名"
              autoComplete="username"
            />
          </div>
          <div>
            <label className="block text-sm font-medium mb-1">密码</label>
            <input
              type="password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              className="w-full rounded-md border px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-accent"
              placeholder="请输入密码"
              autoComplete="current-password"
            />
          </div>
          <button
            type="submit"
            disabled={loading}
            className="w-full rounded-md bg-accent py-2 text-sm font-medium text-white hover:bg-accent/90 transition-colors disabled:opacity-50 disabled:cursor-not-allowed"
          >
            {loading ? '登录中...' : '登录'}
          </button>
        </form>
        {demoEnabled && <a href="/login" className="mt-5 block text-center text-sm text-accent hover:underline">返回在线体验</a>}
      </div>
    </div>
  )
}

export function PlaceholderPage({ title }: { title: string }) {
  return (
    <div className="p-6">
      <h2 className="text-2xl font-bold mb-4">{title}</h2>
      <div className="rounded-lg border bg-card p-12 text-center text-muted-foreground">
        <p className="text-lg">🚧 {title} — 功能开发中</p>
        <p className="text-sm mt-2">此页面将在后续 Phase 中实现</p>
      </div>
    </div>
  )
}

export function VoucherNewPage() { return <VoucherForm /> }
