import { fireEvent, render, screen } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { expect, it, vi } from 'vitest'
import AIReportInterpreter from '@/features/ai/AIReportInterpreter'
import { createDemoState } from '../ledger'
import { handleInsights } from './index'

const period = { id: '2026-06' }
const post = vi.hoisted(() => vi.fn())
vi.mock('@/hooks/useCurrentPeriod', () => ({ useCurrentPeriod: () => ({ currentPeriod: period }) }))
vi.mock('@/lib/api', () => ({ default: { post } }))
vi.mock('@/demo/mode', () => ({ isDemo: true }))

it('hides a previous sample analysis after changing report type or period', async () => {
  const state = createDemoState()
  post.mockImplementation(async (path, body) => ({
    data: handleInsights(state, { path, method: 'POST', params: {}, body }),
  }))
  const client = new QueryClient()
  const page = () => <QueryClientProvider client={client}><AIReportInterpreter /></QueryClientProvider>
  const { rerender } = render(page())
  fireEvent.click(screen.getByRole('button', { name: '开始分析' }))
  expect(await screen.findByText(/本地示例 · 2026-06 资产合计/)).toBeVisible()
  fireEvent.click(screen.getByRole('button', { name: '利润表' }))
  expect(screen.queryByText(/资产合计/)).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: '开始分析' }))
  expect(await screen.findByText(/本地示例 · 2026-06 本期净利润/)).toBeVisible()
  period.id = '2026-05'
  rerender(page())
  expect(screen.queryByText(/本期净利润/)).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: '开始分析' }))
  expect(await screen.findByText(/本地示例 · 2026-05 本期净利润/)).toBeVisible()
})
