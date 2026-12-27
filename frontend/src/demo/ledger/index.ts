import type { DemoRequest, DemoState } from '../contract'
import { accounts, auxiliaries, templates } from './catalog'
import { page, matches } from './common'

export { balances, cents, money } from './balances'
export { demoUser } from './users'
export { createDemoState } from './seed'

export function handleLedger(state: DemoState, req: DemoRequest): unknown {
  const { path, method, params } = req
  if (method === 'GET') {
    if (path === '/periods') return { periods: state.periods, total: state.periods.length }
    if (path === '/vouchers') {
      const rows = state.vouchers.filter(v => (!params.period_id || v.period_id === params.period_id)
        && (!params.status || params.status === v.status)
        && (!params.date_from || v.date >= params.date_from)
        && (!params.date_to || v.date <= params.date_to)
        && matches(params.keyword, v.voucher_no, ...v.entries.map(e => e.summary)))
      const key = params.sort === 'voucher_no' ? 'voucher_no' : 'date'
      const direction = params.order === 'asc' ? 1 : -1
      rows.sort((a, b) => direction * (a[key].localeCompare(b[key]) || a.voucher_no.localeCompare(b.voucher_no)))
      return page(rows, params)
    }
    if (path === '/original-documents') {
      return page(state.documents.filter(d => !params.voucher_id || d.voucher_id === params.voucher_id), params)
    }
  }
  return accounts(state, req) ?? auxiliaries(state, req) ?? templates(state, req)
}
