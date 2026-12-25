import { cn } from '@/lib/utils'
import { fen, yuan } from '@/lib/money'

interface BalanceBarProps {
  totalDebit: bigint
  totalCredit: bigint
  documentTotal?: string | null
  className?: string
}

export function BalanceBar({ totalDebit, totalCredit, documentTotal, className }: BalanceBarProps) {
  const diff = totalDebit - totalCredit
  const empty = !totalDebit && !totalCredit
  const matches = documentTotal && fen(documentTotal) === totalDebit && !diff
  return (
    <div className={cn('text-sm', className)}>
      <div className="flex flex-wrap items-center justify-between gap-3 py-3 px-4 bg-gray-50 rounded-md border">
        <span>借方合计 <strong className="font-mono">{yuan(totalDebit)}</strong></span>
        <span>贷方合计 <strong className="font-mono">{yuan(totalCredit)}</strong></span>
        <span className={empty ? 'text-muted-foreground' : diff ? 'text-red-700' : 'text-green-700'}>
          {empty ? '待录入金额' : diff ? '借贷不平' : '借贷平衡'} · 差额{' '}
          <strong className="font-mono">{yuan(diff < 0n ? -diff : diff)}</strong>
        </span>
      </div>
      {documentTotal && (
        <p role="status" className={cn('mt-2 text-sm', matches ? 'text-green-700' : 'text-amber-800')}>
          票面价税合计 {yuan(fen(documentTotal))} 元 · {matches ? '与分录合计一致' : '与分录合计不一致，请核对'}
        </p>
      )}
    </div>
  )
}
