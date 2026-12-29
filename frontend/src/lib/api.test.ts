import axios, { type InternalAxiosRequestConfig } from 'axios'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import api from './api'
import { useUserStore } from '@/stores/userStore'

const adapter = api.defaults.adapter

function denied(config: InternalAxiosRequestConfig, code = 'UNAUTHORIZED', status = 401) {
  return Object.assign(new Error(code), {
    config, isAxiosError: true, response: { status, data: { error: { code } } },
  })
}

function tokens(value: string) {
  localStorage.setItem('access_token', value)
  localStorage.setItem('refresh_token', value + '-refresh')
}

function expectSignedOut() {
  expect(localStorage.getItem('access_token')).toBeNull()
  expect(localStorage.getItem('refresh_token')).toBeNull()
  expect(useUserStore.getState().can('voucher:audit')).toBe(false)
  expect(sessionStorage.getItem('session_revoked')).toBe('1')
}

describe('正式会话失效与刷新', () => {
  beforeEach(() => {
    window.history.replaceState({}, '', '/login')
    tokens('first')
    useUserStore.setState({ permissions: new Set(['voucher:audit']) })
  })
  afterEach(() => {
    vi.restoreAllMocks()
    api.defaults.adapter = adapter
    useUserStore.getState().logout()
    sessionStorage.clear()
  })

  it('降权后清空旧权限，不刷新或重放原操作', async () => {
    const rotate = vi.spyOn(axios, 'post')
    api.defaults.adapter = async config => { throw denied(config, 'SESSION_REVOKED') }
    await expect(api.post('/vouchers/id/audit')).rejects.toThrow('SESSION_REVOKED')
    expect(rotate).not.toHaveBeenCalled()
    expectSignedOut()
  })

  it('普通过期后刷新时发现权限已变，也要求重新登录', async () => {
    api.defaults.adapter = async config => {
      vi.spyOn(axios, 'post').mockRejectedValueOnce(denied(config, 'SESSION_REVOKED'))
      throw denied(config)
    }
    await expect(api.get('/auth/me')).rejects.toThrow('SESSION_REVOKED')
    expectSignedOut()
  })

  it('本人角色或密码修改成功后立即结束本机登录', async () => {
    api.defaults.adapter = async config => ({
      config, headers: { 'x-session-revoked': 'true' }, status: 200, statusText: 'OK', data: {},
    })
    await api.put('/admin/users/me')
    expectSignedOut()
  })

  it('普通过期只轮换一次，并行请求都使用新令牌', async () => {
    const rotate = vi.spyOn(axios, 'post').mockResolvedValue({
      data: { access_token: 'next', refresh_token: 'next-refresh' },
    })
    api.defaults.adapter = async config => {
      if (config.headers.Authorization !== 'Bearer next') throw denied(config)
      return { config, headers: {}, status: 200, statusText: 'OK', data: true }
    }
    const responses = await Promise.all([api.get('/auth/me'), api.get('/accounts')])
    expect(responses.map(r => r.data)).toEqual([true, true])
    expect(rotate).toHaveBeenCalledTimes(1)
    expect(localStorage.getItem('refresh_token')).toBe('next-refresh')
    expect(sessionStorage.getItem('session_revoked')).toBeNull()
  })

  it('旧账号的迟到响应不清除新账号的会话', async () => {
    api.defaults.adapter = async config => {
      tokens('second')
      throw denied(config, 'SESSION_REVOKED')
    }
    await expect(api.get('/auth/me')).rejects.toThrow('SESSION_REVOKED')
    expect(localStorage.getItem('access_token')).toBe('second')
    expect(sessionStorage.getItem('session_revoked')).toBeNull()
  })

  it('登出后迟到的刷新响应不能恢复登录', async () => {
    vi.spyOn(axios, 'post').mockImplementation(async () => {
      useUserStore.getState().logout()
      return { data: { access_token: 'new', refresh_token: 'new-refresh' } }
    })
    api.defaults.adapter = async config => { throw denied(config) }
    await expect(api.get('/auth/me')).rejects.toThrow('登录状态已变化')
    expect(localStorage.getItem('access_token')).toBeNull()
  })

  it('单项操作无权不会结束正常会话', async () => {
    api.defaults.adapter = async config => { throw denied(config, 'FORBIDDEN', 403) }
    await expect(api.get('/admin/users')).rejects.toThrow('FORBIDDEN')
    expect(localStorage.getItem('access_token')).toBe('first')
  })
})
