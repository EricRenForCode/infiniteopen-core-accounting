import { useState, type ReactNode } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import type { AxiosError } from 'axios'
import { ErrorCard } from '@/components/ErrorCard'
import { ExportButton } from '@/components/ExportButton'
import { Skeleton } from '@/components/Skeleton'
import { isDemo } from '@/demo/mode'
import { useCurrentPeriod } from '@/hooks/useCurrentPeriod'
import api from '@/lib/api'
import type { ApiError } from '@/types/api'
import type { Period } from '@/types/period'
import type { BalanceSheetResponse, IncomeStatementResponse, CashFlowStatementResponse } from '@/types/report'
import { StatementComparison } from './StatementComparison'
import { comparisonRows } from './comparisonRows'

type Statements = {
  balance_sheet: BalanceSheetResponse
  income: IncomeStatementResponse
  cash_flow: CashFlowStatementResponse
}

const reports = {
  balance_sheet: { title: '资产负债表', path: 'balance-sheet', key: 'balance-sheet' },
  income: { title: '利润表', path: 'income', key: 'income-statement' },
  cash_flow: { title: '现金流量表', path: 'cash-flow', key: 'cash-flow' },
} as const

function useStatement<T extends keyof Statements>(type: T, id?: string) {
  const report = reports[type]
  return useQuery<Statements[T], AxiosError<ApiError>>({
    queryKey: [report.key, id],
    queryFn: async () => (await api.get('/statements/' + report.path, {
      params: { period_id: id },
    })).data,
    enabled: !!id,
  })
}

function PeriodPicker({ periods, active, onChange }: {
  periods: Period[]
  active?: Period
  onChange: (id: string) => void
}) {
  const years = [...new Set(periods.map(p => p.year))].sort((a, b) => b - a)
  const months = (year?: number) =>
    periods.filter(p => p.year === year).sort((a, b) => a.month - b.month)

  return (
    <div className="flex flex-wrap items-center gap-2">
      <span className="font-medium">查账月份</span>
      <select aria-label="报表年份" value={active?.year ?? ''}
        className="rounded-md border bg-background px-2 py-1.5"
        onChange={event => {
          const options = months(Number(event.target.value))
          onChange((options.find(p => p.month === active?.month) ?? options[0]).id)
        }}>
        {!active && <option value="" disabled>选择年份</option>}
        {years.map(year => <option key={year} value={year}>{year}年</option>)}
      </select>
      <select aria-label="报表月份" value={active?.id ?? ''} disabled={!active}
        className="rounded-md border bg-background px-2 py-1.5"
        onChange={event => onChange(event.target.value)}>
        {months(active?.year).map(p => (
          <option key={p.id} value={p.id}>{p.month}月{p.status === 'closed' ? '（已结账）' : ''}</option>
        ))}
      </select>
    </div>
  )
}

export function StatementView<T extends keyof Statements>({ type, linkedId, children }: {
  type: T
  linkedId?: string
  children: (report: Statements[T]) => ReactNode
}) {
  const { periods = [], currentPeriod, isLoading, isError } = useCurrentPeriod()
  // Follow the working period until a local choice or a period-specific link overrides it.
  const [choice, setChoice] = useState<string>()
  const [compare, setCompare] = useState(false)
  const id = choice ?? (linkedId || currentPeriod?.id)
  const active = periods.find(p => p.id === id)
  const previous = active && periods.find(p => p.year === active.year - 1 && p.month === active.month)
  const { title, path } = reports[type]
  const { data, error } = useStatement(type, id)
  const other = useStatement(type, compare ? previous?.id : undefined)
  const candidate = compare && previous && !other.error &&
    other.data?.period.year === previous.year && other.data.period.month === previous.month &&
    other.data.template.id === data?.template.id ? other.data : undefined
  const sections = candidate && data && comparisonRows(data.sections, candidate.sections)
  const comparable = sections ? candidate : undefined

  return (
    <div className={`mx-auto p-6 ${type === 'balance_sheet' || compare ? 'max-w-5xl' : 'max-w-3xl'}`}>
      <div className="mb-4 flex flex-wrap items-center gap-x-4 gap-y-2 text-sm">
        {periods.length > 0 && (
          <>
            <PeriodPicker periods={periods} active={active} onChange={setChoice} />
            <label className="flex items-center gap-1.5">
              <input type="checkbox" checked={compare} disabled={!active}
                onChange={e => setCompare(e.target.checked)} />
              对比上年同期
            </label>
          </>
        )}
        {linkedId ? (
          <Link to={`/reports/${path}`} className="text-primary underline">返回工作期间</Link>
        ) : choice && (
          <button type="button" className="text-primary underline"
            onClick={() => setChoice(undefined)}>返回工作期间</button>
        )}
        {data && !error && (
          <div className="ml-auto flex flex-wrap items-center gap-2">
            {compare && !isDemo && <span className="text-xs text-muted-foreground">仅导出查询月单期报表</span>}
            <ExportButton type={type} periodId={id} />
          </div>
        )}
      </div>

      {isError && <p role="alert">加载会计期间失败，请刷新重试。</p>}
      {error ? (
        <ErrorCard title={`加载${title}失败`} message={error.response?.data?.error?.message || error.message || '请检查会计期间设置'} />
      ) : !isLoading && !id ? (
        <p>请先选择工作期间。</p>
      ) : !data || isLoading ? (
        <Skeleton className="h-80 w-full" />
      ) : (
        <>
          <div className="mb-5 text-center">
            <h2 className="text-xl font-bold">{title}</h2>
            <p className="mt-1 text-sm text-muted-foreground">
              {linkedId && !choice && '正在查看指定期间 '}
              {data.period.year}年{data.period.month}月
              {comparable && ` 与 ${comparable.period.year}年${comparable.period.month}月`}
              {' | 模板：'}{data.template.name}
            </p>
            <div className="text-xs text-muted-foreground">单位：元</div>
            {data.period.warning && <p role="status" className="mt-2 text-sm text-amber-800">{data.period.warning}</p>}
            {comparable?.period.warning && (
              <p role="status" className="mt-2 text-sm text-amber-800">上年同期 · {comparable.period.warning}</p>
            )}
          </div>
          {compare && !comparable && (
            <p role="status" className="mb-4 rounded-md bg-amber-50 p-3 text-sm text-amber-800">
              {!previous ? '未找到上年同期会计期间' :
                other.isLoading ? '正在加载上年同期报表' :
                candidate ? '报表分组或项目标识重复，无法一一匹配' :
                other.error ? '上年同期报表加载失败' : '上年同期报表缺失或期间、模板不匹配'}，当前仅显示查询月报表。
            </p>
          )}
          {comparable && sections ? (
            <StatementComparison type={type} current={data} previous={comparable} sections={sections} periods={periods} />
          ) : children(data)}
        </>
      )}
    </div>
  )
}
