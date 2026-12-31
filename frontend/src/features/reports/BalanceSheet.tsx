import { useSearch } from '@tanstack/react-router'
import { StatementView } from './StatementView'
import { cents, formatCents } from './statementAmounts'
import type {
  BalanceSheetResponse,
  BalanceSheetSection,
  BalanceSheetItem,
} from '@/types/report'

function fmt(value: string) {
  return formatCents(cents(value))
}

function SectionBlock({
  section,
}: {
  section: BalanceSheetSection
  side: 'assets' | 'liabilities_equity'
}) {
  return (
    <div className="mb-2">
      <div className="bg-muted/50 px-3 py-1.5 rounded font-semibold text-sm text-muted-foreground">
        {section.label}
      </div>
      <table className="w-full text-sm">
        <tbody>
          {section.items.map((item: BalanceSheetItem, idx: number) => {
            const closing = cents(item.closing)
            const neg = closing != null && closing < 0n
            return (
              <tr key={idx} className="border-b border-dashed last:border-0">
                <td className="py-1.5 pl-4 text-left">
                  {item.name}
                  {neg && (
                    <span className="text-xs text-muted-foreground ml-1">
                      (减)
                    </span>
                  )}
                </td>
                <td className="py-1.5 pr-3 text-right tabular-nums w-28">
                  {formatCents(closing)}
                </td>
                <td className="py-1.5 pr-2 text-right tabular-nums w-28 text-muted-foreground">
                  {fmt(item.opening)}
                </td>
              </tr>
            )
          })}
          <tr className="border-t font-medium bg-muted/20">
            <td className="py-1.5 pl-4 text-left">{section.label} 合计</td>
            <td className="py-1.5 pr-3 text-right tabular-nums w-28">
              {fmt(section.subtotal.closing)}
            </td>
            <td className="py-1.5 pr-2 text-right tabular-nums w-28 text-muted-foreground">
              {fmt(section.subtotal.opening)}
            </td>
          </tr>
        </tbody>
      </table>
    </div>
  )
}

export default function BalanceSheetPage() {
  const search = useSearch({ from: '/authenticated/reports/balance-sheet' }) as { period_id?: string }
  return (
    <StatementView key={search.period_id} type="balance_sheet" linkedId={search.period_id}>
      {data => <SinglePeriod data={data} />}
    </StatementView>
  )
}

function SinglePeriod({ data }: { data: BalanceSheetResponse }) {
  // Split sections: assets go left, liabilities+equity go right
  const assetSections: BalanceSheetSection[] = []
  const liabilityEquitySections: BalanceSheetSection[] = []

  for (const section of data.sections) {
    // Assets sections appear first in the template definition
    if (
      data.sections.indexOf(section) <
      data.sections.findIndex(
        (s) =>
          s.label.includes('负债') ||
          s.label.includes('权益') ||
          s.label.includes('所有者'),
      )
    ) {
      assetSections.push(section)
    } else {
      liabilityEquitySections.push(section)
    }
  }

  // Fallback: if findIndex fails, use label content to split
  if (assetSections.length === 0 || liabilityEquitySections.length === 0) {
    assetSections.length = 0
    liabilityEquitySections.length = 0
    for (const section of data.sections) {
      if (
        section.label.includes('负债') ||
        section.label.includes('权益') ||
        section.label.includes('所有者')
      ) {
        liabilityEquitySections.push(section)
      } else {
        assetSections.push(section)
      }
    }
  }

  const assets = cents(data.totals.assets.closing)
  const liabilitiesEquity = cents(data.totals.liabilities_equity.closing)
  const difference = assets != null && liabilitiesEquity != null ? assets - liabilitiesEquity : undefined
  const isBalanced = difference === 0n

  return (
    <>
      {/* Balance check */}
      <div
        className={`mb-4 rounded-md px-3 py-2 text-sm text-center ${
          isBalanced
            ? 'bg-green-50 border border-green-200 text-green-700'
            : 'bg-red-50 border border-red-200 text-red-700'
        }`}
      >
        {difference == null ? (
          <span>期末总计缺失或格式不正确，无法核对平衡。</span>
        ) : isBalanced ? (
          <span>✓ 资产负债表平衡 — 资产总计 = 负债及所有者权益总计</span>
        ) : (
          <span>
            ✗ 资产负债表不平衡 — 差额:{' '}
            {formatCents(difference)} 元
          </span>
        )}
      </div>

      {/* Two-column layout */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-8">
        {/* Left: Assets */}
        <div>
          <h3 className="text-base font-bold text-center mb-3 border-b pb-1">
            资产
          </h3>
          <table className="w-full text-sm mb-1">
            <thead>
              <tr className="border-b text-muted-foreground text-xs">
                <th className="py-1 text-left pl-4">项目</th>
                <th className="py-1 text-right pr-3 w-28">期末余额</th>
                <th className="py-1 text-right pr-2 w-28">期初余额</th>
              </tr>
            </thead>
          </table>
          {assetSections.map((section, i) => (
            <SectionBlock key={i} section={section} side="assets" />
          ))}
          {/* Assets Total */}
          <div className="border-t-2 border-double pt-1 mt-2 font-bold">
            <table className="w-full text-sm">
              <tbody>
                <tr>
                  <td className="py-1.5 pl-4 text-left">资产总计</td>
                  <td className="py-1.5 pr-3 text-right tabular-nums w-28">
                    {fmt(data.totals.assets.closing)}
                  </td>
                  <td className="py-1.5 pr-2 text-right tabular-nums w-28 text-muted-foreground">
                    {fmt(data.totals.assets.opening)}
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>

        {/* Right: Liabilities + Equity */}
        <div>
          <h3 className="text-base font-bold text-center mb-3 border-b pb-1">
            负债及所有者权益
          </h3>
          <table className="w-full text-sm mb-1">
            <thead>
              <tr className="border-b text-muted-foreground text-xs">
                <th className="py-1 text-left pl-4">项目</th>
                <th className="py-1 text-right pr-3 w-28">期末余额</th>
                <th className="py-1 text-right pr-2 w-28">期初余额</th>
              </tr>
            </thead>
          </table>
          {liabilityEquitySections.map((section, i) => (
            <SectionBlock key={i} section={section} side="liabilities_equity" />
          ))}
          {/* Liabilities + Equity Total */}
          <div className="border-t-2 border-double pt-1 mt-2 font-bold">
            <table className="w-full text-sm">
              <tbody>
                <tr>
                  <td className="py-1.5 pl-4 text-left">
                    负债及所有者权益总计
                  </td>
                  <td className="py-1.5 pr-3 text-right tabular-nums w-28">
                    {fmt(data.totals.liabilities_equity.closing)}
                  </td>
                  <td className="py-1.5 pr-2 text-right tabular-nums w-28 text-muted-foreground">
                    {fmt(data.totals.liabilities_equity.opening)}
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>
      </div>
    </>
  )
}
