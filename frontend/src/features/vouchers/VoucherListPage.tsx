import { useLocation, useRouter } from '@tanstack/react-router'
import VoucherList, { type VoucherListFilters } from './VoucherList'

declare module '@tanstack/react-router' {
  interface HistoryState {
    voucherList?: VoucherListFilters
    fromVoucherList?: boolean
  }
}

export default function VoucherListPage() {
  const { history } = useRouter()
  const saved = useLocation({ select: location => location.state.voucherList })
  function remember(filters: VoucherListFilters) {
    // Keep search terms out of URLs. Flush the list entry before the detail
    // push, otherwise browser history coalesces both writes in one microtask.
    const { href, state } = history.location
    history.replace(href, { ...state, voucherList: filters })
    history.flush()
  }
  return <VoucherList saved={saved} remember={remember} />
}
