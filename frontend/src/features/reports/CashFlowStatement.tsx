import { Fragment } from 'react'
import { useSearch } from '@tanstack/react-router'
import { StatementView } from './StatementView'
import type {
  CashFlowStatementResponse,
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

function isNegative(n: number | string): boolean {
  const val = typeof n === 'string' ? parseFloat(n) : n
  return val < 0
}

export default function CashFlowStatementPage() {
  const search = useSearch({ from: '/authenticated/reports/cash-flow' }) as { period_id?: string }
  return (
    <StatementView key={search.period_id} type="cash_flow" linkedId={search.period_id}>
      {data => <SinglePeriod data={data} />}
    </StatementView>
  )
}

function SinglePeriod({ data }: { data: CashFlowStatementResponse }) {
  return (
    <div className="border rounded-lg overflow-hidden">
      <table className="w-full text-sm">
        <thead>
          <tr className="bg-muted/50 border-b">
            <th className="py-2 pl-4 text-left">项目</th>
            <th className="py-2 pr-3 text-right w-32">本期金额</th>
          </tr>
        </thead>
        <tbody>
          {data.sections.map(
            (section: BalanceSheetSection, si: number) => (
              <Fragment key={si}>
                <tr key={`h-${si}`} className="bg-muted/20">
                  <td
                    colSpan={2}
                    className="py-1.5 pl-4 font-semibold text-xs text-muted-foreground"
                  >
                    {section.label}
                  </td>
                </tr>
                {section.items.map(
                  (item: BalanceSheetItem, ii: number) => {
                    const neg = isNegative(item.closing)
                    return (
                      <tr
                        key={`${si}-${ii}`}
                        className="border-b border-dashed last:border-b-0 hover:bg-gray-50/30"
                      >
                        <td className="py-1.5 pl-8">
                          {item.name}
                        </td>
                        <td
                          className={`py-1.5 pr-3 text-right tabular-nums ${
                            neg ? 'text-red-600' : ''
                          }`}
                        >
                          {fmt(item.closing)}
                        </td>
                      </tr>
                    )
                  },
                )}
                <tr className="border-t font-medium">
                  <td className="py-1.5 pl-8">
                    {section.label.replace('产生的现金流量', '现金流量净额')}
                  </td>
                  <td className="py-1.5 pr-3 text-right tabular-nums">
                    {fmt(section.subtotal.closing)}
                  </td>
                </tr>
              </Fragment>
            ),
          )}

          {/* Net increase */}
          {data.totals?.net_increase && (
            <tr className="border-t-2 border-double font-bold">
              <td className="py-2 pl-4">现金及现金等价物净增加额</td>
              <td className="py-2 pr-3 text-right tabular-nums">
                {fmt(data.totals.net_increase.closing)}
              </td>
            </tr>
          )}
        </tbody>
      </table>
    </div>
  )
}
