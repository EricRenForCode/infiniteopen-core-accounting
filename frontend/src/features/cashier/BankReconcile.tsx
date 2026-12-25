import { useState } from 'react'
import { useMutation } from '@tanstack/react-query'
import api from '@/lib/api'
import { useCurrentPeriod } from '@/hooks/useCurrentPeriod'
import { CheckCircle, XCircle } from 'lucide-react'
import JournalFilters from './JournalFilters'
import { journalError } from './journal'

interface ReconData {
  matched: Array<{ bank_entry_id: string; voucher_entry_id: string; date: string; amount: string; description: string }>
  bank_only: Array<{ id: string; date: string; amount: string; summary: string; counterparty: string }>
  voucher_only: Array<{ id: string; date: string; voucher_no: string; amount: string; summary: string }>
  bank_balance: string
  voucher_balance: string
  reconciled_balance: string
  bank_opening: string
  voucher_opening: string
  opening_difference: string
  bank_closing: string
  voucher_closing: string
  closing_difference: string
}

function fmt(n: number | string): string {
  const val = typeof n === 'string' ? parseFloat(n) : n
  return val.toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
}

export default function BankReconcile() {
  const [accountId, setAccountId] = useState('')
  const { periodId, selectPeriod } = useCurrentPeriod()

  const reconMut = useMutation({
    mutationFn: (body: { account_id: string; period_id: string }) =>
      api.post<ReconData>('/bank-reconcile', body),
  })
  const forCurrentPeriod = reconMut.variables?.period_id === periodId
  const data = forCurrentPeriod ? reconMut.data?.data : undefined

  function handleReconcile() {
    reconMut.mutate({ account_id: accountId, period_id: periodId })
  }

  return (
    <div className="p-6 max-w-7xl mx-auto">
      <div className="flex flex-wrap gap-4 items-center justify-between mb-6">
        <div>
          <h2 className="text-2xl font-bold">银行对账</h2>
          <p className="text-sm text-muted-foreground mt-1">将银行流水与企业账务进行自动匹配对账</p>
        </div>
        <div className="flex flex-wrap items-center gap-3">
          <JournalFilters
            required
            accountId={accountId}
            periodId={periodId}
            onAccount={(id) => { setAccountId(id); reconMut.reset() }}
            onPeriod={(period) => { if (period) selectPeriod(period.id); reconMut.reset() }}
          />
          <button onClick={handleReconcile} disabled={!accountId || !periodId || reconMut.isPending} className="rounded-md bg-accent px-4 py-2 text-sm font-medium text-white hover:bg-accent/90 disabled:opacity-50">
            {reconMut.isPending ? '对账中...' : '开始对账'}
          </button>
        </div>
      </div>

      {forCurrentPeriod && reconMut.isError && <p role="alert" className="text-red-600">{journalError(reconMut.error)}</p>}
      {(!forCurrentPeriod || reconMut.isIdle) && (
        <div className="rounded-lg border bg-card p-12 text-center text-muted-foreground">
          <p className="text-lg">请选择银行科目和会计期间开始对账</p>
        </div>
      )}

      {reconMut.isPending && <div className="rounded-lg border bg-card p-12 text-center text-muted-foreground">对账中...</div>}

      {data && (
        <>
          {data.bank_opening != null && (
            <section className="mb-6 rounded-lg border bg-card p-4">
              <h3 className="font-semibold">余额核对</h3>
              <p className="mt-1 text-sm text-muted-foreground">
                银行余额按日记账推算。首笔未指定实际期初时沿用启账期初，仍需核对银行对账单。
              </p>
              <div className="overflow-x-auto">
                <table className="mt-3 w-full whitespace-nowrap text-right text-sm">
                  <thead><tr className="text-muted-foreground">
                    <th className="text-left">项目</th><th>银行日记账</th><th>企业总账</th><th>企业减银行</th>
                  </tr></thead>
                  <tbody>
                    {[
                      ['期初余额', data.bank_opening, data.voucher_opening, data.opening_difference],
                      ['期末余额', data.bank_closing, data.voucher_closing, data.closing_difference],
                    ].map(([label, bank, book, gap]) => (
                      <tr key={label} className="border-t font-mono">
                        <th className="py-2 text-left font-medium">{label}</th>
                        <td className="pl-3">{fmt(bank)}</td><td className="pl-3">{fmt(book)}</td>
                        <td className={Number(gap) ? 'pl-3 text-red-600' : 'pl-3'}>{fmt(gap)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              {(Number(data.opening_difference) !== 0 || Number(data.closing_difference) !== 0) && (
                <p role="alert" className="mt-2 text-sm text-amber-800">余额存在差额，请核对期初未达账项与本期收付。</p>
              )}
            </section>
          )}
          <h3 className="mb-3 font-semibold">本期发生额核对</h3>
          <div className="grid gap-4 mb-6 sm:grid-cols-3">
            {[
              { label: '银行本期净额', value: data.bank_balance },
              { label: '企业本期净额', value: data.voucher_balance },
              { label: '差额（企业减银行）', difference: true, value: data.reconciled_balance },
            ].map((item) => (
              <div key={item.label} className="rounded-lg border bg-card p-4">
                <p className="text-sm text-muted-foreground">{item.label}</p>
                <p className={`text-2xl font-bold font-mono mt-1 ${!item.difference ? '' : Number(item.value) !== 0 ? 'text-red-600' : data.bank_only.length || data.voucher_only.length ? 'text-amber-600' : 'text-green-600'}`}>
                  {fmt(item.value)}
                </p>
              </div>
            ))}
          </div>

          {/* Matched */}
          <div className="rounded-lg border bg-card overflow-hidden mb-6">
            <div className="px-4 py-3 bg-green-50 border-b flex items-center gap-2">
              <CheckCircle size={16} className="text-green-600" />
              <span className="font-medium text-green-700">本期已匹配流水 ({data.matched.length} 笔)</span>
            </div>
            {data.matched.length > 0 ? (
              <table className="w-full">
                <thead>
                  <tr className="border-b bg-gray-50">
                    <th className="px-3 py-2 text-left text-xs font-medium text-muted-foreground">日期</th>
                    <th className="px-3 py-2 text-left text-xs font-medium text-muted-foreground">描述</th>
                    <th className="px-3 py-2 text-right text-xs font-medium text-muted-foreground">金额</th>
                  </tr>
                </thead>
                <tbody>
                  {data.matched.map((m, i) => (
                    <tr key={i} className="border-b">
                      <td className="px-3 py-2 text-sm">{m.date}</td>
                      <td className="px-3 py-2 text-sm">{m.description}</td>
                      <td className="px-3 py-2 text-right text-sm font-mono">{fmt(m.amount)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            ) : <div className="p-4 text-sm text-muted-foreground">无匹配项</div>}
          </div>

          {/* Unmatched: Bank only */}
          <div className="rounded-lg border bg-card overflow-hidden mb-6">
            <div className="px-4 py-3 bg-yellow-50 border-b flex items-center gap-2">
              <XCircle size={16} className="text-yellow-600" />
              <span className="font-medium text-yellow-700">银行已记 企业未记 ({data.bank_only.length} 笔)</span>
            </div>
            {data.bank_only.length > 0 && (
              <table className="w-full">
                <thead>
                  <tr className="border-b bg-gray-50">
                    <th className="px-3 py-2 text-left text-xs font-medium text-muted-foreground">日期</th>
                    <th className="px-3 py-2 text-left text-xs font-medium text-muted-foreground">摘要</th>
                    <th className="px-3 py-2 text-left text-xs font-medium text-muted-foreground">对方</th>
                    <th className="px-3 py-2 text-right text-xs font-medium text-muted-foreground">金额</th>
                  </tr>
                </thead>
                <tbody>
                  {data.bank_only.map((b, i) => (
                    <tr key={i} className="border-b">
                      <td className="px-3 py-2 text-sm">{b.date}</td>
                      <td className="px-3 py-2 text-sm">{b.summary}</td>
                      <td className="px-3 py-2 text-sm text-muted-foreground">{b.counterparty}</td>
                      <td className="px-3 py-2 text-right text-sm font-mono">{fmt(b.amount)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>

          {/* Unmatched: Voucher only */}
          <div className="rounded-lg border bg-card overflow-hidden">
            <div className="px-4 py-3 bg-blue-50 border-b flex items-center gap-2">
              <XCircle size={16} className="text-blue-600" />
              <span className="font-medium text-blue-700">企业已记 银行未记 ({data.voucher_only.length} 笔)</span>
            </div>
            {data.voucher_only.length > 0 && (
              <table className="w-full">
                <thead>
                  <tr className="border-b bg-gray-50">
                    <th className="px-3 py-2 text-left text-xs font-medium text-muted-foreground">日期</th>
                    <th className="px-3 py-2 text-left text-xs font-medium text-muted-foreground">凭证号</th>
                    <th className="px-3 py-2 text-left text-xs font-medium text-muted-foreground">摘要</th>
                    <th className="px-3 py-2 text-right text-xs font-medium text-muted-foreground">金额</th>
                  </tr>
                </thead>
                <tbody>
                  {data.voucher_only.map((v, i) => (
                    <tr key={i} className="border-b">
                      <td className="px-3 py-2 text-sm">{v.date}</td>
                      <td className="px-3 py-2 text-sm font-mono text-accent">{v.voucher_no}</td>
                      <td className="px-3 py-2 text-sm">{v.summary}</td>
                      <td className="px-3 py-2 text-right text-sm font-mono">{fmt(v.amount)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
        </>
      )}
    </div>
  )
}
