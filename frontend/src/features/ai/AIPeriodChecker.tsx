import { isDemo } from '@/demo/mode'
import { useState } from 'react'
import { useMutation } from '@tanstack/react-query'
import { useNavigate } from '@tanstack/react-router'
import { PeriodChecklist } from '@/features/period/PeriodChecklist'
import { validCheck } from '@/features/period/usePeriodCheck'
import api from '@/lib/api'
import {
  CheckCircle,
  Loader2,
  PlayCircle,
} from 'lucide-react'
import { useCurrentPeriod } from '@/hooks/useCurrentPeriod'
import type { PeriodCheckResponse } from '@/types/period'

export default function AIPeriodCheckerPage() {
  const navigate = useNavigate()
  const { periodId, periods, selectPeriod } = useCurrentPeriod()
  const [result, setResult] = useState<PeriodCheckResponse | null>(null)
  const [error, setError] = useState('')

  const mutation = useMutation({
    mutationFn: async (pid: string) => {
      const { data } = await api.post(`/ai/period/check?period_id=${pid}`)
      if (!validCheck(data, pid)) throw new Error()
      return data as PeriodCheckResponse
    },
    onMutate: () => {
      setResult(null)
      setError('')
    },
    onSuccess: (data) => {
      setResult(data)
      setError('')
    },
    onError: (err: unknown) => {
      const data = (err as {
        response?: { data?: { detail?: string; error?: { message?: string } } }
      })?.response?.data
      setError(data?.detail || data?.error?.message || '检查失败')
    },
  })

  return (
    <div className="p-6 max-w-3xl mx-auto space-y-6">
      <h2 className="text-xl font-bold flex items-center gap-2">
        <CheckCircle className="h-5 w-5 text-primary" />
        期末检查
      </h2>
      {isDemo && <p className="text-sm text-muted-foreground">本地示例仅使用演示账套，不调用外部 AI 服务。</p>}
      <p className="text-sm text-muted-foreground">
        结账前自动运行完整性检查（未记账/未审核凭证、折旧、试算平衡、异常余额、银行未达账等），确认后再进入期末结转。
      </p>

      {/* Period selector + run */}
      <div className="flex items-center gap-3 rounded-lg border p-4">
        <label className="text-sm text-muted-foreground">会计期间</label>
        <select
          value={periodId}
          onChange={(e) => {
            selectPeriod(e.target.value)
            setResult(null)
          }}
          className="rounded-md border px-3 py-1.5 text-sm"
        >
          {periods.map((p) => (
            <option key={p.id} value={p.id}>
              {p.year}年{p.month}月（{p.status === 'open' ? '开放' : '已结账'}）
            </option>
          ))}
        </select>
        <button
          onClick={() => periodId && mutation.mutate(periodId)}
          disabled={!periodId || mutation.isPending}
          className="ml-auto flex items-center gap-1.5 rounded-md bg-primary px-4 py-2 text-sm font-medium text-primary-foreground hover:bg-primary/90 disabled:opacity-50"
        >
          {mutation.isPending ? (
            <Loader2 className="h-4 w-4 animate-spin" />
          ) : (
            <PlayCircle className="h-4 w-4" />
          )}
          运行检查
        </button>
      </div>

      {periods.length === 0 && (
        <div className="rounded-md border border-dashed p-6 text-center text-sm text-muted-foreground">
          尚无会计期间，请先在「期间管理」创建。
        </div>
      )}

      {error && (
        <div className="rounded-md bg-red-50 border border-red-200 px-3 py-2 text-sm text-red-600">
          {error}
        </div>
      )}

      {result?.period_id === periodId && !mutation.isPending && (
        <div className="space-y-4 text-sm">
          <PeriodChecklist result={result} source="ai" />
          {result.can_close && !result.summary.fail && (
            <div className="flex justify-end">
              <button
                onClick={() => navigate({ to: '/period/carry-forward' })}
                className="rounded-md border border-primary px-4 py-2 text-sm font-medium text-primary hover:bg-primary/5"
              >
                前往期末结转 →
              </button>
            </div>
          )}
        </div>
      )}
    </div>
  )
}
