import { useQuery } from '@tanstack/react-query'
import api from '@/lib/api'
import type { PeriodCheckResponse } from '@/types/period'

interface TrialBalance {
  is_balanced: boolean
  total_debit: number | string
  total_credit: number | string
  difference: number | string
  issue?: string
}

// The preflight contract includes all ten checks, even when nothing is pending.
export function validCheck(data: PeriodCheckResponse | null, periodId: string) {
  if (!data || data.period_id !== periodId || !Array.isArray(data.checks)
    || !data.summary || typeof data.can_close !== 'boolean') return false
  const checks = data.checks
  return checks.every((c) => c && typeof c.name === 'string' && typeof c.detail === 'string'
    && ['pass', 'warn', 'fail'].includes(c.status)
    && (c.items === undefined || (Array.isArray(c.items) && c.items.every((v) => typeof v === 'string'))))
    && new Set(checks.map((c) => c.id)).size === checks.length
    && Array.from({ length: 10 }, (_, i) => i + 1).every((id) => checks.some((c) => c.id === id))
    && (['pass', 'warn', 'fail'] as const).every((status) =>
      checks.filter((c) => c.status === status).length === data.summary[status])
}

export function usePeriodCheck(periodId: string | undefined, withTrial = false) {
  const query = useQuery({
    queryKey: ['period-check', periodId, withTrial],
    enabled: !!periodId,
    refetchOnMount: 'always',
    refetchOnWindowFocus: 'always',
    retry: false,
    queryFn: async () => {
      const [{ data: result }, trial] = await Promise.all([
        api.get<PeriodCheckResponse>('/carry-forward/check', { params: { period_id: periodId } }),
        withTrial ? api.get<TrialBalance>(`/periods/${periodId}/trial-balance`) : undefined,
      ])
      if (!periodId || !validCheck(result, periodId)) throw new Error('期末检查结果不完整或期间不符')
      const balance = trial?.data
      if (withTrial && (!balance || typeof balance.is_balanced !== 'boolean'
        || ![balance.total_debit, balance.total_credit, balance.difference].every((v) =>
          (typeof v === 'number' || (typeof v === 'string' && v.trim() !== '')) && Number.isFinite(Number(v)))
        || (balance.is_balanced && Number(balance.difference) !== 0))) {
        throw new Error('试算平衡结果不完整或不一致')
      }
      return { result, balance }
    },
  })

  // Do not show an earlier success while rechecking or after a failed refresh.
  const checking = query.isPending || query.fetchStatus !== 'idle'
  const data = !checking && query.isSuccess ? query.data : undefined
  const result = data?.result
  const ready = !!result?.can_close && result.summary.fail === 0
    && (!withTrial || data?.balance?.is_balanced === true)
  return { result, balance: data?.balance, ready, checking, recheck: query.refetch }
}
