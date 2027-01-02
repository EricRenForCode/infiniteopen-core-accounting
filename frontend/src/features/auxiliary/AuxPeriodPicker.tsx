import LedgerPeriodPicker from '@/features/ledgers/LedgerPeriodPicker'
import { periodKey } from '@/features/ledgers/rangeTotals'
import type { Period } from '@/types/period'
import { lookupPeriods, type Lookup } from './lookup'

type Props = ReturnType<typeof lookupPeriods> & {
  periods: Period[]
  workId: string
  lookup: Lookup
  ledger: boolean
  onChange: (selection: Lookup) => void
}

const control = 'rounded-md border bg-card px-3 py-1.5 text-sm text-foreground'

export default function AuxPeriodPicker({ periods, workId, start, end, lookup, ledger, onChange }: Props) {
  const range = lookup.range ?? 'month'
  const endId = end?.id ?? workId
  return <div className="flex flex-wrap items-center gap-3 text-sm">
    {ledger && <label className="flex items-center gap-2">查账范围
      <select value={range} className={control} onChange={e => {
        const mode = e.target.value as Lookup['range']
        const period = range === 'all' && mode !== 'custom' ? lookup.period ?? workId : endId
        onChange({ range: mode, period, from: mode === 'custom' ? start?.id ?? endId : undefined })
      }}>
        <option value="month">单月</option>
        <option value="recent">近 12 个月</option>
        <option value="all">全部历史</option>
        <option value="custom">自定义起止月份</option>
      </select>
    </label>}
    {range === 'month' && <LedgerPeriodPicker periods={periods} workId={workId}
      value={end?.id ?? ''} selectPeriod={period => onChange({ period, range })} />}
    {range === 'custom' && <label className="flex items-center gap-2">起始月份
      <select className={control} value={start?.id ?? ''}
        onChange={e => onChange({ range, from: e.target.value, period: endId })}>
        {!start && <option value="">请选择</option>}
        {periods.map(p => <option key={p.id} value={p.id}>{periodKey(p)}</option>)}
      </select>
    </label>}
    {(range === 'custom' || range === 'recent') && <label className="flex items-center gap-2">截止月份
      <select className={control} value={end?.id ?? ''}
        onChange={e => onChange({ range, from: lookup.from, period: e.target.value })}>
        {!end && <option value="">请选择</option>}
        {periods.map(p => <option key={p.id} value={p.id}>{periodKey(p)}</option>)}
      </select>
    </label>}
    {(range === 'recent' || range === 'all') && start && end &&
      <span className="tabular-nums text-muted-foreground">{periodKey(start)} 至 {periodKey(end)}</span>}
  </div>
}
