import { useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { CheckCircle, History, Link2, Unlink } from 'lucide-react'
import api from '@/lib/api'
import { fen } from '@/lib/money'
import { formatPeriod } from '@/lib/utils'
import { useCurrentPeriod } from '@/hooks/useCurrentPeriod'
import JournalFilters from './JournalFilters'
import { journalError } from './journal'
import BankMatchDialog, { type Selection } from './BankMatchDialog'
import { amount, movement, paymentKey, sourceName, voucherName } from './reconciliation'
import type { BankItem, Change, MatchEvent, ReconData, VoucherItem } from './reconciliation'

function Balances({ data }: { data: ReconData }) {
  const gap = fen(data.opening_difference) !== 0n || fen(data.closing_difference) !== 0n
  const unmatched = data.bank_only.length + data.voucher_only.length
  return (
    <section className="rounded-lg border bg-card p-4 text-sm">
      <h3 className="font-semibold">余额核对</h3>
      <div className="my-2 overflow-x-auto">
        <table className="w-full text-right tabular-nums max-lg:block">
          <thead className="max-lg:sr-only"><tr className="text-muted-foreground">
            <th className="text-left">项目</th>
            <th className="py-2 pl-4">银行日记账</th>
            <th className="py-2 pl-4">企业总账</th>
            <th className="py-2 pl-4">差额（企业减银行）</th>
          </tr></thead>
          <tbody className="max-lg:block">
            {[
              ['期初余额', data.bank_opening, data.voucher_opening, data.opening_difference],
              ['本期发生净额', data.bank_balance, data.voucher_balance, data.reconciled_balance],
              ['期末余额', data.bank_closing, data.voucher_closing, data.closing_difference],
            ].map(([label, bank, book, difference]) => (
              <tr key={label} className="border-t max-lg:grid max-lg:gap-1 max-lg:py-2">
                <th scope="row" className="text-left font-medium lg:py-2">{label}</th>
                {[
                  ['银行日记账', bank], ['企业总账', book], ['企业减银行', difference],
                ].map(([name, value], i) => (
                  <td key={name} className="max-lg:flex max-lg:flex-wrap max-lg:justify-between max-lg:gap-x-2 lg:pl-4">
                    <span aria-hidden className="text-muted-foreground lg:hidden">{name}</span>
                    <span className={'ml-auto whitespace-nowrap ' + (i === 2 && fen(value) ? 'font-semibold text-red-700' : '')}>
                      {amount(value)}
                    </span>
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="text-muted-foreground">银行余额按日记账推算。首笔未指定实际期初时沿用启账期初，仍需核对银行对账单。</p>
      {gap && <p role="alert" className="mt-2 text-amber-800">余额存在差额，请核对期初未达账项与本期收付。</p>}
      {!gap && unmatched > 0 && <p className="mt-2 text-amber-800">余额相符，仍有流水或分录未匹配，请逐项核对。</p>}
    </section>
  )
}

function Flag({ row }: { row: BankItem | VoucherItem }) {
  if (row.reserved_voucher_id) return <span className="text-xs font-medium text-amber-800">历史导入已指定凭证，请核对分录行</span>
  if (row.auto_blocked) return <span className="text-xs font-medium text-amber-800">已解除 · 需手动匹配</span>
  if (row.ambiguous) return <span className="text-xs font-medium text-amber-800">同额交易有多种匹配可能</span>
  return null
}

function Pending({ data, editable, select }: {
  data: ReconData; editable: boolean; select: (s: Selection) => void
}) {
  const options = new Map<string, VoucherItem[]>()
  for (const item of data.voucher_only) {
    const key = paymentKey(item)
    const list = options.get(key)
    if (list) list.push(item)
    else options.set(key, [item])
  }
  return (
    <div className="grid min-w-0 gap-4 lg:grid-cols-2">
      <section className="min-w-0 overflow-hidden rounded-lg border bg-card">
        <h3 className="bg-amber-50 px-4 py-3 font-medium text-amber-900">待核对银行流水 ({data.bank_only.length} 笔)</h3>
        <ul className="max-h-[28rem] divide-y overflow-auto text-sm [overflow-wrap:anywhere]">
          {data.bank_only.map(row => {
            const entries = options.get(paymentKey(row)) ?? []
            return (
              <li key={row.id} className="space-y-1 px-4 py-3">
                <div className="flex flex-wrap justify-between gap-1">
                  <span>{row.date}</span><strong className="tabular-nums">{movement(row)}</strong>
                </div>
                <div>{row.summary}{row.counterparty && ' · ' + row.counterparty}</div>
                {row.serial_no && <div className="text-xs text-muted-foreground">流水号 {row.serial_no}</div>}
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <Flag row={row} />
                  {!entries.length && <span className="text-xs text-muted-foreground">未找到同方向、同金额的待核对分录</span>}
                  {editable && entries.length > 0 && (
                    <button className="ml-auto inline-flex items-center gap-1 rounded-md border px-3 py-1.5 text-accent hover:bg-blue-50"
                      onClick={() => select({ action: 'match', row, entries })}>
                      <Link2 size={14} />手动匹配 ({entries.length})
                    </button>
                  )}
                </div>
              </li>
            )
          })}
        </ul>
        {!data.bank_only.length && <p className="p-4 text-sm text-muted-foreground">无待核对流水</p>}
      </section>
      <section className="min-w-0 overflow-hidden rounded-lg border bg-card">
        <h3 className="bg-blue-50 px-4 py-3 font-medium text-blue-900">待核对凭证分录 ({data.voucher_only.length} 笔)</h3>
        <ul className="max-h-[28rem] divide-y overflow-auto text-sm [overflow-wrap:anywhere]">
          {data.voucher_only.map(row => (
            <li key={row.id} className="space-y-1 px-4 py-3">
              <div className="flex flex-wrap justify-between gap-1">
                <span>{row.date}</span><strong className="tabular-nums">{movement(row)}</strong>
              </div>
              <div>{voucherName(row)}</div>
              <div className="text-muted-foreground">{row.summary}</div>
              <Flag row={row} />
            </li>
          ))}
        </ul>
        {!data.voucher_only.length && <p className="p-4 text-sm text-muted-foreground">无待核对分录</p>}
      </section>
    </div>
  )
}

function actionLabel(item: MatchEvent) {
  if (item.action === 'match') return sourceName[item.source]
  if (item.release_reason === 'refresh') return '重新对账时自动解除'
  return '解除匹配（' + sourceName[item.source] + '）'
}

function MatchHistory({ items }: { items: MatchEvent[] }) {
  return (
    <details className="rounded-lg border bg-card">
      <summary className="cursor-pointer px-4 py-3 font-medium">
        <History size={16} className="mx-2 inline" />操作记录 ({items.length} 条)
      </summary>
      <ol className="max-h-96 divide-y overflow-auto text-sm [overflow-wrap:anywhere]">
        {items.map((item, i) => (
          <li key={i} className="grid gap-1 px-4 py-3 md:grid-cols-[13rem_1fr]">
            <div>
              <div className="text-muted-foreground">{new Date(item.created_at).toLocaleString('zh-CN', { hour12: false })}</div>
              {item.operator} · {actionLabel(item)}
            </div>
            <div>
              <div>{item.date} · {movement(item)} · {item.description}</div>
              <div className="text-muted-foreground">{voucherName(item)}</div>
            </div>
          </li>
        ))}
      </ol>
      {!items.length && <p className="px-4 pb-4 text-sm text-muted-foreground">暂无操作记录</p>}
    </details>
  )
}

export default function BankReconcile() {
  const [accountId, setAccountId] = useState('')
  const period = useCurrentPeriod()
  // Mount a fresh result view for account, period and lock status changes.
  // This also clears stale matches when the global header changes the month.
  return (
    <ReconcileScope key={accountId + ':' + period.periodId + ':' + period.currentPeriod?.status}
      accountId={accountId} onAccount={setAccountId} period={period} />
  )
}

function ReconcileScope({ accountId, onAccount, period }: {
  accountId: string; onAccount: (id: string) => void; period: ReturnType<typeof useCurrentPeriod>
}) {
  const { currentPeriod, periodId, selectPeriod } = period
  const [selection, setSelection] = useState<Selection>()
  const queryClient = useQueryClient()
  const recon = useMutation({
    mutationFn: async ({ account_id, period_id, change }: { account_id: string; period_id: string; change?: Change }) => {
      const path = '/bank-reconcile' + (change ? '/' + change.action : '')
      return (await api.post<ReconData>(path, {
        account_id, period_id, bank_entry_id: change?.bank_entry_id, voucher_entry_id: change?.voucher_entry_id,
      })).data
    },
    onSuccess: () => {
      setSelection(undefined)
      void queryClient.invalidateQueries({ queryKey: ['period-check'] })
      void queryClient.invalidateQueries({ queryKey: ['bank-journals'] })
    },
  })
  const data = recon.data
  const editable = currentPeriod?.status === 'open' && data?.can_edit !== false
  const error = recon.isError ? journalError(recon.error) : undefined
  const dialog = selection && editable
  function run(change?: Change) {
    if (!accountId || !periodId || recon.isPending || (change && !editable)) return
    recon.mutate({ account_id: accountId, period_id: periodId, change })
  }

  return (
    <div className="mx-auto max-w-7xl space-y-4 p-3 sm:p-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h2 className="text-2xl font-bold">银行对账</h2>
        <div className="flex flex-wrap items-center gap-3">
          <JournalFilters reconciliation accountId={accountId} periodId={periodId}
            onAccount={onAccount}
            onPeriod={next => { if (next) selectPeriod(next.id) }} />
          <button onClick={() => run()} disabled={!accountId || !periodId || recon.isPending}
            className="rounded-md bg-accent px-4 py-2 text-sm font-medium text-white disabled:opacity-50">
            {recon.isPending ? '处理中…' : data ? '重新对账' : '开始对账'}
          </button>
        </div>
      </div>
      <p className="text-sm text-muted-foreground">
        {editable
          ? '优先保留手动匹配和导入指定的凭证。同科目、同方向、同金额，日期相差不超过 3 天且双方候选唯一时，自动匹配并保存。'
          : currentPeriod?.status === 'closed' ? '已结账期间仅供查阅。' : '请选择开放期间及启用的银行科目以修改匹配。'}
      </p>
      {error && !dialog && <p role="alert" className="text-sm text-red-700">{error}。请核实后重新对账。</p>}
      {recon.isIdle && (
        <p className="rounded-lg border bg-card px-4 py-12 text-center text-muted-foreground">请选择末级银行账户和会计期间开始对账</p>
      )}
      {data && (
        <>
          {recon.variables?.change && (
            <p role="status" className="text-sm font-medium text-green-800">
              {recon.variables.change.action === 'match' ? '手动匹配已保存。' : '已解除匹配，请在待核对流水中手动选择分录。'}
            </p>
          )}
          <Balances data={data} />
          <Pending data={data} editable={editable} select={setSelection} />
          <section className="overflow-hidden rounded-lg border bg-card">
            <h3 className="flex items-center gap-2 bg-green-50 px-4 py-3 font-medium text-green-800">
              <CheckCircle size={16} />本期已匹配流水 ({data.matched.length} 笔)
            </h3>
            <ul className="max-h-[30rem] divide-y overflow-auto text-sm [overflow-wrap:anywhere]">
              {data.matched.map(pair => (
                <li key={pair.bank_entry_id} className="grid gap-2 px-4 py-3 lg:grid-cols-[1fr_1fr_auto]">
                  <div>
                    <div className="font-medium tabular-nums">{pair.date} · {movement(pair)}</div>
                    <div>{pair.description}{pair.counterparty && ' · ' + pair.counterparty}</div>
                    {pair.serial_no && <div className="text-xs text-muted-foreground">流水号 {pair.serial_no}</div>}
                  </div>
                  <div>
                    <div>{voucherName(pair)}</div>
                    <div className="text-muted-foreground">{pair.voucher_date} · {pair.voucher_summary}</div>
                  </div>
                  <div className="flex items-center gap-3">
                    <span className="text-xs text-muted-foreground">{sourceName[pair.source]}</span>
                    {editable && pair.voucher_entry_id && (
                      <button onClick={() => setSelection({ action: 'unmatch', pair })}
                        className="inline-flex items-center gap-1 rounded-md border px-3 py-1.5 hover:bg-red-50">
                        <Unlink size={14} />解除匹配
                      </button>
                    )}
                  </div>
                </li>
              ))}
            </ul>
            {!data.matched.length && <p className="p-4 text-sm text-muted-foreground">无匹配项</p>}
          </section>
          <MatchHistory items={data.history ?? []} />
        </>
      )}
      {dialog && (
        <BankMatchDialog selection={selection} pending={recon.isPending} period={formatPeriod(currentPeriod.year, currentPeriod.month)}
          error={error} onConfirm={run} onCancel={() => setSelection(undefined)} />
      )}
    </div>
  )
}
