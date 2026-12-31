import { useState } from 'react'

/** A date filter entered for one month must not hide another month's rows. */
export function usePeriodDateRange(periodId: string) {
  const [range, setRange] = useState({ periodId, dateFrom: '', dateTo: '' })
  const dates = range.periodId === periodId ? range : { periodId, dateFrom: '', dateTo: '' }
  return {
    ...dates,
    clearDates: () => setRange({ periodId, dateFrom: '', dateTo: '' }),
    setDateFrom: (dateFrom: string) => setRange({ ...dates, dateFrom }),
    setDateTo: (dateTo: string) => setRange({ ...dates, dateTo }),
  }
}
