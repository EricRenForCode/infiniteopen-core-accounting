import { afterEach, expect, it, vi } from 'vitest'
import { fireEvent, render, screen } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import CarryForwardPage from '@/features/period/CarryForward'
import api from '@/lib/api'

vi.mock('@/hooks/useCurrentPeriod', () => ({
  useCurrentPeriod: () => ({ currentPeriod: { id: 'june' }, isLoading: false }),
}))

afterEach(() => {
  vi.restoreAllMocks()
})

it('shows the server validation reason and allows another carry attempt', async () => {
  const client = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity } } })
  client.setQueryData(['period-check', 'june'], null)
  client.setQueryData(['carry-templates'], [{ id: 'expense', name: '费用结转', sort_order: 1 }])
  const message = '结转模板 费用结转：目标科目 1122 缺少单位辅助核算'
  vi.spyOn(api, 'post').mockRejectedValue({ response: { data: { error: { message } } } })
  render(<QueryClientProvider client={client}><CarryForwardPage /></QueryClientProvider>)

  fireEvent.click(await screen.findByRole('checkbox'))
  fireEvent.click(screen.getByRole('button', { name: /执行结转/ }))
  expect(await screen.findByText(message)).toBeInTheDocument()
  expect(screen.getByRole('button', { name: /执行结转/ })).toBeEnabled()
})
