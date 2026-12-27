import type { DemoRequest, DemoState } from '../contract'
import { requirePermission } from '../ledger/users'
import { ledgerReport } from './ledgers'
import { statement } from './statements'

/** Local-only data handlers. The caller rejects every route no handler accepts. */
export function handleInsights(state: DemoState, req: DemoRequest): unknown {
  const { method, path } = req
  if (method === 'GET' && (path === '/dashboard/summary' || path.startsWith('/reports/'))) {
    requirePermission(state, 'ledger:read')
    return ledgerReport(state, req)
  }
  if (method === 'GET' && path.startsWith('/statements/')) {
    requirePermission(state, 'report:read')
    return statement(state, req)
  }
  return undefined
}
