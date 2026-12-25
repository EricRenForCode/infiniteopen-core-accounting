import { formatAmount } from '@/lib/utils'
import type { JournalData } from './journal'

export default function JournalTable({ data, bank = false }: { data: JournalData; bank?: boolean }) {
  const columns = bank ? 5 : 4
  return (
    <div className="rounded-lg border bg-card overflow-x-auto">
      <table className="w-full text-sm">
        <thead className="border-b bg-gray-50 text-left text-xs text-muted-foreground">
          <tr>
            {['日期', '凭证号', '摘要', '对方单位', ...(bank ? ['票据号'] : [])].map((label) => (
              <th className="px-3 py-2.5 font-medium" key={label}>{label}</th>
            ))}
            {['借方', '贷方', '余额'].map((label) => (
              <th className="px-3 py-2.5 text-right font-medium" key={label}>{label}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          <tr className="border-b text-muted-foreground">
            <td colSpan={columns + 2} className="px-3 py-2">期初余额</td>
            <td className="px-3 py-2 text-right font-mono">{formatAmount(data.opening_balance)}</td>
          </tr>
          {data.rows.map((row) => (
            <tr key={row.id} className="border-b hover:bg-gray-50/50">
              <td className="px-3 py-2 whitespace-nowrap">{row.date}</td>
              <td className="px-3 py-2 whitespace-nowrap text-muted-foreground">
                {row.voucher_no ?? '未关联'}
              </td>
              <td className="px-3 py-2">{row.summary}</td>
              <td className="px-3 py-2 text-muted-foreground">{row.counterparty || '—'}</td>
              {bank && <td className="px-3 py-2 font-mono text-xs">{row.serial_no || '—'}</td>}
              <td className="px-3 py-2 text-right font-mono">{Number(row.debit) ? formatAmount(row.debit) : ''}</td>
              <td className="px-3 py-2 text-right font-mono">{Number(row.credit) ? formatAmount(row.credit) : ''}</td>
              <td className="px-3 py-2 text-right font-mono">{formatAmount(row.balance)}</td>
            </tr>
          ))}
          {!data.rows.length && (
            <tr><td colSpan={columns + 3} className="p-6 text-center text-muted-foreground">所选范围内没有流水</td></tr>
          )}
        </tbody>
        <tfoot>
          <tr className="border-t-2 bg-gray-100 font-bold">
            <td className="px-3 py-2" colSpan={columns}>合计</td>
            <td className="px-3 py-2 text-right font-mono">{formatAmount(data.total_debit)}</td>
            <td className="px-3 py-2 text-right font-mono">{formatAmount(data.total_credit)}</td>
            <td className="px-3 py-2 text-right font-mono">{formatAmount(data.closing_balance)}</td>
          </tr>
        </tfoot>
      </table>
    </div>
  )
}
