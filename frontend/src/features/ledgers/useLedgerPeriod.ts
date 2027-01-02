import { useState } from 'react'
import { useCurrentPeriod } from '@/hooks/useCurrentPeriod'

/** A lookup is local to the ledger. Without a pinned month it follows the header. */
export function useLedgerPeriod(initialPeriodId = '') {
  const work = useCurrentPeriod()
  const [pin, setPin] = useState(initialPeriodId)
  const [range, setRange] = useState(false)
  // A stale voucher link must never silently query the working month.
  const currentPeriod = pin ? work.periods.find(p => p.id === pin) : work.currentPeriod
  function selectPeriod(id: string) {
    setRange(false)
    setPin(id === work.periodId ? '' : id)
  }
  return {
    ...work, range, setRange, selectPeriod, currentPeriod, periodId: currentPeriod?.id ?? '',
    picker: { periods: work.periods, value: currentPeriod?.id ?? '', workId: work.periodId, selectPeriod },
  }
}
