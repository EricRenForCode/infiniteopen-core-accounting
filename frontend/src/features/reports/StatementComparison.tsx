import { Fragment } from 'react'
import { cents, formatCents } from './statementAmounts'
import type { ReportPeriod, StatementAmount } from '@/types/report'
import type { comparisonRows } from './comparisonRows'

const totals = {
  balance_sheet: { assets: '资产总计', liabilities_equity: '负债及所有者权益总计' },
  income: { operating_profit: '二、营业利润', net_profit: '四、净利润' },
  cash_flow: { net_increase: '现金及现金等价物净增加额' },
}
type Amount = Pick<StatementAmount, 'closing' | 'opening'>
type Report = {
  period: ReportPeriod
  totals: Record<string, Amount | undefined>
}

function Columns({ current, previous }: { current?: string; previous?: string }) {
  const a = cents(current)
  const b = cents(previous)
  return (
    <>
      <td className="px-3 py-2">{formatCents(a)}</td>
      <td className="px-3 py-2 text-muted-foreground">{formatCents(b)}</td>
      <td className="bg-muted/20 px-3 py-2">{formatCents(a != null && b != null ? a - b : undefined)}</td>
    </>
  )
}

function missingMonths(periods: ReportPeriod[], { year, month }: ReportPeriod) {
  const available = new Set(periods.filter(p => p.year === year).map(p => p.month))
  return Array.from({ length: month }, (_, i) => i + 1)
    .filter(m => !available.has(m))
    .map(m => `${year}年${m}月`)
}

export function StatementComparison({ type, current, previous, sections, periods }: {
  type: keyof typeof totals
  current: Report
  previous: Report
  sections: NonNullable<ReturnType<typeof comparisonRows>>
  periods: ReportPeriod[]
}) {
  // Income's opening is YTD. Cash-flow opening is a placeholder, not a cumulative amount.
  const missing = type === 'income'
    ? [current, previous].flatMap(report => missingMonths(periods, report.period)) : []
  const ytd = type === 'income' && !missing.length
  const metrics = type === 'balance_sheet' ? ['期末余额'] : ytd ? ['本月金额', '本年累计'] : ['本月金额']
  const dates = [current, previous].map(({ period }) => `${period.year}年${period.month}月`)

  function row(key: string, label: string, a?: Amount, b?: Amount, bold = false) {
    return (
      <tr key={key} className={bold ? 'border-t font-semibold' : 'border-b border-dashed'}>
        <th scope="row" className={`px-3 py-2 text-left ${bold ? 'font-semibold' : 'font-normal'}`}>{label}</th>
        <Columns current={a?.closing} previous={b?.closing} />
        {ytd && <Columns current={a?.opening} previous={b?.opening} />}
      </tr>
    )
  }

  return (
    <>
      {missing.length > 0 && (
        <p role="status" className="mb-3 rounded-md bg-amber-50 p-3 text-sm text-amber-800">
          缺少{missing.join('、')}会计期间，累计金额不完整，仅比较本月金额。
        </p>
      )}
      <p className="mb-2 text-xs text-muted-foreground">
        差额为查询期减上年同期，— 表示该期缺少对应数据。
        {type === 'cash_flow' && '现金流量表仅比较本月金额。'}
      </p>
      <div className="overflow-x-auto rounded-lg border">
        <table aria-label="上年同期对比" className="w-full whitespace-nowrap text-right text-sm tabular-nums">
          <thead className="bg-muted/50">
            <tr className="border-b">
              <th rowSpan={2} className="px-3 text-left">项目</th>
              {metrics.map(metric => <th key={metric} colSpan={3} className="border-l py-2 text-center">{metric}</th>)}
            </tr>
            <tr className="border-b text-xs text-muted-foreground">
              {metrics.map(metric => (
                <Fragment key={metric}>
                  <th className="border-l px-3 py-2">{dates[0]}</th>
                  <th className="px-3 py-2">{dates[1]}</th>
                  <th className="px-3 py-2">差额</th>
                </Fragment>
              ))}
            </tr>
          </thead>
          <tbody>
            {sections.map(({ id, a, b, items }) => (
              <Fragment key={id}>
                <tr className="bg-muted/30">
                  <th colSpan={1 + metrics.length * 3} className="px-3 py-2 text-left">{id}</th>
                </tr>
                {items.map(item => row(item.id, item.a?.name ?? item.b!.name, item.a, item.b))}
                {row('subtotal', id + ' 合计', a?.subtotal, b?.subtotal, true)}
              </Fragment>
            ))}
            {Object.entries(totals[type]).map(([key, name]) => (
              (current.totals[key] || previous.totals[key]) &&
              row(key, name, current.totals[key], previous.totals[key], true)
            ))}
          </tbody>
        </table>
      </div>
    </>
  )
}
