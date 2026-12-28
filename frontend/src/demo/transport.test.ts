import { beforeEach, afterEach, expect, it, vi } from 'vitest'
import { createDemoState } from './ledger'
import { demoIdleMs, endDemo, readDemo, startDemo } from './session'

beforeEach(() => {
  vi.resetModules()
  vi.stubEnv('VITE_DEMO_MODE', 'true')
  localStorage.setItem('access_token', 'formal')
  localStorage.setItem('refresh_token', 'refresh')
  startDemo(createDemoState())
})

afterEach(() => {
  vi.restoreAllMocks()
  vi.unstubAllEnvs()
  vi.useRealTimers()
  window.history.replaceState({}, '', '/')
  endDemo()
  localStorage.clear()
})

it('keeps all demo requests local and handles query strings, params, JSON bodies and failed writes', async () => {
  const { default: api } = await import('@/lib/api')
  const network = vi.fn().mockRejectedValue(new Error('network not allowed'))
  api.defaults.adapter = network
  const { data: { items } } = await api.get('/vouchers/?status=draft', { params: { period_id: '2026-06' } })
  expect(items).toHaveLength(1)
  const path = '/vouchers/' + items[0].id
  await api.put(path, { attachments: 2 })
  expect((await api.get(path)).data.attachments).toBe(2)
  await api.post(path + '/submit')
  const before = readDemo()
  await expect(api.post(path + '/audit')).rejects.toMatchObject({ response: { status: 403 } })
  expect(readDemo()).toEqual(before)
  const period = await api.get('/dashboard/summary?period_id=2026-06')
  expect(period.data.voucher_counts.submitted).toBe(1)
  expect(network).not.toHaveBeenCalled()
})

it('never reaches a real adapter, refresh endpoint or formal session, even when expired or unsupported', async () => {
  const { default: api } = await import('@/lib/api')
  const { default: axios } = await import('axios')
  const network = vi.fn().mockRejectedValue(new Error('network not allowed'))
  const refresh = vi.spyOn(axios, 'post')
  api.defaults.adapter = network
  for (const path of ['/auth/login', '/auth/me', '/auth/refresh', '/admin/users', 'https://example.org/unknown']) {
    await expect(api.get(path, { adapter: network })).rejects.toMatchObject({ response: { status: 403 } })
  }
  await expect(api.get('/not-implemented')).rejects.toMatchObject({ response: { status: 404 } })
  vi.useFakeTimers()
  vi.advanceTimersByTime(demoIdleMs + 1)
  await expect(api.get('/periods')).rejects.toMatchObject({ response: { status: 401 } })
  const { useUserStore } = await import('@/stores/userStore')
  useUserStore.getState().logout()
  expect(network).not.toHaveBeenCalled()
  expect(refresh).not.toHaveBeenCalled()
  expect(localStorage.getItem('access_token')).toBe('formal')
  expect(localStorage.getItem('refresh_token')).toBe('refresh')
})

it('cancels a delayed write from the previous page after reset', async () => {
  const { default: api } = await import('@/lib/api')
  const draft = readDemo()!.vouchers.find(v => v.status === 'draft')!
  const pending = api.delete('/vouchers/' + draft.id)
  const fresh = createDemoState()
  startDemo(fresh)
  await expect(pending).rejects.toMatchObject({ code: 'ERR_CANCELED' })
  expect(readDemo()).toEqual(fresh)
})

it('does not commit partial changes when session storage is full', async () => {
  const { default: api } = await import('@/lib/api')
  const before = readDemo()!
  const draft = before.vouchers.find(v => v.status === 'draft')!
  vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => { throw new Error('quota') })
  await expect(api.delete('/vouchers/' + draft.id)).rejects.toMatchObject({ response: { status: 507 } })
  expect(readDemo()).toEqual(before)
})

it.each([
  ['false', '/dashboard', '/'],
  ['true', '/formal/dashboard', '/formal'],
])('retains authenticated transport for build %s at %s', async (flag, path, base) => {
  vi.stubEnv('VITE_DEMO_MODE', flag)
  window.history.replaceState({}, '', path)
  const { routerBase } = await import('./mode')
  const { default: api } = await import('@/lib/api')
  expect(routerBase).toBe(base)
  const response = await api.get('/auth/me', {
    adapter: async config => ({ config, data: config.headers.Authorization, status: 200, statusText: '', headers: {} }),
  })
  expect(response.data).toBe('Bearer formal')
})

it('keeps bank review, confirmation, matching and repeated checks inside the current demo', async () => {
  const state = createDemoState()
  state.role = 'finance_manager'
  startDemo(state)
  const { default: api } = await import('@/lib/api')
  const network = vi.fn().mockRejectedValue(new Error('network not allowed'))
  api.defaults.adapter = network
  const scope = { account_id: 'a-1002', period_id: '2026-06' }
  const row = { summary: '测试收款', debit: '2.50', date: '2026-06-01' }
  const path = '/bank-journals/import'
  await expect(api.post(path, { ...scope, rows: [row, row] })).rejects.toMatchObject({
    response: { status: 409, data: { error: { code: 'BANK_REVIEW_REQUIRED', detail: { row: 2, matches: 1 } } } },
  })
  expect(readDemo()?.extras).toEqual({})
  await api.post(path, { ...scope, rows: [row, { ...row, confirmed_matches: 1 }] })
  const result = (await api.post('/bank-reconcile', scope)).data
  expect(result.bank_only).toHaveLength(2)
  const { bank_entry_id, voucher_entry_id } = result.matched[0]
  const pair = { ...scope, bank_entry_id, voucher_entry_id }
  await api.post('/bank-reconcile/unmatch', pair)
  const rerun = (await api.post('/bank-reconcile', scope)).data
  expect(rerun.voucher_only[0]).toMatchObject({ id: voucher_entry_id, auto_blocked: true })
  await api.post('/bank-reconcile/match', pair)
  expect((await api.post('/bank-reconcile', scope)).data.voucher_only).toEqual([])
  expect(network).not.toHaveBeenCalled()
  expect(localStorage.getItem('access_token')).toBe('formal')
})
