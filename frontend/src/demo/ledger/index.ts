import type { DemoRequest, DemoState } from '../contract'
import { accounts, auxiliaries, templates } from './catalog'
import { invoiceBatches } from './invoiceBatches'
import { documents } from './documents'
import { periods } from './periods'
import { vouchers } from './vouchers'

export { balances, cents, money } from './balances'
export { demoUser } from './users'
export { createDemoState } from './seed'

/** An unhandled endpoint falls through to the other local demo handlers only. */
export function handleLedger(state: DemoState, req: DemoRequest): unknown {
  return periods(state, req) ?? vouchers(state, req) ?? documents(state, req) ??
    accounts(state, req) ?? auxiliaries(state, req) ?? templates(state, req) ?? invoiceBatches(state, req)
}
