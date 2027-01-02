import { ArrowLeft } from 'lucide-react'
import { useLocation, useNavigate, useParams, useRouter, useSearch } from '@tanstack/react-router'
import { isDemo } from '@/demo/mode'
import { usePermission } from '@/hooks/usePermission'
import AuxReview from '@/features/auxiliary/AuxReview'
import { lookupId, reviewAccess } from '@/features/auxiliary/lookup'
import DetailLedger from '@/features/ledgers/DetailLedger'
import VoucherDetail from './VoucherDetail'

declare module '@tanstack/react-router' {
  interface HistoryState {
    fromVoucher?: boolean
    fromAuxiliary?: boolean
  }
}

export function VoucherDetailPage() {
  const state = useLocation({ select: location => location.state })
  const { history } = useRouter()
  const restore = (state.fromVoucherList || state.fromAuxiliary) && history.canGoBack()
  return <VoucherDetail onBack={restore ? () => history.back() : undefined}
    backLabel={restore && state.fromAuxiliary ? '返回辅助账' : undefined} />
}

// Keep the history chain intact for repeated voucher → ledger → voucher lookups.
// A copied link has no originating history entry, so use the source ID instead.
function useReturnToVoucher(source?: string) {
  const { history } = useRouter()
  const fromVoucher = useLocation({ select: location => location.state.fromVoucher })
  const navigate = useNavigate()
  return () => {
    if (fromVoucher && history.canGoBack()) history.back()
    else if (source) void navigate({ to: '/vouchers/$voucherId', params: { voucherId: source } })
    else void navigate({ to: '/vouchers' })
  }
}

export function AuxiliaryLedgerPage() {
  const from = '/authenticated/auxiliary/$type/$entityId'
  const { type, entityId } = useParams({ from })
  const { source, ...lookup } = useSearch({ from })
  const navigate = useNavigate({ from: '/auxiliary/$type/$entityId' })
  const onBack = useReturnToVoucher(source)
  const { can } = usePermission()
  const access = reviewAccess(type, can)
  const backLabel = source ? '返回原凭证' : '返回凭证列表'
  if (!['departments', 'counterparties'].includes(type) || !lookupId(entityId) || (!access.ledger && !access.aging)) {
    return <div className="space-y-3 p-6">
      <button className="text-sm text-accent hover:underline" onClick={onBack}>{backLabel}</button>
      <p role="alert">辅助核算档案无效或没有查询权限。</p>
    </div>
  }
  return <AuxReview type={type} entityId={entityId} {...access} onBack={onBack} backLabel={backLabel}
    lookup={access.ledger ? lookup : { period: lookup.period }}
    onChange={next => void navigate({ to: '.', search: { ...next, source },
      state: true, replace: true, resetScroll: false })} />
}

export function DetailLedgerPage() {
  const { source, period, account } = useSearch({ from: '/authenticated/ledgers/detail' })
  const onBack = useReturnToVoucher(source)
  const { can } = usePermission()
  if (!isDemo && !can('ledger:read')) return <p role="alert" className="p-6">没有明细账查询权限。</p>
  return <>
    {source && <button className="mx-6 mt-4 flex items-center gap-1 text-sm text-accent hover:underline" onClick={onBack}>
      <ArrowLeft aria-hidden size={16} />返回原凭证
    </button>}
    <DetailLedger key={[account, period].join(':')} initialAccountId={account} initialPeriodId={period} />
  </>
}
