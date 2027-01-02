import { isDemo } from '@/demo/mode'
import type { Permission } from '@/lib/constants'
import type { Period } from '@/types/period'
import { periodKey, rangeIssue } from '@/features/ledgers/rangeTotals'

export function reviewAccess(type: string, can: (permission: Permission) => boolean) {
  const ledger = !isDemo && can('ledger:read')
  const aging = !isDemo && type === 'counterparties' && can('report:read')
  const title = ledger && aging ? '辅助账与账龄' : ledger ? '辅助账' : '往来账龄'
  return { ledger, aging, title }
}

export type Lookup = {
  period?: string
  range?: 'month' | 'recent' | 'all' | 'custom'
  from?: string
  account?: string
  page?: number
}

export function lookupId(value: unknown) {
  return typeof value === 'string' && /^[\w-]{1,100}$/.test(value) ? value : undefined
}

export function lookupSearch(search: Record<string, unknown>): Lookup & { source?: string } {
  const { range, page } = search
  return {
    source: lookupId(search.source),
    period: lookupId(search.period),
    range: range === 'recent' || range === 'all' || range === 'custom' ? range : 'month',
    from: lookupId(search.from),
    account: lookupId(search.account),
    page: typeof page === 'number' && Number.isSafeInteger(page) && page > 0 ? page : 1,
  }
}

export function lookupPeriods(periods: Period[], workId: string, lookup: Lookup) {
  const calendar = [...periods].sort((a, b) => a.year - b.year || a.month - b.month)
  const { range } = lookup
  const end = range === 'all' ? calendar.at(-1) : calendar.find(p => p.id === (lookup.period || workId))
  let start = end
  if (range === 'all') start = calendar[0]
  if (range === 'custom') start = calendar.find(p => p.id === lookup.from)
  if (range === 'recent' && end) {
    // Use calendar months, including the voucher month, even across a year boundary.
    const first = end.year * 12 + end.month - 1 - 11
    const target = periodKey({ year: Math.floor(first / 12), month: first % 12 + 1 })
    const from = target < periodKey(calendar[0]) ? periodKey(calendar[0]) : target
    start = calendar.find(p => periodKey(p) === from)
    if (!start) return { start, end, issue: rangeIssue(calendar, from, periodKey(end)) }
  }
  const issue = start && end ? rangeIssue(calendar, periodKey(start), periodKey(end)) : '请选择有效的会计期间'
  return { start, end, issue }
}
