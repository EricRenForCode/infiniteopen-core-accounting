import { useQuery } from '@tanstack/react-query'
import { AccountPicker } from '@/components/AccountPicker'
import api from '@/lib/api'
import type { Period } from '@/types/period'

interface Props {
  accountId: string
  onAccount: (id: string) => void
  periodId: string
  onPeriod: (period?: Period) => void
  required?: boolean
}

export default function JournalFilters({ accountId, onAccount, periodId, onPeriod, required }: Props) {
  const { data } = useQuery<{ periods: Period[] }>({
    queryKey: ['periods'],
    queryFn: async () => (await api.get('/periods')).data,
  })
  const periods = data?.periods ?? []
  return (
    <>
      <div className="w-56">
        <AccountPicker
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
        <option value="">{required ? '选择期间' : '全部期间'}</option>
        {periods.map((p) => (
          <option key={p.id} value={p.id}>
            {p.year}年{p.month}月{p.status === 'closed' ? '（已结账）' : ''}
          </option>
        ))}
      </select>
    </>
  )
}
