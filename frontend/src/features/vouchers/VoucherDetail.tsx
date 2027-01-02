import { EntryQuantity } from './EntryQuantity'
import { isDemo } from '@/demo/mode'
import { DemoVoucherActions } from './DemoVoucherActions'
import { FormalVoucherActions } from './FormalVoucherActions'
import { VoucherPrintButton } from './VoucherPrintButton'
import { fen, yuan } from '@/lib/money'
import { auxiliaryEntity, auxiliaryName } from './auxiliary'
import { reviewAccess } from '@/features/auxiliary/lookup'
import { hasReviewDocuments, reviewActionIssues } from './reviewReadiness'
import { useState } from 'react'
import { Link, useParams, useNavigate } from '@tanstack/react-router'
import {
  useVoucher, useAuditVoucher, useUnauditVoucher, useSubmitVoucher, useRejectVoucher,
  voucherError, type Voucher,
} from '@/features/vouchers/useVouchers'
import VoucherForm from './VoucherForm'
import { AuxTypeApiPath, VoucherStatusLabels } from '@/lib/constants'
import {
  useVoucherDocuments,
  DOC_STATUS_MAP,
  DOC_TYPE_LABELS,
} from '@/features/documents/useOriginalDocuments'
import { useUserStore } from '@/stores/userStore'
import { StatusBadge } from '@/components/StatusBadge'
import { BalanceBar } from '@/components/BalanceBar'
import { Skeleton } from '@/components/Skeleton'
import { ArrowLeft, CheckCircle, XCircle, Undo2, ChevronDown, ChevronRight, Paperclip, FileText } from 'lucide-react'
import type { VoucherEntry } from '@/features/vouchers/useVouchers'

const sourceLabels: Record<string, string> = {
  manual: '手工录入', document: '原始凭证', ai: 'AI 制单',
  template: '模板生成', import: '导入', reversal: '冲销', carry_forward: '损益结转',
}

function formatDate(iso: string): string {
  return iso?.slice(0, 10) || '日期缺失'
}

function EntryRow({ entry, voucher }: { entry: VoucherEntry; voucher: Voucher }) {
  const { can } = useUserStore()
  const origin = { period: voucher.period_id, source: voucher.id }
  const [expanded, setExpanded] = useState(true)
  const hasAux = entry.auxiliaries && entry.auxiliaries.length > 0

  return (
    <>
      <tr className="border-b last:border-b-0 hover:bg-gray-50/50">
        <td className="px-3 py-2.5 text-center text-sm text-muted-foreground font-mono">
          {entry.row_number}
        </td>
        <td className="px-3 py-2.5 text-sm">
          <span className="font-mono text-xs text-muted-foreground mr-1.5">{entry.account?.code || '—'}</span>
          {entry.account && !isDemo && can('ledger:read') ? (
            <Link className="text-accent underline-offset-2 hover:underline" title="查看三栏明细账"
              to="/ledgers/detail" search={{ ...origin, account: entry.account_id }} state={{ fromVoucher: true }}>
              {entry.account.name}
            </Link>
          ) : <span>{entry.account?.name || '科目资料缺失'}</span>}
          <EntryQuantity entry={entry} />
        </td>
        <td className="px-3 py-2.5 text-sm">{entry.summary}</td>
        <td className="px-3 py-2.5 text-right text-sm font-mono">
          {fen(entry.debit_amount) !== 0n
            ? yuan(fen(entry.debit_amount))
            : ''}
        </td>
        <td className="px-3 py-2.5 text-right text-sm font-mono">
          {fen(entry.credit_amount) !== 0n
            ? yuan(fen(entry.credit_amount))
            : ''}
        </td>
        <td className="px-3 py-2.5 text-center">
          {hasAux && (
            <button
              aria-expanded={expanded}
              onClick={() => setExpanded(!expanded)}
              className="inline-flex items-center gap-0.5 text-xs text-accent hover:underline"
            >
              {expanded ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
              辅助核算
            </button>
          )}
        </td>
      </tr>
      {expanded && hasAux && (
        <tr key={`${entry.id}-aux`} className="bg-gray-50/50">
          <td colSpan={6} className="px-6 py-2">
            <div className="flex flex-wrap gap-3 text-xs">
              {entry.auxiliaries.map(aux => {
                const entity = auxiliaryEntity(aux)
                const type = AuxTypeApiPath[aux.aux_type]
                const { ledger, aging, title } = reviewAccess(type, can)
                const link = entity?.id && (type === 'departments' || type === 'counterparties') && (ledger || aging)
                return (
                  <span key={aux.id} className="inline-flex items-center gap-1 rounded border px-2 py-1 bg-white">
                    <span className="text-muted-foreground font-medium">{aux.aux_type}</span>
                    {link ? (
                      <Link to="/auxiliary/$type/$entityId" params={{ type, entityId: entity.id }}
                        search={{ ...origin, range: ledger ? 'recent' : 'month' }} state={{ fromVoucher: true }}
                        className="font-medium text-accent underline-offset-2 hover:underline" title={'查看' + title}>
                        {auxiliaryName(aux)}
                      </Link>
                    ) : <span>{auxiliaryName(aux)}</span>}
                  </span>
                )
              })}
            </div>
          </td>
        </tr>
      )}
    </>
  )
}

function RejectDialog({
  voucherNo,
  pending,
  error,
  onConfirm,
  onCancel,
}: {
  voucherNo: string
  pending: boolean
  error: string
  onConfirm: (reason: string) => void
  onCancel: () => void
}) {
  const [reason, setReason] = useState('')

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center">
      <div className="absolute inset-0 bg-black/50" onClick={pending ? undefined : onCancel} />
      <div role="dialog" aria-modal="true" aria-labelledby="reject-title"
        className="relative bg-white rounded-lg shadow-xl max-w-md w-full mx-4 p-6"
        onKeyDown={(e) => { if (!pending && e.key === 'Escape') onCancel() }}
      >
        <h3 id="reject-title" className="text-lg font-semibold text-foreground mb-2">驳回凭证 {voucherNo}</h3>
        <label htmlFor="reject-reason" className="block text-sm text-muted-foreground mb-3">
          驳回原因将发给制单人，请说明需要修改的内容。
        </label>
        <textarea
          id="reject-reason"
          autoFocus
          required
          disabled={pending}
          maxLength={500}
          value={reason}
          onChange={(e) => setReason(e.target.value)}
          placeholder="请填写驳回原因，最多 500 字"
          className="w-full rounded-md border px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-accent min-h-[100px] resize-y"
        />
        {error && <p role="alert" className="mt-2 text-sm text-red-700">{error}</p>}
        <div className="flex justify-end gap-3 mt-4">
          <button
            disabled={pending}
            onClick={onCancel}
            className="px-4 py-2 text-sm font-medium rounded-md border hover:bg-gray-50 transition-colors"
          >
            取消
          </button>
          <button
            onClick={() => onConfirm(reason.trim())}
            disabled={pending || !reason.trim()}
            className="px-4 py-2 text-sm font-medium rounded-md bg-red-600 hover:bg-red-600/90 text-white transition-colors disabled:opacity-50"
          >
            {pending ? '驳回中…' : '确认驳回'}
          </button>
        </div>
      </div>
    </div>
  )
}

export default function VoucherDetail({ onBack, backLabel = '返回凭证列表' }: {
  onBack?: () => void
  backLabel?: string
}) {
  const { voucherId } = useParams({ from: '/authenticated/vouchers/$voucherId' })
  const navigate = useNavigate()
  const can = useUserStore((s) => s.can)
  const userId = useUserStore((s) => s.user?.id)

  const { data: voucher, isLoading, isFetching, isError, error, refetch } = useVoucher(voucherId)
  const docs = useVoucherDocuments(voucherId)
  const linkedDocuments = docs.data
  const auditMutation = useAuditVoucher()
  const unauditMutation = useUnauditVoucher()

  const [showRejectDialog, setShowRejectDialog] = useState(false)
  const rejectMutation = useRejectVoucher()
  const submitMutation = useSubmitVoucher()
  const [editing, setEditing] = useState<Voucher | null>(null)

  if (editing && editing.id === voucherId && editing.creator_id === userId && can('voucher:create')) {
    return <VoucherForm key={editing.id} editing={editing} onClose={() => setEditing(null)} />
  }

  // Loading state
  if (isLoading) {
    return (
      <div className="p-6 max-w-4xl mx-auto">
        <Skeleton variant="text" className="h-8 w-48 mb-6" />
        <Skeleton variant="card" className="mb-4" />
        <Skeleton variant="table-row" count={5} />
      </div>
    )
  }

  // Error state
  if (isError || !voucher) {
    return (
      <div className="p-6 max-w-4xl mx-auto">
        <button
          onClick={onBack ?? (() => navigate({ to: '/vouchers' }))}
          className="flex items-center gap-1 text-sm text-muted-foreground hover:text-foreground mb-4"
        >
          <ArrowLeft size={16} />
          {backLabel}
        </button>
        <div className="rounded-lg border bg-card p-12 text-center">
          <p className="text-lg text-red-600 font-medium mb-2">凭证加载失败</p>
          <p className="text-sm text-muted-foreground">
            {(error as { message?: string })?.message || '找不到该凭证，或无权访问'}
          </p>
          <button type="button" onClick={() => refetch()} disabled={isFetching} className="mt-3 text-accent">
            重新加载
          </button>
        </div>
      </div>
    )
  }

  const entries = Array.isArray(voucher.entries) ? voucher.entries : []
  const totalDebit = entries.reduce((s, e) => s + fen(e.debit_amount), 0n)
  const totalCredit = entries.reduce((s, e) => s + fen(e.credit_amount), 0n)
  const canEdit = can('voucher:create') && userId === voucher.creator_id
    && (voucher.status === 'draft' || voucher.status === 'rejected')
  const canAudit = !!userId && can('voucher:audit') && userId !== voucher.creator_id
  const canUnaudit = can('voucher:unaudit')

  const issues = reviewActionIssues(voucher)
  const auditStatus = (auditMutation.error as { response?: { status?: number } } | null)?.response?.status
  const staleReview = auditMutation.variables?.id === voucher.id && (auditStatus === 412 || auditStatus === 428)
  if (staleReview) issues.push(voucherError(auditMutation.error, '请重新加载并核对凭证版本'))
  const refreshing = isFetching || docs.isFetching
  if (docs.isError || (!docs.isLoading && !linkedDocuments?.items)) {
    issues.push('关联原始凭证加载失败')
  } else if (!docs.isLoading && !hasReviewDocuments(voucher, linkedDocuments?.items)) {
    issues.push('缺少关联的原始凭证')
  }
  const canApprove = !refreshing && !docs.isLoading && !issues.length

  function handleAudit() {
    if (!voucher || !canApprove || rejectMutation.isPending) return
    unauditMutation.reset()
    auditMutation.mutate(voucher)
  }

  function handleUnaudit() {
    auditMutation.reset()
    unauditMutation.mutate(voucherId)
  }

  function handleRejectConfirm(reason: string) {
    auditMutation.reset()
    rejectMutation.mutate({ id: voucherId, reason }, {
      onSuccess: () => setShowRejectDialog(false),
    })
  }

  return (
    <div className="p-6 max-w-4xl mx-auto">
      {/* Back nav + Header */}
      <button
        onClick={onBack ?? (() => navigate({ to: '/vouchers' }))}
        className="flex items-center gap-1 text-sm text-muted-foreground hover:text-foreground mb-3"
      >
        <ArrowLeft size={16} />
        {backLabel}
      </button>

      <div className="flex flex-wrap items-center justify-between gap-3 mb-6">
        <div className="flex flex-wrap items-center gap-3">
          <h2 className="text-2xl font-bold font-mono">{voucher.voucher_no}</h2>
          <StatusBadge status={voucher.status} label={VoucherStatusLabels[voucher.status] || voucher.status} />
        </div>
        <div className="flex items-center gap-2">
          <VoucherPrintButton key={voucher.id + voucher.review_version} voucher={voucher} />
          {canAudit && voucher.status === 'submitted' && auditMutation.isPending && (
            <span className="text-xs text-muted-foreground">审核中...</span>
          )}
          {canUnaudit && voucher.status === 'audited' && unauditMutation.isPending && (
            <span className="text-xs text-muted-foreground">反审核中...</span>
          )}
        </div>
      </div>

      {voucher.rejections?.length > 0 && (
        <section aria-label="退回记录" className="mb-4 rounded-lg border border-rose-200 bg-rose-50 px-4 py-3">
          <h3 className="text-sm font-semibold text-rose-900">退回记录</h3>
          <ol className="divide-y divide-rose-200">
            {voucher.rejections.map((note) => (
              <li key={note.id} className="mt-2 pt-1 text-sm">
                <div className="flex gap-3 text-xs text-rose-800">
                  <span>{note.reviewer_name}</span>
                  <time dateTime={note.rejected_at}>{new Date(note.rejected_at).toLocaleString('zh-CN')}</time>
                </div>
                <p className="mt-1 whitespace-pre-wrap break-words">{note.reason}</p>
              </li>
            ))}
          </ol>
        </section>
      )}

      {/* Metadata Card */}
      <div className="rounded-lg border bg-card mb-4">
        <div className="p-4 grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-4 gap-4">
          <div>
            <label className="block text-xs font-medium text-muted-foreground mb-0.5">凭证日期</label>
            <span className="text-sm font-medium">{formatDate(voucher.date)}</span>
          </div>
          <div>
            <label className="block text-xs font-medium text-muted-foreground mb-0.5">附单据数</label>
            <span className="text-sm font-medium inline-flex items-center gap-1">
              <Paperclip size={14} />
              {voucher.attachments > 0 ? voucher.attachments : '无'}
            </span>
          </div>
          <div>
            <label className="block text-xs font-medium text-muted-foreground mb-0.5">制单人</label>
            <span className="text-sm font-medium">{voucher.creator_name?.trim() || '制单人资料缺失'}</span>
          </div>
          <div>
            <label className="block text-xs font-medium text-muted-foreground mb-0.5">审核人</label>
            <span className="text-sm font-medium">
              {voucher.auditor_id ? voucher.auditor_name?.trim() || '审核人资料缺失' : '—'}
            </span>
          </div>
          <div>
            <label className="block text-xs font-medium text-muted-foreground mb-0.5">来源</label>
            <span className="text-sm font-medium">{sourceLabels[voucher.source] || voucher.source || '—'}</span>
          </div>
          <div>
            <label className="block text-xs font-medium text-muted-foreground mb-0.5">记账时间</label>
            <span className="text-sm font-medium">
              {voucher.posted_at ? formatDate(voucher.posted_at) : '—'}
            </span>
          </div>
          <div>
            <label className="block text-xs font-medium text-muted-foreground mb-0.5">创建时间</label>
            <span className="text-sm text-muted-foreground">{formatDate(voucher.created_at)}</span>
          </div>
        </div>
      </div>

      {/* Entries Table */}
      <div className="rounded-lg border bg-card mb-4 overflow-hidden">
        <div className="overflow-x-auto">
          <table className={isDemo ? 'w-full min-w-[44rem]' : 'w-full'}>
            <thead>
              <tr className="border-b bg-gray-50">
                <th className="w-10 px-3 py-2.5 text-center text-xs font-medium text-muted-foreground">#</th>
                <th className="px-3 py-2.5 text-left text-xs font-medium text-muted-foreground">科目</th>
                <th className="px-3 py-2.5 text-left text-xs font-medium text-muted-foreground">摘要</th>
                <th className="w-36 px-3 py-2.5 text-right text-xs font-medium text-muted-foreground">借方金额</th>
                <th className="w-36 px-3 py-2.5 text-right text-xs font-medium text-muted-foreground">贷方金额</th>
                <th className="w-24 px-3 py-2.5 text-center text-xs font-medium text-muted-foreground">辅助核算</th>
              </tr>
            </thead>
            <tbody>
              {entries.map((entry) => (
                <EntryRow key={entry.id} entry={entry} voucher={voucher} />
              ))}
            </tbody>
          </table>
        </div>
      </div>

      {/* Balance Bar */}
      <div className="mb-4">
        <BalanceBar
          totalDebit={totalDebit}
          totalCredit={totalCredit}
          documentTotal={linkedDocuments?.total === 1 ? linkedDocuments.items[0]?.total_amount : null}
        />
      </div>

      {/* Linked original documents (原始凭证) */}
      {linkedDocuments?.items && linkedDocuments.items.length > 0 && (
        <div className="rounded-lg border bg-card mb-4 overflow-hidden">
          <div className="border-b px-4 py-2.5">
            <span className="text-sm font-medium inline-flex items-center gap-1.5">
              <Paperclip size={14} />
              关联原始凭证（{linkedDocuments.items.length}）
            </span>
          </div>
          <div className="divide-y">
            {linkedDocuments.items.map((docItem) => {
              const cfg = DOC_STATUS_MAP[docItem.status] || { label: docItem.status, colorKey: 'draft' }
              return (
                <div key={docItem.id} className="flex items-center gap-3 px-4 py-2.5">
                  <FileText size={15} className="shrink-0 text-muted-foreground" />
                  <Link
                    to="/original-documents/$documentId"
                    params={{ documentId: docItem.id }}
                    className="truncate text-sm text-accent hover:underline"
                  >
                    {docItem.file_name}
                  </Link>
                  <span className="text-xs text-muted-foreground shrink-0">
                    {DOC_TYPE_LABELS[docItem.document_type] || docItem.document_type}
                  </span>
                  {(docItem.total_amount || docItem.amount) && (
                    <span className="text-xs font-mono text-muted-foreground shrink-0">
                      ¥{parseFloat(docItem.total_amount || docItem.amount || '0').toLocaleString('zh-CN', { minimumFractionDigits: 2 })}
                    </span>
                  )}
                  <span className="ml-auto shrink-0">
                    <StatusBadge status={cfg.colorKey} label={cfg.label} />
                  </span>
                </div>
              )
            })}
          </div>
        </div>
      )}

      {refreshing && <p role="status" className="mb-4 text-sm text-muted-foreground">正在核对凭证及附件…</p>}
      {issues.length > 0 && (
        <div role="alert" className="mb-4 flex items-center justify-between gap-3 rounded-lg border border-amber-300 bg-amber-50 p-4 text-sm text-amber-900">
          <div>
            <p className="font-medium">凭证资料待核对</p>
            <p>{issues.join('；')}</p>
          </div>
          <button
            type="button"
            className="shrink-0 rounded-md border bg-white px-3 py-2 disabled:opacity-50"
            disabled={refreshing}
            onClick={() => { auditMutation.reset(); void refetch(); void docs.refetch() }}
          >
            重新加载
          </button>
        </div>
      )}

      {/* Audit Actions */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        {isDemo
          ? <DemoVoucherActions key={voucher.id + voucher.status} voucher={voucher} ready={canApprove} />
          : <FormalVoucherActions key={voucher.id + voucher.review_version} voucher={voucher}
              amount={totalDebit} ready={canApprove} busy={refreshing || submitMutation.isPending || unauditMutation.isPending} />}

        <div className="flex gap-3">
          {canEdit && (
            <>
              <button
                type="button"
                disabled={submitMutation.isPending}
                onClick={() => { submitMutation.reset(); setEditing(voucher) }}
                className="rounded-md border px-4 py-2 text-sm font-medium hover:bg-gray-50 disabled:opacity-50"
              >
                修改凭证
              </button>
              <button
                type="button"
                disabled={submitMutation.isPending}
                onClick={() => submitMutation.mutate(voucherId)}
                className="rounded-md bg-accent px-4 py-2 text-sm font-medium text-white hover:bg-accent/90 disabled:opacity-50"
              >
                {submitMutation.isPending ? '提交中…' : voucher.rejections?.length ? '重新提交审核' : '提交审核'}
              </button>
            </>
          )}

          {canAudit && voucher.status === 'submitted' && (
            <>
              <button
                type="button"
                onClick={() => { rejectMutation.reset(); setShowRejectDialog(true) }}
                disabled={auditMutation.isPending || rejectMutation.isPending}
                className="flex items-center gap-1.5 rounded-md border border-red-300 bg-red-50 px-4 py-2 text-sm font-medium text-red-700 hover:bg-red-100 disabled:opacity-50 transition-colors"
              >
                <XCircle size={16} />
                驳回
              </button>
              <button
                type="button"
                onClick={handleAudit}
                disabled={auditMutation.isPending || rejectMutation.isPending || !canApprove}
                className="flex items-center gap-1.5 rounded-md bg-green-600 px-4 py-2 text-sm font-medium text-white hover:bg-green-600/90 disabled:opacity-50 transition-colors"
              >
                <CheckCircle size={16} />
                {auditMutation.isPending ? '审核中...' : '审核通过'}
              </button>
            </>
          )}

          {/* Audited: show Unaudit button */}
          {canUnaudit && voucher.status === 'audited' && (
            <button
              type="button"
              onClick={handleUnaudit}
              disabled={unauditMutation.isPending}
              className="flex items-center gap-1.5 rounded-md border border-amber-300 bg-amber-50 px-4 py-2 text-sm font-medium text-amber-700 hover:bg-amber-100 disabled:opacity-50 transition-colors"
            >
              <Undo2 size={16} />
              {unauditMutation.isPending ? '反审核中...' : '反审核'}
            </button>
          )}
        </div>
      </div>

      {showRejectDialog && (
        <RejectDialog
          voucherNo={voucher.voucher_no}
          pending={rejectMutation.isPending}
          error={rejectMutation.isError ? voucherError(rejectMutation.error, '驳回失败，请重试。') : ''}
          onConfirm={handleRejectConfirm}
          onCancel={() => setShowRejectDialog(false)}
        />
      )}

      {submitMutation.isError && (
        <p role="alert" className="mt-4 text-sm text-red-700">
          {voucherError(submitMutation.error, '提交审核失败，请重试。')}
        </p>
      )}

      {/* Audit mutation error */}
      {auditMutation.isError && !staleReview && (
        <div className="mt-4 rounded-md bg-red-50 border border-red-200 px-4 py-3 text-sm text-red-600">
          {voucherError(auditMutation.error, '审核操作失败')}
        </div>
      )}

      {/* Unaudit mutation error */}
      {unauditMutation.isError && (
        <div className="mt-4 rounded-md bg-red-50 border border-red-200 px-4 py-3 text-sm text-red-600">
          {voucherError(unauditMutation.error, '反审核操作失败')}
        </div>
      )}
    </div>
  )
}
