import { expect, it, vi } from 'vitest'
import { render, screen, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import IncomeStatementPage from '@/features/reports/IncomeStatement'
import type { IncomeStatementResponse } from '@/types/report'

vi.mock('@tanstack/react-router', () => ({ useSearch: () => ({}) }))
vi.mock('@/hooks/useCurrentPeriod', () => ({
  useCurrentPeriod: () => ({ currentPeriod: { id: 'june' }, isLoading: false }),
}))

it('preserves independent signs for refunds, prior amounts, year-to-date losses and totals', () => {
  const client = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity } } })
  const totals = { closing: '-50.00', prior: '-300.00', opening: '-350.00' }
  client.setQueryData<IncomeStatementResponse>(['income-statement', 'june'], {
    period: { year: 2026, month: 6 },
    template: { id: 'default', name: '一般企业' },
    sections: [
      {
        label: '减：营业成本',
        items: [
          { name: '管理费用', closing: '100.00', prior: '-300.00', opening: '-200.00' },
          { name: '销售费用', closing: '-150.00', prior: '0.00', opening: '-150.00' },
        ],
        subtotal: totals,
      },
    ],
    totals: { operating_profit: totals, net_profit: totals },
  })
  render(
    <QueryClientProvider client={client}>
      <IncomeStatementPage />
    </QueryClientProvider>,
  )

  function amounts(name: RegExp) {
    const row = screen.getByRole('row', { name })
    return within(row).getAllByRole('cell').slice(1).map(cell => cell.textContent)
  }
  expect(amounts(/管理费用/)).toEqual(['100.00', '-300.00', '-200.00'])
  expect(amounts(/销售费用/)).toEqual(['-150.00', '0.00', '-150.00'])
  for (const name of [/小计/, /营业利润/, /净利润/]) {
    expect(amounts(name)).toEqual(['-50.00', '-300.00', '-350.00'])
  }
})
