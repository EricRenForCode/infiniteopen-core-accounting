import { invalidatePeriodReports } from '@/lib/invalidatePeriodReports'
import { useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import type { AxiosError } from 'axios'
import api from '@/lib/api'
import type { ApiError } from '@/types/api'
import { useCurrentPeriod } from '@/hooks/useCurrentPeriod'
import { useUserStore } from '@/stores/userStore'
import { Skeleton } from '@/components/Skeleton'
import { ErrorCard } from '@/components/ErrorCard'
import { Lock, Unlock, CheckCircle } from 'lucide-react'
import type { Period } from '@/types/period'
import { PeriodConfirmation, PeriodReview } from './PeriodChecklist'
import { usePeriodCheck } from './usePeriodCheck'

export default function PeriodClosePage() {
  const { currentPeriod, isLoading, error } = useCurrentPeriod()
  if (isLoading) return <Skeleton className="m-6 h-64" />
  if (error) return <ErrorCard title="会计期间加载失败" message="请刷新后再试" />
  if (!currentPeriod) return <ErrorCard title="未找到会计期间" message="请先创建会计期间" />
  return <PeriodClose key={currentPeriod.id} currentPeriod={currentPeriod} />
}

function PeriodClose({ currentPeriod }: { currentPeriod: Period }) {
  const queryClient = useQueryClient()
  const canClose = useUserStore((s) => s.can('period:close'))
  const canReopen = useUserStore((s) => s.can('period:reopen'))
  const [error, setError] = useState('')

  const [confirming, setConfirming] = useState(false)
  const isClosed = currentPeriod.status === 'closed'
  const review = usePeriodCheck(isClosed ? undefined : currentPeriod.id, true)
  const ready = canClose && currentPeriod.status === 'open' && review.ready

  const closeMutation = useMutation({
    mutationFn: async (id: string) => {
      await api.post(`/periods/${id}/close`)
    },
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['periods'] })
      invalidatePeriodReports(queryClient)
      queryClient.invalidateQueries({ queryKey: ['dashboard-summary'] })
      queryClient.invalidateQueries({ queryKey: ['period-check'] })
      setError('')
    },
    onError: (err: AxiosError<Partial<ApiError> & { detail?: string }>) => {
      const data = err.response?.data
      setError(data?.error?.message || data?.detail || '结账失败')
      void review.recheck()
    },
  })

  const reopenMutation = useMutation({
    mutationFn: async (id: string) => {
      await api.post(`/periods/${id}/reopen`)
    },
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['periods'] })
      invalidatePeriodReports(queryClient)
      queryClient.invalidateQueries({ queryKey: ['dashboard-summary'] })
      queryClient.invalidateQueries({ queryKey: ['period-check'] })
      setError('')
    },
    onError: (err: AxiosError<Partial<ApiError> & { detail?: string }>) => {
      const data = err.response?.data
      setError(data?.error?.message || data?.detail || '反结账失败')
    },
  })

  return (
    <div className="p-6 max-w-3xl mx-auto space-y-6">
      <h2 className="text-xl font-bold">结账管理</h2>

      {/* Period info */}
      <div className="rounded-lg border p-4">
        <div className="flex items-center justify-between">
          <div>
            <p className="text-sm text-muted-foreground">当前会计期间</p>
            <p className="text-lg font-bold">
              {currentPeriod.year}年{currentPeriod.month}月
            </p>
          </div>
          <div
            className={`inline-flex items-center gap-2 rounded-full px-3 py-1 text-sm font-medium ${
              isClosed
                ? 'bg-gray-100 text-gray-600'
                : 'bg-green-100 text-green-700'
            }`}
          >
            {isClosed ? (
              <>
                <Lock className="h-4 w-4" />
                已结账
              </>
            ) : (
              <>
                <CheckCircle className="h-4 w-4" />
                开放中
              </>
            )}
          </div>
        </div>
        {currentPeriod.closed_at && (
          <p className="text-xs text-muted-foreground mt-2">
            结账时间: {new Date(currentPeriod.closed_at).toLocaleString('zh-CN')}
          </p>
        )}
      </div>

      {!isClosed && <PeriodReview review={review} source="close" />}
      {confirming && ready && review.result && (
        <PeriodConfirmation
          period={currentPeriod}
          result={review.result}
          onCancel={() => setConfirming(false)}
          onConfirm={() => {
            setConfirming(false)
            if (ready && !closeMutation.isPending) closeMutation.mutate(currentPeriod.id)
          }}
        />
      )}

      {/* Actions */}
      {error && (
        <div className="rounded-md bg-red-50 border border-red-200 px-3 py-2 text-sm text-red-600">
          {error}
        </div>
      )}

      <div className="flex gap-3">
        {!isClosed && canClose && (
          <button
            onClick={() => setConfirming(true)}
            disabled={closeMutation.isPending || !ready}
            className="inline-flex items-center gap-2 rounded-md bg-primary px-4 py-2 text-sm font-medium text-primary-foreground hover:bg-primary/90 disabled:opacity-50 disabled:cursor-not-allowed"
          >
            <Lock className="h-4 w-4" />
            {closeMutation.isPending ? '结账中...' : '执行结账'}
          </button>
        )}
        {isClosed && canReopen && (
          <button
            onClick={() => reopenMutation.mutate(currentPeriod.id)}
            disabled={reopenMutation.isPending}
            className="inline-flex items-center gap-2 rounded-md bg-amber-600 px-4 py-2 text-sm font-medium text-white hover:bg-amber-700 disabled:opacity-50 disabled:cursor-not-allowed"
          >
            <Unlock className="h-4 w-4" />
            {reopenMutation.isPending ? '反结账中...' : '反结账'}
          </button>
        )}
      </div>

    </div>
  )
}
