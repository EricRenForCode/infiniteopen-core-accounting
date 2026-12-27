import { useState } from 'react'
import { useNavigate } from '@tanstack/react-router'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { ConfirmDialog } from '@/components/ConfirmDialog'
import { useCurrentPeriod } from '@/hooks/useCurrentPeriod'
import api from '@/lib/api'
import { useUserStore } from '@/stores/userStore'
import { voucherError, type Voucher } from './useVouchers'

const options = {
  delete: { label: '删除草稿', detail: '关联的示例票据将回到待校对状态。' },
  post: { label: '记账', detail: '账簿和报表将同步更新。已记账的凭证只能通过冲销更正。' },
  reverse: { label: '冲销', detail: '将生成借贷方向相反的草稿，审核并记账后才会抵销原凭证。' },
}

type Action = keyof typeof options

export function DemoVoucherActions({ voucher, ready }: { voucher: Voucher; ready: boolean }) {
  const client = useQueryClient()
  const navigate = useNavigate()
  const { periods } = useCurrentPeriod()
  const { user, can } = useUserStore()
  const [confirm, setConfirm] = useState(false)
  const change = useMutation({
    mutationFn: async (action: Action) => {
      const path = '/vouchers/' + voucher.id
      if (action === 'delete') {
        await api.delete(path)
        return null
      }
      return (await api.post<Voucher>(path + '/' + action)).data
    },
    onSuccess: async result => {
      setConfirm(false)
      if (!result) await navigate({ to: '/vouchers', replace: true })
      else if (result.id !== voucher.id) {
        await navigate({ to: '/vouchers/$voucherId', params: { voucherId: result.id } })
      } else client.setQueryData(['voucher', result.id], result)
      // Posting affects every later ledger and report, including the original of a reversal.
      void client.invalidateQueries()
    },
    onError: () => setConfirm(false),
  })

  if (!periods.some(p => p.id === voucher.period_id && p.status === 'open')) return null
  const own = user?.id === voucher.creator_id
  const editable = voucher.status === 'draft' || voucher.status === 'rejected'
  const action = editable && own && can('voucher:delete:draft') ? 'delete'
    : voucher.status === 'audited' && can('voucher:post') ? 'post'
    : voucher.status === 'posted' && voucher.source !== 'carry_forward' && can('voucher:reverse') ? 'reverse'
    : null

  if (!action) {
    const hint = own && voucher.status === 'submitted'
      ? '请切换至' + (user?.role_name === 'finance_staff' ? '演示财务主管' : '演示会计') + '审核这张凭证。'
      : voucher.status === 'audited' ? '请切换至演示财务主管记账。'
      : editable && !own ? '请切换至' + voucher.creator_name + '修改或提交这张凭证。' : ''
    return hint ? <p role="status" className="text-sm text-muted-foreground">{hint}</p> : null
  }
  const option = options[action]
  return (
    <div>
      <button type="button" onClick={() => setConfirm(true)}
        disabled={change.isPending || (action !== 'delete' && !ready)}
        className={'rounded-md border px-4 py-2 text-sm font-medium transition-colors disabled:opacity-50 ' +
          (action === 'delete' ? 'border-rose-200 text-rose-700 hover:bg-rose-50'
            : action === 'post' ? 'bg-accent text-white hover:bg-accent/90' : 'text-accent hover:bg-accent/5')}>
        {option.label}
      </button>
      {change.isError && <p role="alert" className="mt-2 text-sm text-red-700">
        {voucherError(change.error, '操作失败，请重试。')}
      </p>}
      <ConfirmDialog open={confirm} title={option.label + ' · ' + voucher.voucher_no}
        message={option.detail} confirmLabel={'确认' + option.label}
        variant={action === 'delete' ? 'danger' : 'default'}
        onCancel={() => { if (!change.isPending) setConfirm(false) }}
        onConfirm={() => change.mutate(action)} />
    </div>
  )
}
