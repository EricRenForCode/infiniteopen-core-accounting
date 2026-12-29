import { useState } from 'react'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import type { AxiosError } from 'axios'
import api from '@/lib/api'
import type { ApiError } from '@/types/api'
import { useCurrentPeriod } from '@/hooks/useCurrentPeriod'
import { Skeleton } from '@/components/Skeleton'
import { ErrorCard } from '@/components/ErrorCard'
import { Play, Loader2 } from 'lucide-react'
import { PeriodConfirmation, PeriodReview } from './PeriodChecklist'
import { usePeriodCheck } from './usePeriodCheck'
import { useUserStore } from '@/stores/userStore'
import type { Period } from '@/types/period'

interface CarryTemplate {
  id: string
  name: string
  description: string
  rules: Record<string, unknown>
  sort_order: number
  is_enabled: boolean
}

interface CarryForwardResult {
  template_id: string
  template_name: string
  voucher_no: string
}

function ManualCarryGuide({ period }: { period: Period }) {
  const canCreate = useUserStore((s) => s.can('voucher:create'))
  const canRead = useUserStore((s) => s.can('report:read'))
  const december = period.month === 12
  return (
    <section className="space-y-2 text-sm">
      <h3 className="font-semibold">{december ? '手工办理年末结转' : '手工办理损益结转'}</h3>
      <p>请财务主管核对 {period.year}年{period.month}月 的期末余额。以下按默认科目说明，已结转的金额无需重复制单。</p>
      <ol className="list-decimal space-y-1 pl-5">
        <li>按末级科目的实际余额反向结平。收入和费用分别制单，对方科目均用 4103 本年利润。收支相等时也要分开制单。</li>
        {december && (
          <li>上述凭证记账后，再核对 4103。贷方有余额时借记 4103、贷记 4104 利润分配，借方有余额时方向相反。各明细均为零时跳过此步。</li>
        )}
        <li>每张凭证选本期日期，提交后由另一人审核，再由有权限的人员记账。全部记账后返回本页重新检查。</li>
      </ol>
      <div className="flex flex-wrap gap-4">
        {canRead && <Link to="/ledgers/trial-balance" className="text-primary underline">核对科目余额表</Link>}
        {canCreate
          ? <Link to="/vouchers/new" className="text-primary underline">手工录入结转凭证</Link>
          : <span>请有制单权限的同事录入凭证。</span>}
      </div>
    </section>
  )
}

export default function CarryForwardPage() {
  const { currentPeriod, isLoading, error } = useCurrentPeriod()
  if (isLoading) return <Skeleton className="m-6 h-64" />
  if (error) return <ErrorCard title="会计期间加载失败" message="请刷新后再试" />
  if (!currentPeriod) return <ErrorCard title="未找到会计期间" message="请先创建会计期间" />
  return <CarryForward key={currentPeriod.id} currentPeriod={currentPeriod} />
}

function CarryForward({ currentPeriod }: { currentPeriod: Period }) {
  const canClose = useUserStore((s) => s.can('period:close'))
  const [confirming, setConfirming] = useState(false)
  const queryClient = useQueryClient()
  const [selectedTemplates, setSelectedTemplates] = useState<Set<string>>(
    new Set(),
  )
  const [executing, setExecuting] = useState(false)
  const [results, setResults] = useState<CarryForwardResult[] | null>(null)
  const [error, setError] = useState<string | null>(null)

  // Load templates
  const {
    data: templates,
    isLoading: templatesLoading,
    error: templatesError,
  } = useQuery<CarryTemplate[]>({
    queryKey: ['carry-templates'],
    queryFn: async () => {
      const { data } = await api.get('/carry-forward/templates')
      return data
    },
  })

  const review = usePeriodCheck(currentPeriod.id)
  const selected = templates?.filter((t) => selectedTemplates.has(t.id)) ?? []
  // A pending carry blocks closing, but its remedy must remain available.
  const onlyCarryPending = review.result?.summary.fail === 1
    && review.result.checks.some((check) => check.id === 7 && check.status === 'fail')
  const ready = canClose && currentPeriod.status === 'open' && (review.ready || onlyCarryPending)
    && selected.length > 0 && selected.length === selectedTemplates.size && !executing

  const executeMutation = useMutation({
    mutationFn: async (templateIds: string[]) => {
      const { data } = await api.post('/carry-forward/execute', {
        period_id: currentPeriod.id,
        template_ids: templateIds,
      })
      return data as { executed: number; details: CarryForwardResult[] }
    },
  })

  const handleToggleTemplate = (id: string) => {
    const next = new Set(selectedTemplates)
    if (next.has(id)) {
      next.delete(id)
    } else {
      next.add(id)
    }
    setSelectedTemplates(next)
  }

  const handleExecute = async () => {
    if (!ready) return
    setConfirming(false)
    setExecuting(true)
    setError(null)
    setResults(null)
    try {
      const res = await executeMutation.mutateAsync(
        Array.from(selectedTemplates),
      )
      setResults(res.details)
      setSelectedTemplates(new Set())
    } catch (err: unknown) {
      const data = (err as AxiosError<Partial<ApiError> & { detail?: string }>).response?.data
      setError(data?.error?.message || data?.detail || '结转执行失败')
    } finally {
      await queryClient.invalidateQueries({ queryKey: ['period-check', currentPeriod.id] })
      setExecuting(false)
    }
  }

  if (templatesLoading) {
    return (
      <div className="p-6 space-y-4">
        <Skeleton className="h-8 w-48" />
        <Skeleton className="h-64 w-full" />
      </div>
    )
  }

  if (templatesError) {
    return (
      <div className="p-6">
        <ErrorCard
          title="加载结转模板失败"
          message={(templatesError as Error)?.message || '请稍后重试'}
        />
      </div>
    )
  }

  return (
    <div className="p-6 max-w-4xl mx-auto space-y-6">
      <h2 className="text-xl font-bold">期末结转 · {currentPeriod.year}年{currentPeriod.month}月</h2>
      <PeriodReview review={review} source="carry" />
      {confirming && ready && review.result && (
        <PeriodConfirmation
          period={currentPeriod}
          result={review.result}
          templates={selected.map((t) => t.name)}
          onCancel={() => setConfirming(false)}
          onConfirm={handleExecute}
        />
      )}

      {/* Template selection */}
      <div id="templates" className="space-y-4 rounded-lg border p-4">
        {currentPeriod.status === 'open' && (currentPeriod.month === 12 || !templates?.length) && (
          <ManualCarryGuide period={currentPeriod} />
        )}
        {!templates || templates.length === 0 ? (
          <p className="text-sm text-muted-foreground">暂无可用结转模板。</p>
        ) : (
          <div className="space-y-2">
            <h3 className="font-semibold text-sm mb-3">选择结转模板</h3>
            {templates.map((tmpl) => (
              <label
                key={tmpl.id}
                className={`flex items-center gap-3 rounded border px-3 py-2 cursor-pointer transition-colors ${
                  selectedTemplates.has(tmpl.id)
                    ? 'border-primary bg-primary/5'
                    : 'hover:bg-muted/50'
                }`}
              >
                <input
                  type="checkbox"
                  checked={selectedTemplates.has(tmpl.id)}
                  onChange={() => handleToggleTemplate(tmpl.id)}
                  className="rounded"
                  disabled={executing || !canClose || currentPeriod.status !== 'open'}
                />
                <div className="flex-1 min-w-0">
                  <p className="text-sm font-medium">{tmpl.name}</p>
                  {tmpl.description && (
                    <p className="text-xs text-muted-foreground truncate">
                      {tmpl.description}
                    </p>
                  )}
                </div>
                <span className="text-xs text-muted-foreground">
                  顺序: {tmpl.sort_order}
                </span>
              </label>
            ))}
          </div>
        )}

        {/* Execute button */}
        {!!templates?.length && <div className="mt-4">
          <button
            onClick={() => setConfirming(true)}
            disabled={!ready}
            className="inline-flex items-center gap-2 rounded-md bg-primary px-4 py-2 text-sm font-medium text-primary-foreground hover:bg-primary/90 transition-colors disabled:opacity-50 disabled:cursor-not-allowed"
          >
            {executing ? (
              <>
                <Loader2 className="h-4 w-4 animate-spin" />
                执行中...
              </>
            ) : (
              <>
                <Play className="h-4 w-4" />
                执行结转 ({selectedTemplates.size} 项)
              </>
            )}
          </button>
        </div>}
      </div>

      {/* Error */}
      {error && (
        <div className="rounded-md bg-red-50 border border-red-200 px-3 py-2 text-sm text-red-600">
          {error}
        </div>
      )}

      {/* Results */}
      {results && results.length > 0 && (
        <div className="rounded-lg border border-green-200 bg-green-50 p-4">
          <h3 className="font-semibold text-sm text-green-800 mb-2">
            ✅ 结转执行完成 — 共 {results.length} 项
          </h3>
          <table className="w-full text-sm">
            <thead>
              <tr className="text-left text-green-700">
                <th className="py-1">模板</th>
                <th className="py-1">生成凭证号</th>
              </tr>
            </thead>
            <tbody>
              {results.map((r, i) => (
                <tr key={i} className="border-t border-green-200">
                  <td className="py-1">{r.template_name}</td>
                  <td className="py-1 font-mono text-green-900">
                    {r.voucher_no}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {/* No results */}
      {results && results.length === 0 && (
        <div className="rounded-lg border p-4 text-center text-sm text-muted-foreground">
          未生成结转凭证 — 所选模板可能无需结转或余额为零
        </div>
      )}
    </div>
  )
}
