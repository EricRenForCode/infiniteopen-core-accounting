import { EntryQuantity } from './EntryQuantity'
import { useEffect, useRef } from 'react'
import { voucherDocumentOptions } from '@/features/documents/useOriginalDocuments'
import { useQueries, useMutation, useQueryClient } from '@tanstack/react-query'
import { fen, yuan } from '@/lib/money'
import { reviewVoucher, type Voucher } from './useVouchers'
import { expectsDocuments, hasReviewDocuments } from './reviewReadiness'
import { auxiliaryName } from './auxiliary'

export type Batch = { action: 'audit' | 'post'; rows: Voucher[] }

interface Props {
  batch: Batch
  valid: boolean
  onClose: (processed: boolean) => void
}

function failure(error: unknown) {
  const data = (error as { response?: { data?: { detail?: unknown; error?: { message?: string } } } })?.response?.data
  if (data?.error?.message) return data.error.message
  return typeof data?.detail === 'string' ? data.detail : '未确认结果，请刷新核对'
}

export function BatchReviewDialog({ batch: { rows, action }, valid, onClose }: Props) {
  const dialog = useRef<HTMLDialogElement>(null)
  const client = useQueryClient()
  const verb = action === 'audit' ? '审核' : '记账'
  const documentRows = rows.filter(expectsDocuments)
  const packets = useQueries({ queries: documentRows.map(row => voucherDocumentOptions(row.id)) })
  const docsById = new Map(documentRows.map((row, i) => [row.id, packets[i]]))
  const ready = valid && packets.every((p, i) => p.isSuccess && !p.isFetching && hasReviewDocuments(documentRows[i], p.data.items))
  const entries = rows.flatMap(row => row.entries)
  const debit = entries.reduce((s, e) => s + fen(e.debit_amount), 0n)
  const credit = entries.reduce((s, e) => s + fen(e.credit_amount), 0n)
  const { mutate, data: results, isPending } = useMutation({
    mutationFn: async () => {
      // Only submit this immutable preview, never re-read a live checkbox list.
      const outcomes = await Promise.allSettled(rows.map(row => reviewVoucher(row, action)))
      return outcomes.map(outcome => outcome.status === 'fulfilled' ? null : failure(outcome.reason))
    },
    onSuccess: () => {
      // A partial success can change the list, individual vouchers and month totals.
      void client.invalidateQueries()
    },
  })

  useEffect(() => {
    const node = dialog.current!
    node.showModal()
    return () => node.close()
  }, [])

  const close = () => {
    if (!isPending) onClose(!!results)
  }

  return (
    <dialog ref={dialog} aria-labelledby="batch-heading" onCancel={event => { event.preventDefault(); close() }}
      className="m-auto w-[min(52rem,95vw)] rounded-xl border p-0 text-foreground shadow-xl backdrop:bg-black/40">
      <div className="flex max-h-[85vh] flex-col">
        <div className="border-b p-5">
          <h3 id="batch-heading" className="text-lg font-semibold">批量{verb}{results ? '结果' : '确认'} · {rows.length} 张凭证</h3>
          <p className="mt-1 text-sm font-mono">借方合计 {yuan(debit)} 元 · 贷方合计 {yuan(credit)} 元</p>
          {results ? (
            <p role="status" className="mt-2 text-sm">
              已{verb} {results.filter(x => !x).length} 张，未成功 {results.filter(Boolean).length} 张
            </p>
          ) : action === 'post' && <p className="mt-2 text-sm text-amber-800">记账后将不可直接修改，请逐张核对。</p>}
        </div>
        <div className="divide-y overflow-auto px-5">
          {rows.map((row, index) => (
            <section key={row.id} className="py-4 text-sm">
              <div className="mb-2 flex flex-wrap items-center gap-x-4 gap-y-1">
                <strong className="font-mono">{row.voucher_no}</strong>
                <span>{row.date}</span><span>制单人 {row.creator_name}</span>
                {row.auditor_name && <span>审核人 {row.auditor_name}</span>}
                <span>附单据 {row.attachments} 张</span>
              </div>
              {docsById.get(row.id)?.data?.items.map(doc => (
                <p key={doc.id} className="mb-2 text-sm text-muted-foreground">
                  原单 {doc.file_name}{doc.total_amount && ' · ¥' + yuan(fen(doc.total_amount))}
                </p>
              ))}
              <table className="w-full">
                <thead className="bg-gray-50 text-left text-xs text-muted-foreground">
                  <tr><th className="p-2">科目与辅助</th><th>摘要</th><th className="text-right">借方</th><th className="p-2 text-right">贷方</th></tr>
                </thead>
                <tbody>
                  {row.entries.map(e => (
                    <tr key={e.id} className="border-b">
                      <td className="p-2">{e.account?.code} {e.account?.name}
                        <EntryQuantity entry={e} />
                        {e.auxiliaries.map(a => <div key={a.id} className="text-xs text-muted-foreground">{a.aux_type} · {auxiliaryName(a)}</div>)}
                      </td>
                      <td className="break-all">{e.summary}</td>
                      <td className="text-right font-mono">{fen(e.debit_amount) > 0n && yuan(fen(e.debit_amount))}</td>
                      <td className="p-2 text-right font-mono">{fen(e.credit_amount) > 0n && yuan(fen(e.credit_amount))}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              {results && <p className={results[index] ? 'mt-2 text-red-700' : 'mt-2 text-green-700'}>
                {results[index] || '已' + verb}
              </p>}
            </section>
          ))}
        </div>
        <div className="flex items-center justify-end gap-3 border-t p-4 text-sm">
          {!results && !isPending && packets.some(p => p.isFetching) &&
            <span className="mr-auto">正在核对关联原单…</span>}
          {!results && !isPending && packets.map((p, i) => !p.isFetching && (p.isError || !hasReviewDocuments(documentRows[i], p.data?.items)) && (
            <button key={documentRows[i].id} className="text-red-700" onClick={() => p.refetch()}>
              {documentRows[i].voucher_no} 原单缺失或加载失败，重新加载
            </button>
          ))}
          {!results && !valid && !isPending && <span role="alert" className="mr-auto text-amber-800">列表已更新，请重新核对。</span>}
          <button disabled={isPending} className="rounded-md border px-4 py-2" onClick={close}>{results ? '关闭' : '取消'}</button>
          {!results && <button
            disabled={isPending || !ready}
            className="rounded-md bg-accent px-4 py-2 font-medium text-white disabled:opacity-50"
            onClick={() => { if (ready && !isPending) mutate() }}
          >{isPending ? '处理中…' : '确认' + verb}</button>}
        </div>
      </div>
    </dialog>
  )
}
