import { useState } from 'react'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import api from '@/lib/api'
import { Plus } from 'lucide-react'

import { usePeriodDateRange } from '@/hooks/usePeriodDateRange'
import { periodDates, voucherDateError } from '@/lib/periodDates'
import { useJournalPeriod } from './useJournalPeriod'
import JournalFilters from './JournalFilters'
import JournalTable from './JournalTable'
import JournalOpening from './JournalOpening'
import { journalError, type JournalData } from './journal'

export default function CashJournal() {
  const queryClient = useQueryClient()
  const [accountId, setAccountId] = useState('')
  const [opening, setOpening] = useState('')
  const { period, setPeriod, ready } = useJournalPeriod()
  const periodId = period?.id ?? ''
  const { dateFrom, dateTo, setDateFrom, setDateTo } = usePeriodDateRange(periodId)
  const [showForm, setShowForm] = useState(false)
  const [formDate, setFormDate] = useState('')
  const [formSummary, setFormSummary] = useState('')
  const [formDebit, setFormDebit] = useState('')
  const [formCredit, setFormCredit] = useState('')
  const [formParty, setFormParty] = useState('')
  const [voucherNo, setVoucherNo] = useState('')
  const limits = period && periodDates(period)
  const dateError = voucherDateError(period, formDate)

  const { data, isLoading, isError } = useQuery<JournalData>({
    queryKey: ['cash-journals', accountId, periodId, dateFrom, dateTo],
    queryFn: async () => {
      const params: Record<string, string> = { account_id: accountId }
      if (periodId) params.period_id = periodId
      if (dateFrom) params.date_from = dateFrom
      if (dateTo) params.date_to = dateTo
      const { data } = await api.get<JournalData>('/cash-journals', { params })
      return data
    },
    enabled: !!accountId && ready,
  })

  const createMut = useMutation({
    mutationFn: (body: Record<string, unknown>) =>
      api.post('/cash-journals', body, { params: { period_id: periodId } }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['cash-journals'] })
      setShowForm(false)
      setFormSummary('')
      setFormDebit('')
      setFormCredit('')
      setFormParty('')
      setVoucherNo('')
    },
  })

  function handleSubmit(e: React.FormEvent) {
    e.preventDefault()
    if (!formSummary.trim() || dateError || createMut.isPending) return
    createMut.mutate({
      date: formDate,
      account_id: accountId,
      opening_balance: opening || undefined,
      summary: formSummary.trim(),
      debit: formDebit || '0',
      credit: formCredit || '0',
      voucher_no: voucherNo.trim() || undefined,
      counterparty: formParty || undefined,
    })
  }

  return (
    <div className="p-6 max-w-7xl mx-auto">
      <div className="flex flex-wrap gap-4 items-center justify-between mb-6">
        <div>
          <h2 className="text-2xl font-bold">现金日记账</h2>
          <p className="text-sm text-muted-foreground mt-1">
            {data?.account && `${data.account.code} ${data.account.name}`}
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-3">
          <JournalFilters accountId={accountId} onAccount={setAccountId} periodId={periodId} onPeriod={setPeriod} />
          <input type="date" aria-label="开始日期" value={dateFrom} onChange={(e) => setDateFrom(e.target.value)} className="rounded-md border px-3 py-1.5 text-sm" />
          <input type="date" aria-label="结束日期" value={dateTo} onChange={(e) => setDateTo(e.target.value)} className="rounded-md border px-3 py-1.5 text-sm" />
          <button disabled={!accountId || period?.status !== 'open'} onClick={() => {
            createMut.reset()
            setOpening('')
            if (limits) setFormDate(limits.defaultDate)
            setShowForm(true)
          }} className="disabled:opacity-50 flex items-center gap-1.5 rounded-md bg-accent px-3 py-1.5 text-sm font-medium text-white hover:bg-accent/90">
            <Plus size={14} />录入
          </button>
        </div>
      </div>

      {accountId && period?.status !== 'open' && <p className="mb-4 text-sm text-muted-foreground">请选择未结账期间录入流水</p>}

      {showForm && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/30">
          <div className="bg-white rounded-lg shadow-xl p-6 w-full max-w-md max-h-[95vh] overflow-y-auto">
            <h3 className="text-lg font-bold mb-4">录入现金日记账</h3>
            <form onSubmit={handleSubmit} className="space-y-3">
              <div>
                <label className="block text-sm font-medium mb-1">日期</label>
                <input type="date" required aria-label="日期" min={limits?.min} max={limits?.max} value={formDate} onChange={(e) => setFormDate(e.target.value)} className="w-full rounded-md border px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-accent" />
                {dateError && <p role="alert" className="mt-1 text-xs text-red-600">{dateError}</p>}
              </div>
              <div>
                <label className="block text-sm font-medium mb-1">摘要</label>
                <input type="text" required aria-label="摘要" value={formSummary} onChange={(e) => setFormSummary(e.target.value)} className="w-full rounded-md border px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-accent" placeholder="请输入摘要" maxLength={200} />
              </div>
              <JournalOpening data={data} label="实际现金期初" disabled={createMut.isPending}
                value={opening} onChange={setOpening} />
              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="block text-sm font-medium mb-1">借方金额</label>
                  <input type="number" aria-label="借方金额" min="0" step="0.01" value={formDebit} onChange={(e) => setFormDebit(e.target.value)} className="w-full rounded-md border px-3 py-2 text-sm font-mono focus:outline-none focus:ring-2 focus:ring-accent" placeholder="0.00" />
                </div>
                <div>
                  <label className="block text-sm font-medium mb-1">贷方金额</label>
                  <input type="number" aria-label="贷方金额" min="0" step="0.01" value={formCredit} onChange={(e) => setFormCredit(e.target.value)} className="w-full rounded-md border px-3 py-2 text-sm font-mono focus:outline-none focus:ring-2 focus:ring-accent" placeholder="0.00" />
                </div>
              </div>
              <div>
                <label className="block text-sm font-medium mb-1">对方单位</label>
                <input type="text" maxLength={200} value={formParty} onChange={(e) => setFormParty(e.target.value)} className="w-full rounded-md border px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-accent" placeholder="对方单位名称" />
              </div>
              <label className="block text-sm">
                凭证号（可选）
                <input type="text" maxLength={20} value={voucherNo} onChange={(e) => setVoucherNo(e.target.value)}
                  className="mt-1 w-full rounded-md border px-3 py-2" placeholder="留空则保存为未关联流水" />
              </label>
              <p className="text-xs text-muted-foreground">借贷金额只填一方。录入流水不会生成凭证或改变总账。</p>
              {createMut.isError && <p role="alert" className="text-sm text-red-600">{journalError(createMut.error)}</p>}
              <div className="flex justify-end gap-3 pt-2">
                <button type="button" onClick={() => setShowForm(false)} className="rounded-md border px-4 py-2 text-sm hover:bg-gray-50">取消</button>
                <button type="submit" disabled={createMut.isPending || !formSummary.trim() || (Number(formDebit) > 0) === (Number(formCredit) > 0)} className="disabled:opacity-50 rounded-md bg-accent px-4 py-2 text-sm font-medium text-white hover:bg-accent/90">保存</button>
              </div>
            </form>
          </div>
        </div>
      )}

      {isLoading && <div className="rounded-lg border bg-card p-12 text-center text-muted-foreground">加载中...</div>}
      {isError && <div className="rounded-lg border bg-red-50 p-8 text-center"><p className="text-red-600 font-medium">加载失败</p></div>}
      {!accountId && <div className="rounded-lg border bg-card p-12 text-center text-muted-foreground"><p className="text-lg">请选择科目查询现金日记账</p></div>}

      {data && <JournalTable data={data} />}
    </div>
  )
}
