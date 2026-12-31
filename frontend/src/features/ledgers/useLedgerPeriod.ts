import { useState } from 'react'
import { useCurrentPeriod } from '@/hooks/useCurrentPeriod'

/** A lookup is local to the ledger. Without a pinned month it follows the header. */
export function useLedgerPeriod() {
  const work = useCurrentPeriod()
  const [pin, setPin] = useState('')
  const [range, setRange] = useState(false)
  const selected = work.periods.find(p => p.id === pin)
  const currentPeriod = selected ?? work.currentPeriod
  function selectPeriod(id: string) {
    setRange(false)
    setPin(id === work.periodId ? '' : id)
  }
  return {
    ...work, range, setRange, selectPeriod, currentPeriod, periodId: currentPeriod?.id ?? '',
    picker: { periods: work.periods, value: currentPeriod?.id ?? '', workId: work.periodId, selectPeriod },
  }
}
