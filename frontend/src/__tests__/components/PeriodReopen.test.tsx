import { afterEach, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import PeriodManage from '@/features/admin/PeriodManage'
import PeriodClose from '@/features/period/PeriodClose'
import api from '@/lib/api'
import { useUserStore } from '@/stores/userStore'

const period = { id: 'dec', year: 2026, month: 12, status: 'closed' }
const reason = '2027 年 1 月已有记账记录，无法对上期反结账'

vi.mock('@/hooks/useCurrentPeriod', () => ({
  useCurrentPeriod: () => ({ currentPeriod: period, isLoading: false }),
}))

afterEach(() => {
  vi.restoreAllMocks()
  useUserStore.setState(useUserStore.getInitialState())
})

async function requestReopen(Page: typeof PeriodClose) {
  useUserStore.setState({ permissions: new Set(['period:reopen']) })
  const client = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity } } })
  client.setQueryData(['periods'], { periods: [period] })
  client.setQueryData(['period-check', period.id], null)
  client.setQueryData(['period-trial-balance', period.id], null)
  vi.spyOn(api, 'post').mockRejectedValue({
    response: { status: 409, data: { error: { code: 'ERROR', message: reason } } },
  })
  render(<QueryClientProvider client={client}><Page /></QueryClientProvider>)
  fireEvent.click(await screen.findByRole('button', { name: '反结账' }))
}

it('shows the server conflict reason on the period close page', async () => {
  await requestReopen(PeriodClose)
  expect(await screen.findByText(reason)).toBeInTheDocument()
})

it('alerts the server conflict reason after admin confirmation', async () => {
  const alert = vi.spyOn(window, 'alert').mockImplementation(() => {})
  await requestReopen(PeriodManage)
  fireEvent.click(screen.getByRole('button', { name: '确认反结账' }))
  await waitFor(() => expect(alert).toHaveBeenCalledWith(reason))
})
