import type { VoucherEntry } from './useVouchers'

export function EntryQuantity({ entry }: { entry: VoucherEntry }) {
  if (entry.quantity == null && entry.price == null) return null
  return (
    <div className="mt-1 flex flex-wrap gap-x-3 tabular-nums">
      {entry.quantity != null && <span>数量 {entry.quantity} {entry.account?.quantity_unit}</span>}
      {entry.price != null && <span>单价 {entry.price}</span>}
    </div>
  )
}
