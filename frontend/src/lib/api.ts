import axios from 'axios'
import { useUserStore } from '@/stores/userStore'
import { isDemo, routerBase } from '@/demo/mode'

const initialTab = isDemo ? window.name : ''
const loginPath = routerBase === '/' ? '/login' : routerBase + '/login'

const api = axios.create({
  baseURL: '/api/v1',
  timeout: 15000,
  headers: {
    'Content-Type': 'application/json',
  },
})

// The transport is fixed for this document, independent of session validity.
api.interceptors.request.use(
  (config) => {
    if (isDemo) {
      config.adapter = async (request) => {
        const { demoAdapter } = await import('@/demo/transport')
        if (window.name !== initialTab) throw new axios.CanceledError('演示会话已更换')
        return demoAdapter(request)
      }
      return config
    }
    const token = localStorage.getItem('access_token')
    if (token) {
      config.headers.Authorization = `Bearer ${token}`
    }
    return config
  },
  (error) => Promise.reject(error),
)

// An access change ends the whole session. Ordinary expiry can still rotate it.
const accessChanged = (error: unknown) =>
  axios.isAxiosError(error) && error.response?.data?.error?.code === 'SESSION_REVOKED'

function signInAgain(changed: boolean) {
  if (changed) sessionStorage.setItem('session_revoked', '1')
  useUserStore.getState().logout()
  if (window.location.pathname !== loginPath) window.location.replace(loginPath)
}

async function rotate(refresh: string) {
  try {
    const { data } = await axios.post('/api/v1/auth/refresh', { refresh_token: refresh }, { timeout: 15000 })
    // Never restore a logged-out session, or replace another tab's new sign-in.
    if (localStorage.getItem('refresh_token') !== refresh) throw new axios.CanceledError('登录状态已变化')
    localStorage.setItem('access_token', data.access_token)
    localStorage.setItem('refresh_token', data.refresh_token)
    return data.access_token as string
  } catch (error) {
    if (localStorage.getItem('refresh_token') === refresh) signInAgain(accessChanged(error))
    throw error
  }
}

let pending: { refresh: string; result: Promise<string> } | undefined

api.interceptors.response.use(
  (response) => {
    if (!isDemo && response.headers['x-session-revoked'] === 'true' &&
        response.config.headers.Authorization === 'Bearer ' + localStorage.getItem('access_token')) {
      signInAgain(true)
    }
    return response
  },
  async (error) => {
    const request = error.config
    if (isDemo || error.response?.status !== 401 || !request || request.url === '/auth/login') throw error

    const access = localStorage.getItem('access_token')
    // A late response for a previous login must not retry as another user.
    if (!access || request.headers.Authorization !== 'Bearer ' + access) throw error
    const refresh = localStorage.getItem('refresh_token')
    if (accessChanged(error) || !refresh || request._retry) {
      signInAgain(accessChanged(error))
      throw error
    }

    if (pending?.refresh !== refresh) {
      const result = rotate(refresh).finally(() => {
        if (pending?.refresh === refresh) pending = undefined
      })
      pending = { refresh, result }
    }
    const token = await pending.result
    if (token !== localStorage.getItem('access_token')) throw new axios.CanceledError('登录状态已变化')
    request._retry = true
    return api(request)
  },
)

export default api
