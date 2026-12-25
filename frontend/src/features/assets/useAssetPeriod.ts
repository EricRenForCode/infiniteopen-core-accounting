import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import api from '@/lib/api'
import type { Period } from '@/types/period'

export function useAssetPeriod() {
  const [selectedId, selectPeriod] = useState('')
  const { data, isError, isLoading } = useQuery({
    queryKey: ['periods'],
    queryFn: async () => (await api.get<{ periods: Period[] }>('/periods')).data,
  })
  const periods = data?.periods ?? []
  // /periods returns newest first. Use the earliest open month like /periods/current.
  const period = selectedId
    ? periods.find(p => p.id === selectedId)
    : periods.findLast(p => p.status === 'open') ?? periods[0]
  return { period, periods, selectPeriod, isError, isLoading }
}
