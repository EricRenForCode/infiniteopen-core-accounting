import { isDemo } from '@/demo/mode'
import { useQuery } from '@tanstack/react-query'
import { useAppStore } from '@/stores/appStore'
import { useUserStore } from '@/stores/userStore'
import api from '@/lib/api'
import type { Period } from '@/types/period'

/** GET /periods returns the complete calendar, newest first. Keep only the
 * selected ID in the store so a refetch always supplies the current status. */
export function useCurrentPeriod() {
  const userId = useUserStore(s => s.user?.id)
  const selection = useAppStore(s => s.periodSelection)
  const setSelection = useAppStore(s => s.setPeriodSelection)
  const query = useQuery({
    queryKey: ['periods'],
    queryFn: async () => (await api.get<{ periods: Period[] }>('/periods')).data,
  })
  const periods = query.data?.periods ?? []
  const firstOpen = periods.findLast(p => p.status === 'open')
  // The demo has its own per-tab period key shared by its two roles.
  const selected = selection && (isDemo || selection.userId === userId)
    ? periods.find(p => p.id === selection.id) : undefined
  const currentPeriod = selected ?? firstOpen ?? periods[0]

  function selectPeriod(id: string) {
    if (periods.some(p => p.id === id)) setSelection({ userId, id })
  }

  return {
    periods,
    currentPeriod,
    periodId: currentPeriod?.id ?? '',
    selectPeriod,
    provisional: currentPeriod?.status === 'open' && currentPeriod.id !== firstOpen?.id,
    isLoading: query.isLoading,
    isError: query.isError,
    error: query.error,
  }
}
