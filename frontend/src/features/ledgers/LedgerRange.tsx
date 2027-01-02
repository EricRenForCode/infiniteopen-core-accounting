import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { ArrowLeft, ChevronDown, ChevronRight } from 'lucide-react'
import { Link } from '@tanstack/react-router'
import { AccountPicker, type SelectedAccount } from '@/components/AccountPicker'
import { PeriodYearOptions } from '@/components/layout/PeriodYearOptions'
import api from '@/lib/api'
import { fen, yuan } from '@/lib/money'
import type { Period } from '@/types/period'
import { periodKey, rangeIssue, totals, type Amounts, type LedgerRangeData, type Month, type RangeAccount } from './rangeTotals'

const titles = { balance: '科目余额表', general: '总账', detail: '明细账', journal: '序时账' }
type Mode = keyof typeof titles
type Props = {
  periods: Period[]
  initial: Period
  onMonth: (id: string) => void
  onBack: () => void
} & ({ mode: 'balance' | 'journal' } | {
  mode: 'general' | 'detail'
  account: Pick<SelectedAccount, 'id'> | null
  setAccount: (account: SelectedAccount) => void
})

const control = 'rounded-md border bg-white px-3 py-2 text-sm disabled:opacity-50'
const table = 'w-full text-right whitespace-nowrap text-sm tabular-nums [&_th]:px-4 [&_th]:py-3 [&_td]:px-4 [&_td]:py-2.5 [&_thead]:bg-slate-50 [&_tr]:border-b [&_tbody_tr]:hover:bg-slate-50'
const card = 'overflow-x-auto rounded-lg border bg-card'
const perPage = 50

function balance(value: string) {
  const n = fen(value)
  return n === 0n ? '平 0.00' : n > 0n ? '借 ' + yuan(n) : '贷 ' + yuan(-n)
}

function Money({ value }: { value: string }) {
  const amount = fen(value)
  return <td className={amount < 0n ? 'text-red-700' : ''}>{yuan(amount)}</td>
}

function Headers({ scoped }: { scoped: boolean }) {
  return <>
    {scoped && <th>期初余额</th>}
    <th>借方发生额</th><th>贷方发生额</th>
    <th>{scoped ? '期末余额' : '借贷差额'}</th>
  </>
}

function Values({ row, scoped }: { row: Amounts; scoped: boolean }) {
  return <>
    {scoped && <td>{balance(row.opening)}</td>}
    <Money value={row.debit} /><Money value={row.credit} />
    {scoped ? <td>{balance(row.closing)}</td> :
      <td className={fen(row.debit) === fen(row.credit) ? 'text-emerald-700' : 'text-red-700'}>
        {yuan(fen(row.debit) - fen(row.credit))}
      </td>}
  </>
}

function YearRows({ months, scoped, onMonth, startOpen }: {
  months: Month[]; scoped: boolean; onMonth: Props['onMonth']; startOpen: boolean
}) {
  const [open, setOpen] = useState(startOpen)
  const Icon = open ? ChevronDown : ChevronRight
  return <tbody>
    <tr className="font-semibold">
      <td className="text-left">
        <button onClick={() => setOpen(!open)} aria-expanded={open} className="inline-flex items-center gap-1.5">
          <Icon size={16} />{months[0].year} 年 <span className="text-xs font-normal text-muted-foreground">{months.length} 个月</span>
        </button>
      </td>
      <Values row={totals(months)} scoped={scoped} />
    </tr>
    {open && months.map(m => (
      <tr key={m.period_id}>
        <td className="text-left">
          <button className="ml-6 text-accent hover:underline" onClick={() => onMonth(m.period_id)}
            aria-label={'查看 ' + periodKey(m) + ' 单月账簿'}>{m.month} 月</button>
          <span className="ml-3 text-xs text-muted-foreground">{m.status === 'closed' ? '已结账' : '未结账'}</span>
        </td>
        <Values row={m} scoped={scoped} />
      </tr>
    ))}
  </tbody>
}

function Activity({ months, scoped, onMonth }: { months: Month[]; scoped: boolean; onMonth: Props['onMonth'] }) {
  const years = new Map<number, Month[]>()
  for (const m of months) {
    if (!years.has(m.year)) years.set(m.year, [])
    years.get(m.year)!.push(m)
  }
  return <div className={card}>
    <table className={table} aria-label="年度及月度发生额">
      <thead><tr><th className="text-left">会计期间</th><Headers scoped={scoped} /></tr></thead>
      {Array.from(years, ([year, rows]) =>
        <YearRows key={year} months={rows} scoped={scoped} onMonth={onMonth} startOpen={years.size <= 2} />)}
      <tfoot><tr className="bg-accent/5 font-semibold"><td className="text-left">区间合计</td>
        <Values row={totals(months)} scoped={scoped} />
      </tr></tfoot>
    </table>
  </div>
}

function AccountRows({ accounts }: { accounts: RangeAccount[] }) {
  const [search, setSearch] = useState('')
  const [onlyActive, setOnlyActive] = useState(true)
  const [level, setLevel] = useState(4)
  const visible = accounts.filter(a =>
    a.level <= level && (a.code + ' ' + a.name).toLowerCase().includes(search.trim().toLowerCase()) &&
    (!onlyActive || [a.opening, a.debit, a.credit, a.closing].some(v => fen(v) !== 0n)))
  return <section className="space-y-3">
    <div className="flex flex-wrap items-center gap-3 text-sm">
      <h3 className="mr-auto text-base font-semibold">区间科目余额 · {visible.length} 个科目</h3>
      <input type="search" className={control} aria-label="查询科目" placeholder="科目编码或名称" value={search}
        onChange={e => setSearch(e.target.value)} />
      <select className={control} aria-label="显示科目级次" value={level} onChange={e => setLevel(Number(e.target.value))}>
        {[1, 2, 3, 4].map(n => <option key={n} value={n}>{n === 4 ? '全部级次' : '至 ' + n + ' 级'}</option>)}
      </select>
      <label className="flex items-center gap-1.5">
        <input type="checkbox" checked={onlyActive} onChange={e => setOnlyActive(e.target.checked)} />隐藏全零行
      </label>
    </div>
    <div className={card + ' max-h-[65vh]'}>
      <table className={table} aria-label="区间科目余额">
        <thead className="sticky top-0"><tr><th className="text-left">编码</th><th className="text-left">科目名称</th><Headers scoped /></tr></thead>
        <tbody>{visible.map(row => <tr key={row.id} className={row.level === 1 ? 'bg-slate-50 font-medium' : ''}>
          <td className="text-left">{row.code}</td>
          <td className="text-left"><span style={{ paddingLeft: (row.level - 1) * 16 }}>{row.name}</span></td>
          <Values scoped row={row} />
        </tr>)}</tbody>
      </table>
      {!visible.length && <p className="p-6 text-center text-muted-foreground">没有符合筛选条件的科目</p>}
    </div>
  </section>
}

function Entries({ data, page, setPage }: { data: LedgerRangeData; page: number; setPage: (n: number) => void }) {
  const pages = Math.max(1, Math.ceil(data.total / perPage))
  return <section className="space-y-3">
    <div className="flex flex-wrap items-center gap-3 text-sm">
      <h3 className="mr-auto text-base font-semibold">已记账分录 · {data.total} 条</h3>
      <button className={control} onClick={() => setPage(page - 1)} disabled={page <= 1}>上一页</button>
      <span>{page} / {pages}</span>
      <button className={control} onClick={() => setPage(page + 1)} disabled={page >= pages}>下一页</button>
    </div>
    <div className={card}>
      <table className={table} aria-label="区间分录">
        <thead><tr><th className="text-left">日期</th><th className="text-left">凭证号</th><th className="text-left">科目</th>
          <th className="text-left">摘要</th><th>借方</th><th>贷方</th></tr></thead>
        <tbody>{data.entries.map(e => <tr key={e.voucher_id + '-' + e.row_number}>
          <td>{e.date}</td>
          <td className="text-left"><Link className="text-accent hover:underline" to="/vouchers/$voucherId"
            params={{ voucherId: e.voucher_id }} target="_blank" rel="noopener noreferrer"
            title="在新标签页查看凭证">{e.voucher_no}</Link></td>
          <td className="text-left">{e.code} {e.name}</td><td className="min-w-44 whitespace-normal break-words text-left">{e.summary}</td>
          <Money value={e.debit} /><Money value={e.credit} />
        </tr>)}</tbody>
      </table>
      {!data.entries.length && <p className="p-6 text-center text-muted-foreground">本页无已记账分录</p>}
    </div>
  </section>
}

function RangeResults({ mode, accountId, from, to, onMonth }: {
  mode: Mode; accountId?: string; from: Period; to: Period; onMonth: Props['onMonth']
}) {
  const [page, setPage] = useState(1)
  const params = { mode, account_id: accountId, from_period_id: from.id, to_period_id: to.id, page, page_size: perPage }
  const { data, isError, refetch } = useQuery({
    queryKey: ['ledger-range', params],
    queryFn: async ({ signal }) => (await api.get<LedgerRangeData>('/reports/ledger-range', { params, signal })).data,
    retry: false,
    staleTime: 0,
  })
  if (isError) return <p role="alert">跨期查询失败，请核对账簿权限和所选期间。
    <button onClick={() => refetch()} className="ml-2 text-accent underline">重试</button></p>
  if (!data) return <p role="status" className="p-8 text-center">正在核对跨期数据…</p>
  if (!data.months.length) return <p role="status">所选期间暂无数据</p>
  return <>
    {data.warning && <p role="status" className="rounded-md border border-amber-200 bg-amber-50 p-3 text-sm text-amber-900">{data.warning}</p>}
    <Activity months={data.months} scoped={!!accountId} onMonth={onMonth} />
    {mode === 'balance' && <AccountRows accounts={data.accounts} />}
    {(mode === 'detail' || mode === 'journal') && <Entries data={data} page={page} setPage={setPage} />}
  </>
}

export default function LedgerRange(props: Props) {
  const { mode, periods, initial, onBack, onMonth } = props
  const [year, setYear] = useState<number | null>(initial.year)
  const [custom, setCustom] = useState({ from: periodKey(initial), to: periodKey(initial) })
  const calendar = [...periods].sort((a, b) => a.year - b.year || a.month - b.month)
  const annual = calendar.filter(p => p.year === year)
  const chosen = year !== null && annual.length ? {
    from: periodKey(annual[0]), to: periodKey(annual[annual.length - 1]),
  } : custom
  const start = calendar.find(p => periodKey(p) === chosen.from)
  const end = calendar.find(p => periodKey(p) === chosen.to)
  const error = year !== null && !annual.length ? '本年度没有会计期间' : rangeIssue(periods, chosen.from, chosen.to)
  const scoped = 'account' in props
  const accountId = scoped ? props.account?.id : undefined
  const switchChoice = (value: string) => {
    if (!value) setCustom(chosen)
    setYear(value ? Number(value) : null)
  }
  return <div className="mx-auto max-w-7xl space-y-5 p-4 sm:p-6">
    <div className="flex flex-wrap items-start justify-between gap-3">
      <div>
        <h2 className="text-2xl font-bold">{titles[mode]} · 跨期查询</h2>
        <p className="mt-1 text-sm text-muted-foreground">仅统计已记账数据，含冲销。点击月份可查看单月账簿，工作期间保持不变。</p>
      </div>
      <button className={control + ' inline-flex items-center gap-2'} onClick={onBack}><ArrowLeft size={15} />返回单月</button>
    </div>
    <div className="flex flex-wrap items-end gap-3 rounded-lg border bg-card p-4">
      {scoped && <div className="w-60 max-w-full"><AccountPicker includeDisabled value={accountId}
        onChange={props.setAccount} placeholder="选择查询科目" /></div>}
      <label className="grid gap-1 text-xs">查账范围
        <select value={year ?? ''} className={control} onChange={e => switchChoice(e.target.value)}>
          <option value="">自定义起止月份</option>
          <PeriodYearOptions periods={periods} />
        </select>
      </label>
      {year === null ? (['from', 'to'] as const).map(k => (
        <label key={k} className="grid gap-1 text-xs">{k === 'from' ? '起始月份' : '截止月份'}
          <input type="month" className={control} value={custom[k]} min={calendar[0] && periodKey(calendar[0])}
            max={calendar.length ? periodKey(calendar[calendar.length - 1]) : undefined}
            onChange={e => setCustom({ ...custom, [k]: e.target.value })} />
        </label>
      )) : !error && <p className="pb-2 text-sm text-muted-foreground">
        {chosen.from} 至 {chosen.to} · {annual.length} 个月{annual.length !== 12 && '（仅列已建期间，未覆盖全年）'}
      </p>}
    </div>
    {error ? <p role="alert" className="text-sm text-amber-800">{error}</p> :
      scoped && !accountId ? <p className="py-10 text-center text-muted-foreground">请选择查询科目</p> :
      start && end && <RangeResults key={[start.id, end.id, accountId].join(':')} mode={mode}
        accountId={accountId} from={start} to={end} onMonth={onMonth} />}
  </div>
}
