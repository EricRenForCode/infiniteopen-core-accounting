import { useEffect, useRef, useState } from 'react'
import { movement, sourceName, voucherName } from './reconciliation'
import type { BankItem, Change, Matched, VoucherItem } from './reconciliation'

export type Selection =
  | { action: 'match'; row: BankItem; entries: VoucherItem[] }
  | { action: 'unmatch'; pair: Matched }

interface Props {
  selection: Selection
  period: string
  pending: boolean
  error?: string
  onConfirm: (change: Change) => void
  onCancel: () => void
}

export default function BankMatchDialog({ selection, period, pending, error, onCancel, onConfirm }: Props) {
  const dialog = useRef<HTMLDialogElement>(null)
  const [entryId, setEntryId] = useState('')
  const matching = selection.action === 'match'
  const bank = matching ? selection.row : selection.pair
  const verb = matching ? '匹配' : '解除匹配'

  useEffect(() => {
    const node = dialog.current!
    node.showModal()
    return () => node.close()
  }, [])

  function submit() {
    if (pending || error || (matching && !entryId)) return
    onConfirm({
      action: selection.action,
      bank_entry_id: matching ? selection.row.id : selection.pair.bank_entry_id,
      voucher_entry_id: matching ? entryId : selection.pair.voucher_entry_id,
    })
  }

  return (
    <dialog ref={dialog} aria-labelledby="bank-action"
      className="m-auto w-[min(36rem,95vw)] rounded-xl border bg-card p-0 text-foreground shadow-xl backdrop:bg-black/40"
      onCancel={event => { event.preventDefault(); if (!pending) onCancel() }}
    >
      <div className="flex max-h-[88dvh] flex-col text-sm">
        <h3 id="bank-action" className="border-b p-4 text-base font-semibold">
          {matching ? '手动匹配' : '解除匹配'} · {period}
        </h3>
        <div className="space-y-4 overflow-auto p-4 [overflow-wrap:anywhere]">
          <div className="rounded-lg bg-slate-50 p-3">
            <div className="flex flex-wrap items-center justify-between gap-1">
              <strong>银行流水 · {bank.date}</strong>
              <strong className="tabular-nums">{movement(bank)} 元</strong>
            </div>
            <div className="mt-1">{matching ? selection.row.summary : selection.pair.description}</div>
            {bank.counterparty && <div>对方单位 {bank.counterparty}</div>}
            {bank.serial_no && <div className="text-muted-foreground">流水号 {bank.serial_no}</div>}
          </div>
          {matching ? (
            <fieldset className="min-w-0 space-y-2">
              <legend className="font-medium">选择同方向、同金额的已记账分录（{selection.entries.length} 笔）</legend>
              {selection.entries.map(entry => {
                const days = Math.round(Math.abs(Date.parse(bank.date) - Date.parse(entry.date)) / 86_400_000)
                return (
                  <label key={entry.id}
                    className="flex cursor-pointer items-start gap-3 rounded-lg border p-3 has-checked:border-accent has-checked:bg-blue-50">
                    <input className="mt-1" type="radio" name="voucher-entry"
                      checked={entryId === entry.id} onChange={() => setEntryId(entry.id)} disabled={pending || !!error} />
                    <span>
                      <span className="block font-medium">{voucherName(entry)}</span>
                      <span>{entry.date} · {entry.summary}</span>
                      {days > 3 && <span className="block text-amber-800">与银行日期相差 {days} 天，请核对付款或收款依据。</span>}
                    </span>
                  </label>
                )
              })}
            </fieldset>
          ) : (
            <>
              <div>
                <strong>{voucherName(selection.pair)} · {sourceName[selection.pair.source]}</strong>
                <div>{selection.pair.voucher_date} · {selection.pair.voucher_summary}</div>
              </div>
              <p className="text-amber-800">解除后，双方都将保留为待核对项，需手动重新匹配。原始流水和记账金额不变。</p>
            </>
          )}
        </div>
        {error && <p role="alert" className="px-4 pb-3 text-red-700">{error}。请返回后重新对账。</p>}
        <div className="flex flex-wrap justify-end gap-2 border-t p-4">
          <button type="button" disabled={pending} className="rounded-md border px-4 py-2" onClick={onCancel}>
            {error ? '返回' : '取消'}
          </button>
          <button type="button" disabled={pending || !!error || (matching && !entryId)} onClick={submit}
            className={'rounded-md px-4 py-2 text-white disabled:opacity-50 ' + (matching ? 'bg-accent' : 'bg-destructive')}>
            {pending ? '处理中…' : '确认' + verb}
          </button>
        </div>
      </div>
    </dialog>
  )
}
