import { Fragment } from 'react'
import { useSearch } from '@tanstack/react-router'
import { StatementView } from './StatementView'
import type {
  IncomeStatementResponse,
  BalanceSheetSection,
  BalanceSheetItem,
} from '@/types/report'

function fmt(n: number | string): string {
  const val = typeof n === 'string' ? parseFloat(n) : n
  if (isNaN(val)) return '—'
  return val.toLocaleString('zh-CN', {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  })
}

export default function IncomeStatementPage() {
  const search = useSearch({ from: '/authenticated/reports/income' }) as { period_id?: string }
  return (
    <StatementView key={search.period_id} type="income" linkedId={search.period_id}>
      {data => <SinglePeriod data={data} />}
    </StatementView>
  )
}

function SinglePeriod({ data }: { data: IncomeStatementResponse }) {
  // 上期对比列 only renders when the backend found a prior period (P6)
  const hasPrior = data.sections.some((s: BalanceSheetSection) =>
    s.items.some((i: BalanceSheetItem) => i.prior != null),
  )
  const colCount = hasPrior ? 4 : 3

  return (
    <div className="border rounded-lg overflow-x-auto">
      <table className="w-full min-w-[34rem] text-sm">
        <thead>
          <tr className="bg-muted/50 border-b">
            <th className={`py-2 pl-4 text-left ${hasPrior ? 'w-2/5' : 'w-1/2'}`}>项目</th>
            <th className="py-2 pr-3 text-right w-1/5">本期金额</th>
            {hasPrior && (
              <th className="py-2 pr-3 text-right w-1/5">上期金额</th>
            )}
            <th className="py-2 pr-2 text-right w-1/5">本年累计</th>
          </tr>
        </thead>
        <tbody>
          {data.sections.map(
            (section: BalanceSheetSection, sectionIndex) => (
              <Fragment key={sectionIndex}>
                {/* Section label */}
                <tr className="bg-muted/20">
                  <td
                    colSpan={colCount}
                    className="py-1.5 pl-4 font-semibold text-xs text-muted-foreground"
                  >
                    {section.label}
                  </td>
                </tr>
                {/* Items */}
                {section.items.map((item: BalanceSheetItem, itemIndex) => (
                  <tr
                    key={itemIndex}
                    className="border-b border-dashed last:border-b-0 hover:bg-gray-50/30"
                  >
                    <td className="py-1.5 pl-8">{item.name}</td>
                    <td className="py-1.5 pr-3 text-right tabular-nums">
                      {fmt(item.closing)}
                    </td>
                    {hasPrior && (
                      <td className="py-1.5 pr-3 text-right tabular-nums text-muted-foreground">
                        {item.prior != null ? fmt(item.prior) : '—'}
                      </td>
                    )}
                    <td className="py-1.5 pr-2 text-right tabular-nums text-muted-foreground">
                      {fmt(item.opening)}
                    </td>
                  </tr>
                ))}
                {/* Subtotal */}
                <tr className="border-t font-medium">
                  <td className="py-1.5 pl-8">小计</td>
                  <td className="py-1.5 pr-3 text-right tabular-nums">
                    {fmt(section.subtotal.closing)}
                  </td>
                  {hasPrior && (
                    <td className="py-1.5 pr-3 text-right tabular-nums text-muted-foreground">
                      {section.subtotal.prior != null
                        ? fmt(section.subtotal.prior)
                        : '—'}
                    </td>
                  )}
                  <td className="py-1.5 pr-2 text-right tabular-nums text-muted-foreground">
                    {fmt(section.subtotal.opening)}
                  </td>
                </tr>
              </Fragment>
            ),
          )}

          {/* Totals */}
          {data.totals && (
            <>
              {/* 营业利润 */}
              {data.totals.operating_profit && (
                <tr className="border-t-2 font-semibold bg-muted/10">
                  <td className="py-2 pl-4">二、营业利润</td>
                  <td className="py-2 pr-3 text-right tabular-nums">
                    {fmt(data.totals.operating_profit.closing)}
                  </td>
                  {hasPrior && (
                    <td className="py-2 pr-3 text-right tabular-nums text-muted-foreground">
                      {data.totals.operating_profit.prior != null
                        ? fmt(data.totals.operating_profit.prior)
                        : '—'}
                    </td>
                  )}
                  <td className="py-2 pr-2 text-right tabular-nums text-muted-foreground">
                    {fmt(data.totals.operating_profit.opening)}
                  </td>
                </tr>
              )}

              {/* 净利润 */}
              {data.totals.net_profit && (
                <tr className="border-t-2 border-double font-bold">
                  <td className="py-2 pl-4">四、净利润</td>
                  <td className="py-2 pr-3 text-right tabular-nums">
                    {fmt(data.totals.net_profit.closing)}
                  </td>
                  {hasPrior && (
                    <td className="py-2 pr-3 text-right tabular-nums text-muted-foreground">
                      {data.totals.net_profit.prior != null
                        ? fmt(data.totals.net_profit.prior)
                        : '—'}
                    </td>
                  )}
                  <td className="py-2 pr-2 text-right tabular-nums text-muted-foreground">
                    {fmt(data.totals.net_profit.opening)}
                  </td>
                </tr>
              )}
            </>
          )}
        </tbody>
      </table>
    </div>
  )
}
