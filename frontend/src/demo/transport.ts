import { AxiosError, type AxiosAdapter, type InternalAxiosRequestConfig } from 'axios'
import { DemoError, type DemoRequest } from './contract'
import { handleLedger } from './ledger'
import { handleInsights } from './insights'
import { readDemo, saveDemo } from './session'

function normalize(config: InternalAxiosRequestConfig): DemoRequest {
  const url = new URL(config.url ?? '', window.location.origin)
  const path = url.pathname.replace(/\/+$/, '')
  if (url.origin !== window.location.origin || /^\/(auth|admin)(\/|$)/.test(path)) {
    throw new DemoError('演示模式无法访问此服务', 403)
  }
  for (const [key, value] of Object.entries(config.params ?? {})) {
    if (value !== undefined && value !== null) url.searchParams.set(key, String(value))
  }
  if (config.data instanceof FormData) throw new DemoError('演示模式仅支持内置示例')
  return {
    method: config.method!.toUpperCase(),
    path,
    params: Object.fromEntries(url.searchParams),
    body: typeof config.data === 'string' ? JSON.parse(config.data) : config.data,
  }
}

// The adapter never delegates to XHR/fetch, including on unhandled routes,
// quota failures, stale sessions and exceptions thrown by a local handler.
export const demoAdapter: AxiosAdapter = async (config) => {
  const base = { config, headers: {}, statusText: '' }
  try {
    const state = readDemo()
    if (!state) throw new DemoError('体验已结束，请重新进入', 401)
    const request = normalize(config)
    const result = handleLedger(state, request)
    const data = result === undefined ? handleInsights(state, request) : result
    if (data === undefined) throw new DemoError('本次演示暂未开放该功能', 404)
    if (request.method !== 'GET') saveDemo(state)
    return { ...base, status: 200, data }
  } catch (error) {
    const { message, status, code, detail } = error instanceof DemoError
      ? error : new DemoError('演示请求失败，请检查输入或恢复初始数据')
    throw new AxiosError(message, 'ERR_DEMO', config, undefined, {
      ...base, status, data: { detail: message, error: { code, message, detail } },
    })
  }
}
