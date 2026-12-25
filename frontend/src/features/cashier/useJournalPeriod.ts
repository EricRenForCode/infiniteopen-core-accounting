import { useState } from 'react'
import { useCurrentPeriod } from '@/hooks/useCurrentPeriod'
import type { Period } from '@/types/period'

/** The all-periods choice is local to this journal, never a posting target. */
export function useJournalPeriod() {
  const { currentPeriod, selectPeriod } = useCurrentPeriod()
  const [showAllFor, setShowAllFor] = useState('')
  return {
    period: currentPeriod?.id === showAllFor ? undefined : currentPeriod,
    ready: !!currentPeriod,
    setPeriod(period?: Period) {
      setShowAllFor(period ? '' : currentPeriod?.id ?? '')
      if (period) selectPeriod(period.id)
    },
  }
}
