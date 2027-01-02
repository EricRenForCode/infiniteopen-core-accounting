import { usePeriodDateRange } from '@/hooks/usePeriodDateRange'
import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import api from '@/lib/api'
import { AccountPicker, type SelectedAccount } from '@/components/AccountPicker'
import { useLedgerPeriod } from '@/features/ledgers/useLedgerPeriod'
import LedgerRange from './LedgerRange'
import LedgerPeriodPicker from './LedgerPeriodPicker'

interface DetailLedgerRow {
  date: string
  voucher_id?: string
  voucher_no: string
  account_code: string
  summary: string
  debit: number | string
  credit: number | string
  balance_direction: string
  balance: number | string
}

interface DetailLedgerData {
  period: { year: number; month: number }
  account: { id: string; code: string; name: string }
  opening_balance: number | string
  opening_direction: string
  rows: DetailLedgerRow[]
  current_debit: number | string
  current_credit: number | string
  closing_balance: number | string
  closing_direction: string
}

function fmt(n: number | string): string {
  const val = typeof n === 'string' ? parseFloat(n) : n
  if (!val || val === 0) return ''
  return val.toLocaleString('zh-CN', {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  })
}

interface Props {
  initialAccountId?: string
  initialPeriodId?: string
}

export default function DetailLedger({ initialAccountId, initialPeriodId }: Props) {
  const scope = useLedgerPeriod(initialPeriodId)
  const { periodId } = scope
  const { dateFrom, dateTo, setDateFrom, setDateTo, clearDates } = usePeriodDateRange(periodId)
  const [account, setAccount] = useState<Pick<SelectedAccount, 'id'> | null>(
    initialAccountId ? { id: initialAccountId } : null,
  )

  const accountId = account?.id || ''

  const { data, isLoading, isError, error } = useQuery<DetailLedgerData>({
    queryKey: ['detail-ledger', accountId, periodId, dateFrom, dateTo],
    queryFn: async () => {
      const params: Record<string, string> = { period_id: periodId }
      if (dateFrom) params.date_from = dateFrom
      if (dateTo) params.date_to = dateTo
      const { data } = await api.get<DetailLedgerData>(
        `/reports/detail-ledger/${accountId}`,
        { params },
      )
      return data
    },
    enabled: !scope.range && !!periodId && !!accountId,
  })

  const errorMessage = (() => {
    if (!error) return null
    const err = error as { response?: { data?: { detail?: string } } }
    return err?.response?.data?.detail || '加载明细账失败'
  })()

  if (scope.isError) return <p role="alert" className="p-6">期间加载失败，请刷新后重试。</p>
  if (scope.isLoading) return <p role="status" className="p-6">正在加载期间…</p>
  if (initialPeriodId && !periodId) {
    return <div role="alert" className="p-6 text-sm">
      凭证所属期间不存在。
      {scope.picker.workId && <button className="ml-2 text-accent hover:underline"
        onClick={() => scope.selectPeriod(scope.picker.workId)}>返回工作期间</button>}
    </div>
  }

  if (scope.range && scope.currentPeriod) {
    return <LedgerRange mode="detail" periods={scope.periods} initial={scope.currentPeriod}
      onMonth={id => { clearDates(); scope.selectPeriod(id) }} onBack={() => scope.setRange(false)} account={account} setAccount={setAccount} />
  }

  return (
    <div className="p-6 max-w-6xl mx-auto">
      {/* Header */}
      <div className="flex items-center justify-between mb-6 gap-4 flex-wrap">
        <div>
          <h2 className="text-2xl font-bold">三栏明细账</h2>
          <p className="text-sm text-muted-foreground mt-1">
            {data?.account && `${data.account.code} ${data.account.name}`}
            {data?.period && ` — ${data.period.year}年${data.period.month}月`}
          </p>
        </div>
        <div className="flex items-center gap-3 flex-wrap">
          <div className="w-56">
            <AccountPicker
              includeDisabled
              value={account?.id}
              onChange={setAccount}
              placeholder="选择科目..."
            />
          </div>
          <LedgerPeriodPicker {...scope.picker} onRange={() => scope.setRange(true)} />
          <input
            type="date"
            value={dateFrom}
            onChange={(e) => setDateFrom(e.target.value)}
            className="rounded-md border px-3 py-1.5 text-sm focus:outline-none focus:ring-2 focus:ring-accent"
          />
          <span className="text-sm text-muted-foreground">至</span>
          <input
            type="date"
            value={dateTo}
            onChange={(e) => setDateTo(e.target.value)}
            className="rounded-md border px-3 py-1.5 text-sm focus:outline-none focus:ring-2 focus:ring-accent"
          />
        </div>
      </div>

      {/* Loading */}
      {isLoading && (
        <div className="rounded-lg border bg-card p-12 text-center text-muted-foreground">
          加载中...
        </div>
      )}

      {/* Error */}
      {isError && (
        <div className="rounded-lg border bg-red-50 p-8 text-center">
          <p className="text-red-600 font-medium">{errorMessage}</p>
        </div>
      )}

      {/* Empty selection */}
      {!accountId || !periodId ? (
        <div className="rounded-lg border bg-card p-12 text-center text-muted-foreground">
          <p className="text-lg">请选择科目和会计期间查询明细账</p>
        </div>
      ) : null}

      {/* Table */}
      {data && accountId && periodId && (
        <div className="rounded-lg border bg-card overflow-hidden">
          <div className="overflow-x-auto">
            <table className="w-full">
              <thead>
                <tr className="border-b bg-gray-50">
                  <th className="px-3 py-2.5 text-left text-xs font-medium text-muted-foreground">日期</th>
                  <th className="px-3 py-2.5 text-left text-xs font-medium text-muted-foreground">凭证号</th>
                  <th className="px-3 py-2.5 text-left text-xs font-medium text-muted-foreground">摘要</th>
                  <th className="px-3 py-2.5 text-right text-xs font-medium text-muted-foreground">借方</th>
                  <th className="px-3 py-2.5 text-right text-xs font-medium text-muted-foreground">贷方</th>
                  <th className="px-3 py-2.5 text-center text-xs font-medium text-muted-foreground">方向</th>
                  <th className="px-3 py-2.5 text-right text-xs font-medium text-muted-foreground">余额</th>
                </tr>
              </thead>
              <tbody>
                {/* Opening balance */}
                <tr className="border-b bg-gray-50/50 text-sm text-muted-foreground">
                  <td className="px-3 py-2" colSpan={5}>期初余额</td>
                  <td className="px-3 py-2 text-center font-mono">{data.opening_direction}</td>
                  <td className="px-3 py-2 text-right font-mono">{fmt(data.opening_balance)}</td>
                </tr>

                {data.rows.map((row, idx) => (
                  <tr key={idx} className="border-b hover:bg-gray-50/50 transition-colors">
                    <td className="px-3 py-2 text-sm whitespace-nowrap">{row.date}</td>
                    <td className="px-3 py-2 text-sm font-mono whitespace-nowrap">
                      {row.voucher_id ? (
                        <Link className="text-accent hover:underline" to="/vouchers/$voucherId"
                          params={{ voucherId: row.voucher_id }} target="_blank" rel="noopener noreferrer"
                          title="在新标签页查看凭证">{row.voucher_no}</Link>
                      ) : row.voucher_no}
                    </td>
                    <td className="px-3 py-2 text-sm max-w-[260px] truncate">
                      {row.account_code && row.account_code !== data.account.code && (
                        <span className="mr-2 font-mono text-muted-foreground">{row.account_code}</span>
                      )}
                      {row.summary || '-'}
                    </td>
                    <td className="px-3 py-2 text-right text-sm font-mono">{fmt(row.debit)}</td>
                    <td className="px-3 py-2 text-right text-sm font-mono">{fmt(row.credit)}</td>
                    <td className="px-3 py-2 text-center text-sm font-mono">{row.balance_direction}</td>
                    <td className="px-3 py-2 text-right text-sm font-mono font-medium">{fmt(row.balance)}</td>
                  </tr>
                ))}

                {data.rows.length === 0 && (
                  <tr className="border-b">
                    <td className="px-3 py-6 text-center text-sm text-muted-foreground" colSpan={7}>
                      该科目在所选期间内尚无已记账凭证
                    </td>
                  </tr>
                )}
              </tbody>
              <tfoot>
                <tr className="border-t-2 bg-gray-100 font-bold">
                  <td className="px-3 py-2 text-sm" colSpan={3}>本期合计</td>
                  <td className="px-3 py-2 text-right text-sm font-mono">{fmt(data.current_debit)}</td>
                  <td className="px-3 py-2 text-right text-sm font-mono">{fmt(data.current_credit)}</td>
                  <td className="px-3 py-2" />
                  <td className="px-3 py-2" />
                </tr>
                <tr className="bg-gray-100 font-bold">
                  <td className="px-3 py-2 text-sm" colSpan={5}>期末余额</td>
                  <td className="px-3 py-2 text-center font-mono">{data.closing_direction}</td>
                  <td className="px-3 py-2 text-right text-sm font-mono">{fmt(data.closing_balance)}</td>
                </tr>
              </tfoot>
            </table>
          </div>
        </div>
      )}
    </div>
  )
}
