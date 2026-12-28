import { useMemo, useState } from 'react'
import type { Period } from '@/types/period'
import { useCurrentPeriod } from '@/hooks/useCurrentPeriod'
import { fen } from '@/lib/money'
import { statementMonth, type BankStatement } from './bankStatement'
import type { JournalRow } from './journal'

interface Props {
  statement: BankStatement
  batch: ReturnType<typeof statementMonth>
  onPeriod: (period: Period) => void
  completed: string[]
  existing?: JournalRow[]
  review?: number
  disabled: boolean
}

// Only warn about currently visible rows. The server checks the full account
// under lock, including rows outside the journal's active date filter.
function findSimilar(batch: Props['batch'], existing: JournalRow[]) {
  const serials = new Set(existing.map(row => row.serial_no).filter(Boolean))
  const seen = new Set<string>()
  const unnumbered = new Set<string>()
  const similar = new Set<number>()
  function visit(row: JournalRow | Props['batch']['rows'][number], index?: number) {
    const key = JSON.stringify([row.date, String(fen(row.debit) - fen(row.credit)), row.summary.trim(), row.counterparty?.trim() || ''])
    const suspect = row.serial_no ? serials.has(row.serial_no) || unnumbered.has(key) : seen.has(key)
    if (index !== undefined && suspect) similar.add(index + 1)
    seen.add(key)
    if (!row.serial_no) unnumbered.add(key)
  }
  existing.forEach(row => visit(row))
  batch.rows.forEach(visit)
  return similar
}

export default function BankStatementPreview({ statement, batch, existing, onPeriod, completed, review, disabled }: Props) {
  const { periods } = useCurrentPeriod()
  const [page, setPage] = useState(0)
  const options = statement.months.map(month => ({
    month,
    period: periods.find(p => p.year === Number(month.slice(0, 4)) && p.month === Number(month.slice(5))),
  }))
  const count = batch.rows.length
  const similar = useMemo(() => existing ? findSimilar(batch, existing) : new Set<number>(), [batch, existing])
  const other = statement.rows.length - count
  const size = 50
  const start = review ? Math.floor((review - 1) / size) * size : page * size
  return (
    <div className="space-y-3 text-sm">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span>{statement.format} · 共 {statement.rows.length} 笔 · {statement.months.length} 个月</span>
        <label>导入月份
          <select aria-label="导入月份" className="ml-2 rounded-md border px-2 py-1.5" disabled={disabled}
            value={count ? batch.key : ''} onChange={event => {
              const next = options.find(o => o.month === event.target.value)?.period
              if (next?.status === 'open') onPeriod(next)
            }}>
            {!count && <option value="" disabled>{batch.key} 无流水</option>}
            {options.map(({ month, period }) => (
              <option key={month} value={month} disabled={period?.status !== 'open' || completed.includes(month)}>
                {month}{!period ? '（未建期间）' : period.status !== 'open' ? '（已结账）' : completed.includes(month) ? '（已导入）' : ''}
              </option>
            ))}
          </select>
        </label>
      </div>
      {other > 0 && <p className="rounded-md bg-amber-50 px-3 py-2 text-amber-950">
        本次仅导入 {batch.key} 的 {count} 笔，其他月份 {other} 笔不在本次范围内。
        请从最早月份 {statement.months[0]} 起依次确认。切换月份会同步工作期间。
      </p>}
      {count === 0 ? (
        <p role="alert" className="text-red-700">文件中没有当前月的流水，请选择文件对应的开放月份。未建期间请联系管理员。</p>
      ) : (
        <>
          {statement.format === '工行对账单' && <p className="text-xs text-muted-foreground">
            工行贷方转为企业收款，借方转为付款。按余额逐笔核对通过，银行凭证号不作企业凭证号或流水号。
          </p>}
          <div className="grid grid-cols-2 gap-3 rounded-md bg-slate-50 p-3 sm:grid-cols-4">
            {[['首笔前余额', batch.opening], ['收款合计', batch.income], ['付款合计', batch.expense], ['末笔后余额', batch.closing]].map(([title, amount]) => (
              <div key={title} className="min-w-0">
                <div className="text-xs text-muted-foreground">{title}（元）</div>
                <div className="mt-1 break-all font-semibold tabular-nums">{amount ?? '未提供'}</div>
              </div>
            ))}
          </div>
          {!!similar.size && <p className="text-amber-800">
            以下 {similar.size} 笔与本批或已显示的流水相似，请核对序号 {Array.from(similar).slice(0, 10).join('、')}{similar.size > 10 ? '等' : ''}。
          </p>}
          <div className="max-h-64 overflow-auto rounded-md border">
            <table className="w-full whitespace-nowrap text-left text-xs">
              <thead className="sticky top-0 bg-slate-100">
                <tr>
                  {['序号', '日期', '摘要', '对方户名', '流水号'].map(name => <th className="p-2" key={name}>{name}</th>)}
                  {['收款', '付款', '余额'].map(name => <th className="p-2 text-right" key={name}>{name}</th>)}
                </tr>
              </thead>
              <tbody>
                {batch.rows.slice(start, start + size).map((row, i) => (
                  <tr className={review === start + i + 1 || similar.has(start + i + 1) ? 'border-t bg-amber-100' : 'border-t'} key={start + i}>
                    <td className="p-2">{start + i + 1}</td><td className="p-2">{row.date}</td>
                    <td className="max-w-56 whitespace-normal break-all p-2">{row.summary}</td>
                    <td className="max-w-44 whitespace-normal break-all p-2">{row.counterparty || '—'}</td>
                    <td className="p-2">{row.serial_no || '—'}</td>
                    {[row.debit, row.credit, row.statement_balance].map((value, index) => (
                      <td key={index} className="p-2 text-right tabular-nums">{index < 2 && value === '0.00' ? '—' : value ?? '—'}</td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {count > size && !review && <div className="flex items-center justify-end gap-3 text-xs">
            <button type="button" className="rounded border px-2 py-1 disabled:opacity-50" disabled={page === 0} onClick={() => setPage(page - 1)}>上一页</button>
            <span>{page + 1} / {Math.ceil(count / size)}</span>
            <button type="button" className="rounded border px-2 py-1 disabled:opacity-50" disabled={start + size >= count} onClick={() => setPage(page + 1)}>下一页</button>
          </div>}
        </>
      )}
    </div>
  )
}
