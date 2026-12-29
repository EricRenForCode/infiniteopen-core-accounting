import { useEffect, useRef } from 'react'
import { Link, useLocation } from '@tanstack/react-router'
import { AlertTriangle, ArrowLeft, CheckCircle, RefreshCw, XCircle } from 'lucide-react'
import { formatAmount } from '@/lib/utils'
import { useUserStore } from '@/stores/userStore'
import { useCurrentPeriod } from '@/hooks/useCurrentPeriod'
import type { Period, PeriodCheck, PeriodCheckResponse } from '@/types/period'
import type { usePeriodCheck } from './usePeriodCheck'

const pages = {
  carry: '/period/carry-forward',
  close: '/period/close',
  ai: '/ai/period-check',
} as const

type Source = keyof typeof pages

declare module '@tanstack/react-router' {
  interface HistoryState {
    periodReview?: { source: Source; periodId: string; destination: string }
  }
}

const actions = {
  1: ['/vouchers', '查看凭证'],
  2: ['/vouchers', '查看凭证'],
  3: ['/assets/list', '查看资产卡片'],
  4: ['/ledgers/trial-balance', '查看科目余额'],
  5: ['/ledgers/trial-balance', '查看科目余额'],
  6: ['/cashier/reconcile', '银行对账'],
  7: ['/period/carry-forward', '查看结转方式'],
  8: ['/vouchers', '核对计提凭证'],
  9: ['/vouchers', '核对暂估凭证'],
  10: ['/admin/periods', '管理期间'],
} as const

const groups = [
  { status: 'fail', label: '阻止结账', icon: XCircle, color: 'text-red-700' },
  { status: 'warn', label: '需人工核对', icon: AlertTriangle, color: 'text-amber-800' },
  { status: 'pass', label: '已通过', icon: CheckCircle, color: 'text-green-700' },
] as const

export function PeriodReviewReturn() {
  const { pathname, state } = useLocation()
  const review = state.periodReview
  if (!review || !Object.hasOwn(pages, review.source)
    || pathname !== review.destination || !Object.values(actions).some(([path]) => path === pathname)) return null
  return <ReviewReturnLink source={review.source} periodId={review.periodId} />
}

function ReviewReturnLink({ source, periodId }: { source: Source; periodId: string }) {
  const { currentPeriod: period } = useCurrentPeriod()
  if (!period || period.id !== periodId) return null
  return (
    <Link to={pages[source]} className="mx-6 mt-4 inline-flex items-center gap-2 text-sm text-primary hover:underline">
      <ArrowLeft size={16} />返回 {period.year}年{period.month}月期末检查并复核
    </Link>
  )
}

function CheckRow({ check, source, periodId }: { check: PeriodCheck; source?: Source; periodId: string }) {
  const permissions = useUserStore((s) => s.permissions)
  const action = actions[check.id as keyof typeof actions]
  const restricted = (check.id === 3 && !permissions.has('assets:manage'))
    || ((check.id === 4 || check.id === 5) && !permissions.has('ledger:read'))
    || (check.id === 6 && !permissions.has('cashier:use'))
  const itemCount = check.items?.length ?? 0
  const text = <><strong className="font-medium">{check.name}</strong> {check.detail}</>
  return (
    <li className="flex flex-wrap gap-x-4 gap-y-1 py-2 text-sm">
      <div className="min-w-0 flex-1 basis-64 break-words">
        {itemCount > 0 && !restricted ? (
          <details>
            <summary className="cursor-pointer">
              {text} <span className="text-primary">查看明细（{itemCount}）</span>
            </summary>
            <ul className="mt-2 max-h-48 overflow-auto rounded bg-muted px-3 py-1 tabular-nums">
              {check.items?.map((item, i) => <li key={i} className="py-1">{item}</li>)}
            </ul>
          </details>
        ) : text}
      </div>
      {source && action && (restricted ? (
        check.status !== 'pass' && <span className="text-muted-foreground">请有权限的同事核对</span>
      ) : check.id === 7 && source === 'carry' ? (
        <a href="#templates" className="text-primary hover:underline">查看结转方式</a>
      ) : (
        <Link to={action[0]}
          state={{ periodReview: { source, periodId, destination: action[0] } }}
          className="text-primary hover:underline">
          {action[1]}
        </Link>
      ))}
    </li>
  )
}

export function PeriodChecklist({ result, source }: { result: PeriodCheckResponse; source?: Source }) {
  const { fail, warn } = result.summary
  const blocked = fail > 0 || !result.can_close
  return (
    <>
      <p role="status" className={`rounded-md px-3 py-2 font-medium ${blocked
        ? 'bg-red-50 text-red-700' : warn ? 'bg-amber-50 text-amber-800' : 'bg-green-50 text-green-700'}`}>
        {blocked
          ? fail ? `有 ${fail} 项阻止结账，请先处理后重新检查` : '本期暂不可结账，请核对期间状态'
          : warn ? `无阻断项，另有 ${warn} 项待核对` : '所有检查通过'}
      </p>
      {groups.map(({ status, label, icon: Icon, color }) => {
        const rows = result.checks.filter((c) => c.status === status)
        const title = <span className={`inline-flex items-center gap-2 font-semibold ${color}`}>
          <Icon size={16} />{label}（{rows.length}）
        </span>
        const list = <ul className="divide-y">{rows.map((check) => (
          <CheckRow key={check.id} check={check} source={source} periodId={result.period_id} />
        ))}</ul>
        if (status === 'pass') return (
          <details key={status}><summary className="cursor-pointer">{title}</summary>{list}</details>
        )
        return <section key={status}><h4>{title}</h4>{list}</section>
      })}
    </>
  )
}

export function PeriodReview({ review, source }: { review: ReturnType<typeof usePeriodCheck>; source?: Source }) {
  const { checking, result, balance, recheck } = review
  return (
    <div className="space-y-3 rounded-lg border p-4 text-sm">
      <div className="flex items-center justify-between">
        <h3 className="font-semibold">期末检查</h3>
        <button type="button" onClick={() => void recheck()} disabled={checking}
          className="inline-flex items-center gap-1 text-primary hover:underline disabled:opacity-50">
          <RefreshCw size={14} className={checking ? 'animate-spin' : ''} />重新检查
        </button>
      </div>
      {checking ? <p role="status">正在检查本期数据，请稍候…</p>
        : !result ? <p role="alert" className="text-red-700">期末检查未完成，请重新检查。</p>
        : <>
          {balance && (
            <div className="rounded-md bg-muted p-3">
              <h4 className="mb-1 font-medium">试算平衡</h4>
              <div className="flex flex-wrap gap-x-4 gap-y-1 tabular-nums">
                <span>借方合计 {formatAmount(balance.total_debit)}</span>
                <span>贷方合计 {formatAmount(balance.total_credit)}</span>
                <span>差额 {formatAmount(balance.difference)}</span>
              </div>
            </div>
          )}
          {balance && !balance.is_balanced && result.summary.fail === 0
            ? <p role="alert" className="text-red-700">{balance.issue || '试算不平衡'}，请核实后重新检查。</p>
            : <PeriodChecklist result={result} source={source} />}
        </>}
    </div>
  )
}

export function PeriodConfirmation({ period, result, templates, onCancel, onConfirm }: {
  period: Period
  result: PeriodCheckResponse
  templates?: string[]
  onCancel: () => void
  onConfirm: () => void
}) {
  const ref = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    const dialog = ref.current!
    dialog.showModal()
    return () => dialog.close()
  }, [])
  const action = templates ? '结转' : '结账'
  const warnings = result.checks.filter((c) => c.status === 'warn')
  return (
    <dialog ref={ref} onCancel={onCancel} aria-labelledby="period-confirm-title"
      className="m-auto w-full max-w-lg space-y-4 rounded-lg p-6 text-sm shadow-xl backdrop:bg-black/50">
      <h3 id="period-confirm-title" className="text-lg font-semibold">
        确认{period.year}年{period.month}月{action}
      </h3>
      <p>{templates ? `将按所选模板生成并记账结转凭证（${templates.join('、')}）。`
        : '结账后本期将停止记账，并初始化下期余额。'}</p>
      {warnings.length > 0 && (
        <div className="rounded-md bg-amber-50 p-3 text-amber-900">
          <h4 className="font-semibold">仍有 {warnings.length} 项需人工核对</h4>
          <ul className="mt-2 list-disc space-y-1 pl-4">
            {warnings.map((c) => <li key={c.id}>{c.name} {c.detail}</li>)}
          </ul>
        </div>
      )}
      <div className="flex justify-end gap-3">
        <button type="button" onClick={onCancel} className="rounded-md border px-4 py-2">返回核对</button>
        <button type="button" onClick={onConfirm} className="rounded-md bg-primary px-4 py-2 text-primary-foreground">
          {warnings.length > 0 && '已核对，'}确认{action}
        </button>
      </div>
    </dialog>
  )
}
