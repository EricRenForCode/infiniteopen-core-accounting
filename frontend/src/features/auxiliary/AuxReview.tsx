import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { ArrowLeft } from 'lucide-react'
import { ErrorCard } from '@/components/ErrorCard'
import { Link } from '@tanstack/react-router'
import { useCurrentPeriod } from '@/hooks/useCurrentPeriod'
import AuxPeriodPicker from './AuxPeriodPicker'
import { lookupPeriods, type Lookup } from './lookup'
import api from '@/lib/api'
import { DEFAULT_PAGE_SIZE } from '@/lib/constants'
import { fen, yuan } from '@/lib/money'
import { periodDates } from '@/lib/periodDates'
import type { AgingResponse, AuxEntity, AuxLedgerResponse, AuxLedgerRow } from '@/types/auxiliary'
import type { Period } from '@/types/period'

interface Props {
  type: string
  entityId: string
  entity?: AuxEntity
  lookup?: Lookup
  onChange?: (lookup: Lookup) => void
  backLabel?: string
  title: string
  ledger: boolean
  aging: boolean
  onBack: () => void
}

type OpeningWarning = { opening_warning: string | null }

const table = 'w-full whitespace-nowrap text-right text-sm tabular-nums [&_th]:px-3 [&_th]:py-2 [&_td]:px-3 [&_td]:py-2 [&_thead]:bg-gray-50 [&_tbody_tr]:border-t'
const box = 'overflow-x-auto rounded-lg border bg-card'
const caption = 'px-3 py-2 text-left font-semibold'

function balance(value: string) {
  const amount = fen(value)
  return amount < 0n ? '贷 ' + yuan(-amount) : amount > 0n ? '借 ' + yuan(amount) : '0.00'
}

export default function AuxReview(props: Props) {
  const { type, entityId, entity, ledger, onBack, title, backLabel } = props
  const { periods, periodId, isError, isLoading } = useCurrentPeriod()
  const [local, setLocal] = useState<Lookup>({})
  const lookup = props.lookup ?? local
  const change = props.onChange ?? setLocal
  const selection = lookupPeriods(periods, periodId, lookup)
  const { start, end, issue } = selection
  return (
    <div className="mx-auto max-w-6xl space-y-4 p-4 sm:p-6">
      <button autoFocus className="flex items-center gap-1 text-sm text-accent hover:underline" onClick={onBack}>
        <ArrowLeft aria-hidden size={16} /> {backLabel ?? '返回辅助核算档案'}
      </button>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-xl font-bold">{title}</h2>
          {entity && <p className="mt-1 break-all text-sm">{entity.code} {entity.name}{!entity.is_enabled && '（停用）'}</p>}
        </div>
        {!!periods.length && <AuxPeriodPicker {...selection} periods={periods} workId={periodId}
          lookup={lookup} ledger={ledger} onChange={change} />}
      </div>
      {isError ? <p role="alert">期间加载失败，请刷新后重试。</p>
        : !periods.length ? <p role="status">{isLoading ? '正在加载期间…' : '请先创建会计期间。'}</p>
        : issue ? <p role="alert" className="text-sm text-amber-800">{issue}</p>
        : start && end && <PeriodReview start={start} period={end} path={`/auxiliaries/${type}/${entityId}`}
            ledger={ledger} aging={props.aging} lookup={lookup} onChange={change} fromArchive={!!entity} />}
    </div>
  )
}

function PeriodReview({ start, period, path, ledger, aging, lookup, onChange, fromArchive }: Pick<Props, 'ledger' | 'aging'> & {
  start: Period
  period: Period
  path: string
  lookup: Lookup
  onChange: (lookup: Lookup) => void
  fromArchive: boolean
}) {
  const range = start.id !== period.id
  const accountId = lookup.account
  const asOf = periodDates(period).max
  // The ledger contains all accounts and entries, including opening-only accounts.
  // Keep that list intact when filtering. Aging must be recomputed per account by the server.
  const book = useQuery({
    queryKey: ['aux-ledger', path, start.id, period.id],
    enabled: ledger,
    staleTime: 0,
    queryFn: async ({ signal }) => (await api.get<AuxLedgerResponse & OpeningWarning>(path + '/ledger', {
      params: { period_id: period.id, ...(range && { start_period_id: start.id }) }, signal,
    })).data,
  })
  // Old servers ignore unknown query parameters and return just the last month.
  const mismatch = ledger && range && book.data && (
    book.data.start_period_id !== start.id || book.data.period_id !== period.id
  )
  const data = ledger && !book.isError && !mismatch ? book.data : undefined
  const selected = data?.accounts.find(a => a.account_id === accountId)
  const canShowAging = !mismatch && aging && (!accountId || !!selected)
  const ages = useQuery({
    queryKey: ['aux-aging', path, asOf, accountId],
    enabled: canShowAging,
    staleTime: 0,
    queryFn: async ({ signal }) => (await api.get<AgingResponse & OpeningWarning>(path + '/aging', {
      params: { as_of_date: asOf, ...(selected && { account_id: selected.account_id }) }, signal,
    })).data,
  })
  if (mismatch) {
    return <p role="alert" className="text-sm text-amber-800">辅助账返回的期间与查询范围不符，请确认服务端已升级。</p>
  }
  // Never substitute all accounts while resolving a saved account or a stale link.
  if (data && accountId && !selected) {
    return <p role="alert" className="text-sm">
      所选期间没有该科目的辅助账记录。
      <button className="ml-2 text-accent underline" onClick={() => onChange({ ...lookup, account: undefined, page: 1 })}>
        查看全部科目
      </button>
    </p>
  }
  const analysis = canShowAging && !ages.isError ? ages.data : undefined
  const entity = data?.entity ?? analysis?.entity
  const warnings = new Set([data?.warning, data?.opening_warning, analysis?.opening_warning].filter(Boolean))
  const accounts = selected ? [selected] : data?.accounts ?? []
  const rows = data && selected ? data.rows.filter(r => r.account_code === selected.account_code) : data?.rows ?? []
  const totals = new Map<string, { debit: bigint; credit: bigint }>()
  for (const row of rows) {
    const item = totals.get(row.account_code) ?? { debit: 0n, credit: 0n }
    item.debit += fen(row.debit)
    item.credit += fen(row.credit)
    totals.set(row.account_code, item)
  }

  return (
    <>
      {!fromArchive && entity && <p className="break-all font-medium">{entity.code} {entity.name}</p>}
      {data && data.accounts.length > 0 && (
        <label className="flex items-center gap-2 text-sm">
          核对科目
          <select className="min-w-0 rounded-md border px-3 py-1.5" value={selected?.account_id ?? ''}
            onChange={e => onChange({ ...lookup, account: e.target.value || undefined, page: 1 })}>
            <option value="">全部科目</option>
            {data.accounts.map(a => (
              <option key={a.account_id} value={a.account_id}>{a.account_code} {a.account_name}</option>
            ))}
          </select>
        </label>
      )}
      {[...warnings].map(message => (
        <p role="alert" key={message} className="rounded-md border border-amber-300 bg-amber-50 p-3 text-sm text-amber-900">
          {message}
        </p>
      ))}
      {ledger && book.isFetching && <p role="status">正在加载辅助账…</p>}
      {ledger && book.isError && <ErrorCard message="辅助账加载失败" onRetry={() => book.refetch()} />}
      {data && (accounts.length ? (
        <div className={box}>
          <table className={table}>
            <caption className={caption}>科目余额（元）</caption>
            <thead>
              <tr><th className="text-left">科目</th><th>期初余额</th><th>{range ? '区间' : '本期'}借方</th><th>{range ? '区间' : '本期'}贷方</th><th>期末余额</th></tr>
            </thead>
            <tbody>
              {accounts.map(a => (
                <tr key={a.account_id}>
                  <td className="text-left">{a.account_code} {a.account_name}</td>
                  <td>{balance(a.opening_balance)}</td>
                  <td>{yuan(totals.get(a.account_code)?.debit ?? 0n)}</td>
                  <td>{yuan(totals.get(a.account_code)?.credit ?? 0n)}</td>
                  <td>{balance(a.closing_balance)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : <p className="text-sm text-muted-foreground">暂无分配到此档案的期初和已记账分录。</p>)}
      {canShowAging && ages.isFetching && <p role="status">正在加载账龄…</p>}
      {canShowAging && ages.isError && <ErrorCard message="往来账龄加载失败" onRetry={() => ages.refetch()} />}
      {analysis && <Aging data={analysis} scope={selected ? selected.account_code + ' ' + selected.account_name : '全部科目'} />}
      {data && <Entries rows={rows} range={range} fromArchive={fromArchive}
        page={lookup.page ?? 1} setPage={page => onChange({ ...lookup, page })} />}
    </>
  )
}

function Aging({ data, scope }: { data: AgingResponse; scope: string }) {
  const sum = (field: 'debit' | 'credit' | 'movement_amount') =>
    yuan(data.buckets.reduce((total, b) => total + fen(b[field]), 0n))
  return (
    <div className={box}>
      <table className={table}>
        <caption className={caption}>往来账龄（元） · 截至 {data.as_of_date.slice(0, 10)} · {scope}</caption>
        <thead>
          <tr><th className="text-left">账龄</th><th>未清借方</th><th>未清贷方</th><th>未清净额</th><th>分录笔数</th><th>发生净额</th></tr>
        </thead>
        <tbody>
          {data.buckets.map(b => (
            <tr key={b.label}>
              <td className="text-left">{b.label}</td>
              <td>{yuan(fen(b.debit))}</td><td>{yuan(fen(b.credit))}</td>
              <td>{yuan(fen(b.amount))}</td><td>{b.count}</td><td>{yuan(fen(b.movement_amount))}</td>
            </tr>
          ))}
        </tbody>
        <tfoot className="border-t bg-gray-50 font-semibold">
          <tr>
            <th className="text-left">合计</th>
            <td>{sum('debit')}</td><td>{sum('credit')}</td>
            <td>{yuan(fen(data.total_amount))}</td><td>{data.total_count}</td><td>{sum('movement_amount')}</td>
          </tr>
        </tfoot>
      </table>
      <p className="p-3 text-xs leading-relaxed text-muted-foreground">
        {data.basis}启账期初按原始业务日期计龄，不计入分录笔数和发生净额。请分别核对借贷两方，净额为零不代表已结清。
      </p>
    </div>
  )
}

function Entries({ rows, range, page, setPage, fromArchive }: {
  rows: AuxLedgerRow[]
  range: boolean
  page: number
  setPage: (page: number) => void
  fromArchive: boolean
}) {
  const scope = range ? '区间' : '本期'
  const pages = Math.ceil(rows.length / DEFAULT_PAGE_SIZE)
  const current = Math.min(page, pages)
  const start = (current - 1) * DEFAULT_PAGE_SIZE
  if (!rows.length) return <p className="text-sm text-muted-foreground">{scope}无已记账分录。</p>
  return (
    <div className={box}>
      <table className={table}>
        <caption className={caption}>{scope}已记账分录（元）</caption>
        <thead>
          <tr><th className="text-left">日期</th><th className="text-left">凭证号</th><th className="text-left">科目</th>
            <th className="text-left">摘要</th><th>借方</th><th>贷方</th><th>科目余额</th></tr>
        </thead>
        <tbody>
          {rows.slice(start, start + DEFAULT_PAGE_SIZE).map((r, index) => (
            <tr key={start + index}>
              <td className="text-left">{r.date.slice(0, 10)}</td>
              <td className="text-left">
                {r.voucher_id ? <Link to="/vouchers/$voucherId" params={{ voucherId: r.voucher_id }}
                  state={{ fromAuxiliary: true }}
                  target={fromArchive ? '_blank' : undefined} rel={fromArchive ? 'noopener noreferrer' : undefined}
                  title={fromArchive ? '在新标签页查看凭证' : '查看凭证'}
                  className="text-accent underline-offset-2 hover:underline">{r.voucher_no}</Link> : r.voucher_no}
              </td>
              <td className="text-left">{r.account_code} {r.account_name}</td>
              <td className="min-w-32 whitespace-normal break-all text-left">{r.summary}</td>
              <td>{yuan(fen(r.debit))}</td><td>{yuan(fen(r.credit))}</td><td>{balance(r.account_balance)}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {pages > 1 && (
        <nav aria-label={scope + '分录分页'} className="flex items-center justify-end gap-3 border-t px-3 py-2 text-sm">
          <button disabled={current === 1} onClick={() => setPage(current - 1)} className="disabled:opacity-50">上一页</button>
          <span aria-live="polite">共 {rows.length} 条 · {current} / {pages}</span>
          <button disabled={current === pages} onClick={() => setPage(current + 1)} className="disabled:opacity-50">下一页</button>
        </nav>
      )}
    </div>
  )
}
