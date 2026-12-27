import type { DemoRequest, DemoState } from '../contract'
import { accounts, auxiliaries, templates } from './catalog'
import { vouchers } from './vouchers'
import { page } from './common'

export { balances, cents, money } from './balances'
export { demoUser } from './users'
export { createDemoState } from './seed'

export function handleLedger(state: DemoState, req: DemoRequest): unknown {
  const { path, method, params } = req
  if (method === 'GET') {
    if (path === '/periods') return { periods: state.periods, total: state.periods.length }
    if (path === '/original-documents') {
      return page(state.documents.filter(d => !params.voucher_id || d.voucher_id === params.voucher_id), params)
    }
  }
  return vouchers(state, req) ?? accounts(state, req) ?? auxiliaries(state, req) ?? templates(state, req)
}
