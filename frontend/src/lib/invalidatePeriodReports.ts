import type { QueryClient } from '@tanstack/react-query'

// Closing or reopening one month can change every later report, including deep links.
export function invalidatePeriodReports(client: QueryClient) {
  for (const key of ['balance-sheet', 'trial-balance', 'income-statement', 'cash-flow']) {
    void client.invalidateQueries({ queryKey: [key] })
  }
}
