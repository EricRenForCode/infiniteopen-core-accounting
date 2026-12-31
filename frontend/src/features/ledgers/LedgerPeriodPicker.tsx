import { CalendarRange } from 'lucide-react'
import { isDemo } from '@/demo/mode'
import { formatPeriod } from '@/lib/utils'
import type { Period } from '@/types/period'

interface Props {
  periods: Period[]
  value: string
  workId: string
  selectPeriod: (id: string) => void
  onRange?: () => void
}

export default function LedgerPeriodPicker({ periods, value, workId, selectPeriod, onRange }: Props) {
  const years = Array.from(new Set(periods.map(p => p.year)))
  return (
    <div className="flex flex-wrap items-center gap-2">
      <select
        aria-label="账簿期间"
        title="只切换查账月份"
        value={value}
        onChange={e => selectPeriod(e.target.value)}
        disabled={!periods.length}
        className="rounded-md border px-3 py-1.5 text-sm focus:outline-none focus:ring-2 focus:ring-accent"
      >
        {!periods.length && <option value="">暂无期间</option>}
        {years.map(year => (
          <optgroup key={year} label={year + ' 年'}>
            {periods.filter(p => p.year === year).map(p => (
              <option key={p.id} value={p.id}>
                {formatPeriod(p.year, p.month)}{p.status === 'closed' ? '（已结账）' : ''}
              </option>
            ))}
          </optgroup>
        ))}
      </select>
      {value !== workId && <button type="button" onClick={() => selectPeriod(workId)}
        className="text-sm text-accent hover:underline">返回工作期间</button>}
      {!isDemo && onRange && <button type="button" disabled={!value} onClick={onRange}
        className="inline-flex items-center gap-1.5 rounded-md border border-accent/30 bg-accent/5 px-3 py-1.5 text-sm font-medium text-accent hover:bg-accent/10 disabled:opacity-50">
        <CalendarRange size={16} />跨期查询
      </button>}
    </div>
  )
}
