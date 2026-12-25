import { useCurrentPeriod } from '@/hooks/useCurrentPeriod'

export function useAssetPeriod() {
  const { currentPeriod: period, periods, selectPeriod, isError, isLoading } = useCurrentPeriod()
  return { period, periods, selectPeriod, isError, isLoading }
}
