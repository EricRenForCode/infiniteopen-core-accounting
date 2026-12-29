import { Fragment, useMemo, useState } from 'react'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import type { AxiosError } from 'axios'
import type { ApiError } from '@/types/api'
import api from '@/lib/api'
import { AmountInput } from '@/components/AmountInput'
import { Skeleton } from '@/components/Skeleton'
import { ErrorCard } from '@/components/ErrorCard'
import { usePermission } from '@/hooks/usePermission'
import { CheckCircle, AlertTriangle, Save, Lock } from 'lucide-react'
import { useCurrentPeriod } from '@/hooks/useCurrentPeriod'
import type { Period } from '@/types/period'
import { ConfirmDialog } from '@/components/ConfirmDialog'
import { fen, yuan } from '@/lib/money'
import { OpeningDetails } from './OpeningDetails'
import { detailIssue, type OpeningDetail, type OpeningDimensions } from './openingValidation'

interface OpeningBalanceRow extends OpeningDimensions {
  account_id: string
  code: string
  name: string
  dc_type: string
  is_leaf: boolean
  opening_debit: string
  opening_credit: string
}

interface OpeningBalancesResponse {
  period: Period
  opening_version?: string
  editable: boolean
  readonly_reason?: string | null
  rows: OpeningBalanceRow[]
  total_debit: string
  total_credit: string
  is_balanced: boolean
}

// Local edit state: account_id -> { debit, credit } as decimal yuan strings
type EditState = Record<string, { debit: string; credit: string; details: OpeningDetail[] }>

export default function OpeningBalances() {
  const queryClient = useQueryClient()
  const { can } = usePermission()
  const canManage = can('account:manage')

  const { periodId, periods, selectPeriod } = useCurrentPeriod()
  const [editingPeriod, setEditingPeriod] = useState('')
  const [baseline, setBaseline] = useState<OpeningBalancesResponse>()
  const [changes, setChanges] = useState<EditState>({})
  const [saveError, setSaveError] = useState('')
  const [expanded, setExpanded] = useState('')
  const [confirmClear, setConfirmClear] = useState(false)
  const [saved, setSaved] = useState(false)

  // Load opening balances for the selected period
  const { data: latest, isLoading, isError } = useQuery<OpeningBalancesResponse>({
    queryKey: ['opening-balances', periodId],
    queryFn: async () =>
      (await api.get(`/periods/${periodId}/opening-balances`)).data,
    enabled: !!periodId,
  })
  // Keep edits on the snapshot the user saw, even if a focus refetch arrives.
  const data = baseline?.period.id === periodId ? baseline : latest
  const outdated = !!data && !!latest && data.opening_version !== latest.opening_version

  // A save always sends the full set of nonzero rows. Merge edits into
  // the loaded values before rendering so a new period never submits stale rows.
  const edits = useMemo(() => {
    const rows: EditState = {}
    for (const row of data?.rows ?? []) {
      if (!row.is_leaf) continue
      const change = data?.editable && editingPeriod === periodId ? changes[row.account_id] : undefined
      rows[row.account_id] = change ?? {
        debit: fen(row.opening_debit) ? row.opening_debit : '',
        credit: fen(row.opening_credit) ? row.opening_credit : '',
        details: (row.details ?? []).map(line => ({
          ...line,
          opening_debit: fen(line.opening_debit) ? line.opening_debit : '',
          opening_credit: fen(line.opening_credit) ? line.opening_credit : '',
        })),
      }
    }
    return rows
  }, [changes, data, editingPeriod, periodId])

  const { totalDebit, totalCredit, isBalanced } = useMemo(() => {
    if (data && !data.editable) {
      return {
        totalDebit: fen(data.total_debit),
        totalCredit: fen(data.total_credit),
        isBalanced: data.is_balanced,
      }
    }
    let d = 0n
    let c = 0n
    for (const v of Object.values(edits)) {
      d += fen(v.debit)
      c += fen(v.credit)
    }
    return { totalDebit: d, totalCredit: c, isBalanced: d === c }
  }, [data, edits])

  const start = data ? data.period.year + '-' + String(data.period.month).padStart(2, '0') + '-01' : ''
  const issues = new Map<string, string>()
  const cleared: string[] = []
  for (const r of data?.rows ?? []) {
    const e = edits[r.account_id]
    if (!e || !data?.editable) continue
    const issue = detailIssue(r, e.details, fen(e.debit) - fen(e.credit), start)
    if (issue) issues.set(r.account_id, issue)
    if (r.details?.length && !e.details.length) cleared.push(r.code + ' ' + r.name)
  }

  const change = (id: string, patch: Partial<EditState[string]>) => {
    setBaseline(data)
    setEditingPeriod(periodId)
    setSaved(false)
    setSaveError('')
    setChanges(prev => ({
      ...(editingPeriod === periodId ? prev : {}),
      [id]: { ...edits[id], ...patch },
    }))
  }
  const setSide = (id: string, side: 'debit' | 'credit', value: string) => {
    const other = side === 'debit' ? 'credit' : 'debit'
    change(id, { [side]: value, [other]: value ? '' : edits[id][other] })
  }

  const saveMutation = useMutation({
    mutationFn: async (confirmed: boolean) => {
      const entries = Object.entries(edits)
        .filter(([, v]) => fen(v.debit) || fen(v.credit) || v.details.length)
        .map(([account_id, v]) => ({
          account_id,
          opening_debit: v.debit || '0.00',
          opening_credit: v.credit || '0.00',
          ...(v.details.length ? { details: v.details.map(line => ({
            ...line,
            opening_debit: line.opening_debit || '0.00',
            opening_credit: line.opening_credit || '0.00',
          })) } : {}),
        }))
      const response = await api.put<OpeningBalancesResponse>(`/periods/${periodId}/opening-balances`, {
        entries,
        ...(data?.opening_version ? { opening_version: data.opening_version } : {}),
        ...(confirmed ? { confirm_clear_details: true } : {}),
      })
      return response.data
    },
    onSuccess: (savedView) => {
      setBaseline(undefined)
      setSaved(true)
      setSaveError('')
      setChanges({})
      // A correction can refresh the opening of every pre-opened month.
      queryClient.invalidateQueries({ queryKey: ['opening-balances'], refetchType: 'none' })
      queryClient.setQueryData(['opening-balances', savedView.period.id], savedView)
      for (const key of ['trial-balance', 'quantity-ledger', 'general-ledger', 'detail-ledger', 'auxiliaries', 'aux-ledger', 'aux-aging', 'balance-sheet']) {
        queryClient.invalidateQueries({ queryKey: [key] })
      }
      queryClient.invalidateQueries({ queryKey: ['period-trial-balance'] })
      queryClient.invalidateQueries({ queryKey: ['period-check'] })
    },
    onError: (err: AxiosError<Partial<ApiError> & { detail?: string }>) => {
      const response = err.response?.data
      setSaveError(response?.error?.message || response?.detail || '保存失败')
    },
  })

  const editable = !!data?.editable && canManage && !saveMutation.isPending

  function save(confirmed: boolean) {
    if (!editable || !isBalanced || issues.size || outdated) return
    if (cleared.length && !confirmed) {
      setConfirmClear(true)
      return
    }
    setConfirmClear(false)
    setEditingPeriod(periodId)
    saveMutation.mutate(confirmed)
  }

  return (
    <div className="p-6 max-w-6xl mx-auto">
      <ConfirmDialog open={confirmClear} title="确认清空期初明细？" variant="danger" confirmLabel="清空并保存"
        message={'保存后将清空以下科目已有的全部明细，请核对原账。' + cleared.join('、')}
        onCancel={() => setConfirmClear(false)} onConfirm={() => save(true)} />
      {/* Header */}
      <div className="flex items-center justify-between mb-4">
        <div>
          <h1 className="text-2xl font-bold">期初余额录入</h1>
          <p className="text-sm text-muted-foreground mt-1">
            在首期按元录入末级科目。辅助核算与数量科目请展开明细，与原账逐项核对。保存时留空的金额会清零。
          </p>
        </div>
        <select
          value={periodId}
          disabled={saveMutation.isPending}
          onChange={(e) => {
            selectPeriod(e.target.value)
            setBaseline(undefined)
            setExpanded('')
            setConfirmClear(false)
            setChanges({})
            setSaved(false)
            setSaveError('')
          }}
          className="rounded-md border px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-accent"
        >
          {periods.map((p) => (
            <option key={p.id} value={p.id}>
              {p.year}年{String(p.month).padStart(2, '0')}月
              {p.status === 'closed' ? '（已结账）' : ''}
            </option>
          ))}
        </select>
      </div>

      {/* Not editable notice */}
      {data && !data.editable && (
        <div className="mb-4 flex items-center gap-2 rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-700">
          <Lock size={16} />
          {data.readonly_reason || '该期间的期初余额只读。'}
        </div>
      )}

      {isLoading && (
        <div className="space-y-2">
          <Skeleton className="h-8 w-full" />
          <Skeleton className="h-64 w-full" />
        </div>
      )}

      {isError && (
        <ErrorCard title="加载期初余额失败" message="请检查会计期间设置" />
      )}

      {data && !isLoading && (
        <>
          <div className="rounded-lg border overflow-x-auto">
            <table className="w-full text-sm">
              <thead>
                <tr className="border-b bg-muted/50 text-muted-foreground text-xs">
                  <th className="py-2 pl-4 text-left">科目编码</th>
                  <th className="py-2 text-left">科目名称</th>
                  <th className="py-2 pr-3 text-right w-40">期初借方</th>
                  <th className="py-2 pr-4 text-right w-40">期初贷方</th>
                </tr>
              </thead>
              <tbody>
                {data.rows.map((r) => {
                  const e = edits[r.account_id]
                  const showDetails = e && (e.details.length > 0 || (editable && (r.aux_types?.length || r.is_quantity)))
                  const key = periodId + '/' + r.account_id
                  return (
                    <Fragment key={r.account_id}>
                    <tr
                      className="border-b last:border-0 hover:bg-muted/20"
                    >
                      <td className="py-1.5 pl-4 font-mono text-xs text-muted-foreground">
                        {r.code}
                      </td>
                      <td className="py-1.5">
                        {r.name}
                        {!!showDetails && (
                          <button type="button" aria-expanded={expanded === key} className="ml-3 text-xs text-accent"
                            onClick={() => setExpanded(expanded === key ? '' : key)}>
                            {expanded === key ? '收起明细' : '期初明细'}（{e.details.length}）
                          </button>
                        )}
                        {(issues.get(r.account_id) || (!editable && r.opening_warning)) && (
                          <p className="mt-1 text-xs text-amber-800">{issues.get(r.account_id) || r.opening_warning}</p>
                        )}
                        {!r.is_leaf && (
                          <span className="ml-2 text-xs text-muted-foreground">
                            （汇总科目）
                          </span>
                        )}
                      </td>
                      {r.is_leaf ? (
                        <>
                          <td className="py-1 pr-3">
                            <AmountInput
                              aria-label={`${r.name}期初借方`}
                              value={e.debit}
                              onChange={(v) => setSide(r.account_id, 'debit', v)}
                              disabled={!editable}
                            />
                          </td>
                          <td className="py-1 pr-4">
                            <AmountInput
                              aria-label={`${r.name}期初贷方`}
                              value={e.credit}
                              onChange={(v) =>
                                setSide(r.account_id, 'credit', v)
                              }
                              disabled={!editable}
                            />
                          </td>
                        </>
                      ) : (
                        <td
                          className="py-1.5 pr-4 text-right text-xs text-muted-foreground"
                          colSpan={2}
                        >
                          由下级汇总
                        </td>
                      )}
                    </tr>
                    {!!showDetails && expanded === key && (
                      <tr className="border-b">
                        <td colSpan={4} className="p-3">
                          <OpeningDetails row={r} lines={e.details} editable={editable} start={start}
                            amount={fen(e.debit) - fen(e.credit)}
                            onChange={details => change(r.account_id, { details })}
                            onApply={net => change(r.account_id, {
                              debit: net > 0n ? yuan(net, false) : '',
                              credit: net < 0n ? yuan(-net, false) : '',
                            })} />
                        </td>
                      </tr>
                    )}
                    </Fragment>
                  )
                })}
              </tbody>
            </table>
          </div>

          {/* Totals + balance */}
          <div className="mt-4 flex items-center justify-between">
            <div
              className={`flex items-center gap-1.5 text-sm ${
                isBalanced ? 'text-green-600' : 'text-red-600'
              }`}
            >
              {isBalanced ? (
                <CheckCircle size={16} />
              ) : (
                <AlertTriangle size={16} />
              )}
              {isBalanced
                ? '借贷平衡'
                : `不平衡，差额 ${yuan(totalDebit > totalCredit ? totalDebit - totalCredit : totalCredit - totalDebit)}`}
            </div>
            <div className="flex items-center gap-6 text-sm">
              <span>
                借方合计{' '}
                <span className="font-mono font-medium">{yuan(totalDebit)}</span>
              </span>
              <span>
                贷方合计{' '}
                <span className="font-mono font-medium">{yuan(totalCredit)}</span>
              </span>
            </div>
          </div>

          {outdated && <p role="alert" className="mt-3 text-sm text-red-700">
            期初余额或档案已变更，本次未保存。请记录所改内容，刷新并核对后再录入。
          </p>}
          {!outdated && saveError && editingPeriod === periodId && (
            <div className="mt-3 rounded-md border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-600">
              {saveError}
            </div>
          )}
          {saved && editingPeriod === periodId && (
            <div className="mt-3 rounded-md border border-green-200 bg-green-50 px-3 py-2 text-sm text-green-700">
              期初余额已保存
            </div>
          )}

          {editable && issues.size > 0 && (
            <p role="alert" className="mt-3 text-sm text-amber-800">还有 {issues.size} 个科目的期初明细待核对，请展开对应行处理。</p>
          )}
          {/* Save */}
          <div className="mt-4 flex justify-end">
            <button
              onClick={() => save(false)}
              disabled={!editable || !isBalanced || outdated || issues.size > 0}
              className="inline-flex items-center gap-2 rounded-md bg-accent px-4 py-2 text-sm font-medium text-white hover:bg-accent/90 transition-colors disabled:opacity-50 disabled:cursor-not-allowed"
            >
              <Save size={16} />
              {saveMutation.isPending ? '保存中...' : '保存期初余额'}
            </button>
          </div>
        </>
      )}
    </div>
  )
}
