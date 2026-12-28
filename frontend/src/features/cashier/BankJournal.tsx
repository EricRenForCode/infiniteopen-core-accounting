import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import api from '@/lib/api'
import { Upload } from 'lucide-react'

import { usePeriodDateRange } from '@/hooks/usePeriodDateRange'
import { useJournalPeriod } from './useJournalPeriod'
import JournalFilters from './JournalFilters'
import JournalTable from './JournalTable'
import BankImportDialog from './BankImportDialog'
import type { JournalData } from './journal'

export default function BankJournal() {
  const [accountId, setAccountId] = useState('')
  const [importing, setImporting] = useState(false)
  const [imported, setImported] = useState<number>()
  const { period, setPeriod, ready } = useJournalPeriod()
  const periodId = period?.id ?? ''
  const { dateFrom, dateTo, setDateFrom, setDateTo } = usePeriodDateRange(periodId)

  const { data, isLoading, isError, isFetching } = useQuery<JournalData>({
    queryKey: ['bank-journals', accountId, periodId, dateFrom, dateTo],
    queryFn: async () => {
      const params: Record<string, string> = { account_id: accountId }
      if (periodId) params.period_id = periodId
      if (dateFrom) params.date_from = dateFrom
      if (dateTo) params.date_to = dateTo
      const { data } = await api.get<JournalData>('/bank-journals', { params })
      return data
    },
    enabled: !!accountId && ready,
  })

  return (
    <div className="p-6 max-w-7xl mx-auto">
      <div className="flex flex-wrap gap-4 items-center justify-between mb-6">
        <div>
          <h2 className="text-2xl font-bold">银行日记账</h2>
          <p className="text-sm text-muted-foreground mt-1">
            {data?.account && `${data.account.code} ${data.account.name}`}
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-3">
          <JournalFilters accountId={accountId} onAccount={id => { setImported(undefined); setAccountId(id) }} periodId={periodId} onPeriod={next => { setImported(undefined); setPeriod(next) }} />
          <input type="date" aria-label="开始日期" value={dateFrom} onChange={(e) => setDateFrom(e.target.value)} className="rounded-md border px-3 py-1.5 text-sm" />
          <input type="date" aria-label="结束日期" value={dateTo} onChange={(e) => setDateTo(e.target.value)} className="rounded-md border px-3 py-1.5 text-sm" />
          <button disabled={!accountId || period?.status !== 'open'} onClick={() => {
            setImported(undefined)
            setImporting(true)
          }} className="disabled:opacity-50 flex items-center gap-1.5 rounded-md border px-3 py-1.5 text-sm hover:bg-gray-50">
            <Upload size={14} />导入流水
          </button>
        </div>
      </div>

      {accountId && period?.status !== 'open' && <p className="mb-4 text-sm text-muted-foreground">请选择未结账期间导入流水</p>}
      {importing && period && (
        <BankImportDialog key={accountId} accountId={accountId} period={period} onPeriod={setPeriod}
          data={data} loading={isFetching} onClose={count => {
            setImported(count)
            setImporting(false)
          }} />
      )}
      {imported !== undefined && <p role="status" className="mb-4 text-sm text-green-700">已导入 {imported} 条流水</p>}

      {isLoading && <div className="rounded-lg border bg-card p-12 text-center text-muted-foreground">加载中...</div>}
      {isError && <div className="rounded-lg border bg-red-50 p-8 text-center"><p className="text-red-600 font-medium">加载失败</p></div>}
      {!accountId && <div className="rounded-lg border bg-card p-12 text-center text-muted-foreground"><p className="text-lg">请选择科目查询银行日记账</p></div>}

      {data && <JournalTable data={data} bank />}
    </div>
  )
}
