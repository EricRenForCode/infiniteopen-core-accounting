import axios from 'axios'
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

// Response interceptor: auto-refresh on 401
let isRefreshing = false
let failedQueue: Array<{
  resolve: (value?: unknown) => void
  reject: (reason?: unknown) => void
}> = []

const processQueue = (error: unknown, token: string | null = null) => {
  failedQueue.forEach((prom) => {
    if (error) {
      prom.reject(error)
    } else {
      prom.resolve(token)
    }
  })
  failedQueue = []
}

api.interceptors.response.use(
  (response) => response,
  async (error) => {
    if (isDemo) throw error
    const originalRequest = error.config

    // If 401 and not already retrying
    if (error.response?.status === 401 && originalRequest.url !== '/auth/login' && !originalRequest._retry) {
      if (isRefreshing) {
        // Queue the request while refresh is in progress
        return new Promise((resolve, reject) => {
          failedQueue.push({ resolve, reject })
        }).then((token) => {
          originalRequest.headers.Authorization = `Bearer ${token}`
          return api(originalRequest)
        })
      }

      originalRequest._retry = true
      isRefreshing = true

      const refreshToken = localStorage.getItem('refresh_token')
      if (!refreshToken) {
        isRefreshing = false
        localStorage.removeItem('access_token')
        localStorage.removeItem('refresh_token')
        // Avoid an infinite reload loop when already on the login page.
        if (window.location.pathname !== loginPath) {
          window.location.href = loginPath
        }
        return Promise.reject(error)
      }

      try {
        const { data } = await axios.post('/api/v1/auth/refresh', {
          refresh_token: refreshToken,
        })
        localStorage.setItem('access_token', data.access_token)
        // Backend rotates refresh tokens: /auth/refresh revokes the old one and
        // returns a new pair. Persist the new refresh_token, otherwise the next
        // refresh sends a revoked token and the user is logged out early.
        if (data.refresh_token) {
          localStorage.setItem('refresh_token', data.refresh_token)
        }
        processQueue(null, data.access_token)
        originalRequest.headers.Authorization = `Bearer ${data.access_token}`
        return api(originalRequest)
      } catch (refreshError) {
        processQueue(refreshError, null)
        localStorage.removeItem('access_token')
        localStorage.removeItem('refresh_token')
        if (window.location.pathname !== loginPath) {
          window.location.href = loginPath
        }
        return Promise.reject(refreshError)
      } finally {
        isRefreshing = false
      }
    }

    return Promise.reject(error)
  },
)

export default api
