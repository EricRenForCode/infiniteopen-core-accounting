import { useCurrentPeriod } from '@/hooks/useCurrentPeriod'
import { AccountPicker } from '@/components/AccountPicker'
import type { Period } from '@/types/period'

interface Props {
  accountId: string
  onAccount: (id: string) => void
  periodId: string
  onPeriod: (period?: Period) => void
  reconciliation?: boolean
}

export default function JournalFilters({ accountId, onAccount, periodId, onPeriod, reconciliation }: Props) {
  const { periods } = useCurrentPeriod()
  return (
    <>
      <div className="w-56">
        <AccountPicker
          includeDisabled={reconciliation}
          value={accountId}
          onChange={(account) => onAccount(account.id)}
          filter={(account) => account.is_cash && !account.children?.length}
          placeholder="选择现金或银行科目"
        />
      </div>
      <select
        aria-label="会计期间"
        value={periodId}
        onChange={(e) => onPeriod(periods.find((p) => p.id === e.target.value))}
        className="rounded-md border px-3 py-1.5 text-sm"
      >
        <option value="" disabled={reconciliation}>{reconciliation ? '选择期间' : '全部期间'}</option>
        {periods.map((p) => (
          <option key={p.id} value={p.id}>
            {p.year}年{p.month}月{p.status === 'closed' ? '（已结账）' : ''}
          </option>
        ))}
      </select>
    </>
  )
}
