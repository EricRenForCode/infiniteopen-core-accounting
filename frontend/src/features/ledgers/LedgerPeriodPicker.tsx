import { useCurrentPeriod } from '@/hooks/useCurrentPeriod'
import { formatPeriod } from '@/lib/utils'

export default function LedgerPeriodPicker() {
  const { periodId, periods, selectPeriod } = useCurrentPeriod()
  return (
    <select
      aria-label="账簿期间"
      title="同步切换工作期间"
      value={periodId}
      onChange={e => selectPeriod(e.target.value)}
      disabled={!periods.length}
      className="rounded-md border px-3 py-1.5 text-sm focus:outline-none focus:ring-2 focus:ring-accent"
    >
      {!periods.length && <option value="">暂无期间</option>}
      {periods.map(p => (
        <option key={p.id} value={p.id}>
          {formatPeriod(p.year, p.month)}{p.status === 'closed' ? '（已结账）' : ''}
        </option>
      ))}
    </select>
  )
}
