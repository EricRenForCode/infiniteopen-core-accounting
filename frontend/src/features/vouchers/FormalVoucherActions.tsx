import { useEffect, useRef, useState } from 'react'
import { Link, useNavigate } from '@tanstack/react-router'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useCurrentPeriod } from '@/hooks/useCurrentPeriod'
import { VoucherStatusLabels } from '@/lib/constants'
import { yuan } from '@/lib/money'
import { periodDates } from '@/lib/periodDates'
import { useUserStore } from '@/stores/userStore'
import {
  applyVoucherAction, useVoucherReversals, voucherError, type Voucher, type VoucherAction,
} from './useVouchers'

interface Props {
  voucher: Voucher & { retry_deleted_reversal?: boolean }
  amount: bigint
  ready: boolean
  busy: boolean
}

export function FormalVoucherActions({ voucher, amount, ready, busy }: Props) {
  const { user, can } = useUserStore()
  const { periods, isError: calendarError } = useCurrentPeriod()
  // The detail may have been reached from an all-period search.
  const period = periods.find(p => p.id === voucher.period_id)
  const linked = useVoucherReversals(voucher)
  const client = useQueryClient()
  const navigate = useNavigate()
  const [confirm, setConfirm] = useState<VoucherAction | null>(null)
  const [date, setDate] = useState(voucher.date)
  const dialog = useRef<HTMLDialogElement>(null)
  const sending = useRef(false)

  const change = useMutation({
    mutationFn: (action: VoucherAction) => applyVoucherAction(voucher, action, date),
    retry: false,
    onSuccess: async result => {
      setConfirm(null)
      if (!result) {
        await navigate({ to: '/vouchers', replace: true })
        client.removeQueries({ queryKey: ['voucher', voucher.id] })
      } else {
        await client.cancelQueries({ queryKey: ['voucher', result.id] })
        client.setQueryData(['voucher', result.id], result)
        if (result.id !== voucher.id) {
          await navigate({ to: '/vouchers/$voucherId', params: { voucherId: result.id } })
        }
      }
      // Includes released originals, the other side of a reversal, close checks and ledgers.
      void client.invalidateQueries()
    },
    onError: () => setConfirm(null),
    onSettled: () => { sending.current = false },
  })

  useEffect(() => {
    const node = dialog.current
    if (!confirm || !node) return
    node.showModal()
    return () => node.close()
  }, [confirm])

  const editable = voucher.status === 'draft' || voucher.status === 'rejected'
  // Older versions marked the original reversed when creating a draft. Only
  // the server can verify that all of those drafts were discarded unposted.
  const retry = voucher.status === 'reversed' && voucher.retry_deleted_reversal === true
  const reversible = (voucher.status === 'posted' || retry) && can('voucher:reverse')
    && linked.isSuccess && !linked.data.length
  const action: VoucherAction | null = !user || !period || period.status !== 'open' || calendarError ? null
    : editable && !voucher.posted_at && user.id === voucher.creator_id && can('voucher:delete:draft') ? 'delete'
    : voucher.status === 'audited' && !voucher.posted_at && can('voucher:post') ? 'post'
    : reversible && can('voucher:create') ? 'reverse'
    : null
  const labels = {
    delete: voucher.status === 'rejected' ? '删除退回稿' : '删除草稿',
    post: '记账',
    reverse: '冲销',
  }
  const lastDay = period ? periodDates(period).max : ''
  const invalidDate = confirm === 'reverse' && (!date || date < voucher.date || date > lastDay)
  const disabled = change.isPending || change.isError || busy || !voucher.review_version
    || (action !== 'delete' && !ready) || (action === 'reverse' && linked.isFetching)
  const count = voucher.linked_document_ids?.length ?? 0
  const button = 'rounded-md border px-4 py-2 text-sm font-medium disabled:opacity-50'

  function submit() {
    if (!confirm || confirm !== action || disabled || invalidDate || sending.current) return
    sending.current = true
    change.mutate(confirm)
  }

  function reload() {
    change.reset()
    for (const key of ['voucher', 'vouchers', 'periods', 'original-documents']) {
      void client.invalidateQueries({ queryKey: [key] })
    }
  }

  return (
    <div className="flex flex-wrap items-center gap-3 text-sm">
      {voucher.reversed_voucher_id && (
        <Link to="/vouchers/$voucherId" params={{ voucherId: voucher.reversed_voucher_id }}
          className="text-accent hover:underline">查看原凭证</Link>
      )}
      {linked.data?.map(row => (
        <Link key={row.id} to="/vouchers/$voucherId" params={{ voucherId: row.id }}
          className="text-accent hover:underline">冲销凭证 {row.voucher_no} · {VoucherStatusLabels[row.status]}</Link>
      ))}
      {period?.status === 'closed' && reversible && (
        <p className="text-muted-foreground">原凭证期间已结账，不能直接冲销。</p>
      )}
      {period?.status === 'open' && reversible && !can('voucher:create') && (
        <p className="text-muted-foreground">冲销草稿须由本人送审，请联系管理员开通创建凭证权限。</p>
      )}
      {action === 'reverse' && retry && (
        <p className="text-muted-foreground">旧版冲销草稿已删除，原凭证尚未抵销，可重新发起冲销。</p>
      )}
      {voucher.reversed_voucher_id && (editable || voucher.status === 'submitted' || voucher.status === 'audited') && (
        <p className="text-muted-foreground">冲销凭证审核并记账后才抵销原凭证。</p>
      )}
      {action && (
        <button type="button" disabled={disabled} onClick={() => { setDate(voucher.date); setConfirm(action) }}
          className={button + (action === 'delete' ? ' border-rose-200 text-rose-700 hover:bg-rose-50'
            : action === 'post' ? ' bg-accent text-white hover:bg-accent/90' : ' text-accent hover:bg-accent/5')}>
          {labels[action]}
        </button>
      )}
      {(change.isError || calendarError || linked.isError || (action && !voucher.review_version)) && (
        <p role="alert" className="text-red-700">
          {change.isError ? voucherError(change.error, '未确认操作结果，请重新加载并核对状态。')
            : calendarError ? '期间加载失败。' : linked.isError ? '未能核对冲销记录。' : '缺少凭证版本。'}
          <button type="button" onClick={reload} disabled={busy || linked.isFetching} className="ml-2 underline">重新核对</button>
        </p>
      )}
      {confirm && (
        <dialog ref={dialog} aria-labelledby="voucher-confirm-title"
          onCancel={e => { e.preventDefault(); if (!sending.current) setConfirm(null) }}
          className="m-auto w-[min(27rem,92vw)] space-y-4 rounded-xl border bg-white p-6 text-sm text-foreground shadow-xl backdrop:bg-black/40">
          <h3 id="voucher-confirm-title" className="text-lg font-semibold">{labels[confirm]} · {voucher.voucher_no}</h3>
          <p className="font-mono">{voucher.date} · 借贷各 {yuan(amount)} 元</p>
          {confirm === 'delete' ? (
            <p>删除后将从凭证列表移除，保留操作记录。
              {count > 0 && `关联的 ${count} 张原始凭证将解除关联，回到待校对状态。`}
              {voucher.reversed_voucher_id && '原凭证仍为已记账。'}
            </p>
          ) : confirm === 'post' ? (
            <p>{voucher.reversed_voucher_id ? '记账后将抵销原凭证。' : '记账后将更新账簿和报表。'}已记账的分录不能直接修改。</p>
          ) : (
            <>
              <p>按原分录对调借贷，生成同一期间的全额冲销草稿。原凭证和关联票据保留，冲销凭证送审并记账后才生效。</p>
              <label className="block">冲销日期
                <input type="date" value={date} min={voucher.date} max={lastDay}
                  onChange={e => setDate(e.target.value)} disabled={change.isPending}
                  aria-invalid={invalidDate} className="ml-3 rounded-md border px-3 py-2" />
              </label>
              {invalidDate && <p role="alert" className="text-red-700">请选择 {voucher.date} 至 {lastDay} 之间的日期。</p>}
            </>
          )}
          {confirm !== action && !change.isPending && <p role="alert">状态已变化，请取消后重新核对。</p>}
          <div className="flex justify-end gap-3">
            <button type="button" className={button} disabled={change.isPending} onClick={() => setConfirm(null)}>取消</button>
            <button type="button" onClick={submit} disabled={confirm !== action || disabled || invalidDate}
              className={button + (confirm === 'delete' ? ' bg-red-600 text-white' : ' bg-accent text-white')}>
              {change.isPending ? '处理中…' : confirm === 'reverse' ? '生成冲销草稿' : confirm === 'delete' ? '确认删除' : '确认记账'}
            </button>
          </div>
        </dialog>
      )}
    </div>
  )
}
