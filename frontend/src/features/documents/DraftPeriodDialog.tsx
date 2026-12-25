import { useEffect, useRef, useState } from 'react'
import { useNavigate } from '@tanstack/react-router'
import { useCurrentPeriod } from '@/hooks/useCurrentPeriod'
import { periodDates, voucherDateError } from '@/lib/periodDates'
import { formatPeriod } from '@/lib/utils'
import { useCreateVoucherDraft } from './useOriginalDocuments'

interface Props {
  documentId: string
  issueDate: string | null
  onCancel: () => void
}

export default function DraftPeriodDialog({ documentId, issueDate, onCancel }: Props) {
  const navigate = useNavigate()
  const dialog = useRef<HTMLDialogElement>(null)
  const { currentPeriod, periods, selectPeriod, isLoading, isError } = useCurrentPeriod()
  const draft = useCreateVoucherDraft()
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [enteredDate, setEnteredDate] = useState<string | null>(null)
  const [confirmed, setConfirmed] = useState(false)

  useEffect(() => {
    const node = dialog.current!
    node.showModal()
    return () => node.close()
  }, [])

  const openPeriods = periods.filter(p => p.status === 'open')
  const target = openPeriods.find(p => p.id === (selectedId ?? currentPeriod?.id))
  const limits = target && periodDates(target)
  const originalFits = issueDate && !voucherDateError(target, issueDate)
  const date = enteredDate ?? (originalFits ? issueDate : '')
  const dateError = target ? voucherDateError(target, date) : '请选择开放的入账期间'
  const differs = date !== issueDate
  const canCreate = !isLoading && !isError && !dateError && (!differs || confirmed) && !draft.isPending
  const errorData = (draft.error as { response?: { data?: { detail?: unknown; error?: { message?: string } } } })?.response?.data

  function create() {
    if (!canCreate || !target) return
    draft.mutate({
      id: documentId,
      body: {
        period_id: target.id,
        voucher_date: date,
        issue_date: issueDate,
        confirm_date_change: differs && confirmed,
      },
    }, {
      onSuccess: data => {
        selectPeriod(target.id)
        navigate({ to: '/vouchers/$voucherId', params: { voucherId: data.voucher_id } })
      },
    })
  }

  return (
    <dialog
      ref={dialog}
      aria-labelledby="draft-title"
      onCancel={e => { e.preventDefault(); if (!draft.isPending) onCancel() }}
      className="m-auto w-[min(36rem,92vw)] space-y-4 rounded-lg bg-card p-6 text-sm text-foreground shadow-xl backdrop:bg-black/40"
    >
      <h3 id="draft-title" className="text-lg font-semibold">核对凭证日期与期间</h3>
      <fieldset disabled={draft.isPending} className="grid gap-3 sm:grid-cols-3">
        <div>
          <div className="mb-1 text-muted-foreground">票据日期</div>
          <div className="py-2 font-medium">{issueDate ?? '未填写'}</div>
        </div>
        <label>入账期间
          <select
            aria-label="入账期间"
            value={target?.id ?? ''}
            onChange={e => {
              setSelectedId(e.target.value)
              setEnteredDate(date)
              setConfirmed(false)
              draft.reset()
            }}
            className="mt-1 w-full rounded-md border p-2"
          >
            {!target && <option value="" disabled>{openPeriods.length ? '请选择期间' : '无开放期间'}</option>}
            {openPeriods.map(p => <option key={p.id} value={p.id}>{formatPeriod(p.year, p.month)}</option>)}
          </select>
        </label>
        <label>拟制凭证日期
          <input
            type="date"
            aria-label="拟制凭证日期"
            min={limits?.min}
            max={limits?.max}
            value={date}
            aria-invalid={!!dateError}
            aria-describedby="draft-date-info"
            onChange={e => {
              setEnteredDate(e.target.value)
              setConfirmed(false)
              draft.reset()
            }}
            className="mt-1 w-full rounded-md border p-2"
          />
        </label>
      </fieldset>
      <div id="draft-date-info">
        {isLoading ? '正在加载期间…' : isError ? '期间加载失败，请刷新后重试' : (
          <>
            {!originalFits && target && (
              <p className="mb-1 text-amber-800">
                {issueDate ? '票据日期不在所选期间内。' : '缺少票据日期。'}请核对入账期间并手动选择凭证日期。
              </p>
            )}
            {dateError && <p role="alert" className="text-red-600">{dateError}</p>}
            {differs && !dateError && target && (
              <label className="flex items-start gap-2 rounded-md bg-amber-50 p-3 text-amber-900">
                <input type="checkbox" className="mt-1" checked={confirmed} disabled={draft.isPending}
                  onChange={e => setConfirmed(e.target.checked)} />
                我已核对票据日期（{issueDate ?? '未填写'}），确认按 {date} 记入 {formatPeriod(target.year, target.month)}
              </label>
            )}
          </>
        )}
      </div>
      {draft.isError && <p role="alert" className="text-red-600">
        {errorData?.error?.message || (typeof errorData?.detail === 'string' ? errorData.detail : '生成凭证草稿失败，请重试')}
      </p>}
      <div className="flex justify-end gap-3">
        <button disabled={draft.isPending} onClick={onCancel} className="rounded-md border px-4 py-2">取消</button>
        <button disabled={!canCreate} onClick={create} className="rounded-md bg-accent px-4 py-2 text-white disabled:opacity-50">
          {draft.isPending ? '生成中…' : '确认生成草稿'}
        </button>
      </div>
    </dialog>
  )
}
