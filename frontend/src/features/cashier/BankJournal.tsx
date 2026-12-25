import { useState } from 'react'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { isAxiosError } from 'axios'
import api from '@/lib/api'
import { Upload } from 'lucide-react'

import { usePeriodDateRange } from '@/hooks/usePeriodDateRange'
import { useJournalPeriod } from './useJournalPeriod'
import JournalFilters from './JournalFilters'
import JournalTable from './JournalTable'
import JournalOpening from './JournalOpening'
import { journalError, type JournalData } from './journal'

export default function BankJournal() {
  const queryClient = useQueryClient()
  const [accountId, setAccountId] = useState('')
  const [opening, setOpening] = useState('')
  const { period, setPeriod, ready } = useJournalPeriod()
  const periodId = period?.id ?? ''
  const { dateFrom, dateTo, setDateFrom, setDateTo } = usePeriodDateRange(periodId)

  const { data, isLoading, isError } = useQuery<JournalData>({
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

  const [input, setInput] = useState<string | null>(null)
  const [parseError, setParseError] = useState('')
  const importMut = useMutation({
    mutationFn: (rows: unknown[]) => api.post('/bank-journals/import', {
      account_id: accountId, period_id: periodId, rows,
      ...(opening ? { opening_balance: opening } : {}),
    }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['bank-journals'] })
      queryClient.invalidateQueries({ queryKey: ['period-check', periodId] })
      setInput(null)
    },
  })

  const issue = isAxiosError(importMut.error) ? importMut.error.response?.data?.error : undefined
  const review: { row: number, matches: number } | undefined =
    issue?.code === 'BANK_REVIEW_REQUIRED' ? issue.detail : undefined

  function confirmDistinct() {
    if (!review || !importMut.variables || period?.status !== 'open' || importMut.isPending) return
    importMut.mutate(importMut.variables.map((row, index) =>
      index === review.row - 1 ? { ...(row as object), confirmed_matches: review.matches } : row,
    ))
  }

  function handleImport() {
    if (!input?.trim() || period?.status !== 'open' || importMut.isPending) return
    try {
      const rows = JSON.parse(input)
      setParseError('')
      importMut.mutate(Array.isArray(rows) ? rows : [rows])
    } catch {
      setParseError('请检查 JSON 格式')
    }
  }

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
          <JournalFilters accountId={accountId} onAccount={setAccountId} periodId={periodId} onPeriod={setPeriod} />
          <input type="date" aria-label="开始日期" value={dateFrom} onChange={(e) => setDateFrom(e.target.value)} className="rounded-md border px-3 py-1.5 text-sm" />
          <input type="date" aria-label="结束日期" value={dateTo} onChange={(e) => setDateTo(e.target.value)} className="rounded-md border px-3 py-1.5 text-sm" />
          <button disabled={!accountId || period?.status !== 'open'} onClick={() => {
            importMut.reset()
            setParseError('')
            setOpening('')
            setInput('')
          }} className="disabled:opacity-50 flex items-center gap-1.5 rounded-md border px-3 py-1.5 text-sm hover:bg-gray-50">
            <Upload size={14} />导入流水
          </button>
        </div>
      </div>

      {accountId && period?.status !== 'open' && <p className="mb-4 text-sm text-muted-foreground">请选择未结账期间导入流水</p>}
      {input !== null && (
        <div role="dialog" aria-label="导入银行流水" className="fixed inset-0 z-50 flex items-center justify-center bg-black/30">
          <div className="w-full max-w-lg max-h-[95vh] overflow-y-auto space-y-4 rounded-lg bg-white p-6 shadow-xl">
            <h3 className="text-lg font-bold">导入银行流水</h3>
            <p className="text-sm">粘贴 JSON 数组，借贷金额只填一方。可选字段有 counterparty、serial_no 和 voucher_no。同一账户不会重复导入相同流水号。无流水号时请核对相似交易，任一行有误时整批不导入。</p>
            <JournalOpening data={data} label="银行对账单期初" disabled={importMut.isPending}
              value={opening} onChange={setOpening} />
            <textarea aria-label="流水 JSON" rows={7} value={input} disabled={importMut.isPending} onChange={(e) => {
              importMut.reset()
              setParseError('')
              setInput(e.target.value)
            }}
              placeholder={'[{"date":"YYYY-MM-DD","summary":"收款","debit":"100.00"}]'}
              className="w-full rounded-md border px-3 py-2 font-mono text-sm" />
            {(parseError || importMut.isError) && <p role="alert" className="text-sm text-red-600">{parseError || journalError(importMut.error)}</p>}
            <div className="flex justify-end gap-3">
              <button disabled={importMut.isPending} onClick={() => setInput(null)} className="rounded-md border px-4 py-2 text-sm">取消</button>
              <button disabled={!input.trim() || importMut.isPending} onClick={review ? confirmDistinct : handleImport} className="rounded-md bg-accent px-4 py-2 text-sm text-white disabled:opacity-50">
                {review ? `已核实第${review.row}行为不同交易，继续导入` : '确认导入'}
              </button>
            </div>
          </div>
        </div>
      )}
      {importMut.isSuccess && <p role="status" className="mb-4 text-sm text-green-700">已导入 {importMut.data.data.imported} 条流水</p>}

      {isLoading && <div className="rounded-lg border bg-card p-12 text-center text-muted-foreground">加载中...</div>}
      {isError && <div className="rounded-lg border bg-red-50 p-8 text-center"><p className="text-red-600 font-medium">加载失败</p></div>}
      {!accountId && <div className="rounded-lg border bg-card p-12 text-center text-muted-foreground"><p className="text-lg">请选择科目查询银行日记账</p></div>}

      {data && <JournalTable data={data} bank />}
    </div>
  )
}
