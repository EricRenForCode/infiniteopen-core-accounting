import type { DemoRequest, DemoState } from '../contract'
import { requirePermission } from '../ledger/users'
import { assistant } from './assistant'
import { fixedAssets } from './assets'
import { cashier } from './cashier'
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
  if (path === '/fixed-assets' || path.startsWith('/fixed-assets/')) {
    requirePermission(state, 'assets:manage')
    return fixedAssets(state, req)
  }
  if (['/cash-journals', '/bank-journals', '/bank-journals/import',
    '/bank-reconcile', '/bank-reconcile/match', '/bank-reconcile/unmatch'].includes(path)) {
    requirePermission(state, 'cashier:use')
    return cashier(state, req)
  }
  if (method === 'POST' && path.startsWith('/ai/')) {
    requirePermission(state, 'ai:use')
    return assistant(state, req)
  }
  return undefined
}
